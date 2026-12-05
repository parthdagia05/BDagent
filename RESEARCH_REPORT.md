# Human Archive BD Agent: Technical Research Report (pre-implementation)

Date: 2026-12-04. Status: research only, no code written.

**Evidence labels:** **[V]** verified from a fetched official page (URL given) · **[F]** finding from a secondary source or partial read · **[R]** my recommendation · **[A]** assumption that still needs testing.

**Read this first: limits of this research.**
- The assessment brief was not in the project folder. This report relies on the task text you pasted. Check it against the real brief, especially any rules on the sheet format, what counts as "verified", and the allowed test channels.
- Four research passes ran. Some official pages returned 403/404 or redirects (Justdial ToU, Udyam, Lusha, RocketReach, Zauba, OpenCorporates, Foursquare docs). Those items are marked "could not confirm".
- The verification and scoring section (5–8) comes mostly from background knowledge. Only the Google Places `businessStatus` documentation was fetched. Its formulas are design priors, not sourced facts.
- **No business counts for garages in Hyderabad or Delhi NCR were found.** All discoverability ratings are assumptions until a 30-listing sample is pulled.

---

## 1. Recommended industry and sub-industry

**Recommendation: Repair & Servicing → independent multi-brand car garages/workshops** (with two-wheeler/EV service shops as a secondary segment in the same pipeline). Run Hyderabad and Delhi NCR in parallel.

**Runner-up: Industrial Manufacturing → CNC/machine shops and metal fabrication** (Jeedimetla, Balanagar, Cherlapally in Hyderabad; Okhla, Mayapuri, Faridabad, Bawana in NCR). Fall back to this if the garage sample test fails.

## 2. Why this market

