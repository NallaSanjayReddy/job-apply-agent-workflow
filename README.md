<p align="center">
  <img src="./assets/logo.svg" alt="SDE Job Agent Workflow Logo" width="110" />
</p>

<h1 align="center">sde-job-agent-workflow</h1>

<p align="center">
  <strong>100% self-contained, local-first multi-agent workflow to discover direct company career portals, score SDE role relevance (0–100), sanitize untrusted job descriptions, generate tailored prep packets, and safely autofill repetitive ATS forms — while keeping final Submit strictly under your control.</strong>
</p>

<p align="center">
  <a href="https://github.com/NallaSanjayReddy/sde-job-agent-workflow/actions/workflows/ci.yml"><img src="https://github.com/NallaSanjayReddy/sde-job-agent-workflow/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B%20(Zero%20Core%20Deps)-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/MCP-Built--in%20Stdio%20Server-6366F1" alt="Built-in MCP Server" />
  <img src="https://img.shields.io/badge/Submit%20Policy-Human--in--the--Loop-10B981" alt="Human-in-the-Loop Submit" />
</p>

---

## Why This Exists

Most job-search scripts rely on fragile external wrappers, scrape third-party aggregator redirects, hallucinate resume claims, or blindly auto-submit incomplete applications. **`sde-job-agent-workflow`** is a **completely independent, zero-external-repo Python codebase** designed around four deterministic + agentic stages:

1. **Multi-Source Direct Career Portal Discovery (`scripts/01_discover_jobs.py`)** — queries public read-only JSON career endpoints directly across **Workday (CXS)**, **Greenhouse**, **Lever**, **Ashby**, **SmartRecruiters**, and **Amazon Jobs** (concurrent stdlib fetcher, zero CAPTCHA, zero login), plus an optional built-in Playwright Chrome adapter for Google Jobs using an isolated browser profile.
2. **Direct-ATS Deduplication & Link Filtering (`scripts/02_dedupe_and_filter_ats.py`)** — strips UTM tracking parameters, drops third-party job aggregators (Indeed, Glassdoor, ZipRecruiter, Jooble, etc.), and retains only direct employer career sites and ATS links (including embedded `?gh_jid=` Greenhouse links and direct `google.com/about/careers` links).
3. **Explainable 0–100 SDE Job Role Matcher (`scripts/03_job_role_matcher.py`)** — scores every direct job across Title Fit, Weighted Technical Skill Overlap, Experience Band Alignment, Location Fit, and Direct ATS Readiness; automatically excludes your current employer and irrelevant titles.
4. **Prompt-Injection Guard, Tailored Prep & Safe Autofill (`scripts/04_prepare_and_autofill.py`, `scripts/posting_guard.py`, `scripts/ats_autofill.py`)** — sanitizes untrusted JD text, writes per-job prep packets with a mandatory manual-review checklist, runs optional parallel AI tailoring agents (`workflow/sde_job_agent_workflow.py`), and fills only non-sensitive repetitive ATS fields — **always stopping before Submit**.
5. **Built-In Stdio MCP Server (`scripts/mcp_server.py`)** — exposes `discover_direct_jobs`, `score_job_relevance`, `list_high_matches`, and `sanitize_job_posting` directly to any MCP-compatible AI coding agent.

---

## End-to-End Architecture

```mermaid
flowchart LR
    subgraph S1["Stage 1 · Self-Contained Discovery"]
        DP["Direct Career Portal APIs<br/>Workday · Greenhouse · Lever<br/>Ashby · SmartRecruiters · Amazon"]
        GJ["Google Jobs (Optional)<br/>Isolated Chrome Playwright"]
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
        AF["ats_autofill.py (Playwright)<br/>Non-sensitive fields + resume upload<br/>(Never Clicks Submit)"]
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

## Quick Start (60 Seconds)

### 1. Clone & Initialize Local Config
The entire core pipeline (Stages 1–4 dry-run, direct portal discovery, role matching, prompt-injection sanitizer, and stdio MCP server) runs on **Python 3.11+ standard library only** — **zero pip installs required**:

```bash
git clone https://github.com/NallaSanjayReddy/sde-job-agent-workflow.git
cd sde-job-agent-workflow

