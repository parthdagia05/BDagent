"""Assessment sheet export. Estimates and hand-edits are labelled; unknowns are never padded."""
from __future__ import annotations
import csv, io, json
from .db import Database
from .facts import collect, workforce_estimate, ordered_tasks
from .config import load_industries
from .evidence import valid_evidence_for
from .outreach import first_channel

from .normalize import domain_of, is_aggregator

COLUMNS = ["Rank", "Company name and website", "Business type", "City and number of sites", "Estimated hands-on workers",
           "Hands-on work that can be recorded", "Why this company", "Person to contact", "Backup contact", "Source",
           "First channel", "Opening email / DM", "Priority", "Checked by you", "Edited by hand"]

def _person(c):
    return f"{c['name']}, {c['designation'] or 'role unknown'} [{c['status']}]"

def build_rows(db: Database, run_id: str, limit: int | None = None, expected_env: str | None = None) -> list[list[str]]:
    run = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
    if not run:
        raise KeyError(run_id)
    run_env = (run["environment"] if "environment" in run.keys() and run["environment"] else "assessment")
    if expected_env and run_env != expected_env:
        raise ValueError(f"Run {run_id} belongs to environment '{run_env}', not '{expected_env}'")
    limit = limit or run["target"]
    import json as _j
    cfg = load_industries()[_j.loads(run['params_json']).get('industry_key', 'car_garage')]
    out = []
    seen_companies: set[str] = set()
    rows = db.q(
        """SELECT s.* FROM scores s
           WHERE s.run_id=? AND s.rank IS NOT NULL AND COALESCE(s.qualified, 0)=1 AND s.state='verified_active'
           ORDER BY s.rank LIMIT ?""",
        (run_id, limit),
    )
    for s in rows:
        bid = s["business_id"]
        b = dict(db.one("SELECT * FROM businesses WHERE id=?", (bid,)))
        if (b.get("environment") or "assessment") != run_env or b.get("city") != run["city"]:
            continue
        comp_id = s["company_id"] or b.get("company_id") or bid
        if comp_id in seen_companies:
            continue
        seen_companies.add(comp_id)
        ov = json.loads(b["overrides_json"] or "{}")
        ev = valid_evidence_for(db, bid); f = collect(ev)
        cs = [dict(r) for r in db.q(
            "SELECT * FROM contacts WHERE business_id=? AND run_id=? AND COALESCE(status,'')!='unverified_directory' ORDER BY role_rank, confidence DESC",
            (bid, run_id),
        )]
        tags = [dict(r) for r in db.q("SELECT * FROM tags WHERE business_id=? AND run_id=?", (bid, run_id))]
        wf = workforce_estimate(f)
        workers = (f"~{wf['low']}" + ("" if wf["low"] == wf["high"] else f"–{wf['high']}") + f" (ESTIMATE: {wf['basis']})") if wf else "Unknown (no evidence; not estimated)"
        verified_branches = f["branches"] if (f["branches"] and f["branches"].get("verified", True)) else None
        sites = 1 + max(0, (verified_branches["n"] - 1)) if verified_branches else 1
        sites_txt = f"{b['city']}; {sites} site(s)" + ("" if verified_branches else " (assumed 1; not confirmed)")
        vtasks = [t for t in ordered_tasks(f, cfg) if t in (f.get("verified_tasks") or {})]
        tasks = "; ".join(vtasks) or f"Not evidenced yet ({cfg.get('business_noun', 'service')} assumed; verify services)"
        good = [t["label"] + (" (est.)" if t["kind"] == "estimated" else "") for t in tags if t["kind"] in ("verified", "estimated")][:6]
        gaps = [t["label"] for t in tags if t["kind"] in ("missing", "risk")][:3]
        detail = json.loads(s["detail_json"] or "{}")
        ass = detail.get("assessment") or {}
        grp_note = f" | Sources: {', '.join(ass.get('pos_groups', []))}" if ass.get("pos_groups") else ""
        why = f"[{s['state'].replace('_', ' ')}] " + "; ".join(good) + grp_note + (" | Gaps: " + "; ".join(gaps) if gaps else "")
        people = [c for c in cs if c["channel"] == "person"]
        chans = [c for c in cs if c["channel"] not in ("person", "none")]
        def chan_txt(c): return f"{c['channel']} {c['value']} [{'verified' if c['channel_verified'] else 'inferred'}]"
        primary = _person(people[0]) + (f" — {chan_txt(chans[0])}" if chans else "") if people else \
            ("Not identified — " + chan_txt(chans[0]) if chans else "Not found")
        backup = (_person(people[1]) if len(people) > 1 else chan_txt(chans[1]) if len(chans) > 1 else
                  (chan_txt(chans[0]) + " (generic)" if people and chans else "None found"))
        srcs, seen = [], set()
        for e in ev:
            if e["source_url"] and e["source_url"] not in seen:
                seen.add(e["source_url"]); srcs.append(e["source_url"])
        em = db.one(
            "SELECT subject, body, status FROM messages WHERE business_id=? AND run_id=? AND channel='email' AND sequence=0 AND status IN ('drafted','approved','sent')",
            (bid, run_id),
        )
        opening = f"Subject: {em['subject']}\n\n{em['body']}" if em else ""
        wdom = domain_of(b["website"])
        valid_site = b["website"] if (b.get("website_status") == "validated" and b["website"] and not is_aggregator(wdom)) else None
        name_site = f"{b['name']} — {valid_site}" if valid_site else f"{b['name']} — (no verified website)"
        row = {"Rank": len(out) + 1, "Company name and website": name_site, "Business type": b["sub_industry"],
               "City and number of sites": sites_txt, "Estimated hands-on workers": workers,
               "Hands-on work that can be recorded": tasks, "Why this company": why, "Person to contact": primary,
               "Backup contact": backup, "Source": " | ".join(srcs[:4]) or "(none)", "First channel": first_channel(cs),
               "Opening email / DM": opening, "Priority": s["priority"],
               "Checked by you": "Yes" if b["human_checked"] else "No", "Edited by hand": "Yes" if ov else "No"}
        for k, v in ov.items():
            if k in row: row[k] = v
        out.append([row[c] for c in COLUMNS])
    return out

def to_csv(rows: list[list]) -> str:
    buf = io.StringIO(); w = csv.writer(buf); w.writerow(COLUMNS); w.writerows(rows)
    return buf.getvalue()