| Criterion | Evidence | Label |
|---|---|---|
| Owner-run, fast approval | About 64% of India's car repair market is unorganised garages, 32% authorised dealers, 4% organised multi-brand (S&P Global Mobility, via https://www.autocarpro.in/feature/can-a-garage-earn-more-by-showing-you-the-bill-135892?amp=1) | [F] secondary, original report not opened |
| Corporate deals are slow | Urban Company and Pronto reportedly declined to work with Human Archive; MeitY scrutiny over worker consent/DPDP (https://techcrunch.com/2026/05/26/human-archive-taps-into-indias-services-startups-to-collect-data-for-physical-ai/) | [V] as reported by TechCrunch |
| Human Archive wants hands-on, object-manipulation work | Cap camera plus gloves/wrist cameras/IMUs; verticals named include home services, hotels, restaurants, quick commerce, construction, factories (TechCrunch above; https://inc42.com/startups/inside-human-archive-the-y-combinator-backed-startup-recording-indian-workers-to-train-the-worlds-robots/) | [V] as reported. Garages are not named in what I found, so that fit is **[A]** |
| Task richness | Engine, brake, suspension, electrical diagnostics, AC, dent/paint are varied, visible manual tasks | [R] |
| Discoverability | Garages are widely listed on Google Maps and Indian directories | [A], untested |
| Consent risk manageable | One owner can brief and consent a small crew | [R] |

**Why not the others (summary):**
- *Healthcare/Pharmacy, Scientific Labs, Deep Tech:* patient privacy, GMP/IP confidentiality and corporate approval chains make a 1–2 day deployment unlikely. Little contact data. [R]
- *Energy/Utilities:* utilities are slow. Solar installers are plausible but fewer, less structured. [R]
- *Construction/Hardware:* hands-on but informal, temporary sites, hard to verify. [R]
- *Mobile/electronics repair (Nehru Place, RP Road):* very hands-on, but tiny shops and customer-device privacy. Good to add later. [R]
- *Industrial manufacturing:* strong task richness and IndiaMART presence, but safety/IP concerns and slower approvals for larger units.

**Honest caveat:** the pick rests on the 64% unorganised-share figure and on assumed Maps/directory coverage. Neither is measured for Hyderabad/NCR. **First experiment (half a day):** pull 30 listings per segment per city and measure % with a phone, % with a website, % with a nameable owner, and % with 4+ workers. Switch to CNC/fabrication if garages score badly.

**Business-side facts about Human Archive:** raised $8.2M; claims 120+ partnerships, many not activated; worker pay about $1/hr base (TechCrunch, [V] as reported). **Pay to businesses is not public.** Rival rates of INR 250–400/hr were reported in one source ([F]). Do not quote a business rate in outreach.

## 3. Business discovery strategy

Use a funnel, not one source. Each stage should reduce uncertainty for the next.

1. **Seed (wide):** Google Places Text Search for "car repair / car workshop / garage / denting painting" per locality grid in each city, plus OpenStreetMap as a free cross-check.
2. **Cross-source existence check:** search-API lookups (Serper/Tavily/Exa) for each seed's name + locality to find a website, other directory pages, news.
3. **Fetch and extract:** read the shop's website/About/Contact pages with Firecrawl Free, Jina Reader or local Playwright. An LLM extracts structured fields with quoted spans.
4. **Decision-maker pass** on shortlisted candidates only (section 8).
5. **Verify, score, tag, rank** (sections 5–7).
6. **Manual review of the top 50.** A human confirms with a quick public-page check before the sheet is final.

Do **not** scrape Justdial, IndiaMART or LinkedIn (section 4). Use them as manual lookup aids at most.

## 4. Data sources and their actual capabilities

| Source | What it gives | Free tier / limits | Card | Restrictions | Use | Label |
|---|---|---|---|---|---|---|
| **Google Places API (New)** | Name, address, phone, website, hours, rating, reviews, `businessStatus` | Text Search Pro 5,000/mo free; Text Search Enterprise 1,000/mo; Place Details Pro 5,000/mo; Details Enterprise 1,000/mo; reviews need Enterprise+Atmosphere, 1,000/mo free. Billed at highest SKU of requested fields. Prices per 1k: $32 / $35 / $17 / $20 / $25 | Not stated on pricing page; assume yes **[A]** | Place IDs storable indefinitely; lat/lng cache max 30 days; bulk copying of names/addresses/reviews and derived content prohibited; attribution required (https://developers.google.com/maps/documentation/places/web-service/policies) | Primary seed and liveness signal | [V] https://developers.google.com/maps/billing-and-pricing/pricing |
| **OSM Nominatim / Overpass** | Geocoding; POIs with sparse phone/website | Nominatim 1 req/s, long jobs ~4/min, custom User-Agent, cache results. Main Overpass server for community use, not commercial | No | ODbL | Free seed and geo cross-check; coverage in India **not confirmed** | [V] https://operations.osmfoundation.org/policies/nominatim/ and https://wiki.openstreetmap.org/wiki/Overpass_API |
| **Foursquare Places** | POIs | Numbers conflict ($200/mo credit vs 10k free calls) | Unknown | Unknown | Skip unless a pilot shows value | [F] could not confirm |
| **Justdial** | Listings, phones | No public API found. robots.txt disallows `/api/`; ToU page 403 | n/a | Scraping high risk | Manual verification lookup only | [V] robots.txt; ToU [A] |
| **IndiaMART** | Supplier listings, contact names | No public search API; CRM API for existing users | n/a | ToU Section VI bars systematic retrieval to build a database without written permission | Manual lookup only. More relevant to the manufacturing runner-up | [V] https://www.indiamart.com/terms-of-use.html |
| **MCA master data / data.gov.in** | CIN, status, registered address; directors | Search is manual with captcha. A data.gov.in RoC-wise snapshot exists (about 3.67M companies, per a third-party listing) | No | Freshness unknown | Helps only for incorporated firms. **Most garages are proprietorships and will not appear** | [F] |
| **GST search, Udyam** | Legal-entity checks | GST: free search with captcha. Udyam: could not confirm | No | Captcha/ToS unclear | Manual spot-checks only | [F]/[A] |
| **Serper.dev** | Web + Maps results | 2,500 free queries; card requirement conflicting on its page | ? | Legality of its Maps data under Google terms unclear | Fast search/maps fallback | [V]/[A] https://serper.dev/ |
| **Tavily** | Search + extract | 1,000 credits/mo, no card | No | | Owner/website search | [V] https://docs.tavily.com/documentation/api-credits |
| **Exa** | Semantic search + contents | $10 credits, resets monthly, no payment method | No | | Finding people/pages | [V] https://exa.ai/pricing |
| **Brave Search API** | Web search | About $5/mo credit (homepage says up to $20) | Requested | | Alternate | [V] https://brave.com/search/api/ |
| **SerpAPI** | Google results | 250/mo | ? | | Too small | [V] https://serpapi.com/pricing |
| **Bing Search API** | | **Retired 11 Aug 2025** | | | Do not use | [V] https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement |
| **Firecrawl** | Page to markdown | Free 1,000 credits/mo; 2 concurrent, 10/min | No | | Website extraction | [V] https://www.firecrawl.dev/pricing |
| **Jina Reader** | Page to text | 10M free tokens per new key | No | | Extraction fallback | [V] https://jina.ai/reader/ |
| **Hunter** | Email finder/verify | 50 credits/mo | Unclear | India SME coverage doubtful | Verification only | [V] https://hunter.io/pricing |
| **Apollo** | Contacts | Free plan; API needs Custom plan | | | Not usable as an API | [V] https://www.apollo.io/pricing |
| **Snov, Lusha, RocketReach, Prospeo** | | Trial/unconfirmed | | | Skip | [F]/could not confirm |
| **LinkedIn** | Profiles | No scraping or automation allowed (User Agreement 8.2) | | | Manual lookup of public profiles only | [V] https://www.linkedin.com/legal/user-agreement |

**Which combination actually improves results [R]:**
- Google Places finds the businesses and gives status/phone/website. Google's terms limit bulk storage, so **store Place IDs and your own derived facts, and re-fetch on demand**. Check with the assessment brief whether the Sheet may contain names/addresses from Google. This is a real compliance question, not a footnote **[A]**.
- OSM and search APIs give **independent** existence evidence. Two Google-derived listings are not independent.
- The shop's own website is the best owner/contact source when it exists.
- Free sources will be thin on owner names for small garages. Plan for many "owner not identified" outcomes and a generic phone/WhatsApp channel. Measure the rate in the pilot.

## 5. Business verification methodology

**Design principle:** three-valued liveness (live / closed / unknown). Absence of evidence goes to *unknown*, never to *closed*.

**Evidence record (append-only, one row per claim) [R]:**
`evidence_id, entity_id, source, source_class, reliability (A–F + numeric), url, claim_type, claim_value, quote_span, observed_at, published_at (nullable), result (supports/contradicts/neutral), independence_group, extractor (rule or LLM+model), reason`.
Keep `observed_at` (when we fetched) separate from `published_at` (when the source says it was made or updated).

**Signal handling:**
- **Existence:** at least two *independent* groups (e.g. Google Place + own website, or Place + OSM). Directory pages syndicating the same data count once.
- **NAP consistency:** normalise phones to last 10 digits; name fuzzy match; geo distance bands. Never merge on name alone ("Sharma Auto" is not unique). Auto-merge only on phone + (name or geo). Send the middle band to review. [R]
- **Google `businessStatus`:** values OPERATIONAL, CLOSED_TEMPORARILY, CLOSED_PERMANENTLY, FUTURE_OPENING; `movedPlaceId` appears only for permanently closed places that moved. OPERATIONAL does not mean open now, and the docs do not say how status is determined. [V] https://developers.google.com/maps/documentation/places/web-service/reference/rest/v1/places
  - Treat CLOSED_PERMANENTLY as strong negative, but require a second signal or human check before rejecting. Follow `movedPlaceId` and re-resolve instead of dropping. [R]
  - Treat OPERATIONAL as weak positive. It is a default state. [R]
- **Reviews and owner replies:** recent ones are positive-only evidence. No reviews equals neutral. [R]
- **Website:** reachable, recent copyright/post dates, working contact form are positive; a dead domain is weakly negative (domains lapse for many reasons).
- **Social/news:** recent posts are positive. Absence is neutral.

**Decision tiers (refined from your draft) [R]:**

| Tier | Rule |
|---|---|
| **Reject** | Confirmed closed (CLOSED_PERMANENTLY plus a second signal, or confirmed unreachable/moved without successor), duplicate of a canonical record, wrong category, or no credible existence evidence |
| **High** | At least 2 independent existence groups, at least 1 fresh positive-activity signal, no contradiction, category confirmed from the shop's own content, at least 1 usable contact channel |
| **Medium** | Existence supported, either activity or contact evidence missing, no contradiction |
| **Needs review** | One source only, stale or inconsistent data, or contradictory signals. **Never auto-rejected for silence alone** |

## 6. Activity freshness and evidence scoring

Priors, not calibrated numbers **[A]**. Calibrate on labelled outcomes (calls connected, shops physically confirmed).

- Per-evidence weight: `w = R × F × C`
  - `R` = source reliability (A=0.9, B=0.75, C=0.6, D=0.4, E=0.2). Own website/owner reply high; third-party directory mid; unknown low.
  - `F = 0.5^(age_days / half_life)`, with half-lives: reviews 180d, website update 365d, directories 540d, Places status 120d, registry 730d.
  - `C` = consistency with other records, 0–1.
- Group evidence by independence group and take the max within a group, then combine across groups.
- `P_live = 1 − Π(1 − w_i)` over positive groups; `P_closed` the same over negative groups.
- Verdicts: "likely closed" if `P_closed ≥ 0.7` and above `P_live`; "verified active" if `P_live ≥ 0.6` and `P_closed` low; otherwise "unverified" with a stated confidence band. Missing evidence widens uncertainty, adds nothing to `P_closed`.
- Admiralty-style grading (separate source reliability and information credibility) and ICD-203-style confidence wording are the models for this. They are from background knowledge; I did not open the sources **[F]**.
- **Test (first week):** label about 100 garages by phone or visit and check how well "last review older than 12 months" predicts actual closure. India small-shop data may behave very differently from the priors.

## 7. Qualification and ranking model

**Use separate scores, not one number.** A single score hides why a lead ranks where it does, and the product requirement is explainability.

| Score | Inputs |
|---|---|
| **Recording Suitability** | Task variety and manual intensity (from services listed), estimated crew size, branches, workspace visibility. Crew size is mostly an *estimate*, so flag it |
| **Business Confidence** | `P_live`, number of independent groups, consistency, freshness |
| **Contact Accessibility** | Named decision-maker (verified/inferred/none), channel quality, phone/WhatsApp/email availability |
| **Deployment Feasibility** | Owner-run vs chain, single vs multi-site, likely approval complexity, any partnership-readiness signal from public pages |

**Ranking:** eligibility gates first (not rejected, at least one usable channel). Then a weighted sum, for example `0.35 Suitability + 0.25 Feasibility + 0.20 Contact + 0.20 Confidence`, with weights configurable. Show confidence next to the score. Weights are an initial guess **[A]**.

**"Why A above B":** compute per-dimension weighted deltas and template the top 2–3, each linked to evidence IDs. For example: "A above B mainly on Contact (+0.22: named owner on website vs none) and Confidence (+0.10: review 12 days ago vs unknown)". Because the sum is linear, this needs no LLM.

**Wording rule:** the sheet says "likelihood to engage is unknown until a response is received". Do not score "will agree". Say "approachable" at most.

## 8. Decision-maker discovery strategy

Prioritise the person who can approve, which in a garage is the **owner/proprietor or workshop manager**, not a distant director.

| Method | Reliability | Notes |
|---|---|---|
| Own website About/Contact | High | Quote the name and role |
| Google Business owner replies, signed ("– Rajesh, Owner") | Medium-high | Activity plus owner evidence |
| MCA/Udyam | Medium | Only for registered companies; proprietorships absent; captcha/ToS **[A]** |
| IndiaMART/Justdial contact names | Low-medium | Often an agent or salesperson. Manual look only. |
| LinkedIn via search snippet | Low | Weak SME coverage. No scraping |
| Email pattern inference | Low | Most Indian SMEs use Gmail or generic addresses. SMTP verification is often inconclusive |

**Contact labels:** *Verified* (named person plus role from a first-party page, or two independent agreeing sources), *Inferred* (single third-party source or pattern-derived, flagged as estimate), *Generic* (info@/reception, a channel not a person).

**Channel choice [A], to be tested in the pilot:**
- Garages/workshops: phone call and WhatsApp are the dominant business channels in India. Email works as a document follow-up.
- Larger or incorporated firms with their own domain: email plus phone.
- Cold WhatsApp requires recipient opt-in under Meta policy, and promotional calls fall under TRAI rules (see 11). The *prototype* should therefore draft phone/WhatsApp scripts for a human and only auto-send to test inboxes. [V] policy at https://whatsappbusiness.com/policy/

## 9. Technology comparison (checked 2026-12-04, free-tier limits)

| Need | Options (verified limits) | Pick for prototype |
|---|---|---|
| **LLM** | Gemini API: free on several Flash/Flash-Lite models, but **free-tier prompts may be used to improve Google products**, so no real prospect data (https://aistudio.google.com/docs/pricing). Anthropic: no free tier found, tiered limits. OpenRouter `:free`: 20 req/min, 50/day (1,000/day with $10 credit). Groq: free plan, limits only in console. Mistral: API returns 402 without credits, not free | Provider-neutral interface. Gemini Flash-Lite for public data, or a small paid Claude Haiku credit. OpenRouter as fallback |
| **Orchestration** | Plain Python state machine; LangGraph (OSS, checkpoints); n8n (license not verified); Temporal (OSS free; Cloud $150 credit for 90 days, card required) | Plain Python, with steps written so they can later be LangGraph nodes or Temporal activities |
| **Browser** | Playwright local, free. Browserbase free: 1 browser hour, too small. Apify: $5/mo, no card | Playwright |
| **Email** | Resend 100/day, 3,000/mo; Mailgun 100/day; Postmark 100/mo; SES sandbox 200/24h to verified addresses; Workspace Gmail 2,000/day (consumer Gmail not stated). Brevo not verified | Gmail (own test inboxes) or Resend |
| **Reply tracking** | Gmail `watch` needs Pub/Sub and a renewal at least every 7 days; polling threads is simpler | Poll Gmail API every few minutes; match by thread ID/In-Reply-To |
| **LinkedIn** | Automation violates User Agreement 8.2 and LinkedIn Help says tools risk account restriction (https://www.linkedin.com/help/linkedin/answer/a1341387) | Agent drafts connection note and DM; a human pastes and sends from a test account; log "sent manually" |
| **Scheduling** | GitHub Actions cron (min 5 min, can be delayed, disabled after 60 days idle on public repos); Cloudflare Workers (5 cron triggers free); Inngest 50k executions/mo; Trigger.dev $5 credit | A `due_followups` tick script, run by local cron or GitHub Actions |
| **Database** | SQLite; Supabase 500 MB (pauses after 1 week idle); Neon 1 GB permanent; Turso 5 GB | SQLite now, Postgres (Neon) later |
| **Sheets** | 300 reads / 300 writes per minute per project, 60 per user, no cost | Service account plus gspread batch append; treat Sheets as export only |
| **Hosting** | Render free sleeps after 15 min and free Postgres expires at 30 days; Railway $5 one-time trial; Fly $1 credit then card; Vercel Hobby for dashboards; HF Spaces needs paid plan for Docker | Run locally for the demo; Render for a shareable URL |
| **WhatsApp** | Cloud API test number exists; opt-in required; templates for business-initiated messages | Mock channel or opted-in test number only |

All URLs for this table are in the agent notes: pricing pages at provider domains (aistudio.google.com, openrouter.ai/docs/api-reference/limits, resend.com/pricing, mailgun.com/pricing, postmarkapp.com/pricing, docs.aws.amazon.com/ses, neon.com/pricing, turso.tech/pricing, supabase.com/pricing, render.com/docs/free, developers.google.com/workspace/sheets/api/limits). Re-check any figure before depending on it, because several pricing pages hide numbers in dashboards.

## 10. Recommended architecture

Provider interfaces (Python `Protocol`) selected by config, so a free provider can be swapped for a paid one without touching the core:

`DiscoveryProvider · SearchProvider · ExtractionProvider · EnrichmentProvider · LLMProvider · MailerProvider · StorageProvider · SheetsExporter`

**Core pipeline:** seed → resolve/dedupe → collect evidence → verify → enrich decision-maker → score (4 dimensions) → generate tags → rank → draft outreach → human approval gate → send to test inbox → poll replies → follow-up tick.

**Principles [R]:**
- Evidence table is the source of truth. Tags and scores are *derived* views.
- LLM only extracts (with verbatim quote spans, rejected if the quote is not in the fetched text) and drafts. It never decides liveness or contact validity.
- **Tags are deterministic rules over evidence**, each carrying `rule_id, evidence_ids, observed_at, confidence` and an `estimate` flag when inferred. "15–20 technicians" can only appear as an estimate with its basis (for example "photos show about N lifts" or "website says team of X"), never as a fact.
- Outreach state machine: new → drafted → approved → sent → replied / bounced / opted_out → followup_due → closed. A suppression list, a unique (lead, channel) constraint for duplicate prevention, and an append-only message log with thread IDs. Any reply or opt-out cancels pending follow-ups.
- **Safety rule:** the sender refuses any recipient not on an explicit test-recipient allowlist. This enforces the assessment's ban on messaging real businesses in code, not just in policy.

## 11. Expected bottlenecks and failure cases

- **Owner names for small garages will be mostly missing** from free sources. Expect many leads with a phone number and no named person. Measure the rate in the pilot **[A]**.
- **Google terms:** bulk storage and derived-content limits may conflict with a 50-row sheet of Maps-derived data. Confirm acceptable use. Mitigation: store Place IDs, re-fetch fields live, keep the sheet to facts you collected from the business's own site or that you verified yourself. **[A]**
- **Quota math:** Details Enterprise has only 1,000 free/month and reviews 1,000/month, which is enough for about 50 final leads but not for broad screening. Use Text Search Pro for the wide pass.
- **False "operational":** OPERATIONAL is a default, so stale listings pass. Cross-check with a second independent source and a recent-activity signal.
- **Duplicates:** shared mobile numbers across multiple shops of one owner. Handle via the multi-field merge rule.
- **Crew-size estimation** is weak from public data. Keep it flagged as an estimate.
- **Privacy/regulation:** DPDP Rules were notified 13 Nov 2025, with core duties reported to apply from about May 2027 **[F]** (https://www.scconline.com/blog/post/2025/12/26/digital-personal-data-protection-rules-2025-key-highlights/). Do not read that as permission: keep source and purpose per record, honour deletion and opt-out. TRAI DND rules apply to promotional calls/SMS **[F]**. Not legal advice. Human Archive itself faces consent scrutiny, so outreach copy must not overstate worker consent handling.
- **Free-tier fragility:** pricing pages change, free LLM prompts may be used for training (Gemini), sleeping hosts, GitHub cron drift.
- **Class of lead we cannot easily qualify:** shops with no web presence at all. They may be good leads that the agent will rank low on Confidence. Show them as "needs review", not rejected.

## 12. What can realistically be demonstrated in five days

1. Day 1: interfaces, SQLite schema, evidence table, Places seed for one city, LLM adapter plus a fake provider for tests.
2. Day 2: website fetch and LLM extraction with quote spans, dedupe, liveness model, tags.
3. Day 3: decision-maker pass, 4-dimension scoring, ranking explanations. Start the 50-lead manual review.
4. Day 4: email drafts, approval step, send to test inboxes, reply polling, follow-up tick, stop-on-reply and opt-out. LinkedIn drafts in a manual queue.
5. Day 5: Sheets export, end-to-end run, demo script, notes on limits.

**Honest scope:** with free tiers, 50 *well-evidenced* leads across two cities is plausible only with a human review step. Prefer fewer, solid leads over padded rows. Flag the rest as "needs review".

## 13. What to upgrade for production

Paid or licensed place data with clear storage rights; a contact-enrichment provider validated for India; a managed job runner (Inngest/Temporal) instead of cron; Postgres; a proper sending domain with SPF/DKIM/DMARC; WhatsApp Business API with opt-in flow; consent and suppression management; legal review for DPDP/TRAI; calibration of weights using outcome data; monitoring and per-source cost tracking.

## 14. Recommended implementation sequence

1. **Pilot before building (half day):** 30 garage listings per city, measure phone/website/owner/crew rates. Decide garages vs CNC.
2. Confirm in the real brief what the Sheet must contain, and confirm Google-data usage.
3. Evidence schema and liveness model.
4. Discovery and dedupe.
5. Extraction and tags.
6. Scoring and explanations.
7. Outreach, allowlist, reply tracking, follow-ups.
8. Export and demo.
9. Label about 100 shops to calibrate priors, then reuse for another industry or city by changing config (category keywords, task-richness rubric, locality grid).

## Sources by section
- Human Archive: https://techcrunch.com/2026/05/26/human-archive-taps-into-indias-services-startups-to-collect-data-for-physical-ai/ · https://inc42.com/startups/inside-human-archive-the-y-combinator-backed-startup-recording-indian-workers-to-train-the-worlds-robots/ · https://huggingface.co/datasets/humanarchive/HA-Ego-Samples/blob/main/README.md
- Market: https://www.autocarpro.in/feature/can-a-garage-earn-more-by-showing-you-the-bill-135892?amp=1 · https://www.kenresearch.com/industry-reports/india-multi-brand-car-service-market.md (secondary) · https://www.thenewsminute.com/telangana/why-hyderabads-it-household-repair-shops-have-become-bad-at-fixing-your-devices-study · https://www.niir.org/industries/telangana/ (secondary, unverified)
- Google: https://developers.google.com/maps/billing-and-pricing/pricing · https://developers.google.com/maps/documentation/places/web-service/data-fields · https://developers.google.com/maps/documentation/places/web-service/policies · https://developers.google.com/maps/documentation/places/web-service/reference/rest/v1/places
- Others as listed inline in sections 4 and 9.
