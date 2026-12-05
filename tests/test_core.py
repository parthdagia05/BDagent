import json, pytest
from datetime import datetime, timezone, timedelta
from bdagent.normalize import norm_phone, norm_name, core_name, name_similarity, domain_of, haversine_m, pincode, split_phones
from bdagent.store import upsert_candidate
from bdagent.evidence import add_evidence, evidence_for, independence_group, freshness
from bdagent import verify, contacts as contacts_mod, scoring, tags as tags_mod, explain
from bdagent.facts import collect
from bdagent.extract import extract_rules, extract_llm
from conftest import cand, page, SITE_HTML

# ---------- normalization ----------
def test_phone_normalisation():
    assert norm_phone("+91 98480 12345") == "9848012345"
    assert norm_phone("098480-12345") == "9848012345"
    assert norm_phone("040 2345 6789") == "4023456789"
    assert norm_phone("0000000000") is None and norm_phone("12345") is None and norm_phone(None) is None
    assert split_phones("+91 98480 12345; 9848012345 / 91 99999 88888") == ["9848012345", "9999988888"]

def test_name_normalisation_and_similarity():
    assert core_name("Sri Sai Auto Care Pvt. Ltd.") == "sri sai"
    assert name_similarity("Sri Sai Auto Care", "SRI SAI AUTOMOBILES") >= 90
    assert name_similarity("Sharma Auto", "Verma Auto") < 80
    assert domain_of("https://www.Example.com/x") == "example.com"
    assert pincode("Plot 4, Kondapur, Hyderabad 500 084") == "500084"

# ---------- dedupe ----------
def _up(db, run, c):
    return upsert_candidate(db, run, c, city="Hyderabad", area="Hyderabad", industry="Repair", sub_industry="garages")

def test_dedupe_merges_across_sources_and_keeps_refs(db, run):
    a, new_a = _up(db, run, cand("Sri Sai Auto Care", "node/1", phone="098480 12345"))
    b, new_b = _up(db, run, cand("SRI SAI AUTOMOBILES", "ChIJxyz", phone="+91 9848012345", provider="google_places", lat=17.4601, lng=78.3601))
    assert new_a and not new_b and a == b
    assert db.one("SELECT COUNT(*) c FROM businesses")["c"] == 1
    assert {r["provider"] for r in db.q("SELECT provider FROM source_records")} == {"osm", "google_places"}

def test_same_phone_different_shop_far_away_not_merged(db, run):
    a, _ = _up(db, run, cand("Sharma Auto Works", "node/1", phone="9848012345"))
    b, new = _up(db, run, cand("Prime Motors Garage", "node/2", phone="9848012345", lat=17.9, lng=78.9))
    assert new and a != b          # one owner, two shops: never merge on phone alone

def test_same_name_far_apart_not_merged_and_rediscovery_idempotent(db, run):
    a, _ = _up(db, run, cand("Sharma Auto", "node/1", lat=17.40, lng=78.40))
    b, new = _up(db, run, cand("Sharma Auto", "node/9", lat=17.55, lng=78.55))
    assert new and a != b
    a2, new2 = _up(db, run, cand("Sharma Auto", "node/1", lat=17.40, lng=78.40))
    assert a2 == a and not new2     # resume/rerun does not duplicate
    assert db.one("SELECT COUNT(*) c FROM businesses")["c"] == 2

def test_middle_band_goes_to_review_not_merge(db, run):
    a, _ = _up(db, run, cand("Balaji Motors", "node/1", lat=17.4000, lng=78.4000))
    b, new = _up(db, run, cand("Balaji Auto Garage", "node/2", lat=17.4025, lng=78.4000))   # ~280m, no phone
    assert new
    assert db.one("SELECT COUNT(*) c FROM dup_candidates")["c"] == 1

# ---------- evidence ----------
def _ev(db, bid, run, **kw):
    d = dict(business_id=bid, run_id=run, source_name="x", source_url="https://x.example/", source_type="osm",
             claim_type="exists", claim_value="v", polarity="positive")
    d.update(kw); return add_evidence(db, **d)

def test_evidence_is_append_only(db, run):
    bid, _ = _up(db, run, cand("A Garage", "node/1"))
    eid = _ev(db, bid, run)
    with pytest.raises(Exception, match="append-only"):
        db.x("UPDATE evidence SET claim_value='tampered' WHERE id=?", (eid,))
    with pytest.raises(Exception, match="append-only"):
        db.x("DELETE FROM evidence WHERE id=?", (eid,))
    assert _ev(db, bid, run) is None     # idempotent same-day re-observation

