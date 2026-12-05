"""Deterministic regression tests for all audit findings from run_5a62b2fa67c5."""
import json
from datetime import datetime, timedelta, timezone
import pytest
from bdagent import audit as audit_mod, contacts as contacts_mod, export as export_mod, outreach, scoring, verify
from bdagent.db import new_id, now
from bdagent.evidence import add_evidence, evidence_for, independence_group
from bdagent.extract import extract_rules
from bdagent.facts import collect
from bdagent.fetcher import Page
from bdagent.pipeline import Deps, Pipeline, check_website_url_policy, validate_website_candidate
from bdagent.providers.base import Candidate, QuotaExceeded, TransientProviderError, classify_http_error, http_request
from bdagent.providers.google_places import GooglePlacesProvider
from bdagent.store import resolve_companies, upsert_candidate
from conftest import SITE_HTML, cand, page

BBOX = (17.3, 78.3, 17.5, 78.5)
DAYS_AGO_10 = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()


def _mk_ev(db, bid, run, **kw):
    d = dict(
        business_id=bid,
        run_id=run,
        source_name="google_places",
        source_url="https://www.google.com/maps/place/?q=place_id:test",
        source_type="provider_api",
        claim_type="exists",
        claim_value="listed",
        polarity="positive",
        confidence=0.7,
        provider="google_places",
    )
    d.update(kw)
    return add_evidence(db, **d)


def _mk_verified_active(db, run, name, ref, *, phone="9848011111", website=None, area="Kondapur",
                        address="Kondapur, Hyderabad 500084", lat=17.46, lng=78.36, owner=None, website_status="unknown",
                        add_work=True, add_activity=True, post_enrich=False):
    bid, _ = upsert_candidate(
        db, run, cand(name, ref, phone=None if post_enrich else phone, website=None if post_enrich else website,
                      lat=lat, lng=lng, provider="google_places", address=address),
        city="Hyderabad", area=area, industry="Repair and Servicing", sub_industry="garages",
    )
    if post_enrich and phone:
        db.x("UPDATE businesses SET phone=?, phone_norm=? WHERE id=?", (phone, phone, bid))
    if website and website_status == "validated":
        db.x("UPDATE businesses SET website=?, website_domain=?, website_status='validated' WHERE id=?",
             (website, website.split("//")[1].split("/")[0].replace("www.", ""), bid))
    elif post_enrich and website:
        db.x("UPDATE businesses SET website=?, website_domain=? WHERE id=?",
             (website, website.split("//")[1].split("/")[0].replace("www.", ""), bid))
    _mk_ev(db, bid, run, source_name="google_places", source_type="provider_api", provider="google_places",
           claim_type="business_status", claim_value="OPERATIONAL")
    _mk_ev(db, bid, run, source_name="osm", source_url=f"https://www.openstreetmap.org/{ref}",
           source_type="osm", provider="osm", claim_type="exists", claim_value="listed in osm")
    if add_activity:
        _mk_ev(db, bid, run, source_name="google_places", source_type="provider_api", provider="google_places",
               claim_type="recent_activity", claim_value="newest review", published_at=DAYS_AGO_10, confidence=0.8)
    if add_work:
        _mk_ev(db, bid, run, source_name="site:work.in", source_url=website or "https://examplegarage.in/",
               source_type="first_party_site" if website else "provider_api", provider="site" if website else "google_places",
               claim_type="services", claim_value="Engine diagnostics and repair", confidence=0.8)
    if owner:
        _mk_ev(db, bid, run, source_name="site:owner.in", source_url=website or "https://examplegarage.in/",
               source_type="first_party_site", provider="site", claim_type="owner",
               claim_value={"name": owner, "designation": "owner"}, confidence=0.85)
    if phone:
        _mk_ev(db, bid, run, source_name="google_places", source_type="provider_api", provider="google_places",
               claim_type="phone", claim_value=phone, confidence=0.8)
    db.x("UPDATE run_businesses SET researched=1 WHERE run_id=? AND business_id=?", (run, bid))
    return bid


# ---------------- 1. Company-level deduplication ----------------

