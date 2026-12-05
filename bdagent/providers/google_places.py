"""Google Places API (New). Text Search (Pro fields) for discovery; Place Details for liveness.
Terms-aware: we persist place_id + facts we derive (status, phone presence, dates), and do NOT bulk copy review text.
Attribution and 'no bulk database of Maps content' are respected: the DB keeps place_id and derived evidence only;
names/addresses shown in the UI are re-fetchable by place_id."""
from __future__ import annotations
from .base import AuthError, Candidate, ProviderError, QuotaExceeded, RateLimitError, TransientProviderError, classify_http_error, http_request

BASE = "https://places.googleapis.com/v1"
SEARCH_MASK = "places.id,places.displayName,places.formattedAddress,places.location,places.businessStatus,nextPageToken"
DETAIL_MASK = ("id,displayName,formattedAddress,location,businessStatus,movedPlaceId,nationalPhoneNumber,websiteUri,"
               "regularOpeningHours.weekdayDescriptions,rating,userRatingCount,reviews.publishTime,"
               "reviews.authorAttribution.displayName,googleMapsUri")

def _raise_places_error(op: str, r) -> None:
    snippet = (r.text or "")[:200]
    kind = classify_http_error(r.status_code, r.text)
    msg = f"{op} HTTP {r.status_code}: {snippet}"
    if kind == "auth":
        raise AuthError(msg)
    if kind == "daily_quota":
        raise QuotaExceeded(msg)
    if kind == "rate_limit":
        raise RateLimitError(msg)
    if kind == "transient":
        raise TransientProviderError(msg)
    raise ProviderError(msg)

class GooglePlacesProvider:
    name = "google_places"
    def __init__(self, settings):
        self.s = settings
    def available(self) -> bool:
        return bool(self.s.google_key)

    def _headers(self, mask):
        return {"X-Goog-Api-Key": self.s.google_key, "X-Goog-FieldMask": mask, "Content-Type": "application/json"}

    def search(self, bbox, query, locality=None, max_pages=3) -> list[Candidate]:
        s, w, n, e = bbox
        body = {"textQuery": query + (f" in {locality}" if locality else ""), "pageSize": 20,
                "locationBias": {"rectangle": {"low": {"latitude": s, "longitude": w},
                                               "high": {"latitude": n, "longitude": e}}}}
        out, token = [], None
        for _ in range(max_pages):
            if token:
                body["pageToken"] = token
            r = http_request("POST", f"{BASE}/places:searchText", json=body, headers=self._headers(SEARCH_MASK),
                             timeout=self.s.http_timeout)
            if r.status_code != 200:
                _raise_places_error("places searchText", r)
            d = r.json()
            for p in d.get("places", []):
                loc = p.get("location") or {}
                out.append(Candidate(
                    provider="google_places", ref=p["id"], name=(p.get("displayName") or {}).get("text", ""),
                    address=p.get("formattedAddress"), lat=loc.get("latitude"), lng=loc.get("longitude"),
                    url=f"https://www.google.com/maps/place/?q=place_id:{p['id']}",
                    extra={"businessStatus": p.get("businessStatus")}))
            token = d.get("nextPageToken")
            if not token:
                break
        return out

    def details(self, place_id: str) -> dict:
        r = http_request("GET", f"{BASE}/places/{place_id}", headers=self._headers(DETAIL_MASK),
                         timeout=self.s.http_timeout)
        if r.status_code != 200:
            _raise_places_error("place details", r)
        return r.json()
