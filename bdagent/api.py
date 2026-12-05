"""FastAPI backend + static dashboard. Every number shown in the UI is computed from the database."""
from __future__ import annotations
import json, threading
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from . import audit as audit_mod, export as export_mod, followup, sender, sheets
from .config import Settings, load_industries, QUOTAS
from .db import Database, now, new_id, rows
from .evidence import add_evidence, evidence_for
from .explain import why_above
from .pipeline import CANCEL, DEMO_STAGES, DEMO_STAGE_DEPS, Deps, Pipeline, STAGES

settings = Settings()
db = Database(settings.db_path)
INDUSTRIES = load_industries()
app = FastAPI(title="Human Archive BD Agent")
mailer = sender.get_mailer(settings)
_threads: dict[str, threading.Thread] = {}

# interrupted runs (process died mid-run) are marked so the user can resume them
db.x("UPDATE runs SET status='interrupted' WHERE status='running'")

VALID_ENVS = {"assessment", "demo"}
DEMO_CITIES = {"Delhi", "Delhi NCR"}
ASSESSMENT_CITIES = {"Hyderabad"}


def _norm_env(env: str | None) -> str | None:
    if not env:
        return None
    if env not in VALID_ENVS:
        raise HTTPException(400, f"unknown environment '{env}'")
    return env


def _run_env_of(r) -> str:
    return (r["environment"] if "environment" in r.keys() and r["environment"] else "assessment")