def test_independence_groups():
    assert independence_group("google_places", "provider_api", None) == "google"
    assert independence_group("serper", "search_snippet", "https://g.page/foo") == "google"
    assert independence_group("osm", "osm", None) == "osm"
    assert independence_group("site", "first_party_site", "https://srisai.example.in/x") == "site:srisai.example.in"
    assert independence_group("serper", "search_snippet", "https://www.justdial.com/a") == "directory-aggregate"
    assert independence_group("serper", "search_snippet", "https://www.sulekha.com/b") == "directory-aggregate"

def test_published_vs_observed_dates_never_confused():
    old = (datetime.now(timezone.utc) - timedelta(days=900)).isoformat()
    # a review dated 900 days ago, observed today -> stale, NOT fresh
    assert freshness("recent_activity", old, datetime.now(timezone.utc).isoformat()) < 0.1
    # no publication date and activity claim -> unknown (None), observation date must not stand in for it
    assert freshness("recent_activity", None, datetime.now(timezone.utc).isoformat()) is None
    # but a provider status describes the present, so observation date is used
    assert freshness("business_status", None, datetime.now(timezone.utc).isoformat(), uses_observation=True) > 0.99

# ---------- verification ----------
def _biz(db, run, name="Test Garage", ref="node/1", phone=None, lat=17.46):
    n = int(ref.split("/")[1])
    return _up(db, run, cand(name, ref, phone=phone or f"98480{12345 + n * 111}", lat=lat + n * 0.01))[0]

def days_ago(n): return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()

def test_no_evidence_is_unknown_not_closed(db, run):
    bid = _biz(db, run)
    a = verify.assess(evidence_for(db, bid))
    assert a["state"] == "needs_review" and a["p_closed"] == 0.0

def test_absence_of_activity_and_dead_site_are_not_closure(db, run):
    bid = _biz(db, run)
    _ev(db, bid, run, source_name="osm", source_type="osm")
    _ev(db, bid, run, source_name="site-fetch", source_type="first_party_site", claim_type="note", polarity="neutral", claim_value="site unreachable")
    a = verify.assess(evidence_for(db, bid))
    assert a["state"] == "needs_review" and a["p_closed"] == 0

def test_operational_alone_not_verified_active(db, run):
    bid = _biz(db, run)
    _ev(db, bid, run, source_name="google_places", source_type="provider_api", claim_type="business_status", claim_value="OPERATIONAL")
    a = verify.assess(evidence_for(db, bid))
    assert a["state"] != "verified_active" and a["fresh_activity"] is None

def test_copied_directories_count_once(db, run):
    bid = _biz(db, run)
    for i, d in enumerate(["justdial.com", "sulekha.com", "yellowpages.in"]):
        _ev(db, bid, run, source_name=f"search:{d}", source_url=f"https://www.{d}/x", source_type="search_snippet", provider="serper")
    a = verify.assess(evidence_for(db, bid))
    assert a["n_independent"] == 1 and a["pos_groups"] == ["directory-aggregate"]

def test_verified_active_requires_two_groups_and_dated_recent_activity(db, run):
    bid = _biz(db, run)
    _ev(db, bid, run, source_name="osm", source_type="osm", provider="osm")
    _ev(db, bid, run, source_name="google_places", source_type="provider_api", provider="google_places", claim_type="recent_activity",
        claim_value="newest review", published_at=days_ago(20), confidence=0.8)
    _ev(db, bid, run, source_name="site:x", source_url="https://srisaiauto.example.in/", source_type="first_party_site", provider="site",
        claim_type="site_updated", claim_value="copyright 2026", published_at=days_ago(30))
    a = verify.assess(evidence_for(db, bid))
    assert a["state"] == "verified_active", a
    # stale-only review does not give verified status
    bid2 = _biz(db, run, "Other Garage", "node/2")
    _ev(db, bid2, run, source_name="osm", source_type="osm", provider="osm")
    _ev(db, bid2, run, source_name="google_places", source_type="provider_api", provider="google_places", claim_type="recent_activity",
        claim_value="old review", published_at=days_ago(1200))
    assert verify.assess(evidence_for(db, bid2))["state"] != "verified_active"

def test_single_closure_signal_is_not_rejected_but_two_independent_are(db, run):
    bid = _biz(db, run)
    _ev(db, bid, run, source_name="google_places", source_type="provider_api", provider="google_places",
        claim_type="business_status", claim_value="CLOSED_PERMANENTLY", polarity="negative", confidence=0.9)
    a = verify.assess(evidence_for(db, bid))
    assert a["state"] == "likely_closed" and "verify" in " ".join(a["notes"]).lower()    # cross-check required, not rejected
    _ev(db, bid, run, source_name="site:x", source_url="https://shop.example.in/", source_type="first_party_site", provider="site",
        claim_type="closure", claim_value="site says permanently closed", polarity="negative", confidence=0.8)
    a2 = verify.assess(evidence_for(db, bid))
    assert a2["state"] == "rejected" and a2["n_independent"] == 0 and len(a2["neg_groups"]) == 2

