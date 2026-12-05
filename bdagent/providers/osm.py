"""OpenStreetMap: Nominatim geocoding (1 req/s, cached) + Overpass POI search with mirror fallback. ODbL data."""
from __future__ import annotations
import json, re, time, threading
from .base import Candidate, ProviderError, http_request
from ..db import Database, now

OVERPASS = [
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
_nom_lock = threading.Lock()
_last_nom = [0.0]
_ovp_lock = threading.Lock()
_last_ovp = [0.0]

def _extract_overpass_error(status: int, text: str) -> str:
    m = re.search(r"<remark>(.*?)</remark>", text or "", re.S | re.I)
    if m:
        return f"HTTP {status}: {re.sub(r'\\s+', ' ', m.group(1)).strip()[:160]}"
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    return f"HTTP {status}: {clean[:140]}" if clean else f"HTTP {status}"

def geocode_bbox(db: Database, settings, place: str) -> tuple[float, float, float, float]:
    """Return (south, west, north, east). Cached in DB as Nominatim policy requires."""
    key = "geocode:" + place.lower()
    c = db.one("SELECT value FROM cache WHERE key=?", (key,))
    if c:
        return tuple(json.loads(c["value"]))
    with _nom_lock:
        wait = 1.1 - (time.time() - _last_nom[0])
        if wait > 0:
            time.sleep(wait)
        r = http_request("GET", "https://nominatim.openstreetmap.org/search",
                         params={"q": place, "format": "json", "limit": 1, "countrycodes": "in"},
                         headers={"User-Agent": settings.user_agent}, timeout=settings.http_timeout)
        _last_nom[0] = time.time()
    data = r.json()
    if not data:
        raise ProviderError(f"Nominatim found no place for {place!r}")
    s, n, w, e = (float(x) for x in data[0]["boundingbox"])
    bbox = (s, w, n, e)
    db.x("INSERT OR REPLACE INTO cache(key,value,ts) VALUES(?,?,?)", (key, json.dumps(bbox), now()))
    return bbox

def grid(bbox, step: float):
    s, w, n, e = bbox
    out, lat = [], s
    while lat < n:
        lng = w
        while lng < e:
            out.append((lat, lng, min(lat + step, n), min(lng + step, e)))
            lng += step
        lat += step
    return out

class OSMProvider:
    name = "osm"
    def __init__(self, settings, filters: list[str]):
        self.s, self.filters = settings, filters
    def available(self) -> bool:
        return True

    def search(self, bbox, query=None, locality=None) -> list[Candidate]:
        s, w, n, e = bbox
        body = "".join(f"nwr{f}({s:.5f},{w:.5f},{n:.5f},{e:.5f});" for f in self.filters)
        ql = f"[out:json][timeout:60];({body});out center meta tags;"
        last = None
        for url in OVERPASS:
            try:
                with _ovp_lock:
                    wait = 1.5 - (time.time() - _last_ovp[0])
                    if wait > 0:
                        time.sleep(wait)
                    r = http_request("POST", url, data={"data": ql}, retries=2, timeout=75, backoff=2.5,
                                     headers={"User-Agent": self.s.user_agent})
                    _last_ovp[0] = time.time()
                if r.status_code != 200 or not r.text.lstrip().startswith("{"):
                    last = _extract_overpass_error(r.status_code, r.text)
                    continue
                return self._parse(r.json())
            except ProviderError as ex:
                last = str(ex)
        raise ProviderError(f"overpass failed on all mirrors: {last}")

    def _parse(self, data) -> list[Candidate]:
        out = []
        for el in data.get("elements", []):
            t = el.get("tags", {})
            name = t.get("name") or t.get("brand") or t.get("operator")
            if not name:
                continue
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lng = el.get("lon") or (el.get("center") or {}).get("lon")
            addr = ", ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street"), t.get("addr:suburb"),
                                         t.get("addr:city"), t.get("addr:postcode")] if x) or None
            out.append(Candidate(
                provider="osm", ref=f"{el['type']}/{el['id']}", name=name, address=addr, lat=lat, lng=lng,
                phone=t.get("phone") or t.get("contact:phone") or t.get("contact:mobile"),
                website=t.get("website") or t.get("contact:website"),
                url=f"https://www.openstreetmap.org/{el['type']}/{el['id']}",
                published_at=(t.get("check_date") or t.get("survey:date")),
                extra={"osm_last_edit": el.get("timestamp"), "opening_hours": t.get("opening_hours"),
                       "brand": t.get("brand"), "email": t.get("email") or t.get("contact:email"),
                       "whatsapp": t.get("contact:whatsapp"), "tags_present": sorted(t.keys())[:20]}))
        return out
