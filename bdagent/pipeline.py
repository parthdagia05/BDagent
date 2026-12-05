"""Stage pipeline with DB checkpoints. Stages are idempotent functions; interrupted runs resume at the first
unfinished stage/task. Parallel workers only append evidence; derived state is computed after a barrier."""
from __future__ import annotations
import json, re, threading, time, traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable
from . import contacts as contacts_mod, scoring, tags as tags_mod, verify, fetcher
from .config import EXCLUDED_SEARCH_DOMAINS, EXCLUDED_WEBSITE_PATTERNS, RESEARCH_REUSE_DAYS, Settings, load_industries
from .db import Database, now
from .evidence import add_evidence, evidence_for, valid_evidence_for
from .extract import extract_rules, extract_llm
from .facts import collect
from .normalize import (classify_domain, core_name, domain_of, host_matches, is_aggregator, is_directory_or_portal,
                        is_map_mirror, is_search_provider, may_fetch, name_similarity, norm_phone, pincode, split_phones)
from .providers import osm as osm_mod
from .providers.base import AuthError, ProviderError, QuotaExceeded, RateLimitError, TransientProviderError, Usage
from .providers.google_places import GooglePlacesProvider
from .providers.llm import get_llm
from .providers.osm import OSMProvider, geocode_bbox, grid
from .providers.search import search_providers
from .providers.serper_places import SerperPlacesProvider
from .store import resolve_companies, upsert_candidate

STAGES = ["discover", "research", "verify", "contacts", "qualify", "outreach"]
DEMO_STAGES = ["discover", "verify_websites", "collect_evidence", "verify", "contacts", "qualify", "outreach"]
DEMO_STAGE_DEPS = {
    "discover": [],
    "verify_websites": ["discover"],
    "collect_evidence": ["verify_websites"],
    "verify": ["collect_evidence"],
    "contacts": ["verify"],
    "qualify": ["contacts"],
    "outreach": ["qualify"],
}
CANCEL: dict[str, threading.Event] = {}

class Cancelled(Exception):
    pass

@dataclass
class Deps:
    """Injectable dependencies (tests pass fakes). Nothing here fabricates data."""
    settings: Settings
    discovery: list = field(default_factory=list)
    google: object | None = None
    search: list = field(default_factory=list)
    llm: object | None = None
    fetch: Callable = None
    geocode: Callable = None

    @staticmethod
    def default(settings: Settings, cfg: dict) -> "Deps":
        g = GooglePlacesProvider(settings)
        sp = SerperPlacesProvider(settings)
        disc = [OSMProvider(settings, cfg["osm_filters"])]
        if g.available():
            disc.append(g)
        if sp.available():
            disc.append(sp)
        return Deps(settings, discovery=disc,
                    google=g if g.available() else None, search=search_providers(settings), llm=get_llm(settings),
                    fetch=lambda url: fetcher.fetch(url, settings.user_agent), geocode=None)

def retry(fn, tries=3, base=1.0, check=None):
    last = None
    for i in range(tries):
        if check: check()
        try:
            return fn()
        except (QuotaExceeded, AuthError):
            raise
        except Exception as e:  # noqa
            last = e
            if i < tries - 1:
                time.sleep(base * (2 ** i))
    raise last

PORTAL_BODY_HINTS = ("claim this business", "add your business", "list your business", "is this your business", "listed on ")

def check_website_url_policy(url: str | None, extra_excluded: tuple[str, ...] = ()) -> tuple[bool, str]:
    """Domain & URL pre-validation for official websites (fast, offline)."""
    if not url:
        return False, "empty_url"
    dom = domain_of(url)
    if not dom:
        return False, "invalid_domain"
    if is_search_provider(dom) or any(host_matches(dom, d) for d in EXCLUDED_SEARCH_DOMAINS):
        return False, f"search_provider_domain:{dom}"
    kind = classify_domain(url)
    if kind == "map_portal" or is_map_mirror(url):
        return False, f"map_or_gbp_mirror:{dom}"
    if kind == "social_profile":
        return False, f"social_profile:{dom}"
    if kind in ("directory_aggregator", "chain_portal") or is_aggregator(dom) or is_directory_or_portal(url):
        return False, f"directory_or_aggregator:{dom}"
    low = url.lower()
    for pat in (*EXCLUDED_WEBSITE_PATTERNS, *extra_excluded):
        if pat in low:
            return False, f"excluded_url_pattern:{pat}"
    return True, "policy_ok"

GENERIC_SINGLE_CORE = {"station", "tyre", "tyres", "care", "point", "hub", "zone", "express", "plus", "world", "club"}

def validate_website_candidate(biz: dict, url: str | None, fetch_fn: Callable | None = None,
                               extra_excluded: tuple[str, ...] = (), cfg: dict | None = None) -> tuple[bool, str, dict, list]:
    """Validate whether `url` is the genuine first-party official website of `biz`.
    Returns (is_valid, reason, signals, fetched_pages)."""
    ok_pol, pol_reason = check_website_url_policy(url, extra_excluded=extra_excluded)
    if not ok_pol:
        return False, pol_reason, {"url_policy": pol_reason}, []
    dom = domain_of(url)
    if not fetch_fn or not may_fetch(dom):
        return False, f"fetch_blocked:{dom}", {"fetch_blocked": True}, []
    home = fetch_fn(url)
    if not home.ok:
        return False, f"unreachable:{home.error}", {"reachable": False, "error": home.error}, []
    # Re-check final resolved URL after redirects
    ok_final, final_reason = check_website_url_policy(home.url, extra_excluded=extra_excluded)
    if not ok_final:
        return False, f"redirect_{final_reason}", {"final_url": home.url}, []
    pages = [home]
    want = ("contact", "about", "service", "team", "location", "branch", "blog", "news", "update")
    seen = {home.url}
    for text, href in home.links:
        if len(pages) >= 5:
            break
        hd = domain_of(href)
        if hd == domain_of(home.url) and href not in seen and any(w in (text + href).lower() for w in want):
            seen.add(href)
            p = fetch_fn(href)
            if p.ok:
                pages.append(p)
    blob = "\n".join(p.text for p in pages).lower()
    digits_blob = "".join(c for c in blob if c.isdigit())
    # Strip trailing branch/locality qualifiers after comma/pipe when computing brand core
    raw_brand = re.split(r"[,|]", biz.get("name") or "")[0].strip() or (biz.get("name") or "")
    cn = core_name(raw_brand)
    cn_tokens = [t for t in cn.split() if len(t) >= 3 and t not in GENERIC_SINGLE_CORE]
    title_sim = max(
        name_similarity(biz.get("name") or "", home.title or ""),
        name_similarity(raw_brand, home.title or ""),
    )
    if cn in GENERIC_SINGLE_CORE:
        title_sim = 0.0
    if len(cn.split()) >= 2:
        core_hit = cn in blob
    elif len(cn) >= 5 and cn not in GENERIC_SINGLE_CORE:
        core_hit = bool(re.search(r"\b" + re.escape(cn) + r"\b", blob))
    else:
        core_hit = False
    dom_slug = re.sub(r"[^a-z0-9]", "", domain_of(home.url) or "")
    cn_slug = re.sub(r"[^a-z0-9]", "", cn)
    brand_tok = re.sub(r"[^a-z0-9]", "", cn_tokens[0]) if cn_tokens else ""
    domain_match = (len(cn_slug) >= 4 and cn_slug in dom_slug) or (len(brand_tok) >= 3 and brand_tok in dom_slug)
    phone_match = bool(biz.get("phone_norm")) and biz["phone_norm"] in digits_blob
    from .extract import PHONE_RE
    site_phones = {norm_phone(m.group(0)) for m in PHONE_RE.finditer("\n".join(p.text for p in pages))}
    site_phones.discard(None)
    name_ok = title_sim >= 75 or core_hit or (phone_match and domain_match)
    area_tokens = [t for t in re.split(r"[\s,/-]+", (biz.get("area") or "") + " " + (biz.get("address") or ""))
                   if len(t) >= 4 and t.lower() not in {"india", "road", "near", "opposite", "nagar", "colony", (biz.get("city") or "").lower()}]
    pin = pincode(biz.get("address"))
    area_match = (bool(pin) and pin in blob) or any(t.lower() in blob for t in area_tokens[:5])
    city_first = ((biz.get("city") or "").lower().split() or [""])[0]
    city_match = bool(city_first) and city_first in blob
    kw_hits = sum(1 for k in (cfg or {}).get("category_keywords", []) if k in blob)
    portal_hits = sum(1 for h in PORTAL_BODY_HINTS if h in blob)
    signals = {
        "title_sim": round(title_sim, 1),
        "core_hit": core_hit,
        "name_ok": name_ok,
        "domain_match": domain_match,
        "phone_match": phone_match,
        "area_match": area_match,
        "city_match": city_match,
        "service_hits": kw_hits,
        "portal_hits": portal_hits,
    }
    if biz.get("phone_norm") and not phone_match and site_phones and not domain_match:
        return False, "identity_mismatch:conflicting_phone_on_site", signals, pages
    if portal_hits >= 1 and not phone_match and not domain_match:
        return False, "directory_portal_content", signals, pages
    if not name_ok:
        return False, "identity_mismatch:no_name_or_title_match", signals, pages
    corroborated = phone_match or (area_match and (city_match or kw_hits >= 1)) or (domain_match and (city_match or kw_hits >= 1)) or (city_match and kw_hits >= 2)
    if not corroborated:
        return False, "insufficient_identity_signals:title_only_without_phone_area_or_domain", signals, pages
    return True, "validated_first_party", signals, pages

