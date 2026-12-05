"""Four separate, explainable scores (0-100). Each carries components with evidence ids and a basis
(verified | estimated | missing). Weights are configurable, UNCALIBRATED priors."""
from __future__ import annotations
from .facts import workforce_estimate

def _c(label, pts, mx, basis, evidence_ids=None, note=""):
    return dict(label=label, points=round(pts, 1), max=mx, basis=basis, evidence_ids=evidence_ids or [], note=note)

def _sum(components):
    mx = sum(c["max"] for c in components)
    return round(100 * sum(c["points"] for c in components) / mx, 1) if mx else 0.0

def suitability(f, cfg) -> dict:
    comps = []
    # Only verified/attributable service claims count toward suitability score (directory echoes ignored)
    vtasks = f.get("verified_tasks") if "verified_tasks" in f else f["tasks"]
    n_cat, total_cat = len(vtasks), len(cfg["task_categories"])
    ev = [i for v in vtasks.values() for i in v][:6]
    comps.append(_c("Variety of hands-on tasks", 30 * min(n_cat, 6) / 6, 30, "verified" if n_cat else "missing", ev,
                    f"{n_cat}/{total_cat} task categories evidenced"))
    wf = workforce_estimate(f)
    if wf:
        hi = wf["high"]
        pts = 25 if hi >= 10 else 18 if hi >= 5 else 10 if hi >= 3 else 4
        comps.append(_c("Estimated workers", pts, 25, "estimated", [wf["evidence_id"]], wf["basis"]))
    else:
        comps.append(_c("Estimated workers", 0, 25, "missing", [], "no workforce or bay evidence"))
    if f["bays"]:
        n = f["bays"]["n"]; comps.append(_c("Service bays", 15 if n >= 4 else 9 if n >= 2 else 4, 15, "verified", [f["bays"]["evidence_id"]], f"{n} bays"))
    else:
        comps.append(_c("Service bays", 0, 15, "missing"))
    if f["branches"] and f["branches"].get("verified", True):
        n = f["branches"]["n"]; comps.append(_c("Number of branches", 10 if n >= 2 else 4, 10, "verified", [f["branches"]["evidence_id"]], f"{n} verified sites"))
    else:
        comps.append(_c("Number of branches", 0, 10, "missing", [], "unknown or unverified third-party claim ignored"))
    comps.append(_c("Manual work intensity (category prior)", 10, 10, "estimated", [], f"{cfg.get('sub_industry', 'hands-on work')} is inherently hands-on (assumption)"))
    comps.append(_c("Workspace recording suitability", 0, 10, "missing", [], "no workspace visibility evidence yet; needs a photo/visit"))
    return dict(score=_sum(comps), components=comps)

def confidence(assess, f) -> dict:
    comps = [
        _c("P(live) from independent evidence", 60 * assess["p_live"], 60, "verified" if assess["p_live"] else "missing"),
        _c("Independent source groups", 15 * min(assess["n_independent"], 3) / 3, 15, "verified" if assess["n_independent"] else "missing",
           note=f"{assess['n_independent']} groups: {', '.join(assess['pos_groups']) or 'none'}"),
        _c("Dated recent activity", 15 if assess["fresh_activity"] else 0, 15, "verified" if assess["fresh_activity"] else "missing",
           [assess["fresh_activity"]["evidence_id"]] if assess["fresh_activity"] else []),
        _c("Phone/address consistency", 0 if assess["phone_conflict"] else 10, 10,
           "verified" if not assess["phone_conflict"] else "missing", note="conflicting phone numbers" if assess["phone_conflict"] else ""),
    ]
    s = _sum(comps)
    if assess["contradiction"]:
        s = round(s * 0.6, 1)
    return dict(score=s, components=comps)

