"""SQLite single source of truth. WAL, per-thread connections, explicit transactions, append-only evidence."""
from __future__ import annotations
import json, sqlite3, threading, time, uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, industry TEXT, sub_industry TEXT, city TEXT, locality TEXT, target INTEGER,
  params_json TEXT, status TEXT, created_at TEXT, updated_at TEXT, error TEXT,
  degraded INTEGER DEFAULT 0, degraded_reason TEXT, environment TEXT DEFAULT 'assessment');
CREATE TABLE IF NOT EXISTS run_stages(
  run_id TEXT, stage TEXT, status TEXT, started_at TEXT, finished_at TEXT, detail TEXT,
  PRIMARY KEY(run_id, stage));
CREATE TABLE IF NOT EXISTS run_tasks(
  run_id TEXT, task_key TEXT, stage TEXT, status TEXT, attempts INTEGER DEFAULT 0, error TEXT, updated_at TEXT,
  PRIMARY KEY(run_id, task_key));
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, business_id TEXT, stage TEXT, level TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS ix_events_run ON events(run_id, id);
CREATE TABLE IF NOT EXISTS audit_events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, business_id TEXT, actor TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS businesses(
  id TEXT PRIMARY KEY, name TEXT, norm_name TEXT, core_name TEXT, city TEXT, area TEXT, address TEXT, pincode TEXT,
  lat REAL, lng REAL, phone TEXT, phone_norm TEXT, website TEXT, website_domain TEXT,
  industry TEXT, sub_industry TEXT, created_at TEXT, overrides_json TEXT DEFAULT '{}', human_checked INTEGER DEFAULT 0,
  company_id TEXT, website_status TEXT DEFAULT 'unknown', website_rejection_reason TEXT,
  environment TEXT DEFAULT 'assessment');
CREATE INDEX IF NOT EXISTS ix_biz_phone ON businesses(phone_norm);
CREATE INDEX IF NOT EXISTS ix_biz_domain ON businesses(website_domain);
CREATE TABLE IF NOT EXISTS run_businesses(
  run_id TEXT, business_id TEXT, researched INTEGER DEFAULT 0, first_seen_at TEXT, last_seen_at TEXT,
  PRIMARY KEY(run_id, business_id));
CREATE TABLE IF NOT EXISTS source_records(
  id INTEGER PRIMARY KEY AUTOINCREMENT, business_id TEXT, run_id TEXT, provider TEXT, provider_ref TEXT, query TEXT,
  url TEXT, observed_at TEXT, payload_json TEXT, UNIQUE(provider, provider_ref));
CREATE TABLE IF NOT EXISTS locations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, business_id TEXT, address TEXT, lat REAL, lng REAL, area TEXT, source TEXT,
  UNIQUE(business_id, address));
CREATE TABLE IF NOT EXISTS dup_candidates(
  a TEXT, b TEXT, score REAL, reason TEXT, PRIMARY KEY(a,b));
CREATE TABLE IF NOT EXISTS website_candidates(
  id INTEGER PRIMARY KEY AUTOINCREMENT, business_id TEXT NOT NULL, run_id TEXT, url TEXT NOT NULL, domain TEXT,
  source_provider TEXT, status TEXT NOT NULL, reason TEXT, signals_json TEXT, observed_at TEXT,
  UNIQUE(business_id, url));
CREATE TABLE IF NOT EXISTS company_resolutions(
  run_id TEXT NOT NULL, business_id TEXT NOT NULL, company_id TEXT NOT NULL, canonical_business_id TEXT NOT NULL,
  status TEXT NOT NULL, reason TEXT, independent_branch INTEGER DEFAULT 0, signals_json TEXT,
  PRIMARY KEY(run_id, business_id));
