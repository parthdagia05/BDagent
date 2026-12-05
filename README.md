# Human Archive · BD Research Agent

An evidence-backed B2B business development research agent that discovers local businesses, resolves duplicate listings, verifies official websites, collects dated operational activity into an append-only ledger, validates contact attribution, qualifies and prioritizes prospects without padding, drafts personalized outreach, and exports 15-column assessment sheets.

Initial target industry: **independent multi-brand car garages and workshops** (`industries/car_garage.json`), with additional configurations in `industries/` (`two_wheeler_ev.json`, `mobile_electronics.json`, `cnc_fabrication.json`).

---

## 1. The Problem It Solves

Scraping business names from Maps or directories is trivial, but produces dead shops, duplicate Google Place entries for the same garage, OEM dealerships, chain outlets, and unverified directory phone numbers.

This system separates **discovery** from **verification** and **qualification**:
- Directory and classified listings (`Justdial`, `IndiaMART`, `Sulekha`, `BizcomNetwork`, `Shoogle`, `Cybo`, etc.) are never promoted as official company websites.
- A business only qualifies if it passes strict identity deduplication, website validation, independent source corroboration (`P(live) >= 0.60`), dated operational activity within 365 days, non-directory contact availability, and credible hands-on work evidence.
- Runs that fail to reach their target count report the honest shortfall instead of padding the shortlist.

---

## 2. Pipeline Architecture

```text
Discovery ─▶ Identity Resolution ─▶ Website Verification ─▶ Evidence Collection ─▶ Activity Verification
   ─▶ Contact Validation ─▶ Qualification Gate ─▶ Prioritisation ─▶ Outreach Drafting ─▶ Scoped Export
```

| Stage | Module(s) | What It Does & Produces | Failure / Edge Handling |
|---|---|---|---|
| **1. Discovery** | `bdagent/pipeline.py`, `providers/osm.py`, `providers/google_places.py`, `providers/serper_places.py` | Discovers candidates across city grid/localities; writes `businesses` and `source_records`. | `429` daily quota / `401` auth errors disable only the failing provider, mark the run `degraded`, and continue with working providers. |
| **2. Identity Resolution** | `bdagent/store.py` (`find_match`, `resolve_companies`) | Merges duplicates pre- and post-enrichment using phone + name/geo, shared validated domain, or `<150m` geo proximity; flags ambiguous directory twins as `needs_duplicate_review`. | Never merges unrelated garages sharing only a generic directory host or city name. |
| **3. Website Verification** | `bdagent/pipeline.py` (`validate_website_candidate`), `bdagent/normalize.py` | Rejects search providers, map mirrors, directories, social profiles, broken redirects, and phone/identity mismatches; records accepted vs rejected URLs in `website_candidates`. | Unreachable sites or conflicting phones reject the candidate while preserving neutral audit notes. |
| **4. Evidence Collection** | `bdagent/fetcher.py`, `bdagent/extract.py`, `providers/llm.py`, `bdagent/evidence.py` | Respects `robots.txt` and `NO_FETCH`; extracts rule-based workshop work categories, phones/emails/WhatsApp, dated updates, and optional Gemini claims into append-only `evidence`. | Ignores appointment calendar widgets, copyright footers, SEO brand-comparison guides, and word substrings (`"engineered"` != `"engine"`). |
| **5. Activity Verification** | `bdagent/verify.py` | Computes independent confirming source groups (excluding `"directory-aggregate"` inflation), verifies `published_at` within `365` days, and outputs `verified_active`, `likely_active`, `needs_review`, `likely_closed`, or `rejected`. | Unknown/missing dates never count as fresh activity; relative ages (`"2 months ago"`) parse only for `< 12` months (`"1 year ago"` rejected). |
| **6. Contact Validation** | `bdagent/contacts.py` | Attributes channels as `first_party`, `verified_listing`, `directory` (`unverified_directory`), or `inferred`, setting `channel_verified`. Filters directory operator emails. | Directory-scraped emails and uncorroborated numbers never appear as verified. |
| **7. Qualification Gate** | `bdagent/pipeline.py` (`stage_qualify`) | Requires: canonical company, non-OEM/non-chain, `state == 'verified_active'`, fresh activity `<= 365` days, usable non-directory contact channel, hands-on work evidence, no contradictions. | Generates explicit `qualification_reason` for every held or rejected business. |
| **8. Prioritisation** | `bdagent/scoring.py`, `bdagent/tags.py`, `bdagent/explain.py` | Scores `Suitability` (35%), `Feasibility` (25%), `Contact` (20%), and `Confidence` (20%) with `High`/`Medium`/`Low` priority and evidence-linked tags. | Weights are explicitly labelled as uncalibrated priors. |
| **9. Outreach Drafting** | `bdagent/outreach.py`, `bdagent/followup.py`, `bdagent/sender.py` | Drafts grounded multi-channel outreach (`status='drafted'`, `sent_at=NULL`). Enforce `TEST_RECIPIENTS` allowlist and human approval. | Sending refuses any non-allowlisted address (`SendRefused`, HTTP `403`); demo stays draft-only. |
| **10. Scoped Export** | `bdagent/export.py`, `bdagent/sheets.py` | Builds the 15-column assessment table and exports environment-scoped CSV or Google Sheets via Desktop OAuth (or Service Account fallback). | Refuses cross-environment export; falls back cleanly to CSV when Sheets OAuth is not authorized. |

