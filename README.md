<p align="center">
  <img src="./assets/logo.svg" alt="Job Apply Agent Workflow Logo" width="110" />
</p>

<h1 align="center">job-apply-agent-workflow</h1>

<p align="center">
  <strong>100% self-contained, local-first Google-Jobs-first multi-agent job application workflow — uses active Google Jobs Search as the exclusive default discovery engine, prioritizes direct company career/ATS links while retaining LinkedIn, Naukri, Indeed, Bullhorn, Instahyre &amp; Wellfound links, scores role relevance (0–100), sanitizes untrusted JDs, applies directly via LinkedIn Easy Apply, Naukri Recruiter Chatbot Drawer, Indeed Apply, Bullhorn &amp; external company career-site handoffs, inspects live DOM/JS via Chrome DevTools, retrieves Gmail verification codes, and verifies submissions with screenshot &amp; DOM proof.</strong>
</p>

<p align="center">
  <a href="https://github.com/NallaSanjayReddy/job-apply-agent-workflow/actions/workflows/ci.yml"><img src="https://github.com/NallaSanjayReddy/job-apply-agent-workflow/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Discovery-Google%20Jobs%20%2B%20600%2B%20Career%20Portals-4285F4?logo=google&logoColor=white" alt="Google Jobs + 600+ Career Portals" />
  <img src="https://img.shields.io/badge/Python-3.11%2B%20(Zero%20Core%20Deps)-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-Built--in%20Stdio%20Server-6366F1" alt="Built-in MCP Server" />
  <img src="https://img.shields.io/badge/Apply%20Engine-DevTools%20%2B%20Gmail%20OTP%20Auto--Apply-10B981" alt="DevTools + Gmail OTP Auto-Apply" />
</p>

---

## Why This Exists

Most job-search scripts rely on fragile external wrappers, scrape third-party aggregator redirects, hallucinate resume claims, or blindly auto-submit incomplete applications. **`job-apply-agent-workflow`** is a **completely independent, zero-external-repo Python codebase** powered by **active Google Jobs search** plus direct company career portals across four deterministic + agentic stages:

1. **Google Jobs Exclusive Default Discovery (`--source google`, `scripts/google_jobs_search.py`) + Optional Multi-Source Scrapers (`scripts/linkedin_jobs_search.py`, `scripts/naukri_jobs_search.py`, `scripts/scrapers/`, 831-company `config/companies_registry.json`)** — actively searches **Google Jobs** in Chrome via Playwright (attaching to live CDP port `9222` or launching isolated Chrome, plus optional `SERPAPI_API_KEY`) and extracts **every** `"Apply on ..."` link per job posting (direct company career sites, native ATS portals, LinkedIn, Naukri, Indeed, Bullhorn, Instahyre, Wellfound). Direct-site scraping (`--source portals`, `--source registry`, `--source linkedin`, `--source naukri`, `--source all`) remains available on demand.
2. **Direct-Employer-First Deduplication & Job-Board Link Retention (`scripts/02_dedupe_and_filter_ats.py`)** — strips UTM tracking parameters, drops spam/clickbait aggregators (`glassdoor.co.in`, `jooble.org`, `lensa.com`, `bebee.com`, `jobrapido.com`, etc.), gives direct employer & native ATS links highest priority (`greenhouse=100`, `lever=98`, `ashby=96`, `workday=94`, `bullhorn=91`, `smartrecruiters=90`, `company_career_site=88`, etc.), AND retains standalone **LinkedIn (`65`), Naukri (`64`), Indeed (`63`), Instahyre (`62`), and Wellfound (`61`)** job links from Google Jobs whenever no direct company link is listed.
3. **Explainable 0–100 SDE Job Role Matcher (`scripts/03_job_role_matcher.py`)** — scores every job across Title Fit, Weighted Technical Skill Overlap, Experience Band Alignment, Location Fit, and Direct ATS/Board Readiness; automatically excludes your current employer and irrelevant titles.
4. **Unified Direct ATS + Job-Board Apply Engine (`scripts/job_board_appliers.py`, `scripts/ats_autofill.py`, `scripts/04_prepare_and_autofill.py`, `scripts/live_devtools_agent.py`, `scripts/gmail_otp_reader.py`)** — applies directly on **LinkedIn Easy Apply** (multi-step modal + unfollow-company toggle + daily-limit & stagnation guards), **Naukri 1-Click & Recruiter Chatbot Drawer** (answers `.singleselect-radiobutton-container` radios & `div.textArea[contenteditable='true']` prompts strictly from `config/candidate_profile.json` + git-ignored `config/board_answers.json`), **Indeed Apply** (strict Cloudflare Turnstile/CAPTCHA pause), **Bullhorn Career Portals (`<novo-modal>`)**, **Instahyre**, and **Wellfound** — AND seamlessly hands off **LinkedIn External Apply**, **Naukri "Apply on company site"**, **Indeed "Apply on company site"**, and **Wellfound external redirects** directly into `scripts/ats_autofill.py` (Workday/Greenhouse/Lever/Ashby/Oracle/iCIMS multi-page wizards, `job_userid`/`job_password` env login, Autofill-with-Resume, and Gmail OTP). See **[docs/REFERENCE_REPOS_ANALYSIS.md](./docs/REFERENCE_REPOS_ANALYSIS.md)** for our security audit of the 14 reference repositories.
5. **Built-In Stdio MCP Server (`scripts/mcp_server.py`)** — exposes **23 stateless Eyes & Hands tools** including `search_google_jobs`, `manage_board_answers`, `search_linkedin_jobs`, `search_naukri_jobs`, `scrape_company_registry`, `discover_direct_jobs`, `score_job_relevance`, `list_high_matches`, `sanitize_job_posting`, `fetch_gmail_verification_code`, `live_chrome_login`, `generate_validated_apply_script`, and `live_chrome_*` directly to any MCP-compatible AI coding agent.

