import json, pytest
from datetime import datetime, timedelta, timezone
from bdagent.pipeline import Pipeline, Deps, Cancelled
from bdagent import sender, followup, export as export_mod
from bdagent.fetcher import Page
from bdagent.providers.base import Candidate, ProviderError
from conftest import cand, page, SITE_HTML

BBOX = (17.3, 78.3, 17.5, 78.5)

class FakeDiscovery:
    name = "osm"
    def __init__(self, cands, fail_first=False): self.cands, self.fail_first, self.calls = cands, fail_first, 0
    def available(self): return True
    def search(self, bbox, query=None, locality=None):
        self.calls += 1
        if self.fail_first and self.calls == 1: raise ProviderError("overpass 502")
        return list(self.cands)

class FakeGoogle:
    name = "google_places"
    def __init__(self, status="OPERATIONAL", review_days=15): self.status, self.review_days = status, review_days
    def available(self): return True
    def search(self, bbox, query, locality=None):
        return [Candidate("google_places", "ChIJ_sai", "Sri Sai Automobiles", address="Kondapur", lat=17.4601, lng=78.3601,
                          url="https://www.google.com/maps/place/?q=place_id:ChIJ_sai", extra={"businessStatus": self.status}),
                Candidate("google_places", "ChIJ_raju", "Raju Motors Garage", address="Kondapur", lat=17.40, lng=78.45,
                          url="https://www.google.com/maps/place/?q=place_id:ChIJ_raju", extra={"businessStatus": self.status}),
                Candidate("google_places", "ChIJ_gone", "Gone Garage", address="Madhapur", lat=17.45, lng=78.39,
                          url="https://www.google.com/maps/place/?q=place_id:ChIJ_gone", extra={"businessStatus": "CLOSED_PERMANENTLY"})]
    def details(self, pid):
        if pid == "ChIJ_gone": return {"businessStatus": "CLOSED_PERMANENTLY", "googleMapsUri": "https://maps.google/x"}
        d = (datetime.now(timezone.utc) - timedelta(days=self.review_days)).isoformat()
        if pid == "ChIJ_raju":
            return {"businessStatus": self.status, "nationalPhoneNumber": "090000 11111", "websiteUri": "https://rajumotors.example.in/",
                    "userRatingCount": 14, "reviews": [{"publishTime": d}], "googleMapsUri": "https://maps.google/raju"}
        return {"businessStatus": self.status, "nationalPhoneNumber": "098480 12345", "websiteUri": "https://srisaiauto.example.in/",
                "userRatingCount": 120, "reviews": [{"publishTime": d}], "googleMapsUri": "https://maps.google/sai"}

def fake_fetch(url):
    if "srisaiauto" in url: return page(SITE_HTML)
    if "rajumotors" in url: return page("Raju Motors Garage Kondapur Hyderabad - Car Repair and Brake Service. Call 9000011111.", url=url, title="Raju Motors Garage")
    return Page(url, 0, "", "", [], None, ok=False, error="ConnectError")

CANDS = [
    cand("Sri Sai Auto Care", "node/1", phone="098480 12345", website="https://srisaiauto.example.in/"),
    cand("Raju Motors Garage", "node/2", phone="9000011111", lat=17.40, lng=78.45),
    cand("Raju Motors", "node/3", phone="+91 90000 11111", lat=17.4001, lng=78.4501),      # duplicate of node/2
    cand("Dead Link Auto", "node/4", phone="9000022222", website="https://dead.example.in", lat=17.38, lng=78.40),
    cand("Mahindra First Choice Wheels", "node/5", phone="9000033333", lat=17.36, lng=78.38),
]

def deps(settings, discovery, google=None):
    return Deps(settings, discovery=[discovery] + ([google] if google else []), google=google, fetch=fake_fetch,
                geocode=lambda p: BBOX)

def make(db, settings, run, disc, google=None):
    return Pipeline(db, run, deps(settings, disc, google))

