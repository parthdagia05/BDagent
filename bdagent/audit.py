"""Read-only retrospective audit engine for historical runs (never modifies evidence or old scores)."""
from __future__ import annotations
import json
from . import verify
from .db import Database
from .evidence import evidence_for, independence_group, valid_evidence_for
from .facts import collect
from .normalize import core_name, domain_of, haversine_m, is_aggregator, is_directory_or_portal, is_search_provider, name_similarity
from .pipeline import check_website_url_policy


def _reclassify_evidence(ev_rows: list[dict], site_policy_ok: bool) -> list[dict]:
    """Return in-memory normalized copies of historical evidence rows under corrected rules."""
    out = []
    for raw in ev_rows:
        e = dict(raw)
        url = e.get("source_url")
        dom = domain_of(url)
        st = e.get("source_type")
        if st == "first_party_site" and (not site_policy_ok or (dom and (is_aggregator(dom) or is_directory_or_portal(url) or is_search_provider(dom)))):
            st = "directory" if (dom and (is_aggregator(dom) or is_directory_or_portal(url))) else "third_party_site"
            e["source_type"] = st
        e["independence_group"] = independence_group(e.get("source_name"), st, url, lineage=e.get("lineage"))
        out.append(e)
    return out


def audit_run(db: Database, run_id: str) -> dict:
    """Perform a non-destructive read-only audit of `run_id` applying all corrected pipeline rules."""
    run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not run:
        raise KeyError(run_id)
    run_d = dict(run)
    scored = [
        dict(r)
        for r in db.q(
            """SELECT s.*, b.name, b.core_name, b.city, b.area, b.lat, b.lng, b.phone_norm, b.website, b.website_domain,
                      b.website_status
               FROM scores s
               JOIN businesses b ON b.id = s.business_id
               WHERE s.run_id=?
               ORDER BY (s.rank IS NULL), s.rank, s.total DESC, b.id""",
            (run_id,),
        )
    ]
    orig_top50 = [r for r in scored if r["rank"] is not None and r["rank"] <= (run_d["target"] or 50)]
    orig_states: dict[str, int] = {}
    for r in scored:
        orig_states[r["state"]] = orig_states.get(r["state"], 0) + 1

    contaminated_websites = []
    contaminated_contacts = []
    unsupported_branches = []
    missing_activity = []
    audited_rows = []

    for r in scored:
        bid = r["business_id"]
        website = r.get("website")
        ok_url, url_reason = check_website_url_policy(website) if website else (False, "no_website")
        raw_ev = [e for e in valid_evidence_for(db, bid) if e.get("run_id") in (run_id, None)]
        norm_ev = _reclassify_evidence(raw_ev, site_policy_ok=ok_url)
        a = verify.assess(norm_ev)
        f = collect(norm_ev)

        if website and not ok_url:
            contaminated_websites.append(
                {
                    "business_id": bid,
                    "name": r["name"],
                    "original_rank": r["rank"],
                    "website": website,
                    "domain": r.get("website_domain"),
                    "reason": url_reason,
                }
            )

        # Contaminated contacts: directory emails/phones when original business had missing or mismatched phone
        dir_contacts = []
        valid_channels = []
        for e in raw_ev:
            if e["claim_type"] in ("phone", "email", "whatsapp") and e["polarity"] == "positive":
                dom = domain_of(e.get("source_url"))
                is_dir = bool(dom and (is_aggregator(dom) or is_directory_or_portal(e.get("source_url")) or is_search_provider(dom)))
                if is_dir:
                    dir_contacts.append({"claim_type": e["claim_type"], "value": e["claim_value"], "source_url": e.get("source_url"), "domain": dom})
                else:
                    valid_channels.append(e)
        if dir_contacts and (not r.get("phone_norm") or any(dc["claim_type"] == "email" for dc in dir_contacts)):
            contaminated_contacts.append(
                {
                    "business_id": bid,
                    "name": r["name"],
                    "original_rank": r["rank"],
                    "phone_norm": r.get("phone_norm"),
                    "contaminated_claims": dir_contacts[:6],
                }
            )

        # Unsupported branch claims (raw claims rejected under first-party rule)
        raw_branches = [e for e in raw_ev if e["claim_type"] == "branches"]
        if raw_branches and not f["branches"]:
            for be in raw_branches:
                try:
                    val = json.loads(be["claim_value"])
                except (TypeError, ValueError):
                    val = {"n": None}
                unsupported_branches.append(
                    {
                        "business_id": bid,
                        "name": r["name"],
                        "original_rank": r["rank"],
                        "claimed_n": val.get("n"),
                        "basis": val.get("basis"),
                        "source_url": be.get("source_url"),
                        "quote": be.get("quote"),
                    }
                )

        if not a["fresh_activity"]:
            missing_activity.append(bid)

        audited_rows.append(
            {
                "business_id": bid,
                "name": r["name"],
                "original_rank": r["rank"],
                "original_state": r["state"],
                "original_priority": r["priority"],
                "original_total": r["total"],
                "phone_norm": r.get("phone_norm"),
                "website": website,
                "website_domain": r.get("website_domain"),
                "website_policy_ok": ok_url,
                "website_policy_reason": url_reason,
                "lat": r.get("lat"),
                "lng": r.get("lng"),
                "recalculated_state": a["state"],
                "recalculated_reason": a["reason"],
                "recalculated_groups": a["pos_groups"],
                "recalculated_n_confirming": a["n_independent"],
                "fresh_activity": a["fresh_activity"],
                "has_valid_channel": bool(valid_channels or r.get("phone_norm")),
                "has_work_evidence": bool(f.get("verified_tasks") or f.get("bays") or f.get("workforce") or f.get("categories")),
                "is_chain": bool(f.get("chain")),
                "contradiction": a["contradiction"],
            }
        )

    # Read-only duplicate clustering across audited records
    dup_clusters = []
    review_clusters = []
    seen_phone: dict[str, list[dict]] = {}
    seen_core_dir: dict[tuple[str, str], list[dict]] = {}
    for row in audited_rows:
        if row["phone_norm"]:
            seen_phone.setdefault(row["phone_norm"], []).append(row)
        dom = row["website_domain"]
        if dom and is_aggregator(dom):
            seen_core_dir.setdefault((core_name(row["name"]), dom), []).append(row)

    duplicate_ids: set[str] = set()
    review_dup_ids: set[str] = set()
    for phone, group in seen_phone.items():
        if len(group) > 1:
            sims = [name_similarity(group[0]["name"], g["name"]) for g in group[1:]]
            if any(s >= 70 for s in sims):
                dup_clusters.append(
                    {
                        "reason": f"shared_phone:{phone}",
                        "members": [{"business_id": g["business_id"], "name": g["name"], "original_rank": g["original_rank"]} for g in group],
                    }
                )
                for g in group[1:]:
                    duplicate_ids.add(g["business_id"])
    for (cname, dom), group in seen_core_dir.items():
        if len(group) > 1:
            review_clusters.append(
                {
                    "reason": f"identical_core_name_shared_directory:{cname}@{dom}",
                    "members": [{"business_id": g["business_id"], "name": g["name"], "original_rank": g["original_rank"]} for g in group],
                }
            )
            for g in group:
                review_dup_ids.add(g["business_id"])

    # Determine survivors under corrected qualification gates
    survivors = []
    recalc_states: dict[str, int] = {}
    exclusion_breakdown: dict[str, int] = {}
    for row in audited_rows:
        bid = row["business_id"]
        st = row["recalculated_state"]
        recalc_states[st] = recalc_states.get(st, 0) + 1
        reasons = []
        if bid in duplicate_ids:
            reasons.append("duplicate_company")
        if bid in review_dup_ids:
            reasons.append("needs_duplicate_review")
        if row["is_chain"]:
            reasons.append("oem_or_chain")
        if st != "verified_active":
            reasons.append(f"state:{st}")
        if not row["fresh_activity"]:
            reasons.append("missing_fresh_activity")
        if not row["has_valid_channel"]:
            reasons.append("no_validated_contact_channel")
        if not row["has_work_evidence"]:
            reasons.append("no_credible_operational_work_evidence")
        if row["contradiction"]:
            reasons.append("contradiction")
        row["recalculated_qualified"] = len(reasons) == 0
        row["recalculated_exclusions"] = reasons
        for rs in reasons:
            exclusion_breakdown[rs] = exclusion_breakdown.get(rs, 0) + 1
        if row["recalculated_qualified"]:
            survivors.append(row)

    # Provider usage failures recorded on the run
    prov_rows = [
        dict(x)
        for x in db.q(
            """SELECT provider, op, ok, COUNT(*) calls, MAX(error) sample_error
               FROM provider_usage WHERE run_id=? GROUP BY provider, op, ok""",
            (run_id,),
        )
    ]
    top50_ids = {r["business_id"] for r in orig_top50}
    orig_top50_survivors = [s for s in survivors if s["business_id"] in top50_ids]

    return {
        "run_id": run_id,
        "read_only": True,
        "original": {
            "status": run_d["status"],
            "target": run_d["target"],
            "researched": len(scored),
            "ranked_top_count": len(orig_top50),
            "states": orig_states,
        },
        "recalculated": {
            "states": recalc_states,
            "survived_total": len(survivors),
            "original_top50_survived": len(orig_top50_survivors),
            "exclusion_breakdown": exclusion_breakdown,
        },
        "findings": {
            "duplicates": dup_clusters,
            "duplicate_review_clusters": review_clusters,
            "contaminated_websites_count": len(contaminated_websites),
            "contaminated_websites": contaminated_websites[:30],
            "contaminated_contacts_count": len(contaminated_contacts),
            "contaminated_contacts": contaminated_contacts[:30],
            "unsupported_branches": unsupported_branches,
            "missing_fresh_activity_total": len(missing_activity),
            "missing_fresh_activity_in_top50": sum(1 for r in orig_top50 if r["business_id"] in set(missing_activity)),
            "provider_usage": prov_rows,
            "degraded_by_provider_failures": any(p["ok"] == 0 for p in prov_rows),
        },
        "survivors": orig_top50_survivors,
    }
