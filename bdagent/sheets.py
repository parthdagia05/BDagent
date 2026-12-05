"""Google Sheets export adapter (OAuth user consent + backward-compatible service account).
Never fabricates rows or logs secrets; exports the exact 15-column assessment sheet from bdagent.export."""
from __future__ import annotations
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Protocol
from . import export as export_mod
from .config import Settings
from .db import Database

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


class SheetsError(Exception):
    pass


class SheetsExporter(Protocol):
    def available(self) -> bool: ...
    def export(self, columns: list[str], rows: list[list[str]], *, title: str) -> dict: ...


def _write_secret_file(path: Path, content: str) -> None:
    """Atomically write secret JSON with owner-only (0600) permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def authorize_oauth(settings: Settings, *, port: int = 0) -> Path:
    """Run one-time desktop OAuth consent and persist authorized-user token under data/."""
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore
    except ImportError as e:
        raise SheetsError(
            "google-auth-oauthlib is not installed. Run `.venv/bin/pip install -r requirements.txt` first."
        ) from e

    if settings.sheets_oauth_client_file:
        client_path = Path(settings.sheets_oauth_client_file)
        if not client_path.exists():
            raise SheetsError(f"Google OAuth client file not found: {client_path}")
        flow = InstalledAppFlow.from_client_secrets_file(str(client_path), SCOPES)
    elif settings.google_oauth_client_id and settings.google_oauth_client_secret:
        client_config = {
            "installed": {
                "client_id": settings.google_oauth_client_id,
                "client_secret": settings.google_oauth_client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        }
        flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    else:
        raise SheetsError(
            "Google OAuth client is not configured. Set GOOGLE_SHEETS_OAUTH_CLIENT_FILE "
            "or GOOGLE_OAUTH_CLIENT_ID + GOOGLE_OAUTH_CLIENT_SECRET in .env."
        )

    creds = flow.run_local_server(port=port, access_type="offline", prompt="consent")
    token_path = Path(settings.sheets_token_file)
    _write_secret_file(token_path, creds.to_json())
    return token_path


def _import_gspread():
    try:
        import gspread  # type: ignore
        return gspread
    except ImportError as e:
        raise SheetsError(
            "gspread is not installed. Run `.venv/bin/pip install -r requirements.txt` to enable direct Google Sheets export, "
            "or use CSV export (File -> Import in Google Sheets)."
        ) from e


class GoogleSheetsExporter:
    def __init__(self, settings: Settings):
        self.s = settings

    def available(self) -> bool:
        return self.s.sheets_configured()

    def _oauth_client(self, gspread):
        try:
            from google.auth.exceptions import RefreshError  # type: ignore
            from google.auth.transport.requests import Request  # type: ignore
            from google.oauth2.credentials import Credentials  # type: ignore
        except ImportError as e:
            raise SheetsError(
                "google-auth is not installed. Run `.venv/bin/pip install -r requirements.txt`, or use CSV export."
            ) from e

        token_path = Path(self.s.sheets_token_file)
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        except Exception as e:
            raise SheetsError(
                "Google Sheets OAuth token is invalid or unreadable. Re-run `.venv/bin/python -m bdagent.sheets auth` "
                "to reauthorize, or use CSV export."
            ) from e

        if not creds.valid:
            if creds.expired and creds.refresh_token:
                try:
                    creds.refresh(Request())
                except RefreshError as e:
                    raise SheetsError(
                        "Google Sheets OAuth refresh token expired or was revoked. Re-run `.venv/bin/python -m bdagent.sheets auth` "
                        "to reauthorize, or use CSV export. (External OAuth apps in Testing mode require reauthorization every 7 days.)"
                    ) from e
                except Exception as e:
                    raise SheetsError(
                        "Failed to refresh Google Sheets OAuth token. Re-run `.venv/bin/python -m bdagent.sheets auth` "
                        "to reauthorize, or use CSV export."
                    ) from e
                _write_secret_file(token_path, creds.to_json())
            else:
                raise SheetsError(
                    "Google Sheets OAuth token is invalid or missing a refresh token. Re-run "
                    "`.venv/bin/python -m bdagent.sheets auth` to reauthorize, or use CSV export."
                )

        return gspread.authorize(creds)

    def _service_account_client(self, gspread):
        if self.s.sheets_creds_json:
            return gspread.service_account_from_dict(json.loads(self.s.sheets_creds_json))
        p = Path(self.s.sheets_creds_file)
        if not p.exists():
            raise SheetsError(f"Google Sheets service-account file not found: {p}")
        return gspread.service_account(filename=str(p))

    def _client(self):
        if not self.available():
            raise SheetsError(
                "Google Sheets is not configured. Set GOOGLE_SHEETS_SPREADSHEET_ID and either OAuth "
                "(GOOGLE_SHEETS_OAUTH_CLIENT_FILE or GOOGLE_OAUTH_CLIENT_ID/GOOGLE_OAUTH_CLIENT_SECRET) "
                "or service-account credentials in .env, or use CSV export."
            )
        if self.s.sheets_token_exists():
            return self._oauth_client(_import_gspread())
        if self.s.sheets_service_account_configured():
            return self._service_account_client(_import_gspread())
        raise SheetsError(
            "Google Sheets OAuth client is configured, but no authorization token exists yet. "
            "Run `.venv/bin/python -m bdagent.sheets auth` to authorize, or use CSV export."
        )

    def export(self, columns: list[str], rows: list[list[str]], *, title: str) -> dict:
        gc = self._client()
        ws_name = title or self.s.sheets_worksheet or "BD Leads"
        try:
            sh = gc.open_by_key(self.s.sheets_spreadsheet_id)
            try:
                ws = sh.worksheet(ws_name)
            except Exception:
                ws = sh.add_worksheet(title=ws_name, rows=max(len(rows) + 10, 60), cols=len(columns))
            ws.clear()
            values = [columns] + [[str(c) for c in r] for r in rows]
            ws.update(values, value_input_option="USER_ENTERED")
        except SheetsError:
            raise
        except Exception as e:
            raise SheetsError(f"Google Sheets API error ({type(e).__name__}): {str(e)[:200]}") from e
        return {
            "ok": True,
            "spreadsheet_id": self.s.sheets_spreadsheet_id,
            "worksheet": ws_name,
            "rows_exported": len(rows),
            "url": f"https://docs.google.com/spreadsheets/d/{self.s.sheets_spreadsheet_id}",
        }


def push_run_to_sheets(db: Database, run_id: str, exporter: SheetsExporter, *, limit: int | None = None,
                       worksheet: str | None = None, default_worksheet: str | None = None) -> dict:
    run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not run:
        raise KeyError(run_id)
    rows = export_mod.build_rows(db, run_id, limit)
    cfg_ws = default_worksheet if default_worksheet is not None else getattr(getattr(exporter, "s", None), "sheets_worksheet", "")
    title = (worksheet or "").strip() or (cfg_ws or "").strip() or f"{run['city']} ({run_id[:8]})"
    res = exporter.export(export_mod.COLUMNS, rows, title=title)
    db.audit("human", "sheets_exported", run_id, detail={"rows": len(rows), "worksheet": res.get("worksheet")})
    return res


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    cmd = args[0] if args else "status"
    s = Settings()
    if cmd == "auth":
        try:
            p = authorize_oauth(s)
        except SheetsError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        print(f"Authorized Google Sheets OAuth token saved to {p}")
        print("Note: External OAuth apps in Testing mode require reauthorization every 7 days.")
        return 0
    if cmd == "status":
        print(json.dumps({
            "sheets_configured": s.sheets_configured(),
            "sheets_ready": s.sheets_ready(),
            "sheets_auth_mode": s.sheets_auth_mode(),
        }))
        return 0
    print("Usage: python -m bdagent.sheets [auth|status]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