CREATE TABLE IF NOT EXISTS provider_health(
  run_id TEXT NOT NULL, provider TEXT NOT NULL, total_calls INTEGER DEFAULT 0, ok_calls INTEGER DEFAULT 0,
  failed_calls INTEGER DEFAULT 0, quota_errors INTEGER DEFAULT 0, auth_errors INTEGER DEFAULT 0,
  rate_limits INTEGER DEFAULT 0, transient_errors INTEGER DEFAULT 0, degraded INTEGER DEFAULT 0,
  last_error TEXT, updated_at TEXT,
  PRIMARY KEY(run_id, provider));
CREATE TABLE IF NOT EXISTS evidence(
  id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE, business_id TEXT NOT NULL, run_id TEXT,
  source_name TEXT, source_url TEXT, source_type TEXT, claim_type TEXT, claim_value TEXT, quote TEXT,
  published_at TEXT, observed_at TEXT NOT NULL, reliability REAL, independence_group TEXT,
  polarity TEXT CHECK(polarity IN ('positive','negative','neutral')), confidence REAL, extractor TEXT,
  source_domain TEXT, parent_evidence_id TEXT, lineage TEXT);
CREATE INDEX IF NOT EXISTS ix_ev_biz ON evidence(business_id);
CREATE TRIGGER IF NOT EXISTS evidence_no_update BEFORE UPDATE ON evidence
  BEGIN SELECT RAISE(ABORT,'evidence is append-only'); END;
CREATE TRIGGER IF NOT EXISTS evidence_no_delete BEFORE DELETE ON evidence
  BEGIN SELECT RAISE(ABORT,'evidence is append-only'); END;
CREATE TABLE IF NOT EXISTS contacts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, business_id TEXT, run_id TEXT, name TEXT, designation TEXT,
  channel TEXT, value TEXT, source_url TEXT, status TEXT, confidence REAL, evidence_ids TEXT, role_rank INTEGER,
  channel_verified INTEGER DEFAULT 0, attribution_type TEXT, confidence_reason TEXT, ownership_verified INTEGER DEFAULT 0,
  UNIQUE(business_id, channel, value, name));
CREATE TABLE IF NOT EXISTS scores(
  business_id TEXT, run_id TEXT, suitability REAL, confidence REAL, contact REAL, feasibility REAL, total REAL,
  rank INTEGER, priority TEXT, state TEXT, p_live REAL, p_closed REAL, detail_json TEXT, computed_at TEXT,
  company_id TEXT, qualified INTEGER DEFAULT 0, qualification_reason TEXT, duplicate_of TEXT,
  PRIMARY KEY(business_id, run_id));
CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY AUTOINCREMENT, business_id TEXT, run_id TEXT, label TEXT, kind TEXT, rule_id TEXT,
  evidence_ids TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS ix_tags ON tags(business_id, run_id);
CREATE TABLE IF NOT EXISTS messages(
  id TEXT PRIMARY KEY, business_id TEXT, run_id TEXT, channel TEXT, kind TEXT, sequence INTEGER DEFAULT 0,
  subject TEXT, body TEXT, status TEXT, review_notes TEXT, recipient TEXT, thread_id TEXT, provider_msg_id TEXT,
  delivery TEXT, created_at TEXT, approved_at TEXT, sent_at TEXT, edited_by_hand INTEGER DEFAULT 0,
  UNIQUE(business_id, channel, sequence));
CREATE TABLE IF NOT EXISTS inbound(
  id INTEGER PRIMARY KEY AUTOINCREMENT, business_id TEXT, message_id TEXT, provider_msg_id TEXT UNIQUE,
  sender TEXT, body TEXT, received_at TEXT, classification TEXT);
CREATE TABLE IF NOT EXISTS outreach(
  business_id TEXT, run_id TEXT, state TEXT, updated_at TEXT, followups_sent INTEGER DEFAULT 0,
  PRIMARY KEY(business_id, run_id));
