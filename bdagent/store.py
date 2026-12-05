"""Business upsert with multi-field dedupe. Rules (never merge on name alone):
 1. same provider ref                              -> same business
 2. phone match AND (name>=70 OR <300m)            -> merge
 3. website domain match AND name>=60              -> merge
 4. name>=90 AND <150m                             -> merge
 5. name>=80 AND (<400m or no geo) other evidence  -> NOT merged; recorded in dup_candidates for human review."""
from __future__ import annotations
import hashlib, json
from .db import Database, now
from .normalize import (norm_name, core_name, name_similarity, norm_phone, split_phones, norm_address, pincode,
                        domain_of, haversine_m, is_aggregator)
from .providers.base import Candidate

def _bid(c: Candidate, p10, environment: str = "assessment") -> str:
    salt = "|demo" if environment == "demo" else ""
    return "b_" + hashlib.sha1(f"{core_name(c.name)}|{p10 or ''}|{c.provider}|{c.ref}{salt}".encode()).hexdigest()[:12]

def find_match(db: Database, c: Candidate, city: str, environment: str = "assessment") -> tuple[str | None, str, list]:
    env = environment or "assessment"
    r = db.one(
        """SELECT sr.business_id FROM source_records sr
           JOIN businesses b ON b.id = sr.business_id
           WHERE sr.provider=? AND sr.provider_ref=? AND COALESCE(b.environment,'assessment')=?""",
        (c.provider, c.ref, env),
    )
    if r:
        return r["business_id"], "same_source_ref", []
    phones = split_phones(c.phone)
    dom = domain_of(c.website)
    dom = None if is_aggregator(dom) else dom
    pool = db.q("SELECT * FROM businesses WHERE city=? AND COALESCE(environment,'assessment')=?", (city, env))
    maybe = []
    for b in pool:
        sim = name_similarity(c.name, b["name"])
        dist = haversine_m(c.lat, c.lng, b["lat"], b["lng"])
        if phones and b["phone_norm"] and b["phone_norm"] in phones and (sim >= 70 or (dist is not None and dist < 300)):
            return b["id"], "phone+name_or_geo", []
        if dom and b["website_domain"] == dom and sim >= 60:
            return b["id"], "website+name", []
        if sim >= 90 and dist is not None and dist < 150:
            return b["id"], "name+geo", []
        if sim >= 80 and (dist is None or dist < 400):
            maybe.append((b["id"], sim, "similar name, nearby/unknown location"))
    return None, "new", maybe

