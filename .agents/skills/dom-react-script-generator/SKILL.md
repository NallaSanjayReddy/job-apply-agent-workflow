---
name: dom-react-script-generator
description: Inspect any live job portal's HTML5 validation constraints, JavaScript frameworks, React Fiber/Props components, Shadow DOM, and ALL DOM widget types (dropboxes, checkboxes, toggle switches, radio groups, text/number/date/contenteditable boxes, sliders, multi-selects, file uploads), then generate, guardrail-audit, and execute a validated page-specific script in `scripts/custom/`.
---

# Validation-Driven DOM / JS / React Script Generator (`dom-react-script-generator`)

Use this skill whenever the agent needs to **validate a live web page's HTML, JavaScript, React components, Shadow DOM, and form widgets**, and then **generate a tailored, audited, runnable Python script in `scripts/custom/<slug>.py`** that handles **every DOM component on the page** cleanly.

---

## Supported DOM Component Matrix (All 15+ Widget Types)

Every control detected by `scripts/devtools_inspector.py` (`live_chrome_state`) is classified into one of these exact `widget_kind`s and handled with verified DOM read-back by `scripts/dom_widget_driver.py` (`interact_widget`) and `live_chrome_act`:

| Component Category | `widget_kind` | HTML / React / ARIA Patterns Supported | MCP `live_chrome_act` Action |
| :--- | :--- | :--- | :--- |
| **Text Box** | `text_box` | `<input type="text\|email\|tel\|url\|search">` (native + React controlled prototype setter) | `fill` |
| **Multi-line Box** | `textarea` | `<textarea>` (native + React controlled prototype setter) | `fill` |
| **Rich Text Box** | `contenteditable` | `[contenteditable="true"]`, `[role="textbox"]` | `contenteditable` |
| **Number Box** | `number_box` | `<input type="number">` (respects `min`/`max`/`step`, extracts numeric value) | `fill` / `auto_widget` |
| **Date Picker** | `date_picker` | `<input type="date\|month\|datetime-local">`, Workday `dateSection` | `date` |
| **Range Slider** | `range_slider` | `<input type="range">`, ARIA `[role="slider"]` | `slider` |
| **Native Dropbox** | `native_select` | `<select>` single (word-boundary & EEO semantic scoring) | `select` |
| **React / Custom Dropbox** | `react_select`, `custom_dropbox`, `combobox` | React-Select (`.select__control`), Material UI (`.MuiSelect-select`), Ant Design (`.ant-select-selector`), Radix UI, Workday `button[data-automation-id*="dropdown"]`, Oracle JET (`oj-select-single`), `[aria-haspopup="listbox"]` | `dropbox` / `combobox` |
| **Multi-Select Dropbox** | `multi_select_dropbox` | `<select multiple>`, `[aria-multiselectable="true"]`, React-Select multi-value tag chips | `multiselect` |
| **Location Autocomplete** | `location_autocomplete` | Google Places / Greenhouse / Workday async city autocomplete | `location` |
| **Checkbox (Box)** | `checkbox` | Native `<input type="checkbox">` (including styled/hidden) AND ARIA `[role="checkbox"]` | `check` / `uncheck` |
| **Toggle Switch** | `toggle_switch` | ARIA `[role="switch"]` (React / MUI / Radix boolean switches) | `switch` |
| **Radio Group / Pills** | `radio_group` | Native `<input type="radio">` in `<fieldset>` AND ARIA `[role="radio"]` / Ashby Yes-No segmented pills | `radio` |
| **File Upload** | `file_upload` | `<input type="file">` (resume / cover letter with filename read-back) | `upload` |
| **Portal Auth / OTP** | `password` / `is_otp_field` | Login via `job_userid`/`job_password` env vars (`live_chrome_login`); Gmail OTP (`fill_otp`) | `login` / `fill_otp` |

---

## 6-Step Validation -> Script Generation -> Execution Loop

