"""Append-only evidence store, source reliability, independence groups, freshness decay."""
from __future__ import annotations
import hashlib, json, re
from datetime import datetime, timedelta, timezone
from .config import RELIABILITY, HALF_LIFE_DAYS
from .db import Database, now, new_id
from .normalize import (base_domain, classify_domain, domain_of, is_aggregator,
                        is_directory_or_portal, is_map_mirror, is_search_provider, is_social_profile)

CLAIM_TYPES = {"exists", "business_status", "recent_activity", "site_updated", "phone", "email", "address", "website",
               "owner", "manager", "services", "workforce", "bays", "branches", "category", "closure", "relocation",
               "chain", "social", "whatsapp", "contact_form", "note"}

def classify_source_role(provider: str | None, source_type: str, url: str | None, lineage: str | None = None) -> str:
    """Classify provenance role cleanly for lineage tracking and auditability."""
    d = domain_of(url)
    if provider in ("google_places", "serper_maps", "serper_places") or (d and ("google." in d or "goo.gl" in d or "g.page" in d or "maps.app" in d)):
        return "google_maps"
    if provider == "osm" or (d and "openstreetmap" in d):
        return "osm"
    if source_type == "manual":
        return "manual"
    if source_type == "owner_reply":
        return "owner_reply"
    if url and is_map_mirror(url) or (lineage and "google_mirror" in lineage):
        return "directory_google_mirror"
    if d and is_search_provider(d):
        return "search_provider"
    if d and is_social_profile(d):
        return "social_profile"
    if source_type == "directory" or (url and is_directory_or_portal(url)) or (d and is_aggregator(d)):
        return "third_party_directory"
    if source_type == "first_party_site":
        return "first_party_company"
    if source_type == "search_snippet":
        return "search_result"
    return "third_party_reporting"

def independence_group(provider: str | None, source_type: str, url: str | None, lineage: str | None = None) -> str:
    """Records that derive from the same underlying data share a group and count once.
    - Google Text Search & Place Details -> 'google'
    - Maps/GBP mirrors (wheree, mymapcity, nearsearch, utm_medium=gbp) -> 'google'
    - Directories & aggregators (search or scrape) -> 'directory-aggregate'
    - Search snippet + scrape of the same company/reporting domain -> 'site:<domain>' (counts once)
    """
    d = domain_of(url)
    if provider in ("google_places", "serper_maps", "serper_places") or (d and ("google." in d or "goo.gl" in d or "g.page" in d or "maps.app" in d)):
        return "google"
    if provider == "osm" or (d and "openstreetmap" in d):
        return "osm"
    if source_type == "manual":
        return f"manual:{d or 'note'}"
    if source_type == "owner_reply":
        return "owner_reply"
    if url and is_map_mirror(url) or (lineage and "google_mirror" in lineage):
        return "google"
    if source_type == "directory" or (url and is_directory_or_portal(url)) or (d and is_aggregator(d)) or (lineage and "directory" in lineage):
        if d and is_search_provider(d):
            return f"search_provider:{base_domain(d) or d}"
        if d and is_social_profile(d) and source_type == "third_party_site":
            return f"social:{base_domain(d) or d}"
        return "directory-aggregate"
    if d and is_search_provider(d):
        return f"search_provider:{base_domain(d) or d}"
    if source_type in ("first_party_site", "search_snippet", "third_party_site"):
        bd = base_domain(d) if d and classify_domain(d) == "chain_portal" else d
        return f"site:{bd}" if bd else ("site:unknown" if source_type == "first_party_site" else "web:unknown")
    return f"web:{d}" if d else "web:unknown"

def reliability_for(source_type: str, extractor: str) -> float:
    base = RELIABILITY.get(source_type, 0.4)
    return round(base * (0.8 if extractor.startswith("llm") else 1.0), 3)

