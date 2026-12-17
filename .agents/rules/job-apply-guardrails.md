---
trigger: always_on
description: Mandatory safety, trust-boundary, and verification rules for job-apply-agent-workflow.
---

# Job Apply Agent Workflow Workspace Guardrails

1. Always default to `--mode dry-run` before launching browser autofill.
2. Never click final Submit automatically; rely on `scripts/ats_autofill.py` DOM read-back verification (`verified_fields`, `resume_verified`) and human-in-the-loop post-submit confirmation (`SUBMITTED_CONFIRMED`).
3. Never auto-fill sensitive fields (work authorization, visa sponsorship, salary/CTC, notice period, relocation, criminal history, EEO, education/employment dates, passwords).
4. Always sanitize employer-supplied job descriptions with `scripts/posting_guard.py` before LLM reasoning.
5. Never bypass CAPTCHAs, OTPs, login walls, rate limits, or organizational IT Group Policies.
6. Never commit private files (`config/candidate_profile.json`, `config/resume_data.json`, `config/naukri_preferences.md`, `resume/`, `data/`).
7. **Direct Chrome & Miscellaneous Tasks Directive:** Whenever a direct Chrome interaction (Playwright, Selenium, etc.) or miscellaneous automation task is needed beyond existing scripts, ALWAYS create the reusable script inside `scripts/custom/<task_slug>.py` (using `scripts/run_custom_task.py --scaffold`), install/verify required interactive packages cleanly, and execute it inside the project space via `python scripts/run_custom_task.py --run scripts/custom/<task_slug>.py`. Never keep task scripts in external brain/scratch or temp folders.
