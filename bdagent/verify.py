"""Three-state operational assessment from consolidated evidence.
Rules: absence != closure; same-group evidence counts once; OPERATIONAL is a weak default; dead site alone != closed;
closure needs cross-checking before reject. Weights are UNCALIBRATED priors."""
from __future__ import annotations
from datetime import datetime, timezone
from .config import FRESH_ACTIVITY_DAYS
from .evidence import age_days, freshness, independence_group
from .normalize import domain_of, is_aggregator, is_directory_or_portal, is_map_mirror, is_search_provider

POS_EXIST = {"exists", "business_status", "recent_activity", "site_updated", "category"}

def _weight(e, ref, consistency=1.0):
    ct = e["claim_type"]
    uses_obs = ct in ("business_status", "exists", "closure", "relocation")
    f = freshness(ct if ct in ("recent_activity", "business_status", "site_updated", "exists", "closure") else "exists",
                  e["published_at"], e["observed_at"], ref, uses_obs)
    f = 0.6 if f is None else f      # unknown date => moderate, never zero, never full
    return e["reliability"] * f * consistency * max(e["confidence"], 0.3), f

def _effective_group(e: dict) -> str:
    url = e.get("source_url")
    dom = domain_of(url)
    if url and (is_aggregator(dom) or is_directory_or_portal(url) or is_map_mirror(url) or is_search_provider(dom)):
        return independence_group(e.get("source_name"), e["source_type"], url, lineage=e.get("lineage"))
    return e["independence_group"]

def assess(evidence: list[dict], ref: datetime | None = None) -> dict:
    ref = ref or datetime.now(timezone.utc)
    pos, neg = {}, {}
    fresh_activity = None
    google_closed_perm = False
    wrong_cat = any(e["claim_type"] == "category" and e["polarity"] == "negative" for e in evidence)
    notes = []
    # phone consistency: do independent groups agree?
    phones: dict[str, set] = {}
    for e in evidence:
        if e["claim_type"] == "phone":
            phones.setdefault(e["claim_value"], set()).add(_effective_group(e))
    n_phones = len(phones)
    consistency = 1.0 if n_phones <= 1 else 0.85
    closed_groups = {_effective_group(e) for e in evidence
                     if e["claim_type"] == "business_status" and e["claim_value"] == "CLOSED_PERMANENTLY"}
    for e in evidence:
        ct = e["claim_type"]
        g = _effective_group(e)
        if g in closed_groups and e["polarity"] == "positive" and ct in ("exists", "category", "phone", "address"):
            continue      # a provider listing a place as permanently closed is not evidence that it is live
        if ct == "business_status":
            v = e["claim_value"]
            if v == "OPERATIONAL":
                w, _ = _weight(e, ref, consistency); w *= 0.5          # default state, not activity
                pos[g] = max(pos.get(g, 0), w)
            elif v == "CLOSED_PERMANENTLY":
                w, _ = _weight(e, ref); w = min(0.95, w * 1.25)     # explicit provider closure flag is a strong signal
                neg[g] = max(neg.get(g, 0), w)
                google_closed_perm = True
            elif v == "CLOSED_TEMPORARILY":
                w, _ = _weight(e, ref); neg[g] = max(neg.get(g, 0), w * 0.5)
            continue
        if e["polarity"] == "positive" and ct in ("exists", "recent_activity", "site_updated", "category", "phone", "address", "services"):
            w, f = _weight(e, ref, consistency)
            if ct in ("category", "services", "phone", "address"):
                w *= 0.7             # indicates existence of a listing/page, weaker than activity
            pos[g] = max(pos.get(g, 0), w)
            if ct == "recent_activity" and e["source_type"] in ("first_party_site", "provider_api", "owner_reply", "manual", "third_party_site"):
                a = age_days(e["published_at"], ref)
                if a is not None and a <= FRESH_ACTIVITY_DAYS and (fresh_activity is None or a < fresh_activity["age"]):
                    fresh_activity = {
                        "age": a,
                        "evidence_id": e["id"],
                        "claim": e["claim_value"],
                        "published_at": e["published_at"],
                        "source_url": e.get("source_url"),
                        "source_type": e["source_type"],
                        "quote": e.get("quote"),
                    }
        elif e["polarity"] == "negative" and ct in ("closure", "relocation"):
            w, _ = _weight(e, ref); g = e["independence_group"]; neg[g] = max(neg.get(g, 0), w)
    n_neg_groups = len(neg)
    # Exclude 'directory-aggregate' from contributing to P(live) whenever any authoritative
    # non-directory group is present (directories mirror Google/company pages and must not tip P_live >= 0.6).
    weak_groups = []
    if "directory-aggregate" in pos and any(g != "directory-aggregate" for g in pos):
        pos.pop("directory-aggregate", None)
        weak_groups.append("directory-aggregate")
        notes.append("directory-aggregate excluded from P(live) and confirmation count")
    n_pos_groups = len(pos)
    n_confirming = n_pos_groups
    p_live = 1.0
    for w in pos.values(): p_live *= (1 - min(w, 0.95))
    p_live = round(1 - p_live, 3) if pos else 0.0
    p_closed = 1.0
    for w in neg.values(): p_closed *= (1 - min(w, 0.95))
    p_closed = round(1 - p_closed, 3) if neg else 0.0
    contradiction = p_closed >= 0.3 and p_live >= 0.4

    if wrong_cat and n_confirming <= 1 and not any(e["claim_type"] == "category" and e["polarity"] == "positive" for e in evidence):
        state, why = "rejected", "category evidence indicates wrong target category"
    elif n_neg_groups >= 2 and p_closed >= 0.7 and p_closed > p_live:
        state, why = "rejected", f"closure signals from {n_neg_groups} independent groups (P_closed={p_closed})"
    elif p_closed >= 0.6 and p_closed > p_live:
        state, why = "likely_closed", "closure signal not yet cross-checked by a second independent group"
        if google_closed_perm: notes.append("Google CLOSED_PERMANENTLY; verify movedPlaceId/phone before rejecting")
    elif contradiction:
        state, why = "needs_review", "contradictory evidence"
    elif n_confirming >= 2 and fresh_activity and p_live >= 0.6 and p_closed < 0.2:
        state, why = "verified_active", "≥2 independent confirming groups + dated recent activity, no contradiction"
    elif (n_confirming >= 2 and p_live >= 0.5) or (n_confirming >= 1 and fresh_activity and p_live >= 0.45):
        state, why = "likely_active", "supported by evidence but missing independent verification or dated recent activity"
    else:
        state, why = "needs_review", "insufficient independent evidence; unknown is not closed"
    group_details = {g: round(w, 3) for g, w in sorted(pos.items())}
    explanation = (
        f"{state}: {why}. Confirming groups ({n_confirming}/{n_pos_groups}): "
        + (", ".join(sorted(pos)) or "none")
        + (f". Fresh activity: {fresh_activity['claim']}" if fresh_activity else ". No dated recent activity within window.")
    )
    return dict(state=state, reason=why, p_live=p_live, p_closed=p_closed, pos_groups=sorted(pos), neg_groups=sorted(neg),
                n_independent=n_confirming, n_pos_groups=n_pos_groups, fresh_activity=fresh_activity,
                fresh_window_days=FRESH_ACTIVITY_DAYS, contradiction=contradiction, phone_conflict=n_phones > 1,
                n_distinct_phones=n_phones, notes=notes, group_details=group_details, explanation=explanation,
                weights_status="uncalibrated priors")
