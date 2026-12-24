---
trigger: always_on
description: Mandatory safety, trust-boundary, and verification rules for job-apply-agent-workflow.
---

# Job Apply Agent Workflow Workspace Guardrails

1. **Agent = Brain, Scripts = Stateless Hands (PRIMARY RULE):** When applying to jobs, follow `agentic-interactive-apply` — YOU (the agent) own all form reasoning, field mapping, conditional-field handling, error recovery, Gmail OTP timing, and visual verification using stateless MCP Eyes & Hands (`live_chrome_open`, `live_chrome_state`, `live_chrome_screenshot` + `read_file`, `list_options`, `live_chrome_batch_act`, `live_chrome_act`, `live_chrome_eval_js`, `fetch_gmail_verification_code`, `record_application_result`). Do NOT blindly offload form reasoning to black-box batch scripts; auto-submit is enabled once YOU verify the live page state.
2. Always observe BOTH structured DOM/React state (`live_chrome_state`) and a live PNG screenshot (`live_chrome_screenshot` viewed via `read_file`) before filling, before submitting, and after submitting. Use `live_chrome_eval_js` directly in Chrome DevTools Console whenever a stubborn frontend component needs React state or DOM/HTML manipulation.
3. Never fabricate screening answers: use verified non-`REVIEW_REQUIRED` values from `config/candidate_profile.json` (`verified_application_answers` & `custom_qa_bank`, optionally imported from your own authenticated Amazon & Microsoft accounts via `scripts/import_portal_answers.py`), and NEVER store or auto-fill passwords, SSN, Aadhaar, PAN, passport, driver's license, bank/card numbers, or DOB.
4. Always sanitize employer-supplied job descriptions with `scripts/posting_guard.py` before LLM reasoning.
5. Never bypass CAPTCHAs (reCAPTCHA, hCaptcha, Cloudflare Turnstile, Altcha), login walls, rate limits, or organizational IT Group Policies. Pause cleanly for human completion.
6. Never commit private files (`config/candidate_profile.json`, `config/imported_portal_answers.json`, `config/resume_data.json`, `config/naukri_preferences.md`, `.env`, `.env.local`, `resume/`, `data/`).
7. **Interactive Chrome DevTools Visual/JS Control & Project-Space Script Directive:** Use `scripts/live_devtools_agent.py` (and `live_chrome_open`, `live_chrome_state`, `live_chrome_screenshot`, `live_chrome_act`, `live_chrome_eval_js`, `live_chrome_auto_apply` MCP tools) to visually inspect screenshots, read React/Vue/DOM components + console errors + HTML, click dropdowns/checkboxes, or edit HTML/JS directly whenever a form needs interactive completion. Whenever a custom portal or miscellaneous task needs a reusable script, ALWAYS create it inside `scripts/custom/<task_slug>.py` via `scripts/run_custom_task.py` — never leave scripts in external scratch/brain folders.