def test_contradictory_evidence_goes_to_review(db, run):
    bid = _biz(db, run)
    _ev(db, bid, run, source_name="site:x", source_url="https://shop.example.in/", source_type="first_party_site", provider="site",
        claim_type="recent_activity", claim_value="post", published_at=days_ago(10), confidence=0.9)
    _ev(db, bid, run, source_name="google_places", source_type="provider_api", provider="google_places",
        claim_type="business_status", claim_value="CLOSED_PERMANENTLY", polarity="negative", confidence=0.7)
    a = verify.assess(evidence_for(db, bid))
    assert a["contradiction"] and a["state"] in ("needs_review", "likely_closed")
    assert a["state"] != "verified_active"

def test_phone_conflict_flagged(db, run):
    bid = _biz(db, run)
    _ev(db, bid, run, claim_type="phone", claim_value="9848012345", source_name="osm", provider="osm")
    _ev(db, bid, run, claim_type="phone", claim_value="9999988888", source_name="site:x", source_url="https://s.example/", source_type="first_party_site", provider="site")
    assert verify.assess(evidence_for(db, bid))["phone_conflict"]

# ---------- extraction / LLM safety ----------
def test_rule_extraction_from_realistic_site(cfg):
    claims = extract_rules(page(SITE_HTML), cfg["task_categories"], cfg["category_keywords"], cfg["wrong_category_keywords"])
    by = {}
    for c in claims: by.setdefault(c["claim_type"], []).append(c)
    assert {"Engine diagnostics and repair", "Brake and suspension repair", "Denting and painting"} <= {c["value"] for c in by["services"]}
    assert by["workforce"][0]["value"]["n"] == 14 and by["bays"][0]["value"]["n"] == 6 and by["branches"][0]["value"]["n"] == 2
    assert any(c["value"] == {"name": "Ramesh Reddy", "designation": "owner"} for c in by["owner"])
    assert {c["value"] for c in by["phone"]} >= {"9848012345", "4023456789"}
    assert by["email"][0]["value"] == "care@srisaiauto.example.in"
    assert all(c["quote"] for c in claims)

class FakeLLM:
    name = "fake"
    def __init__(self, out): self.out = out
    def complete(self, *a, **k): return self.out

def test_llm_hallucinated_claim_is_dropped_but_quoted_claim_kept():
    text = "We are a garage in Pune. Our owner is Anil Deshmukh and we fix cars daily."
    good = {"claim_type": "owner", "value": {"name": "Anil Deshmukh", "designation": "owner"}, "quote": "Our owner is Anil Deshmukh"}
    bad = {"claim_type": "workforce", "value": {"n": 40}, "quote": "we employ 40 expert technicians"}
    out = extract_llm(FakeLLM(json.dumps([good, bad])), text)
    assert len(out) == 1 and out[0]["claim_type"] == "owner"
    assert extract_llm(FakeLLM("not json at all"), text) == []

# ---------- contacts ----------
def _full_evidence(db, run, cfg):
    bid = _biz(db, run, "Sri Sai Auto Care", "node/7")
    for c in extract_rules(page(SITE_HTML), cfg["task_categories"], cfg["category_keywords"], []):
        add_evidence(db, business_id=bid, run_id=run, source_name="site:srisaiauto.example.in", source_url="https://srisaiauto.example.in/",
                     source_type="first_party_site", claim_type=c["claim_type"], claim_value=c["value"], quote=c["quote"],
                     polarity=c["polarity"], confidence=c["confidence"], published_at=c["published_at"], provider="site")
    return bid

def test_contact_status_and_confidence(db, run, cfg):
    bid = _full_evidence(db, run, cfg)
    cs = contacts_mod.build_contacts(db, run, bid, evidence_for(db, bid))
    owner = next(c for c in cs if c["name"] == "Ramesh Reddy")
    assert owner["status"] == "verified" and owner["confidence"] >= 0.8 and owner["role_rank"] == 1
    mgr = next(c for c in cs if c["name"] == "Suresh Kumar"); assert mgr["role_rank"] == 3
    assert any(c["channel"] == "email" and c["channel_verified"] for c in cs)
    assert cs[0]["name"] == "Ramesh Reddy"        # owner first