---

## End-to-End Architecture

```mermaid
flowchart LR
    subgraph S1["Stage 1 · Active Google Jobs & 600+ Company Portals"]
        GJ["Active Google Jobs Search<br/>scripts/google_jobs_search.py<br/>Isolated Chrome Playwright / SerpApi"]
        DP["600+ Company Scraper Suite (scripts/scrapers/)<br/>16 ATS APIs · 12 Big Tech/Unicorn Portals<br/>Universal Auto-ATS / JSON-LD / Next.js Scraper"]
    end

    subgraph S2["Stage 2 · Clean & Filter"]
        DD["02_dedupe_and_filter_ats.py<br/>Strip aggregators & UTM params<br/>Keep direct employer/ATS links"]
    end

    subgraph S3["Stage 3 · SDE Role Matcher"]
        JM["03_job_role_matcher.py<br/>0–100 Weighted Relevance Score<br/>HIGH ≥ 70 · MEDIUM · LOW · EXCLUDED"]
    end

    subgraph S4["Stage 4 · Guard, Tailor & Human-Reviewed Apply"]
        PG["posting_guard.py<br/>Strip hidden Unicode &<br/>flag prompt injections"]
        PK["Per-Job Prep Packets &<br/>Parallel AI Tailoring Workflow"]
        AF["ats_autofill.py (Playwright + CDP)<br/>Verified fields + resume + Gmail OTP<br/>(Auto-Submit + Proof Screenshots)"]
        TR["applications_tracker.md / .csv"]
    end

    DP --> DD
    GJ --> DD
    DD --> JM
    JM -->|HIGH ≥ 70| PG --> PK
    JM -->|HIGH ≥ 70| AF
    PK --> TR
    AF --> TR
```

---

## Quick Start (60 Seconds — Zero-Touch Personal PC Setup)

> **Moving to a personal PC?** See **[PERSONAL_PC_SETUP.md](./PERSONAL_PC_SETUP.md)** for the full zero-touch checklist (including live Chrome verification and Windows Restart + Wake-from-Sleep scheduling).

### 1. Clone & Run One-Command Bootstrap
```powershell
git clone https://github.com/NallaSanjayReddy/job-apply-agent-workflow.git
cd job-apply-agent-workflow

# Windows: creates .venv, installs Playwright + Chromium, wires all 7 skills + live MCP server, runs all tests & doctor.py
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1

# macOS / Linux:
# ./bootstrap.sh
```
*(Or without a `.venv`: `python scripts/setup.py --all`. Core direct-portal discovery, deduplication, role matching, sanitizer, and MCP server use Python 3.11+ stdlib only — run `python scripts/setup.py` without `--install-browser` for zero-dependency direct portals or `SERPAPI_API_KEY` Google Jobs JSON mode.)*

### 2. Customize Your Private Profile (Git-Ignored)
- Edit `config/candidate_profile.json` — set your skills, target titles, experience years, preferred locations, excluded companies (such as your current employer), and local resume path.
- Edit `config/search_queries.json` — customize `google_jobs_queries` (query, location, `days_ago`, `limit`) and direct company portals.

