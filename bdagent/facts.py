"""Collapse evidence rows into per-business facts (each fact keeps its evidence ids)."""
from __future__ import annotations
import json

from .normalize import domain_of, is_aggregator

def _j(v):
    try: return json.loads(v)
    except (TypeError, ValueError): return v

def _is_verified_source(e: dict) -> bool:
    dom = domain_of(e.get("source_url"))
    if dom and is_aggregator(dom):
        return False
    return e.get("source_type") == "first_party_site" and not (e.get("extractor") or "").startswith("llm")

def collect(evidence: list[dict]) -> dict:
    f = dict(tasks={}, verified_tasks={}, categories=[], workforce=None, bays=None, branches=None,
             branches_inferred=None, chain=None, activity=[], phones={}, emails={}, owner=[], manager=[],
             websites=[], closure=[], relocation=[], social=[], first_party=False, whatsapp=None)
    for e in evidence:
        ct, v, eid = e["claim_type"], _j(e["claim_value"]), e["id"]
        dom = domain_of(e.get("source_url"))
        is_fp = e["source_type"] == "first_party_site" and not (dom and is_aggregator(dom))
        if is_fp:
            f["first_party"] = True
        if ct == "services" and e["polarity"] == "positive":
            f["tasks"].setdefault(v, []).append(eid)
            if is_fp or e["source_type"] in ("provider_api", "manual"):
                f["verified_tasks"].setdefault(v, []).append(eid)
        elif ct == "category" and e["polarity"] == "positive":
            f["categories"].append(eid)
        elif ct in ("workforce", "bays", "branches") and isinstance(v, dict) and "n" in v:
            if ct == "branches":
                if _is_verified_source(e):
                    cur = f["branches"]
                    if cur is None or v["n"] > cur["n"]:
                        f["branches"] = dict(n=v["n"], basis=v.get("basis"), evidence_id=eid,
                                             source_type=e["source_type"], source_url=e.get("source_url"),
                                             quote=e.get("quote"), verified=True, llm=False)
                else:
                    # keep non-first-party or directory branch claims strictly isolated as unverified/discarded
                    cur_inf = f["branches_inferred"]
                    if cur_inf is None or v["n"] > cur_inf["n"]:
                        f["branches_inferred"] = dict(n=v["n"], basis=v.get("basis"), evidence_id=eid,
                                                      source_type=e["source_type"], source_url=e.get("source_url"),
                                                      verified=False)
                continue
            cur = f[ct]
            if cur is None or v["n"] > cur["n"]:
                f[ct] = dict(n=v["n"], basis=v.get("basis"), evidence_id=eid, source_type=e["source_type"], llm=e["extractor"].startswith("llm"))
        elif ct == "chain":
            f["chain"] = dict(evidence_id=eid, value=v)
        elif ct == "recent_activity" and e["polarity"] == "positive":
            f["activity"].append(e)
        elif ct == "phone":
            f["phones"].setdefault(v, []).append(eid)
        elif ct == "email":
            f["emails"].setdefault(v, []).append(eid)
        elif ct == "owner" and isinstance(v, dict):
            f["owner"].append(dict(v, evidence_id=eid, source_type=e["source_type"]))
        elif ct == "manager" and isinstance(v, dict):
            f["manager"].append(dict(v, evidence_id=eid, source_type=e["source_type"]))
        elif ct == "closure": f["closure"].append(eid)
        elif ct == "relocation": f["relocation"].append(eid)
        elif ct == "whatsapp": f["whatsapp"] = eid
    if not f["chain"] and f["branches"] and f["branches"].get("verified") and f["branches"]["n"] >= 5:
        f["chain"] = dict(evidence_id=f["branches"]["evidence_id"],
                          value=f"verified first-party multi-branch scale ({f['branches']['n']} sites)")
    return f

def workforce_estimate(f: dict) -> dict | None:
    """Always an estimate. Returns {low, high, basis, evidence_id} or None when nothing supports one."""
    if f["workforce"]:
        n = f["workforce"]["n"]
        return dict(low=n, high=n, basis=f"stated on page: '{f['workforce']['basis']}'", evidence_id=f["workforce"]["evidence_id"])
    if f["bays"]:
        n = f["bays"]["n"]
        return dict(low=n, high=n * 2, basis=f"derived from {n} bays (1–2 workers per bay assumed)", evidence_id=f["bays"]["evidence_id"])
    return None

def ordered_tasks(f: dict, cfg: dict) -> list[str]:
    """Stable task order (config order) so outputs are deterministic regardless of evidence insertion order."""
    order = list(cfg["task_categories"])
    return sorted(f["tasks"], key=lambda t: order.index(t) if t in order else 99)