### Step 1 — Validate Live HTML, JS, React Fiber & Shadow DOM
1. Open the target portal via `live_chrome_open(url="<url>")`.
2. Call `live_chrome_state()` AND `live_chrome_screenshot()` (view the PNG via `read_file`).
3. Inspect the validation telemetry returned for EVERY control:
   - `frameworks` (`react`, `react_select`, `mui`, `antd`, `radix_ui`, `workday_ui`, `oracle_jet`, `angular`, `vue`, `shadow_dom`)
   - `widget_summary` (exact count of each DOM component on the page)
   - Per-field `stable_selector`, `widget_kind`, `react_components` (from `__reactFiber$`), `react_prop_keys` (e.g. `onChange`, `value`, `options`, `isMulti`), `in_shadow_dom`, `constraints` (`required`, `pattern`, `min`, `max`, `maxlength`, `accept`), `options`, `aria_invalid`, and `validation_message`.

### Step 2 — Inspect Dynamic Dropbox Options & React Validation Logic
- For any `react_select`, `custom_dropbox`, or `multi_select_dropbox` whose options render lazily in a portal, call `live_chrome_act(action="list_options", ag_idx=N)` to retrieve the exact option strings.
- If a React form has custom JS validation (e.g., Yup/Zod/Formik/React-Hook-Form), inspect component props or state directly via `live_chrome_eval_js(...)`.

### Step 3 — Generate the Validated Script Inside `scripts/custom/`
Call the built-in MCP tool **`generate_validated_apply_script`** (or run the CLI directly):
```bash
# Directly from the open CDP Chrome tab (port 9222):
python scripts/generate_validated_script.py --from-live-tab --name <company>_apply --company "<Company>"

# Or from a saved DevTools snapshot:
python scripts/generate_validated_script.py --snapshot data/matched/dom_snapshots/live_state.json --name <company>_apply
```
What this generates in **`scripts/custom/<company>_apply.py`**:
- **Validated `VALIDATED_PAGE_META` & `VALIDATED_FIELD_PLAN`**: Binds each widget's deterministic `stable_selector`, fallback `ag_idx`, `widget_kind`, React component metadata, HTML5 constraints, and PII-free `config/candidate_profile.json` lookup path (ZERO hardcoded PII or passwords!).
- **Universal DOM Driver (`scripts/dom_widget_driver.py`)**: Executes every dropbox, checkbox, switch, radio, text/number/date/contenteditable box, slider, multi-select, and file upload with read-back verification.
- **Full Multi-Page, Login (`job_userid`/`job_password`), Autofill-with-Resume & Gmail OTP Flow**, bounded by the **5-minute (`300s`) hard execution cap**.
- **Automatic Guardrail Audit**: Runs `scripts/run_custom_task.py` (`py_compile`, repo-boundary confinement, zero CAPTCHA bypass / `verify=False`) and indexes the script in `scripts/custom/registry.json`.

### Step 4 — Resolve Any Unmapped Required Fields (Zero Fabrication)
- Check `unmapped_required` in the generator output.
- If any company-specific required question was marked `__REVIEW_REQUIRED__`, either answer it truthfully from the candidate's verified resume/profile (passing `explicit_plan` or editing `VALIDATED_FIELD_PLAN` in `scripts/custom/<slug>.py`), or ask the user via `ask_question` and save their answer into git-ignored `config/candidate_profile.json` (`custom_qa_bank`).

### Step 5 — Execute Through the Project Runner & Re-Validate Live State
```bash
python scripts/run_custom_task.py --run scripts/custom/<company>_apply.py -- --cdp-port 9222
```
- Re-inspect with `live_chrome_state()` + `live_chrome_screenshot()` (view with `read_file`).

### Step 6 — Patch & Re-Run Until Confirmed, Then Record
- If a bespoke React/Shadow-DOM component triggers `aria_invalid=true`, a visible validation banner, or a DevTools 4xx response, refine the exact widget entry or JS hook inside `scripts/custom/<company>_apply.py`, re-audit (`python scripts/run_custom_task.py --check scripts/custom/<company>_apply.py`), and re-run within the 5-minute budget.
- Once visually confirmed (`SUBMITTED_CONFIRMED`), log via `record_application_result(...)`.