### 3. Run Active Google Jobs Discovery (Default Exclusive Mode) + Safe Dry-Run
```bash
# Default (--source google): searches Google Jobs exclusively (retains direct ATS + LinkedIn/Naukri/Indeed/Bullhorn/Instahyre/Wellfound!)
python scripts/run_pipeline.py --min-score 70 --mode dry-run --max-apply 10

# Ad-hoc Google Jobs search for any role & city (or target specific companies strictly via Google Jobs!)
python scripts/run_pipeline.py --source google --google-query "Senior Java Spring Boot Engineer" --google-location "Bengaluru, India" --days-ago 7 --google-limit 25 --mode dry-run
python scripts/run_pipeline.py --source google --companies "Stripe,Google,Uber,Microsoft,Razorpay" --min-score 70 --mode dry-run

# Or run the standalone Google Jobs engine directly:
python scripts/google_jobs_search.py --query "SDE 2 Java Kafka" --location "Hyderabad, India" --days-ago 7 --limit 25

# Optional secondary sources (only when explicitly requested):
python scripts/run_pipeline.py --source all --min-score 70 --mode dry-run --max-apply 10
python scripts/run_pipeline.py --source registry --priority-only --native-ats-only --registry-companies 50 --min-score 70 --mode dry-run

# Headless / restricted-browser fallback (optional): set SERPAPI_API_KEY and use --google-backend serpapi (or auto)
```

Review the generated outputs:
- `data/matched/match_report.md` — ranked 0–100 scorecard with direct Apply Portal links ([see sample](./examples/sample_match_report.md))
- `data/matched/packets/*.md` — per-job application prep packets + Mandatory Manual Review Checklist
- `data/matched/pending_queue.md` — pending HIGH-relevance checklist
- `data/matched/autofill_urls.txt` — direct Workday / Greenhouse / Lever / Ashby URLs
- `data/applications_tracker.md` & `.csv` — persistent tracker

### 4. Import Previous Amazon & Microsoft Answers + Run Autofill OR Verified Auto-Apply (+ Gmail OTP)
```bash
# Optional one-time import: sign in to Amazon Jobs & Microsoft Careers in isolated Chrome so your
# verified screening answers (work auth, sponsorship, relocation, notice, CTC, EEO, dates, custom Q&A)
# are harvested safely into git-ignored config/candidate_profile.json (secrets/IDs hard-redacted):
python scripts/import_portal_answers.py --portals amazon,microsoft --also-scan-gmail

# Default Verified Auto-Apply: Continuous Chrome DevTools (CDP) DOM/JS inspection,
# fills explicitly verified answers from config/candidate_profile.json (text, <select>, react-select,
# radio groups, verified consent checkboxes), automatically fetches Greenhouse 8-char / Workday
# verification codes from Gmail (official Antigravity `gmail` CLI or `.env.local`), and auto-submits:
python scripts/04_prepare_and_autofill.py --mode auto-apply --max-apply 5

# Optional review-only pause before Submit:
python scripts/04_prepare_and_autofill.py --mode autofill --no-submit --max-apply 5

# Inspect any live job portal's HTML/JS/Shadow-DOM/DevTools state directly:
python scripts/devtools_inspector.py --url "https://boards.greenhouse.io/..."

# Or simply open the top direct company career portals in browser tabs
python scripts/04_prepare_and_autofill.py --mode open-portals --max-apply 5
```
*(To enable automatic Gmail confirmation codes, copy `.env.example` → git-ignored `.env.local` with your `GMAIL_EMAIL` & `GMAIL_APP_PASSWORD`, or connect the official Antigravity Gmail plugin.)*

---

## SDE Job Role Matcher Scoring Rubric (0–100)

| Dimension | Max Points | What It Measures |
| :--- | :---: | :--- |
| **Title & Role Fit** | `28` | Alignment against configured SDE / Backend / Distributed Systems / AI target titles |
| **Core Technical Skill Overlap** | `42` | Word-boundary weighted match across title + JD (`Java`, `Spring Boot`, `Kafka`, `Redis`, `PostgreSQL`, `AWS`, `Kubernetes`, `Python`, `RAG`, `LangGraph`, `MCP`, etc.) |
| **Experience Band Fit** | `12` | Parsed JD years-of-experience floor vs. candidate experience window |
| **Location & Work-Mode Fit** | `10` | Preferred cities, country, or Remote/Hybrid alignment |
| **Direct ATS Readiness** | `8` | Bonus for directly autofillable ATS portals (`greenhouse`, `lever`, `ashby`, `workday`) |
| **Hard Exclusions** | `0` (`EXCLUDED`) | Current employer (`excluded_companies`) or irrelevant titles (`intern`, `sales`, `director`, etc.) |

