"""Google Maps / Places discovery via Serper (/places). Honest provenance; maps to google independence group."""
from __future__ import annotations
import hashlib
from .base import AuthError, Candidate, ProviderError, QuotaExceeded, RateLimitError, TransientProviderError, classify_http_error, http_request
from ..normalize import domain_of, is_search_provider


class SerperPlacesProvider:
    name = "serper_places"

    def __init__(self, settings):
        self.s = settings

    def available(self) -> bool:
        return bool(self.s.serper_key)

    def search(self, area_bbox: tuple, query: str | None, locality: str | None = None) -> list[Candidate]:
        loc = (locality or "").strip()
        q = f"{query or 'multi brand car repair'} {loc}".strip() if loc else (query or "multi brand car repair")
        r = http_request(
            "POST",
            "https://google.serper.dev/places",
            headers={"X-API-KEY": self.s.serper_key},
            json={"q": q, "gl": "in"},
            timeout=self.s.http_timeout,
        )
        if r.status_code != 200:
            kind = classify_http_error(r.status_code, r.text)
            msg = f"serper_places HTTP {r.status_code}"
            if kind == "auth":
                raise AuthError(msg)
            if kind == "daily_quota":
                raise QuotaExceeded(msg)
            if kind == "rate_limit":
                raise RateLimitError(msg)
            if kind == "transient":
                raise TransientProviderError(msg)
            raise ProviderError(msg)

        out: list[Candidate] = []
        for p in r.json().get("places", []):
            name = (p.get("title") or "").strip()
            if not name:
                continue
            cid = str(p.get("cid") or "").strip()
            ref = f"cid:{cid}" if cid else hashlib.sha1(f"{name}|{p.get('address') or ''}".encode()).hexdigest()[:16]
            w = (p.get("website") or "").strip() or None
            if w and is_search_provider(domain_of(w)):
                w = None
            maps_url = f"https://maps.google.com/?cid={cid}" if cid else None
            extra = {k: p.get(k) for k in ("rating", "ratingCount", "category", "type") if p.get(k) is not None}
            out.append(
                Candidate(
                    provider="serper_places",
                    ref=ref,
                    name=name,
                    address=p.get("address"),
                    lat=p.get("latitude"),
                    lng=p.get("longitude"),
                    phone=p.get("phoneNumber"),
                    website=w,
                    area=locality,
                    url=maps_url,
                    extra=extra,
                )
            )
        return out
