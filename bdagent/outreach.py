"""Outreach drafting from evidenced facts + programmatic review. Never states compensation amounts or unproven claims."""
from __future__ import annotations
import json, re
from .config import load_outreach_facts
from .db import Database, now, new_id
from .facts import collect
from .evidence import valid_evidence_for

CHANNELS = [("email", "intro"), ("linkedin_note", "intro"), ("linkedin_dm", "intro"), ("call_script", "intro"), ("whatsapp", "intro")]

def first_channel(contacts: list[dict]) -> str:
    ch = {c["channel"] for c in contacts}
    if "email" in ch: return "Email"
    if "mobile" in ch or "whatsapp" in ch: return "WhatsApp + phone call"
    if "landline" in ch: return "Phone call"
    return "LinkedIn (manual) / manual research"

def _facts(db, run_id, bid):
    biz = dict(db.one("SELECT * FROM businesses WHERE id=?", (bid,)))
    ev = valid_evidence_for(db, bid); f = collect(ev)
    cs = [dict(r) for r in db.q("SELECT * FROM contacts WHERE business_id=? AND run_id=?", (bid, run_id))]
    tags = [dict(r) for r in db.q("SELECT * FROM tags WHERE business_id=? AND run_id=?", (bid, run_id))]
    return biz, f, cs, tags

def _list(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]

def compose(biz, f, cs, facts, sender, cfg) -> dict[str, tuple[str | None, str]]:
    person = next((c for c in cs if c["channel"] == "person"), None)
    name = person["name"].split()[0] if person and person["name"] else None
    hello = f"Hi {name}," if name else "Hello,"
    area = (biz["area"] or biz["city"] or "").split(",")[0]
    from .facts import ordered_tasks
    # Only use attributable verified task claims — never directory boilerplate or inferred claims
    vtasks = f.get("verified_tasks") or {}
    order = list(cfg["task_categories"])
    tasks = [t.lower() for t in sorted(vtasks, key=lambda x: order.index(x) if x in order else 99)][:3]
    spec = []
    if tasks and f.get("first_party"):
        spec.append(f"Your workshop's {_list(tasks)} work (as described on your own pages)")
    elif tasks:
        spec.append(f"Your workshop's {_list(tasks)} work")
    elif area:
        spec.append(f"Your garage in {area}")
    else:
        spec.append("Your garage")
    if f["bays"]:
        spec.append(f"with {f['bays']['n']} service bays")
    elif f["branches"] and f["branches"].get("verified") and f["branches"]["n"] > 1:
        spec.append(f"across {f['branches']['n']} locations")
    why = " ".join(spec) + " is the kind of varied, hands-on work we want to learn from."
    body = (f"{hello}\n\n{facts['what_we_do']} We are looking for independent workshops to host {facts['deployment']}.\n\n"
            f"{why} {facts['normal_work']} {facts['compensation']} {facts['consent_line']}\n\n"
            f"Would you be open to a 10-minute call this week to see whether it could work for {biz['name']}?\n\n"
            f"{sender}\n{facts['company']}\n\n{facts['opt_out_line']}")
    subject = f"Paid recording of normal workshop work at {biz['name']}?"
    note = f"{hello[:-1]}, I'm with {facts['company']}. We pay independent workshops to host short recordings of normal repair work. Open to a quick chat?"[:295]
    dm = (f"{hello}\n\nThanks for connecting. {facts['what_we_do']} {why} {facts['normal_work']} {facts['compensation']} "
          f"Could we set up a short call?\n\n{sender}")
    call = (f"CALL SCRIPT\n1. Greet: 'Hello, may I speak with {person['name'] if person and person['name'] else 'the owner or workshop manager'}?'\n"
            f"2. Intro: 'I'm calling from {facts['company']}. {facts['what_we_do']}'\n"
            f"3. Why you: {why}\n4. Ask: 'Could we do a short deployment where your technicians wear a camera during normal work? "
            f"{facts['compensation']}'\n5. Handle: if they ask about money, do not quote a rate — say we will share terms on a follow-up.\n"
            f"6. Close: confirm best WhatsApp/email for details; note any 'do not call' request and log it as opt-out.")
    wa = (f"{hello} I'm {sender} from {facts['company']}. {facts['what_we_do']} {why} {facts['normal_work']} {facts['compensation']} "
          f"Happy to share details here — would that be okay? (Reply STOP to opt out.)")
    return {"email": (subject, body), "linkedin_note": (None, note), "linkedin_dm": (None, dm), "call_script": (None, call), "whatsapp": (None, wa)}

def review(body: str, facts: dict, channel: str, allowed_numbers: set[str],
           allowed_services: set[str] | None = None, cfg: dict | None = None) -> list[str]:
    """Programmatic message review & claim validation against stored evidence. Returns problems (empty = pass)."""
    probs = []
    for pat in facts.get("forbidden_patterns", []):
        if re.search(pat, body, re.I): probs.append(f"forbidden pattern /{pat}/ (compensation amounts/promises are not established)")
    if channel in ("email", "whatsapp") and "stop" not in body.lower(): probs.append("missing opt-out line")
    if facts["company"].lower() not in body.lower(): probs.append("does not name Human Archive")
    if channel == "linkedin_note" and len(body) > 300: probs.append("LinkedIn note > 300 chars")
    if channel == "email" and len(body) > 1600: probs.append("email too long")
    nums = set(re.findall(r"\d+", body)) - allowed_numbers
    if nums - {"10", "1", "2", "3", "4", "5", "6"}: probs.append(f"unexpected numbers {sorted(nums)} not traceable to evidence")
    if allowed_services is not None and cfg is not None:
        low_b = body.lower()
        for cat in cfg.get("task_categories", {}):
            if cat.lower() in low_b and cat.lower() not in allowed_services:
                probs.append(f"unsupported service claim: {cat}")
    return probs

def draft_for_business(db: Database, settings, llm, run_id: str, bid: str, cfg: dict) -> int:
    sc = db.one("SELECT qualified, rank, state FROM scores WHERE business_id=? AND run_id=?", (bid, run_id))
    if not sc or not sc["qualified"] or sc["rank"] is None:
        return 0
    facts = load_outreach_facts()
    biz, f, cs, tags = _facts(db, run_id, bid)
    sender = settings.sender_name + (f", {settings.sender_role}" if settings.sender_role else "")
    drafts = compose(biz, f, cs, facts, sender, cfg)
    allowed = {str(f[k]["n"]) for k in ("bays", "branches") if f[k] and (k != "branches" or f[k].get("verified"))}
    allowed_services = {t.lower() for t in (f.get("verified_tasks") or {})}
    created = 0
    for channel, kind in CHANNELS:
        subj, body = drafts[channel]
        probs = review(body, facts, channel, allowed, allowed_services=allowed_services, cfg=cfg)
        status = "drafted" if not probs else "flagged"
        mid = new_id("msg")
        with db.tx():
            cur = db.x("""INSERT OR IGNORE INTO messages(id,business_id,run_id,channel,kind,sequence,subject,body,status,review_notes,created_at)
                          VALUES(?,?,?,?,?,0,?,?,?,?,?)""", (mid, bid, run_id, channel, kind, subj, body, status, "; ".join(probs) or "passed automated review", now()))
            created += cur.rowcount
            if cur.rowcount:
                db.audit("agent", "message_drafted", run_id, bid, {"channel": channel, "status": status})
    from .followup import set_state
    set_state(db, run_id, bid, "drafted", "agent", only_from={"new", "researched", "qualified", None})
    return created
