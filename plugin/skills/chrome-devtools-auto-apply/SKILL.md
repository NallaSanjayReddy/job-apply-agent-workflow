---
name: chrome-devtools-auto-apply
description: Continuously inspect live job application websites via Chrome DevTools (DOM, Shadow DOM, iframes, JS frameworks, console errors, network responses), fill verified profile answers, fetch Gmail confirmation/security codes (Greenhouse 8-char / Workday OTP), run generated scripts in scripts/custom/, and submit only after DOM read-back verification.
---

# Chrome DevTools Continuous Auto-Apply & Gmail OTP Loop (`chrome-devtools-auto-apply`)

Use this skill when the user wants end-to-end automated job application submission with live HTML/JS/DevTools inspection and automatic Gmail verification code retrieval.

## Mandatory Safety & Integrity Gates (NEVER Violated)
1. **NEVER bypass CAPTCHAs or anti-bot gates** (reCAPTCHA, hCaptcha, Cloudflare Turnstile, Altcha). On detection, pause immediately (`CAPTCHA_PAUSED`) so the user solves it in the visible Chrome window.
2. **NEVER fabricate screening answers.** Only fill answers explicitly verified in `config/candidate_profile.json` (`verified_application_answers`, never `"REVIEW_REQUIRED"`). If any required field has no verified answer, stop (`NEEDS_HUMAN_INPUT`), inspect the saved DOM snapshot, and ask the user.
3. **NEVER hardcode Gmail passwords or tokens in Git.** Read credentials only from git-ignored `.env.local` / environment variables (`GMAIL_EMAIL` + `GMAIL_APP_PASSWORD`, or `GMAIL_OAUTH_ACCESS_TOKEN`), or use the connected official Antigravity **Gmail plugin** (`antigravity-plugins-official/plugin/gmail`).
4. **ALWAYS verify every filled input and uploaded resume via DOM read-back** before advancing or submitting.

## Step 1: Verify Profile Answers & Gmail Confirmation Code Access
1. Confirm `config/candidate_profile.json` has truthful values under `verified_application_answers` (any value left as `REVIEW_REQUIRED` will pause safely instead of guessing).
2. Check Gmail OTP readiness:
   ```bash
   python scripts/gmail_otp_reader.py --check-config
   ```
   - Configure either `GMAIL_EMAIL` + `GMAIL_APP_PASSWORD` (Google Account App Password) or `GMAIL_OAUTH_ACCESS_TOKEN` in git-ignored `.env.local` (see `.env.example`), **or** connect the official Antigravity Gmail plugin so the agent can fetch confirmation codes directly.

## Step 2: Run Verified Auto-Apply with Continuous DevTools & Gmail OTP
```bash
# Run Stage 4 in opt-in verified auto-apply mode:
python scripts/04_prepare_and_autofill.py --mode auto-apply --max-apply 5

# Or run directly on specific URL(s):
python scripts/ats_autofill.py --url "<direct_ats_url>" --auto-submit
```
For every tab, `scripts/ats_autofill.py` + `scripts/devtools_inspector.py` automatically:
1. Attaches Chrome DevTools (`DevToolsMonitor` + CDP `Runtime`/`Log`/`Network`) and inspects live DOM + Shadow DOM + iframes + JS widgets.
2. Fills core profile fields, resume file upload, and explicitly verified screening answers — confirming every single value via live DOM read-back.
3. Saves structured HTML/JS/DevTools snapshots to `data/matched/dom_snapshots/` and proof screenshots to `data/matched/screenshots/`.
4. Advances multi-step wizards (`Next` / `Save & Continue`) and submits ONLY when `0` CAPTCHAs, `0` unanswered required fields, and `0` validation errors remain.
5. Detects pre-submit or post-submit email verification prompts (including Greenhouse's 8-box `security-input-0..7` widget and Workday 6-digit OTP), fetches the fresh code from Gmail via `scripts/gmail_otp_reader.py`, verifies read-back, and completes confirmation (`SUBMITTED_CONFIRMED`).

## Step 3: Continuous Agent Recovery Loop (Inspect HTML/JS -> Generate Script -> Run -> Confirm)
Whenever `data/matched/autofill_report.json` reports a job as `NEEDS_HUMAN_INPUT`, `VALIDATION_ERROR`, `NO_FORM_DETECTED`, or `OTP_REQUIRED`:
1. **Inspect the live DevTools snapshot** in `data/matched/dom_snapshots/<idx>_<site>_*.json` (or run `python scripts/devtools_inspector.py --url "<url>"` / MCP tool `inspect_job_page_devtools`) to review the exact `<form>` HTML excerpt, JS frameworks (`react_select`, `workday_ui`, Shadow DOM), console errors, failed 4xx/5xx XHR calls, and `unanswered_required` questions.
2. If any required screening question is missing from `config/candidate_profile.json`, ask the user for their real answer and save it to `config/candidate_profile.json`.
3. If the portal uses a custom JS widget (e.g., custom dropdown, Workday repeating section, Flipkart/Myntra/Swiggy SPA), follow `agent-script-builder`:
   - Scaffold a reusable script inside `scripts/custom/<company>_apply.py` (`python scripts/run_custom_task.py --scaffold <company>_apply --kind chrome-playwright`).
   - Reuse `scripts/ats_autofill.py`, `scripts/devtools_inspector.py`, and `scripts/gmail_otp_reader.py`.
   - Audit and run it inside the project space (`python scripts/run_custom_task.py --run scripts/custom/<company>_apply.py`).
4. Re-inspect DevTools state & `data/applications_tracker.md` until the role is verified `SUBMITTED_CONFIRMED` with screenshot & DOM/HTTP evidence.
