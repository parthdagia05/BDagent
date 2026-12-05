import json
import stat
import sys
import types
import pytest
from fastapi.testclient import TestClient
from bdagent import api as api_mod, sheets
from bdagent.config import Settings
from bdagent.db import Database, now, new_id


def _install_fake_google_modules(monkeypatch, *, creds_factory=None, flow_factory=None, gspread_obj=None):
    """Install lightweight mock google/google_auth_oauthlib/gspread modules into sys.modules."""
    class FakeRefreshError(Exception):
        pass

    class FakeRequest:
        pass

    google_mod = types.ModuleType("google")
    auth_mod = types.ModuleType("google.auth")
    auth_exc = types.ModuleType("google.auth.exceptions")
    auth_exc.RefreshError = FakeRefreshError
    auth_trans = types.ModuleType("google.auth.transport")
    auth_req = types.ModuleType("google.auth.transport.requests")
    auth_req.Request = FakeRequest

    oauth2_mod = types.ModuleType("google.oauth2")
    oauth2_creds = types.ModuleType("google.oauth2.credentials")
    class FakeCreds:
        @classmethod
        def from_authorized_user_file(cls, path, scopes):
            return creds_factory(path, scopes)
    oauth2_creds.Credentials = FakeCreds

    oauthlib_mod = types.ModuleType("google_auth_oauthlib")
    oauthlib_flow = types.ModuleType("google_auth_oauthlib.flow")
    class FakeFlow:
        @classmethod
        def from_client_secrets_file(cls, path, scopes):
            return flow_factory("file", path, scopes)
        @classmethod
        def from_client_config(cls, cfg, scopes):
            return flow_factory("config", cfg, scopes)
    oauthlib_flow.InstalledAppFlow = FakeFlow

    if gspread_obj is None:
        gspread_obj = types.SimpleNamespace(
            authorize=lambda c: ("oauth_client", c),
            service_account=lambda filename: ("sa_file", filename),
            service_account_from_dict=lambda d: ("sa_dict", d),
        )

    for name, mod in [
        ("google", google_mod),
        ("google.auth", auth_mod),
        ("google.auth.exceptions", auth_exc),
        ("google.auth.transport", auth_trans),
        ("google.auth.transport.requests", auth_req),
        ("google.oauth2", oauth2_mod),
        ("google.oauth2.credentials", oauth2_creds),
        ("google_auth_oauthlib", oauthlib_mod),
        ("google_auth_oauthlib.flow", oauthlib_flow),
        ("gspread", gspread_obj),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)
    return FakeRefreshError


def _make_settings(tmp_path):
    s = Settings()
    s.sheets_creds_file = ""
    s.sheets_creds_json = ""
    s.sheets_oauth_client_file = ""
    s.google_oauth_client_id = ""
    s.google_oauth_client_secret = ""
    s.sheets_token_file = str(tmp_path / "data" / "google_sheets_token.json")
    s.sheets_spreadsheet_id = "sheet_abc123"
    s.sheets_worksheet = "BD Leads"
    return s


def test_settings_recognizes_oauth_and_service_account(tmp_path):
    s = _make_settings(tmp_path)
    assert s.sheets_configured() is False
    assert s.sheets_ready() is False
    assert s.sheets_auth_mode() is None

    s.google_oauth_client_id = "cid"
    s.google_oauth_client_secret = "csec"
    assert s.sheets_configured() is True
    assert s.sheets_ready() is False
    assert s.sheets_auth_mode() == "oauth_pending"

    tok = tmp_path / "data" / "google_sheets_token.json"
    tok.parent.mkdir(parents=True, exist_ok=True)
    tok.write_text('{"token":"x"}')
    assert s.sheets_configured() is True
    assert s.sheets_ready() is True
    assert s.sheets_auth_mode() == "oauth"

    tok.unlink()
    s.google_oauth_client_id = ""
    s.google_oauth_client_secret = ""
    s.sheets_creds_file = str(tmp_path / "sa.json")
    assert s.sheets_configured() is True
    assert s.sheets_ready() is True
    assert s.sheets_auth_mode() == "service_account"


def test_authorize_oauth_writes_token_atomically_with_0600_perms(tmp_path, monkeypatch):
    s = _make_settings(tmp_path)
    client_file = tmp_path / "client.json"
    client_file.write_text('{"installed":{"client_id":"cid","client_secret":"csec"}}')
    s.sheets_oauth_client_file = str(client_file)

    seen = {}
    class FakeFlowInst:
        def run_local_server(self, **kw):
            seen["kw"] = kw
            return types.SimpleNamespace(to_json=lambda: json.dumps({"token": "tok1", "refresh_token": "ref1"}))

    def flow_factory(kind, arg, scopes):
        seen["kind"] = kind
        seen["arg"] = arg
        seen["scopes"] = scopes
        return FakeFlowInst()

    _install_fake_google_modules(monkeypatch, flow_factory=flow_factory)
    out = sheets.authorize_oauth(s, port=0)
    assert seen["kind"] == "file"
    assert seen["scopes"] == ["https://www.googleapis.com/auth/spreadsheets"]
    assert seen["kw"]["access_type"] == "offline"
    assert seen["kw"]["prompt"] == "consent"
    assert out.exists() and json.loads(out.read_text())["refresh_token"] == "ref1"
    assert stat.S_IMODE(out.stat().st_mode) == 0o600

    # Also test client_id + client_secret env configuration without file
    s.sheets_oauth_client_file = ""
    s.google_oauth_client_id = "env_cid"
    s.google_oauth_client_secret = "env_csec"
    out2 = sheets.authorize_oauth(s)
    assert seen["kind"] == "config"
    assert seen["arg"]["installed"]["client_id"] == "env_cid"
    assert out2.exists()