def test_end_to_end_with_mocks(db, settings, run):
    p = make(db, settings, run, FakeDiscovery(CANDS), FakeGoogle())
    p.run()
    st = db.one("SELECT status FROM runs WHERE id=?", (run,))["status"]
    assert st == "complete"
    assert db.one("SELECT COUNT(*) c FROM businesses")["c"] >= 5
    rows = {r["name"]: r for r in db.q("SELECT s.*, b.name FROM scores s JOIN businesses b ON b.id=s.business_id WHERE s.run_id=?", (run,))}
    sai = next(r for n, r in rows.items() if n.startswith("Sri Sai"))
    assert sai["state"] == "verified_active" and sai["rank"] == 1 and sai["priority"] == "High"      # osm + google + site + dated review
    assert rows["Gone Garage"]["state"] == "likely_closed" and rows["Gone Garage"]["rank"] is None   # single closure signal, no phone => not rejected, not ranked
    assert "Raju Motors Garage" in rows and "Raju Motors" not in rows                               # duplicate merged
    assert rows["Dead Link Auto"]["state"] != "likely_closed"                                        # dead site is not closure
    chain = rows["Mahindra First Choice Wheels"]
    assert chain["feasibility"] < rows["Raju Motors Garage"]["feasibility"]                          # chain penalised
    # every tag points at real evidence
    ids = {r["id"] for r in db.q("SELECT id FROM evidence")}
    for t in db.q("SELECT evidence_ids FROM tags"): assert set(json.loads(t["evidence_ids"])) <= ids
    # drafts exist only for ranked leads; none sent
    assert db.one("SELECT COUNT(*) c FROM messages WHERE status NOT IN ('drafted','flagged')")["c"] == 0
    # google review text is never stored; only derived date claim
    assert not any("review text" in (r["quote"] or "") for r in db.q("SELECT quote FROM evidence"))
    ev = [r["claim_value"] for r in db.q("SELECT claim_value FROM evidence WHERE claim_type='recent_activity'")]
    assert ev and "newest Google review dated" in ev[0]

def test_provider_failure_recorded_and_run_continues(db, settings, run, monkeypatch):
    import bdagent.pipeline as pl
    monkeypatch.setattr(pl.time, "sleep", lambda s: None)
    d = FakeDiscovery(CANDS)
    d.search = lambda *a, **k: (_ for _ in ()).throw(ProviderError("overpass 502"))
    make(db, settings, run, d).run()
    assert db.one("SELECT COUNT(*) c FROM run_tasks WHERE status='failed'")["c"] >= 1
    assert any("failed" in e["message"] for e in db.q("SELECT message FROM events WHERE level='error'"))
    assert db.one("SELECT status FROM runs WHERE id=?", (run,))["status"] == "complete"    # zero businesses, honest empty result
    assert db.one("SELECT COUNT(*) c FROM scores")["c"] == 0                                # no fabricated rows

def test_resume_after_interruption_no_duplicates_no_lost_work(db, settings, run, monkeypatch):
    import bdagent.pipeline as pl
    monkeypatch.setattr(pl.time, "sleep", lambda s: None)
    p = make(db, settings, run, FakeDiscovery(CANDS), FakeGoogle())
    calls = {"n": 0}
    orig = p.research_one
    def crash(b):
        calls["n"] += 1
        if calls["n"] == 3: p.cancel.set()      # simulate interruption mid-research
        return orig(b)
    p.research_one = crash
    p.run()
    assert db.one("SELECT status FROM runs WHERE id=?", (run,))["status"] == "cancelled"
    done_before = db.one("SELECT COUNT(*) c FROM run_businesses WHERE researched=1")["c"]
    n_biz, n_ev = db.one("SELECT COUNT(*) c FROM businesses")["c"], db.one("SELECT COUNT(*) c FROM evidence")["c"]
    assert 0 < done_before < n_biz
    d2 = FakeDiscovery(CANDS)
    p2 = make(db, settings, run, d2, FakeGoogle()); p2.run()
    assert db.one("SELECT status FROM runs WHERE id=?", (run,))["status"] == "complete"
    assert d2.calls == 0                                         # completed discovery tasks are not repeated
    assert db.one("SELECT COUNT(*) c FROM businesses")["c"] == n_biz
    assert db.one("SELECT COUNT(*) c FROM run_businesses WHERE researched=1")["c"] == n_biz
    assert db.one("SELECT COUNT(*) c FROM scores WHERE rank IS NOT NULL")["c"] >= 2

def test_rerun_new_run_reuses_recent_research(db, settings, run):
    make(db, settings, run, FakeDiscovery(CANDS)).run()
    n_ev = db.one("SELECT COUNT(*) c FROM evidence")["c"]
    from bdagent.db import new_id, now
    r2 = new_id("run")
    db.x("INSERT INTO runs(id,industry,sub_industry,city,target,params_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
         (r2, "x", "y", "Hyderabad", 5, json.dumps({"industry_key": "car_garage"}), "queued", now(), now()))
    make(db, settings, r2, FakeDiscovery(CANDS)).run()
    assert db.one("SELECT COUNT(*) c FROM businesses")["c"] == 4                     # no duplicate businesses
    assert db.one("SELECT COUNT(*) c FROM evidence")["c"] == n_ev                    # already-researched businesses not re-researched

# ---------------- outreach, allowlist, follow-ups ----------------
@pytest.fixture
def done(db, settings, run):
    make(db, settings, run, FakeDiscovery(CANDS), FakeGoogle()).run()
    top = db.one("SELECT business_id FROM scores WHERE run_id=? AND rank=1", (run,))["business_id"]
    return top