def test_four_vehiclefix_listings_collapsed_to_one_company_slot(db, settings, run):
    """Test 1 & 12: Four VehicleFix listings with shared phone & domain occupy only 1 qualified slot."""
    coords = [(17.385, 78.486), (17.482, 78.558), (17.483, 78.548), (17.330, 78.407)]
    names = [
        "VehicleFix - Car Denting Painting Workshop",
        "VehicleFix Car Repairs",
        "VehicleFix - Car Services & Auto Repairs",
        "VehicleFix - Car Service & Repair Workshop, Budwel",
    ]
    bids = []
    for i, (nm, (lt, lg)) in enumerate(zip(names, coords)):
        bids.append(_mk_verified_active(
            db, run, nm, f"ChIJ_vf_{i}", phone="8019224740", website="https://www.vehiclefix.in/",
            website_status="validated", lat=lt, lng=lg, post_enrich=True,
        ))
    p = Pipeline(db, run, Deps(settings))
    p.stage_verify(); p.stage_contacts(); p.stage_qualify()

    ranked = db.q("SELECT business_id, company_id, rank FROM scores WHERE run_id=? AND rank IS NOT NULL", (run,))
    assert len(ranked) == 1
    assert len({r["company_id"] for r in ranked}) == 1
    res = db.q("SELECT * FROM company_resolutions WHERE run_id=?", (run,))
    assert len({r["company_id"] for r in res}) == 1
    assert sum(1 for r in res if r["status"] == "duplicate_branch") == 3
    assert db.one("SELECT COUNT(*) c FROM businesses")["c"] == 4     # non-destructive


def test_sri_lakshmi_identical_names_shared_directory_flagged_for_review(db, settings, run):
    """Test 2: Identical names sharing bizit.co.in (31km apart, no phone) are flagged & held for review."""
    b1 = _mk_verified_active(db, run, "SRI LAKSHMI MOTORS", "ChIJ_sl_1", phone=None, lat=17.378, lng=78.569,
                             website="https://bizit.co.in/card/sri-lakshmi-motors")
    b2 = _mk_verified_active(db, run, "Sri Lakshmi motors", "ChIJ_sl_2", phone=None, lat=17.462, lng=78.287,
                             website="https://bizit.co.in/card/sri-lakshmi-motors")
    for bid in (b1, b2):
        _mk_ev(db, bid, run, source_name="search:serper", source_url="https://bizit.co.in/card/sri-lakshmi-motors",
               source_type="directory", provider="serper", claim_type="exists", claim_value="directory match")
    p = Pipeline(db, run, Deps(settings))
    p.stage_verify(); p.stage_contacts(); p.stage_qualify()

    dups = db.q("SELECT * FROM dup_candidates")
    assert len(dups) >= 1 and "directory" in dups[0]["reason"].lower()
    ranked = db.q("SELECT * FROM scores WHERE run_id=? AND rank IS NOT NULL", (run,))
    assert len(ranked) == 0     # not automatically admitted as separate verified companies


def test_shared_generic_directory_does_not_merge_unrelated_and_separate_owners_stay_separate(db, settings, run):
    """Shared generic directory never merges unrelated names; distinct verified owners allow separate branches."""
    a = _mk_verified_active(db, run, "Alpha Auto Care", "ChIJ_a", phone=None, lat=17.40, lng=78.40)
    b = _mk_verified_active(db, run, "Zebra Denting Works", "ChIJ_b", phone=None, lat=17.41, lng=78.41)
    for bid in (a, b):
        _mk_ev(db, bid, run, source_name="search:serper", source_url="https://www.okbike.in/hyderabad",
               source_type="directory", provider="serper", claim_type="exists", claim_value="directory listing")

    # Independent branches with same name/domain/phone (populated post-discovery) but distinct verified owners
    o1 = _mk_verified_active(db, run, "Deccan Auto Hub", "ChIJ_o1", phone="9848055555",
                             website="https://deccanautohub.example.in/", website_status="validated",
                             lat=17.35, lng=78.35, owner="Rajesh Sharma", post_enrich=True)
    o2 = _mk_verified_active(db, run, "Deccan Auto Hub", "ChIJ_o2", phone="9848055555",
                             website="https://deccanautohub.example.in/", website_status="validated",
                             lat=17.49, lng=78.52, owner="Kiran Verma", post_enrich=True)
    p = Pipeline(db, run, Deps(settings))
    p.stage_verify(); p.stage_contacts(); p.stage_qualify()

    res = {r["business_id"]: r for r in db.q("SELECT * FROM company_resolutions WHERE run_id=?", (run,))}
    assert res[a]["company_id"] != res[b]["company_id"]
    assert res[o1]["company_id"] != res[o2]["company_id"]
    qualified_ids = {r["business_id"] for r in db.q("SELECT business_id FROM scores WHERE run_id=? AND qualified=1", (run,))}
    assert {o1, o2} <= qualified_ids


# ---------------- 2. Evidence independence & source lineage ----------------