def _p(s, ref: datetime | None = None):
    if not s:
        return None
    s_clean = str(s).strip()
    try:
        d = datetime.fromisoformat(s_clean.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    # Relative search-engine dates (< 12 months only; never '1 year ago' or vague strings)
    rel = re.fullmatch(r"(\d+)\s+(hour|hours|day|days|week|weeks|month|months)\s+ago", s_clean.lower())
    if rel:
        n, unit = int(rel.group(1)), rel.group(2)
        base = ref or datetime.now(timezone.utc)
        if unit.startswith("hour"):
            return base - timedelta(hours=n)
        if unit.startswith("day"):
            return base - timedelta(days=n)
        if unit.startswith("week"):
            return base - timedelta(days=7 * n)
        if unit.startswith("month") and n <= 11:
            return base - timedelta(days=30 * n)
        return None
    # Normalize common abbreviated month variant 'Sept' -> 'Sep'
    norm = re.sub(r"\bSept\b", "Sep", s_clean, flags=re.I).replace(",", "")
    for fmt in ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y", "%d/%m/%Y", "%d-%m-%Y"):
        for cand_str in (s_clean[:10], norm):
            try:
                d = datetime.strptime(cand_str, fmt)
                return d.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    return None

def age_days(date_str: str | None, ref: datetime | None = None) -> float | None:
    d = _p(date_str)
    if d is None:
        return None
    return max(0.0, ((ref or datetime.now(timezone.utc)) - d).total_seconds() / 86400)

def freshness(claim_type: str, published_at: str | None, observed_at: str | None, ref=None,
              uses_observation: bool = False) -> float | None:
    """0.5 ** (age/half_life). published_at is the source's own date. observed_at is only used for claims that
    describe current state at retrieval time (e.g. a provider's businessStatus), never for activity claims.
    Returns None when no usable date exists (=> freshness unknown, NOT zero)."""
    a = age_days(published_at, ref)
    if a is None and uses_observation:
        a = age_days(observed_at, ref)
    if a is None:
        return None
    return 0.5 ** (a / HALF_LIFE_DAYS.get(claim_type, HALF_LIFE_DAYS["default"]))

def add_evidence(db: Database, *, business_id: str, run_id: str | None, source_name: str, source_url: str | None,
                 source_type: str, claim_type: str, claim_value, quote: str | None = None,
                 published_at: str | None = None, polarity: str = "neutral", confidence: float = 0.7,
                 extractor: str = "rule", provider: str | None = None, observed_at: str | None = None,
                 parent_evidence_id: str | None = None, lineage: str | None = None) -> str | None:
    """Insert one evidence row. Idempotent per (claim, source, day). Returns evidence id or None if already present."""
    assert claim_type in CLAIM_TYPES, claim_type
    assert polarity in ("positive", "negative", "neutral")
    observed_at = observed_at or now()
    val = claim_value if isinstance(claim_value, str) else json.dumps(claim_value, sort_keys=True)
    fp = hashlib.sha1("|".join([business_id, source_name, source_url or "", claim_type, val,
                                observed_at[:10]]).encode()).hexdigest()
    if db.one("SELECT 1 FROM evidence WHERE fingerprint=?", (fp,)):
        return None
    eid = new_id("ev")
    dom = domain_of(source_url)
    prov = provider or source_name
    grp = independence_group(prov, source_type, source_url, lineage=lineage)
    lin = lineage or classify_source_role(prov, source_type, source_url, lineage=lineage)
    db.x("""INSERT INTO evidence(id,fingerprint,business_id,run_id,source_name,source_url,source_type,claim_type,
            claim_value,quote,published_at,observed_at,reliability,independence_group,polarity,confidence,extractor,
            source_domain,parent_evidence_id,lineage)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
           (eid, fp, business_id, run_id, source_name, source_url, source_type, claim_type, val,
            (quote or "")[:400] or None, published_at, observed_at, reliability_for(source_type, extractor),
            grp, polarity, round(min(max(confidence, 0), 1), 3), extractor, dom, parent_evidence_id, lin))
    return eid

def evidence_for(db: Database, business_id: str) -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM evidence WHERE business_id=? ORDER BY observed_at, id", (business_id,))]

def valid_evidence_for(db: Database, business_id: str) -> list[dict]:
    """Return evidence rows excluding historical claims from domains later rejected for this business."""
    ev = evidence_for(db, business_id)
    biz = db.one("SELECT website_domain, website_status FROM businesses WHERE id=?", (business_id,))
    valid_dom = biz["website_domain"] if (biz and biz["website_status"] == "validated") else None
    rej_doms = {
        domain_of(r["url"])
        for r in db.q("SELECT url FROM website_candidates WHERE business_id=? AND status='rejected'", (business_id,))
        if domain_of(r["url"])
    }
    if valid_dom:
        rej_doms.discard(valid_dom)
    if not rej_doms:
        return ev
    out = []
    for e in ev:
        dom = domain_of(e.get("source_url"))
        if dom in rej_doms and e["source_type"] == "first_party_site" and e["claim_type"] != "note":
            continue
        out.append(e)
    return out
