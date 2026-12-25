# Job Apply Agent Workflow — Instructions (`GEMINI.md`)

All canonical project instructions, guardrails, bundled skills, and MCP tool specifications live in:
- **[`AGENTS.md`](./AGENTS.md)** — Master Agent-First architecture, 10 bundled skills, and 22 stateless MCP Eyes & Hands tools.
- **[`.agents/rules/job-apply-guardrails.md`](./.agents/rules/job-apply-guardrails.md)** — Always-on operational rules (Agent = Brain, Google/LinkedIn/Naukri/602-portal discovery, `job_userid`/`job_password` env login via `live_chrome_login`, Oracle/JPMorgan Gmail PIN gate, Autofill-with-Resume + 14-step multi-page wizards, all 15+ DOM/React components, `dom-react-script-generator`, 5-minute hard cap, and zero-PII/anti-CAPTCHA guardrails).
- **[`.agents/skills/`](./.agents/skills/)** — Read the relevant `SKILL.md` before executing (`agentic-interactive-apply`, `dom-react-script-generator`, `job-apply-workflow`, `chrome-devtools-auto-apply`, `agent-script-builder`, `job-description-guard-and-match`, `ats-resume-builder`, `naukri-apply-recommended`, `naukri-resume-refresh`, `naukri-profile-sync`).
- **[`PERSONAL_PC_SETUP.md`](./PERSONAL_PC_SETUP.md)** — Zero-touch setup, `setx job_userid` / `setx job_password`, Gmail OTP check, and verification commands.
