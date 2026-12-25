# Reference GitHub Repositories Security Audit & Architecture Notes

All 14 user-requested reference repositories were cloned locally into the **git-ignored** `repos/` directory, inspected, and security-audited to extract safe, modern (2025/2026) DOM selector patterns and workflow ergonomics for `scripts/job_board_appliers.py` and `scripts/ats_autofill.py`.

> **License & Safety Hygiene:** No code was copied verbatim from GPL/AGPL repositories (`AutoApplyMax`, `ApplyPilot`, `EasyApplyBot`). All appliers in `scripts/job_board_appliers.py` and `scripts/ats_autofill.py` are original MIT-licensed Python implementations written from scratch using public DOM structure and ARIA/HTML selector patterns. Every CAPTCHA bypass, stealth/anti-bot evasion hack, hardcoded credential/cookie file, committed `.exe` driver binary, and blind/fabricated auto-submit pattern found in reference repos was **explicitly rejected**.

---

## 1. Repository Inventory & Security Audit

| # | Repository | License | Stack | Security Findings (Rejected) | Safe Patterns Adopted |
| :---: | :--- | :--- | :--- | :--- | :--- |
| 1 | `zapplyjobs/job-auto-apply` | Unspecified | TypeScript / Playwright | Blind auto-submit | Instahyre AngularJS modal (`[ng-controller="employerProfileModalCtrl"]`) & Wellfound React-Modal (`Apply on company website` external redirect detection, already-applied badge scoping, rate-limit detection). |
| 2 | `feder-cr/Jobs_Applier_AI_Agent` | MIT | Python | Plaintext credential YAML, blind LLM answers | Clean separation of job discovery, answer lookup, and application tracking. |
| 3 | `wodsuz/EasyApplyJobsBot` | Custom | Python / Selenium | Plaintext credentials, blind auto-submit | Structured `additionalQuestions` Q&A dictionary concept -> git-ignored `config/board_answers.json`. |
| 4 | `GodsScion/Auto_job_applier_linkedIn` | MIT | Python / Selenium | Stealth evasion, plaintext secrets, blind AI fallback | 2026 LinkedIn `#jobs-apply-button-id`, `.jobs-easy-apply-modal`, `.fb-dash-form-element`, stagnation guard (halt if two consecutive passes have the same unanswered required questions), `StoppedBeforeSubmit` vs `UnansweredQuestions` separation. |
| 5 | `Pickle-Pixel/ApplyPilot` | AGPL-3.0 | Python | **CAPTCHA bypass references** (strictly rejected), AGPL license (no code copied) | High-level pipeline & dashboard concept only. |
| 6 | `bullhorn/career-portal` | MIT | TypeScript / Angular | N/A (official OSS career portal) | Exact official Bullhorn Career Portal DOM selectors: `<novo-modal>`, `<novo-form>`, `firstName`, `lastName`, `email`, `phone`, `resume` file input, `.consent-form` privacy checkbox, `button[data-automation-id="apply-modal-save"]`, and success toast confirmation. |
| 7 | `lordzohar/Naukri-autoapply-bot` | Unspecified | Python / Selenium | Plaintext `.env` Naukri password login, Edge driver | Exact 2026 Naukri DOM selectors: `#company-site-button` (`Apply on company site` external redirect!), `#apply-button`, `#CUSTOM-FIRSTNAME`/`#CUSTOM-LASTNAME`, **Naukri Recruiter Chatbot Drawer** (`[id*='ChatbotContainer']`, `.chatbot_Drawer`, `.chatbot_ListItem.botItem .msg`, `.singleselect-radiobutton-container`, `.ssrc__radio`, `.ssrc__label`, `.chatbot_SendMessageContainer .textArea[contenteditable='true']`, `.sendMsg`), daily quota check, and fuzzy-matched verified Q&A persistence (`difflib`). |
| 8 | `jg-fisher/indeed-bot` | MIT | Python / Selenium | Committed `chromedriver.exe` binary (never executed), legacy Selenium | `#indeedApplyButtonContainer` concept & clean external redirect separation. |
| 9 | `NathanDuma/LinkedIn-Easy-Apply-Bot` | Unspecified | Python / Selenium | Blind auto-submit | Multi-step Next/Review/Submit progression & question-type handling. |
| 10 | `madingess/EasyApplyBot` | GPL-3.0 | Python / Selenium | GPL license (no code copied), blind auto-submit | General Easy Apply step-loop concepts only. |
| 11 | `jomacs/linkedIn_auto_jobs_applier_with_AI` | MIT | Python / Selenium | Plaintext credentials, blind GPT fabrication | `.jobs-easy-apply-form-section__grouping`, `.fb-text-selectable__option`, `.artdeco-inline-feedback--error` validation detection, unchecking `"Follow <company> to stay up to date"`, `answers.json` lookup pattern. |
| 12 | `Azoo92i/AutoApplyMax` | AGPL-3.0 | JS Chrome Ext | AGPL license (no code copied), blind auto-submit | Studied 2026 LinkedIn SDUI & Indeed DOM layout changes conceptually; zero code copied. |
| 13 | `naumov-alex/LinkedIn-AI-Job-Applier-Ultimate` | MIT | Python / Playwright | Plaintext secrets, blind LLM answering | Modern Playwright selectors for LinkedIn SDUI (`aria-label` Easy Apply scoping to avoid Similar Jobs cards, daily Easy Apply limit check, `linkedin.com/premium` redirect guard, `[data-testid="text-input-helper-text"]`) AND Indeed Apply (`div.ia-BasePage`, `button[data-testid='continue-button']`, `button[data-testid='ia-submitButton']`, resume radio/file-upload `data-testid`s, `div.ia-Questions-item`). |
| 14 | `sergebulaev/linkedin-skills` | MIT | Python / Markdown | N/A (LinkedIn skills & approval workflow) | Human-in-the-loop approval gate design (`lib/approval.py`). |

