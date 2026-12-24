---
trigger: always_on
description: Mandatory safety, trust-boundary, and verification rules for job-apply-agent-workflow.
---

# Job Apply Agent Workflow Workspace Guardrails

1. Auto-submit is enabled by default for verified applications (`--mode auto-apply` / `--mode autofill` / `scripts/ats_autofill.py`, with `--no-submit` optional for manual review).
2. Continuously inspect live pages via Chrome DevTools (`scripts/devtools_inspector.py`), fill verified profile & screening answers from git-ignored `config/candidate_profile.json`, fetch fresh Gmail verification/security codes via `scripts/gmail_otp_reader.py` (or official Gmail plugin), click Submit, and record proof screenshots + `SUBMITTED_CONFIRMED` evidence.
3. Never fabricate screening answers: use verified non-`REVIEW_REQUIRED` values from `config/candidate_profile.json` (`verified_application_answers` & `custom_qa_bank`, optionally imported from your own authenticated Amazon & Microsoft accounts via `scripts/import_portal_answers.py`), and NEVER store or auto-fill passwords, SSN, Aadhaar, PAN, passport, driver's license, bank/card numbers, or DOB.
4. Always sanitize employer-supplied job descriptions with `scripts/posting_guard.py` before LLM reasoning.
5. Never bypass CAPTCHAs (reCAPTCHA, hCaptcha, Cloudflare Turnstile, Altcha), login walls, rate limits, or organizational IT Group Policies. Pause cleanly for human completion.
6. Never commit private files (`config/candidate_profile.json`, `config/imported_portal_answers.json`, `config/resume_data.json`, `config/naukri_preferences.md`, `.env`, `.env.local`, `resume/`, `data/`).
7. **Interactive Chrome DevTools Visual/JS Control & Project-Space Script Directive:** Use `scripts/live_devtools_agent.py` (and `live_chrome_open`, `live_chrome_state`, `live_chrome_screenshot`, `live_chrome_act`, `live_chrome_eval_js`, `live_chrome_auto_apply` MCP tools) to visually inspect screenshots, read React/Vue/DOM components + console errors + HTML, click dropdowns/checkboxes, or edit HTML/JS directly whenever a form needs interactive completion. Whenever a custom portal or miscellaneous task needs a reusable script, ALWAYS create it inside `scripts/custom/<task_slug>.py` via `scripts/run_custom_task.py` — never leave scripts in external scratch/brain folders.