def test_google_plus_directory_mirror_plus_scrape_not_independent(db, run):
    """Test 3: Google Maps + directory mirror + scrape of the directory cannot satisfy >=2 independent sources."""
    for dom in ("nearsearch.com", "mymapcity.com", "r-k-motors.wheree.com", "okbike.in",
                "mychitti.net", "zoneadds.com", "bizit.co.in", "yp.infomericainc.com", "ibphub.com", "rivirtual.in"):
        g = independence_group("serper", "directory", f"https://{dom}/x")
        assert g in ("google", "directory-aggregate"), f"{dom} got {g}"

    # Search + scrape of same company domain count as 1 group
    assert independence_group("serper", "search_snippet", "https://mygarage.in/x") == "site:mygarage.in"
    assert independence_group("site", "first_party_site", "https://mygarage.in/") == "site:mygarage.in"

    bid = _mk_ev(db, upsert_candidate(db, run, cand("R K Motors", "ChIJ_rk", provider="google_places"),
                                      city="Hyderabad", area="Hyderabad", industry="R", sub_industry="G")[0],
                 run, source_name="google_places", source_type="provider_api", provider="google_places",
                 claim_type="business_status", claim_value="OPERATIONAL")
    b_row = db.one("SELECT id FROM businesses WHERE name='R K Motors'")["id"]
    # Directory mirror of Google Maps + scrape of same directory + dated claim on okbike
    _mk_ev(db, b_row, run, source_name="search:serper", source_url="https://r-k-motors.wheree.com/",
           source_type="directory", provider="serper", claim_type="exists", claim_value="wheree")
    _mk_ev(db, b_row, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rk",
           source_type="directory", provider="site", claim_type="exists", claim_value="okbike")
    _mk_ev(db, b_row, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rk",
           source_type="directory", provider="site", claim_type="recent_activity", claim_value="post", published_at=DAYS_AGO_10)

    a = verify.assess(evidence_for(db, b_row))
    assert a["n_independent"] == 1
    assert a["state"] != "verified_active"


# ---------------- 3. Official website validation ----------------

def test_official_website_validation_rejects_tavily_and_okbike_preserves_valid(db, settings, run):
    """Tests 4 & 5: Tavily knowledge & okbike.in rejected; legitimate site accepted and never overwritten."""
    ok_tav, why_tav = check_website_url_policy("https://www.tavily.com/knowledge/company/ZUv4inSZTs7Z")
    assert not ok_tav and "search_provider" in why_tav

    ok_okb, why_okb = check_website_url_policy("https://okbike.in/garage.php?name=rf-motors-hyderabad")
    assert not ok_okb and "directory_or_aggregator" in why_okb

    # Title-only match without corroborating identity signals must be rejected
    biz = {"name": "RF MOTORS", "city": "Hyderabad", "area": "Keesara", "address": "Keesara 501303", "phone_norm": "9999900000"}
    title_only = page("Welcome to RF Motors portal showcase.", url="https://random-blog.example.in/", title="RF MOTORS")
    ok_weak, why_weak, *_ = validate_website_candidate(biz, "https://random-blog.example.in/", fetch_fn=lambda u: title_only)
    assert not ok_weak and "insufficient_identity_signals" in why_weak

    # Pipeline search returns tavily + okbike -> rejected with candidates logged, website stays None
    bid, _ = upsert_candidate(
        db, run, cand("RF MOTORS CAR AND BIKE SERVICE CENTER", "ChIJ_rf", lat=17.52, lng=78.66, provider="google_places",
                      address="Keesara, Secunderabad, Hyderabad 501303"),
        city="Hyderabad", area="Keesara", industry="Repair", sub_industry="garages",
    )
    okbike_page = page(
        "RF MOTORS CAR AND BIKE SERVICE CENTER Keesara Hyderabad. Bengaluru 428+ Garages Pune 120+ Garages. Call 9021167890 support@okbike.in",
        url="https://okbike.in/garage.php?name=rf-motors",
        title="RF MOTORS CAR AND BIKE SERVICE CENTER - okbike",
    )
    class FakeSearch:
        name = "serper"
        def available(self): return True
        def search(self, q, num=6):
            return [
                {"title": "VehicleFix - RF MOTORS", "url": "https://www.tavily.com/knowledge/company/ZUv4inSZTs7Z", "snippet": "Hyderabad garage", "date": None},
                {"title": "RF MOTORS CAR AND BIKE SERVICE CENTER", "url": "https://okbike.in/garage.php?name=rf-motors", "snippet": "Secunderabad Hyderabad", "date": None},
            ]
    p = Pipeline(db, run, Deps(settings, search=[FakeSearch()], fetch=lambda u: okbike_page, geocode=lambda x: BBOX))
    p.research_one(dict(db.one("SELECT * FROM businesses WHERE id=?", (bid,))))

    b_after = db.one("SELECT * FROM businesses WHERE id=?", (bid,))
    assert b_after["website"] is None and b_after["website_status"] != "validated"
    wc = db.q("SELECT url, status, reason FROM website_candidates WHERE business_id=?", (bid,))
    assert len(wc) >= 2 and all(x["status"] == "rejected" for x in wc)
    # Directory okbike remains available as directory evidence
    assert db.one("SELECT 1 FROM evidence WHERE business_id=? AND source_url LIKE '%okbike.in%' AND source_type='directory'", (bid,))

    # Valid website is accepted and cannot be overwritten by a weaker candidate
    legit_bid = _mk_verified_active(db, run, "Sri Sai Auto Care", "ChIJ_legit", phone="9848012345",
                                    website="https://srisaiauto.example.in/", website_status="validated")
    ok_val, _, _, _ = validate_website_candidate(
        dict(db.one("SELECT * FROM businesses WHERE id=?", (legit_bid,))),
        "https://srisaiauto.example.in/",
        fetch_fn=lambda u: page(SITE_HTML),
    )
    assert ok_val
    p._record_website_candidate(legit_bid, "https://okbike.in/garage.php?name=srisai", "serper", "rejected", "directory_or_aggregator:okbike.in", {})
    assert db.one("SELECT website, website_status FROM businesses WHERE id=?", (legit_bid,))["website"] == "https://srisaiauto.example.in/"


