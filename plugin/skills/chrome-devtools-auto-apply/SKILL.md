---
name: chrome-devtools-auto-apply
description: Import verified application answers from your authenticated Amazon Jobs & Microsoft Careers accounts, continuously inspect live job application websites via Chrome DevTools (DOM, Shadow DOM, iframes, JS frameworks, console errors, network responses), fetch Gmail confirmation/security codes (Greenhouse 8-char / Workday OTP), run generated scripts in scripts/custom/, and submit only after DOM read-back verification.
---

# Chrome DevTools Continuous Auto-Apply, Portal Answer Import & Gmail OTP (`chrome-devtools-auto-apply`)

Use this skill when the user wants end-to-end automated job application submission with:
1. Authenticated import of their own previously submitted screening answers from **Amazon Jobs** and **Microsoft Careers**,
2. Live HTML/JS/DevTools inspection across multi-widget ATS forms (`<input>`, `<select>`, ARIA `react-select` comboboxes, radio groups, consent checkboxes), and
3. Automatic Gmail verification/security code lookup + verified submission.

## Mandatory Safety & Integrity Gates (NEVER Violated)
1. **NEVER bypass CAPTCHAs, MFA, or login walls** (reCAPTCHA, hCaptcha, Cloudflare Turnstile, Altcha). On detection, pause immediately (`CAPTCHA_PAUSED` / `LOGIN_REQUIRED`) so the user authenticates or completes the challenge in the visible Chrome window.
2. **NEVER store or auto-fill secrets or government/financial IDs.** `scripts/import_portal_answers.py` and `scripts/ats_autofill.py` hard-redact passwords, cookies, tokens, SSN, Aadhaar, PAN, passport, driver's license, bank/card numbers, and Date of Birth.
3. **NEVER fabricate screening answers.** Only fill answers explicitly verified in git-ignored `config/candidate_profile.json` (`verified_application_answers` and `custom_qa_bank`, never `"REVIEW_REQUIRED"`). If any required field still has no verified answer, stop (`NEEDS_HUMAN_INPUT`), inspect the saved DOM snapshot, and ask the user.
4. **NEVER commit Gmail credentials or personal answers to Git.** Use the official Antigravity **Gmail plugin** (`gmail` CLI, auto-detected as Backend 1) or git-ignored `.env.local` (`GMAIL_EMAIL` + `GMAIL_APP_PASSWORD` / `GMAIL_OAUTH_ACCESS_TOKEN`).
5. **ALWAYS verify every filled input, selected option, radio/checkbox state, and uploaded resume via live DOM read-back** before advancing or submitting.

## Step 1: Import Your Verified Previous Answers from Amazon & Microsoft (Optional One-Time Setup)
```bash
# Opens Amazon Jobs & Microsoft Careers Action Center in visible isolated Chrome.
# Pause & sign in yourself (including MFA/CAPTCHA), then press ENTER to harvest
# work authorization, visa sponsorship, relocation, notice, CTC, EEO self-ID,
# work/education dates, and custom Q&A (secrets/IDs automatically redacted):
python scripts/import_portal_answers.py --portals amazon,microsoft --also-scan-gmail

# Preview diff without modifying config/candidate_profile.json first:
python scripts/import_portal_answers.py --portals amazon,microsoft --dry-run
```
- Audit output (git-ignored): `config/imported_portal_answers.json`
- Automatically backs up `config/candidate_profile.json` (`config/candidate_profile.backup.<timestamp>.json`, git-ignored) before filling empty / `"REVIEW_REQUIRED"` answers and updating `custom_qa_bank` + `imported_applied_history`.

## Step 2: Verify Gmail Confirmation Code Access
```bash
python scripts/gmail_otp_reader.py --check-config
```
- **Backend 1 (Zero-Config in Antigravity):** Official Antigravity Gmail plugin (`gmail` CLI on PATH, managed OAuth2).
- **Backend 2 / 3 (Standalone fallback):** `GMAIL_EMAIL` + `GMAIL_APP_PASSWORD` or `GMAIL_OAUTH_ACCESS_TOKEN` in git-ignored `.env.local` (see `.env.example`).

## Step 3: Run Verified Auto-Apply with Continuous DevTools & Gmail OTP
```bash
# Run Stage 4 in opt-in verified auto-apply mode:
python scripts/04_prepare_and_autofill.py --mode auto-apply --max-apply 5

# Or run directly on specific URL(s):
python scripts/ats_autofill.py --url "<direct_ats_url>" --auto-submit
```
For every tab, `scripts/ats_autofill.py` + `scripts/devtools_inspector.py` automatically:
1. Attaches Chrome DevTools (`DevToolsMonitor` + CDP `Runtime`/`Log`/`Network`) and inspects live DOM + Shadow DOM + iframes + JS widgets.
2. Fills core profile fields, resume upload, and explicitly verified screening answers across text inputs, `<select>`, ARIA `[role="combobox"]` (`react-select`), radio groups, and verified consent checkboxes — verifying every value via DOM read-back.
3. Saves structured HTML/JS/DevTools snapshots to `data/matched/dom_snapshots/` and proof screenshots to `data/matched/screenshots/`.
4. Handles pre-submit `"Send Verification Code"` triggers AND post-submit email verification prompts (including Greenhouse's 8-box `security-input-0..7` widget and Workday 6-digit OTP) via `scripts/gmail_otp_reader.py`, verifies read-back, advances multi-step wizards (`Next` / `Save & Continue`), and clicks final Submit **only** when `0` CAPTCHAs, `0` unanswered required fields, and `0` validation errors remain (`SUBMITTED_CONFIRMED`).

## Step 4: Continuous Agent Recovery Loop (Inspect HTML/JS -> Generate Script -> Run -> Confirm)
Whenever `data/matched/autofill_report.json` reports a job as `NEEDS_HUMAN_INPUT`, `VALIDATION_ERROR`, `NO_FORM_DETECTED`, or `OTP_REQUIRED`:
1. **Inspect the live DevTools snapshot** in `data/matched/dom_snapshots/<idx>_<site>_*.json` (or run `python scripts/devtools_inspector.py --url "<url>"` / MCP tool `inspect_job_page_devtools`) to review the exact `<form>` HTML excerpt, JS frameworks (`react_select`, `workday_ui`, Shadow DOM), console errors, failed 4xx/5xx XHR calls, and `unanswered_required` questions.
2. If any required screening question is missing from `config/candidate_profile.json`, ask the user for their real answer (or run `scripts/import_portal_answers.py`) and save it to git-ignored `config/candidate_profile.json`.
3. If the portal uses a custom JS widget (e.g., custom dropdown, Workday repeating section, Flipkart/Myntra/Swiggy SPA), follow `agent-script-builder`:
   - Scaffold a reusable script inside `scripts/custom/<company>_apply.py` (`python scripts/run_custom_task.py --scaffold <company>_apply --kind chrome-playwright`).
   - Reuse `scripts/ats_autofill.py`, `scripts/devtools_inspector.py`, and `scripts/gmail_otp_reader.py`.
   - Audit and run it inside the project space (`python scripts/run_custom_task.py --run scripts/custom/<company>_apply.py`).
4. Re-inspect DevTools state & `data/applications_tracker.md` until the role is verified `SUBMITTED_CONFIRMED` with screenshot & DOM/HTTP evidence.