def upsert_candidate(db: Database, run_id: str, c: Candidate, *, city: str, area: str | None, industry: str,
                     sub_industry: str, environment: str | None = None) -> tuple[str, bool]:
    """Returns (business_id, is_new). Transactional; safe to call again after an interrupted run."""
    with db.tx():
        if not environment:
            rr = db.one("SELECT environment FROM runs WHERE id=?", (run_id,))
            environment = (rr["environment"] if rr and rr["environment"] else "assessment")
        bid, how, maybe = find_match(db, c, city, environment=environment)
        phones = split_phones(c.phone)
        p10 = phones[0] if phones else None
        dom = domain_of(c.website)
        is_new = bid is None
        if is_new:
            bid = _bid(c, p10, environment=environment)
            db.x("""INSERT OR IGNORE INTO businesses(id,name,norm_name,core_name,city,area,address,pincode,lat,lng,phone,
                    phone_norm,website,website_domain,industry,sub_industry,created_at,environment)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (bid, c.name.strip(), norm_name(c.name), core_name(c.name), city, area, c.address, pincode(c.address),
                    c.lat, c.lng, c.phone, p10, c.website, dom, industry, sub_industry, now(), environment))
            for other, sim, why in maybe:
                a, b = sorted([bid, other])
                db.x("INSERT OR IGNORE INTO dup_candidates(a,b,score,reason) VALUES(?,?,?,?)", (a, b, sim, why))
        else:
            # fill gaps only; never overwrite existing facts (evidence table keeps every observation)
            b = db.one("SELECT * FROM businesses WHERE id=?", (bid,))
            upd = {}
            if not b["phone_norm"] and p10: upd.update(phone=c.phone, phone_norm=p10)
            if not b["website"] and c.website and not is_aggregator(dom): upd.update(website=c.website, website_domain=dom)
            if not b["address"] and c.address: upd.update(address=c.address, pincode=pincode(c.address))
            if b["lat"] is None and c.lat is not None: upd.update(lat=c.lat, lng=c.lng)
            if upd:
                db.x(f"UPDATE businesses SET {','.join(k+'=?' for k in upd)} WHERE id=?", (*upd.values(), bid))
        db.x("""INSERT OR IGNORE INTO source_records(business_id,run_id,provider,provider_ref,query,url,observed_at,payload_json)
                VALUES(?,?,?,?,?,?,?,?)""",
             (bid, run_id, c.provider, c.ref, None, c.url, now(),
              json.dumps({"name": c.name, "extra": c.extra} if c.provider != "google_places" else {"extra": c.extra})))
        if c.address:
            db.x("INSERT OR IGNORE INTO locations(business_id,address,lat,lng,area,source) VALUES(?,?,?,?,?,?)",
                 (bid, c.address if c.provider != "google_places" else c.address, c.lat, c.lng, area, c.provider))
        db.x("""INSERT INTO run_businesses(run_id,business_id,first_seen_at,last_seen_at) VALUES(?,?,?,?)
                ON CONFLICT(run_id,business_id) DO UPDATE SET last_seen_at=excluded.last_seen_at""",
             (run_id, bid, now(), now()))
        return bid, is_new

def _verified_owners(db: Database, bid: str, run_id: str) -> set[str]:
    rows = db.q(
        "SELECT name FROM contacts WHERE business_id=? AND run_id=? AND channel='person' AND role_rank<=2 AND status='verified'",
        (bid, run_id),
    )
    return {norm_name(r["name"]) for r in rows if r["name"] and norm_name(r["name"])}

def _shared_directory_domains(db: Database, bid: str) -> set[str]:
    doms = set()
    for r in db.q("SELECT source_url, source_type FROM evidence WHERE business_id=?", (bid,)):
        d = domain_of(r["source_url"])
        if d and is_aggregator(d):
            doms.add(d)
    return doms

def resolve_companies(db: Database, run_id: str) -> dict:
    """Post-enrichment company-level deduplication before qualification/ranking.
    Never deletes businesses or evidence. Records company identity and review duplicates
    in company_resolutions and dup_candidates."""
    bizs = [
        dict(r) for r in db.q(
            """SELECT b.*, COALESCE(s.p_live, 0) AS p_live, COALESCE(s.total, 0) AS prev_total
               FROM run_businesses rb
               JOIN businesses b ON b.id = rb.business_id
               LEFT JOIN scores s ON s.business_id = b.id AND s.run_id = rb.run_id
               WHERE rb.run_id = ?""",
            (run_id,),
        )
    ]
    # Canonical preference: validated website -> phone -> multiple sources -> p_live -> id
    src_counts = {
        r["business_id"]: r["c"]
        for r in db.q(
            "SELECT business_id, COUNT(DISTINCT provider) c FROM source_records WHERE business_id IN (SELECT business_id FROM run_businesses WHERE run_id=?) GROUP BY business_id",
            (run_id,),
        )
    }
    owners = {b["id"]: _verified_owners(db, b["id"], run_id) for b in bizs}
    dir_doms = {b["id"]: _shared_directory_domains(db, b["id"]) for b in bizs}
    bizs.sort(
        key=lambda b: (
            -(1 if b.get("website_status") == "validated" else 0),
            -(1 if b.get("phone_norm") else 0),
            -src_counts.get(b["id"], 0),
            -(b.get("p_live") or 0.0),
            b["id"],
        )
    )
    canonicals: list[dict] = []
    resolutions: dict[str, dict] = {}

    for b in bizs:
        bid = b["id"]
        b_dom = b.get("website_domain")
        b_valid_dom = b_dom if (b.get("website_status") == "validated" and b_dom and not is_aggregator(b_dom)) else None
        matched_canon = None
        match_reason = "unique_company"
        match_status = "canonical"
        indep_branch = 0
        signals = {}

        for c in canonicals:
            cid = c["id"]
            sim = name_similarity(b["name"], c["name"])
            same_core = core_name(b["name"]) == core_name(c["name"])
            dist = haversine_m(b["lat"], b["lng"], c["lat"], c["lng"])
            c_dom = c.get("website_domain")
            c_valid_dom = c_dom if (c.get("website_status") == "validated" and c_dom and not is_aggregator(c_dom)) else None

            # Distinct verified owners => separate independently operated company/branch
            o_b, o_c = owners[bid], owners[cid]
            distinct_owners = bool(o_b and o_c and not (o_b & o_c) and max(
                (name_similarity(x, y) for x in o_b for y in o_c), default=0
            ) < 75)
            if distinct_owners:
                if (b["phone_norm"] and b["phone_norm"] == c["phone_norm"]) or (b_valid_dom and b_valid_dom == c_valid_dom):
                    indep_branch = 1
                    signals["distinct_verified_owners"] = [sorted(o_b), sorted(o_c)]
                continue

            # Strong company-level duplicate rules
            same_phone = bool(b["phone_norm"] and c["phone_norm"] and b["phone_norm"] == c["phone_norm"])
            same_official_dom = bool(b_valid_dom and c_valid_dom and b_valid_dom == c_valid_dom)

            if same_phone and (sim >= 70 or same_core or (dist is not None and dist < 300)):
                matched_canon = c
                match_reason = "shared_phone+name_or_geo"
                match_status = "duplicate_branch"
                signals = {"phone": b["phone_norm"], "name_sim": round(sim, 1), "dist_m": round(dist, 1) if dist is not None else None}
                break
            if same_official_dom and (sim >= 60 or same_core):
                matched_canon = c
                match_reason = "shared_official_domain+name"
                match_status = "duplicate_branch"
                signals = {"domain": b_valid_dom, "name_sim": round(sim, 1), "dist_m": round(dist, 1) if dist is not None else None}
                break
            if sim >= 90 and dist is not None and dist < 150:
                matched_canon = c
                match_reason = "name+geo"
                match_status = "duplicate_branch"
                signals = {"name_sim": round(sim, 1), "dist_m": round(dist, 1)}
                break

            # Review duplicate (do NOT merge, do NOT treat automatically as independent companies)
            shared_dirs = sorted(dir_doms[bid] & dir_doms[cid])
            if (b_dom and c_dom and b_dom == c_dom and is_aggregator(b_dom)):
                shared_dirs = sorted(set(shared_dirs) | {b_dom})
            if (sim >= 90 or same_core) and shared_dirs and not same_phone:
                a_id, b_id = sorted([bid, cid])
                why = f"identical/similar name sharing directory {', '.join(shared_dirs[:2])}"
                db.x("INSERT OR IGNORE INTO dup_candidates(a,b,score,reason) VALUES(?,?,?,?)", (a_id, b_id, sim, why))
                matched_canon = c
                match_status = "needs_duplicate_review"
                match_reason = why
                signals = {"shared_directories": shared_dirs, "name_sim": round(sim, 1), "dist_m": round(dist, 1) if dist is not None else None}
                break
            if sim >= 80 and (dist is None or dist < 400):
                a_id, b_id = sorted([bid, cid])
                db.x("INSERT OR IGNORE INTO dup_candidates(a,b,score,reason) VALUES(?,?,?,?)",
                     (a_id, b_id, sim, "similar name, nearby/unknown location"))

        if matched_canon is not None:
            comp_id = resolutions[matched_canon["id"]]["company_id"]
            canon_id = matched_canon["id"]
            # If flagged for duplicate review (e.g. Sri Lakshmi Motors on shared directory), flag the peer too
            # so neither is automatically qualified without resolution.
            if match_status == "needs_duplicate_review":
                resolutions[canon_id]["status"] = "needs_duplicate_review"
                resolutions[canon_id]["reason"] = match_reason
        else:
            canonicals.append(b)
            comp_id = "co_" + hashlib.sha1(bid.encode()).hexdigest()[:12]
            canon_id = bid
        resolutions[bid] = {
            "business_id": bid,
            "company_id": comp_id,
            "canonical_business_id": canon_id,
            "status": match_status if not (indep_branch and matched_canon is None) else "independent_branch",
            "reason": match_reason if not (indep_branch and matched_canon is None) else "separate verified owner/decision-maker",
            "independent_branch": indep_branch,
            "signals": signals,
        }

    with db.tx():
        db.x("DELETE FROM company_resolutions WHERE run_id=?", (run_id,))
        for bid, res in resolutions.items():
            db.x(
                """INSERT INTO company_resolutions(run_id,business_id,company_id,canonical_business_id,status,reason,independent_branch,signals_json)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (run_id, bid, res["company_id"], res["canonical_business_id"], res["status"],
                 res["reason"], res["independent_branch"], json.dumps(res["signals"])),
            )
            db.x("UPDATE businesses SET company_id=? WHERE id=?", (res["company_id"], bid))

    counts = {"total": len(resolutions), "unique_companies": len(canonicals), "merged_duplicates": 0, "review_duplicates": 0, "independent_branches": 0}
    for res in resolutions.values():
        if res["status"] == "duplicate_branch":
            counts["merged_duplicates"] += 1
        elif res["status"] == "needs_duplicate_review":
            counts["review_duplicates"] += 1
        elif res["independent_branch"]:
            counts["independent_branches"] += 1
    return counts