# ---------------- 4 & 7. Branch extraction & contact contamination ----------------

def test_rf_motors_428_branches_and_okbike_contacts_blocked(db, settings, cfg, run):
    """Tests 6 & 7: RF Motors cannot get 428 branches or inherit okbike.in phone/email."""
    okbike_txt = (
        "RF MOTORS CAR AND BIKE SERVICE CENTER Hyderabad "
        "Bengaluru 428+ Garages Pune 120+ Garages Mumbai 90+ Garages "
        "Car Diagnostics, Brake Repair, AC Service. Call +91 9021167890 Email: support@okbike.in"
    )
    dir_claims = extract_rules(
        page(okbike_txt, url="https://okbike.in/garage.php?name=rf-motors"),
        cfg["task_categories"], cfg["category_keywords"], [],
        first_party=False, biz_name="RF MOTORS",
    )
    assert not any(c["claim_type"] == "branches" for c in dir_claims)
    assert not any(c["claim_type"] in ("phone", "email", "owner") for c in dir_claims)

    # Even if first_party banner accidentally had multi-city nav text, _is_directory_banner_branch rejects it
    banner_claims = extract_rules(
        page("RF Motors Hyderabad. Bengaluru 428+ Garages Pune 120+ Garages.", url="https://rfmotors.example.in/"),
        cfg["task_categories"], cfg["category_keywords"], [],
        first_party=True, biz_name="RF MOTORS",
    )
    assert not any(c["claim_type"] == "branches" for c in banner_claims)

    # Legitimate first-party branch page with explicit company context succeeds
    fp_claims = extract_rules(
        page("Sri Sai Auto Care: We operate 3 branches across Hyderabad with 8 technicians.", url="https://srisaiauto.example.in/branches"),
        cfg["task_categories"], cfg["category_keywords"], [],
        first_party=True, biz_name="Sri Sai Auto Care",
    )
    br = [c for c in fp_claims if c["claim_type"] == "branches"]
    assert len(br) == 1 and br[0]["value"]["n"] == 3 and br[0]["quote"]

    # Contacts module blocks support@okbike.in & uncorroborated directory phone
    bid, _ = upsert_candidate(db, run, cand("RF MOTORS", "ChIJ_rf2", phone=None, provider="google_places"),
                              city="Hyderabad", area="Keesara", industry="R", sub_industry="G")
    _mk_ev(db, bid, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rf",
           source_type="directory", provider="site", claim_type="email", claim_value="support@okbike.in")
    _mk_ev(db, bid, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rf",
           source_type="directory", provider="site", claim_type="phone", claim_value="9021167890")
    cs = contacts_mod.build_contacts(db, run, bid, evidence_for(db, bid))
    assert not any(c["value"] in ("support@okbike.in", "9021167890") for c in cs)

    # Suitability ignores unsupported third-party branch claim stored directly in evidence
    _mk_ev(db, bid, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rf",
           source_type="directory", provider="site", claim_type="branches", claim_value={"n": 428, "basis": "428+ Garages"})
    f = collect(evidence_for(db, bid))
    assert f["branches"] is None and not f["chain"]
    suit = scoring.suitability(f, cfg)
    br_comp = next(c for c in suit["components"] if c["label"] == "Number of branches")
    assert br_comp["points"] == 0


# ---------------- 5 & 6. Fresh activity & hard qualification gates ----------------

