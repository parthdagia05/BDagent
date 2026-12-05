"""Acceptance tests proving strict isolation between DEMO (Delhi) and ASSESSMENT (Hyderabad)."""
import json
from fastapi.testclient import TestClient
from bdagent import api as api_mod
from bdagent import export as export_mod
from bdagent.db import Database, now, new_id
from bdagent.evidence import add_evidence
from bdagent.normalize import is_aggregator, is_directory_or_portal
from bdagent.pipeline import Deps, Pipeline
from conftest import cand, page, SITE_HTML


def _seed_env_run(db: Database, settings, *, city: str, env: str, name: str, ref: str, phone: str, site: str):
    from bdagent.config import load_industries
    inds = load_industries()
    ind = inds["car_garage"]
    rid = new_id("run")
    db.x(
        "INSERT INTO runs(id,industry,sub_industry,city,locality,target,params_json,status,created_at,updated_at,environment) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (rid, ind["industry"], ind["sub_industry"], city, None, 10,
         json.dumps({"industry_key": "car_garage", "city": city, "target": 10, "environment": env}),
         "queued", now(), now(), env),
    )
    class FakeDisc:
        name = "osm"
        def available(self): return True
        def search(self, *a, **k):
            return [cand(name, ref, phone=phone, website=site, address=f"Industrial Area, {city}")]
    fresh = (
        f"{name} - Multi brand car workshop {city}\n"
        f"Welcome to {name}, an independent multi-brand car workshop in Industrial Area, {city}.\n"
        f"Services: engine overhaul, brake and suspension repair, AC service, denting and painting.\n"
        f"Call us: +91 {phone}. Email: owner@{site.split('//')[1].strip('/')}\n"
        f"{name} service post published 2026-11-18: Multi-brand diagnostics completed in {city}."
    )
    deps = Deps(settings, discovery=[FakeDisc()], fetch=lambda u: page(fresh, url=site, title=name), geocode=lambda p: (28.5, 77.1, 28.7, 77.3))
    Pipeline(db, rid, deps, inds).run()
    return rid


