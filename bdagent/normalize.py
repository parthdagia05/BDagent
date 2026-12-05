"""Deterministic normalisation: names, phones, addresses, URLs, distances, similarity."""
from __future__ import annotations
import math, re
from urllib.parse import urlparse
from rapidfuzz import fuzz

STOP = {"garage", "garages", "motors", "motor", "auto", "autos", "automobiles", "automobile", "service", "services",
        "workshop", "works", "car", "cars", "care", "centre", "center", "pvt", "ltd", "private", "limited", "the",
        "and", "co", "company", "repair", "repairs", "multibrand", "multi", "brand", "shop", "mechanic", "mechanics"}

def norm_name(s: str | None) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()

def core_name(s: str | None) -> str:
    toks = [t for t in norm_name(s).split() if t not in STOP]
    return " ".join(toks) or norm_name(s)

def name_similarity(a: str, b: str) -> float:
    ca, cb = core_name(a), core_name(b)
    if not ca or not cb:
        return 0.0
    return max(fuzz.token_set_ratio(ca, cb), fuzz.ratio(ca, cb))

def norm_phone(raw: str | None) -> str | None:
    """Last 10 digits of an Indian number; None if not plausible."""
    if not raw:
        return None
    d = re.sub(r"\D", "", raw)
    if d.startswith("0091"):
        d = d[4:]
    elif d.startswith("91") and len(d) >= 12:
        d = d[2:]
    d = d.lstrip("0") if len(d) == 11 and d.startswith("0") else d
    if len(d) > 10:
        d = d[-10:]
    if len(d) != 10 or max(d.count(c) for c in set(d)) >= 9:
        return None
    return d

def split_phones(raw: str | None) -> list[str]:
    out = []
    for part in re.split(r"[;,/|]| or ", raw or ""):
        n = norm_phone(part)
        if n and n not in out:
            out.append(n)
    return out

def phone_kind(p10: str) -> str:
    return "mobile" if p10[0] in "6789" else "landline"

def norm_address(s: str | None) -> str:
    s = (s or "").lower()
    for a, b in {r"\brd\b": "road", r"\bnr\b": "near", r"\bopp\b": "opposite", r"\bhyd\b": "hyderabad",
                 r"\bst\b": "street", r"\bind\.? est\b": "industrial estate", r"\bsec\b": "sector"}.items():
        s = re.sub(a, b, s)
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def pincode(s: str | None) -> str | None:
    m = re.search(r"\b([1-9]\d{2}\s?\d{3})\b", s or "")
    return m.group(1).replace(" ", "") if m else None

def domain_of(url: str | None) -> str | None:
    if not url:
        return None
    u = url if "://" in url else "https://" + url
    try:
        h = (urlparse(u).hostname or "").lower()
    except ValueError:
        return None
    h = re.sub(r"^www\.", "", h)
    return h or None

def haversine_m(lat1, lng1, lat2, lng2) -> float | None:
    if None in (lat1, lng1, lat2, lng2):
        return None
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))

SEARCH_DOMAINS = (
    "tavily.com", "serper.dev", "google.com", "google.co.in", "bing.com", "duckduckgo.com",
    "search.brave.com", "yahoo.com", "perplexity.ai", "you.com", "kagi.com",
)
MAP_DOMAINS = (
    "google.com", "google.co.in", "goo.gl", "g.page", "maps.app", "maps.app.goo.gl",
    "openstreetmap.org", "osm.org", "maps.apple.com", "mappls.com", "wikimapia.org",
)
MAP_MIRROR_DOMAINS = (
    "nearsearch.com", "mymapcity.com", "wheree.com",
)
SOCIAL_DOMAINS = (
    "facebook.com", "fb.com", "instagram.com", "linkedin.com", "twitter.com", "x.com",
    "youtube.com", "youtu.be", "pinterest.com", "threads.net",
)
DIRECTORY_DOMAINS = (
    "justdial.", "indiamart.", "sulekha.", "yellowpages.", "grotal.", "asklaila.",
    "tradeindia.", "exportersindia.", "mapsofindia.", "yelp.", "cylex.", "hotfrog.",
    "magicpin.", "foursquare.", "mouthshut.", "carwale.", "cardekho.",
    "olx.", "quikr.", "zaubacorp.", "tofler.", "tracxn.",
    "okbike.", "mychitti.", "zoneadds.", "bizit.co.in", "yp.infomericainc.com",
    "infomericainc.", "ibphub.", "rivirtual.", "nearsearch.", "mymapcity.",
    "wheree.com", "topiko.", "vyaparify.", "idbf.in", "workindia.", "issuewire.",
    "indianyellowpages.", "jimyellowpages.", "dial4trade.", "kompass.",
    "trustpilot.", "ambitionbox.", "glassdoor.",
    "bizcomnetwork.", "shoogle.", "deldure.", "mystreetbiz.", "roadserve.", "cybo.",
)
CHAIN_PORTAL_DOMAINS = (
    "gomechanic.in", "mytvs.in", "workshops.totalenergies.in", "castrol.com",
    "mobil.co.in", "pitstop.in", "automovill.com", "gaadimech.com", "wisedrive.com",
    "icarservice.in", "mechanicsway.com", "onelink.me",
)
AGGREGATORS = (
    "justdial.", "indiamart.", "sulekha.", "yellowpages", "grotal.", "asklaila.", "tradeindia.",
    "exportersindia.", "mapsofindia", "yelp.", "cylex", "hotfrog", "magicpin", "wikimapia", "foursquare.",
    "facebook.", "instagram.", "linkedin.", "twitter.", "x.com", "youtube.", "mouthshut.", "carwale.",
    "cardekho.", "olx.", "quikr.", "zaubacorp.", "tofler.", "tracxn.", "google.", "goo.gl", "g.page", "maps.app",
    "okbike.", "mychitti.", "zoneadds.", "bizit.co.in", "infomericainc.", "ibphub.", "rivirtual.",
    "nearsearch.", "mymapcity.", "wheree.com", "topiko.", "vyaparify.", "idbf.in", "workindia.",
    "issuewire.", "tavily.", "serper.", "bing.", "duckduckgo.",
    "bizcomnetwork.", "shoogle.", "deldure.", "mystreetbiz.", "roadserve.", "cybo.",
)
NO_FETCH = ("linkedin.", "justdial.", "indiamart.", "facebook.", "instagram.", "twitter.", "x.com", "tavily.com")
DIRECTORY_URL_HINTS = (
    "/knowledge/company/", "/listing/", "/listings/", "/companydesc/",
    "/service-provider-profile/", "/garage.php", "/store/", "/card/",
    "/ad/", "/classifieds/", "/in-biz/",
)

