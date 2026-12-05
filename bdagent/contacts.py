"""Decision-maker and channel discovery from evidence only. Never invents names or addresses."""
from __future__ import annotations
import json
from .db import Database
from .normalize import classify_domain, domain_of, is_aggregator, is_directory_or_portal, phone_kind

ROLE_RANK = {"owner": 1, "proprietor": 1, "founder": 2, "co-founder": 2, "managing director": 2, "ceo": 2, "director": 3,
             "workshop manager": 3, "service manager": 3, "operations manager": 4, "general manager": 4}

def _is_dir_source(st: str, url: str | None) -> bool:
    if st in ("directory", "search_snippet"):
        return True
    if not url:
        return False
    kind = classify_domain(url)
    if kind in ("directory_aggregator", "search_provider", "social_profile"):
        return True
    # Map portals (google.com/maps, osm) are provider listings, not third-party directory scrapers
    if st in ("provider_api", "osm") and kind == "map_portal":
        return False
    return is_directory_or_portal(url)

def _attribution(evidence_rows: list[dict], biz: dict) -> tuple[str, bool, str]:
    """Classify contact attribution & verification purely from source lineage (never trusting directory boilerplate)."""
    first_party = False
    verified_listing = False
    directory_only = bool(evidence_rows)
    groups = set()
    sources = []
    for e in evidence_rows:
        st = e["source_type"]
        url = e.get("source_url")
        dom = domain_of(url)
        groups.add(e["independence_group"])
        if dom:
            sources.append(dom)
        is_dir = _is_dir_source(st, url)
        if st in ("first_party_site", "owner_reply", "manual") and not is_dir and not (e.get("extractor") or "").startswith("llm"):
            first_party = True
            directory_only = False
        elif st == "provider_api" and not is_dir:
            verified_listing = True
            directory_only = False
        elif not is_dir:
            directory_only = False
    if first_party:
        return "first_party", True, "confirmed on validated first-party or manual source"
    if verified_listing:
        if len(groups) >= 2:
            return "verified_listing", True, f"corroborated across {len(groups)} independent groups"
        return "verified_listing", False, "single business listing source; uncorroborated"
    if directory_only and evidence_rows:
        return "directory", False, f"directory source only ({sources[0] if sources else 'portal'}); unverified attribution"
    return "inferred", len(groups) >= 2, (
        f"corroborated across {len(groups)} groups" if len(groups) >= 2 else "single non-first-party source (inferred)"
    )

def build_contacts(db: Database, run_id: str, business_id: str, evidence: list[dict]) -> list[dict]:
    db.x("DELETE FROM contacts WHERE business_id=? AND run_id=?", (business_id, run_id))   # derived view; evidence is intact
    biz = dict(db.one("SELECT * FROM businesses WHERE id=?", (business_id,)))
    out = []
    people: dict[tuple, dict] = {}
    for e in evidence:
        if e["claim_type"] in ("owner", "manager") and e["polarity"] == "positive":
            if _is_dir_source(e["source_type"], e.get("source_url")):
                continue
            try: v = json.loads(e["claim_value"])
            except (TypeError, ValueError): continue
            if not isinstance(v, dict) or not v.get("name"): continue
            k = (v["name"].lower(), (v.get("designation") or "").lower())
            p = people.setdefault(k, dict(name=v["name"], designation=v.get("designation"), ev_rows=[], ev=[], groups=set(), first=False, urls=[]))
            p["ev_rows"].append(e); p["ev"].append(e["id"]); p["groups"].add(e["independence_group"]); p["urls"].append(e["source_url"])
            p["first"] |= e["source_type"] in ("first_party_site", "owner_reply", "manual") and not e["extractor"].startswith("llm")
    channels: dict[tuple, dict] = {}
    for e in evidence:
        if e["claim_type"] in ("phone", "email", "whatsapp") and e["polarity"] == "positive":
            dom = domain_of(e.get("source_url"))
            val = e["claim_value"]
            # Never attribute a directory operator's own email (e.g. support@okbike.in) to the business
            if e["claim_type"] == "email" and "@" in val:
                edom = val.split("@", 1)[1].lower()
                if is_aggregator(edom) or (dom and is_aggregator(dom) and dom in edom):
                    continue
            if _is_dir_source(e["source_type"], e.get("source_url")):
                # Never adopt a directory-scraped phone unless it already matches the business's verified listing phone
                if e["claim_type"] != "phone" or not biz.get("phone_norm") or val != biz["phone_norm"]:
                    continue
            k = (e["claim_type"], val)
            c = channels.setdefault(k, dict(ev_rows=[], ev=[], groups=set(), first=False, url=e["source_url"]))
            c["ev_rows"].append(e); c["ev"].append(e["id"]); c["groups"].add(e["independence_group"])
            c["first"] |= e["source_type"] in ("first_party_site", "owner_reply", "manual")
    if biz["phone_norm"] and ("phone", biz["phone_norm"]) not in channels:
        channels[("phone", biz["phone_norm"])] = dict(ev_rows=[], ev=[], groups=set(), first=False, url=None)
    for (ct, val), c in channels.items():
        attr, chan_ver, reason = _attribution(c["ev_rows"], biz)
        n = len(c["groups"])
        conf = 0.9 if (chan_ver and n >= 2) else 0.78 if chan_ver else 0.6 if attr == "verified_listing" else 0.25 if attr == "directory" else 0.45
        ch = {"phone": phone_kind(val) if ct == "phone" and len(val) == 10 else ct, "email": "email", "whatsapp": "whatsapp"}[ct]
        st = "unverified_directory" if attr == "directory" else "generic"
        out.append(dict(name=None, designation=None, channel=ch, value=val, source_url=c["url"], status=st,
                        confidence=conf, evidence_ids=c["ev"], role_rank=9, channel_verified=chan_ver,
                        attribution_type=attr, confidence_reason=reason, ownership_verified=0))
    for p in people.values():
        attr, own_ver, reason = _attribution(p["ev_rows"], biz)
        status = "verified" if own_ver else "inferred"
        rank = ROLE_RANK.get((p["designation"] or "").lower(), 5)
        out.append(dict(name=p["name"], designation=p["designation"], channel="person", value=p["name"],
                        source_url=p["urls"][0], status=status, confidence=0.85 if status == "verified" else 0.45,
                        evidence_ids=p["ev"], role_rank=rank, channel_verified=False,
                        attribution_type=attr, confidence_reason=reason, ownership_verified=int(own_ver)))
    for c in out:
        person = c["channel"] == "person"
        db.x("""INSERT OR IGNORE INTO contacts(business_id,run_id,name,designation,channel,value,source_url,status,confidence,
                evidence_ids,role_rank,channel_verified,attribution_type,confidence_reason,ownership_verified)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
             (business_id, run_id, c["name"], c["designation"], c["channel"], c["value"], c["source_url"],
              c["status"] if person else c["status"], c["confidence"], json.dumps(c["evidence_ids"]), c["role_rank"],
              int(c["channel_verified"]), c["attribution_type"], c["confidence_reason"], c["ownership_verified"]))
    if not out:
        db.x("""INSERT OR IGNORE INTO contacts(business_id,run_id,name,designation,channel,value,source_url,status,confidence,
                evidence_ids,role_rank,channel_verified,attribution_type,confidence_reason,ownership_verified)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,0,'none','no attributable contact channel found',0)""",
             (business_id, run_id, None, None, "none", "", None, "not_found", 0.0, "[]", 99))
    return [dict(r) for r in db.q("SELECT * FROM contacts WHERE business_id=? AND run_id=? ORDER BY role_rank, confidence DESC",
                                  (business_id, run_id))]
