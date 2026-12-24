---
name: agent-script-builder
description: Command the agent to generate, audit, store, and execute reusable Python scripts inside scripts/custom/ (using Playwright, Selenium, BeautifulSoup, requests/httpx, etc.) whenever a direct Chrome interaction or miscellaneous job-workflow task is needed.
---

# Project-Local Agent Script Builder & Runner (`agent-script-builder`)

Use this skill whenever the user asks for **direct Chrome interaction** (custom career portals, client-rendered SPAs like Flipkart/Myntra/Swiggy/Zepto/PhonePe, custom multi-step ATS flows, Naukri Python automation) or **any miscellaneous job-search / parsing / export task** not already handled by `scripts/01..04`.

## Mandatory Rule: Store & Run Everything Inside This Project Space
- **NEVER** write task scripts to `.gemini/antigravity/brain/.../scratch/`, `%TEMP%`, or `/tmp/`.
- **ALWAYS** create and store the script inside `scripts/custom/<task_slug>.py` so it stays versioned, auditable, and reusable on any computer where this repo is cloned.

## Step 1: Choose the Best Interactive Package & Scaffold in Project Space
Pick the standard interactive package that fits the task (`playwright`, `selenium`, `beautifulsoup4`, `requests`, `httpx`, `lxml`, `openpyxl`, `pypdf`, etc.), and scaffold directly inside `scripts/custom/`:

```bash
# Direct Chrome via Playwright (reuses ats_autofill DOM read-back + post-submit confirmation!)
python scripts/run_custom_task.py --scaffold <task_slug> --kind chrome-playwright --description "<what it does>"

# Direct Chrome via Selenium
python scripts/run_custom_task.py --scaffold <task_slug> --kind chrome-selenium --description "<what it does>"

# Custom career-site scraper (reuses scripts/scrapers/common.py & universal_scraper.py)
python scripts/run_custom_task.py --scaffold <task_slug> --kind scraper --description "<what it does>"

# Miscellaneous parser / converter / report / automation script
python scripts/run_custom_task.py --scaffold <task_slug> --kind misc --description "<what it does>"
```

## Step 2: Implement Clean, Reusable, PII-Free Logic
Edit `scripts/custom/<task_slug>.py` to complete the user's task while enforcing all project guardrails:
1. Read personal details exclusively from git-ignored `config/` files (`config/candidate_profile.json`, `config/resume_data.json`, `config/naukri_preferences.md`) — never hardcode PII, passwords, or tokens.
2. For Chrome tasks, use the isolated profile (`~/.sde_job_agent_chrome_profile`), reuse `scripts/ats_autofill.py` (`process_application_tab`, `fill_page_safe`, `detect_submission_status`), `scripts/devtools_inspector.py`, and `scripts/gmail_otp_reader.py` for full verified filling, Gmail OTP lookup, and submission, and sanitize untrusted JD text with `scripts/posting_guard.py`.
3. Write runtime outputs under git-ignored `data/custom/`.
4. **Auto-submit IS allowed** when using verified answers from `config/candidate_profile.json` and DOM read-back verification. **Never** store/auto-fill passwords, SSN, Aadhaar, PAN, passport, bank/card numbers, or DOB, **never** disable TLS verification (`verify=False`), and **never** bypass CAPTCHAs, login walls, or corporate IT Group Policies.

## Step 3: Guardrail-Audit, Install Missing Packages (If Needed) & Run Inside Project Space
Execute through `scripts/run_custom_task.py` so syntax, repository-boundary confinement, and safety guardrails are verified automatically before execution:

```bash
python scripts/run_custom_task.py \
  --run scripts/custom/<task_slug>.py \
  --ensure-pkg playwright \
  --auto-install \
  -- --url "https://careers.example.com/jobs"
```
- View all stored project scripts anytime: `python scripts/run_custom_task.py --list` (or MCP tool `list_custom_scripts`).
- Verify outputs in `data/custom/` and logs in `data/logs/custom_tasks.log`.