def test_no_fresh_activity_and_needs_review_excluded_never_padded(db, settings, run):
    """Tests 8, 9, 13: Missing fresh activity & needs_review cannot qualify; fewer than target returns fewer."""
    db.x("UPDATE runs SET target=50 WHERE id=?", (run,))
    # Business A: has 2 sources & work & phone, NO fresh activity -> likely_active -> NOT qualified, NOT closed
    b_no_act = _mk_verified_active(db, run, "No Activity Garage", "ChIJ_na", phone="9848011101", add_activity=False)
    # Undated site update does not count as fresh activity
    _mk_ev(db, b_no_act, run, source_name="site:noact.in", source_url="https://noact.in/",
           source_type="first_party_site", provider="site", claim_type="site_updated",
           claim_value="copyright 2026", published_at="2026-01-01")
    # Business B: single source only -> needs_review -> NOT qualified
    b_rev, _ = upsert_candidate(db, run, cand("Single Source Garage", "ChIJ_ss", phone="9848011102", provider="google_places"),
                                city="Hyderabad", area="Hyderabad", industry="R", sub_industry="G")
    _mk_ev(db, b_rev, run, source_name="google_places", claim_type="exists", claim_value="listed")
    db.x("UPDATE run_businesses SET researched=1 WHERE run_id=? AND business_id=?", (run, b_rev))

    # Business C: low-priority total (<40) BUT meets all hard gates (verified_active + fresh activity + work + channel) -> INCLUDED
    b_low_q = _mk_verified_active(db, run, "Honest Small Garage", "ChIJ_lq", phone="9848011103", add_work=True, add_activity=True)

    p = Pipeline(db, run, Deps(settings))
    p.stage_verify(); p.stage_contacts(); p.stage_qualify()

    s_na = db.one("SELECT * FROM scores WHERE run_id=? AND business_id=?", (run, b_no_act))
    s_rev = db.one("SELECT * FROM scores WHERE run_id=? AND business_id=?", (run, b_rev))
    s_lq = db.one("SELECT * FROM scores WHERE run_id=? AND business_id=?", (run, b_low_q))

    assert s_na["state"] == "likely_active" and s_na["qualified"] == 0 and s_na["rank"] is None
    assert "missing_fresh_activity" in s_na["qualification_reason"]
    assert s_rev["state"] == "needs_review" and s_rev["qualified"] == 0 and s_rev["rank"] is None
    assert s_lq["state"] == "verified_active" and s_lq["qualified"] == 1 and s_lq["rank"] == 1

    # Export returns ONLY the 1 qualified row (not padded to 50)
    rows = export_mod.build_rows(db, run)
    assert len(rows) == 1 and "Honest Small Garage" in rows[0][1]
    csv_out = export_mod.to_csv(rows)
    assert "Rank,Company name" in csv_out and "No Activity Garage" not in csv_out


# ---------------- 8. Provider quota & degraded run handling ----------------

def test_google_429_daily_quota_marks_run_degraded_without_blaming_businesses(db, settings, run, monkeypatch):
    """Test 10: HTTP 429 daily quota fails fast without retry storm, sets degraded=1, never marks closed."""
    calls = {"n": 0}
    class FakeResp:
        def __init__(self, code, text):
            self.status_code, self.text = code, text
        def json(self):
            return {}
    def fake_req(*a, **k):
        calls["n"] += 1
        return FakeResp(429, '{"error":{"code":429,"message":"Quota exceeded for quota metric GetPlaceRequest per day"}}')

    import bdagent.providers.base as pbase
    monkeypatch.setattr(pbase.httpx, "request", fake_req)
    monkeypatch.setattr(pbase.time, "sleep", lambda s: None)

    assert classify_http_error(429, "Quota exceeded for GetPlaceRequest per day") == "daily_quota"
    settings.google_key = "fake"
    gp = GooglePlacesProvider(settings)
    with pytest.raises(QuotaExceeded):
        gp.details("ChIJ_q1")
    assert calls["n"] == 1      # daily quota never retries

    # Full pipeline trips per-run circuit breaker across 2 google_places businesses
    class QuotaGoogle:
        name = "google_places"
        def __init__(self): self.det_calls = 0
        def available(self): return True
        def search(self, *a, **k):
            return [
                Candidate("google_places", "ChIJ_g1", "Garage One", lat=17.40, lng=78.40, address="Hyderabad"),
                Candidate("google_places", "ChIJ_g2", "Garage Two", lat=17.42, lng=78.42, address="Hyderabad"),
            ]
        def details(self, pid):
            self.det_calls += 1
            raise QuotaExceeded("place details HTTP 429: GetPlaceRequest per day")

    qg = QuotaGoogle()
    Pipeline(db, run, Deps(settings, discovery=[qg], google=qg, geocode=lambda x: BBOX)).run()
    assert qg.det_calls == 1    # tripped circuit breaker after first daily quota error
    run_row = db.one("SELECT degraded, degraded_reason FROM runs WHERE id=?", (run,))
    assert run_row["degraded"] == 1 and "quota" in run_row["degraded_reason"].lower()
    # Neither business is marked closed or falsely verified
    states = {r["state"] for r in db.q("SELECT state FROM scores WHERE run_id=?", (run,))}
    assert "verified_active" not in states and "likely_closed" not in states

    # Transient 503 DOES retry with backoff
    t_calls = {"n": 0}
    def fake_503(*a, **k):
        t_calls["n"] += 1
        return FakeResp(503, "upstream timeout") if t_calls["n"] == 1 else FakeResp(200, "ok")
    monkeypatch.setattr(pbase.httpx, "request", fake_503)
    assert http_request("GET", "https://example.com/", retries=2).status_code == 200
    assert t_calls["n"] == 2


