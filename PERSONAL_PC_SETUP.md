# Personal PC Zero-Touch Setup Guide

Everything needed to run **`job-apply-agent-workflow`** (active Google Jobs Chrome search, 602-company career scrapers, 0–100 SDE matcher, verified Chrome ATS autofill, ATS `.docx` resume builder, Naukri skills, built-in MCP server, and wake/restart scheduler) is bundled inside this repository so Antigravity on your personal computer needs **zero manual wiring**.

---

## Prerequisites (Personal Machine)

1. **Python 3.11+** installed on `PATH` ([python.org](https://www.python.org/downloads/) — on Windows, tick **"Add python.exe to PATH"**).
2. **Google Chrome** installed (and unrestricted by corporate IT DevTools policies).
3. **Git** installed.

---

## Step 1 — Clone & Run the One-Command Bootstrap

### Windows (PowerShell)
```powershell
git clone https://github.com/NallaSanjayReddy/job-apply-agent-workflow.git
cd job-apply-agent-workflow

# Creates .venv, installs Playwright + Chromium, registers all 8 Antigravity skills + live MCP server,
# runs all unit & mock-ATS E2E tests, and runs scripts/doctor.py:
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1
```

*(Want to ALSO run the live Chrome mock-ATS verification AND register the Windows Restart + Wake-from-Sleep scheduler in one shot?)*
```powershell
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1 -RunLiveTest -RegisterTask -SyncMode all
```

### macOS / Linux
```bash
git clone https://github.com/NallaSanjayReddy/job-apply-agent-workflow.git
cd job-apply-agent-workflow
chmod +x ./bootstrap.sh
./bootstrap.sh --run-live-test
```

---

## Step 2 — Drop Your Private Resume & Profile (Git-Ignored, Never Committed)

The bootstrap creates four private local files from `.example` templates (all listed in `.gitignore`):
- `config/candidate_profile.json`
- `config/board_answers.json` *(verified Q&A for Naukri Recruiter Chatbot Drawer, LinkedIn Easy Apply & Indeed Apply)*
- `config/resume_data.json`
- `config/naukri_preferences.md`

1. Copy your `.docx` or `.pdf` resume into **`./resume/`** (for example: `resume\My_Resume.docx`), **or** fill `config/resume_data.json` and generate a fresh Workday-safe ATS `.docx` with:
   ```powershell
   .\.venv\Scripts\python.exe scripts\build_resume_docx.py
   ```
2. Edit **`config/candidate_profile.json`** with your real name, email, phone, LinkedIn, GitHub, target skills/roles, excluded companies (your current employer), and `candidate.resume_docx_path`.
3. **(Recommended for Auto-Apply) Import Your Verified Answers from Previous Amazon & Microsoft Applications:**
   ```powershell
   # Opens Amazon Jobs & Microsoft Careers in isolated Chrome — sign in directly (including MFA/CAPTCHA),
   # then press ENTER to harvest work authorization, visa sponsorship, relocation, notice, CTC, EEO self-ID,
   # work/education dates & custom Q&A (secrets/IDs are hard-redacted; saved only to git-ignored local JSON):
   .\.venv\Scripts\python.exe scripts\import_portal_answers.py --portals amazon,microsoft --also-scan-gmail
   ```
4. **Set Career-Site Login Env Vars & Verify Gmail OTP Backend** (Workday/iCIMS/SuccessFactors sign-in uses `job_userid` & `job_password` strictly in memory — never logged or exposed to AI transcripts; Oracle/JPMorgan/Greenhouse email PINs use official Antigravity `gmail` CLI or `.env.local`):
   ```powershell
   # Set once on your personal PC (restart terminal/Antigravity after setx):
   setx job_userid "your.email@gmail.com"
   setx job_password "your-career-portal-password"

   .\.venv\Scripts\python.exe scripts\gmail_otp_reader.py --check-config
   ```
5. *(Optional, for Naukri automation)* Edit **`config/naukri_preferences.md`**, open Chrome to `chrome://inspect/#remote-debugging` to enable remote debugging, and sign in to `https://www.naukri.com`.
6. Confirm everything is green:
   ```powershell
   .\.venv\Scripts\python.exe scripts\doctor.py --check-chrome
   ```

---

## Step 3 — Verify Real Chrome Autofill Safely (Zero Risk)

Before touching any real company career portal, verify Chrome launches, fills fields & uploads your resume, reads back DOM values, captures proof screenshots, and completes verified auto-submit + Gmail OTP against the built-in local mock ATS server:

```powershell
.\.venv\Scripts\python.exe tests\test_e2e_validation.py --live-browser
```

---

## Step 4 — Daily Run Commands

### A. Default Exclusive Google Jobs Search → Score → Apply Across Direct ATS & Job Boards (LinkedIn Easy Apply, Naukri Chatbot, Indeed, Bullhorn & External Redirects)
```powershell
# 1. Discover exclusively via Google Jobs (default --source google) & score 0-100 (dry-run)
.\.venv\Scripts\python.exe scripts\run_pipeline.py --google-backend chrome --min-score 70 --mode dry-run --max-apply 10

# Or target specific companies strictly through Google Jobs:
.\.venv\Scripts\python.exe scripts\run_pipeline.py --source google --companies "Stripe,Google,Uber,Microsoft,Razorpay" --min-score 70 --mode dry-run

# 2. Review data\matched\match_report.md, data\matched\packets\*.md, and fill any needed answers in config\board_answers.json

# 3a. Default Verified Auto-Apply (routes direct ATS + Bullhorn to ats_autofill.py, and LinkedIn Easy Apply / Naukri Recruiter Chatbot / Indeed / External Company-Site Redirects via job_board_appliers.py):
.\.venv\Scripts\python.exe scripts\04_prepare_and_autofill.py --mode auto-apply --max-apply 5

# 3b. Optional manual-review mode (pause before Submit):
.\.venv\Scripts\python.exe scripts\04_prepare_and_autofill.py --mode autofill --no-submit --max-apply 5
```

### B. One-Shot Ad-Hoc Google Jobs Search + Autofill
```powershell
.\.venv\Scripts\python.exe scripts\run_pipeline.py --source google --google-backend chrome --google-query "Senior Java Spring Boot Engineer" --google-location "Bengaluru, India" --days-ago 7 --google-limit 25 --min-score 70 --mode autofill --max-apply 5
```

### C. Target Specific Companies or All 382 Curated Priority Companies (831-Company Registry)
```powershell
# Scrape your 382 curated priority target companies (192 native zero-CAPTCHA ATS APIs first, in batches):
.\.venv\Scripts\python.exe scripts\run_pipeline.py --source registry --priority-only --native-ats-only --registry-companies 50 --registry-offset 0 --min-score 70 --mode dry-run

# Or scrape ALL 192 priority native-ATS companies in one go:
.\.venv\Scripts\python.exe scripts\scrapers\scrape_all_companies.py --priority-only --native-ats-only --max-companies 200 --workers 14 --timeout-budget 180

# Or target specific companies by name:
.\.venv\Scripts\python.exe scripts\run_pipeline.py --source registry --companies "Uber,Microsoft,Google,Amazon,Atlassian,Groww,Flipkart,Myntra,Razorpay,NVIDIA,Citi,Okta,Zscaler,Mastercard" --min-score 70 --mode dry-run
```

### D. Register Automatic Restart + Wake-from-Sleep Sync (Windows)
```powershell
# Pipeline + Naukri agent on restart (Logon) & wake from sleep (SessionUnlock), with a 6-hour cooldown:
powershell -ExecutionPolicy Bypass -File .\scripts\run_scheduled_sync.ps1 -RegisterTask -Mode all

# Test immediately anytime:
powershell -ExecutionPolicy Bypass -File .\scripts\run_scheduled_sync.ps1 -Mode pipeline -Force
```

---

## Step 5 — Zero-Work Antigravity Handoff (Agent-First Interactive Mode)

Open this cloned folder as your workspace in **Antigravity** on your personal PC. Because `AGENTS.md`, `.agents/rules/`, all 10 `.agents/skills/` (led by **`agentic-interactive-apply`** and **`dom-react-script-generator`**), and the installed `~/.gemini/config/plugins/job-apply-agent-workflow/` MCP server (22 stateless Eyes & Hands tools — including `search_google_jobs`, `search_linkedin_jobs`, `search_naukri_jobs`, `live_chrome_login`, `generate_validated_apply_script`, and `live_chrome_*`) auto-load automatically, you can simply tell Antigravity:

> *"Use `agentic-interactive-apply` to apply to my top 5 HIGH-relevance jobs yourself — inspect live DOM & screenshots, check dropdown options, fill every field including Location/Legal Name/EEO/Acknowledgement, fetch the Gmail verification code, submit, visually confirm, and log each application in the tracker."*
