# Human Archive BD Agent — 2-Minute Demo Script

**Total runtime:** ~1:50 (leaves 10s buffer).
**Pre-flight setup:**
- Start server: `.venv/bin/uvicorn bdagent.api:app --port 8000`
- Open `http://localhost:8000` in browser at `1440×900`
- Ensure at least one completed run is loaded in SQLite (`data/bdagent.sqlite`), and set `TEST_RECIPIENTS` in `.env` (or show the simulated local outbox).

---

## Scene 1 — Overview & Starting a Research Run (0:00 – 0:25)
1. Show the **Overview Dashboard** (`Business Intelligence`): highlight the 5 real-DB KPI cards (*Businesses Discovered*, *Verified Active*, *High Priority*, *Decision Makers Found*, *Outreach Ready*), the verification donut, and the pipeline funnel.
2. Click **`+ Start New Research`** (top right).
3. Select **Industry:** *Repair and Servicing — Independent multi-brand car garages and workshops*, **City:** *Hyderabad*, **Locality:** *Kondapur*, **Target:** *20*.
4. Point to the live Configuration Summary and click **`Start Research`**.

## Scene 2 — Live Business Discovery & Telemetry (0:25 – 0:45)
1. Watch the **Live Research Console**: 6-stage stepper (`discover → research → verify → contacts → qualify → outreach`), live counters (`Businesses Discovered`, `Duplicates Merged`, `Evidence Collected`), and real backend events streaming from SQLite.
2. Point out honest provider telemetry (any missing API keys or Overpass rate-limit errors surface explicitly rather than being hidden or faked).
3. Click any discovered business in the right-hand panel (or switch to a completed run if Overpass is slow during the live demo).

## Scene 3 — Evidence Collection & Three-State Verification (0:45 – 1:10)
1. Open **Businesses** and click a top-ranked garage to open the **Business Profile Drawer**.
2. Show the **Verification Verdict**: explain how `verify.py` separates `observed_at` from `published_at`, deduplicates syndicated directories into one `independence_group`, never marks a shop closed for missing online activity (`needs_review` instead of `rejected`), and requires ≥2 independent groups before rejecting.
3. Scroll through the **Evidence Timeline** showing append-only rows, source reliability, and verbatim website quotes (and note the **Manual Research** box for adding human-checked Justdial/LinkedIn facts).

## Scene 4 — Explainable Prioritization & "Why A Above B" (1:10 – 1:25)
1. Show the **Four Qualification Scores** (*Recording Suitability*, *Business Confidence*, *Contact Accessibility*, *Deployment Feasibility*) and evidence-linked tags (with workforce explicitly flagged as an `ESTIMATE`).
2. Use the **Ranking Comparison** dropdown to compare `#1` vs `#2` — read the deterministic per-dimension weighted delta explanation (`why_above`), with zero LLM hallucination.

## Scene 5 — Personalized Outreach, Email Guard & LinkedIn Workflow (1:25 – 1:50)
1. Navigate to **Outreach** (`Two-column workspace`). Select the top business and show the 5 generated drafts (`email`, `linkedin_note`, `linkedin_dm`, `call_script`, `whatsapp`), highlighting that compensation rates are programmatically blocked by `review()`.
2. Edit a draft if desired (`Save Edit`), click **`Approve Draft`**, and click **`Send to Test Inbox`** — demonstrate that `TEST_RECIPIENTS` allowlist + prospect-domain guard blocks any real prospect email (`403 Refused`) and delivers safely to the test inbox (or local simulated outbox).
3. Switch to **`linkedin_dm`** (or `linkedin_note`), explain why LinkedIn automation is blocked by ToS, and click **`Mark Sent Manually`** to log human execution.
4. Briefly click **Follow-ups** (show `Poll Replies`, `Run Follow-up Tick`, and sticky `STOP` opt-out cancellation) and **Reports** (15-column assessment CSV + Google Sheets sync button).
