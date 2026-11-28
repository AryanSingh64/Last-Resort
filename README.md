# career-ops-unified

A single, working job-source registry built by merging three open-source
projects and **live-testing every source** so you can see what actually
returns jobs today.

It answers three questions:

1. **Which of my job sources actually work right now?** â€” every board is probed live.
2. **How many companies do I have?** â€” **43,142** employers across 19 ATS platforms, plus 47 India mass recruiters.
3. **Can I pull real postings from it?** â€” yes: `python scripts/scan.py` returns live jobs.

---

## What was combined

| Repo | What it contributed | Merged into |
|---|---|---|
| **[career-ops-hq/career-ops](https://github.com/career-ops-hq/career-ops)** | `employers/boards/*.ndjson` â€” **42,842** employer â†’ ATS â†’ board rows across 19 ATS platforms; provider/ATS URL rules | `data/companies.ndjson`, health checks |
| **[AnojSKunte/career-ops-india](https://github.com/AnojSKunte/career-ops-india)** | `portals/india.yml` â€” **255** curated Indian-company ATS entries; the 5-tier scraper design (ATS â†’ aggregator APIs â†’ RSS â†’ JobSpy â†’ stealth) | India subset, `portals/unified.yml` |
| **[ai-job-search-dev/ai-job-search](https://github.com/ai-job-search-dev/ai-job-search)** | portal-CLI model + `search-queries.md` search strategy (LinkedIn/Indeed/Naukri/Google `site:` queries) | `portals/unified.yml` search strategy |
| **this project** | India mass-recruiter / off-campus list (47 employers) + reconciliation of dead India slugs | `data/mass_recruiters.json`, `data/verified_india.json` |

### Final registry

- **43,142** de-duplicated companies (`data/companies.ndjson`)
- **328** India-flagged companies (`data/india_companies.json`)
- **31** India ATS boards verified live, **1,762** open jobs (`data/india_live_sources.json`)
- **47** India mass recruiters / off-campus employers (`data/mass_recruiters.json`)

---

## Test results â€” what works

Everything was probed with `scripts/test_sources.py` (public, zero-auth job
feeds). A source is **live** only if it returned HTTP 200 *and* at least one
open posting.

### India curated list (`portals/india.yml`)

| ATS | probed | live | gone (404) | notes |
|---|---|---|---|---|
| greenhouse | 92 | 12 | 80 | many slugs stale |
| lever | 74 | 11 | 63 | |
| ashby | 106 | 3 | 103 | |
| smartrecruiters | 4 | 4 | 0 | |
| workable / recruitee | 2 | 2 | 0 | |
| workday | 2 | 0 | 0 | 403 to plain HTTP (needs browser) |
| **mass recruiters (custom)** | 47 | 32 reachable | 1 | bespoke portals, not machine-readable |

> **Key finding:** only ~19 of the 255 curated Indian ATS entries still point at
> a live board â€” the rest are stale/aspirational slugs. `scripts/reconcile_india.py`
> repairs **14** of them by matching the company to its correct current board in
> the 43k global registry and re-verifying live (e.g. Razorpay's real board is
> `razorpaysoftwareprivatelimited`, Innovaccer is `workable/innovaccer-analytics`).

### Global registry sample (true random-ish sample of 30 boards per ATS)

| ATS | live (jobs>0) | total jobs | verdict |
|---|---|---|---|
| smartrecruiters | 30/30 | 1,499 | healthy |
| lever | 27/30 | 906 | healthy |
| workable | 30/30 | 662 | healthy |
| recruitee | 30/30 | 554 | healthy |
| ashby | 30/30 | 532 | healthy |
| pinpoint | 30/30 | 404 | healthy |
| greenhouse | 28/30 | 391 | healthy |
| breezy | 30/30 | 372 | healthy |
| personio | 24/30 | 186 | healthy |
| workday | 5/30 | 3,253 | 25 blocked (needs browser session) |
| teamtailor / jazzhr / join / rippling / applicantpro | reachable | â€” | HTML, needs per-ATS parser |
| successfactors / oraclecloud / phenom | reachable | â€” | custom/HTML |

Full detail: `data/source_status_india.json`, `data/source_status_sample.json`,
`data/INDIA_SOURCES.md`.

---

## Quickstart

```powershell
cd career-ops-unified
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 1. (re)build the merged registry from the three cloned repos
.\.venv\Scripts\python.exe scripts\build_registry.py

# 2. live-test the India sources  -> data/source_status_india.json
.\.venv\Scripts\python.exe scripts\test_sources.py --scope india

# 3. repair stale India slugs against the global registry
.\.venv\Scripts\python.exe scripts\reconcile_india.py

# 4. consolidate the "what works" dataset
.\.venv\Scripts\python.exe scripts\finalize_india.py

# 5. scan real open jobs from the verified boards
.\.venv\Scripts\python.exe scripts\scan.py --india
.\.venv\Scripts\python.exe scripts\scan.py --india --india-only --query "data analyst"
.\.venv\Scripts\python.exe scripts\scan.py --india --location bengaluru
```

`scan.py` writes `data/jobs.json` (one record per posting: company, title,
location, url, posted, ats, board).

---

## GUI (black & white web app)

A minimal Flask GUI pulls **internships and fresher roles** from every source at
once and hides companies that look like spam/scams.

```powershell
.\\.venv\\Scripts\\python.exe app.py            # -> http://127.0.0.1:5000
.\\.venv\\Scripts\\python.exe app.py --port 8000
```

Open the URL in a browser. Controls:

- **Role keyword** / **Location** — optional filters (blank = everything).
- **Sources** — India ATS boards, Wellfound, remote aggregators (Remotive /
  Arbeitnow / Himalayas), Instahyre / Cutshort (best effort).
- **India / remote only** — keep India, remote and "anywhere" locations.
- **Check companies online** — run a one-time web check for companies that are
  not already known/ATS-listed; results are cached for 30 days.
- **Show unverified companies** — off by default, so only vetted roles appear.
- **Max results**.

### How "fresher" is detected

Companies label early-career roles in many ways. `engine/fresher.py` recognises
intern, internship, trainee, apprentice, fresher, new grad, recent graduate,
graduate engineer/trainee, entry level, junior/Jr, early career, off-campus,
campus hire, GET, SDE-1/SDE I, Engineer I, Analyst I, Associate, management
trainee, probationary officer, article assistant, "0-1/0-2 years", "no prior
experience", etc. — and rejects senior titles that merely share a word
(senior, principal, staff, lead, head, director, VP, manager, 2+ years...).

### How scam / fake companies are filtered

1. **Pay-to-apply heuristics** (reliable, no network): postings asking for a
   registration/training/security fee, UPI/GPay/PhonePe payments, bank details,
   "guaranteed job", "no interview", data-entry/typing/captcha/ad-posting junk.
   These are always hidden and listed under "hidden as scam".
2. **Trust signals**: curated employers and big tech → `verified`; reputable ATS
   boards, Wellfound startups, or an official domain → `likely`.
3. **Online check** (best effort): companies with no other signal are searched
   once on Bing; a company is flagged only when results repeatedly pair it with
   explicit scam/fraud phrases. Verdicts are cached in
   `data/reputation_cache.json` for 30 days. Free search endpoints are noisy, so
   this is deliberately conservative — it will not hide a company on a single
   vague hit, and the reliable pay-to-apply rules do the heavy lifting.

Each result shows a **Check** badge: `verified`, `likely`, `clean` or
`unverified` (only shown if you enable "show unverified").

Other commands:

```powershell
# health-check a global sample of the 43k registry
.\.venv\Scripts\python.exe scripts\test_sources.py --scope sample --per-ats 30
# health-check everything (slow, ~43k requests)
.\.venv\Scripts\python.exe scripts\test_sources.py --scope all --concurrency 24
```

---

## Project layout

```
career-ops-unified/
â”œâ”€ data/
â”‚  â”œâ”€ companies.ndjson            full merged registry (43,142 rows)
â”‚  â”œâ”€ india_companies.json        India-flagged subset (328)
â”‚  â”œâ”€ mass_recruiters.json        India mass recruiters / off-campus (47)
â”‚  â”œâ”€ india_live_sources.json     India boards verified live (31) + recruiters
â”‚  â”œâ”€ verified_india.json         reconciled dead->live board fixes (14)
â”‚  â”œâ”€ source_status_india.json    raw India probe results
â”‚  â”œâ”€ source_status_sample.json   raw global-sample probe results
â”‚  â”œâ”€ INDIA_SOURCES.md            human-readable "what works" report
â”‚  â””â”€ registry_summary.json       counts by source / ATS / category
â”œâ”€ portals/
â”‚  â””â”€ unified.yml                 merged source map (ATS + aggregators + RSS +
â”‚                                 multi-board + recruiters + search queries)
â”œâ”€ scripts/
â”‚  â”œâ”€ build_registry.py           merge the 3 repos -> companies.ndjson
â”‚  â”œâ”€ test_sources.py             live-probe ATS feeds -> status reports
â”‚  â”œâ”€ reconcile_india.py          fix dead India slugs via global registry
â”‚  â”œâ”€ finalize_india.py           consolidate live India dataset
â”‚  â””â”€ scan.py                     pull real postings from verified boards
â””â”€ requirements.txt
```

### Company record schema (`data/companies.ndjson`)

```json
{
  "name": "Razorpay",
  "ats": "greenhouse",
  "board": "razorpaysoftwareprivatelimited",
  "region": null,
  "workday_host": null,
  "careers_url": "https://job-boards.greenhouse.io/razorpaysoftwareprivatelimited",
  "countries": ["IN"],
  "hq": "Bangalore",
  "tier": "1",
  "domain": "fintech",
  "source_repos": ["career-ops", "career-ops-india"],
  "category": "india-global-registry",
  "id": "greenhouse:razorpay"
}
```

`category` is one of `global`, `india-curated`, `india-global-registry`,
`india-mass-recruiter`.

---

## Caveats (read this)

- **Live â‰  correct identity.** The health check proves a board is open, not that
  it belongs to the company you expect. A few curated slugs are name collisions
  â€” e.g. `ashby/Bounce` is Bounce (the US luggage company), not India's Bounce
  micro-mobility. Use `--india-only` to drop non-India locations, and spot-check
  before applying.
- **Mass-recruiter portals are manual.** TCS NextStep, Infosys, Wipro, Cognizant,
  etc. run bespoke portals that are not machine-readable (and often block bots).
  They are listed with `machine_readable: false` for manual/assisted apply.
- **Workday is 403 to plain HTTP.** It needs a browser session / the project's
  `scan-dayforce`-style driver. It is included in the registry but not scanned by
  `scan.py` by default.
- **Respect the sources.** ATS public APIs are safe; Naukri/LinkedIn/Indeed
  stealth scrapers (Tier 4â€“5 in `portals/unified.yml`) carry ban risk and are
  personal-use only.
- **Registry freshness.** 42,842 of the global rows come from career-ops'
  community registry; the sample shows the major ATS platforms are healthy, but
  individual stale boards exist (career-ops retires them over time).

## Credits & licenses

- career-ops â€” see `../career-ops/LICENSE` (employer registry is CC BY 4.0).
- career-ops-india â€” MIT.
- ai-job-search â€” see `../ai-job-search/LICENSE`.
- This merge/registry/scanner code: MIT. Data retains the upstream licenses.


