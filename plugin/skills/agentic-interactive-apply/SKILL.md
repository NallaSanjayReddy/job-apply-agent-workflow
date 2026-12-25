---
name: agentic-interactive-apply
description: PRIMARY agent-first interactive job application workflow where YOU (the AI agent) are the sole brain, form reader, answer reasoner, error recoverer, and verifier — while Python scripts and MCP tools act strictly as stateless Eyes & Hands (CDP DOM/React state, live screenshots, atomic/batched UI actions, DevTools Console JS, Gmail OTP lookup, and tracker logging). Use this skill whenever applying to any job in Chrome.
---

# Agentic Interactive Job Application Workflow (`agentic-interactive-apply`)

## Core Architecture Mandate: Agent = Brain, Scripts = Dumb Hands

**YOU (the AI agent) own 100% of the implementation, reasoning, state machine, and execution decisions.**

- **DO:** Drive every job application yourself in a live **Sense -> Think -> Act -> Verify** loop using stateless **Eyes** (`live_chrome_state`, `live_chrome_screenshot` + `read_file`, `list_options`, `live_chrome_eval_js`, `fetch_gmail_verification_code`) and stateless **Hands** (`live_chrome_open`, `live_chrome_batch_act`, `live_chrome_act`, `live_chrome_eval_js`, `record_application_result`).
- **DO NOT:** Hand control over to monolithic batch scripts (`scripts/04_prepare_and_autofill.py --mode auto-apply` or `scripts/ats_autofill.py`) to guess answers or blindly loop through forms! Static regex scripts cannot see custom React/Vue/Shadow-DOM widgets, interpret unusual company screening questions, read red validation banners, or adapt to dynamic frontend flows — **YOU CAN**.
- **NEVER act blind:** Always inspect BOTH structured DOM state (`live_chrome_state`) AND the rendered PNG screenshot (`live_chrome_screenshot` -> view with `read_file`) before filling, before submitting, and after submitting.
- **5-Minute (`300s`) Hard Time Budget:** Cap every auto-apply run / individual stuck job at **5 minutes (`300s`)** (`--max-runtime 300` / `max_runtime_s=300`, enforced automatically in `ats_autofill.py`, `04_prepare_and_autofill.py`, and `live_devtools_agent.py`). If a portal still isn't confirmed submitted after 5 minutes (e.g. broken SPA, missing OTP, slow site), stop retrying, capture a final screenshot, log `TIMED_OUT` via `record_application_result`, and move on or report cleanly to the user — never wait forever!
- **ALWAYS Google Chrome (or Playwright Chromium) — NEVER Microsoft Edge:** Never fall back to `msedge.exe` if port `9222` doesn't bind. Always open via `live_chrome_open` (`scripts/live_devtools_agent.py`), which binds `--remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 --remote-allow-origins=*`, handles `SingletonLock` early exits via `~/.sde_job_agent_cdp_profile`, and falls back strictly to Playwright Chromium.

---

## Stateless Eyes & Hands Reference

> Prefer calling the built-in MCP tools directly. Every MCP tool also has a 1-to-1 CLI fallback via `python scripts/live_devtools_agent.py ...` if MCP isn't connected.

