"""Sending layer. HARD GUARD: a message may only be delivered to an address on the explicit TEST_RECIPIENTS allowlist,
and never to any address/domain belonging to a prospect in our database. Enforced here in code, not by policy."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import email, email.utils, imaplib, json, smtplib, uuid
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from .config import DATA_DIR
from .db import Database, now
from . import followup

class SendRefused(Exception):
    pass

@dataclass
class Inbound:
    provider_msg_id: str
    in_reply_to: list
    sender: str
    subject: str
    body: str
    is_bounce: bool = False

def assert_recipient_allowed(db: Database, settings, recipient: str):
    r = (recipient or "").strip().lower()
    if not r or "@" not in r:
        raise SendRefused("recipient is not an email address")
    if r not in settings.test_recipients:
        raise SendRefused(f"recipient {r!r} is not on the TEST_RECIPIENTS allowlist; the agent never contacts real prospects")
    if db.one("SELECT 1 FROM contacts WHERE lower(value)=?", (r,)):
        raise SendRefused("recipient matches a prospect contact in the business list; refusing")
    dom = r.split("@", 1)[1]
    if db.one("SELECT 1 FROM businesses WHERE website_domain=?", (dom,)):
        raise SendRefused("recipient domain belongs to a prospect business; refusing")

class OutboxMailer:
    """Local mailer: writes JSON files; replies are read from data/inbox/*.json. Delivery is labelled 'simulated'."""
    kind = "simulated"
    def __init__(self, base: Path = None):
        self.out = (base or DATA_DIR) / "outbox"; self.inb = (base or DATA_DIR) / "inbox"
        self.out.mkdir(parents=True, exist_ok=True); self.inb.mkdir(parents=True, exist_ok=True)
    def send(self, to, subject, body, in_reply_to=None):
        mid = f"<{uuid.uuid4().hex}@bdagent.local>"
        (self.out / f"{mid.strip('<>')}.json").write_text(json.dumps(dict(to=to, subject=subject, body=body, message_id=mid, in_reply_to=in_reply_to)))
        return mid, mid
    def poll(self) -> list[Inbound]:
        res = []
        for p in sorted(self.inb.glob("*.json")):
            d = json.loads(p.read_text())
            res.append(Inbound(d.get("message_id") or p.stem, [d["in_reply_to"]] if d.get("in_reply_to") else [],
                               d.get("from", ""), d.get("subject", ""), d.get("body", ""), bool(d.get("bounce"))))
        return res

class GmailMailer:
    kind = "gmail"
    def __init__(self, user, app_password):
        self.user, self.pw = user, app_password
    def send(self, to, subject, body, in_reply_to=None):
        m = EmailMessage(); m["From"] = self.user; m["To"] = to; m["Subject"] = subject
        mid = email.utils.make_msgid(domain=self.user.split("@")[-1]); m["Message-ID"] = mid
        if in_reply_to: m["In-Reply-To"] = in_reply_to; m["References"] = in_reply_to
        m.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
            s.login(self.user, self.pw); s.send_message(m)
        return mid, in_reply_to or mid
    def poll(self) -> list[Inbound]:
        out = []
        with imaplib.IMAP4_SSL("imap.gmail.com", timeout=30) as im:
            im.login(self.user, self.pw); im.select("INBOX")
            _, data = im.search(None, "SINCE", (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%d-%b-%Y"))
            for num in (data[0].split()[-200:]):
                _, msgd = im.fetch(num, "(RFC822)")
                msg = email.message_from_bytes(msgd[0][1])
                refs = (msg.get("In-Reply-To", "") + " " + msg.get("References", "")).split()
                if not refs: continue
                body = ""
                for part in msg.walk():
                    if part.get_content_type() == "text/plain":
                        body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace"); break
                sender = msg.get("From", "")
                out.append(Inbound(msg.get("Message-ID", num.decode()), refs, sender, msg.get("Subject", ""), body,
                                   "mailer-daemon" in sender.lower() or "postmaster" in sender.lower()))
        return out

def get_mailer(settings):
    return GmailMailer(settings.gmail_user, settings.gmail_pass) if settings.gmail_user and settings.gmail_pass else OutboxMailer()

def approve(db: Database, message_id: str, actor="human") -> None:
    with db.tx():
        n = db.x("UPDATE messages SET status='approved', approved_at=? WHERE id=? AND status IN ('drafted','flagged')", (now(), message_id)).rowcount
        if not n: raise SendRefused("message is not in a draftable state (already approved/sent?)")
        m = db.one("SELECT * FROM messages WHERE id=?", (message_id,))
        db.audit(actor, "message_approved", m["run_id"], m["business_id"], {"id": message_id})
        followup.set_state(db, m["run_id"], m["business_id"], "approved", actor, force=m["kind"] == "followup")

def edit(db: Database, message_id: str, subject, body, actor="human"):
    n = db.x("UPDATE messages SET subject=?, body=?, edited_by_hand=1, status='drafted', review_notes='edited by hand; re-review required' WHERE id=? AND status IN ('drafted','flagged','approved')",
             (subject, body, message_id)).rowcount
    if not n: raise SendRefused("message already sent")
    m = db.one("SELECT * FROM messages WHERE id=?", (message_id,))
    db.audit(actor, "message_edited", m["run_id"], m["business_id"], {"id": message_id})

def send_test(db: Database, settings, mailer, message_id: str, recipient: str) -> dict:
    """Send an approved email draft to an allowlisted TEST inbox. Atomic approved->sending claim prevents double sends."""
    m = db.one("SELECT * FROM messages WHERE id=?", (message_id,))
    if not m: raise KeyError(message_id)
    if m["channel"] != "email": raise SendRefused("only email is auto-sent; other channels are human-controlled (use mark_manual)")
    assert_recipient_allowed(db, settings, recipient)           # <-- the guard, before anything changes
    biz = db.one("SELECT name FROM businesses WHERE id=?", (m["business_id"],))
    with db.tx():
        claimed = db.x("UPDATE messages SET status='sending' WHERE id=? AND status='approved'", (message_id,)).rowcount
        if not claimed: raise SendRefused("message is not approved or was already sent (duplicate-send prevented)")
    prior = db.one("SELECT provider_msg_id, thread_id FROM messages WHERE business_id=? AND channel='email' AND sequence=0 AND provider_msg_id IS NOT NULL", (m["business_id"],))
    try:
        subject = f"[TEST – not sent to prospect] {m['subject']}"
        body = (f"*** TEST DELIVERY. Intended prospect: {biz['name']} (NOT contacted). Delivered to an allowlisted test inbox. ***\n\n{m['body']}")
        mid, thread = mailer.send(recipient, subject, body, in_reply_to=prior["provider_msg_id"] if prior else None)
    except Exception as e:  # noqa
        db.x("UPDATE messages SET status='approved' WHERE id=?", (message_id,))
        raise
    with db.tx():
        db.x("UPDATE messages SET status='sent', recipient=?, provider_msg_id=?, thread_id=?, delivery=?, sent_at=? WHERE id=?",
             (recipient.lower(), mid, (prior["thread_id"] if prior else thread), mailer.kind, now(), message_id))
        db.audit("human", "test_message_sent", m["run_id"], m["business_id"], {"id": message_id, "to": recipient.lower(), "delivery": mailer.kind})
        followup.set_state(db, m["run_id"], m["business_id"], "sent", "agent", force=True)
        if m["kind"] == "intro":
            followup.schedule_followups(db, m["run_id"], m["business_id"], settings)
    return dict(provider_msg_id=mid, delivery=mailer.kind)

def mark_manual_sent(db: Database, message_id: str, actor="human"):
    """LinkedIn/phone/WhatsApp are human-controlled: the human sends, and logs it here."""
    m = db.one("SELECT * FROM messages WHERE id=?", (message_id,))
    n = db.x("UPDATE messages SET status='sent', delivery='manual', sent_at=? WHERE id=? AND status IN ('drafted','approved','flagged')", (now(), message_id)).rowcount
    if not n: raise SendRefused("already sent or not found")
    db.audit(actor, "sent_manually", m["run_id"], m["business_id"], {"id": message_id, "channel": m["channel"]})

def poll_replies(db: Database, settings, mailer) -> dict:
    handled = 0; unmatched = 0
    for inb in mailer.poll():
        msg = None
        for ref in inb.in_reply_to:
            msg = db.one("SELECT * FROM messages WHERE provider_msg_id=?", (ref.strip(),))
            if msg: break
        if not msg:
            unmatched += 1; continue
        r = followup.record_reply(db, settings, message_id=msg["id"], provider_msg_id=inb.provider_msg_id, sender=inb.sender,
                                  body=inb.body, subject=inb.subject, is_bounce=inb.is_bounce)
        handled += r["new"]
    return dict(new_replies=handled, unmatched=unmatched)
