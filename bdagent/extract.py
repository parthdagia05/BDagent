"""Claim extraction from fetched public text. Rule-based by default (deterministic); an optional LLM pass may add
claims, but each LLM claim must quote text that literally exists in the source or it is DISCARDED."""
from __future__ import annotations
import json, re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from .normalize import core_name, domain_of, is_aggregator, norm_phone

PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s\-]?)?(?:0\d{2,4}[\s\-]?\d{3,4}[\s\-]?\d{4}|[6-9]\d{4}[\s\-]?\d{5})(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
ROLES = r"owner|proprietor|founder|co-founder|managing director|director|workshop manager|service manager|operations manager|general manager|ceo"
NAME = r"(?:Mr\.?|Mrs\.?|Ms\.?|Dr\.?|Er\.?)?[ \t]*[A-Z][a-z]+(?:[ \t]+[A-Z][a-z]+){0,2}"
OWNER_RE = re.compile(r"(?P<role>(?i:" + ROLES + r"))[ \t]*[:\-–,][ \t]*(?P<name>" + NAME + r")")
OWNER_RE2 = re.compile(r"(?P<name>" + NAME + r")[ \t]*[,\-–(][ \t]*(?P<role>(?i:owner|proprietor|founder|co-founder|managing director|workshop manager|service manager|operations manager))\b")
NUM = r"(\d{1,3})\s?\+?"
WORKERS_RE = re.compile(NUM + r"\s*(?:skilled\s+|trained\s+|expert\s+|experienced\s+)?(technicians|mechanics|engineers|staff|employees|workers|experts|professionals)", re.I)
TEAM_RE = re.compile(r"team of\s+(?:over\s+|more than\s+)?" + NUM, re.I)
BAYS_RE = re.compile(NUM + r"\s*(?:service\s+|work\s+|workshop\s+)?(bays|lifts|ramps|workstations)", re.I)
BRANCH_RE = re.compile(NUM + r"\s*(branches|workshops|outlets|locations|service centres|service centers|centres|centers|garages)", re.I)
CLOSED_RE = re.compile(r"(permanently closed|has closed down|we (?:have )?closed|shut down|no longer (?:in operation|operating|available)|business closed)", re.I)
MOVED_RE = re.compile(r"(we (?:have )?(?:moved|shifted|relocated) to[^.\n]{0,100}|new address[^.\n]{0,100}|now located at[^.\n]{0,100})", re.I)
YEAR_RE = re.compile(r"(?:©|copyright|\(c\))\s*(?:\d{4}\s*[-–]\s*)?(20\d{2})", re.I)
WA_RE = re.compile(r"(wa\.me/\d+|api\.whatsapp\.com/send\?phone=\d+|whatsapp[^\n]{0,30}[6-9]\d{9})", re.I)
DATE_ISO_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
DATE_TEXT_RE = re.compile(
    r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+20\d{2}"
    r"|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+20\d{2}"
    r"|\d{1,2}[/-]\d{1,2}[/-]20\d{2})\b",
    re.I,
)
ACTIVITY_CTX_RE = re.compile(
    r"(updated|update|announcement|post|published|blog|news|offer|review|work done|repair|inspection)",
    re.I,
)
CALENDAR_WIDGET_RE = re.compile(
    r"(available appointments|select a date|book a slot|availability|calendar|read brand comparison|brand guide|min read)",
    re.I,
)
NAV_BANNER_CITIES = ("bengaluru", "bangalore", "pune", "mumbai", "chennai", "delhi", "hyderabad", "kolkata", "ahmedabad")
FIRST_PERSON_BRANCH_RE = re.compile(r"\b(we|our|us|operating|with)\b", re.I)

def _snip(text: str, start: int, end: int, pad: int = 70) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - pad): end + pad]).strip()

def _is_directory_banner_branch(snippet: str, n: int, biz_name: str | None) -> bool:
    """Reject site-wide city/garage counters such as 'Bengaluru 428+ Garages Pune 120+ Garages'."""
    low = snippet.lower()
    city_hits = sum(1 for c in NAV_BANNER_CITIES if c in low)
    if city_hits >= 2:
        return True
    if len(BRANCH_RE.findall(low)) >= 2:
        return True
    if any(w in low for w in ("listed", "directory", "browse", "find garages", "verified garages", "across india")):
        return True
    has_company_ctx = bool(FIRST_PERSON_BRANCH_RE.search(low)) or (bool(biz_name) and core_name(biz_name) in low)
    if n >= 20 and not has_company_ctx:
        return True
    if not has_company_ctx and "garages" in low:
        return True
    return False

