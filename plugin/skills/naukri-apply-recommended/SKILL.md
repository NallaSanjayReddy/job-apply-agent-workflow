---
name: naukri-apply-recommended
description: Review Naukri Recommended Jobs in the user's authenticated Chrome session, score matches against config/naukri_preferences.md, apply safely to approved Naukri 1-click roles, and log every application to data/naukri_applications.md.
---

# Naukri Apply Recommended Jobs (`naukri-apply-recommended`)

Apply to relevant jobs from the user's **Naukri Recommended Jobs** feed safely using their live Chrome session.

## Local State (Git-Ignored)
- Preferences: `config/naukri_preferences.md` (template: `config/naukri_preferences.example.md`)
- Application log: `data/naukri_applications.md`

## Step 1: Load Preferences
1. Read `config/naukri_preferences.md` (if absent, run `python scripts/setup.py` and ask the user to fill in their target roles, skills, locations, excluded companies, apply mode, and resume path — never store passwords).
2. Read `data/naukri_applications.md` if present to avoid duplicate applications.

## Step 2: Open Naukri Recommended Jobs via `browser` Subagent
Delegate to the `browser` subagent (`invoke_subagent` with `TypeName: "browser"`, `Role: "Naukri Job Applier"`):
- Navigate to `https://www.naukri.com/mnjuser/recommendedjobs`.
- If redirected to login or if an OTP/CAPTCHA appears, **pause immediately** so the user can complete it directly in Chrome, then resume the **same** browser subagent with `send_message`.
- Extract visible job cards (Title, Company, Experience, Salary, Location, Posted Age, Apply Type `Apply` vs `Apply on company site`, Already Applied status, Job URL).

## Step 3: Filter, Score & Confirm
1. Skip jobs already marked **Applied** on Naukri, already in `data/naukri_applications.md`, or matching `excluded_companies`.
2. Score remaining roles (`Strong Match` / `Partial Match` / `Skip`) with a concise reason.
3. If `apply_mode` is `Review shortlist before applying`, present the table and wait for explicit user approval before clicking Apply.

## Step 4: Apply Safely & Log Results
- Click Naukri's native **Apply** button only for approved 1-click jobs (skip `Apply on company site` redirects unless explicitly requested, and log their URLs for Stage 4 direct-portal autofill).
- If a recruiter chatbot/screening modal opens, answer **only** verified values from `config/naukri_preferences.md` (never answer `REVIEW_REQUIRED` or unseen questions — pause and ask the user).
- Stop immediately on any CAPTCHA or rate-limit warning.
- Append results to `data/naukri_applications.md`.

## Direct Chrome Script Mode (Playwright / Selenium in Project Space)
When running directly via interactive Python packages (e.g. `playwright` or `selenium`) instead of a built-in browser subagent, follow `agent-script-builder`: scaffold and store the script inside `scripts/custom/naukri_apply_chrome.py` via `python scripts/run_custom_task.py --scaffold naukri_apply_chrome --kind chrome-playwright` (or `chrome-selenium`), verify guardrails, and run it from the repo root via `python scripts/run_custom_task.py --run scripts/custom/naukri_apply_chrome.py`.