| Role | MCP Tool (`scripts/mcp_server.py`) | CLI Hand Fallback | What It Gives YOU (the Agent) |
| :--- | :--- | :--- | :--- |
| **Memory** | `read_file` on `config/candidate_profile.json`, `config/board_answers.json` & resume / `manage_board_answers` | — | Verified candidate facts, `legal_name`, `address`, `work_experience`, `education`, `verified_application_answers`, `custom_qa_bank`, job-board Q&A (`board_answers.json`), `resume_docx_path` |
| **Discovery** | `search_google_jobs` *(primary default)* / `list_high_matches` / optional `search_linkedin_jobs`, `search_naukri_jobs`, `scrape_company_registry` | `scripts/01..03` (`--source google` default) | Raw job URLs & match scores primarily from Google Jobs (keeping direct ATS + LinkedIn/Naukri/Indeed/Bullhorn/Instahyre/Wellfound links; sanitize any JD text with `sanitize_job_posting` first) |
| **Eye: Open** | `live_chrome_open(url)` | `live_devtools_agent.py open --url <url>` | Opens/attaches persistent isolated Chrome (CDP port `9222`) that stays alive across all your turns |
| **Eye: DOM** | `live_chrome_state()` | `live_devtools_agent.py state` | Every control stamped `[data-ag-idx]`, `widget_kind`, `has_react_props`, `.select__single-value`, `[data-ag-btn]` buttons, `unanswered_required`, `visible_errors`, console/4xx/5xx telemetry & `<form>` HTML |
| **Eye: Vision** | `live_chrome_screenshot()` + `read_file` | `live_devtools_agent.py screenshot` | Fresh full-page PNG screenshot so YOU visually inspect dropdowns, checkboxes, banners & confirmation screens |
| **Eye: Dropdown** | `live_chrome_act(action="list_options", ag_idx=N)` | `live_devtools_agent.py act --action list_options --ag-idx N` | Opens a dropdown (`<select>`, React-Select, ARIA combobox) and returns the **exact option strings** so YOU pick the literal match |
| **Eye: Gmail** | `fetch_gmail_verification_code(company, ats_hint)` | `gmail_otp_reader.py --company <co>` | Polls the user's Gmail (official `gmail` plugin CLI primary, IMAP/REST fallback) for a fresh confirmation/security code or Oracle/JPMorgan 6-digit PIN |
| **Hand: Login** | `live_chrome_login(create_account_if_needed=True)` | `live_devtools_agent.py act --action login` | Signs into career portals (or creates a new Workday tenant account) using ONLY local OS env vars `job_userid` & `job_password` — **password never enters LLM context or logs** |
| **Hand: Batch** | `live_chrome_batch_act(actions=[...])` | `live_devtools_agent.py batch --actions-json ...` | Executes YOUR exact list of atomic actions across ALL 15+ DOM components (`fill`, `date`, `contenteditable`, `slider`, `location`, `combobox`, `dropbox`, `select`, `multiselect`, `check`, `uncheck`, `switch`, `radio`, `auto_widget`, `click`, `upload`, `login`, `autofill_resume`, `next_step`, `fill_otp`, `submit`) in one CDP pass + returns read-back, `wizard_progress` & fresh screenshot |
| **Hand: Single** | `live_chrome_act(action, ag_idx/ag_btn/selector, value)` | `live_devtools_agent.py act --action ...` | Executes ONE targeted atomic action on any DOM/React widget + returns immediate DOM read-back & multi-page state |
| **Hand: Script Gen** | `generate_validated_apply_script(name, company)` | `generate_validated_script.py --from-live-tab` | Generates & audits a reusable page-specific script in `scripts/custom/<slug>.py` directly from validated HTML/JS/React Fiber/Shadow DOM state (see `dom-react-script-generator`) |
| **Hand: DevTools JS** | `live_chrome_eval_js(js)` | `live_devtools_agent.py eval --js "..."` | Executes YOUR custom JavaScript directly in the Chrome DevTools Console to inspect React Fiber/Props, drive custom JS widgets, or edit DOM/HTML directly |
| **Hand: Tracker** | `record_application_result(...)` | `live_devtools_agent.py record ...` | Appends your verified `SUBMITTED_CONFIRMED` row + proof into `data/applications_tracker.csv` & `.md` |

---

## The Agent's 6-Phase Interactive Execution Loop

Execute this loop **yourself** for each target job:

### Phase 0 — Load Ground Truth & Multi-Source Discovery (Once Per Session)
1. Read `config/candidate_profile.json` (git-ignored) and `candidate.resume_txt_path` so you know every verified fact (name, `legal_name`, email, phone, Hyderabad/Telangana/India address, work & education dates, `verified_application_answers`, `custom_qa_bank`, and resume projects/metrics).
2. Read `data/applications_tracker.csv` (if present) and skip any URL already marked `SUBMITTED_CONFIRMED` so you never double-apply.
3. Confirm Gmail OTP readiness (`python scripts/gmail_otp_reader.py --check-config`).
4. **Discover fresh jobs via Google Jobs first** (`python scripts/run_pipeline.py --source google --mode dry-run` or `search_google_jobs(query=..., location=...)`) — which surfaces direct employer/ATS links (highest priority) plus LinkedIn, Naukri, Indeed, Bullhorn, Instahyre, and Wellfound postings. Optional direct sources (`search_linkedin_jobs`, `search_naukri_jobs`, `discover_direct_jobs`, `scrape_company_registry`) are available on demand. Score candidates via `score_job_relevance(...)` or `list_high_matches()`.

