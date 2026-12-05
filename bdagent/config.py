"""Settings, env loading and industry configuration. No secrets are ever logged."""
from __future__ import annotations
import json, os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("BDAGENT_DATA", ROOT / "data"))

def load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

load_dotenv()

def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()

# Initial weights: UNCALIBRATED priors. Calibrate on labelled outcomes before trusting.
DEFAULT_WEIGHTS = {"suitability": 0.35, "feasibility": 0.25, "contact": 0.20, "confidence": 0.20}

# Source reliability priors (A..E mapped to numbers). Uncalibrated.
RELIABILITY = {
    "first_party_site": 0.90, "owner_reply": 0.90, "manual": 0.80, "provider_api": 0.75,
    "search_snippet": 0.50, "osm": 0.50, "third_party_site": 0.45, "directory": 0.40, "llm_inferred": 0.30,
}
# Half-lives (days) for freshness decay. Uncalibrated.
HALF_LIFE_DAYS = {
    "recent_activity": 180, "site_updated": 365, "business_status": 120, "exists": 540,
    "phone": 540, "address": 730, "closure": 365, "default": 365,
}
FRESH_ACTIVITY_DAYS = 365
RESEARCH_REUSE_DAYS = 14

# Extensible website validation exclusions (domain suffixes and URL substrings)
EXCLUDED_SEARCH_DOMAINS = (
    "tavily.com", "serper.dev", "google.com", "google.co.in", "bing.com", "duckduckgo.com",
    "search.brave.com", "yahoo.com", "perplexity.ai", "you.com", "kagi.com",
)
EXCLUDED_WEBSITE_PATTERNS = (
    "/knowledge/company/", "/listing/", "/listings/", "/companydesc/",
    "/service-provider-profile/", "/garage.php", "/category/", "utm_medium=gbp", "utm_medium=gmb",
)

# Monthly free quotas used for quota awareness (units = requests). Re-check provider pages.
QUOTAS = {"google_places": 1000, "serper": 2500, "tavily": 1000, "brave": 1000, "overpass": 10**6,
          "nominatim": 10**6, "llm": 10**6}
COST_PER_UNIT_USD = {"google_places": 0.032, "serper": 0.001, "tavily": 0.008, "brave": 0.005,
                     "overpass": 0.0, "nominatim": 0.0, "llm": 0.0}

@dataclass
class Settings:
    google_key: str = field(default_factory=lambda: env("GOOGLE_PLACES_API_KEY"))
    serper_key: str = field(default_factory=lambda: env("SERPER_API_KEY"))
    tavily_key: str = field(default_factory=lambda: env("TAVILY_API_KEY"))
    brave_key: str = field(default_factory=lambda: env("BRAVE_API_KEY"))
    llm_provider: str = field(default_factory=lambda: env("LLM_PROVIDER").lower())
    llm_model: str = field(default_factory=lambda: env("LLM_MODEL"))
    anthropic_key: str = field(default_factory=lambda: env("ANTHROPIC_API_KEY"))
    gemini_key: str = field(default_factory=lambda: env("GEMINI_API_KEY"))
    openrouter_key: str = field(default_factory=lambda: env("OPENROUTER_API_KEY"))
    gmail_user: str = field(default_factory=lambda: env("GMAIL_USER"))
    gmail_pass: str = field(default_factory=lambda: env("GMAIL_APP_PASSWORD"))
    sheets_oauth_client_file: str = field(default_factory=lambda: env("GOOGLE_SHEETS_OAUTH_CLIENT_FILE"))
    google_oauth_client_id: str = field(default_factory=lambda: env("GOOGLE_OAUTH_CLIENT_ID"))
    google_oauth_client_secret: str = field(default_factory=lambda: env("GOOGLE_OAUTH_CLIENT_SECRET"))
    sheets_token_file: str = field(default_factory=lambda: env("GOOGLE_SHEETS_TOKEN_FILE", str(DATA_DIR / "google_sheets_token.json")))
    sheets_creds_file: str = field(default_factory=lambda: env("GOOGLE_SHEETS_CREDENTIALS_FILE"))
    sheets_creds_json: str = field(default_factory=lambda: env("GOOGLE_SHEETS_CREDENTIALS_JSON"))
    sheets_spreadsheet_id: str = field(default_factory=lambda: env("GOOGLE_SHEETS_SPREADSHEET_ID"))
    sheets_worksheet: str = field(default_factory=lambda: env("GOOGLE_SHEETS_WORKSHEET", "BD Leads"))
    test_recipients: list = field(default_factory=lambda: [
        x.strip().lower() for x in env("TEST_RECIPIENTS").split(",") if x.strip()])
    sender_name: str = field(default_factory=lambda: env("SENDER_NAME", "the Human Archive partnerships team"))
    sender_role: str = field(default_factory=lambda: env("SENDER_ROLE", ""))
    user_agent: str = "BDAgentPrototype/0.1 (research prototype; contact: see operator)"
    db_path: str = field(default_factory=lambda: env("BDAGENT_DB", str(DATA_DIR / "bdagent.sqlite")))
    http_timeout: float = 20.0
    weights: dict = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    followup_days: list = field(default_factory=lambda: [
        float(x) for x in env("FOLLOWUP_DAYS", "3,7").split(",") if x.strip()])

    def sheets_token_exists(self) -> bool:
        return bool(self.sheets_token_file and Path(self.sheets_token_file).exists())

    def sheets_oauth_client_configured(self) -> bool:
        return bool(self.sheets_oauth_client_file or (self.google_oauth_client_id and self.google_oauth_client_secret))

    def sheets_service_account_configured(self) -> bool:
        return bool(self.sheets_creds_file or self.sheets_creds_json)

    def sheets_auth_mode(self) -> str | None:
        if self.sheets_token_exists():
            return "oauth"
        if self.sheets_service_account_configured():
            return "service_account"
        if self.sheets_oauth_client_configured():
            return "oauth_pending"
        return None

    def sheets_ready(self) -> bool:
        return bool(self.sheets_spreadsheet_id and (self.sheets_token_exists() or self.sheets_service_account_configured()))

    def sheets_configured(self) -> bool:
        return bool(
            self.sheets_spreadsheet_id
            and (self.sheets_token_exists() or self.sheets_oauth_client_configured() or self.sheets_service_account_configured())
        )

    def providers_status(self) -> dict:
        return {
            "osm": True, "google_places": bool(self.google_key), "serper": bool(self.serper_key),
            "tavily": bool(self.tavily_key), "brave": bool(self.brave_key),
            "llm": self.llm_name() or None,
            "mail": "gmail" if (self.gmail_user and self.gmail_pass) else "local_outbox (simulated)",
            "google_sheets": self.sheets_configured(),
        }

    def llm_name(self) -> str:
        p = self.llm_provider
        if p == "none":
            return ""
        if p in ("anthropic", "gemini", "openrouter"):
            return p if getattr(self, f"{p}_key") else ""
        for cand in ("anthropic", "gemini", "openrouter"):
            if getattr(self, f"{cand}_key"):
                return cand
        return ""

def load_industries() -> dict:
    out = {}
    for p in sorted((ROOT / "industries").glob("*.json")):
        d = json.loads(p.read_text())
        if "cities" in d:          # skip non-industry files such as outreach_facts.json
            out[p.stem] = d
    return out

def load_outreach_facts() -> dict:
    p = ROOT / "industries" / "outreach_facts.json"
    return json.loads(p.read_text()) if p.exists() else {}