@pytest.fixture
def mailer(tmp_path):
    return sender.OutboxMailer(tmp_path)

def msg(db, run, bid, channel="email", seq=0):
    return db.one("SELECT * FROM messages WHERE business_id=? AND run_id=? AND channel=? AND sequence=?", (bid, run, channel, seq))

def test_drafts_use_evidence_and_pass_review(db, run, done):
    m = msg(db, run, done)
    assert m["status"] == "drafted" and "Ramesh" in m["body"] and "engine diagnostics" in m["body"].lower()
    assert "6 service bays" in m["body"] and "compensated for the hours that are recorded" in m["body"]
    import re; assert not re.search(r"₹|rs\.? ?\d|per hour|\$", m["body"], re.I)       # no invented pay
    for ch in ("linkedin_note", "linkedin_dm", "call_script", "whatsapp"): assert msg(db, run, done, ch)
    assert len(msg(db, run, done, "linkedin_note")["body"]) <= 300

def test_review_flags_compensation_amounts():
    from bdagent.outreach import review
    from bdagent.config import load_outreach_facts
    probs = review("Human Archive pays ₹400 per hour. Reply STOP.", load_outreach_facts(), "email", set())
    assert any("forbidden" in p for p in probs)

def test_cannot_send_unapproved(db, settings, run, done, mailer):
    m = msg(db, run, done)
    with pytest.raises(sender.SendRefused): sender.send_test(db, settings, mailer, m["id"], "qa-inbox@example.com")

def test_allowlist_blocks_real_prospects_programmatically(db, settings, run, done, mailer):
    m = msg(db, run, done); sender.approve(db, m["id"])
    for bad in ["care@srisaiauto.example.in", "owner@gmail.com", "someone@srisaiauto.example.in", "", "not-an-email"]:
        with pytest.raises(sender.SendRefused): sender.send_test(db, settings, mailer, m["id"], bad)
    assert msg(db, run, done)["status"] == "approved"                     # nothing sent, state unchanged
    assert list(mailer.out.glob("*.json")) == []
    # even if someone mistakenly puts the prospect's own address on the allowlist, the prospect guard refuses
    settings.test_recipients.append("care@srisaiauto.example.in")
    with pytest.raises(sender.SendRefused): sender.send_test(db, settings, mailer, m["id"], "care@srisaiauto.example.in")

def test_send_flow_duplicate_prevention_and_followup_schedule(db, settings, run, done, mailer):
    m = msg(db, run, done); sender.approve(db, m["id"])
    r = sender.send_test(db, settings, mailer, m["id"], "QA-Inbox@example.com")
    assert r["delivery"] == "simulated" and followup.get_state(db, run, done) == "sent"
    sent = json.loads(next(mailer.out.glob("*.json")).read_text())
    assert sent["to"] == "QA-Inbox@example.com" and sent["subject"].startswith("[TEST") and "NOT contacted" in sent["body"]
    with pytest.raises(sender.SendRefused): sender.send_test(db, settings, mailer, m["id"], "qa-inbox@example.com")    # no double-send
    assert len(list(mailer.out.glob("*.json"))) == 1
    assert [j["seq"] for j in db.q("SELECT seq FROM followup_jobs WHERE business_id=?", (done,))] == [1, 2]
    # duplicate intro for same (business, channel, seq) is impossible at DB level
    from bdagent.db import new_id
    cur = db.x("INSERT OR IGNORE INTO messages(id,business_id,run_id,channel,kind,sequence,body,status,created_at) VALUES(?,?,?,?,?,0,'x','drafted','t')", (new_id("m"), done, run, "email", "intro"))
    assert cur.rowcount == 0

def _send(db, settings, run, bid, mailer):
    m = msg(db, run, bid); sender.approve(db, m["id"]); sender.send_test(db, settings, mailer, m["id"], "qa-inbox@example.com"); return msg(db, run, bid)

def test_followup_tick_drafts_when_due_and_needs_approval(db, settings, run, done, mailer):
    m = _send(db, settings, run, done, mailer)
    assert followup.tick(db, settings) == []                               # not due yet
    later = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat(timespec="seconds")
    made = followup.tick(db, settings, at=later)
    assert len(made) == 1 and followup.get_state(db, run, done) == "followup_due"
    f = db.one("SELECT * FROM messages WHERE id=?", (made[0],))
    assert f["status"] == "drafted" and f["kind"] == "followup" and f["sequence"] == 1
    assert followup.tick(db, settings, at=later) == []                     # idempotent