---

## 2. How This Shapes `job-apply-agent-workflow`

1. **Google Jobs Is the Exclusive Default Discovery Engine (`--source google`):**
   - `scripts/01_discover_jobs.py`, `scripts/run_pipeline.py`, `scripts/run_scheduled_sync.ps1`, and `workflow/job_apply_agent_workflow.py` all default to `--source google`.
   - `scripts/google_jobs_search.py` extracts **every** "Apply on ..." link per Google Jobs posting (direct company career sites, native ATS portals, LinkedIn, Naukri, Indeed, Bullhorn, Instahyre, Wellfound) and attaches to live CDP Chrome on port `9222` when open.
2. **Direct-Employer-First Priority Without Dropping Job Boards (`scripts/02_dedupe_and_filter_ats.py`):**
   - Direct ATS portals (`greenhouse=100`, `lever=98`, `ashby=96`, `workday=94`, `bullhorn=91`, `smartrecruiters=90`, `company_career_site=88`, etc.) **always outrank** job boards (`linkedin=65`, `naukri=64`, `indeed=63`, `instahyre=62`, `wellfound=61`) when Google Jobs lists both for the same role.
   - When Google Jobs lists **only** LinkedIn, Naukri, Indeed, Instahyre, or Wellfound, the posting is retained and routed to `scripts/job_board_appliers.py`. Low-value clickbait/spam aggregators (`glassdoor.co.in`, `jooble.org`, `lensa.com`, `bebee.com`, `jobrapido.com`, `whatjobs.com`, etc.) remain blocked.
3. **Seamless External Career-Site Handoff (`scripts/job_board_appliers.py` -> `scripts/ats_autofill.py`):**
   - **LinkedIn External Apply**, **Naukri "Apply on company site"**, **Indeed "Apply on company site"**, and **Wellfound "Apply on company website"** automatically follow the employer redirect into the target tab and hand off directly to `scripts/ats_autofill.py` (`process_application_tab`) — reusing the full DevTools DOM/React widget driver, `job_userid`/`job_password` env login, Autofill-with-Resume, multi-page wizard, and Gmail OTP confirmation loop!
4. **Native Job-Board Direct Apply With Hard Safety Boundaries:**
   - **LinkedIn Easy Apply:** Multi-step modal (`.jobs-easy-apply-modal`), verified answers from `config/candidate_profile.json` + git-ignored `config/board_answers.json`, optional unfollow-company, daily-limit & premium-redirect guards, stagnation guard, pause on unseen required questions (`NEEDS_HUMAN_INPUT`), and `--no-submit` manual-review stop before clicking `Submit application`.
   - **Naukri 1-Click & Recruiter Chatbot Drawer:** Detects `[id*='ChatbotContainer']` / `.chatbot_Drawer`, reads latest `.botItem .msg` question, answers `.singleselect-radiobutton-container` radios and `div.textArea[contenteditable='true']` text inputs strictly from verified answers, clicks `.sendMsg`, and pauses cleanly (`NEEDS_HUMAN_INPUT`) on any unseen question without fabricating.
   - **Indeed Apply & Bullhorn Career Portal:** Immediately pauses on Cloudflare Turnstile / CAPTCHA (`CAPTCHA_PAUSED`, never bypasses); fills verified fields on Indeed `div.ia-BasePage` and Bullhorn `<novo-modal>` (`data-automation-id="apply-modal-save"`).