def test_delhi_demo_and_hyderabad_assessment_strictly_isolated(tmp_path, monkeypatch):
    tdb = Database(str(tmp_path / "iso.sqlite"))
    monkeypatch.setattr(api_mod, "db", tdb)
    monkeypatch.setattr(api_mod.settings, "db_path", str(tmp_path / "iso.sqlite"))
    monkeypatch.setattr(api_mod, "mailer", api_mod.sender.OutboxMailer(tmp_path))
    client = TestClient(api_mod.app)

    hyd_rid = _seed_env_run(
        tdb, api_mod.settings, city="Hyderabad", env="assessment",
        name="Hyderabad Star Garage", ref="hyd_node_1", phone="9848011122", site="https://hydstar.example.in/",
    )
    del_rid = _seed_env_run(
        tdb, api_mod.settings, city="Delhi", env="demo",
        name="Delhi Capital Workshop", ref="del_node_1", phone="9811022233", site="https://delhicap.example.in/",
    )

    # 1. Runs list is strictly scoped per environment
    demo_runs = client.get("/api/runs?env=demo").json()
    ass_runs = client.get("/api/runs?env=assessment").json()
    assert [r["id"] for r in demo_runs] == [del_rid]
    assert [r["id"] for r in ass_runs] == [hyd_rid]

    # 2. Overview KPIs and top opportunities never cross environments
    ov_demo = client.get("/api/overview?env=demo").json()
    ov_ass = client.get("/api/overview?env=assessment").json()
    assert ov_demo["environment"] == "demo" and ov_ass["environment"] == "assessment"
    assert ov_demo["kpis"]["discovered"] == 1 and ov_ass["kpis"]["discovered"] == 1
    assert [x["name"] for x in ov_demo["top_opportunities"]] == ["Delhi Capital Workshop"]
    assert [x["name"] for x in ov_ass["top_opportunities"]] == ["Hyderabad Star Garage"]

    # 3. Cross-environment run access and exports are blocked
    assert client.get(f"/api/runs/{hyd_rid}?env=demo").status_code == 404
    assert client.get(f"/api/runs/{del_rid}?env=assessment").status_code == 404
    assert client.get(f"/api/runs/{hyd_rid}/export.csv?env=demo").status_code == 404
    assert client.get(f"/api/runs/{del_rid}/export.csv?env=assessment").status_code == 404

    # 4. Exports contain only records from their respective environments
    del_csv = client.get(f"/api/runs/{del_rid}/export.csv?env=demo").text
    hyd_csv = client.get(f"/api/runs/{hyd_rid}/export.csv?env=assessment").text
    assert "Delhi Capital Workshop" in del_csv and "Hyderabad Star Garage" not in del_csv
    assert "Hyderabad Star Garage" in hyd_csv and "Delhi Capital Workshop" not in hyd_csv

    # 5. Cannot create Hyderabad run in demo or Delhi run in assessment
    r_bad1 = client.post("/api/runs", json={"industry_key": "car_garage", "city": "Hyderabad", "environment": "demo"})
    r_bad2 = client.post("/api/runs", json={"industry_key": "car_garage", "city": "Delhi", "environment": "assessment"})
    assert r_bad1.status_code == 400 and r_bad2.status_code == 400

    # 6. No outreach messages sent
    assert tdb.one("SELECT COUNT(*) c FROM messages WHERE sent_at IS NOT NULL")["c"] == 0
    assert tdb.one("SELECT COUNT(*) c FROM messages WHERE run_id=?", (del_rid,))["c"] >= 1

    # 7. Demo reset clears ONLY Delhi demo records and leaves Hyderabad + append-only evidence untouched
    hyd_ev_before = tdb.one("SELECT COUNT(*) c FROM evidence WHERE run_id=?", (hyd_rid,))["c"]
    hyd_score_before = dict(tdb.one("SELECT * FROM scores WHERE run_id=?", (hyd_rid,)))
    res_reset = client.post("/api/demo/reset")
    assert res_reset.status_code == 200 and res_reset.json()["cleared_runs"] == 1

    assert client.get("/api/runs?env=demo").json() == []
    assert client.get("/api/overview?env=demo").json()["kpis"]["discovered"] == 0
    assert [r["id"] for r in client.get("/api/runs?env=assessment").json()] == [hyd_rid]
    assert tdb.one("SELECT COUNT(*) c FROM evidence WHERE run_id=?", (hyd_rid,))["c"] == hyd_ev_before
    assert dict(tdb.one("SELECT * FROM scores WHERE run_id=?", (hyd_rid,))) == hyd_score_before
    assert "Hyderabad Star Garage" in client.get(f"/api/runs/{hyd_rid}/export.csv?env=assessment").text


def test_newly_detected_directory_classifieds_domains_blocked():
    assert is_directory_or_portal("https://www.bizcomnetwork.co.in/ad/5747/dilip-car-mechanic-247")
    assert is_directory_or_portal("https://in.shoogle.net/india/delhi/taaj-automobiles/")
    assert is_directory_or_portal("https://www.cybo.com/IN-biz/jaimaamotors-multi-brand-workshop")
    assert is_aggregator("bizcomnetwork.co.in") and is_aggregator("in.shoogle.net") and is_aggregator("cybo.com")