def test_reply_detected_and_cancels_followups(db, settings, run, done, mailer):
    m = _send(db, settings, run, done, mailer)
    (mailer.inb / "r1.json").write_text(json.dumps({"message_id": "<reply1@x>", "in_reply_to": m["provider_msg_id"], "from": "qa-inbox@example.com", "body": "Sounds interesting, call me tomorrow."}))
    (mailer.inb / "stray.json").write_text(json.dumps({"message_id": "<s@x>", "in_reply_to": "<unknown@x>", "body": "hi"}))
    r = sender.poll_replies(db, settings, mailer)
    assert r == {"new_replies": 1, "unmatched": 1}
    assert followup.get_state(db, run, done) == "replied"
    assert {j["status"] for j in db.q("SELECT status FROM followup_jobs WHERE business_id=?", (done,))} == {"cancelled"}
    assert sender.poll_replies(db, settings, mailer)["new_replies"] == 0   # polling twice does not double-count
    later = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(timespec="seconds")
    assert followup.tick(db, settings, at=later) == []                     # no follow-up after reply

def test_opt_out_is_sticky_and_cancels(db, settings, run, done, mailer):
    m = _send(db, settings, run, done, mailer)
    followup.record_reply(db, settings, message_id=m["id"], provider_msg_id="p1", sender="x", body="Please STOP emailing me")
    assert followup.get_state(db, run, done) == "opted_out"
    followup.record_reply(db, settings, message_id=m["id"], provider_msg_id="p2", sender="x", body="actually yes, call me")
    assert followup.get_state(db, run, done) == "opted_out"
    assert db.one("SELECT COUNT(*) c FROM followup_jobs WHERE status='pending'")["c"] == 0

def test_bounce_and_invalid_transition_and_manual_override(db, settings, run, done, mailer):
    m = _send(db, settings, run, done, mailer)
    followup.record_reply(db, settings, message_id=m["id"], provider_msg_id="b1", sender="mailer-daemon", body="delivery failed", is_bounce=True)
    assert followup.get_state(db, run, done) == "bounced"
    with pytest.raises(followup.InvalidTransition): followup.set_state(db, run, done, "approved", "agent")
    followup.set_state(db, run, done, "completed", "human-override", force=True)
    assert db.one("SELECT 1 FROM audit_events WHERE action='state_change' AND detail LIKE '%forced\": true%'")

def test_linkedin_is_manual_only(db, settings, run, done, mailer):
    ln = msg(db, run, done, "linkedin_dm"); sender.approve(db, ln["id"])
    with pytest.raises(sender.SendRefused): sender.send_test(db, settings, mailer, ln["id"], "qa-inbox@example.com")
    sender.mark_manual_sent(db, ln["id"])
    assert msg(db, run, done, "linkedin_dm")["delivery"] == "manual"

# ---------------- export ----------------
def test_export_format_honesty_and_no_padding(db, settings, run, done):
    rows = export_mod.build_rows(db, run)
    assert 1 <= len(rows) < 50                                              # target is 5 here; never padded
    assert len(rows) <= 5
    hdr = export_mod.COLUMNS; assert len(hdr) == 15 and hdr[0] == "Rank" and hdr[-1] == "Edited by hand"
    r = dict(zip(hdr, rows[0]))
    assert r["Rank"] == 1 and "Sri Sai" in r["Company name and website"] and "srisaiauto.example.in" in r["Company name and website"]
    assert "ESTIMATE" in r["Estimated hands-on workers"]
    assert "Ramesh Reddy" in r["Person to contact"] and "[verified]" in r["Person to contact"]
    assert r["Checked by you"] == "No" and r["Edited by hand"] == "No" and r["Priority"] == "High"
    assert r["First channel"] == "Email" and r["Opening email / DM"].startswith("Subject:")
    assert all(len(row) == 15 for row in rows)
    # sparse rows say unknown rather than invent
    sparse = [dict(zip(hdr, x)) for x in export_mod.build_rows(db, run) if "Raju" in x[1]]
    assert sparse and "Unknown" in sparse[0]["Estimated hands-on workers"] and "Not identified" in sparse[0]["Person to contact"]
    assert "assumed 1; not confirmed" in sparse[0]["City and number of sites"]
    # hand edits are flagged
    bid = db.one("SELECT id FROM businesses WHERE name='Raju Motors Garage'")["id"]
    db.x("UPDATE businesses SET overrides_json=?, human_checked=1 WHERE id=?", (json.dumps({"Estimated hands-on workers": "8 (phoned owner)"}), bid))
    r2 = [dict(zip(hdr, x)) for x in export_mod.build_rows(db, run) if "Raju" in x[1]][0]
    assert r2["Edited by hand"] == "Yes" and r2["Checked by you"] == "Yes" and r2["Estimated hands-on workers"].startswith("8")
    csv_text = export_mod.to_csv(export_mod.build_rows(db, run)); assert csv_text.splitlines()[0].startswith("Rank,")