def _assert_run_env(rid: str, env: str | None = None):
    r = db.one("SELECT * FROM runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404, "run not found")
    e = _norm_env(env)
    if e:
        actual = _run_env_of(r)
        if actual != e:
            raise HTTPException(404, f"run {rid} belongs to {actual}, not {e}")
        allowed = DEMO_CITIES if e == "demo" else ASSESSMENT_CITIES
        if r["city"] not in allowed:
            raise HTTPException(404, f"run {rid} city {r['city']} is outside {e}")
    return r


def _env_run_filter(env: str | None) -> tuple[str, tuple]:
    e = _norm_env(env)
    if e == "demo":
        return "COALESCE(environment,'assessment')='demo' AND city IN ('Delhi','Delhi NCR')", ()
    if e == "assessment":
        return "COALESCE(environment,'assessment')='assessment' AND city='Hyderabad'", ()
    return "1=1", ()


class RunIn(BaseModel):
    industry_key: str = "car_garage"
    city: str
    locality: str | None = None
    target: int = 50
    research_cap: int | None = None
    weights: dict | None = None
    environment: str = "assessment"
    auto_run: bool = True


def _make_pipeline(run_id: str) -> Pipeline:
    ind = INDUSTRIES[json.loads(db.one("SELECT params_json p FROM runs WHERE id=?", (run_id,))["p"])["industry_key"]]
    return Pipeline(db, run_id, Deps.default(settings, ind), INDUSTRIES)

def _start(run_id: str):
    if run_id in _threads and _threads[run_id].is_alive():
        raise HTTPException(409, "run already active")
    ind = INDUSTRIES[json.loads(db.one("SELECT params_json p FROM runs WHERE id=?", (run_id,))["p"])["industry_key"]]
    p = Pipeline(db, run_id, Deps.default(settings, ind), INDUSTRIES)
    t = threading.Thread(target=p.run, daemon=True, name=f"run-{run_id}")
    _threads[run_id] = t; t.start()

@app.get("/api/config")
def config():
    return dict(industries={k: dict(industry=v["industry"], sub_industry=v["sub_industry"], cities=list(v["cities"]))
                            for k, v in INDUSTRIES.items()},
                providers=settings.providers_status(), weights=settings.weights, test_recipients=settings.test_recipients,
                followup_days=settings.followup_days, mailer=mailer.kind, quotas=QUOTAS,
                usage={r["provider"]: r["u"] for r in db.q("SELECT provider, SUM(units) u FROM provider_usage WHERE ok=1 GROUP BY provider")},
                sheets_configured=settings.sheets_configured(),
                sheets_ready=settings.sheets_ready(),
                sheets_auth_mode=settings.sheets_auth_mode(),
                sheets_spreadsheet_id=settings.sheets_spreadsheet_id or None,
                sender_name=settings.sender_name, sender_role=settings.sender_role,
                weights_status="initial assumptions; uncalibrated until outcomes are labelled")

@app.post("/api/runs")
def create_run(body: RunIn):
    env = _norm_env(body.environment) or "assessment"
    ind = INDUSTRIES.get(body.industry_key)
    if not ind: raise HTTPException(400, "unknown industry")
    if body.city not in ind["cities"]: raise HTTPException(400, f"city must be one of {list(ind['cities'])}")
    if env == "demo" and body.city not in DEMO_CITIES:
        raise HTTPException(400, "Demo environment strictly uses Delhi; Hyderabad assessment data cannot be modified.")
    if env == "assessment" and body.city in DEMO_CITIES:
        raise HTTPException(400, "Delhi runs must use the demo environment.")
    rid = new_id("run")
    init_status = "queued" if body.auto_run else "ready"
    db.x("INSERT INTO runs(id,industry,sub_industry,city,locality,target,params_json,status,created_at,updated_at,environment) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
         (rid, ind["industry"], ind["sub_industry"], body.city, body.locality, body.target,
          json.dumps(body.model_dump()), init_status, now(), now(), env))
    db.audit("human", "run_created", rid, detail=body.model_dump())
    if body.auto_run:
        _start(rid)
    return {"id": rid, "environment": env, "status": init_status}


class DemoStartIn(BaseModel):
    locality: str | None = "South Delhi"
    target: int = 12
    industry_key: str = "car_garage"
    auto_run: bool = False


@app.post("/api/demo/start")
def start_demo_run(body: DemoStartIn = DemoStartIn()):
    """Create a fresh Delhi demo run strictly isolated from Hyderabad assessment data (step-by-step by default)."""
    return create_run(RunIn(
        industry_key=body.industry_key,
        city="Delhi",
        locality=(body.locality or "").strip() or None,
        target=max(1, min(body.target, 30)),
        research_cap=max(body.target * 2, 20),
        environment="demo",
        auto_run=body.auto_run,
    ))


@app.post("/api/runs/{rid}/stages/{stage}")
def run_stage(rid: str, stage: str, env: str | None = None, sync: bool = False):
    """Run one workflow stage with strict dependency checking and concurrency locking."""
    _assert_run_env(rid, env)
    if rid in _threads and _threads[rid].is_alive():
        raise HTTPException(409, "Another pipeline stage is already running for this run.")
    p = _make_pipeline(rid)
    try:
        p.check_stage_deps(stage)
    except ValueError as e:
        raise HTTPException(400, str(e))
    db.audit("human", "stage_triggered", rid, detail={"stage": stage, "env": env})
    if sync:
        p.run_single_stage(stage)
        return {"ok": True, "stage": stage, "status": db.one("SELECT status FROM runs WHERE id=?", (rid,))["status"]}
    t = threading.Thread(target=p.run_single_stage, args=(stage,), daemon=True, name=f"stage-{rid}-{stage}")
    _threads[rid] = t
    t.start()
    return {"ok": True, "stage": stage, "status": "running"}


@app.post("/api/demo/reset")
def reset_demo():
    """Safely clear Delhi demo runs and demo-only records without ever touching Hyderabad or append-only evidence."""
    demo_runs = [dict(r) for r in db.q("SELECT id, city, COALESCE(environment,'assessment') env FROM runs WHERE COALESCE(environment,'assessment')='demo'")]
    for r in demo_runs:
        if r["id"] in _threads and _threads[r["id"]].is_alive():
            raise HTTPException(409, f"Demo run {r['id']} is still running; cancel it before resetting.")
        if r["env"] != "demo" or r["city"] not in DEMO_CITIES or r["city"] == "Hyderabad":
            raise HTTPException(400, "Refused: demo reset safety check failed.")
    demo_rids = [r["id"] for r in demo_runs]
    if demo_rids:
        ph = ",".join("?" * len(demo_rids))
        with db.tx():
            for tbl in ("run_tasks", "run_stages", "events", "provider_health", "provider_usage",
                        "company_resolutions", "tags", "contacts", "followup_jobs", "messages", "outreach",
                        "scores", "website_candidates", "source_records", "run_businesses"):
                db.x(f"DELETE FROM {tbl} WHERE run_id IN ({ph})", demo_rids)
            db.x(f"DELETE FROM runs WHERE id IN ({ph}) AND COALESCE(environment,'assessment')='demo' AND city!='Hyderabad'", demo_rids)
            db.x(
                """DELETE FROM businesses WHERE COALESCE(environment,'assessment')='demo'
                   AND city IN ('Delhi','Delhi NCR')
                   AND id NOT IN (SELECT business_id FROM run_businesses)"""
            )
    db.audit("human", "demo_reset", detail={"cleared_runs": demo_rids})
    return {"ok": True, "cleared_runs": len(demo_rids)}


@app.get("/api/environments")
def environments():
    """Return environment summary cards and default run IDs for DEMO (Delhi) and ASSESSMENT (Hyderabad)."""
    def _env_meta(e: str):
        rs = runs(env=e)
        preferred = next((r for r in rs if (r.get("qualified") or 0) > 0), None) or (rs[0] if rs else None)
        return {
            "environment": e,
            "label": "DEMO · DELHI" if e == "demo" else "ASSESSMENT · HYDERABAD",
            "location": "Delhi" if e == "demo" else "Hyderabad",
            "run_count": len(rs),
            "default_run_id": preferred["id"] if preferred else None,
            "qualified_total": sum((r.get("qualified") or 0) for r in rs[:1]) if preferred is None else (preferred.get("qualified") or 0),
        }
    return {"demo": _env_meta("demo"), "assessment": _env_meta("assessment")}

@app.post("/api/runs/{rid}/resume")
def resume(rid: str):
    if not db.one("SELECT 1 FROM runs WHERE id=?", (rid,)): raise HTTPException(404)
    _start(rid); return {"ok": True}

@app.post("/api/runs/{rid}/cancel")
def cancel(rid: str):
    CANCEL.setdefault(rid, threading.Event()).set(); return {"ok": True}

@app.get("/api/runs")
def runs(env: str | None = None):
    where_sql, args = _env_run_filter(env)
    out = []
    for r in db.q(f"SELECT * FROM runs WHERE {where_sql} ORDER BY created_at DESC LIMIT 50", args):
        d = dict(r)
        d["environment"] = _run_env_of(r)
        d["discovered"] = db.one("SELECT COUNT(*) c FROM run_businesses WHERE run_id=?", (r["id"],))["c"]
        d["researched"] = db.one("SELECT COUNT(*) c FROM run_businesses WHERE run_id=? AND researched=1", (r["id"],))["c"]
        d["qualified"] = db.one("SELECT COUNT(*) c FROM scores WHERE run_id=? AND rank IS NOT NULL AND COALESCE(qualified,0)=1", (r["id"],))["c"]
        d["verified_active"] = db.one("SELECT COUNT(*) c FROM scores WHERE run_id=? AND state='verified_active'", (r["id"],))["c"]
        d["degraded"] = bool(d.get("degraded"))
        d["active"] = bool(r["id"] in _threads and _threads[r["id"]].is_alive())
        out.append(d)
    return out

@app.get("/api/overview")
def overview(run_id: str | None = None, env: str | None = None):
    e = _norm_env(env)
    if run_id:
        _assert_run_env(run_id, e)
    if run_id:
        discovered = db.one("SELECT COUNT(*) c FROM run_businesses WHERE run_id=?", (run_id,))["c"]
        researched = db.one("SELECT COUNT(*) c FROM run_businesses WHERE run_id=? AND researched=1", (run_id,))["c"]
        assessed = db.one("SELECT COUNT(*) c FROM scores WHERE run_id=?", (run_id,))["c"]
        verified_active = db.one("SELECT COUNT(*) c FROM scores WHERE run_id=? AND state='verified_active'", (run_id,))["c"]
        likely_active = db.one("SELECT COUNT(*) c FROM scores WHERE run_id=? AND state='likely_active'", (run_id,))["c"]
        high_priority = db.one("SELECT COUNT(*) c FROM scores WHERE run_id=? AND priority='High' AND COALESCE(qualified,0)=1", (run_id,))["c"]
        decision_makers = db.one("SELECT COUNT(DISTINCT business_id) c FROM contacts WHERE run_id=? AND channel='person' AND status='verified'", (run_id,))["c"]
        qualified = db.one("SELECT COUNT(*) c FROM scores WHERE run_id=? AND rank IS NOT NULL AND COALESCE(qualified,0)=1", (run_id,))["c"]
        unique_companies = db.one("SELECT COUNT(DISTINCT company_id) c FROM company_resolutions WHERE run_id=?", (run_id,))["c"] or discovered
        fresh_activity = db.one("SELECT COUNT(DISTINCT e.business_id) c FROM evidence e JOIN run_businesses rb ON rb.business_id=e.business_id WHERE rb.run_id=? AND e.claim_type='recent_activity' AND e.polarity='positive'", (run_id,))["c"]
        outreach_ready = db.one("SELECT COUNT(DISTINCT business_id) c FROM messages WHERE run_id=? AND status IN ('drafted','approved')", (run_id,))["c"]
        state_counts = {r["state"]: r["n"] for r in db.q("SELECT state, COUNT(*) n FROM scores WHERE run_id=? GROUP BY state", (run_id,))}
        top_sql = """SELECT s.*, b.name, b.city, b.area, b.website, b.phone_norm FROM scores s
                     JOIN businesses b ON b.id=s.business_id
                     WHERE s.run_id=? AND s.rank IS NOT NULL AND COALESCE(s.qualified,0)=1 ORDER BY s.rank LIMIT 8"""
        top_args = (run_id,)
        failed_tasks = db.one("SELECT COUNT(*) c FROM run_tasks WHERE run_id=? AND status='failed'", (run_id,))["c"]
        degraded_runs = db.one("SELECT COALESCE(degraded,0) c FROM runs WHERE id=?", (run_id,))["c"]
        interrupted_runs = db.one("SELECT COUNT(*) c FROM runs WHERE id=? AND status IN ('interrupted','failed')", (run_id,))["c"]
    elif e:
        # Strictly scoped aggregate across runs in this environment only
        where_sql, wargs = _env_run_filter(e)
        run_ids_sub = f"SELECT id FROM runs WHERE {where_sql}"
        discovered = db.one(f"SELECT COUNT(DISTINCT rb.business_id) c FROM run_businesses rb WHERE rb.run_id IN ({run_ids_sub})", wargs)["c"]
        researched = db.one(f"SELECT COUNT(DISTINCT rb.business_id) c FROM run_businesses rb WHERE rb.run_id IN ({run_ids_sub}) AND rb.researched=1", wargs)["c"]
        latest_cte = f"""WITH latest_scores AS (
            SELECT s.*, ROW_NUMBER() OVER (PARTITION BY s.business_id ORDER BY s.computed_at DESC, s.rowid DESC) rn
            FROM scores s WHERE s.run_id IN ({run_ids_sub})
        )"""
        agg = db.one(latest_cte + """ SELECT
            COUNT(*) assessed,
            COALESCE(SUM(CASE WHEN state='verified_active' THEN 1 ELSE 0 END), 0) verified_active,
            COALESCE(SUM(CASE WHEN state='likely_active' THEN 1 ELSE 0 END), 0) likely_active,
            COALESCE(SUM(CASE WHEN priority='High' AND COALESCE(qualified,0)=1 THEN 1 ELSE 0 END), 0) high_priority,
            COALESCE(SUM(CASE WHEN rank IS NOT NULL AND COALESCE(qualified,0)=1 THEN 1 ELSE 0 END), 0) qualified
            FROM latest_scores WHERE rn=1""", wargs)
        assessed = agg["assessed"]
        verified_active = agg["verified_active"]
        likely_active = agg["likely_active"]
        high_priority = agg["high_priority"]
        qualified = agg["qualified"]
        unique_companies = db.one(f"""SELECT COUNT(DISTINCT COALESCE(b.company_id, b.id)) c FROM businesses b
                                      JOIN run_businesses rb ON rb.business_id=b.id
                                      WHERE rb.run_id IN ({run_ids_sub})""", wargs)["c"]
        fresh_activity = db.one(f"""SELECT COUNT(DISTINCT e.business_id) c FROM evidence e
                                    JOIN run_businesses rb ON rb.business_id=e.business_id
                                    WHERE rb.run_id IN ({run_ids_sub}) AND e.claim_type='recent_activity' AND e.polarity='positive'""", wargs)["c"]
        decision_makers = db.one(f"SELECT COUNT(DISTINCT business_id) c FROM contacts WHERE run_id IN ({run_ids_sub}) AND channel='person' AND status='verified'", wargs)["c"]
        outreach_ready = db.one(f"SELECT COUNT(DISTINCT business_id) c FROM messages WHERE run_id IN ({run_ids_sub}) AND status IN ('drafted','approved')", wargs)["c"]
        state_counts = {r["state"]: r["n"] for r in db.q(latest_cte + " SELECT state, COUNT(*) n FROM latest_scores WHERE rn=1 GROUP BY state", wargs)}
        top_sql = latest_cte + """ SELECT s.*, b.name, b.city, b.area, b.website, b.phone_norm FROM latest_scores s
                     JOIN businesses b ON b.id=s.business_id
                     WHERE s.rn=1 AND s.rank IS NOT NULL AND COALESCE(s.qualified,0)=1 ORDER BY s.total DESC, s.rank LIMIT 8"""
        top_args = wargs
        failed_tasks = db.one(f"SELECT COUNT(*) c FROM run_tasks WHERE run_id IN ({run_ids_sub}) AND status='failed'", wargs)["c"]
        degraded_runs = db.one(f"SELECT COUNT(*) c FROM runs WHERE ({where_sql}) AND COALESCE(degraded,0)=1", wargs)["c"]
        interrupted_runs = db.one(f"SELECT COUNT(*) c FROM runs WHERE ({where_sql}) AND status IN ('interrupted','failed')", wargs)["c"]
    else:
        discovered = db.one("SELECT COUNT(*) c FROM businesses")["c"]
        researched = db.one("SELECT COUNT(DISTINCT business_id) c FROM run_businesses WHERE researched=1")["c"]
        latest_cte = """WITH latest_scores AS (
            SELECT s.*, ROW_NUMBER() OVER (PARTITION BY s.business_id ORDER BY s.computed_at DESC, s.rowid DESC) rn
            FROM scores s
        )"""
        agg = db.one(latest_cte + """ SELECT
            COUNT(*) assessed,
            COALESCE(SUM(CASE WHEN state='verified_active' THEN 1 ELSE 0 END), 0) verified_active,
            COALESCE(SUM(CASE WHEN state='likely_active' THEN 1 ELSE 0 END), 0) likely_active,
            COALESCE(SUM(CASE WHEN priority='High' AND COALESCE(qualified,0)=1 THEN 1 ELSE 0 END), 0) high_priority,
            COALESCE(SUM(CASE WHEN rank IS NOT NULL AND COALESCE(qualified,0)=1 THEN 1 ELSE 0 END), 0) qualified
            FROM latest_scores WHERE rn=1""")
        assessed = agg["assessed"]
        verified_active = agg["verified_active"]
        likely_active = agg["likely_active"]
        high_priority = agg["high_priority"]
        qualified = agg["qualified"]
        unique_companies = db.one("SELECT COUNT(DISTINCT COALESCE(company_id, id)) c FROM businesses")["c"]
        fresh_activity = db.one("SELECT COUNT(DISTINCT business_id) c FROM evidence WHERE claim_type='recent_activity' AND polarity='positive'")["c"]
        decision_makers = db.one("SELECT COUNT(DISTINCT business_id) c FROM contacts WHERE channel='person' AND status='verified'")["c"]
        outreach_ready = db.one("SELECT COUNT(DISTINCT business_id) c FROM messages WHERE status IN ('drafted','approved')")["c"]
        state_counts = {r["state"]: r["n"] for r in db.q(latest_cte + " SELECT state, COUNT(*) n FROM latest_scores WHERE rn=1 GROUP BY state")}
        top_sql = latest_cte + """ SELECT s.*, b.name, b.city, b.area, b.website, b.phone_norm FROM latest_scores s
                     JOIN businesses b ON b.id=s.business_id
                     WHERE s.rn=1 AND s.rank IS NOT NULL AND COALESCE(s.qualified,0)=1 ORDER BY s.total DESC, s.rank LIMIT 8"""
        top_args = ()
        failed_tasks = db.one("SELECT COUNT(*) c FROM run_tasks WHERE status='failed'")["c"]
        degraded_runs = db.one("SELECT COUNT(*) c FROM runs WHERE COALESCE(degraded,0)=1")["c"]
        interrupted_runs = db.one("SELECT COUNT(*) c FROM runs WHERE status IN ('interrupted','failed')")["c"]
    top = []
    for s in db.q(top_sql, top_args):
        d = dict(s); d.pop("detail_json", None); d.pop("rn", None)
        d["tags"] = rows(db.q("SELECT label,kind,rule_id FROM tags WHERE business_id=? AND run_id=? LIMIT 4", (s["business_id"], s["run_id"])))
        top.append(d)
    return dict(
        environment=e or "all",
        scope=run_id or "all",
        kpis=dict(discovered=discovered, unique_companies=unique_companies, assessed=assessed,
                  verified_active=verified_active, likely_active=likely_active, fresh_activity=fresh_activity,
                  high_priority=high_priority, decision_makers=decision_makers, outreach_ready=outreach_ready,
                  qualified=qualified),
        pipeline=dict(discovered=discovered, researched=researched, assessed=assessed, qualified=qualified, ranked=qualified),
        states=state_counts,
        attention=dict(needs_review=state_counts.get("needs_review", 0), interrupted_runs=interrupted_runs,
                       failed_tasks=failed_tasks, degraded_runs=degraded_runs,
                       google_places_configured=bool(settings.google_key)),
        recent_runs=runs(env=e)[:8],
        top_opportunities=top,
    )

def counters(rid):
    c = lambda sql, *a: db.one(sql, (rid, *a))[0]
    run_row = db.one("SELECT degraded, degraded_reason FROM runs WHERE id=?", (rid,))
    rec = db.one("SELECT COUNT(*) FROM source_records WHERE business_id IN (SELECT business_id FROM run_businesses WHERE run_id=?)", (rid,))[0]
    uniq_biz = c("SELECT COUNT(*) FROM run_businesses WHERE run_id=?")
    res_rows = rows(db.q("SELECT * FROM company_resolutions WHERE run_id=?", (rid,)))
    unique_companies = len({r["company_id"] for r in res_rows}) if res_rows else uniq_biz
    dup_merged = sum(1 for r in res_rows if r["status"] == "duplicate_branch")
    dup_held = sum(1 for r in res_rows if r["status"] == "needs_duplicate_review")
    st = {r["state"]: r["n"] for r in db.q("SELECT state, COUNT(*) n FROM scores WHERE run_id=? GROUP BY state", (rid,))}
    qualified = c("SELECT COUNT(*) FROM scores WHERE run_id=? AND rank IS NOT NULL AND COALESCE(qualified,0)=1")
    validated_sites = db.one(
        """SELECT COUNT(*) FROM businesses b JOIN run_businesses rb ON rb.business_id=b.id
           WHERE rb.run_id=? AND b.website_status='validated'""", (rid,))[0]
    rejected_sites = c("SELECT COUNT(*) FROM website_candidates WHERE run_id=? AND status='rejected'")
    fresh_activity_cnt = db.one(
        """SELECT COUNT(DISTINCT e.business_id) FROM evidence e
           JOIN run_businesses rb ON rb.business_id=e.business_id
           WHERE rb.run_id=? AND e.claim_type='recent_activity' AND e.polarity='positive'""", (rid,))[0]
    ver_contacts = c("SELECT COUNT(DISTINCT business_id) FROM contacts WHERE run_id=? AND channel NOT IN ('person','none') AND channel_verified=1")
    inf_contacts = c("SELECT COUNT(DISTINCT business_id) FROM contacts WHERE run_id=? AND channel NOT IN ('person','none') AND channel_verified=0 AND COALESCE(status,'')!='unverified_directory'")
    prov_health = rows(db.q("SELECT * FROM provider_health WHERE run_id=?", (rid,)))
    prov_failures = sum(p["failed_calls"] for p in prov_health) + c("SELECT COUNT(*) FROM run_tasks WHERE run_id=? AND status='failed'")
    held = st.get("needs_review", 0) + st.get("likely_active", 0)
    rejected = st.get("rejected", 0) + st.get("likely_closed", 0)
    return dict(source_records=rec, businesses_discovered=uniq_biz, unique_companies=unique_companies,
                duplicates_merged=dup_merged, duplicates_held=dup_held,
                duplicates_merged_or_held=dup_merged + dup_held,
                duplicates_removed=max(0, rec - uniq_biz) + dup_merged,
                possible_duplicates_for_review=db.one("SELECT COUNT(*) FROM dup_candidates WHERE a IN (SELECT business_id FROM run_businesses WHERE run_id=?)", (rid,))[0],
                researched=c("SELECT COUNT(*) FROM run_businesses WHERE run_id=? AND researched=1"),
                enriched=c("SELECT COUNT(*) FROM run_businesses WHERE run_id=? AND researched=1"),
                validated_websites=validated_sites,
                rejected_website_candidates=rejected_sites,
                fresh_activity_count=fresh_activity_cnt,
                evidence_collected=c("SELECT COUNT(*) FROM evidence WHERE run_id=?"),
                verified=c("SELECT COUNT(*) FROM scores WHERE run_id=?"),
                contacts_identified=c("SELECT COUNT(DISTINCT business_id) FROM contacts WHERE run_id=? AND channel='person'"),
                verified_contacts=ver_contacts,
                inferred_contacts=inf_contacts,
                with_usable_channel=c("SELECT COUNT(DISTINCT business_id) FROM contacts WHERE run_id=? AND channel NOT IN ('person','none') AND COALESCE(status,'')!='unverified_directory'"),
                qualified=qualified,
                final_selected=qualified,
                held_for_review=held,
                rejected=rejected, states=st,
                provider_health=prov_health,
                provider_failures=prov_failures,
                degraded=bool(run_row["degraded"]) if run_row else False,
                degraded_reason=run_row["degraded_reason"] if run_row else None,
                failures=c("SELECT COUNT(*) FROM run_tasks WHERE run_id=? AND status='failed'"),
                drafted=c("SELECT COUNT(*) FROM messages WHERE run_id=?"))

@app.get("/api/runs/{rid}")
def run_status(rid: str, after: int = 0, env: str | None = None):
    r = _assert_run_env(rid, env)
    ev = rows(db.q("SELECT id,ts,stage,level,message,business_id FROM events WHERE run_id=? AND id>? ORDER BY id LIMIT 300", (rid, after)))
    st_map = {s["stage"]: dict(s) for s in db.q("SELECT * FROM run_stages WHERE run_id=?", (rid,))}
    if st_map.get("research", {}).get("status") == "done":
        st_map.setdefault("verify_websites", {"stage": "verify_websites", "status": "done"})
        st_map.setdefault("collect_evidence", {"stage": "collect_evidence", "status": "done"})
    wc = rows(db.q("""SELECT wc.*, b.name business_name
                      FROM website_candidates wc JOIN businesses b ON b.id=wc.business_id
                      WHERE wc.business_id IN (SELECT business_id FROM run_businesses WHERE run_id=?)
                      ORDER BY wc.id DESC LIMIT 60""", (rid,)))
    ev_rows = rows(db.q("""SELECT e.id, e.business_id, b.name business_name, e.source_name, e.source_url, e.source_type,
                                  e.claim_type, e.claim_value, e.quote, e.published_at, e.observed_at,
                                  e.independence_group, e.polarity, e.confidence, e.lineage
                           FROM evidence e JOIN businesses b ON b.id=e.business_id
                           WHERE e.business_id IN (SELECT business_id FROM run_businesses WHERE run_id=?)
                           ORDER BY e.observed_at DESC, e.id DESC LIMIT 50""", (rid,)))
    usage_rows = rows(db.q("""SELECT provider, op, ok, COUNT(*) calls, SUM(units) units, MAX(error) error
                              FROM provider_usage WHERE run_id=? GROUP BY provider, op, ok ORDER BY provider, op""", (rid,)))
    return dict(run=dict(r), stages=st_map,
                stage_order=STAGES, demo_stages=DEMO_STAGES, stage_deps=DEMO_STAGE_DEPS,
                counters=counters(rid), events=ev, website_candidates=wc, evidence_rows=ev_rows,
                provider_usage=usage_rows,
                failed_tasks=rows(db.q("SELECT task_key,error,stage FROM run_tasks WHERE run_id=? AND status='failed' LIMIT 50", (rid,))),
                active=bool(rid in _threads and _threads[rid].is_alive()))

@app.get("/api/runs/{rid}/businesses")
def businesses(rid: str, env: str | None = None):
    _assert_run_env(rid, env)
    out = []
    for r in db.q("""SELECT rb.business_id, rb.run_id, rb.researched, b.name, b.city, b.area, b.website, b.website_status,
                            b.website_rejection_reason, b.phone_norm, b.address, b.industry, b.sub_industry, b.human_checked,
                            COALESCE(s.company_id, b.company_id) company_id, s.suitability, s.confidence, s.contact,
                            s.feasibility, s.total, s.rank, s.priority, s.state, s.p_live, s.p_closed,
                            s.qualified, s.qualification_reason, s.duplicate_of, s.detail_json,
                            cr.status resolution_status, cr.reason resolution_reason
                     FROM run_businesses rb
                     JOIN businesses b ON b.id=rb.business_id
                     LEFT JOIN scores s ON s.business_id=rb.business_id AND s.run_id=rb.run_id
                     LEFT JOIN company_resolutions cr ON cr.business_id=rb.business_id AND cr.run_id=rb.run_id
                     WHERE rb.run_id=?
                     ORDER BY (s.rank IS NULL), s.rank, (s.total IS NULL), s.total DESC, rb.researched DESC, b.name""", (rid,)):
        d = dict(r)
        det = json.loads(d.pop("detail_json", None) or "{}")
        ass = det.get("assessment") or {}
        d["independent_groups"] = ass.get("pos_groups", [])
        d["n_independent"] = ass.get("n_independent", 0)
        d["has_fresh_activity"] = bool(ass.get("fresh_activity"))
        if d.get("resolution_status") == "duplicate_branch":
            d["pipeline_stage"] = "duplicate_merged"
        elif d.get("qualified"):
            d["pipeline_stage"] = "qualified"
        elif d.get("state") in ("rejected", "likely_closed"):
            d["pipeline_stage"] = "rejected"
        elif d.get("state"):
            d["pipeline_stage"] = "needs_review"
        elif d["researched"]:
            d["pipeline_stage"] = "under_research"
        else:
            d["pipeline_stage"] = "discovered"
        if not d.get("state"):
            d["state"] = "under_research" if d["researched"] else "discovered"
        d["tags"] = rows(db.q("SELECT label,kind,rule_id FROM tags WHERE business_id=? AND run_id=?", (r["business_id"], rid)))
        d["state_out"] = (db.one("SELECT state FROM outreach WHERE business_id=? AND run_id=?", (r["business_id"], rid)) or {"state": None})["state"]
        cs = rows(db.q("SELECT name,designation,channel,value,status,channel_verified,attribution_type,confidence_reason,confidence FROM contacts WHERE business_id=? AND run_id=? ORDER BY role_rank", (r["business_id"], rid)))
        d["contacts"] = cs
        out.append(d)
    return out

@app.get("/api/runs/{rid}/contacts")
def run_contacts(rid: str, env: str | None = None):
    _assert_run_env(rid, env)
    return rows(db.q("""SELECT c.*, b.name business_name, b.city, b.area, b.website, s.priority, s.state business_state, s.rank
                        FROM contacts c
                        JOIN businesses b ON b.id=c.business_id
                        LEFT JOIN scores s ON s.business_id=c.business_id AND s.run_id=c.run_id
                        WHERE c.run_id=? AND c.channel!='none'
                        ORDER BY (s.rank IS NULL), s.rank, c.role_rank, c.confidence DESC""", (rid,)))

@app.get("/api/businesses/{bid}")
def business(bid: str, run_id: str, env: str | None = None):
    _assert_run_env(run_id, env)
    if not db.one("SELECT 1 FROM run_businesses WHERE run_id=? AND business_id=?", (run_id, bid)):
        raise HTTPException(404, "business not in run")
    b = db.one("SELECT * FROM businesses WHERE id=?", (bid,))
    if not b: raise HTTPException(404)
    s = db.one("SELECT * FROM scores WHERE business_id=? AND run_id=?", (bid, run_id))
    return dict(business=dict(b), score=dict(s) if s else None, detail=json.loads(s["detail_json"]) if s and s["detail_json"] else None,
                evidence=evidence_for(db, bid),
                website_candidates=rows(db.q("SELECT * FROM website_candidates WHERE business_id=? ORDER BY id DESC", (bid,))),
                company_resolution=dict(db.one("SELECT * FROM company_resolutions WHERE business_id=? AND run_id=?", (bid, run_id)) or {}),
                tags=rows(db.q("SELECT * FROM tags WHERE business_id=? AND run_id=?", (bid, run_id))),
                contacts=rows(db.q("SELECT * FROM contacts WHERE business_id=? AND run_id=? ORDER BY role_rank", (bid, run_id))),
                messages=rows(db.q("SELECT * FROM messages WHERE business_id=? AND run_id=? ORDER BY sequence, channel", (bid, run_id))),
                outreach_state=followup.get_state(db, run_id, bid),
                sources=rows(db.q("SELECT provider,provider_ref,url,observed_at FROM source_records WHERE business_id=?", (bid,))),
                duplicates=rows(db.q("SELECT * FROM dup_candidates WHERE a=? OR b=?", (bid, bid))),
                audit=rows(db.q("SELECT ts,actor,action,detail FROM audit_events WHERE business_id=? ORDER BY id DESC LIMIT 30", (bid,))))

@app.get("/api/runs/{rid}/audit")
def run_audit(rid: str):
    try:
        return audit_mod.audit_run(db, rid)
    except KeyError:
        raise HTTPException(404, "run not found")

class EvIn(BaseModel):
    run_id: str
    claim_type: str
    claim_value: str
    source_url: str | None = None
    quote: str | None = None
    published_at: str | None = None
    polarity: str = "positive"

@app.post("/api/businesses/{bid}/evidence")
def manual_evidence(bid: str, body: EvIn):
    """Manual research route (e.g. Justdial/LinkedIn lookups done by a human). Tagged source_type=manual."""
    try:
        val = json.loads(body.claim_value) if body.claim_type in ("owner", "manager", "workforce", "bays", "branches") else body.claim_value
        eid = add_evidence(db, business_id=bid, run_id=body.run_id, source_name="manual-research", source_url=body.source_url,
                           source_type="manual", claim_type=body.claim_type, claim_value=val, quote=body.quote,
                           published_at=body.published_at, polarity=body.polarity, confidence=0.8, extractor="human",
                           provider="manual")
    except (AssertionError, ValueError) as e:
        raise HTTPException(400, str(e))
    db.audit("human", "manual_evidence", body.run_id, bid, body.model_dump())
    return {"evidence_id": eid, "note": "re-run /recompute to refresh verification and scores"}

@app.post("/api/runs/{rid}/recompute")
def recompute(rid: str):
    r = db.one("SELECT params_json FROM runs WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    ikey = json.loads(r["params_json"] or "{}").get("industry_key", "car_garage")
    ind = INDUSTRIES.get(ikey) or next(iter(INDUSTRIES.values()))
    p = Pipeline(db, rid, Deps.default(settings, ind), INDUSTRIES)
    p.stage_verify(); p.stage_contacts(); p.stage_qualify(); return {"ok": True}

class EditIn(BaseModel):
    field: str | None = None
    value: str | None = None
    human_checked: bool | None = None

@app.post("/api/businesses/{bid}/edit")
def edit_business(bid: str, body: EditIn):
    b = db.one("SELECT overrides_json FROM businesses WHERE id=?", (bid,))
    ov = json.loads(b["overrides_json"] or "{}")
    if body.field:
        if body.field not in export_mod.COLUMNS: raise HTTPException(400, "unknown sheet column")
        ov[body.field] = body.value
    db.x("UPDATE businesses SET overrides_json=?, human_checked=COALESCE(?, human_checked) WHERE id=?",
         (json.dumps(ov), None if body.human_checked is None else int(body.human_checked), bid))
    db.audit("human", "business_edited", None, bid, body.model_dump()); return {"ok": True}

@app.get("/api/runs/{rid}/compare")
def compare(rid: str, a: str, b: str):
    def load(x):
        s = db.one("SELECT s.*, b.name FROM scores s JOIN businesses b ON b.id=s.business_id WHERE s.business_id=? AND s.run_id=?", (x, rid))
        if not s: raise HTTPException(404)
        return dict(name=s["name"], total=s["total"], scores=json.loads(s["detail_json"])["scores"])
    return why_above(load(a), load(b), json.loads(db.one("SELECT detail_json FROM scores WHERE business_id=? AND run_id=?", (a, rid))["detail_json"])["weights"])

# ---- outreach ----
@app.get("/api/runs/{rid}/messages")
def messages(rid: str, env: str | None = None):
    _assert_run_env(rid, env)
    return rows(db.q("""SELECT m.*, b.name business_name, o.state outreach_state FROM messages m JOIN businesses b ON b.id=m.business_id
                        LEFT JOIN outreach o ON o.business_id=m.business_id AND o.run_id=m.run_id
                        WHERE m.run_id=? ORDER BY m.business_id, m.sequence, m.channel""", (rid,)))

@app.get("/api/runs/{rid}/outreach")
def outreach_summary(rid: str, env: str | None = None):
    _assert_run_env(rid, env)
    return dict(states={r["state"]: r["n"] for r in db.q("SELECT state, COUNT(*) n FROM outreach WHERE run_id=? GROUP BY state", (rid,))},
                messages={r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM messages WHERE run_id=? GROUP BY status", (rid,))},
                followups={r["status"]: r["n"] for r in db.q("SELECT status, COUNT(*) n FROM followup_jobs WHERE run_id=? GROUP BY status", (rid,))},
                inbound=rows(db.q("SELECT i.*, b.name FROM inbound i JOIN businesses b ON b.id=i.business_id WHERE i.message_id IN (SELECT id FROM messages WHERE run_id=?) ORDER BY i.id DESC", (rid,))),
                jobs=rows(db.q("SELECT j.*, b.name FROM followup_jobs j JOIN businesses b ON b.id=j.business_id WHERE j.run_id=? ORDER BY due_at", (rid,))),
                test_recipients=settings.test_recipients, mailer=mailer.kind)

def _guard(fn, *a, **k):
    try: return fn(*a, **k)
    except sender.SendRefused as e: raise HTTPException(403, str(e))
    except followup.InvalidTransition as e: raise HTTPException(409, str(e))

class MsgEdit(BaseModel):
    subject: str | None = None
    body: str

@app.post("/api/messages/{mid}/approve")
def approve(mid: str): _guard(sender.approve, db, mid); return {"ok": True}

@app.post("/api/messages/{mid}/edit")
def edit_msg(mid: str, b: MsgEdit): _guard(sender.edit, db, mid, b.subject, b.body); return {"ok": True}

class SendIn(BaseModel):
    recipient: str

@app.post("/api/messages/{mid}/send-test")
def send_test(mid: str, b: SendIn): return _guard(sender.send_test, db, settings, mailer, mid, b.recipient)

@app.post("/api/messages/{mid}/mark-manual")
def mark_manual(mid: str): _guard(sender.mark_manual_sent, db, mid); return {"ok": True}

class ReplyIn(BaseModel):
    body: str
    sender: str = "test-inbox"

@app.post("/api/messages/{mid}/simulate-reply")
def simulate_reply(mid: str, b: ReplyIn):
    """Testing aid: ingest a reply as if polled from the mailbox (labelled as such in the audit log)."""
    db.audit("human", "reply_ingested_manually", detail={"message": mid})
    return followup.record_reply(db, settings, message_id=mid, provider_msg_id=new_id("manual"), sender=b.sender, body=b.body)

@app.post("/api/mail/poll")
def poll(): return sender.poll_replies(db, settings, mailer)

@app.post("/api/followups/tick")
def tick(): return {"drafted": followup.tick(db, settings)}

class StateIn(BaseModel):
    run_id: str
    state: str

@app.post("/api/businesses/{bid}/outreach-state")
def override_state(bid: str, b: StateIn):
    if b.state not in followup.STATES: raise HTTPException(400, "unknown state")
    followup.set_state(db, b.run_id, bid, b.state, "human-override", force=True); return {"ok": True}

@app.get("/api/runs/{rid}/export.csv")
def export_csv(rid: str, limit: int | None = None, env: str | None = None):
    r = _assert_run_env(rid, env)
    e = _run_env_of(r)
    try:
        rows_out = export_mod.build_rows(db, rid, limit, expected_env=env)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    prefix = "demo_delhi" if e == "demo" else "assessment_hyderabad"
    return PlainTextResponse(export_mod.to_csv(rows_out), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename=bd_leads_{prefix}_{rid}.csv"})

@app.get("/api/runs/{rid}/export")
def export_json(rid: str, env: str | None = None):
    r = _assert_run_env(rid, env)
    try:
        rows_out = export_mod.build_rows(db, rid, expected_env=env)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return dict(environment=_run_env_of(r), city=r["city"], columns=export_mod.COLUMNS, rows=rows_out)

class SheetsIn(BaseModel):
    limit: int | None = None
    worksheet: str | None = None

@app.post("/api/runs/{rid}/export-sheets")
def export_sheets(rid: str, body: SheetsIn = SheetsIn(), env: str | None = None):
    r = _assert_run_env(rid, env)
    default_ws = "Demo - Delhi" if _run_env_of(r) == "demo" else settings.sheets_worksheet
    try:
        return sheets.push_run_to_sheets(
            db, rid, sheets.GoogleSheetsExporter(settings),
            limit=body.limit, worksheet=body.worksheet, default_worksheet=default_ws,
        )
    except KeyError:
        raise HTTPException(404, "run not found")
    except sheets.SheetsError as e:
        raise HTTPException(400, str(e))

STATIC = Path(__file__).parent / "static"
@app.get("/")
def index(): return FileResponse(STATIC / "index.html")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