def extract_rules(page, task_categories: dict, category_keywords: list, wrong_cat: list,
                  *, first_party: bool = True, biz_name: str | None = None) -> list[dict]:
    """Return claim dicts: claim_type, value, quote, polarity, confidence, published_at(optional).
    Company-scale facts (branches, workforce, bays, owner/manager) are extracted ONLY from validated first-party sources."""
    t, low = page.text, page.text.lower()
    page_dom = domain_of(getattr(page, "url", None))
    is_dir_page = (not first_party) or is_aggregator(page_dom)
    out: list[dict] = []
    def add(ct, val, q, pol="neutral", conf=0.7, pub=None):
        out.append(dict(claim_type=ct, value=val, quote=q, polarity=pol, confidence=conf, published_at=pub))
    # category
    hits = [k for k in category_keywords if k in low or k in (page.title or "").lower()]
    if hits:
        i = low.find(hits[0])
        add("category", "matches: " + ", ".join(hits[:4]), _snip(t, max(i, 0), max(i, 0) + len(hits[0])), "positive", 0.7 if not is_dir_page else 0.4)
    for k in wrong_cat:
        i = low.find(k)
        if i >= 0:
            add("category", f"possible wrong category: {k}", _snip(t, i, i + len(k)), "negative", 0.4)
    # services (word-boundary match so 'engineered' does not trigger 'engine')
    found = {}
    for cat, kws in task_categories.items():
        for k in kws:
            kw = k.strip()
            if not kw:
                continue
            m_kw = re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", low)
            if m_kw:
                found[cat] = _snip(t, m_kw.start(), m_kw.end()); break
    for cat, q in found.items():
        add("services", cat, q, "positive", 0.75 if not is_dir_page else 0.45)
    # phones / emails / whatsapp (skip directory operator support emails and directory contact extraction)
    if not is_dir_page:
        seen = set()
        for m in PHONE_RE.finditer(t):
            p = norm_phone(m.group(0))
            if p and p not in seen and len(re.sub(r"\D", "", m.group(0))) >= 10:
                seen.add(p); add("phone", p, _snip(t, m.start(), m.end(), 40), "positive", 0.8)
            if len(seen) >= 4:
                break
        emails = []
        for m in EMAIL_RE.finditer(t):
            e = m.group(0).lower().rstrip(".")
            edom = e.split("@", 1)[1] if "@" in e else ""
            if is_aggregator(edom):
                continue
            if e not in emails and not e.endswith((".png", ".jpg", ".webp")):
                emails.append(e); add("email", e, _snip(t, m.start(), m.end(), 40), "positive", 0.85)
            if len(emails) >= 3: break
        for href_text, href in page.links:
            h = href.lower()
            if h.startswith("mailto:"):
                e = h[7:].split("?")[0]
                edom = e.split("@", 1)[1] if "@" in e else ""
                if EMAIL_RE.fullmatch(e) and e not in emails and not is_aggregator(edom):
                    emails.append(e); add("email", e, f"mailto link: {e}", "positive", 0.85)
        wm = WA_RE.search(t) or next((WA_RE.search(h) for _, h in page.links if WA_RE.search(h)), None)
        if wm:
            add("whatsapp", wm.group(0)[:60], wm.group(0)[:100], "positive", 0.7)
        # people (first-party only)
        people = set()
        for rx in (OWNER_RE, OWNER_RE2):
            for m in rx.finditer(t):
                name, role = " ".join(m.group("name").split()), m.group("role").lower()
                bad = {"our", "the", "team", "contact", "about", "mr", "directors"}
                if name.lower() in bad or (name, role) in people or len(name) < 4: continue
                if re.fullmatch(r"(?i)(owner|manager|director|founder|proprietor)s?", name): continue
                people.add((name, role))
                ct = "owner" if role in ("owner", "proprietor", "founder", "co-founder", "managing director", "ceo", "director") else "manager"
                add(ct, {"name": name, "designation": role}, _snip(t, m.start(), m.end(), 60), "positive", 0.75)
        # scale (first-party only; reject directory/multi-city banners)
        for rx, ct, label in ((WORKERS_RE, "workforce", "technicians"), (TEAM_RE, "workforce", "team"),
                              (BAYS_RE, "bays", "bays")):
            m = rx.search(t)
            if m:
                n = int(m.group(1))
                if 1 <= n <= (500 if ct != "bays" else 100):
                    add(ct, {"n": n, "basis": m.group(0), "verified": True}, _snip(t, m.start(), m.end()), "positive", 0.65)
        for m in BRANCH_RE.finditer(t):
            n = int(m.group(1))
            if not (1 <= n <= 500):
                continue
            q_ctx = _snip(t, m.start(), m.end(), 90)
            if _is_directory_banner_branch(q_ctx, n, biz_name):
                continue
            add("branches", {"n": n, "basis": m.group(0), "verified": True, "source_url": getattr(page, "url", None),
                             "context": q_ctx}, q_ctx, "positive", 0.65)
            break
    # status / freshness
    m = CLOSED_RE.search(t)
    if m: add("closure", "site mentions closure", _snip(t, m.start(), m.end()), "negative", 0.6)
    m = MOVED_RE.search(t)
    if m: add("relocation", m.group(0)[:120], _snip(t, m.start(), m.end()), "negative", 0.5)
    if not is_dir_page:
        from .evidence import _p
        best_dt = None
        best_ctx = None
        for rx in (DATE_ISO_RE, DATE_TEXT_RE):
            for dm in rx.finditer(t):
                raw_dt = dm.group(1)
                ctx = _snip(t, dm.start(), dm.end(), 85)
                tight = t[max(0, dm.start() - 25): dm.end() + 25].lower()
                if "©" in tight or "copyright" in tight or CALENDAR_WIDGET_RE.search(ctx):
                    continue
                if ACTIVITY_CTX_RE.search(ctx):
                    parsed = _p(raw_dt)
                    if parsed and (best_dt is None or parsed > best_dt):
                        best_dt = parsed
                        best_ctx = ctx
        if best_dt and best_ctx:
            add("recent_activity", f"dated site activity {best_dt.date().isoformat()}", best_ctx, "positive", 0.75,
                pub=best_dt.date().isoformat())
    ys = [int(y) for y in YEAR_RE.findall(t)]
    if ys:
        add("site_updated", f"copyright year {max(ys)}", f"© {max(ys)}", "positive", 0.4, pub=f"{max(ys)}-01-01")
    if page.last_modified:
        try:
            d = parsedate_to_datetime(page.last_modified)
            add("site_updated", f"HTTP Last-Modified {d.date()}", f"Last-Modified: {page.last_modified}", "positive", 0.3,
                pub=d.astimezone(timezone.utc).date().isoformat())
        except (TypeError, ValueError):
            pass
    for _, h in page.links:
        if re.search(r"(facebook|instagram|linkedin)\.com/(?!sharer|share|plugins)", h, re.I):
            add("social", h[:150], h[:150], "neutral", 0.5)
    return out

def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()

LLM_SYSTEM = ("You extract facts about a business from its public web page text. Return ONLY a JSON list. Each item: "
              '{"claim_type": one of [services, owner, manager, workforce, bays, branches, closure], "value": string or '
              'object, "quote": an EXACT verbatim substring copied from the text that supports the claim}. '
              "Never infer or guess. If the text does not state it, omit it. Return [] if nothing.")

def extract_llm(llm, text: str) -> list[dict]:
    """Quote-verified LLM extraction. Anything whose quote is not literally in `text` is dropped."""
    try:
        raw = llm.complete(LLM_SYSTEM, text[:12000])
        m = re.search(r"\[.*\]", raw, re.S)
        items = json.loads(m.group(0)) if m else []
    except Exception:
        return []
    ntext, out = _norm_ws(text), []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict): continue
        q, ct = it.get("quote"), it.get("claim_type")
        if not q or not isinstance(q, str) or len(q) < 8 or _norm_ws(q) not in ntext:
            continue
        if ct not in ("services", "owner", "manager", "workforce", "bays", "branches", "closure"):
            continue
        out.append(dict(claim_type=ct, value=it.get("value"), quote=q, polarity="negative" if ct == "closure" else "positive",
                        confidence=0.5, published_at=None))
    return out