---

## CLI Reference

```text
python scripts/run_pipeline.py
  --source {google,portals,registry,linkedin,naukri,all}  Discovery source (default: google — exclusive Google Jobs search; pass portals/registry/linkedin/naukri/all when explicitly needed)
  --google-backend {auto,chrome,serpapi}        Google Jobs engine (default: auto — Chrome Playwright first, optional SERPAPI_API_KEY fallback)
  --linkedin-backend {auto,guest,chrome}        LinkedIn Jobs engine (default: auto — public guest API first, Chrome fallback)
  --linkedin-url TEXT                           Optional pasted LinkedIn Jobs search or alert URL (preserves f_C, geoId, f_TPR)
  --no-naukri-recommended                       Skip Naukri Recommended Jobs page when running --source naukri / all
  --max-runtime INT                             Hard Stage 4 execution cap in seconds (default: 300 = 5 minutes)
  --google-query TEXT                           Optional single ad-hoc Google Jobs search query override
  --google-location TEXT                        Location for --google-query (e.g. "Bengaluru, India")
  --days-ago INT                                Recency window in days for --google-query (default: 7)
  --google-limit INT                            Max listings to extract for --google-query (default: 25)
  --companies TEXT                              Comma-separated target companies from config/companies_registry.json
  --registry-companies INT                      Scrape N companies from the 602-company registry (set 650 for all)
  --registry-category {all,big_tech,product,startup,service}
  --js-fallback                                 Render client-side SPA portals via Playwright when static HTML has 0 jobs
  --google-fallback                             Search Google Jobs automatically for SPA portals returning 0 jobs
  --min-score INT                               HIGH-relevance threshold (default: 70)
  --mode {dry-run,open-portals,autofill,auto-apply}  Stage 4 action (default: dry-run; auto-apply adds DevTools loop + Gmail OTP + verified Submit)
  --max-apply INT                               Max HIGH-relevance jobs queued per run (default: 10)
  --limit-per-board INT                         Max openings pulled per direct career portal (default: 40)
  --skip-discover                               Reuse existing data/raw/discovered_jobs.json
```

---

## Built-In Workspace Skills, Drop-In Plugin, ATS Resume Builder & MCP Server

Everything lives **inside this repository** (zero reliance on external workspace folders or global scratch directories):

- **Auto-Discovered Project Rules & 10 Skills (`AGENTS.md` + `.agents/`):** Opening this repository in Antigravity, Claude Code, Codex, or Gemini CLI automatically loads `AGENTS.md`, `.agents/rules/job-apply-guardrails.md`, and all 10 bundled skills:
  - **`agentic-interactive-apply`** *(PRIMARY)* — **Agent-First Brain + Hands workflow** where the AI agent itself inspects live DOM/React state & screenshots, reads exact dropdown options, reasons through every field (including custom company questions & conditional React fields), executes atomic/batched CDP actions or direct DevTools Console JS, fetches Gmail OTPs, submits, visually confirms, and logs to the tracker
  - **`dom-react-script-generator`** — validates live HTML5 constraints, JS frameworks, React Fiber/Props, Shadow DOM, and all 15+ DOM component types (dropboxes, boxes, switches, radios, text/date/number/contenteditable, sliders, multi-selects, uploads) via `scripts/dom_widget_driver.py` and generates audited, PII-free page scripts in `scripts/custom/` via `scripts/generate_validated_script.py`
  - `job-apply-workflow` (Google Jobs + 602-company portals + 0–100 matching)
  - `chrome-devtools-auto-apply` (continuous Chrome DevTools CDP/DOM/JS inspection + Gmail confirmation code lookup + verified Submit + recovery script loop)
  - `agent-script-builder` (commands the agent to scaffold, guardrail-audit, store, and execute interactive Chrome `playwright`/`selenium` & miscellaneous scripts inside `scripts/custom/` via `scripts/run_custom_task.py`)
  - `job-description-guard-and-match` (prompt-injection sanitizer + 0–100 matcher + anti-echo-trap tailoring)
  - `ats-resume-builder` (zero-dep `.docx` + `.txt` resume generator with Workday 2,000-char role cap check via `scripts/build_resume_docx.py`)
  - `naukri-apply-recommended`, `naukri-resume-refresh`, `naukri-profile-sync` (Naukri profile/apply suite + portable Windows logon/wake scheduler `scripts/run_scheduled_sync.ps1`)
