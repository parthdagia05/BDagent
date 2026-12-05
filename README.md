# Human Archive BD Agent

Discovers, researches, verifies, qualifies, ranks and drafts outreach for businesses, with every decision traceable to
append-only evidence. Initial market: independent multi-brand car garages in Hyderabad and Delhi NCR, with additional
industry configurations in `industries/` (`two_wheeler_ev.json`, `mobile_electronics.json`, `cnc_fabrication.json`).

## Run it
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # add keys you have; everything is optional, nothing is faked when missing
.venv/bin/uvicorn bdagent.api:app --port 8000      # dashboard at http://localhost:8000
.venv/bin/pytest -q                                  # offline test suite with mock providers + FastAPI TestClient
```

## What needs configuring (and what happens without it)
| Setting | Without it |
|---|---|
| `GOOGLE_PLACES_API_KEY` | Only OpenStreetMap discovery. **OSM has sparse phone/website coverage for Indian SMBs**, so few leads become "reachable". This is the single biggest quality lever. |
| `SERPER_API_KEY` / `TAVILY_API_KEY` / `BRAVE_API_KEY` | No automatic website discovery; only businesses that already list a website get first-party research. Manual evidence route still works in the UI. |
| `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` | Rule-based extraction only (deterministic). With a key, an LLM adds claims, each of which must quote text that literally exists in the page or it is dropped. Only public page text is sent. Gemini's free tier may train on prompts. |
| `GMAIL_USER` + `GMAIL_APP_PASSWORD` | Local file outbox; deliveries are labelled `simulated`. Gmail SMTP send + IMAP reply polling are implemented (`bdagent/sender.py`) and ready once credentials are added. |
| `GOOGLE_SHEETS_OAUTH_CLIENT_FILE` + `GOOGLE_SHEETS_SPREADSHEET_ID` | CSV export works immediately (`File -> Import` in Google Sheets). For direct push when service-account keys are blocked, configure a Desktop OAuth client in `.env` and run `.venv/bin/python -m bdagent.sheets auth` once (stores token in `data/google_sheets_token.json`; external apps in Testing mode require reauthorization every 7 days). Service-account JSON (`GOOGLE_SHEETS_CREDENTIALS_FILE`) remains supported as a fallback. |
| `TEST_RECIPIENTS` | **Sending is blocked entirely.** The sender refuses any address not on this list, and any address/domain belonging to a prospect in the DB. |

## Architecture & Deliverables
Stage pipeline with DB checkpoints: `discover → research → verify → contacts → qualify/tags/rank → outreach drafts`.
Kill the server mid-run and press **Resume**: finished discovery tasks and researched businesses are not repeated.

* `bdagent/evidence.py` append-only evidence (DB triggers block UPDATE/DELETE), independence groups, freshness (`published_at` vs `observed_at` kept separate).
* `bdagent/verify.py` `verified_active` / `likely_active` / `needs_review` / `likely_closed` / `rejected`. Absence of activity, a dead website, or Google `OPERATIONAL` never prove anything alone; closure needs two independent groups to reject.
* `bdagent/scoring.py` four separate scores with per-component evidence links; weights configurable, **uncalibrated**.
* `bdagent/tags.py` deterministic tags linked to evidence ids; `bdagent/explain.py` template-based "why A above B".
* `bdagent/followup.py` state machine, follow-up scheduling, reply/opt-out/bounce handling, manual override (audited).
* `bdagent/sender.py` allowlist guard, atomic duplicate-send prevention, manual-only LinkedIn/phone/WhatsApp.
* `bdagent/export.py` & `bdagent/sheets.py` 15-column assessment sheet (CSV + Google Sheets adapter).
* `bdagent/static/` dark SaaS intelligence dashboard (Overview, Research Runs, Live Operations, Businesses + Drawer, Contacts, Two-column Outreach, Follow-ups, Reports, Data Sources, Settings).
* `DEMO_SCRIPT.md` 2-minute live walkthrough script; `TECHNICAL_WRITEUP.md` 2-page technical summary.

## Data-use choices
Justdial, IndiaMART and LinkedIn are never fetched (blocked in `normalize.NO_FETCH`); robots.txt is honoured elsewhere. Google data: only the
place_id and *derived* facts (status, `movedPlaceId`, newest review date, phone) are stored as evidence; review text is not stored.
Use the "Manual research" box in a business's detail drawer to add evidence a human found on those sites.

## Known limitations
* Worker counts are only ever estimates (from page text or bay counts) and are labelled as such.
* Scoring/confidence weights are priors, not calibrated on outcomes.
* No demo video file is included; `DEMO_SCRIPT.md` provides the 2-minute recording sequence.