### Phase 1 — Open & Observe (Eyes First, Never Blind!)
1. Call `live_chrome_open(url="<direct_apply_url>")`.
2. Call `live_chrome_state()` AND `live_chrome_screenshot()`, then **view the screenshot via `read_file`** (`ImageOptions: {MediaResolution: "medium"}`).
3. **Portal-Specific Routing & Gate Checks:**
   - **LinkedIn (`linkedin.com/jobs/view/...`):** If the posting has an external `"Apply"` button (not Easy Apply), click it (or run `scripts/job_board_appliers.py`) to follow straight into the company's ATS/career site tab and run Phases 1–6 there. For native **LinkedIn Easy Apply**, click `Easy Apply`, answer verified screening questions from `candidate_profile.json` + `board_answers.json` (uncheck `"Follow company to stay up to date"`), pause on any unseen question (`manage_board_answers` to save user-approved answers), and step `Next` -> `Review` -> `Submit application`.
   - **Naukri (`naukri.com/job-listings-...`):** If the page shows `Applied`, skip and log. If the button is **`Apply on company site`** (`#company-site-button`), click it, switch to the newly opened company ATS tab (`live_chrome_state(tab_index=-1)`), and run Phases 1–6 there! For native **`Apply`**, if Naukri's **Recruiter Chatbot Drawer** (`[id*='ChatbotContainer']`, `.chatbot_Drawer`) opens, read `.botItem .msg`, answer `.singleselect-radiobutton-container` radios or `div.textArea[contenteditable='true']` prompts strictly from `candidate_profile.json` + `board_answers.json`, click `.sendMsg`, and pause cleanly on any unseen question (zero fabrication!).
   - **Indeed (`indeed.com` / `in.indeed.com`):** Immediately pause on any Cloudflare Turnstile / CAPTCHA gate (NEVER bypass!). For `"Apply on company site"`, follow to the employer portal; for Indeed Apply (`div.ia-BasePage`), fill verified fields + resume across `Continue` -> `Review` -> `Submit`.
   - **Bullhorn Career Portal (`bullhornstaffing.com` / `<novo-modal>`):** Fill `firstName`, `lastName`, `email`, `phone`, `resume`, privacy `.consent-form` checkbox, and click `button[data-automation-id="apply-modal-save"]`.
   - **Login / Sign-In Wall (`state["login_wall_detected"]` — Workday, iCIMS, SuccessFactors, etc.):** Call **`live_chrome_login(create_account_if_needed=True)`** (reads ONLY local OS env vars `job_userid` & `job_password` — password never enters chat or logs!). If env vars aren't configured or MFA/SSO blocks sign-in, pause and ask the user to sign in once in Chrome.
   - **Oracle Recruiting Cloud / JPMorgan Email-First Verification Gate (`state["email_gate_detected"]`):** Fill `Email` (`candidate.email` or `job_userid`), tick any consent checkbox, call `live_chrome_act(action="next_step")`, wait 2s, then call `fetch_gmail_verification_code(company="Oracle"|"JPMorgan", ats_hint="oracle")` -> `live_chrome_act(action="fill_otp", value=code)` -> click `Verify` to unlock the multi-page application!
   - **"Autofill with Resume" Splash (`state["autofill_resume_buttons"]` — Workday, Oracle, SmartRecruiters):** ALWAYS prefer calling **`live_chrome_act(action="autofill_resume")`** first! It clicks `Autofill with Resume` / `Use My Last Application`, uploads `candidate.resume_docx_path`, waits for parsing, and pre-populates Name, Work Experience & Education across subsequent pages — then YOU fill any missing/unparsed gaps!
   - **Overview page (no form yet)?** Find the `Apply` / `Apply Now` button in `state["apply_buttons"]`, click it via `live_chrome_act(action="click", ag_btn=...)`, then re-run `live_chrome_state()` + `live_chrome_screenshot()`.
   - **CAPTCHA / reCAPTCHA / hCaptcha / Turnstile / Altcha?** STOP immediately, show the user what is on screen, let them complete it in the open Chrome window, and resume on the exact same tab once they confirm. *(NEVER bypass CAPTCHAs.)*

