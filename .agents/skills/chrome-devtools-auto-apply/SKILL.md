---
name: chrome-devtools-auto-apply
description: Interactively inspect and control live Chrome job application pages via Chrome DevTools Protocol (CDP), screenshots, React/DOM/Shadow-DOM state, and DevTools Console JS (`scripts/live_devtools_agent.py` + `live_chrome_*` MCP tools); fill Location (City) autocomplete, Legal Name, checkboxes, React-Select dropdowns (Gender, Hispanic/Latino, Race), fetch Gmail OTPs, and submit with read-back proof.
---

# Interactive Chrome DevTools Auto-Apply, Visual State & Gmail OTP (`chrome-devtools-auto-apply`)

Use this skill whenever applying to jobs in Chrome — both for automated batch runs (`scripts/04_prepare_and_autofill.py --mode auto-apply`) AND for **real-time, turn-by-turn interactive DevTools control** where the agent visually sees screenshots, inspects frontend React/Vue/DOM components + Console/Network telemetry, clicks dropdowns/checkboxes, edits HTML/JS directly in the DevTools Console, fetches Gmail OTPs, and submits.

## Mandatory Safety & Integrity Boundaries
1. **NEVER bypass CAPTCHAs or MFA** (reCAPTCHA, hCaptcha, Cloudflare Turnstile, Altcha). Pause (`CAPTCHA_PAUSED`) so the user completes verification in the visible Chrome window.
2. **Credential-Safe Career-Site Login (`job_userid` & `job_password`):** Sign-in on Workday/iCIMS/SuccessFactors/Oracle reads ONLY runtime OS environment variables `job_userid` and `job_password` via `live_chrome_login` / `attempt_portal_login()` — passwords are NEVER stored in Git, `candidate_profile.json`, logs, or LLM transcripts. Never auto-fill SSN, Aadhaar, PAN, passport, driver's license, bank/card numbers, or DOB.
3. **NEVER fabricate answers.** Ground every answer in git-ignored `config/candidate_profile.json` (`candidate`, `verified_application_answers`, `custom_qa_bank`). If a required question is missing or `REVIEW_REQUIRED`, ask the user and save their answer.
4. **ALWAYS verify every filled input, React-Select `.select__single-value`, checked checkbox, and uploaded resume via live DOM read-back + screenshot** before confirming `SUBMITTED_CONFIRMED`.

## Mode A — Interactive Live Chrome DevTools Control (Turn-by-Turn Visual + JS + HTML Editing)
Use the MCP tools (`live_chrome_open`, `live_chrome_state`, `live_chrome_screenshot`, `live_chrome_act`, `live_chrome_eval_js`, `live_chrome_auto_apply`, `fetch_gmail_verification_code`) OR the CLI (`scripts/live_devtools_agent.py`):

```bash
# 1. Open job URL in persistent isolated Chrome on CDP port 9222 (stays open across turns!)
python scripts/live_devtools_agent.py open --url "<direct_ats_url>"

# 2. Run upgraded reactive multi-pass auto-fill + Gmail OTP + Submit on the open tab:
python scripts/live_devtools_agent.py auto-apply --company "<Company>"

# 3. Inspect EVERY live DOM/React component (each stamped with data-ag-idx & data-ag-btn),
#    including React-Select .select__single-value, widget_kind, unanswered_required, visible_errors & <form> HTML:
python scripts/live_devtools_agent.py state

# 4. Capture a fresh PNG screenshot and visually inspect it with read_file:
python scripts/live_devtools_agent.py screenshot

# 5. Directly drive login, Autofill-with-Resume, multi-page Next, or ANY stubborn frontend widget:
python scripts/live_devtools_agent.py act --action login
python scripts/live_devtools_agent.py act --action autofill_resume
python scripts/live_devtools_agent.py act --action location --ag-idx 4 --value "Hyderabad, India"
python scripts/live_devtools_agent.py act --action fill --ag-idx 6 --value "Nalla Sanjay Reddy"
python scripts/live_devtools_agent.py act --action combobox --ag-idx 9 --value "Male"
python scripts/live_devtools_agent.py act --action combobox --ag-idx 10 --value "No"
python scripts/live_devtools_agent.py act --action combobox --ag-idx 11 --value "Asian (Indian)"
python scripts/live_devtools_agent.py act --action check --ag-idx 14
python scripts/live_devtools_agent.py act --action next_step
python scripts/live_devtools_agent.py act --action submit

# 6. Execute live JS directly in the Chrome DevTools Console (inspect React Fiber/Props or edit HTML directly):
python scripts/live_devtools_agent.py eval --js "document.querySelectorAll('[aria-invalid=true]').length"
```

### Interactive Recovery Loop (Observe -> Screenshot -> Act/JS -> Re-Verify -> Submit)
Whenever ANY field fails to fill or Submit shows validation errors:
1. Call **`live_chrome_state`** + **`live_chrome_screenshot`** (and view the PNG with `read_file`) to see the EXACT live state of the form, React-Select dropdowns, checkboxes, and red validation messages.
2. Target each remaining `unanswered_required` control by its exact **`ag_idx`**:
   - **`location_autocomplete`** (`Location (City)`) -> `live_chrome_act(action="location", ag_idx=..., value="Hyderabad, India")`
   - **`react_select` / `combobox`** (`Gender`, `Are you Hispanic/Latino?`, `Race`, `Veteran`, `Disability`, `Work Authorization`) -> `live_chrome_act(action="combobox", ag_idx=..., value=...)`
   - **`checkbox`** (`Acknowledgement`, `Privacy Policy`, `Consent`) -> `live_chrome_act(action="check", ag_idx=...)`
   - **`text` / `textarea`** (`Legal Name`, `Expected CTC`, custom questions) -> `live_chrome_act(action="fill", ag_idx=..., value=...)`
   - **Bespoke JS component / Shadow DOM / React state** -> `live_chrome_eval_js(js=...)` to inspect React props, dispatch native events, or edit HTML/DOM directly!
3. Re-run **`live_chrome_state`** to verify `unanswered_required == []` (including dynamically revealed fields like `Race` after `Hispanic/Latino = No`), call **`live_chrome_act(action="submit")`**, fetch Gmail OTP via **`fetch_gmail_verification_code`** if prompted, and verify `SUBMITTED_CONFIRMED` with a post-submit screenshot!

## Mode B — Batch Verified Auto-Apply & Amazon/Microsoft Profile Import
```bash
# Optional: import previous answers from your authenticated Amazon & Microsoft accounts:
python scripts/import_portal_answers.py --portals amazon,microsoft --also-scan-gmail

# Verify Gmail OTP backend:
python scripts/gmail_otp_reader.py --check-config

# Batch auto-apply top HIGH matches (auto-submit + Gmail OTP enabled by default):
python scripts/04_prepare_and_autofill.py --mode auto-apply --max-apply 5
```