def contact_accessibility(contacts) -> dict:
    people = [c for c in contacts if c["channel"] == "person"]
    # Directory-only unverified channels receive 0 points
    chans = [c for c in contacts if c["channel"] not in ("person", "none") and c.get("attribution_type") != "directory" and c.get("status") != "unverified_directory"]
    owner = next((p for p in people if p["role_rank"] <= 2), None)
    mgr = next((p for p in people if 3 <= p["role_rank"] <= 5), None)
    ids = lambda c: __import__("json").loads(c["evidence_ids"]) if isinstance(c["evidence_ids"], str) else c["evidence_ids"]
    comps = []
    comps.append(_c("Identifiable owner", (40 if owner["status"] == "verified" else 20) if owner else 0, 40,
                    (owner["status"] if owner else "missing"), ids(owner) if owner else [], owner["name"] if owner else ""))
    comps.append(_c("Identifiable manager", (10 if mgr["status"] == "verified" else 5) if mgr else 0, 10,
                    (mgr["status"] if mgr else "missing"), ids(mgr) if mgr else [], mgr["name"] if mgr else ""))
    ph = [c for c in chans if c["channel"] in ("mobile", "landline")]
    vph = [c for c in ph if c["channel_verified"]]
    comps.append(_c("Business phone", 25 if vph else 12 if ph else 0, 25, "verified" if vph else "inferred" if ph else "missing",
                    ids((vph or ph)[0]) if ph else [], "" if vph else "inferred/single source" if ph else ""))
    em = [c for c in chans if c["channel"] == "email"]
    vem = [c for c in em if c["channel_verified"]]
    comps.append(_c("Email", 15 if vem else 7 if em else 0, 15,
                    "verified" if vem else "inferred" if em else "missing", ids((vem or em)[0]) if em else []))
    wa_verified = any(c["channel"] == "whatsapp" and c["channel_verified"] for c in chans)
    wa_any = any(c["channel"] == "whatsapp" for c in chans) or any(c["channel"] == "mobile" for c in chans)
    comps.append(_c("WhatsApp-capable channel", 10 if wa_verified else 4 if wa_any else 0, 10,
                    "verified" if wa_verified else "inferred" if wa_any else "missing",
                    note="verified WhatsApp channel" if wa_verified else "inferred from mobile/unverified link" if wa_any else ""))
    return dict(score=_sum(comps), components=comps)

def feasibility(f, cfg, biz) -> dict:
    comps = []
    if f["chain"]:
        comps.append(_c("Independent ownership", 0, 35, "verified", [f["chain"]["evidence_id"]], f"looks like a franchise/chain: {f['chain']['value']}"))
    else:
        comps.append(_c("Independent ownership", 35, 35, "estimated", [], "no chain/franchise signal found (absence, not proof)"))
    if f["branches"] and f["branches"].get("verified", True):
        n = f["branches"]["n"]
        comps.append(_c("Number of locations", 25 if n == 1 else 18 if n <= 3 else 8, 25, "verified", [f["branches"]["evidence_id"]], f"{n} verified sites"))
    else:
        comps.append(_c("Number of locations", 15, 25, "estimated", [], "unknown; assumed single site"))
    own = bool(f["owner"])
    comps.append(_c("Owner-run signal (simple approval)", 25 if own else 8, 25, "verified" if own else "estimated",
                    [f["owner"][0]["evidence_id"]] if own else [], "owner/proprietor named on a source" if own else "unknown"))
    comps.append(_c("Partnership information public", 0, 15, "missing", [], "no public partnership/onboarding information found"))
    return dict(score=_sum(comps), components=comps)

def total(scores: dict, weights: dict) -> float:
    wsum = sum(weights.values())
    return round(sum(scores[k]["score"] * w for k, w in weights.items()) / wsum, 1)

def priority(total_score: float, state: str, has_channel: bool, cfg_thresholds=(60, 40)) -> str:
    if state in ("rejected", "likely_closed") or not has_channel:
        return "Low"
    if total_score >= cfg_thresholds[0] and state in ("verified_active", "likely_active"):
        return "High"
    if total_score >= cfg_thresholds[1]:
        return "Medium"
    return "Low"