def test_oauth_token_loading_and_export(tmp_path, monkeypatch):
    s = _make_settings(tmp_path)
    tok = tmp_path / "data" / "google_sheets_token.json"
    tok.parent.mkdir(parents=True, exist_ok=True)
    tok.write_text('{"token":"valid_tok","refresh_token":"ref_tok"}')

    class FakeWs:
        def __init__(self):
            self.cleared = False
            self.updated = None
        def clear(self): self.cleared = True
        def update(self, values, value_input_option=None):
            self.updated = (values, value_input_option)

    ws = FakeWs()
    class FakeSh:
        def worksheet(self, name): return ws
    class FakeGc:
        def open_by_key(self, key):
            assert key == "sheet_abc123"
            return FakeSh()

    creds_obj = types.SimpleNamespace(valid=True, expired=False, refresh_token="ref_tok")
    gspread_obj = types.SimpleNamespace(authorize=lambda c: FakeGc())
    _install_fake_google_modules(monkeypatch, creds_factory=lambda p, sc: creds_obj, gspread_obj=gspread_obj)

    res = sheets.GoogleSheetsExporter(s).export(["Rank", "Name"], [["1", "Garage A"]], title="BD Leads")
    assert res["ok"] is True and res["rows_exported"] == 1 and res["worksheet"] == "BD Leads"
    assert ws.cleared is True
    assert ws.updated == ([["Rank", "Name"], ["1", "Garage A"]], "USER_ENTERED")


def test_oauth_refreshes_expired_token_and_rewrites_0600(tmp_path, monkeypatch):
    s = _make_settings(tmp_path)
    tok = tmp_path / "data" / "google_sheets_token.json"
    tok.parent.mkdir(parents=True, exist_ok=True)
    tok.write_text('{"token":"old","refresh_token":"ref1"}')

    refreshed = {"called": False}
    class FakeCreds:
        valid = False
        expired = True
        refresh_token = "ref1"
        def refresh(self, req):
            refreshed["called"] = True
            self.valid = True
        def to_json(self):
            return json.dumps({"token": "new_fresh_tok", "refresh_token": "ref1"})

    _install_fake_google_modules(monkeypatch, creds_factory=lambda p, sc: FakeCreds())
    client = sheets.GoogleSheetsExporter(s)._client()
    assert refreshed["called"] is True
    assert client[0] == "oauth_client"
    assert json.loads(tok.read_text())["token"] == "new_fresh_tok"
    assert stat.S_IMODE(tok.stat().st_mode) == 0o600


def test_oauth_revoked_missing_and_invalid_tokens_raise_clear_errors(tmp_path, monkeypatch):
    s = _make_settings(tmp_path)
    # 1. Missing token when OAuth client configured
    s.google_oauth_client_id = "cid"
    s.google_oauth_client_secret = "csec"
    with pytest.raises(sheets.SheetsError, match="python -m bdagent.sheets auth"):
        sheets.GoogleSheetsExporter(s)._client()

    # 2. Invalid/unreadable token file
    tok = tmp_path / "data" / "google_sheets_token.json"
    tok.parent.mkdir(parents=True, exist_ok=True)
    tok.write_text("not-valid-json")
    def bad_load(p, sc): raise ValueError("corrupt token")
    RefreshErr = _install_fake_google_modules(monkeypatch, creds_factory=bad_load)
    with pytest.raises(sheets.SheetsError, match="reauthorize"):
        sheets.GoogleSheetsExporter(s)._client()

    # 3. Revoked / expired refresh token (RefreshError) without leaking token secret
    RefreshErr2 = _install_fake_google_modules(monkeypatch, creds_factory=lambda p, sc: RevokedCreds())
    class RevokedCreds:
        valid = False
        expired = True
        refresh_token = "SECRET_REFRESH_TOKEN_SHOULD_NOT_LEAK"
        def refresh(self, req):
            raise RefreshErr2("invalid_grant: Token has been expired or revoked")
    with pytest.raises(sheets.SheetsError) as exc:
        sheets.GoogleSheetsExporter(s)._client()
    msg = str(exc.value)
    assert "7 days" in msg and "reauthorize" in msg.lower()
    assert "SECRET_REFRESH_TOKEN_SHOULD_NOT_LEAK" not in msg


def test_service_account_backward_compatibility_and_csv_fallback(tmp_path, monkeypatch):
    s = _make_settings(tmp_path)
    sa_file = tmp_path / "sa.json"
    sa_file.write_text('{"type":"service_account"}')
    s.sheets_creds_file = str(sa_file)
    _install_fake_google_modules(monkeypatch)
    assert sheets.GoogleSheetsExporter(s)._client() == ("sa_file", str(sa_file))

    s.sheets_creds_json = '{"type":"service_account","project_id":"demo"}'
    assert sheets.GoogleSheetsExporter(s)._client() == ("sa_dict", {"type": "service_account", "project_id": "demo"})

    # CSV export remains available even when Sheets credentials are absent
    tdb = Database(str(tmp_path / "csv.sqlite"))
    rid = new_id("run")
    tdb.x(
        "INSERT INTO runs(id,industry,sub_industry,city,target,params_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (rid, "Repair", "Garages", "Hyderabad", 10, json.dumps({"industry_key": "car_garage"}), "complete", now(), now()),
    )
    monkeypatch.setattr(api_mod, "db", tdb)
    monkeypatch.setattr(api_mod, "settings", _make_settings(tmp_path))
    c = TestClient(api_mod.app)
    r_csv = c.get(f"/api/runs/{rid}/export.csv")
    assert r_csv.status_code == 200 and r_csv.text.startswith("Rank,Company name and website")