- **Drop-In Plugin Bundle (`plugin/`):** Run `python scripts/setup.py --install-plugin` (or `--all`) on any machine to install all 10 skills, `rules/AGENTS.md`, and a live `mcp_config.json` wired to this clone's `scripts/mcp_server.py`.
- **Zero-Dependency Stdio MCP Server ([`scripts/mcp_server.py`](./scripts/mcp_server.py)):** Exposes 23 stateless Eyes & Hands tools (`search_google_jobs`, `manage_board_answers`, `search_linkedin_jobs`, `search_naukri_jobs`, `scrape_company_registry`, `discover_direct_jobs`, `score_job_relevance`, `list_high_matches`, `sanitize_job_posting`, `list_custom_scripts`, `fetch_gmail_verification_code`, `inspect_job_page_devtools`, `import_portal_application_answers`, `live_chrome_open`, `live_chrome_state`, `live_chrome_screenshot`, `live_chrome_login`, `live_chrome_act`, `live_chrome_batch_act`, `live_chrome_eval_js`, `live_chrome_auto_apply`, `generate_validated_apply_script`, `record_application_result`).
- **Parallel AI Tailoring Workflow ([`workflow/job_apply_agent_workflow.py`](./workflow/job_apply_agent_workflow.py)):** Native `run_workflow` script that runs Stages 1–3, sanitizes every JD via `scripts/posting_guard.py`, fans out parallel AI fit-evaluation agents, and writes `data/matched/ai_tailored_shortlist.md`.

---

## Repository Layout

