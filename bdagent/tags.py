"""Deterministic explainability tags. Every tag = (label, kind, rule_id, evidence_ids). No LLM, no invented reasons.
kind: verified | estimated | missing | risk"""
from __future__ import annotations
from .facts import workforce_estimate

def make_tags(biz, f, assess, scores, contacts) -> list[dict]:
    T = []
    def tag(label, kind, rule, ev=None, detail=""):
        T.append(dict(label=label, kind=kind, rule_id=rule, evidence_ids=ev or [], detail=detail))
    fa = assess["fresh_activity"]
    if fa:
        tag("Recently active", "verified", "R01_recent_activity", [fa["evidence_id"]], f"dated activity {int(fa['age'])} days ago")
    else:
        tag("No recent activity found", "missing", "R02_no_recent_activity", [], "absence of activity is not evidence of closure")
    n = assess["n_independent"]
    if n >= 2:
        tag(f"Verified across {n} independent sources", "verified", "R03_multi_source", [], ", ".join(assess["pos_groups"]))
    elif n == 1:
        tag("Single-source listing", "risk", "R04_single_source", [], assess["pos_groups"][0])
    else:
        tag("No independent sources", "risk", "R04b_no_source")
    if assess["state"] in ("needs_review",) and not assess["contradiction"]:
        tag("Operational status uncertain", "risk", "R05_status_uncertain", [], assess["reason"])
    if assess["contradiction"]:
        tag("Contradictory records", "risk", "R06_contradiction")
    if assess["state"] == "likely_closed" or assess["neg_groups"]:
        tag("Possible closure signal", "risk", "R07_closure_signal", [], "needs cross-check before rejection")
    if assess["phone_conflict"]:
        tag("Phone numbers conflict", "risk", "R08_phone_conflict")
    vtasks = f.get("verified_tasks") if "verified_tasks" in f else f["tasks"]
    if len(vtasks) >= 1:
        for t, ev in sorted(vtasks.items()):
            tag(t, "verified", "R10_task", ev[:2])
    if f["branches"] and f["branches"].get("verified", True) and f["branches"]["n"] >= 2:
        tag("Multiple workshop locations", "verified", "R11_multi_site", [f["branches"]["evidence_id"]], f"{f['branches']['n']} sites")
    elif f.get("branches_inferred"):
        tag("Unverified third-party branch claim ignored", "risk", "R11b_unverified_branches", [f["branches_inferred"]["evidence_id"]], f"{f['branches_inferred']['n']} on directory/third-party")
    if f["bays"] and f["bays"]["n"] >= 2:
        tag("Multiple service bays", "verified", "R12_bays", [f["bays"]["evidence_id"]], f"{f['bays']['n']} bays")
    wf = workforce_estimate(f)
    if wf:
        rng = f"{wf['low']}" if wf["low"] == wf["high"] else f"{wf['low']}–{wf['high']}"
        tag(f"{rng} estimated technicians", "estimated", "R13_workforce_estimate", [wf["evidence_id"]], wf["basis"])
        tag("Estimated workforce only", "estimated", "R14_estimate_only", [wf["evidence_id"]])
    own = next((c for c in contacts if c["channel"] == "person" and c["role_rank"] <= 2), None)
    mgr = next((c for c in contacts if c["channel"] == "person" and 3 <= c["role_rank"] <= 5), None)
    import json
    if own:
        tag("Owner publicly identified" if own["status"] == "verified" else "Owner named (single unverified source)",
            "verified" if own["status"] == "verified" else "estimated", "R20_owner", json.loads(own["evidence_ids"]), own["name"])
    else:
        tag("Owner not identified", "missing", "R21_owner_missing")
    if mgr:
        tag("Workshop/operations manager identified", "verified" if mgr["status"] == "verified" else "estimated", "R22_manager", json.loads(mgr["evidence_ids"]), mgr["name"])
    ph = [c for c in contacts if c["channel"] in ("mobile", "landline")]
    if ph and ph[0]["channel_verified"]:
        tag("Official phone available", "verified", "R23_phone_verified", json.loads(ph[0]["evidence_ids"]))
    elif ph:
        tag("Phone verification recommended", "risk", "R24_phone_unverified", json.loads(ph[0]["evidence_ids"]), "single third-party source")
    else:
        tag("No phone found", "missing", "R25_no_phone")
    if any(c["channel"] == "email" for c in contacts):
        tag("Email available", "verified", "R26_email")
    if f["chain"]:
        tag("Looks like a franchise/chain", "risk", "R30_chain", [f["chain"]["evidence_id"]], "likely corporate approval needed")
    elif f["owner"]:
        tag("Approval likely straightforward", "estimated", "R31_approval_simple", [f["owner"][0]["evidence_id"]], "independent + owner-run signal (not a prediction of agreement)")
    if scores["suitability"]["score"] >= 55:
        tag("Strong hands-on recording potential", "estimated", "R32_strong_suitability", [], f"suitability {scores['suitability']['score']}")
    if not f["first_party"]:
        tag("No official website evidence", "missing", "R33_no_site")
    return T