---

## 3. Database Design & Append-Only Evidence

SQLite (`data/bdagent.sqlite` by default, WAL mode) is the single source of truth (`bdagent/db.py`).

- **Append-Only Ledger:** SQLite triggers `evidence_no_update` and `evidence_no_delete` block `UPDATE` and `DELETE` on `evidence`.
- **Freshness Separation:** `published_at` (when the source/business published the work/post) is stored separately from `observed_at` (when the pipeline fetched it).
- **Source Lineage & Independence:** Every evidence row stores `source_type`, `source_domain`, `independence_group`, and `lineage`. Map mirrors (`maps.google.com`, `serper_places`, `google_places`, `wheree.com`) map to group `"google"` so Google data can never corroborate itself.
- **Safe Migrations:** `Database()` runs `_migrate()` idempotently at startup (`ALTER TABLE ... ADD COLUMN`), never rewriting or deleting historical rows.

---

## 4. Environment Isolation: Assessment (Hyderabad) vs Demo (Delhi)

The dashboard and backend enforce strict separation between two workspaces:

- **`ASSESSMENT · HYDERABAD` (`environment='assessment'`, `city='Hyderabad'`)**: Preserves the actual Hyderabad research, evidence, scores, and 6 qualified businesses (`run_f04be284501e`) alongside historical audit data (`run_5a62b2fa67c5`).
- **`DEMO · DELHI` (`environment='demo'`, `city='Delhi'`)**: Dedicated interactive workspace operated stage-by-stage from the UI (`Start Delhi Demo Run` → `Discover Businesses` → `Verify Websites` → `Collect Evidence` → `Verify Business Activity` → `Verify Contacts` → `Qualify Leads` → `Generate Outreach Drafts` → `Export Delhi Leads`).

Isolation safeguards verified in `tests/test_environment_isolation.py`:
- `store.find_match` scopes candidate matching by `(city, environment)`.
- `/api/runs`, `/api/overview`, `/api/runs/{rid}`, `/export`, `/export.csv`, and `/export-sheets` validate `env` and block cross-environment access (`HTTP 404`/`400`).
- `POST /api/demo/reset` clears only `environment='demo'` Delhi run tables while leaving `evidence` and all Hyderabad records untouched.

---

## 5. Local Setup & Commands

No paid services or billing accounts are required to install the project or run the offline test suite. All external API providers in `.env` are optional; configure your own local keys only for live discovery/enrichment runs.

### Installation

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` locally to add any provider keys you have (`SERPER_API_KEY`, `TAVILY_API_KEY`, `GOOGLE_PLACES_API_KEY`, `GEMINI_API_KEY`, Google Sheets OAuth client path, etc.). **Never commit `.env`, `data/`, OAuth client secrets, or tokens.**

### Database Migrations

Migrations run automatically whenever `Database` initializes (e.g., on API startup or via Python):

```bash
.venv/bin/python -c "from bdagent.config import Settings; from bdagent.db import Database; Database(Settings().db_path); print('DB schema up to date')"
```

### Tests & Syntax Verification

```bash
.venv/bin/pytest -q
.venv/bin/python -m py_compile bdagent/*.py bdagent/*/*.py tests/*.py
node --check bdagent/static/app.js
```

### Start Dashboard

```bash
.venv/bin/uvicorn bdagent.api:app --host 127.0.0.1 --port 8000
```

- **Delhi Demo Workspace:** `http://127.0.0.1:8000/?env=demo`
- **Hyderabad Assessment Workspace:** `http://127.0.0.1:8000/?env=assessment`
- Switch anytime using the sidebar **`DEMO · DELHI`** / **`ASSESSMENT · HYDERABAD`** toggle, or inspect the built-in **`How It Works`** page.

### Optional Google Sheets OAuth Setup

When organization policy disables service-account keys (`iam.disableServiceAccountKeyCreation`), use Desktop OAuth:
1. Set `GOOGLE_SHEETS_OAUTH_CLIENT_FILE` and `GOOGLE_SHEETS_SPREADSHEET_ID` in `.env`.
2. Run `.venv/bin/python -m bdagent.sheets auth` once to store the refreshable token at `data/google_sheets_token.json` (`0600` permissions). *(External OAuth apps in Google Testing mode require reauthorization every 7 days; CSV export always works without Google Sheets auth.)*

---

## 6. Known Limitations & Provider Failures

- **Google Places Daily Quota:** Heavy discovery/details runs can exhaust free daily `SearchTextRequest` / `GetPlaceRequest` (`HTTP 429`), marking the run `degraded` honestly while continuing with OSM and Serper/Tavily.
- **OpenStreetMap Overpass:** Public Overpass mirrors occasionally return timeouts on large city grid cells.
- **Sparse Public Dates:** Many independent Indian garages maintain static brochure websites without dated service blogs or social posts; they remain honestly held as `likely_active` (`missing_fresh_activity`).
- **Estimated Workforce & Uncalibrated Weights:** Worker headcounts are strictly labelled estimates (`Unknown` when absent), and scoring weights are uncalibrated priors until real campaign replies are labelled.