### Phase 2 — Agent Reasoning: Plan Every Single Field Yourself
Inspect EVERY control in `state["fields"]` together with the screenshot:
1. **Inspect unknown dropdowns first:** For any `react_select` or `combobox` whose exact options aren't shown yet (e.g. `Gender`, `Are you Hispanic/Latino?`, `Race`, `Veteran`, `Disability`, `Work Authorization`, `How did you hear about us?`), call `live_chrome_act(action="list_options", ag_idx=N)` (or inspect via `live_chrome_eval_js`) so YOU choose the exact literal option text!
2. **Map every field truthfully from `candidate_profile.json` + resume:**
   - **Core identity:** `First Name`, `Last Name`, `Full Name`, `Legal Name` (`candidate.legal_name` or `candidate.full_name`), `Email`, `Phone`, `LinkedIn`, `GitHub`, `Portfolio/LeetCode`, `Resume` (`action="upload"` with `candidate.resume_docx_path`).
   - **Location autocomplete (`Location (City)`):** Use `action="location"` with `candidate.location` (e.g. `"Hyderabad, India"`) — verify the chosen autocomplete suggestion sticks in `.select__single-value` or `input.value`.
   - **EEO / Voluntary Self-ID:** Match the user's exact verified choices (e.g. `Gender -> Male` [never `Female`!], `Are you Hispanic/Latino? -> No`, `Race -> Asian (Not Hispanic or Latino)` / `Asian`, `Veteran -> I am not a protected veteran`, `Disability -> No, I do not have a disability`).
   - **Work Auth, Comp & Disclosures:** Use `verified_application_answers` (`work_authorization`, `visa_sponsorship_needed`, `current_ctc`, `expected_ctc`, `notice_period_days`, `willing_to_relocate`, `non_compete_agreement`, `background_check_consent`, `criminal_history_disclosure`). If a portal demands a single integer for CTC instead of a range (e.g. `15-20 LPA`), ask the user once and save it!
   - **Checkboxes (`Acknowledgement`, `Privacy Policy`, `Consent`):** Use `action="check"` ONLY when the user verified consent (`privacy_consent: "Yes"`).
   - **Open-ended / custom company questions ("Why do you want to join X?", "Describe a distributed systems challenge"):** YOU write a concise, authentic 2–3 sentence answer grounded strictly in the user's verified resume (zero fabrication, zero AI clichés).
   - **Unknown required question (not in profile or marked `REVIEW_REQUIRED`):** Ask the user directly (via `ask_question` or chat), persist their answer into git-ignored `config/candidate_profile.json` (`custom_qa_bank`), and continue.
   - **Hard redaction line:** NEVER ask for, store, or auto-fill passwords, SSN, Aadhaar, PAN, passport, driver's license, bank/card numbers, or Date of Birth.

### Phase 3 — Execute Your Action Plan via Stateless Hands
1. Send your explicit list of actions in one call via `live_chrome_batch_act(actions=[...], take_screenshot=True)`:
   ```json
   [
     {"action": "upload",   "ag_idx": 0,  "value": "C:\\path\\to\\Resume.docx"},
     {"action": "fill",     "ag_idx": 1,  "value": "Sanjay Reddy"},
     {"action": "fill",     "ag_idx": 2,  "value": "Nalla"},
     {"action": "location", "ag_idx": 5,  "value": "Hyderabad, India"},
     {"action": "fill",     "ag_idx": 6,  "value": "Nalla Sanjay Reddy"},
     {"action": "combobox", "ag_idx": 9,  "value": "Male"},
     {"action": "combobox", "ag_idx": 10, "value": "No"},
     {"action": "check",    "ag_idx": 14}
   ]
   ```
2. **Inspect the returned read-back AND view the new screenshot via `read_file`!**
3. **Whenever ANY widget ignored standard interaction** (custom React controlled input, stubborn React-Select portal, Shadow DOM widget, custom date picker, hidden styled checkbox): **YOU author and run direct Chrome DevTools Console JavaScript via `live_chrome_eval_js`**!

#### DevTools Console JS Recipes for Stubborn Frontend Components (`live_chrome_eval_js`)
- **React / Vue / Angular controlled `<input>` or `<textarea>`:**
  ```js
  () => {
    const el = document.querySelector('[data-ag-idx="6"]');
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, 'Nalla Sanjay Reddy');
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    el.dispatchEvent(new Event('blur', { bubbles: true }));
    return el.value;
  }
  ```
- **Styled / hidden React checkbox (`Acknowledgement` / `Consent`):**
  ```js
  () => {
    const el = document.querySelector('[data-ag-idx="14"]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'checked').set.call(el, true);
    el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return el.checked;
  }
  ```
