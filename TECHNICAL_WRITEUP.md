# Human Archive BD Agent — Technical Write-Up (2-Page Summary)

> **Note:** The original assessment PDF was not present in the repository folder; this 2-page technical write-up covers the five core assessment dimensions (Architecture & Orchestration, Market Selection & Data Strategy, Verification & Explainable Scoring, Outreach Safety & Follow-up State Machine, and Known Limits & Production Roadmap). Confirm headings against the exact five questions in the PDF before final submission.

---

## 1. System Architecture & Orchestration
The prototype uses a **hybrid deterministic + bounded-LLM architecture** backed by a single-source-of-truth SQLite database (WAL mode):
- **DB-checkpointed stage pipeline (`bdagent/pipeline.py`):** Executes 6 idempotent stages (`discover → research → verify → contacts → qualify → outreach`) tracked in `run_stages` and `run_tasks`. Interrupted runs resume cleanly at the first unfinished task without duplicating businesses or repeating completed API calls.
- **Append-only evidence ledger (`bdagent/evidence.py`, `bdagent/db.py`):** Workers never mutate business verdicts directly; they insert immutable rows into `evidence` (enforced by SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers). All scores, operational states, tags, and contact records are deterministic derived views recomputed after a stage barrier.
- **Bounded LLM usage (`bdagent/extract.py`, `bdagent/providers/llm.py`):** LLMs (`Anthropic`, `Gemini`, `OpenRouter` via a provider-neutral `Protocol`) are optional and strictly restricted to extracting structured claims from public website text. Every LLM claim must include an exact verbatim substring (`quote`) verified against the fetched page text or it is discarded.

## 2. Market Selection, Discovery & Data Compliance
- **Target market:** Independent multi-brand car garages and workshops in **Hyderabad** and **Delhi NCR** (`industries/car_garage.json`), with secondary configs added for **Two-wheeler & EV servicing** (`two_wheeler_ev.json`), **Mobile & electronics repair** (`mobile_electronics.json`), and **CNC & metal fabrication** (`cnc_fabrication.json`). Garages provide rich, visible manual tasks (engine, brakes, AC, dent/paint, diagnostics) and owner-run approval structures compared to corporate/regulated verticals.
- **Multi-source funnel & deduplication (`bdagent/store.py`, `bdagent/normalize.py`):** Combines OpenStreetMap (`OSMProvider`) and Google Places API v1 (`GooglePlacesProvider`), followed by web search (`Serper` / `Tavily` / `Brave`) and polite `robots.txt`-respecting website fetching (`bdagent/fetcher.py`). Businesses are never merged on name alone; auto-merge requires provider ID match, phone + (name ≥ 70 or distance < 300 m), domain + name ≥ 60, or name ≥ 90 within 150 m. Middle-band candidates go to `dup_candidates` for human review.
- **ToS & privacy boundaries:** Justdial, IndiaMART, and LinkedIn are blocked in `normalize.NO_FETCH` and handled strictly as manual human lookup aids via `/api/businesses/{bid}/evidence`. Google Places review text is never stored; only derived facts (`businessStatus`, `movedPlaceId`, phone, website, newest review date) are recorded.

## 3. Evidence Verification & Explainable Ranking
- **Three-state liveness (`bdagent/verify.py`):** Classifies businesses into `verified_active`, `likely_active`, `needs_review`, `likely_closed`, or `rejected`. Key safeguards:
  1. `published_at` (source event date) is never confused with `observed_at` (fetch timestamp).
  2. Syndicated directories (`directory-aggregate`) collapse into a single `independence_group` so copied listings are never double-counted.
  3. Absence of online activity, unreachable websites, or default Google `OPERATIONAL` status alone never prove liveness or closure; rejection requires ≥2 independent negative groups (`P_closed ≥ 0.7`) or confirmed wrong category.
- **Four separate scores & deterministic explanations (`bdagent/scoring.py`, `bdagent/tags.py`, `bdagent/explain.py`):** Rather than an opaque single score, each lead is scored 0–100 on **Recording Suitability**, **Business Confidence**, **Contact Accessibility**, and **Deployment Feasibility** (default uncalibrated weights `0.35 / 0.20 / 0.20 / 0.25`). Every score component, tag (`R01`–`R33`), and workforce estimate (`ESTIMATE`) links to exact `evidence_id`s, and `why_above()` computes linear per-dimension weighted deltas without an LLM.

## 4. Outreach Safety, Channels & Follow-Up State Machine
- **Channel & copy governance (`bdagent/outreach.py`, `industries/outreach_facts.json`):** Generates tailored drafts across `email`, `linkedin_note` (≤300 chars), `linkedin_dm`, `call_script`, and `whatsapp`. A programmatic `review()` pass rejects unverified compensation figures (`₹`, `INR`, `$`, `/hr`, `%`) and enforces opt-out instructions.
- **Programmatic sending guard (`bdagent/sender.py`):** `assert_recipient_allowed()` enforces a hard code block against any email not in `TEST_RECIPIENTS` or matching any prospect contact/domain in SQLite. Atomic `approved → sending` row claims prevent duplicate sends. LinkedIn, phone, and WhatsApp are strictly manual (`mark_manual_sent`).
- **Follow-up state machine (`bdagent/followup.py`):** Enforces valid transitions across 11 states (`new → drafted → approved → sent → followup_due / replied / bounced / opted_out → completed`), auto-cancelling pending `followup_jobs` on any reply or sticky `STOP` opt-out.

## 5. Export, Current Limits & Production Upgrade Path
- **Assessment export (`bdagent/export.py`, `bdagent/sheets.py`):** Produces the 15-column assessment sheet via CSV download and a `GoogleSheetsExporter` (`gspread`) adapter, preserving `Checked by you` and `Edited by hand` overrides and never padding unverified rows to reach 50.
- **Measured limits:** Without paid `GOOGLE_PLACES_API_KEY` and Search API keys, OSM-only discovery in India yields sparse phone/website coverage (~15% phones, ~3% websites in the Hyderabad/Delhi sample) and relies heavily on manual evidence enrichment. Weights and freshness half-lives are uncalibrated priors requiring ~100 human-labelled outcomes.
- **Production path:** Add licensed Places + Search keys, Playwright/Firecrawl rendering for JS-heavy sites, Postgres + managed cron/worker queue (Temporal/Inngest) for `poll_replies` and `followup.tick`, SPF/DKIM/DMARC sending domain, and DPDP/TRAI consent compliance review.