# ---------------- 9. Outreach claim validation ----------------

def test_outreach_rejects_unsupported_claims_and_428_branches(db, settings, cfg, run):
    """Test 11 & 15: Outreach uses only verified facts; flags drafts containing unsupported services/numbers."""
    bid = _mk_verified_active(db, run, "RF Motors Honest", "ChIJ_rf_clean", phone="9848022222", add_work=True)
    # Contaminate evidence with third-party 428 branches + third-party directory service
    _mk_ev(db, bid, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rf",
           source_type="directory", provider="site", claim_type="branches", claim_value={"n": 428, "basis": "428+ Garages"})
    _mk_ev(db, bid, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rf",
           source_type="directory", provider="site", claim_type="services", claim_value="Detailing and polishing")
    p = Pipeline(db, run, Deps(settings))
    p.stage_verify(); p.stage_contacts(); p.stage_qualify(); p.stage_outreach()

    msgs = db.q("SELECT channel, body, status, review_notes FROM messages WHERE business_id=? AND run_id=?", (bid, run))
    assert msgs
    for m in msgs:
        assert "428" not in m["body"]
        assert "detailing and polishing" not in m["body"].lower()

    # Direct review guard flags unsupported numbers or unverified service names
    from bdagent.config import load_outreach_facts
    probs = outreach.review(
        "Human Archive works with Denting and painting shops across 428 locations. Reply STOP.",
        load_outreach_facts(), "email", {"1"}, allowed_services={"engine diagnostics and repair"}, cfg=cfg,
    )
    assert any("unexpected numbers" in x for x in probs)
    assert any("unsupported service claim" in x for x in probs)


# ---------------- 11. Retrospective read-only audit ----------------

