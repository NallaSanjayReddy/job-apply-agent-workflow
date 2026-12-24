# Security & Responsible-Use Policy

## Core Safety Principles

1. **100% Self-Contained Codebase:** All discovery, filtering, scoring, prompt-injection sanitization, autofill, and MCP server logic is implemented directly in this repository with zero external repository downloads or opaque third-party binaries.
2. **Verified Auto-Apply with DOM Read-Back & Proof:** `scripts/ats_autofill.py` verifies every filled value and uploaded resume via live Chrome DevTools DOM read-back, fetches fresh Gmail verification codes via `scripts/gmail_otp_reader.py`, auto-submits verified applications, and saves pre/post-submit proof screenshots (`--no-auto-submit` is available anytime for manual review).
3. **Zero Fabrication & Secret Redaction:** Screening answers are filled strictly from user-verified entries in git-ignored `config/candidate_profile.json` (never fabricated). Passwords, cookies, tokens, SSN, Aadhaar, PAN, passport, driver's license, bank/card numbers, and Date of Birth are hard-redacted and never stored or auto-filled.
4. **No CAPTCHA / Anti-Bot / Policy Bypass:** If Google Jobs or any career site presents a consent screen, login gate, or CAPTCHA, the workflow pauses for manual human action or stops cleanly. Never use this project to bypass CAPTCHAs, rate limits, or organizational IT policies.
5. **Browser Isolation & Secret Hygiene:**
   - Optional Playwright runs use a dedicated profile (`~/.sde_job_agent_chrome_profile`) isolated from your personal Chrome cookies and saved passwords.
   - `config/candidate_profile.json` and `data/` are git-ignored by default so personal PII never leaks into git history.
6. **Prompt-Injection Defense:** `scripts/posting_guard.py` strips invisible Unicode control/bidi characters and redacts/flags suspicious prompt-injection directives embedded inside untrusted employer job descriptions before AI evaluation.

## Reporting a Vulnerability

If you discover a security issue or accidental PII exposure, please open a private security advisory on GitHub rather than posting sensitive details in a public issue.