def test_no_contact_is_not_found_never_invented(db, run):
    bid = _up(db, run, cand("Nameless Garage", "node/3"))[0]
    cs = contacts_mod.build_contacts(db, run, bid, evidence_for(db, bid))
    assert len(cs) == 1 and cs[0]["status"] == "not_found" and cs[0]["name"] is None

def test_phone_only_lead_is_generic_not_a_person(db, run):
    bid = _biz(db, run)
    _ev(db, bid, run, claim_type="phone", claim_value="9848012345", source_name="osm", provider="osm")
    cs = contacts_mod.build_contacts(db, run, bid, evidence_for(db, bid))
    assert cs[0]["status"] == "generic" and cs[0]["channel"] == "mobile" and cs[0]["name"] is None and not cs[0]["channel_verified"]

# ---------- scoring / tags / explain ----------
def _score(db, run, cfg, bid):
    ev = evidence_for(db, bid); a = verify.assess(ev); f = collect(ev)
    cs = contacts_mod.build_contacts(db, run, bid, ev)
    sc = {"suitability": scoring.suitability(f, cfg), "feasibility": scoring.feasibility(f, cfg, {}),
          "contact": scoring.contact_accessibility(cs), "confidence": scoring.confidence(a, f)}
    return ev, a, f, cs, sc

def test_four_separate_scores_and_rich_beats_sparse(db, run, cfg):
    rich = _full_evidence(db, run, cfg)
    sparse = _up(db, run, cand("Bare Garage", "node/5", phone="9848000001"))[0]
    _ev(db, sparse, run, claim_type="phone", claim_value="9848000001", source_name="osm", provider="osm")
    *_, sr = _score(db, run, cfg, rich); *_, ss = _score(db, run, cfg, sparse)
    for k in ("suitability", "feasibility", "contact", "confidence"):
        assert 0 <= sr[k]["score"] <= 100 and sr[k]["components"]
    assert sr["suitability"]["score"] > ss["suitability"]["score"] and sr["contact"]["score"] > ss["contact"]["score"]
    est = [c for c in sr["suitability"]["components"] if c["label"] == "Estimated workers"][0]
    assert est["basis"] == "estimated"            # workforce is always marked as an estimate

def test_weights_configurable_and_priority_gates():
    sc = {k: {"score": v} for k, v in dict(suitability=80, feasibility=60, contact=40, confidence=20).items()}
    t1 = scoring.total(sc, {"suitability": .35, "feasibility": .25, "contact": .20, "confidence": .20})
    t2 = scoring.total(sc, {"suitability": 1, "feasibility": 0, "contact": 0, "confidence": 0})
    assert t1 == 55.0 and t2 == 80.0
    assert scoring.priority(90, "rejected", True) == "Low" and scoring.priority(90, "likely_active", False) == "Low"
    assert scoring.priority(90, "likely_active", True) == "High"

def test_tags_are_evidence_linked_and_flag_gaps(db, run, cfg):
    rich = _full_evidence(db, run, cfg)
    ev, a, f, cs, sc = _score(db, run, cfg, rich)
    T = {t["label"]: t for t in tags_mod.make_tags({}, f, a, sc, cs)}
    assert "Owner publicly identified" in T and T["Owner publicly identified"]["evidence_ids"]
    assert any(l.startswith("14 estimated technicians") for l in T) and "Multiple service bays" in T
    assert "Multiple workshop locations" in T and "Engine diagnostics and repair" in T
    assert "No recent activity found" in T and "Single-source listing" in T     # honest gaps
    eids = {e["id"] for e in ev}
    for t in T.values(): assert set(t["evidence_ids"]) <= eids
    sparse = _up(db, run, cand("Bare Garage", "node/5"))[0]
    ev2, a2, f2, cs2, sc2 = _score(db, run, cfg, sparse)
    L = {t["label"] for t in tags_mod.make_tags({}, f2, a2, sc2, cs2)}
    assert {"Owner not identified", "No phone found", "No official website evidence"} <= L
    assert not any("technicians" in l for l in L)      # never invents a workforce

def test_rank_explanation_is_templated_from_deltas(db, run, cfg):
    r = _full_evidence(db, run, cfg); s = _up(db, run, cand("Bare Garage", "node/5"))[0]
    *_, sr = _score(db, run, cfg, r); *_, ss = _score(db, run, cfg, s)
    w = {"suitability": .35, "feasibility": .25, "contact": .20, "confidence": .20}
    ex = explain.why_above(dict(name="Rich", scores=sr, total=scoring.total(sr, w)), dict(name="Bare", scores=ss, total=scoring.total(ss, w)), w)
    assert "Rich" in ex["text"] and "weighted pts" in ex["text"] and ex["deltas"][0]["delta"] > 0
