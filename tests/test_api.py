import json
import pytest
from fastapi.testclient import TestClient
from bdagent import api as api_mod, sheets
from bdagent.db import Database, now, new_id
from bdagent.providers.osm import OSMProvider, _extract_overpass_error
from bdagent.pipeline import Pipeline, Deps
from conftest import cand, page, SITE_HTML


@pytest.fixture
def client(tmp_path, monkeypatch):
    tdb = Database(str(tmp_path / "api.sqlite"))
    monkeypatch.setattr(api_mod, "db", tdb)
    monkeypatch.setattr(api_mod.settings, "db_path", str(tmp_path / "api.sqlite"))
    monkeypatch.setattr(api_mod.settings, "test_recipients", ["qa@example.com"])
    for attr in ("sheets_creds_file", "sheets_creds_json", "sheets_oauth_client_file",
                 "google_oauth_client_id", "google_oauth_client_secret", "sheets_spreadsheet_id"):
        monkeypatch.setattr(api_mod.settings, attr, "")
    monkeypatch.setattr(api_mod.settings, "sheets_token_file", str(tmp_path / "missing_token.json"))
    monkeypatch.setattr(api_mod, "mailer", api_mod.sender.OutboxMailer(tmp_path))
    return TestClient(api_mod.app), tdb


def _seed_run(db, industry_key="car_garage"):
    from bdagent.config import load_industries
    inds = load_industries()
    ind = inds[industry_key]
    rid = new_id("run")
    db.x(
        "INSERT INTO runs(id,industry,sub_industry,city,locality,target,params_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (rid, ind["industry"], ind["sub_industry"], "Hyderabad", "Kondapur", 10,
         json.dumps({"industry_key": industry_key, "city": "Hyderabad", "locality": "Kondapur", "target": 10}),
         "queued", now(), now()),
    )
    class FakeDisc:
        name = "osm"
        def available(self): return True
        def search(self, *a, **k):
            return [cand("Sri Sai Auto Care", "node/1", phone="098480 12345", website="https://srisaiauto.example.in/")]
    fresh_site = SITE_HTML + "\nService update published 2026-12-01: Diagnostic bay open for bookings."
    deps = Deps(api_mod.settings, discovery=[FakeDisc()], fetch=lambda u: page(fresh_site), geocode=lambda p: (17.4, 78.3, 17.5, 78.4))
    Pipeline(db, rid, deps, inds).run()
    return rid


def test_api_overview_runs_businesses_contacts_and_recompute(client):
    c, tdb = client
    rid = _seed_run(tdb, "two_wheeler_ev")
    cfg = c.get("/api/config")
    assert cfg.status_code == 200
    assert "two_wheeler_ev" in cfg.json()["industries"]
    assert cfg.json()["providers"]["google_sheets"] is False

    ov = c.get("/api/overview").json()
    assert ov["kpis"]["discovered"] == 1
    assert ov["kpis"]["assessed"] == 1
    assert sum(ov["states"].values()) == ov["kpis"]["assessed"]
    assert ov["kpis"]["decision_makers"] == 1
    assert ov["pipeline"]["ranked"] == 1

    # Seed a second run discovering the exact same business; overview must still count unique businesses
    rid2 = _seed_run(tdb, "two_wheeler_ev")
    assert rid2 != rid
    ov2 = c.get("/api/overview").json()
    assert ov2["kpis"]["discovered"] == 1
    assert ov2["kpis"]["assessed"] == 1
    assert sum(ov2["states"].values()) == 1
    assert len(ov2["top_opportunities"]) == 1

    bizs = c.get(f"/api/runs/{rid}/businesses").json()
    assert len(bizs) == 1 and bizs[0]["rank"] == 1

    contacts = c.get(f"/api/runs/{rid}/contacts").json()
    assert any(x["channel"] == "person" and x["name"] == "Ramesh Reddy" for x in contacts)

    # Recompute works for non-car_garage industries without crashing
    rec = c.post(f"/api/runs/{rid}/recompute")
    assert rec.status_code == 200 and rec.json()["ok"] is True


def test_api_message_edit_and_export_sheets_guard(client, monkeypatch):
    c, tdb = client
    rid = _seed_run(tdb)
    msgs = c.get(f"/api/runs/{rid}/messages").json()
    em = next(m for m in msgs if m["channel"] == "email")

    r_edit = c.post(f"/api/messages/{em['id']}/edit", json={"subject": "Updated subj", "body": em["body"]})
    assert r_edit.status_code == 200
    assert tdb.one("SELECT subject, edited_by_hand FROM messages WHERE id=?", (em["id"],))["edited_by_hand"] == 1

    # Without credentials, export-sheets fails clearly with HTTP 400
    r_sh = c.post(f"/api/runs/{rid}/export-sheets", json={})
    assert r_sh.status_code == 400 and "not configured" in r_sh.json()["detail"].lower()

    # With a mock SheetsExporter, export-sheets pushes the 15-column assessment rows
    class FakeExporter:
        def available(self): return True
        def export(self, columns, rows, *, title):
            assert len(columns) == 15 and len(rows) == 1
            return {
                "ok": True,
                "spreadsheet_id": "sheet_123",
                "worksheet": title,
                "rows_exported": len(rows),
                "url": "https://docs.google.com/spreadsheets/d/sheet_123",
            }

    monkeypatch.setattr(sheets, "GoogleSheetsExporter", lambda s: FakeExporter())
    r_ok = c.post(f"/api/runs/{rid}/export-sheets", json={"worksheet": "Pilot"})
    assert r_ok.status_code == 200
    assert r_ok.json() == {
        "ok": True,
        "spreadsheet_id": "sheet_123",
        "worksheet": "Pilot",
        "rows_exported": 1,
        "url": "https://docs.google.com/spreadsheets/d/sheet_123",
    }

    # Without explicit worksheet, falls back to settings.sheets_worksheet
    monkeypatch.setattr(api_mod.settings, "sheets_worksheet", "Configured Tab")
    r_cfg = c.post(f"/api/runs/{rid}/export-sheets", json={})
    assert r_cfg.status_code == 200 and r_cfg.json()["worksheet"] == "Configured Tab"

    # When settings.sheets_worksheet is empty, falls back to generated city/run title
    monkeypatch.setattr(api_mod.settings, "sheets_worksheet", "")
    r_gen = c.post(f"/api/runs/{rid}/export-sheets", json={})
    assert r_gen.status_code == 200 and r_gen.json()["worksheet"] == f"Hyderabad ({rid[:8]})"


def test_osm_overpass_error_extraction_and_extra_tags():
    err = _extract_overpass_error(200, "<?xml version='1.0'?><osm><remark> runtime error: Query timed out </remark></osm>")
    assert "Query timed out" in err
    p = OSMProvider(api_mod.settings, ['["shop"="car_repair"]'])
    cands = p._parse({"elements": [{"type": "node", "id": 99, "lat": 17.4, "lon": 78.3,
                                    "tags": {"name": "Ace Garage", "email": "hi@ace.in", "contact:whatsapp": "+919848011111"}}]})
    assert len(cands) == 1 and cands[0].extra["email"] == "hi@ace.in" and cands[0].extra["whatsapp"] == "+919848011111"