# Creates git-ignored config/candidate_profile.json from the example template
python scripts/setup.py
```

### 2. Customize Your Private Profile (Git-Ignored)
- Edit `config/candidate_profile.json` — set your skills, target titles, experience years, preferred locations, excluded companies (such as your current employer), and local resume path.
- Edit `config/search_queries.json` — add or remove Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Amazon, or Google Jobs queries.

### 3. Run Your First Safe Dry-Run (Zero Browser Required)
```bash
python scripts/run_pipeline.py --source portals --min-score 70 --mode dry-run --max-apply 10
```

Review the generated outputs:
- `data/matched/match_report.md` — ranked 0–100 scorecard with direct Apply Portal links ([see sample](./examples/sample_match_report.md))
- `data/matched/packets/*.md` — per-job application prep packets + Mandatory Manual Review Checklist
- `data/matched/pending_queue.md` — pending HIGH-relevance checklist
- `data/matched/autofill_urls.txt` — direct Workday / Greenhouse / Lever / Ashby URLs
- `data/applications_tracker.md` & `.csv` — persistent tracker

### 4. Optional: Enable Google Jobs (Chrome) & Safe ATS Autofill
```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1   |   macOS/Linux: source .venv/bin/activate
pip install playwright && playwright install chromium

# Discover from both Google Jobs (isolated visible Chrome profile) + direct company portals
python scripts/run_pipeline.py --source all --min-score 70 --mode dry-run --max-apply 10

# Autofill repetitive non-sensitive ATS fields & upload resume (ALWAYS stops before Submit)
python scripts/04_prepare_and_autofill.py --mode autofill --max-apply 5

# Or simply open the top direct company career portals in browser tabs
python scripts/04_prepare_and_autofill.py --mode open-portals --max-apply 5
```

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
  --source {portals,google,all}                 Discovery source (default: all)
  --min-score INT                               HIGH-relevance threshold (default: 70)
  --mode {dry-run,open-portals,autofill}        Stage 4 action (default: dry-run — never auto-submits)
  --max-apply INT                               Max HIGH-relevance jobs queued per run (default: 10)
  --limit-per-board INT                         Max openings pulled per direct career portal (default: 40)
  --skip-discover                               Reuse existing data/raw/discovered_jobs.json
```

---

## Built-In MCP Server & Multi-Agent Plugin (`plugin/` & `workflow/`)

- **Zero-Dependency Stdio MCP Server ([`scripts/mcp_server.py`](./scripts/mcp_server.py)):** Run `python scripts/mcp_server.py` or drop [`plugin/`](./plugin/) into Antigravity, Claude Code, Codex, or Gemini CLI to expose `discover_direct_jobs`, `score_job_relevance`, `list_high_matches`, and `sanitize_job_posting`.
- **Parallel AI Tailoring Workflow ([`workflow/sde_job_agent_workflow.py`](./workflow/sde_job_agent_workflow.py)):** Native `run_workflow` script that runs Stages 1–3, sanitizes every JD via `scripts/posting_guard.py`, fans out parallel AI fit-evaluation & tailored-answer agents across your top HIGH-relevance roles, and writes `data/matched/ai_tailored_shortlist.md`.

---

## Repository Layout

```text
sde-job-agent-workflow/
├── .github/
│   ├── ISSUE_TEMPLATE/                      # Bug report & feature request templates
│   └── workflows/ci.yml                     # Cross-platform CI (Linux + Windows, Python 3.11–3.13)
├── assets/logo.svg                          # Vector project logo
├── config/
│   ├── candidate_profile.example.json       # Copy to candidate_profile.json (git-ignored)
│   └── search_queries.json                  # Direct career portals & Google Jobs queries
├── examples/sample_match_report.md          # Sample 0-100 scorecard output
├── plugin/                                  # Drop-in agent skill & MCP config bundle
├── scripts/
│   ├── setup.py                             # Initializes local git-ignored config & data dirs
│   ├── 01_discover_jobs.py                  # Stage 1: Direct career portal APIs + optional Google Jobs
│   ├── 02_dedupe_and_filter_ats.py          # Stage 2: Deduplicate & keep direct employer/ATS links
│   ├── 03_job_role_matcher.py               # Stage 3: Explainable 0-100 SDE Job Role Matcher
│   ├── 04_prepare_and_autofill.py           # Stage 4: Prep packets, tracker & safe autofill/opener
│   ├── ats_autofill.py                      # Safe Playwright autofill helper (never clicks Submit)
│   ├── posting_guard.py                     # Hidden-Unicode & prompt-injection JD sanitizer
│   ├── mcp_server.py                        # Zero-dependency stdio MCP server
│   └── run_pipeline.py                      # Master CLI orchestrator
├── tests/test_pipeline.py                   # Automated unit test suite
├── workflow/sde_job_agent_workflow.py       # Native parallel multi-agent AI tailoring workflow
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
- **Manual review before Submit:** always verify work authorization, visa sponsorship, salary/CTC, notice period, criminal history, relocation, education dates, and employment dates before clicking **Submit**.

---

## Testing

```bash
python tests/test_pipeline.py
```

## License

[MIT](./LICENSE) © 2026 Nalla Sanjay Reddy