_GENERIC_BRAND_WORDS = {
    "car", "cars", "auto", "autos", "motor", "motors", "garage", "garages", "service", "services",
    "center", "centre", "workshop", "multi", "brand", "multibrand", "care", "repairs", "repair",
    "hyd", "hyderabad", "india", "pvt", "ltd", "and", "the", "of",
}
_FOREIGN_CITY_RE = re.compile(r"\b(karachi|lahore|islamabad|pakistan|dubai|uae)\b")
_OTHER_INDIAN_CITY_RE = re.compile(r"\b(bengaluru|bangalore|attibele|chennai|mumbai|pune|delhi|noida|gurgaon|gurugram|kolkata|ahmedabad|kochi)\b")
_NON_OP_SOCIAL_RE = re.compile(r"(#forsale|\bfor sale\b|\bbrand comparison\b|\b\d+\s*min read\b)")
_SOCIAL_NOISE_PATH_RE = re.compile(r"(/popular/|/explore/|/tags/|/hashtag/|/directory/|/search|/login|google\.com/goto)")
_ON_DATE_RE = re.compile(r"\bon\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})\b")


def _attributable_activity_date(b: dict, r: dict, area: str, title_sim: int):
    """Return parsed datetime iff search/social result is genuinely attributable to business b and dated <= ~1yr."""
    from .evidence import _p
    u = r.get("url") or ""
    low_u = u.lower()
    if _SOCIAL_NOISE_PATH_RE.search(low_u):
        return None
    raw_text = f"{r.get('title') or ''} {r.get('snippet') or ''}"
    blob = raw_text.lower()
    city_tok = ((b.get("city") or "").lower().split() or [""])[0]
    area_tok = (area or "").lower().split(",")[0].strip()
    city_hit = bool((city_tok and city_tok in blob) or (area_tok and area_tok in blob))
    if _FOREIGN_CITY_RE.search(blob) and city_tok not in {"karachi", "lahore", "islamabad", "pakistan", "dubai", "uae"}:
        return None
    if _OTHER_INDIAN_CITY_RE.search(blob) and (not city_tok or city_tok not in blob):
        return None
    if _NON_OP_SOCIAL_RE.search(blob):
        return None

    site_dom = domain_of(b.get("website") or b.get("website_domain") or "")
    domain_hit = bool(site_dom and len(site_dom) >= 6 and (site_dom in blob or site_dom in low_u))
    bphone = norm_phone(b.get("phone_norm") or b.get("phone") or "")
    found_phones = [norm_phone(p) for p in split_phones(raw_text) if norm_phone(p)]
    phone_hit = bool(bphone and bphone in found_phones)
    if bphone and found_phones and not phone_hit and not domain_hit:
        return None

    tokens = [t for t in re.findall(r"[a-z0-9]+", (core_name(b.get("name") or "")).lower())
              if len(t) >= 2 and t not in _GENERIC_BRAND_WORDS]
    hay = f"{blob} {low_u}"
    if tokens:
        brand_hit = all(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", hay) for t in tokens)
        if not brand_hit and len(tokens) >= 2:
            brand_hit = "".join(tokens) in re.sub(r"[^a-z0-9]", "", hay)
        # Very short 2-char token (e.g. "AS") needs second signal (domain, phone, or higher title_sim)
        if brand_hit and len(tokens) == 1 and len(tokens[0]) <= 2 and not (domain_hit or phone_hit or title_sim >= 90):
            brand_hit = False
    else:
        brand_hit = False

    if not (domain_hit or phone_hit or (brand_hit and city_hit and (title_sim >= 85 or (len(tokens) >= 2 and any(len(t) >= 4 for t in tokens))))):
        return None

    raw_date = r.get("date")
    if raw_date:
        return _p(raw_date)
    m = _ON_DATE_RE.search(raw_text)
    return _p(m.group(1)) if m else None


class Pipeline:
    def __init__(self, db: Database, run_id: str, deps: Deps, industries: dict | None = None):
        self.db, self.run_id, self.deps = db, run_id, deps
        r = db.one("SELECT * FROM runs WHERE id=?", (run_id,))
        self.rec = dict(r)
        self.params = json.loads(r["params_json"] or "{}")
        inds = industries or load_industries()
        self.cfg = inds[self.params.get("industry_key", "car_garage")]
        self.usage = Usage(db, run_id)
        self.weights = dict(deps.settings.weights, **(self.params.get("weights") or {}))
        self.cancel = CANCEL.setdefault(run_id, threading.Event())
        self._lock = threading.Lock()
        self._quota_tripped: set[str] = set()
        self._auth_failed: set[str] = set()
        self._seen_details: set[str] = set()
        self._unverified_details: set[str] = set()
        self._det_sites: dict[str, str] = {}

    def _health(self, provider: str, *, ok: bool = True, kind: str | None = None, err: str | None = None):
        with self._lock:
            q_inc = 1 if kind == "quota" else 0
            a_inc = 1 if kind == "auth" else 0
            r_inc = 1 if kind == "rate_limit" else 0
            t_inc = 1 if kind == "transient" else 0
            deg = 1 if (q_inc or a_inc) else 0
            self.db.x(
                """INSERT INTO provider_health(run_id,provider,total_calls,ok_calls,failed_calls,quota_errors,auth_errors,
                                               rate_limits,transient_errors,degraded,last_error,updated_at)
                   VALUES(?,?,1,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(run_id,provider) DO UPDATE SET
                     total_calls = total_calls + 1,
                     ok_calls = ok_calls + excluded.ok_calls,
                     failed_calls = failed_calls + excluded.failed_calls,
                     quota_errors = quota_errors + excluded.quota_errors,
                     auth_errors = auth_errors + excluded.auth_errors,
                     rate_limits = rate_limits + excluded.rate_limits,
                     transient_errors = transient_errors + excluded.transient_errors,
                     degraded = MAX(degraded, excluded.degraded),
                     last_error = COALESCE(excluded.last_error, provider_health.last_error),
                     updated_at = excluded.updated_at""",
                (self.run_id, provider, 1 if ok else 0, 0 if ok else 1, q_inc, a_inc, r_inc, t_inc, deg,
                 err[:250] if err else None, now()),
            )
            if deg:
                self._mark_degraded(f"{provider}: {err or kind}")

    def _mark_degraded(self, reason: str):
        cur = self.db.one("SELECT degraded_reason FROM runs WHERE id=?", (self.run_id,))
        existing = (cur["degraded_reason"] or "") if cur else ""
        reasons = [x for x in existing.split("; ") if x]
        if reason[:160] not in reasons:
            reasons.append(reason[:160])
        self.db.x("UPDATE runs SET degraded=1, degraded_reason=?, updated_at=? WHERE id=?",
                  ("; ".join(reasons)[:500], now(), self.run_id))

    # ---------- helpers ----------
    def log(self, stage, msg, level="info", bid=None):
        self.db.event(self.run_id, stage, msg, level, bid)

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def stage_status(self, stage):
        r = self.db.one("SELECT status FROM run_stages WHERE run_id=? AND stage=?", (self.run_id, stage))
        return r["status"] if r else None

    def set_stage(self, stage, status, detail=None):
        self.db.x("""INSERT INTO run_stages(run_id,stage,status,started_at,finished_at,detail) VALUES(?,?,?,?,?,?)
                     ON CONFLICT(run_id,stage) DO UPDATE SET status=excluded.status,
                     finished_at=excluded.finished_at,
                     detail=COALESCE(excluded.detail, run_stages.detail)""",
                  (self.run_id, stage, status, now(), now() if status != "running" else None, detail))

    def task_done(self, key):
        r = self.db.one("SELECT status FROM run_tasks WHERE run_id=? AND task_key=?", (self.run_id, key))
        return bool(r and r["status"] == "done")

    def task_set(self, key, stage, status, err=None):
        self.db.x("""INSERT INTO run_tasks(run_id,task_key,stage,status,attempts,error,updated_at) VALUES(?,?,?,?,1,?,?)
                     ON CONFLICT(run_id,task_key) DO UPDATE SET status=excluded.status, attempts=attempts+1,
                     error=excluded.error, updated_at=excluded.updated_at""",
                  (self.run_id, key, stage, status, err, now()))

    # ---------- orchestration ----------
    def run(self):
        self.db.x("UPDATE runs SET status='running', error=NULL, updated_at=? WHERE id=?", (now(), self.run_id))
        try:
            for st in STAGES:
                if self.stage_status(st) == "done":
                    continue
                self.check()
                self.set_stage(st, "running")
                self.log(st, f"Stage '{st}' started")
                getattr(self, "stage_" + st)()
                self.set_stage(st, "done")
                if st == "research":
                    self.set_stage("verify_websites", "done")
                    self.set_stage("collect_evidence", "done")
                self.log(st, f"Stage '{st}' finished")
            self.db.x("UPDATE runs SET status='complete', updated_at=? WHERE id=?", (now(), self.run_id))
            self.log("run", "Run complete")
        except Cancelled:
            self.db.x("UPDATE runs SET status='cancelled', updated_at=? WHERE id=?", (now(), self.run_id))
            self.log("run", "Run cancelled; progress is checkpointed and can be resumed", "warn")
        except Exception as e:  # noqa
            self.db.x("UPDATE runs SET status='failed', error=?, updated_at=? WHERE id=?", (str(e)[:500], now(), self.run_id))
            self.log("run", f"Run failed: {e}. Completed work is checkpointed; resume to continue.", "error")
            self.db.audit("system", "run_failed", self.run_id, detail={"trace": traceback.format_exc()[-1500:]})
        finally:
            self.cancel.clear()

    def check_stage_deps(self, stage: str) -> None:
        if stage not in DEMO_STAGE_DEPS:
            raise ValueError(f"Unknown stage '{stage}'")
        res_done = self.stage_status("research") == "done"
        for dep in DEMO_STAGE_DEPS[stage]:
            dep_ok = (self.stage_status(dep) == "done") or (res_done and dep in ("verify_websites", "collect_evidence"))
            if not dep_ok:
                raise ValueError(f"Complete '{dep}' before running '{stage}'.")

    def run_single_stage(self, stage: str) -> None:
        """Execute one pipeline stage on demand with prerequisite and error checkpointing."""
        self.check_stage_deps(stage)
        self.db.x("UPDATE runs SET status='running', error=NULL, updated_at=? WHERE id=?", (now(), self.run_id))
        try:
            self.check()
            self.set_stage(stage, "running")
            self.log(stage, f"Stage '{stage}' started")
            getattr(self, "stage_" + stage)()
            self.set_stage(stage, "done")
            if stage == "collect_evidence":
                self.set_stage("research", "done")
            self.log(stage, f"Stage '{stage}' finished")
            all_done = all(
                (self.stage_status(s) == "done") or (self.stage_status("research") == "done" and s in ("verify_websites", "collect_evidence"))
                for s in DEMO_STAGES
            )
            final_st = "complete" if all_done else "ready"
            self.db.x("UPDATE runs SET status=?, updated_at=? WHERE id=?", (final_st, now(), self.run_id))
        except Cancelled:
            self.set_stage(stage, "cancelled")
            self.db.x("UPDATE runs SET status='cancelled', updated_at=? WHERE id=?", (now(), self.run_id))
            self.log(stage, f"Stage '{stage}' cancelled", "warn")
        except Exception as e:  # noqa
            self.set_stage(stage, "failed", str(e)[:300])
            self.db.x("UPDATE runs SET status='failed', error=?, updated_at=? WHERE id=?", (str(e)[:500], now(), self.run_id))
            self.log(stage, f"Stage '{stage}' failed: {e}", "error")
            self.db.audit("system", "stage_failed", self.run_id, detail={"stage": stage, "trace": traceback.format_exc()[-1200:]})
        finally:
            self.cancel.clear()

    # ---------- 1. discovery ----------
    def areas(self):
        cities = self.cfg["cities"]
        city = self.rec["city"]
        base = cities.get(city, {"areas": [city]})["areas"]
        loc = (self.rec["locality"] or "").strip()
        return [f"{loc}, {a}" for a in base[:1]] if loc else base

    def stage_discover(self):
        tasks = []
        for area in self.areas():
            try:
                bbox = retry(lambda: (self.deps.geocode or (lambda p: geocode_bbox(self.db, self.deps.settings, p)))(area),
                             check=self.check)
            except Exception as e:  # noqa
                self.log("discover", f"Could not geocode '{area}': {e}", "error"); continue
            cells = grid(bbox, self.cfg.get("grid_step_deg", 0.12)) if not self.rec["locality"] else [bbox]
            self.log("discover", f"Area '{area}': {len(cells)} search cell(s)")
            for ci, cell in enumerate(cells):
                for prov in self.deps.discovery:
                    if prov.name == "serper_places" and ci > 0:
                        continue
                    if prov.name == "osm":
                        qs = [None]
                    elif prov.name == "serper_places":
                        qs = self.cfg["google_queries"][:2] if self.rec["locality"] else self.cfg["google_queries"][:3]
                    elif self.rec["locality"] and self.rec["target"] <= 20:
                        qs = self.cfg["google_queries"][:1]
                    else:
                        qs = self.cfg["google_queries"]
                    for q in qs:
                        tasks.append((f"disc:{prov.name}:{area}:{ci}:{q}", prov, cell, q, area))
        found = 0
        def work(t):
            key, prov, cell, q, area = t
            if self.task_done(key): return 0
            self.check()
            if prov.name in self._quota_tripped or prov.name in self._auth_failed:
                self.task_set(key, "discover", "skipped", f"{prov.name} disabled for run after quota/auth failure")
                return 0
            try:
                if prov.name == "google_places":
                    self.usage.check("google_places", 3)
                loc_arg = (self.rec["locality"] or area) if prov.name == "serper_places" else self.rec["locality"]
                cands = retry(lambda: prov.search(cell, q, loc_arg), tries=2, check=self.check)
                if prov.name == "serper_places":
                    self.usage.record("serper", "places", 1)
                else:
                    self.usage.record(prov.name, "search", 3 if prov.name == "google_places" else 1)
                self._health(prov.name, ok=True)
            except Cancelled:
                raise
            except (QuotaExceeded, AuthError) as e:
                kind = "auth" if isinstance(e, AuthError) else "quota"
                with self._lock:
                    if isinstance(e, AuthError): self._auth_failed.add(prov.name)
                    else: self._quota_tripped.add(prov.name)
                self.usage.record(prov.name, "search", 1, ok=False, error=str(e)[:200])
                self._health(prov.name, ok=False, kind=kind, err=str(e)[:200])
                self.task_set(key, "discover", "failed", str(e)[:300]); self.log("discover", str(e), "warn"); return 0
            except Exception as e:  # noqa
                kind = "rate_limit" if isinstance(e, RateLimitError) else "transient"
                self.usage.record(prov.name, "search", 1, ok=False, error=str(e)[:200])
                self._health(prov.name, ok=False, kind=kind, err=str(e)[:200])
                self.task_set(key, "discover", "failed", str(e)[:300])
                self.log("discover", f"Provider {prov.name} failed for {area} cell: {e}", "error"); return 0
            new = 0
            env = (self.rec.get("environment") or "assessment")
            for c in cands:
                bid, is_new = upsert_candidate(self.db, self.run_id, c, city=self.rec["city"], area=area,
                                               industry=self.cfg["industry"], sub_industry=self.cfg["sub_industry"],
                                               environment=env)
                new += is_new
            self.task_set(key, "discover", "done")
            self.log("discover", f"{prov.name}: {len(cands)} listings, {new} new businesses ({area})")
            return len(cands)
        # Overpass is a shared community server: keep concurrency low.
        with ThreadPoolExecutor(max_workers=2) as ex:
            for fut in as_completed([ex.submit(work, t) for t in tasks]):
                found += fut.result()
        n_rec = self.db.one("SELECT COUNT(*) c FROM source_records WHERE run_id=?", (self.run_id,))["c"]
        n_biz = self.db.one("SELECT COUNT(*) c FROM run_businesses WHERE run_id=?", (self.run_id,))["c"]
        self.log("discover", f"Discovery: {n_rec} source records -> {n_biz} unique businesses ({n_rec - n_biz} duplicates merged)")

    # ---------- 2. research ----------
    def research_targets(self):
        cap = self.params.get("research_cap") or min(max(self.rec["target"] * 3, 60), 200)
        rows = self.db.q("""SELECT b.* FROM businesses b JOIN run_businesses rb ON rb.business_id=b.id AND rb.run_id=?
                            ORDER BY (b.website IS NOT NULL) DESC, (b.phone_norm IS NOT NULL) DESC, b.id""", (self.run_id,))
        return [dict(r) for r in rows[:cap]]

    def stage_verify_websites(self):
        targets = self.research_targets()
        self.log("verify_websites", f"Verifying websites and domain identities for {len(targets)} businesses")
        def work(b):
            self.check()
            try:
                self.research_one(b, extract_content=False)
                self.task_set("verify_web:" + b["id"], "verify_websites", "done")
            except Cancelled:
                raise
            except Exception as e:  # noqa
                self.task_set("verify_web:" + b["id"], "verify_websites", "failed", str(e)[:300])
                self.log("verify_websites", f"{b['name']}: website check failed ({e})", "error", b["id"])
        with ThreadPoolExecutor(max_workers=6) as ex:
            for f in as_completed([ex.submit(work, b) for b in targets]):
                f.result()
        if self._unverified_details:
            n_uv = len(self._unverified_details)
            self._mark_degraded(f"google_places details skipped/failed for {n_uv} business(es) due to quota or provider error")
            self.log("verify_websites", f"DEGRADED: {n_uv} business(es) could not be checked via Google Place Details", "warn")

    def stage_collect_evidence(self):
        targets = self.research_targets()
        self.log("collect_evidence", f"Extracting evidence and dated operational signals for {len(targets)} businesses")
        def work(b):
            self.check()
            try:
                fresh_b = dict(self.db.one("SELECT * FROM businesses WHERE id=?", (b["id"],)))
                if fresh_b.get("website_status") == "validated" and fresh_b.get("website"):
                    self.read_site(fresh_b, fresh_b["website"])
                if fresh_b.get("website_status") == "validated" and self.deps.search:
                    if verify.assess(valid_evidence_for(self.db, fresh_b["id"])).get("fresh_activity") is None:
                        self._find_attributable_social_activity(fresh_b)
                self.db.x("UPDATE run_businesses SET researched=1 WHERE run_id=? AND business_id=?", (self.run_id, b["id"]))
                self.db.x("INSERT OR REPLACE INTO cache(key,value,ts) VALUES(?,?,?)", ("researched:" + b["id"], "1", now()))
                self.task_set("evidence:" + b["id"], "collect_evidence", "done")
            except Cancelled:
                raise
            except Exception as e:  # noqa
                self.task_set("evidence:" + b["id"], "collect_evidence", "failed", str(e)[:300])
                self.log("collect_evidence", f"{b['name']}: evidence extraction failed ({e})", "error", b["id"])
        with ThreadPoolExecutor(max_workers=6) as ex:
            for f in as_completed([ex.submit(work, b) for b in targets]):
                f.result()

    def stage_research(self):
        targets = self.research_targets()
        self.log("research", f"Researching {len(targets)} businesses (parallel workers; evidence only)")
        todo = []
        reuse = not self.params.get("force_reresearch")
        for b in targets:
            fresh = self.db.one("SELECT ts FROM cache WHERE key=?", ("researched:" + b["id"],)) if reuse else None
            rb = self.db.one("SELECT researched FROM run_businesses WHERE run_id=? AND business_id=?", (self.run_id, b["id"]))
            if rb["researched"]:
                continue
            if fresh and (datetime.now(timezone.utc) - datetime.fromisoformat(fresh["ts"])).days < RESEARCH_REUSE_DAYS:
                self.db.x("UPDATE run_businesses SET researched=1 WHERE run_id=? AND business_id=?", (self.run_id, b["id"]))
                self.log("research", f"{b['name']}: researched <{RESEARCH_REUSE_DAYS} days ago in an earlier run; reusing its evidence", bid=b["id"]); continue
            todo.append(b)
        def work(b):
            self.check()
            try:
                self.research_one(b)
                self.db.x("UPDATE run_businesses SET researched=1 WHERE run_id=? AND business_id=?", (self.run_id, b["id"]))
                self.db.x("INSERT OR REPLACE INTO cache(key,value,ts) VALUES(?,?,?)", ("researched:" + b["id"], "1", now()))
                self.task_set("research:" + b["id"], "research", "done")
            except Cancelled:
                raise
            except Exception as e:  # noqa
                self.task_set("research:" + b["id"], "research", "failed", str(e)[:300])
                self.log("research", f"{b['name']}: research failed ({e})", "error", b["id"])
        with ThreadPoolExecutor(max_workers=6) as ex:
            for f in as_completed([ex.submit(work, b) for b in todo]):
                f.result()
        if self._unverified_details:
            n_uv = len(self._unverified_details)
            self._mark_degraded(f"google_places details skipped/failed for {n_uv} business(es) due to quota or provider error")
            self.log("research", f"DEGRADED: {n_uv} business(es) could not be checked via Google Place Details", "warn")

    def ev(self, b, **kw):
        return add_evidence(self.db, business_id=b["id"], run_id=self.run_id, **kw)

    def research_one(self, b, *, extract_content: bool = True):
        bid, d = b["id"], self.deps
        self.log("research", f"{b['name']}: checking operational status & collecting evidence", "info", bid)
        # (a) evidence from discovery sources
        for sr in self.db.q("SELECT * FROM source_records WHERE business_id=?", (bid,)):
            prov, extra = sr["provider"], (json.loads(sr["payload_json"] or "{}").get("extra") or {})
            st = "provider_api" if prov in ("google_places", "serper_places") else "osm"
            self.ev(b, source_name=prov, source_url=sr["url"], source_type=st, claim_type="exists",
                    claim_value=f"listed in {prov}", quote=None, polarity="positive", confidence=0.6, provider=prov,
                    observed_at=sr["observed_at"], published_at=None)
            if prov == "osm":
                if extra.get("osm_last_edit"):
                    self.ev(b, source_name="osm", source_url=sr["url"], source_type="osm", claim_type="note",
                            claim_value=f"OSM record last edited {extra['osm_last_edit'][:10]} (mapper edit, not business activity)",
                            polarity="neutral", confidence=0.3, provider="osm")
                if extra.get("email"):
                    self.ev(b, source_name="osm", source_url=sr["url"], source_type="osm", claim_type="email",
                            claim_value=str(extra["email"]).strip().lower(), polarity="positive", confidence=0.6, provider="osm")
                if extra.get("whatsapp"):
                    self.ev(b, source_name="osm", source_url=sr["url"], source_type="osm", claim_type="whatsapp",
                            claim_value=str(extra["whatsapp"]).strip(), polarity="positive", confidence=0.6, provider="osm")
            if prov == "google_places" and extra.get("businessStatus"):
                self.ev(b, source_name=prov, source_url=sr["url"], source_type="provider_api", claim_type="business_status",
                        claim_value=extra["businessStatus"], polarity="negative" if "CLOSED" in extra["businessStatus"] else "positive",
                        confidence=0.7, provider=prov)
        if b["phone_norm"]:
            srcs = [sr["provider"] for sr in self.db.q("SELECT provider FROM source_records WHERE business_id=?", (bid,))]
            p0 = srcs[0] if srcs else "osm"
            self.ev(b, source_name=p0, source_url=None, source_type="provider_api" if p0 in ("google_places", "serper_places") else "osm",
                    claim_type="phone", claim_value=b["phone_norm"], quote=b["phone"], polarity="positive", confidence=0.6, provider=p0)
        # (b) chain/franchise signal from name (rule)
        low = (b["name"] or "").lower() + " "
        for ch in self.cfg.get("chain_names", []):
            if ch in low:
                self.ev(b, source_name="rule:name_match", source_url=None, source_type="provider_api", claim_type="chain",
                        claim_value=ch.strip(), quote=b["name"], polarity="neutral", confidence=0.6, provider="rule"); break
        # (c) Google details: liveness + recent review dates (cached + quota-safe, derived facts only)
        for sr in self.db.q("SELECT * FROM source_records WHERE business_id=? AND provider='google_places'", (bid,)):
            pid = sr["provider_ref"]
            if d.google:
                with self._lock:
                    disabled = ("google_places" in self._quota_tripped) or ("google_places" in self._auth_failed)
                    already = pid in self._seen_details
                    if not disabled and not already:
                        self._seen_details.add(pid)
                if disabled:
                    with self._lock: self._unverified_details.add(bid)
                    self.task_set(f"gdetails:{bid}", "research", "skipped", "google_places quota/auth tripped")
                    continue
                if already:
                    continue
                cached = self.db.one("SELECT value, ts FROM cache WHERE key=?", ("gdetails:" + pid,))
                if cached and (datetime.now(timezone.utc) - datetime.fromisoformat(cached["ts"])).days < 7:
                    try:
                        self.ingest_google_details(b, sr, json.loads(cached["value"]))
                        continue
                    except Exception:
                        pass
                try:
                    self.usage.check("google_places", 1)
                    det = retry(lambda: d.google.details(pid), tries=2, check=self.check)
                    self.usage.record("google_places", "details", 1)
                    self._health("google_places", ok=True)
                    with self.db.tx():
                        self.db.x("INSERT OR REPLACE INTO cache(key,value,ts) VALUES(?,?,?)",
                                  ("gdetails:" + pid, json.dumps(det), now()))
                    self.ingest_google_details(b, sr, det)
                except Cancelled:
                    raise
                except (QuotaExceeded, AuthError) as e:
                    kind = "auth" if isinstance(e, AuthError) else "quota"
                    with self._lock:
                        if isinstance(e, AuthError): self._auth_failed.add("google_places")
                        else: self._quota_tripped.add("google_places")
                        self._unverified_details.add(bid)
                    self.usage.record("google_places", "details", 1, ok=False, error=str(e)[:200])
                    self._health("google_places", ok=False, kind=kind, err=str(e)[:200])
                    self.task_set(f"gdetails:{bid}", "research", "failed", str(e)[:300])
                    self.log("research", f"{b['name']}: Google details quota/auth error ({e})", "warn", bid)
                except Exception as e:  # noqa
                    kind = "rate_limit" if isinstance(e, RateLimitError) else "transient"
                    with self._lock:
                        self._unverified_details.add(bid)
                    self.usage.record("google_places", "details", 1, ok=False, error=str(e)[:200])
                    self._health("google_places", ok=False, kind=kind, err=str(e)[:200])
                    self.task_set(f"gdetails:{bid}", "research", "failed", str(e)[:300])
                    self.log("research", f"{b['name']}: Google details failed ({e})", "warn", bid)
        # (d) website discovery + validation + independent search evidence + extraction
        b = dict(self.db.one("SELECT * FROM businesses WHERE id=?", (bid,)))
        cand_urls: list[tuple[str, str]] = []
        if b.get("website"):
            cand_urls.append((b["website"], "listing"))
        if hasattr(self, "_det_sites") and bid in self._det_sites:
            cand_urls.append((self._det_sites[bid], "google_places"))
        n_src = self.db.one("SELECT COUNT(DISTINCT provider) c FROM source_records WHERE business_id=?", (bid,))["c"]
        if d.search and (b.get("website_status") != "validated" or n_src < 2):
            cand_urls.extend(self.find_website_candidates(b))
        # Deduplicate candidate URLs while preserving order
        seen_u = set()
        for url, src_prov in cand_urls:
            if not url or url in seen_u:
                continue
            seen_u.add(url)
            b = dict(self.db.one("SELECT * FROM businesses WHERE id=?", (bid,)))
            if b.get("website_status") == "validated" and b.get("website") and domain_of(b["website"]) == domain_of(url):
                if extract_content:
                    self.read_site(b, b["website"])
                break
            if self.validate_and_read_candidate(b, url, src_prov, extract_pages=extract_content):
                break
        else:
            b = dict(self.db.one("SELECT * FROM businesses WHERE id=?", (bid,)))
            if b.get("website_status") != "validated" and not b.get("website"):
                self.log("research", f"{b['name']}: no validated official website found", "info", bid)
        # (e) For validated websites lacking fresh activity, run 1 attributable company-social search
        b = dict(self.db.one("SELECT * FROM businesses WHERE id=?", (bid,)))
        if extract_content and b.get("website_status") == "validated" and d.search:
            if verify.assess(valid_evidence_for(self.db, bid)).get("fresh_activity") is None:
                self._find_attributable_social_activity(b)

    def _find_attributable_social_activity(self, b: dict) -> None:
        sp = next((p for p in self.deps.search if p.name == "serper" and p.name not in self._quota_tripped and p.name not in self._auth_failed), None)
        if not sp:
            return
        area = b.get("area") or self.rec["city"]
        city_tok = (self.rec["city"] or "").split()[0]
        core = re.sub(r"\s*[-–|].*$", "", (b.get("name") or "")).strip() or b["name"]
        q = f'(site:instagram.com OR site:facebook.com) "{core}" "{city_tok}"'
        try:
            self.usage.check(sp.name, 1)
            res = retry(lambda: sp.search(q, 5), tries=2, check=self.check)
            self.usage.record(sp.name, "search", 1)
            self._health(sp.name, ok=True)
        except Cancelled:
            raise
        except Exception as e:  # noqa
            self.usage.record(sp.name, "search", 1, ok=False, error=str(e)[:200])
            return
        for r in res:
            u = r.get("url") or ""
            rdom = domain_of(u)
            if not rdom or classify_domain(u) != "social_profile":
                continue
            tsim = name_similarity(b["name"], (r.get("title") or "").split("|")[0].split(" - ")[0])
            pd = _attributable_activity_date(b, r, area, tsim)
            if pd:
                self.ev(b, source_name=f"search:{sp.name}", source_url=u, source_type="third_party_site",
                        claim_type="recent_activity",
                        claim_value=f"dated company social post {pd.date().isoformat()} ({rdom})",
                        quote=(r.get("snippet") or r.get("title") or "")[:300],
                        published_at=pd.date().isoformat(), polarity="positive",
                        confidence=0.6, provider=sp.name, lineage=f"{sp.name}:dated_social_post")

    def _record_website_candidate(self, bid: str, url: str, src_prov: str, status: str, reason: str, signals: dict):
        with self.db.tx():
            self.db.x(
                """INSERT INTO website_candidates(business_id,run_id,url,domain,source_provider,status,reason,signals_json,observed_at)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(business_id,url) DO UPDATE SET status=excluded.status,reason=excluded.reason,
                   signals_json=excluded.signals_json,observed_at=excluded.observed_at""",
                (bid, self.run_id, url, domain_of(url), src_prov, status, reason, json.dumps(signals), now()),
            )
            if status == "rejected":
                # Record rejection without deleting pre-existing website values on historical rows unless unknown
                self.db.x(
                    """UPDATE businesses SET
                       website_status = CASE WHEN COALESCE(website_status,'unknown')='validated' THEN 'validated' ELSE 'rejected' END,
                       website_rejection_reason = CASE WHEN COALESCE(website_status,'unknown')='validated' THEN website_rejection_reason ELSE ? END
                       WHERE id=?""",
                    (reason[:250], bid),
                )

    def ingest_google_details(self, b, sr, det):
        url = det.get("googleMapsUri") or sr["url"]
        if det.get("businessStatus"):
            self.ev(b, source_name="google_places", source_url=url, source_type="provider_api", claim_type="business_status",
                    claim_value=det["businessStatus"], polarity="negative" if "CLOSED" in det["businessStatus"] else "positive",
                    confidence=0.75, provider="google_places", lineage="google_maps_details")
        if det.get("movedPlaceId"):
            self.ev(b, source_name="google_places", source_url=url, source_type="provider_api", claim_type="relocation",
                    claim_value=f"Google movedPlaceId={det['movedPlaceId']}", polarity="negative",
                    confidence=0.75, provider="google_places", lineage="google_maps_details")
        if det.get("nationalPhoneNumber"):
            p = norm_phone(det["nationalPhoneNumber"])
            if p:
                self.ev(b, source_name="google_places", source_url=url, source_type="provider_api", claim_type="phone",
                        claim_value=p, polarity="positive", confidence=0.75, provider="google_places", lineage="google_maps_details")
                if not b["phone_norm"]:
                    self.db.x("UPDATE businesses SET phone=?, phone_norm=? WHERE id=? AND phone_norm IS NULL", (det["nationalPhoneNumber"], p, b["id"]))
        if det.get("websiteUri"):
            if not hasattr(self, "_det_sites"):
                self._det_sites = {}
            self._det_sites[b["id"]] = det["websiteUri"]
        times = sorted([r["publishTime"] for r in det.get("reviews", []) if r.get("publishTime")], reverse=True)
        if times:   # derived fact only: date of newest review. Review text is NOT stored.
            self.ev(b, source_name="google_places", source_url=url, source_type="provider_api", claim_type="recent_activity",
                    claim_value=f"newest Google review dated {times[0][:10]} ({det.get('userRatingCount', '?')} ratings)",
                    published_at=times[0], polarity="positive", confidence=0.7, provider="google_places", lineage="google_maps_details")

    def find_website_candidates(self, b) -> list[tuple[str, str]]:
        area = b.get("area") or self.rec["city"]
        cands: list[tuple[str, str]] = []
        for tmpl in self.cfg["search_templates"][:1]:
            q = tmpl.format(name=b["name"], area=area.split(",")[0])
            for sp in self.deps.search:
                if sp.name in self._quota_tripped or sp.name in self._auth_failed:
                    continue
                try:
                    self.usage.check(sp.name, 1)
                    res = retry(lambda: sp.search(q, 6), tries=2, check=self.check)
                    self.usage.record(sp.name, "search", 1)
                    self._health(sp.name, ok=True)
                except Cancelled:
                    raise
                except (QuotaExceeded, AuthError) as e:
                    with self._lock:
                        if isinstance(e, AuthError): self._auth_failed.add(sp.name)
                        else: self._quota_tripped.add(sp.name)
                    self.usage.record(sp.name, "search", 1, ok=False, error=str(e)[:200])
                    self._health(sp.name, ok=False, kind="auth" if isinstance(e, AuthError) else "quota", err=str(e)[:200])
                    self.log("research", f"search {sp.name} disabled: {e}", "warn", b["id"]); continue
                except Exception as e:  # noqa
                    self.usage.record(sp.name, "search", 1, ok=False, error=str(e)[:200])
                    self._health(sp.name, ok=False, kind="rate_limit" if isinstance(e, RateLimitError) else "transient", err=str(e)[:200])
                    self.log("research", f"search {sp.name} failed: {e}", "warn", b["id"]); continue
                for r in res:
                    u = r.get("url")
                    dom = domain_of(u)
                    if not dom:
                        continue
                    title_sim = name_similarity(b["name"], (r.get("title") or "").split("|")[0].split(" - ")[0])
                    blob = ((r.get("title") or "") + " " + (r.get("snippet") or "")).lower()
                    city_hit = (b["city"] or "").lower().split()[0] in blob or (area or "").lower().split(",")[0] in blob
                    if is_search_provider(dom):
                        self._record_website_candidate(b["id"], u, sp.name, "rejected", f"search_provider_domain:{dom}", {"title_sim": title_sim})
                        continue
                    if is_aggregator(dom) or is_directory_or_portal(u):
                        # Useful discovery evidence, never an official first-party website
                        self._record_website_candidate(b["id"], u, sp.name, "rejected", f"directory_or_aggregator:{dom}", {"title_sim": title_sim})
                        if title_sim >= 80 and city_hit:
                            st = "provider_api" if is_map_mirror(u) else "directory"
                            lin = f"{sp.name}:google_mirror" if is_map_mirror(u) else f"{sp.name}:directory_listing"
                            self.ev(b, source_name=f"search:{sp.name}", source_url=u, source_type=st,
                                    claim_type="exists", claim_value=f"directory listing matches name+city ({dom})",
                                    quote=(r.get("snippet") or "")[:300], published_at=r.get("date"), polarity="positive",
                                    confidence=0.4, provider=sp.name, lineage=lin)
                        # Dated attributable company social post (never directory listings)
                        if classify_domain(u) == "social_profile":
                            pd = _attributable_activity_date(b, r, area, title_sim)
                            if pd:
                                self.ev(b, source_name=f"search:{sp.name}", source_url=u, source_type="third_party_site",
                                        claim_type="recent_activity",
                                        claim_value=f"dated company social post {pd.date().isoformat()} ({dom})",
                                        quote=(r.get("snippet") or r.get("title") or "")[:300],
                                        published_at=pd.date().isoformat(), polarity="positive",
                                        confidence=0.6, provider=sp.name, lineage=f"{sp.name}:dated_social_post")
                        continue
                    if title_sim >= 80 and city_hit:
                        self.ev(b, source_name=f"search:{sp.name}", source_url=u, source_type="search_snippet",
                                claim_type="exists", claim_value=f"web result matches name+city ({dom})",
                                quote=(r.get("snippet") or "")[:300], published_at=r.get("date"), polarity="positive",
                                confidence=0.5, provider=sp.name, lineage=f"{sp.name}:web_result")
                        pd = _attributable_activity_date(b, r, area, title_sim)
                        if pd:
                            self.ev(b, source_name=f"search:{sp.name}", source_url=u, source_type="third_party_site",
                                    claim_type="recent_activity",
                                    claim_value=f"dated web result {pd.date().isoformat()} ({dom})",
                                    quote=(r.get("snippet") or r.get("title") or "")[:300],
                                    published_at=pd.date().isoformat(), polarity="positive",
                                    confidence=0.65, provider=sp.name, lineage=f"{sp.name}:dated_web_result")
                        if title_sim >= 80:
                            cands.append((u, sp.name))
        return cands

    def validate_and_read_candidate(self, b, website: str, src_prov: str, *, extract_pages: bool = True) -> bool:
        d = self.deps
        ok, reason, signals, pages = validate_website_candidate(b, website, fetch_fn=d.fetch, cfg=self.cfg)
        if not ok:
            self._record_website_candidate(b["id"], website, src_prov, "rejected", reason, signals)
            self.log("research", f"{b['name']}: website candidate {website} rejected ({reason})", "warn", b["id"])
            # Preserve reachable non-search third-party URLs as neutral/third-party discovery notes (never first-party!)
            if pages and not is_search_provider(domain_of(website)):
                is_dir = is_aggregator(domain_of(website)) or is_directory_or_portal(website)
                self.ev(b, source_name=f"rejected-site:{domain_of(website)}", source_url=pages[0].url,
                        source_type="directory" if is_dir else "third_party_site", claim_type="note",
                        claim_value=f"rejected as official site ({reason})", polarity="neutral", confidence=0.3,
                        provider="site", lineage=f"rejected_candidate:{reason}")
            return False
        home = pages[0]
        dom = domain_of(home.url)
        self._record_website_candidate(b["id"], home.url, src_prov, "validated", reason, signals)
        self.db.x(
            "UPDATE businesses SET website=?, website_domain=?, website_status='validated', website_rejection_reason=NULL WHERE id=?",
            (home.url, dom, b["id"]),
        )
        if extract_pages:
            self._extract_pages(b, pages, dom, first_party=True)
        return True

    def read_site(self, b, website):
        d = self.deps
        ok, reason, signals, pages = validate_website_candidate(b, website, fetch_fn=d.fetch, cfg=self.cfg)
        if not ok:
            self._record_website_candidate(b["id"], website, "stored", "rejected", reason, signals)
            self.log("research", f"{b['name']}: website {website} failed validation ({reason}); ignored", "warn", b["id"])
            if reason.startswith("unreachable:"):
                self.ev(b, source_name="site-fetch", source_url=website, source_type="first_party_site", claim_type="note",
                        claim_value=f"website not retrievable at {observed_date()}: {reason}", polarity="neutral", confidence=0.3, provider="site")
            return
        home = pages[0]
        dom = domain_of(home.url)
        self._record_website_candidate(b["id"], home.url, "stored", "validated", reason, signals)
        self.db.x(
            "UPDATE businesses SET website=?, website_domain=?, website_status='validated', website_rejection_reason=NULL WHERE id=?",
            (home.url, dom, b["id"]),
        )
        self._extract_pages(b, pages, dom, first_party=True)

    def _extract_pages(self, b, pages, dom: str, *, first_party: bool):
        d = self.deps
        n = 0
        for p in pages:
            for c in extract_rules(p, self.cfg["task_categories"], self.cfg["category_keywords"],
                                   self.cfg.get("wrong_category_keywords", []), first_party=first_party, biz_name=b["name"]):
                if self.ev(b, source_name=f"site:{dom}", source_url=p.url, source_type="first_party_site", claim_type=c["claim_type"],
                           claim_value=c["value"], quote=c["quote"], published_at=c["published_at"], polarity=c["polarity"],
                           confidence=c["confidence"], extractor="rule", provider="site", lineage="validated_first_party_site"):
                    n += 1
        if d.llm and first_party:
            for p in pages[:3]:
                for c in extract_llm(d.llm, p.text):
                    if self.ev(b, source_name=f"site:{dom}", source_url=p.url, source_type="first_party_site", claim_type=c["claim_type"],
                               claim_value=c["value"], quote=c["quote"], polarity=c["polarity"], confidence=c["confidence"],
                               extractor=f"llm:{d.llm.name}", provider="site", lineage="validated_first_party_site"):
                        n += 1
        self.log("research", f"{b['name']}: read {len(pages)} page(s) from {dom}, {n} evidence rows", "info", b["id"])

    # ---------- 3. verify ----------
    def run_businesses(self):
        return [dict(r) for r in self.db.q("""SELECT b.* FROM businesses b JOIN run_businesses rb ON rb.business_id=b.id
                    WHERE rb.run_id=? AND rb.researched=1 ORDER BY b.id""", (self.run_id,))]

    def stage_verify(self):
        counts = {}
        for b in self.run_businesses():
            a = verify.assess(valid_evidence_for(self.db, b["id"]))
            self.db.x("""INSERT INTO scores(business_id,run_id,state,p_live,p_closed,detail_json,computed_at) VALUES(?,?,?,?,?,?,?)
                         ON CONFLICT(business_id,run_id) DO UPDATE SET state=excluded.state,p_live=excluded.p_live,
                         p_closed=excluded.p_closed,detail_json=excluded.detail_json,computed_at=excluded.computed_at""",
                      (b["id"], self.run_id, a["state"], a["p_live"], a["p_closed"], json.dumps({"assessment": a}), now()))
            counts[a["state"]] = counts.get(a["state"], 0) + 1
        self.log("verify", "Verification states: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))

    # ---------- 4. contacts ----------
    def stage_contacts(self):
        n_named = n_chan = 0
        for b in self.run_businesses():
            cs = contacts_mod.build_contacts(self.db, self.run_id, b["id"], valid_evidence_for(self.db, b["id"]))
            n_named += any(c["channel"] == "person" for c in cs); n_chan += any(c["channel"] not in ("person", "none") for c in cs)
        self.log("contacts", f"Contacts: {n_named} businesses with a named decision-maker, {n_chan} with a usable channel")

    # ---------- 5. qualify + tags + rank ----------
    def stage_qualify(self):
        comp_summary = resolve_companies(self.db, self.run_id)
        self.log("qualify", f"Company resolution: {comp_summary['unique_companies']} unique companies "
                 f"({comp_summary['merged_duplicates']} duplicate branches merged, {comp_summary['review_duplicates']} held for review)")
        res_map = {
            r["business_id"]: dict(r)
            for r in self.db.q("SELECT * FROM company_resolutions WHERE run_id=?", (self.run_id,))
        }
        rows = []
        for b in self.run_businesses():
            ev = valid_evidence_for(self.db, b["id"])
            a = verify.assess(ev)
            f = collect(ev)
            cs = [dict(r) for r in self.db.q("SELECT * FROM contacts WHERE business_id=? AND run_id=?", (b["id"], self.run_id))]
            sc = {"suitability": scoring.suitability(f, self.cfg), "feasibility": scoring.feasibility(f, self.cfg, b),
                  "contact": scoring.contact_accessibility(cs), "confidence": scoring.confidence(a, f)}
            tot = scoring.total(sc, self.weights)
            valid_chans = [
                c for c in cs
                if c["channel"] not in ("person", "none")
                and c.get("attribution_type") != "directory"
                and c.get("status") != "unverified_directory"
            ]
            has_ch = bool(valid_chans)
            res = res_map.get(b["id"], {"company_id": b["id"], "canonical_business_id": b["id"], "status": "canonical", "independent_branch": 0, "reason": "unique_company"})
            has_work_ev = bool(f.get("verified_tasks") or f.get("bays") or f.get("workforce") or f.get("categories"))

            reasons: list[str] = []
            if res["status"] == "duplicate_branch" and not res.get("independent_branch"):
                reasons.append(f"duplicate_company:{res['reason']} (canonical {res['canonical_business_id']})")
            elif res["status"] == "needs_duplicate_review":
                reasons.append(f"unresolved_duplicate_review:{res['reason']}")
            if f["chain"]:
                reasons.append(f"oem_or_chain:{f['chain']['value']}")
            if a["state"] != "verified_active":
                reasons.append(f"not_verified_active:{a['state']} ({a['reason']})")
            if not a["fresh_activity"]:
                reasons.append("missing_fresh_activity")
            if not has_ch:
                reasons.append("no_validated_contact_channel")
            if not has_work_ev:
                reasons.append("no_credible_operational_work_evidence")
            if a["contradiction"]:
                reasons.append("contradictory_evidence")

            qualified = len(reasons) == 0
            qual_reason = "qualified" if qualified else "; ".join(reasons)
            pr = scoring.priority(tot, a["state"], has_ch)
            tg = tags_mod.make_tags(b, f, a, sc, cs)
            rows.append((b, a, sc, tot, pr, tg, qualified, qual_reason, res))

        rows.sort(key=lambda r: (-int(r[6]), -r[3], r[0]["id"]))
        rank = 0
        tgt = self.rec["target"]
        for b, a, sc, tot, pr, tg, qualified, qual_reason, res in rows:
            if qualified and rank < tgt:
                rank += 1
                row_rank = rank
            elif qualified:
                row_rank = None
                qualified = False
                qual_reason = f"exceeds_run_target ({tgt})"
            else:
                row_rank = None
            dup_of = res["canonical_business_id"] if res["canonical_business_id"] != b["id"] else None
            detail = dict(assessment=a, scores=sc, weights=self.weights, weights_status="initial assumptions; uncalibrated",
                          eligible=qualified, qualified=qualified, qualification_reason=qual_reason,
                          company_id=res["company_id"], resolution_status=res["status"], duplicate_of=dup_of,
                          excluded_reason=None if qualified else qual_reason)
            with self.db.tx():
                self.db.x("""INSERT INTO scores(business_id,run_id,suitability,confidence,contact,feasibility,total,rank,priority,
                             state,p_live,p_closed,detail_json,computed_at,company_id,qualified,qualification_reason,duplicate_of)
                             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                             ON CONFLICT(business_id,run_id) DO UPDATE SET suitability=excluded.suitability,
                             confidence=excluded.confidence,contact=excluded.contact,feasibility=excluded.feasibility,
                             total=excluded.total,rank=excluded.rank,priority=excluded.priority,state=excluded.state,
                             p_live=excluded.p_live,p_closed=excluded.p_closed,detail_json=excluded.detail_json,
                             computed_at=excluded.computed_at,company_id=excluded.company_id,qualified=excluded.qualified,
                             qualification_reason=excluded.qualification_reason,duplicate_of=excluded.duplicate_of""",
                          (b["id"], self.run_id, sc["suitability"]["score"], sc["confidence"]["score"], sc["contact"]["score"],
                           sc["feasibility"]["score"], tot, row_rank, pr, a["state"], a["p_live"], a["p_closed"],
                           json.dumps(detail), now(), res["company_id"], int(qualified), qual_reason, dup_of))
                self.db.x("DELETE FROM tags WHERE business_id=? AND run_id=?", (b["id"], self.run_id))
                for t in tg:
                    self.db.x("INSERT INTO tags(business_id,run_id,label,kind,rule_id,evidence_ids,detail) VALUES(?,?,?,?,?,?,?)",
                              (b["id"], self.run_id, t["label"], t["kind"], t["rule_id"], json.dumps(t["evidence_ids"]), t["detail"]))
        n_el = sum(1 for r in rows if r[6])
        n_selected = min(n_el, tgt)
        self.log("qualify", f"Qualified & ranked {n_selected} unique company prospects of {len(rows)} researched (target {tgt})")
        if n_selected < tgt:
            self.log("qualify", f"SHORTFALL: only {n_selected} qualified prospects met all verification gates for target {tgt}. "
                     f"Not padding the list.", "warn")

    # ---------- 6. outreach drafts ----------
    def stage_outreach(self):
        from .outreach import draft_for_business
        tops = self.db.q("SELECT business_id FROM scores WHERE run_id=? AND COALESCE(qualified,0)=1 AND rank IS NOT NULL AND rank<=? ORDER BY rank",
                         (self.run_id, self.rec["target"]))
        n = 0
        for r in tops:
            self.check()
            n += draft_for_business(self.db, self.deps.settings, self.deps.llm, self.run_id, r["business_id"], self.cfg)
        self.log("outreach", f"Drafted outreach for {len(tops)} qualified businesses ({n} new messages). Nothing is sent without approval.")

def observed_date():
    return now()[:10]
