# Security & Responsible-Use Policy

## Core Safety Principles

1. **100% Self-Contained Codebase:** All discovery, filtering, scoring, prompt-injection sanitization, autofill, and MCP server logic is implemented directly in this repository with zero external repository downloads or opaque third-party binaries.
2. **Human-in-the-Loop Submission:** None of the scripts automatically click final **Submit** on job applications. `scripts/ats_autofill.py` fills only non-sensitive repetitive contact fields and uploads your resume, leaving every tab open for you to review and submit manually.
3. **Sensitive Field Protection:** Legal, identity, and compensation fields — work authorization, visa sponsorship, current/expected CTC, notice period, relocation, criminal history, education dates, and employment dates — are explicitly marked `REVIEW_REQUIRED` and never filled or fabricated automatically.
4. **No CAPTCHA / Anti-Bot / Policy Bypass:** If Google Jobs or any career site presents a consent screen, login gate, or CAPTCHA, the workflow pauses for manual human action or stops cleanly. Never use this project to bypass CAPTCHAs, rate limits, or organizational IT policies.
5. **Browser Isolation & Secret Hygiene:**
   - Optional Playwright runs use a dedicated profile (`~/.sde_job_agent_chrome_profile`) isolated from your personal Chrome cookies and saved passwords.
   - `config/candidate_profile.json` and `data/` are git-ignored by default so personal PII never leaks into git history.
6. **Prompt-Injection Defense:** `scripts/posting_guard.py` strips invisible Unicode control/bidi characters and redacts/flags suspicious prompt-injection directives embedded inside untrusted employer job descriptions before AI evaluation.

## Reporting a Vulnerability

If you discover a security issue or accidental PII exposure, please open a private security advisory on GitHub rather than posting sensitive details in a public issue.