def host_matches(host: str | None, pattern: str) -> bool:
    """Match exact host, subdomain (e.g. foo.wheree.com), or legacy prefix (e.g. 'justdial.')."""
    if not host or not pattern:
        return False
    h = re.sub(r"^www\.", "", host.lower().strip())
    p = pattern.lower().strip()
    if p.endswith("."):
        return p in h
    return h == p or h.endswith("." + p)

def base_domain(url_or_domain: str | None) -> str | None:
    d = domain_of(url_or_domain) if url_or_domain and ("://" in url_or_domain or "/" in url_or_domain) else (url_or_domain or "").lower()
    d = re.sub(r"^www\.", "", d).strip()
    if not d:
        return None
    parts = d.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "org", "net", "in", "com") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return d

def is_search_provider(domain: str | None) -> bool:
    return bool(domain) and any(host_matches(domain, d) for d in SEARCH_DOMAINS)

def is_map_mirror(url_or_domain: str | None) -> bool:
    if not url_or_domain:
        return False
    low = url_or_domain.lower()
    d = domain_of(url_or_domain) if "://" in url_or_domain or "/" in url_or_domain else re.sub(r"^www\.", "", low)
    if d and any(host_matches(d, m) for m in MAP_MIRROR_DOMAINS + MAP_DOMAINS):
        return True
    return "utm_medium=gbp" in low or "utm_medium=gmb" in low

def is_social_profile(domain: str | None) -> bool:
    return bool(domain) and any(host_matches(domain, s) for s in SOCIAL_DOMAINS)

def is_directory_or_portal(url_or_domain: str | None) -> bool:
    if not url_or_domain:
        return False
    low = url_or_domain.lower()
    d = domain_of(url_or_domain) if "://" in url_or_domain or "/" in url_or_domain else re.sub(r"^www\.", "", low)
    if d and any(host_matches(d, a) for a in DIRECTORY_DOMAINS + AGGREGATORS):
        return True
    return any(h in low for h in DIRECTORY_URL_HINTS)

def classify_domain(url_or_domain: str | None) -> str:
    d = domain_of(url_or_domain) if url_or_domain and ("://" in url_or_domain or "/" in url_or_domain) else (url_or_domain or "").lower()
    d = re.sub(r"^www\.", "", d)
    if not d:
        return "unknown"
    if any(host_matches(d, s) for s in SEARCH_DOMAINS):
        if "google." in d and url_or_domain and ("maps" in url_or_domain.lower() or "place_id:" in url_or_domain.lower()):
            return "map_portal"
        return "search_provider"
    if any(host_matches(d, m) for m in MAP_DOMAINS):
        return "map_portal"
    if any(host_matches(d, s) for s in SOCIAL_DOMAINS):
        return "social_profile"
    if any(host_matches(d, m) for m in MAP_MIRROR_DOMAINS):
        return "directory_aggregator"
    if any(host_matches(d, c) for c in CHAIN_PORTAL_DOMAINS):
        return "chain_portal"
    if is_directory_or_portal(url_or_domain):
        return "directory_aggregator"
    return "first_party_candidate"

def is_aggregator(domain: str | None) -> bool:
    return bool(domain) and (
        any(host_matches(domain, a) for a in AGGREGATORS + DIRECTORY_DOMAINS + SEARCH_DOMAINS + SOCIAL_DOMAINS)
    )

def may_fetch(domain: str | None) -> bool:
    return bool(domain) and not any(host_matches(domain, a) for a in NO_FETCH)
