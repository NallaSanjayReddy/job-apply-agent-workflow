# Contributing to `job-apply-agent-workflow`

Contributions that improve direct-ATS link accuracy, matcher explainability, cross-platform compatibility, or safety guardrails are welcome!

## Rules for Contributors
1. **Stay Self-Contained:** Keep all core scripts independent of external repositories and third-party binaries; core stages and `mcp_server.py` must run on Python 3.11+ standard library only (Playwright remains an optional extra).
2. **No CAPTCHA / Anti-Bot Bypass:** Pull requests that attempt to bypass CAPTCHAs, login walls, or anti-bot controls will not be accepted. Automated submission must remain grounded in user-verified answers and DOM read-back verification.
3. **No Personal PII:** Never commit `config/candidate_profile.json`, resumes, or real `data/` artifacts.
4. **Tests Required:** Add unit tests in `tests/test_pipeline.py` for any new ATS URL pattern, matcher heuristic, sanitizer rule, or MCP tool.

## Local Verification
```bash
python -m py_compile scripts/*.py tests/*.py
python tests/test_pipeline.py
```