```text
job-apply-agent-workflow/
├── AGENTS.md                                # Auto-loaded project rules & bundled skills index
├── PERSONAL_PC_SETUP.md                     # Zero-touch personal PC setup, verification & Antigravity handoff guide
├── bootstrap.ps1                            # Windows 1-command bootstrap (.venv + Playwright + plugin/MCP + tests + doctor)
├── bootstrap.sh                             # macOS/Linux 1-command bootstrap
├── .agents/
│   ├── rules/job-apply-guardrails.md        # Workspace safety & trust-boundary rules
│   └── skills/                              # 7 project-local skills (highest Antigravity priority)
│       ├── job-apply-workflow/SKILL.md
│       ├── agent-script-builder/SKILL.md
│       ├── job-description-guard-and-match/SKILL.md
│       ├── ats-resume-builder/SKILL.md
│       ├── naukri-apply-recommended/SKILL.md
│       ├── naukri-resume-refresh/SKILL.md
│       └── naukri-profile-sync/SKILL.md
├── .github/
│   ├── ISSUE_TEMPLATE/                      # Bug report & feature request templates
│   └── workflows/ci.yml                     # Cross-platform CI (Linux + Windows, Python 3.11–3.13)
├── assets/logo.svg                          # Vector project logo
├── config/
│   ├── candidate_profile.example.json       # Copy to candidate_profile.json (git-ignored)
│   ├── board_answers.example.json           # Copy to board_answers.json for Naukri chat & LinkedIn Easy Apply (git-ignored)
│   ├── resume_data.example.json             # Copy to resume_data.json for ATS .docx builder (git-ignored)
│   ├── naukri_preferences.example.md        # Copy to naukri_preferences.md (git-ignored)
│   ├── companies_registry.json              # 831 curated companies (382 priority, Big Tech, Product, Startups, Service) & ATS coords
│   └── search_queries.json                  # Google Jobs queries & direct career portals
├── docs/
│   └── REFERENCE_REPOS_ANALYSIS.md          # Security & DOM selector audit across 14 cloned reference GitHub repos
├── examples/sample_match_report.md          # Sample 0-100 scorecard output
├── plugin/                                  # Complete installable plugin bundle (plugin.json, rules/, 7 skills/, mcp_config)
├── requirements.txt                         # Playwright dependency for Chrome Google Jobs & autofill
├── scripts/
│   ├── setup.py                             # Initializes local configs, Playwright (--install-browser) & plugin (--install-plugin)
│   ├── doctor.py                            # Zero-dep preflight health check (Python, .venv, Playwright, Chrome, profile, MCP)
│   ├── build_resume_docx.py                 # Zero-dep ATS .docx/.txt resume builder (Workday 2,000-char role cap check)
│   ├── run_custom_task.py                   # Scaffolder, guardrail auditor & runner for agent scripts in scripts/custom/
│   ├── custom/                              # Project-local directory for agent-generated Chrome & misc scripts
│   │   ├── README.md
│   │   └── chrome_portal_template.py        # Reusable isolated-Chrome Playwright template (reuses ats_autofill)
│   ├── run_scheduled_sync.ps1               # Portable Windows logon/wake/scheduled sync runner
│   ├── google_jobs_search.py                # Active Google Jobs search engine (Chrome Playwright + SerpApi backend)
│   ├── linkedin_jobs_search.py              # LinkedIn Jobs discovery (public guest API + ATS redirect unwrap + Chrome)
│   ├── naukri_jobs_search.py                # Naukri.com Recommended & Search discovery (live Chrome CDP SPA JSON + DOM)
│   ├── scrapers/                            # Modular 600+ company career portal scraper suite
│   │   ├── ats_platforms.py                 # 16 native ATS scrapers (Workday, GH, Lever, Ashby, Oracle, Eightfold, etc.)
│   │   ├── company_portals.py               # 12 first-party portals (Microsoft, Uber, Google, Amazon, Apple, Atlassian, Groww, Flipkart, Myntra...)
│   │   ├── universal_scraper.py             # Auto-ATS detector + JSON-LD + __NEXT_DATA__ + HTML + Playwright JS fallback
│   │   └── scrape_all_companies.py          # Batch orchestrator across all 602 companies
│   ├── 01_discover_jobs.py                  # Stage 1: Active Google Jobs + direct portals + 602-company registry
│   ├── 02_dedupe_and_filter_ats.py          # Stage 2: Deduplicate & keep direct employer/ATS links
│   ├── 03_job_role_matcher.py               # Stage 3: Explainable 0-100 SDE Job Role Matcher
│   ├── 04_prepare_and_autofill.py           # Stage 4: Prep packets, verified tracker & safe autofill/opener
│   ├── ats_autofill.py                      # Multi-page wizard + env login + Autofill-with-Resume + Bullhorn + Gmail OTP
│   ├── job_board_appliers.py                # LinkedIn Easy Apply + Naukri Chatbot + Indeed/Instahyre/Wellfound + external career-site handoff
│   ├── dom_widget_driver.py                 # Universal driver for all 15+ DOM/React/ARIA widget components
│   ├── generate_validated_script.py         # Generates audited scripts/custom/<slug>.py from live HTML/JS/React state
│   ├── posting_guard.py                     # Hidden-Unicode & prompt-injection JD sanitizer
│   ├── mcp_server.py                        # Zero-dependency stdio MCP server
│   └── run_pipeline.py                      # Master CLI orchestrator
├── tests/
│   ├── test_pipeline.py                     # Automated unit & integration test suite
│   └── test_e2e_validation.py               # Local mock ATS server E2E validation (+ --live-browser Chrome mode)
├── workflow/job_apply_agent_workflow.py     # Native parallel multi-agent AI tailoring workflow
├── CODE_OF_CONDUCT.md
├── CONTRIBUTING.md
├── LICENSE                                  # MIT
└── SECURITY.md
```

---

## Safety & Responsible-Use Guardrails

- **Zero external repository dependencies** — every line of execution logic lives inside this repo and is auditable in minutes.
- **Never store passwords or API keys** in source or config files.
- **Isolated browser profile** (`~/.sde_job_agent_chrome_profile`) for optional Playwright Chrome runs.
- **Never bypass CAPTCHAs, consent screens, login protections, or organizational IT policies.**
- **Verified answers only (zero fabrication):** populate truthful screening answers in git-ignored `config/candidate_profile.json` (manually or via `scripts/import_portal_answers.py`); passwords, SSN, Aadhaar, PAN, passport, bank/card numbers, and DOB are never stored or auto-filled.

---

## Testing & End-to-End Validation

```bash
# 1. Unit & integration tests (Python stdlib only)
python tests/test_pipeline.py

# 2. Full End-to-End validation suite (local mock Greenhouse/Lever/Workday/iframe ATS server,
#    DOM read-back fill checks, sensitive-field exclusion, post-submit confirmation & tracker sync)
python tests/test_e2e_validation.py

# 3. Real Chrome / Playwright live E2E test against the local mock ATS server (safe — never touches real employers)
python tests/test_e2e_validation.py --live-browser
```

## License

[MIT](./LICENSE) © 2026 Nalla Sanjay Reddy