def test_stage_by_stage_demo_api_and_dependency_enforcement(tmp_path, monkeypatch):
    """Verify UI demo buttons trigger real backend stages sequentially without auto-running or touching Hyderabad."""
    tdb = Database(str(tmp_path / "stage_demo.sqlite"))
    monkeypatch.setattr(api_mod, "db", tdb)
    monkeypatch.setattr(api_mod.settings, "db_path", str(tmp_path / "stage_demo.sqlite"))
    monkeypatch.setattr(api_mod, "mailer", api_mod.sender.OutboxMailer(tmp_path))

    # Seed untouched Hyderabad assessment run first
    hyd_rid = _seed_env_run(
        tdb, api_mod.settings, city="Hyderabad", env="assessment",
        name="Hyderabad Star Garage", ref="hyd_node_stage", phone="9848011122", site="https://hydstar.example.in/",
    )
    hyd_ev_before = tdb.one("SELECT COUNT(*) c FROM evidence WHERE run_id=?", (hyd_rid,))["c"]

    class FakeDisc:
        name = "osm"
        def available(self): return True
        def search(self, *a, **k):
            return [
                cand("Capital Multi Brand Workshop", "del_1", phone="9811012345", website="https://capitalauto.example.in/", address="Okhla, Delhi"),
                cand("Bad Directory Garage", "del_2", phone="9811099999", website="https://www.bizcomnetwork.co.in/ad/123/bad", address="Okhla, Delhi"),
            ]

    fresh = (
        "Capital Multi Brand Workshop - Multi brand car workshop Delhi\n"
        "Engine overhaul, brake and suspension repair, AC service in Okhla, Delhi.\n"
        "Call us: +91 98110 12345. Email: desk@capitalauto.example.in\n"
        "Service update published 2026-11-22: Diagnostics bay live."
    )
    from bdagent.config import load_industries
    inds = load_industries()
    def fake_make_pipeline(run_id):
        deps = Deps(
            api_mod.settings, discovery=[FakeDisc()],
            fetch=lambda u: page(fresh, url=u, title="Capital Multi Brand Workshop"),
            geocode=lambda p: (28.52, 77.26, 28.56, 77.30),
        )
        return Pipeline(tdb, run_id, deps, inds)
    monkeypatch.setattr(api_mod, "_make_pipeline", fake_make_pipeline)

    client = TestClient(api_mod.app)

    # 1. Start Delhi Demo Run does NOT auto-run discovery
    r_start = client.post("/api/demo/start", json={"locality": "Okhla", "target": 10})
    assert r_start.status_code == 200 and r_start.json()["status"] == "ready"
    del_rid = r_start.json()["id"]
    assert client.get(f"/api/runs/{del_rid}/businesses?env=demo").json() == []

    # 2. Out-of-order stage execution is blocked cleanly with exact dependency explanation
    bad_order = client.post(f"/api/runs/{del_rid}/stages/verify_websites?env=demo&sync=true")
    assert bad_order.status_code == 400 and "discover" in bad_order.json()["detail"].lower()

    # 3. Execute all 7 workflow stages sequentially via real stage API
    for st in ("discover", "verify_websites", "collect_evidence", "verify", "contacts", "qualify", "outreach"):
        resp = client.post(f"/api/runs/{del_rid}/stages/{st}?env=demo&sync=true")
        assert resp.status_code == 200, (st, resp.text)

    status_payload = client.get(f"/api/runs/{del_rid}?env=demo").json()
    assert status_payload["run"]["status"] == "complete"
    assert len(status_payload["website_candidates"]) >= 2
    assert any(w["status"] == "validated" for w in status_payload["website_candidates"])
    assert any(w["status"] == "rejected" for w in status_payload["website_candidates"])
    assert len(status_payload["evidence_rows"]) >= 3

    # 4. Capital Multi Brand Workshop qualified; Bad Directory Garage excluded; 0 emails sent
    del_csv = client.get(f"/api/runs/{del_rid}/export.csv?env=demo").text
    assert "Capital Multi Brand Workshop" in del_csv
    assert "Bad Directory Garage" not in del_csv
    assert "Hyderabad Star Garage" not in del_csv
    assert tdb.one("SELECT COUNT(*) c FROM messages WHERE sent_at IS NOT NULL")["c"] == 0
    assert tdb.one("SELECT COUNT(*) c FROM messages WHERE run_id=?", (del_rid,))["c"] >= 1
    assert tdb.one("SELECT COUNT(*) c FROM evidence WHERE run_id=?", (hyd_rid,))["c"] == hyd_ev_before