- **Inspect React Props / Fiber & open dropdown options directly in DevTools:**
  ```js
  () => {
    const el = document.querySelector('[data-ag-idx="9"]');
    const rk = Object.keys(el).find(k => k.startsWith('__reactProps'));
    return { reactKey: rk, props: rk ? Object.keys(el[rk]) : [], options: [...document.querySelectorAll('[role="option"], .select__option')].map(o => o.innerText.trim()) };
  }
  ```
- **Direct HTML / attribute edit when a broken client-side constraint or hidden wrapper blocks interaction:**
  Inspect the element's HTML via `live_chrome_eval_js` and interact with its real component state cleanly (never alter employer server-side contracts or bypass CAPTCHAs).

### Phase 4 — Re-Observe Conditional Fields & Multi-Step Wizards
1. After every batch/JS action, check `unanswered_required` and `fields` in the returned state!
2. **Conditional React fields (CRITICAL):** For example, on Greenhouse, selecting `"No"` on `"Are you Hispanic/Latino?"` dynamically mounts `"Please identify your race *"`! Immediately fill the newly revealed field (`"Asian (Not Hispanic or Latino)"`) and re-verify!
3. **Multi-Page / Multi-Section Wizards (Workday, Oracle Recruiting Cloud, JPMorgan, Amazon, Microsoft, SmartRecruiters, LinkedIn Easy Apply):**
   - Check `state["wizard_progress"]` and `state["next_step_buttons"]`. Most career portals require filling **one section at a time** (`My Information -> My Experience -> Application Questions -> Voluntary Disclosures -> Self Identify -> Review -> Submit`).
   - Once the current section has `unanswered_required == []`, call **`live_chrome_act(action="next_step")`** (clicks `Save and Continue` / `Continue` / `Next` / `Review` and polls until the new section renders or a validation error appears).
   - Inspect the newly rendered section via `live_chrome_state()` + `live_chrome_screenshot()`, fill any unparsed/remaining fields, and repeat section-by-section until you reach the final `Submit` page (always staying within the 5-minute `300s` cap)!

### Phase 5 — Submit & Handle Gmail Verification / Security Code
1. Confirm `unanswered_required == []`, `visible_errors == []`, and visually verify the pre-submit screenshot via `read_file`.
2. **Pre-submit `"Send Verification Code"` button?** Click it, call `fetch_gmail_verification_code(company=..., ats_hint=..., lookback_seconds=120, timeout_s=90)`, enter the code with `live_chrome_act(action="fill_otp", value=code)`, click Verify, and re-observe.
3. Click Submit via `live_chrome_act(action="submit")` (or `live_chrome_act(action="click", ag_btn=...)`).
4. Call `live_chrome_state()` + `live_chrome_screenshot()` (view via `read_file`!):
   - **Post-submit Email Verification Code prompt (e.g. Greenhouse 8-box `security-input-0..7` or Workday 6-digit OTP)?**
     1. Call `fetch_gmail_verification_code(company=..., ats_hint=..., lookback_seconds=180, timeout_s=90)`.
     2. Call `live_chrome_act(action="fill_otp", value="<code_from_gmail>")` (verifies read-back across all 8 boxes or single input).
     3. If a `Verify Code` / `Submit Application` button is still visible, click it via `live_chrome_act(action="submit")` or `ag_btn`.
     4. Re-run `live_chrome_state()` + `live_chrome_screenshot()`!
   - **Validation error banner appeared?** Read the exact red error message from the screenshot + `visible_errors` + DevTools `failed_requests`, fix the exact field using `live_chrome_act` or `live_chrome_eval_js`, and submit again!

### Phase 6 — Visually Confirm & Record in Tracker
1. Confirm `Thank you for applying` / `Application submitted` / confirmation number in BOTH `live_chrome_state()` AND the post-submit PNG screenshot viewed with `read_file`.
2. Call `record_application_result(...)` with `status="SUBMITTED_CONFIRMED"`, verified field count, `resume_verified="YES"`, and the exact confirmation evidence + screenshot path.
3. Move cleanly to the next target job tab!

---

## Validation-Driven Script Generation (`dom-react-script-generator`)
Whenever YOU validate a portal's HTML, JavaScript, React Fiber components, and DOM widgets and want a reusable, audited script stored inside `scripts/custom/<slug>.py`, follow **`dom-react-script-generator`** and call `generate_validated_apply_script(...)` (uses `scripts/dom_widget_driver.py` for all dropboxes, checkboxes, switches, radios, text/date/number/contenteditable boxes, sliders, multi-selects, and uploads) — keeping **YOU (the agent)** as the decision-making brain at all times.
