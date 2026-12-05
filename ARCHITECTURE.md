# Architecture (decision record)

**Hybrid: deterministic Python services + a DB-checkpointed stage pipeline + thread-parallel research workers. No LangGraph, no free-roaming agents.**

Why: correctness-critical steps (dedupe, evidence independence, freshness, state classification, scoring, tags, allowlist,
follow-up state machine) must be repeatable and testable, so they are plain code. LLMs are used only for (a) extracting claims
from fetched public text, where each claim must carry a verbatim quote that is checked against the fetched text, and
(b) optional message polishing. Resume/retry/checkpoints are a few SQLite tables (`run_stages`, `run_tasks`), which LangGraph
would only duplicate. Stage functions are pure `(db, run) -> None`, so they can be wrapped as LangGraph nodes or Temporal
activities later without change.

Single source of truth: SQLite (WAL). Workers never write facts to businesses; they only append rows to the
append-only `evidence` table (UPDATE/DELETE blocked by triggers). Scores, states and tags are derived views recomputed
from evidence by deterministic code.

Pipeline: discover (parallel by provider/cell) -> dedupe/merge -> research (parallel per business: website fetch+extract,
search, provider details) -> *barrier* -> verify (consolidated evidence) -> contacts -> qualify (4 scores) -> tags -> rank ->
draft outreach -> [human approval] -> send to allowlisted test inboxes only -> poll replies -> follow-up tick.

Providers are `Protocol`s selected by env config (discovery: OSM, Google Places; search: Serper/Tavily/Brave; LLM:
Anthropic/Gemini/OpenRouter/none; mailer: Gmail SMTP+IMAP or local outbox). Industries are JSON files in `industries/`.