CREATE TABLE IF NOT EXISTS followup_jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, business_id TEXT, run_id TEXT, due_at TEXT, seq INTEGER, status TEXT,
  UNIQUE(business_id, run_id, seq));
CREATE TABLE IF NOT EXISTS provider_usage(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, run_id TEXT, provider TEXT, op TEXT, units REAL, est_cost_usd REAL,
  ok INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS cache(
  key TEXT PRIMARY KEY, value TEXT, ts TEXT);
"""

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"

MIGRATIONS = [
    ("runs", "degraded", "INTEGER DEFAULT 0"),
    ("runs", "degraded_reason", "TEXT"),
    ("runs", "environment", "TEXT DEFAULT 'assessment'"),
    ("businesses", "company_id", "TEXT"),
    ("businesses", "website_status", "TEXT DEFAULT 'unknown'"),
    ("businesses", "website_rejection_reason", "TEXT"),
    ("businesses", "environment", "TEXT DEFAULT 'assessment'"),
    ("evidence", "source_domain", "TEXT"),
    ("evidence", "parent_evidence_id", "TEXT"),
    ("evidence", "lineage", "TEXT"),
    ("contacts", "attribution_type", "TEXT"),
    ("contacts", "confidence_reason", "TEXT"),
    ("contacts", "ownership_verified", "INTEGER DEFAULT 0"),
    ("scores", "company_id", "TEXT"),
    ("scores", "qualified", "INTEGER DEFAULT 0"),
    ("scores", "qualification_reason", "TEXT"),
    ("scores", "duplicate_of", "TEXT"),
]

def _migrate(conn: sqlite3.Connection) -> None:
    """Safely add new columns to pre-existing databases without touching existing rows."""
    cols_by_table: dict[str, set[str]] = {}
    for table, col, decl in MIGRATIONS:
        cols = cols_by_table.get(table)
        if cols is None:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            cols_by_table[table] = cols
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            cols.add(col)

class Database:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._mem_conn = None
        if path == ":memory:":
            self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
            self._mem_conn.row_factory = sqlite3.Row
            self._mem_lock = threading.RLock()
        c = self.conn()
        c.executescript(SCHEMA)
        _migrate(c)

    def conn(self) -> sqlite3.Connection:
        if self._mem_conn is not None:
            return self._mem_conn
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA busy_timeout=30000")
            c.execute("PRAGMA foreign_keys=ON")
            self._local.c = c
        return c

    @contextmanager
    def tx(self):
        """BEGIN IMMEDIATE transaction; nested use joins the outer one."""
        c = self.conn()
        if getattr(self._local, "depth", 0) > 0:
            self._local.depth += 1
            try:
                yield c
            finally:
                self._local.depth -= 1
            return
        lock = getattr(self, "_mem_lock", None)
        if lock:
            lock.acquire()
        c.execute("BEGIN IMMEDIATE")
        self._local.depth = 1
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        finally:
            self._local.depth = 0
            if lock:
                lock.release()

    def q(self, sql: str, args=()) -> list[sqlite3.Row]:
        return self.conn().execute(sql, args).fetchall()

    def one(self, sql: str, args=()):
        return self.conn().execute(sql, args).fetchone()

    def x(self, sql: str, args=()) -> sqlite3.Cursor:
        return self.conn().execute(sql, args)

    # ---- logging helpers ----
    def event(self, run_id, stage, message, level="info", business_id=None):
        self.x("INSERT INTO events(ts,run_id,business_id,stage,level,message) VALUES(?,?,?,?,?,?)",
               (now(), run_id, business_id, stage, level, message))

    def audit(self, actor, action, run_id=None, business_id=None, detail=None):
        self.x("INSERT INTO audit_events(ts,run_id,business_id,actor,action,detail) VALUES(?,?,?,?,?,?)",
               (now(), run_id, business_id, actor, action, json.dumps(detail) if detail is not None else None))

def rows(rs) -> list[dict]:
    return [dict(r) for r in rs]
