"""Provider interfaces, HTTP retry helper, usage/quota tracking."""
from __future__ import annotations
import time, random
from dataclasses import dataclass, field
from typing import Protocol, Optional
import httpx
from ..config import QUOTAS, COST_PER_UNIT_USD, Settings
from ..db import Database, now

class ProviderError(Exception):
    pass

class QuotaExceeded(ProviderError):
    pass

class AuthError(ProviderError):
    pass

class RateLimitError(ProviderError):
    pass

class TransientProviderError(ProviderError):
    pass

def classify_http_error(status: int, body: str = "") -> str:
    """Classify HTTP errors so permanent quota/auth failures are never retried blindly."""
    low = (body or "").lower()
    if status in (401, 403):
        return "auth"
    if status == 429:
        if any(k in low for k in ("per day", "daily limit", "quota exceeded", "quota_exceeded", "billing", "insufficient quota")):
            return "daily_quota"
        return "rate_limit"
    if status >= 500:
        return "transient"
    return "client"

@dataclass
class Candidate:
    """A business as reported by one source. Raw fields only; no judgement."""
    provider: str
    ref: str                      # stable id within the provider (place_id, osm node/way id)
    name: str
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    phone: str | None = None
    website: str | None = None
    area: str | None = None
    url: str | None = None
    extra: dict = field(default_factory=dict)   # small derived facts only (never bulk copied provider content)
    published_at: str | None = None             # when the *source* says it checked/updated the record

class DiscoveryProvider(Protocol):
    name: str
    def available(self) -> bool: ...
    def search(self, area_bbox: tuple, query: str, locality: str | None) -> list[Candidate]: ...

class SearchProvider(Protocol):
    name: str
    def available(self) -> bool: ...
    def search(self, query: str, num: int = 5) -> list[dict]: ...   # [{title,url,snippet,date}]

class LLMProvider(Protocol):
    name: str
    def available(self) -> bool: ...
    def complete(self, system: str, user: str, max_tokens: int = 1200) -> str: ...

class Usage:
    def __init__(self, db: Database, run_id: str | None = None):
        self.db, self.run_id = db, run_id

    def month_units(self, provider: str) -> float:
        r = self.db.one("SELECT COALESCE(SUM(units),0) u FROM provider_usage WHERE provider=? AND ok=1 AND ts>=?",
                        (provider, now()[:8] + "01"))
        return r["u"]

    def check(self, provider: str, units: float = 1):
        if self.month_units(provider) + units > QUOTAS.get(provider, 10**9):
            raise QuotaExceeded(f"{provider}: monthly free quota ({QUOTAS.get(provider)}) would be exceeded")

    def record(self, provider: str, op: str, units: float = 1, ok: bool = True, error: str | None = None):
        self.db.x("INSERT INTO provider_usage(ts,run_id,provider,op,units,est_cost_usd,ok,error) VALUES(?,?,?,?,?,?,?,?)",
                  (now(), self.run_id, provider, op, units, units * COST_PER_UNIT_USD.get(provider, 0), int(ok), error))

def http_request(method: str, url: str, *, retries: int = 3, timeout: float = 20.0, backoff: float = 1.5,
                 **kw) -> httpx.Response:
    """Retry on transient network errors, 5xx, and short-burst 429s only.
    Never retry 401/403 auth errors or daily/monthly quota exhaustion 429s."""
    last = None
    for i in range(retries):
        try:
            r = httpx.request(method, url, timeout=timeout, follow_redirects=True, **kw)
            kind = classify_http_error(r.status_code, r.text if r.status_code in (401, 403, 429) else "")
            if kind in ("auth", "daily_quota"):
                return r
            if kind in ("rate_limit", "transient") and i < retries - 1:
                last = f"HTTP {r.status_code}"
            else:
                return r
        except httpx.HTTPError as e:
            last = type(e).__name__
        time.sleep(backoff ** i + random.random() * 0.3)
    raise TransientProviderError(f"{url.split('?')[0]}: {last} after {retries} attempts")