def test_retrospective_audit_non_destructive(db, settings, run):
    """Retrospective audit flags contaminated URLs, contacts, 428 branches, duplicates, and missing activity without writes."""
    b1 = _mk_verified_active(db, run, "RF MOTORS CAR AND BIKE SERVICE CENTER", "ChIJ_rfa",
                             phone=None, website="https://okbike.in/garage.php?name=rf", add_activity=False)
    _mk_ev(db, b1, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rf",
           source_type="first_party_site", provider="site", claim_type="branches", claim_value={"n": 428, "basis": "428+ Garages"},
           quote="Bengaluru 428+ Garages")
    _mk_ev(db, b1, run, source_name="site:okbike.in", source_url="https://okbike.in/garage.php?name=rf",
           source_type="first_party_site", provider="site", claim_type="email", claim_value="support@okbike.in")
    b2 = _mk_verified_active(db, run, "VehicleFix", "ChIJ_vfx", phone=None,
                             website="https://www.tavily.com/knowledge/company/ZUv4", add_activity=False)
    # Seed pre-fix style ranked rows
    for rank_i, bid in enumerate((b1, b2), start=1):
        db.x("INSERT INTO scores(business_id,run_id,suitability,confidence,contact,feasibility,total,rank,priority,state,p_live,p_closed,detail_json,computed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (bid, run, 50, 50, 50, 50, 50.0, rank_i, "Medium", "likely_active", 0.7, 0.0, "{}", now()))
    db.x("INSERT INTO provider_usage(ts,run_id,provider,op,units,est_cost_usd,ok,error) VALUES(?,?,?,?,?,?,?,?)",
         (now(), run, "google_places", "details", 1, 0.032, 0, "place details HTTP 429: GetPlaceRequest per day"))

    ev_before = db.one("SELECT COUNT(*) c FROM evidence")["c"]
    score_before = db.one("SELECT rank, state FROM scores WHERE business_id=? AND run_id=?", (b1, run))

    rep = audit_mod.audit_run(db, run)
    assert rep["read_only"] is True
    assert rep["original"]["ranked_top_count"] == 2
    assert rep["recalculated"]["original_top50_survived"] == 0
    assert rep["findings"]["contaminated_websites_count"] == 2
    assert len(rep["findings"]["unsupported_branches"]) == 1
    assert rep["findings"]["degraded_by_provider_failures"] is True
    assert db.one("SELECT COUNT(*) c FROM evidence")["c"] == ev_before
    assert dict(db.one("SELECT rank, state FROM scores WHERE business_id=? AND run_id=?", (b1, run))) == dict(score_before)


def test_rejected_website_evidence_isolated_and_non_iso_dates_and_calendar_ignored(db, settings, cfg, run):
    """Historical claims from a rejected website domain cannot qualify the business; calendar widgets are not activity."""
    from bdagent.evidence import _p, valid_evidence_for

    assert _p("November 21, 2026").date().isoformat() == "2026-11-21"
    assert _p("16 Sept 2026").date().isoformat() == "2026-09-16"

    cal_page = page("Best Service Studio. Available Appointments on December 5, 2026 9:30 am. Copyright 2026.", url="https://shop.example.in/")
    cal_claims = extract_rules(cal_page, cfg["task_categories"], cfg["category_keywords"], [], first_party=True, biz_name="Test")
    assert not any(c["claim_type"] == "recent_activity" for c in cal_claims)

    bid = _mk_verified_active(db, run, "Wrong Site Garage", "ChIJ_ws", phone="9848099999", add_work=False, add_activity=False)
    # Contaminate evidence with first_party_site rows from wrong domain, then mark that domain rejected
    _mk_ev(db, bid, run, source_name="site:wrong.in", source_url="https://wrong.in/services/",
           source_type="first_party_site", provider="site", claim_type="services", claim_value="Engine diagnostics and repair")
    _mk_ev(db, bid, run, source_name="site:wrong.in", source_url="https://wrong.in/blog/",
           source_type="first_party_site", provider="site", claim_type="recent_activity",
           claim_value="blog post", published_at=DAYS_AGO_10)
    db.x("INSERT INTO website_candidates(business_id,run_id,url,domain,source_provider,status,reason,signals_json,observed_at) VALUES(?,?,?,?,?,?,?,?,?)",
         (bid, run, "https://wrong.in/", "wrong.in", "stored", "rejected", "identity_mismatch:conflicting_phone_on_site", "{}", now()))
    db.x("UPDATE businesses SET website_status='rejected' WHERE id=?", (bid,))

    filtered = valid_evidence_for(db, bid)
    assert not any(e["claim_type"] == "recent_activity" for e in filtered)
    p = Pipeline(db, run, Deps(settings))
    p.stage_verify(); p.stage_contacts(); p.stage_qualify()
    sc = db.one("SELECT qualified, rank, state FROM scores WHERE business_id=? AND run_id=?", (bid, run))
    assert sc["qualified"] == 0 and sc["rank"] is None and sc["state"] != "verified_active"


def test_directory_aggregate_excluded_and_word_boundary_and_brand_comparison_ignored(db, settings, cfg, run):
    """directory-aggregate cannot inflate P(live) to verified_active; 'engineered' and brand comparison guides are ignored."""
    from datetime import datetime, timedelta, timezone
    from bdagent import verify
    from bdagent.evidence import valid_evidence_for

    days_ago_180 = (datetime.now(timezone.utc) - timedelta(days=180)).date().isoformat()

    # Word-boundary & generic brand-comparison blog rejection
    seo_page = page(
        "Engineered specifically for Indian roads. "
        "22 Jun 2026 Read Brand Guide 6 min read STEK vs LLumar Brand Comparison.",
        url="https://ppfshop.example.in/blog",
    )
    claims = extract_rules(seo_page, cfg["task_categories"], cfg["category_keywords"], [], first_party=True, biz_name="Auto Grid")
    assert not any(c["claim_type"] == "services" and c["value"] == "Engine diagnostics and repair" for c in claims)
    assert not any(c["claim_type"] == "recent_activity" for c in claims)

    # directory-aggregate excluded when authoritative groups exist (must not inflate P(live) >= 0.60)
    bid, _ = upsert_candidate(
        db, run, cand("PPF Studio Test", "ChIJ_ppf", phone="9900011223", website="https://ppfstudio.in/",
                      provider="google_places", address="Kondapur, Hyderabad"),
        city="Hyderabad", area="Kondapur", industry="Repair and Servicing", sub_industry="garages",
    )
    db.x("UPDATE businesses SET website_status='validated' WHERE id=?", (bid,))
    _mk_ev(db, bid, run, source_name="google_places", source_url="https://maps.google.com/?cid=123",
           source_type="provider_api", provider="google_places", claim_type="exists", claim_value="listed", confidence=0.6)
    _mk_ev(db, bid, run, source_name="site:ppfstudio.in", source_url="https://ppfstudio.in/blog",
           source_type="first_party_site", provider="site", claim_type="recent_activity",
           claim_value="blog post", published_at=days_ago_180, confidence=0.55)
    a_before = verify.assess(valid_evidence_for(db, bid))
    assert a_before["p_live"] < 0.60
    assert a_before["state"] == "likely_active"

    _mk_ev(db, bid, run, source_name="search:serper", source_url="https://www.justdial.com/Hyderabad/ppf-studio",
           source_type="directory", provider="serper", claim_type="exists", claim_value="directory match", confidence=0.6)
    _mk_ev(db, bid, run, source_name="search:serper", source_url="https://www.facebook.com/ppfstudiohyd",
           source_type="directory", provider="serper", claim_type="exists", claim_value="directory match", confidence=0.6)

    a_after = verify.assess(valid_evidence_for(db, bid))
    assert "directory-aggregate" not in a_after["pos_groups"]
    assert any("directory-aggregate excluded" in n for n in a_after["notes"])
    assert a_after["p_live"] == a_before["p_live"] < 0.60
    assert a_after["state"] == "likely_active"


def test_relative_dates_and_strict_social_attribution():
    """Relative Serper ages <=11m parse cleanly; '1 year ago', foreign cities, /popular/, and cross-brand hits are blocked."""
    from datetime import datetime, timezone
    from bdagent.evidence import _p
    from bdagent.pipeline import _attributable_activity_date

    ref = datetime(2026, 12, 5, tzinfo=timezone.utc)
    assert _p("2 months ago", ref=ref).date().isoformat() == "2026-10-06"
    assert _p("3 weeks ago", ref=ref).date().isoformat() == "2026-11-14"
    assert _p("1 year ago", ref=ref) is None
    assert _p("2 years ago", ref=ref) is None

    b_vfx = {"name": "VehicleFix", "city": "Hyderabad", "website": "https://www.vehiclefix.in/", "phone_norm": "8019224740"}
    assert _attributable_activity_date(b_vfx, {
        "url": "https://www.instagram.com/reel/Dfj90f1AAri/",
        "title": "Quietly performing open-heart surgery",
        "snippet": "VehicleFix, Hyderabad Call / WhatsApp: +91 80192 24740 Website: www.vehiclefix.in",
        "date": "3 weeks ago",
    }, "Hyderabad", 37) is not None

    b_as = {"name": "AS Motors", "city": "Hyderabad", "website": "https://asmotorsport.in", "phone_norm": "9700377486"}
    as_dt = _attributable_activity_date(b_as, {
        "url": "https://www.instagram.com/reel/DXy5aNwB8o9/",
        "title": "In for a full round of work",
        "snippet": '41 likes - asmotorsport.in on May 1, 2026: "General service done"',
        "date": None,
    }, "Hyderabad", 10)
    assert as_dt is not None and as_dt.date().isoformat() == "2026-05-01"

    # Blocks Karachi foreign-city mismatch, /popular/ noise, and generic Car Care -> AR Car Experts cross-attribution
    b_at = {"name": "AUTO-TECH MOTORS MULTI BRAND", "city": "Hyderabad", "website": "https://autotechmotors.co.in/", "phone_norm": "9100001111"}
    assert _attributable_activity_date(b_at, {
        "url": "https://www.instagram.com/autotechmotors1/",
        "title": "Autotech Motors (@autotechmotors1)",
        "snippet": "Karachi, Pakistan. Workshop",
        "date": "1 month ago",
    }, "Hyderabad", 90) is None

    assert _attributable_activity_date(b_vfx, {
        "url": "https://www.instagram.com/popular/vehiclefix/",
        "title": "VehicleFix Hyderabad",
        "snippet": "VehicleFix Hyderabad",
        "date": "1 month ago",
    }, "Hyderabad", 95) is None

    b_cc = {"name": "Car Care Multibrand", "city": "Hyderabad", "website": "https://carcarehyd.com/", "phone_norm": "9888877777"}
    assert _attributable_activity_date(b_cc, {
        "url": "https://arcarexperts.com/blog",
        "title": "AR Car Experts - Car Repair Hyderabad",
        "snippet": "AR Car Experts Hyderabad Phone: 9111122222",
        "date": "1 month ago",
    }, "Hyderabad", 85) is None
