"""Persistent outreach state machine, follow-up scheduling, reply/opt-out handling, manual override."""
from __future__ import annotations
import re
from datetime import datetime, timedelta, timezone
from .db import Database, now, new_id

STATES = ["new", "researched", "qualified", "drafted", "approved", "sent", "replied", "bounced", "opted_out",
          "followup_due", "completed"]
TERMINAL = {"replied", "bounced", "opted_out", "completed"}
ALLOWED = {
    None: {"new", "researched", "qualified", "drafted"}, "new": {"researched", "qualified", "drafted"},
    "researched": {"qualified", "drafted"}, "qualified": {"drafted"}, "drafted": {"approved", "drafted"},
    "approved": {"sent", "drafted"}, "sent": {"replied", "bounced", "opted_out", "followup_due", "completed"},
    "followup_due": {"approved", "sent", "replied", "bounced", "opted_out", "completed", "drafted"},
    "replied": {"completed", "opted_out"}, "bounced": {"completed"}, "opted_out": set(), "completed": set(),
}
OPT_OUT_RE = re.compile(r"\b(stop|unsubscribe|remove me|do not contact|don'?t contact|not interested, stop|opt[- ]?out)\b", re.I)

class InvalidTransition(Exception):
    pass

def get_state(db: Database, run_id, bid):
    r = db.one("SELECT state FROM outreach WHERE business_id=? AND run_id=?", (bid, run_id))
    return r["state"] if r else None

def set_state(db: Database, run_id, bid, new, actor="agent", force=False, only_from=None):
    """Validated, transactional state change. `force` = manual override (audited)."""
    with db.tx():
        cur = get_state(db, run_id, bid)
        if only_from is not None and cur not in only_from:
            return False
        if cur == new:
            return True
        if not force and new not in ALLOWED.get(cur, set()):
            raise InvalidTransition(f"{cur} -> {new} not allowed")
        db.x("""INSERT INTO outreach(business_id,run_id,state,updated_at) VALUES(?,?,?,?)
                ON CONFLICT(business_id,run_id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at""",
             (bid, run_id, new, now()))
        db.audit(actor, "state_change", run_id, bid, {"from": cur, "to": new, "forced": force})
        if new in ("replied", "opted_out", "bounced", "completed"):
            cancel_followups(db, run_id, bid, reason=new)
    return True

def cancel_followups(db: Database, run_id, bid, reason=""):
    n = db.x("UPDATE followup_jobs SET status='cancelled' WHERE business_id=? AND run_id=? AND status='pending'", (bid, run_id)).rowcount
    if n: db.audit("system", "followups_cancelled", run_id, bid, {"count": n, "reason": reason})
    return n

def schedule_followups(db: Database, run_id, bid, settings, sent_at: str | None = None):
    base = datetime.fromisoformat(sent_at or now())
    cum = 0.0
    for i, days in enumerate(settings.followup_days, start=1):
        cum += days
        db.x("INSERT OR IGNORE INTO followup_jobs(business_id,run_id,due_at,seq,status) VALUES(?,?,?,?,'pending')",
             (bid, run_id, (base + timedelta(days=cum)).isoformat(timespec="seconds"), i))

def tick(db: Database, settings, at: str | None = None) -> list[str]:
    """Create follow-up *drafts* for due jobs (they still need approval). Skips/cancels when a reply/opt-out exists."""
    at = at or now(); made = []
    for j in db.q("SELECT * FROM followup_jobs WHERE status='pending' AND due_at<=? ORDER BY due_at", (at,)):
        st = get_state(db, j["run_id"], j["business_id"])
        if st in TERMINAL:
            db.x("UPDATE followup_jobs SET status='cancelled' WHERE id=?", (j["id"],)); continue
        prev = db.one("SELECT * FROM messages WHERE business_id=? AND channel='email' AND sequence=0", (j["business_id"],))
        if not prev: db.x("UPDATE followup_jobs SET status='cancelled' WHERE id=?", (j["id"],)); continue
        with db.tx():
            claimed = db.x("UPDATE followup_jobs SET status='drafted' WHERE id=? AND status='pending'", (j["id"],)).rowcount
            if not claimed: continue
            mid = new_id("msg")
            body = (f"Hello,\n\nFollowing up on my earlier note about {prev['subject'].replace('Paid recording of normal workshop work at ', '').rstrip('?')}. "
                    f"Happy to answer any questions, or to leave you in peace if the timing is wrong.\n\n"
                    f"{prev['body'].rsplit(chr(10)+chr(10), 1)[-1]}")
            db.x("""INSERT OR IGNORE INTO messages(id,business_id,run_id,channel,kind,sequence,subject,body,status,review_notes,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (mid, j["business_id"], j["run_id"], "email", "followup", j["seq"],
                    "Re: " + (prev["subject"] or ""), body, "drafted", "follow-up draft; requires approval", now()))
            set_state(db, j["run_id"], j["business_id"], "followup_due", "scheduler", force=True)
            made.append(mid)
    return made

def record_reply(db: Database, settings, *, message_id: str, provider_msg_id: str, sender: str, body: str, subject: str = "",
                 is_bounce=False) -> dict:
    """Attach an inbound email to its outbound message; classify; update state; cancel follow-ups. Idempotent."""
    m = db.one("SELECT * FROM messages WHERE id=?", (message_id,))
    if not m: raise KeyError(message_id)
    cls = "bounced" if is_bounce else "opted_out" if OPT_OUT_RE.search(body or "") else "replied"
    with db.tx():
        ins = db.x("""INSERT OR IGNORE INTO inbound(business_id,message_id,provider_msg_id,sender,body,received_at,classification)
                      VALUES(?,?,?,?,?,?,?)""", (m["business_id"], message_id, provider_msg_id, sender, (body or "")[:5000], now(), cls)).rowcount
        if ins:
            st = get_state(db, m["run_id"], m["business_id"])
            if st != "opted_out":      # opt-out is sticky
                set_state(db, m["run_id"], m["business_id"], cls, "mail", force=True)
            if cls == "opted_out":
                set_state(db, m["run_id"], m["business_id"], "opted_out", "mail", force=True)
    return dict(classification=cls, new=bool(ins))
