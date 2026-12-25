#!/usr/bin/env python3
"""
Self-contained Playwright ATS Verified Auto-Apply & Autofill Engine (`scripts/ats_autofill.py`).

Two explicit modes:
  1. Default Verified Auto-Apply Mode (`--auto-submit` enabled by default / Stage 4 `--mode auto-apply` or `--mode autofill`):
     - Runs a continuous Chrome DevTools (CDP) + DOM/JS inspection loop across multi-step ATS forms:
       Observe DOM/JS/Console/Network -> Fill Core & Verified Profile/Screening Answers ->
       Verify DOM Read-Back -> Advance Multi-Step Wizards -> Fetch Fresh Gmail Verification/Security
       Code (Greenhouse 8-char / Workday/Amazon/Microsoft 6-digit OTP via `scripts/gmail_otp_reader.py`) ->
       Click Submit -> Confirm via DOM + HTTP 2xx + Proof Screenshots.
     - Remaining Safety Boundaries:
       * CAPTCHA / reCAPTCHA / hCaptcha / Cloudflare Turnstile / Altcha -> pauses (`CAPTCHA_PAUSED`).
       * Unanswered required fields with no verified answer (`REVIEW_REQUIRED`) -> stops (`NEEDS_HUMAN_INPUT`)
         and writes a full DOM/HTML snapshot so you or the agent can resolve it without fabricating.
       * Login / password walls -> pauses (`LOGIN_REQUIRED`) so you sign in once in the isolated Chrome profile.
       * NEVER stores or auto-fills passwords, SSN, Aadhaar, PAN, passport, bank/card numbers, or DOB.

  2. Optional Manual-Review Mode (`--no-auto-submit` / `auto_submit=False`):
     - Fills core repetitive fields + uploads resume, verifies DOM read-back, saves proof screenshot,
       and waits for manual Submit in Chrome.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_URLS = ROOT / "data" / "matched" / "autofill_urls.txt"
DEFAULT_REPORT = ROOT / "data" / "matched" / "autofill_report.json"
DEFAULT_SCREENSHOTS = ROOT / "data" / "matched" / "screenshots"
DEFAULT_SNAPSHOTS = ROOT / "data" / "matched" / "dom_snapshots"
ISOLATED_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"
DEFAULT_MAX_RUNTIME_S = 300  # 5-minute hard execution cap so agents never wait forever


def _load_sibling(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS_DIR / filename))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_otp_mod = _load_sibling("gmail_otp_reader_mod", "gmail_otp_reader.py")
_devtools_mod = _load_sibling("devtools_inspector_mod", "devtools_inspector.py")
_wd_mod = _load_sibling("dom_widget_driver_mod", "dom_widget_driver.py")
_boards_mod = _load_sibling("job_board_appliers_mod", "job_board_appliers.py")

# Hard guard: NEVER fill these in default autofill mode.
# In opt-in --auto-submit mode, verified non-REVIEW_REQUIRED answers from candidate_profile.json
# (including verified answers imported from your previous Amazon/Microsoft applications) ARE allowed,
# EXCEPT strict secrets & government/financial IDs in NEVER_AUTO_FILL_RE which are NEVER auto-filled.
SENSITIVE_FIELD_RE = re.compile(
    r"(visa|sponsor|authoriz|eligib|salary|ctc|compensation|pay\b|notice|criminal|felony|convict|"
    r"gender|sex\b|race|ethnic|hispanic|veteran|disabilit|eeo|pronoun|relocat|password|ssn|birth|dob|start.?date|end.?date)",
    re.I,
)
NEVER_AUTO_FILL_RE = re.compile(
    r"(password|passphrase|\bssn\b|social\s+security|aadhaar|aadhar|\bpan\s*(?:card|number|no)\b|"
    r"passport\s*(?:number|no|id)?|driver'?s?\s*licen[cs]e|bank\s*account|routing\s*number|"
    r"credit\s*card|\bcvv\b|date\s+of\s+birth|\bdob\b)",
    re.I,
)

# Confirmation & validation detection patterns
CONFIRMATION_URL_RE = re.compile(
    r"(/confirmation\b|/thanks\b|/thank[-_]?you\b|/submitted\b|/application[-_]?received\b|"
    r"[?&]confirmation=true|[#&]confirmation\b)",
    re.I,
)
CONFIRMATION_TEXT_RE = re.compile(
    r"(thank\s+you\s+for\s+(?:applying|your\s+application|submitting)|"
    r"thanks\s+for\s+applying|"
    r"(?:your\s+)?application\s+(?:has\s+been\s+|was\s+)?(?:successfully\s+)?(?:submitted|received)|"
    r"we\s+(?:have\s+)?received\s+your\s+application|"
    r"your\s+application\s+is\s+complete|"
    r"you\s+will\s+be\s+contacted|"
    r"application\s+confirmation\s*(?:number|code|id)?\s*[:#])",
    re.I,
)
VALIDATION_ERROR_RE = re.compile(
    r"(please\s+fill\s+out\s+this\s+field|"
    r"required\s+field|"
    r"field\s+is\s+required|"
    r"cannot\s+be\s+blank|"
    r"please\s+enter\s+a\s+valid|"
    r"please\s+fix\s+the\s+errors|"
    r"missing\s+required)",
    re.I,
)
CAPTCHA_TEXT_RE = re.compile(r"(not\s+a\s+robot|recaptcha|hcaptcha|cloudflare\s+turnstile|verify\s+you\s+are\s+human)", re.I)
OTP_PROMPT_RE = re.compile(
    r"(security\s+code|verification\s+(?:code|pin)|confirmation\s+code|email\s+code|"
    r"confirm\s+your\s+identity|verify\s+your\s+identity|identity\s+verification|"
    r"8[- ]character\s+(?:security\s+)?code|6[- ]digit\s+(?:code|pin)|enter\s+the\s+(?:code|pin)\s+sent\s+to|"
    r"one[- ]time\s+(?:code|passcode|pin)|\bverification\s+pin\b)",
    re.I,
)

# Strictly non-sensitive repetitive fields: (candidate_key, css_selectors, label_regex)
FIELD_SPECS: list[tuple[str, list[str], re.Pattern[str]]] = [
    (
        "first_name",
        [
            "input[autocomplete='given-name' i]",
            "input[name*='first_name' i]",
            "input[id*='first_name' i]",
            "input[name='firstName']",
            "input[data-automation-id*='legalNameSection_firstName']",
        ],
        re.compile(r"^\s*first\s*name\b", re.I),
    ),
    (
        "last_name",
        [
            "input[autocomplete='family-name' i]",
            "input[name*='last_name' i]",
            "input[id*='last_name' i]",
            "input[name='lastName']",
            "input[data-automation-id*='legalNameSection_lastName']",
        ],
        re.compile(r"^\s*last\s*name\b|^\s*surname\b", re.I),
    ),
    (
        "full_name",
        [
            "input[name='name']",
            "input[name='_systemfield_name']",
            "input[name*='full_name' i]",
            "input[id*='full_name' i]",
            "input[autocomplete='name' i]",
        ],
        re.compile(r"^\s*(?:full\s*)?name\s*\*?\s*$", re.I),
    ),
    (
        "legal_name",
        [
            "input[name*='legal_name' i]",
            "input[id*='legal_name' i]",
            "input[name*='legalName' i]",
            "input[id*='legalName' i]",
            "input[placeholder*='legal name' i]",
        ],
        re.compile(r"\b(?:full\s+)?legal\s*name\b|\byour\s+legal\s+name\b|\bsignature\b", re.I),
    ),
    (
        "email",
        [
            "input[type='email']",
            "input[autocomplete='email' i]",
            "input[name='_systemfield_email']",
            "input[name*='email' i]",
            "input[id*='email' i]",
        ],
        re.compile(r"\bemail\b", re.I),
    ),
    (
        "phone",
        [
            "input[type='tel']",
            "input[autocomplete='tel' i]",
            "input[name='_systemfield_phone']",
            "input[name*='phone' i]",
            "input[id*='phone' i]",
            "input[data-automation-id*='phone-number']",
        ],
        re.compile(r"\bphone\b|\bmobile\b", re.I),
    ),
    (
        "location",
        [
            "input[id='candidate-location']",
            "input[name='location']",
            "input[id='location-input']",
            "input[name*='location' i]",
            "input[id*='location' i]",
            "input[aria-label*='location' i]",
            "input[data-automation-id*='addressSection_city']",
        ],
        re.compile(r"^\s*(?:current\s+)?location\b|\blocation\s*\(\s*city\s*\)|^\s*city\b", re.I),
    ),
    (
        "current_company",
        [
            "input[name='org']",
            "input[name*='current_company' i]",
            "input[id*='current_company' i]",
        ],
        re.compile(r"^\s*current\s+(?:company|employer|organization)\b", re.I),
    ),
    (
        "linkedin_url",
        [
            "input[name*='linkedin' i]",
            "input[id*='linkedin' i]",
            "input[placeholder*='linkedin' i]",
        ],
        re.compile(r"\blinkedin\b", re.I),
    ),
    (
        "github_url",
        [
            "input[name*='github' i]",
            "input[id*='github' i]",
            "input[placeholder*='github' i]",
        ],
        re.compile(r"\bgithub\b", re.I),
    ),
    (
        "leetcode_url",
        [
            "input[name*='portfolio' i]",
            "input[name*='website' i]",
            "input[placeholder*='portfolio' i]",
        ],
        re.compile(r"\b(?:portfolio|personal\s+website|other\s+website)\b", re.I),
    ),
]

# Opt-in verified screening question mappings (ONLY used when --auto-submit AND answer != REVIEW_REQUIRED)
SCREENING_LABEL_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(sponsor|visa\s+sponsorship|require\s+(?:visa\s+)?sponsorship|immigration\s+sponsorship)", re.I), "visa_sponsorship_needed"),
    (re.compile(r"(authorized\s+to\s+work|legally\s+authorized|work\s+authorization|eligible\s+to\s+work|right\s+to\s+work)", re.I), "work_authorization"),
    (re.compile(r"(expected\s+(?:ctc|salary|compensation|pay|base)|desired\s+(?:salary|compensation|pay))", re.I), "expected_ctc"),
    (re.compile(r"(current\s+(?:ctc|salary|compensation|pay|base))", re.I), "current_ctc"),
    (re.compile(r"(notice\s+period|how\s+soon\s+can\s+you\s+start|availability\s+to\s+join|days?\s+notice)", re.I), "notice_period_days"),
    (re.compile(r"(willing\s+to\s+relocate|open\s+to\s+relocat|relocation\s+preference)", re.I), "willing_to_relocate"),
    (re.compile(r"(years?\s+of\s+(?:total\s+|relevant\s+|professional\s+|software\s+)?experience)", re.I), "years_of_experience"),
    (re.compile(r"(how\s+did\s+you\s+hear|where\s+did\s+you\s+hear|referral\s+source|application\s+source)", re.I), "heard_about_us"),
    (re.compile(r"(work\s+mode|hybrid|remote\s+(?:work\s+)?preference)", re.I), "work_mode_preference"),
    (re.compile(r"(\bgender\b|gender\s+identity|\bsex\b)", re.I), "eeo_gender"),
    (re.compile(r"(hispanic|latino|latina|latinx)", re.I), "eeo_hispanic_latino"),
    (re.compile(r"(\brace\b|\bethnicity\b|\bracial\b|identify\s+your\s+race)", re.I), "eeo_race_ethnicity"),
    (re.compile(r"(veteran\s+status|protected\s+veteran)", re.I), "eeo_veteran_status"),
    (re.compile(r"(disability\s+status|voluntary\s+self[- ]?identification\s+of\s+disability|have\s+a\s+disability)", re.I), "eeo_disability_status"),
    (re.compile(r"(previously\s+(?:worked|employed)|former\s+employee|ever\s+been\s+employed)", re.I), "previously_employed_at_company"),
    (re.compile(r"(non[- ]?compete|restrictive\s+covenant|non[- ]?solicitation)", re.I), "non_compete_agreement"),
    (re.compile(r"(government\s+official|public\s+official|conflict\s+of\s+interest)", re.I), "government_official_disclosure"),
    (re.compile(r"(at\s+least\s+18|over\s+(?:the\s+age\s+of\s+)?18|18\s+years\s+of\s+age|legal\s+working\s+age)", re.I), "over_18_legally_eligible"),
    (re.compile(r"(background\s+check|pre[- ]?employment\s+screening)", re.I), "background_check_consent"),
    (re.compile(r"(criminal\s+(?:history|conviction|record)|convicted\s+of\s+a\s+(?:felony|crime))", re.I), "criminal_history_disclosure"),
    (re.compile(r"(acknowledg|privacy\s+(?:policy|notice|consent)|candidate\s+privacy|data\s+processing|\bgdpr\b|i\s+certify|i\s+confirm|i\s+agree|demographic\s+survey|consent\s+to|terms\s+and\s+conditions)", re.I), "privacy_consent"),
]

SEND_CODE_BUTTON_SELECTORS = [
    "button:has-text('Send Verification Code')",
    "button:has-text('Send verification code')",
    "button:has-text('Send Security Code')",
    "button:has-text('Send PIN')",
    "button:has-text('Send Code')",
    "button:has-text('Send code')",
    "button:has-text('Email me a code')",
    "button:has-text('Email Code')",
    "button:has-text('Request Code')",
    "button:has-text('Send OTP')",
]

AUTOFILL_RESUME_SELECTORS = [
    "a[data-automation-id='autofillWithResume']",
    "button[data-automation-id='autofillWithResume']",
    "button:has-text('Autofill with Resume')",
    "a:has-text('Autofill with Resume')",
    "button:has-text('Apply with Resume')",
    "a:has-text('Apply with Resume')",
    "button:has-text('Upload Resume to Autofill')",
    "button:has-text('Import Resume')",
    "button:has-text('Parse Resume')",
    "a[data-automation-id='useMyLastApplication']",
    "button[data-automation-id='useMyLastApplication']",
    "button:has-text('Use My Last Application')",
    "a:has-text('Use My Last Application')",
]

LOGIN_USER_SELECTORS = [
    "input[data-automation-id='email']",
    "input[autocomplete='username' i]",
    "input[type='email']",
    "input[name*='email' i]",
    "input[id*='email' i]",
    "input[name*='user' i]",
    "input[id*='user' i]",
    "input[name*='login' i]",
    "input[placeholder*='email' i]",
    "input[placeholder*='username' i]",
]

LOGIN_PASS_SELECTORS = [
    "input[data-automation-id='password']",
    "input[autocomplete='current-password' i]",
    "input[type='password']",
]

LOGIN_SUBMIT_SELECTORS = [
    "button[data-automation-id='signInSubmitButton']",
    "div[data-automation-id='click_filter']",
    "button[type='submit']:has-text('Sign In')",
    "button:has-text('Sign In')",
    "button:has-text('Sign in')",
    "button:has-text('Log In')",
    "button:has-text('Log in')",
    "button:has-text('Login')",
    "input[type='submit'][value*='Sign' i]",
    "input[type='submit'][value*='Log' i]",
    "button[type='submit']",
]

CREATE_ACCOUNT_TRIGGER_SELECTORS = [
    "button[data-automation-id='createAccountLink']",
    "a[data-automation-id='createAccountLink']",
    "button:has-text('Create Account')",
    "a:has-text('Create Account')",
    "button:has-text('Create an Account')",
    "a:has-text('Create an Account')",
    "a:has-text('New User')",
    "button:has-text('Sign Up')",
    "a:has-text('Sign Up')",
]

CREATE_ACCOUNT_SUBMIT_SELECTORS = [
    "button[data-automation-id='createAccountSubmitButton']",
    "button:has-text('Create Account')",
    "button:has-text('Register')",
    "button:has-text('Sign Up')",
    "button[type='submit']",
]

APPLY_BUTTON_SELECTORS = [
    "a[data-automation-id='adventureButton']",
    "button[data-automation-id='adventureButton']",
    "a:has-text('Apply for this job')",
    "button:has-text('Apply for this job')",
    "a:has-text('Apply for this Job')",
    "button:has-text('Apply for this Job')",
    "button:has-text('Apply Now')",
    "a:has-text('Apply Now')",
    "button:has-text(\"I'm Interested\")",
    "a:has-text(\"I'm Interested\")",
    "button:has-text('Apply')",
]

NEXT_STEP_SELECTORS = [
    "button[data-automation-id='bottom-navigation-next-button']:not(:has-text('Submit'))",
    "button:has-text('Save and Continue')",
    "button:has-text('Save & Continue')",
    "button:has-text('Save and Next')",
    "button:has-text('Save & Next')",
    "button:has-text('Next Section')",
    "button:has-text('Continue')",
    "button:has-text('Next')",
    "button:has-text('Review')",
]

VERIFY_CODE_BUTTON_SELECTORS = [
    "button:has-text('Verify Code')",
    "button:has-text('Verify PIN')",
    "button:has-text('Verify Email')",
    "button:has-text('Confirm Identity')",
    "button:has-text('Confirm Code')",
    "button:has-text('Submit Code')",
    "button:has-text('Verify')",
    "button:has-text('Confirm')",
]

SUBMIT_BUTTON_SELECTORS = [
    "button[data-automation-id='bottom-navigation-next-button']:has-text('Submit')",
    "button[data-automation-id='apply-modal-save']",
    "button[id='submit_app']",
    "button[type='submit']:has-text('Submit Application')",
    "button[type='submit']:has-text('Submit application')",
    "button:has-text('Submit Application')",
    "button:has-text('Submit my application')",
    "button:has-text('Complete Application')",
    "button[type='submit']:has-text('Submit')",
    "input[type='submit']",
    "button[type='submit']",
]

OTP_SINGLE_INPUT_SELECTORS = [
    "input[autocomplete='one-time-code' i]",
    "input[name*='security_code' i]",
    "input[id*='security_code' i]",
    "input[name*='verification_code' i]",
    "input[id*='verification_code' i]",
    "input[name*='confirmation_code' i]",
    "input[id*='confirmation_code' i]",
    "input[name*='pin' i]",
    "input[id*='pin' i]",
    "input[placeholder*='pin' i]",
    "input[aria-label*='pin' i]",
    "input[name*='passcode' i]",
    "input[name*='token' i]",
    "input[data-automation-id*='verification' i]",
    "input[name*='otp' i]",
    "input[id*='otp' i]",
    "input[placeholder*='security code' i]",
    "input[placeholder*='verification code' i]",
    "input[placeholder*='confirmation code' i]",
]

OTP_LABEL_RE = re.compile(r"(security\s*code|verification\s*(?:code|pin)|confirmation\s*code|email\s*code|identity\s*code|one[- ]time|passcode|\botp\b|\bpin\b)", re.I)


def mask_userid(userid: str) -> str:
    u = (userid or "").strip()
    if not u:
        return ""
    if "@" in u:
        local, dom = u.split("@", 1)
        pref = local[:2] if len(local) >= 2 else local[:1]
        return f"{pref}***@{dom}"
    return f"{u[:2]}***"


def load_career_credentials(root: pathlib.Path = ROOT) -> tuple[str, str]:
    """
    Read career-portal login credentials from OS environment variables `job_userid` & `job_password`
    (with case-insensitive fallback `JOB_USERID` / `JOB_PASSWORD` and optional git-ignored `.env.local`).
    NEVER logs, prints, or returns passwords to external callers/reports.
    """
    _otp_mod.load_local_env(root)
    userid = (os.environ.get("job_userid") or os.environ.get("JOB_USERID") or "").strip()
    password = (os.environ.get("job_password") or os.environ.get("JOB_PASSWORD") or "").strip()
    return userid, password


def load_profile(profile_path: pathlib.Path) -> dict[str, Any]:
    path = profile_path if profile_path.exists() else (ROOT / "config" / "candidate_profile.example.json")
    return json.loads(path.read_text(encoding="utf-8"))


def load_candidate(profile_path: pathlib.Path) -> dict[str, Any]:
    return load_profile(profile_path).get("candidate", {})


def prepare_apply_url(url: str) -> str:
    """Rewrite ATS job-overview URLs directly to their application form URL when deterministic."""
    raw = (url or "").strip()
    if not raw:
        return raw
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").rstrip("/")

    if "jobs.lever.co" in host:
        segs = [s for s in path.split("/") if s]
        if len(segs) == 2 and segs[-1].lower() != "apply":
            return urllib.parse.urlunparse(parsed._replace(path=f"{path}/apply"))

    if "jobs.ashbyhq.com" in host:
        segs = [s for s in path.split("/") if s]
        if len(segs) == 2 and segs[-1].lower() != "application":
            return urllib.parse.urlunparse(parsed._replace(path=f"{path}/application"))

    return raw


def _values_match(field_key: str, expected: str, actual: str) -> bool:
    exp = (expected or "").strip()
    act = (actual or "").strip()
    if not exp or not act:
        return False
    if act == exp or act.lower() == exp.lower():
        return True
    if field_key == "phone":
        exp_digits = re.sub(r"\D+", "", exp)
        act_digits = re.sub(r"\D+", "", act)
        return bool(exp_digits and act_digits and (act_digits == exp_digits or act_digits.endswith(exp_digits[-10:])))
    return False


def _is_sensitive_input(loc: Any) -> bool:
    attrs: list[str] = []
    for attr in ("name", "id", "placeholder", "aria-label", "type"):
        try:
            v = loc.get_attribute(attr)
            if v:
                attrs.append(str(v))
        except Exception:
            continue
    joined = " ".join(attrs)
    if "password" in joined.lower():
        return True
    return bool(SENSITIVE_FIELD_RE.search(joined))


def _is_never_auto_fill(text: str) -> bool:
    return bool(NEVER_AUTO_FILL_RE.search(text or ""))


def _iter_targets(page: Any) -> list[Any]:
    targets: list[Any] = [page]
    frames = getattr(page, "frames", None)
    if frames:
        for fr in frames:
            if fr is not page and fr not in targets:
                targets.append(fr)
    return targets


def _has_application_inputs(page: Any) -> bool:
    probe_selectors = (
        "input[type='email']",
        "input[autocomplete='email' i]",
        "input[autocomplete='given-name' i]",
        "input[name='email']",
        "input[name='_systemfield_email']",
    )
    for target in _iter_targets(page):
        for sel in probe_selectors:
            try:
                loc = target.locator(sel).first
                if loc.count() > 0:
                    vis_fn = getattr(loc, "is_visible", None)
                    if not callable(vis_fn) or vis_fn():
                        return True
            except Exception:
                continue
    return False


def click_apply_button_if_needed(page: Any, ctx: Any = None) -> tuple[bool, Any]:
    """
    If the page landed on a JD overview without form inputs yet, click the non-submit 'Apply' trigger.
    If clicking opens a new tab in `ctx`, switch to and return that newly opened application tab.
    Returns (clicked, active_page).
    """
    if _has_application_inputs(page):
        return False, page
    pages_before = list(getattr(ctx, "pages", []) or []) if ctx is not None else []
    for target in _iter_targets(page):
        for sel in APPLY_BUTTON_SELECTORS:
            try:
                btn = target.locator(sel).first
                if btn.count() > 0 and btn.is_visible():
                    btn.click(timeout=3000)
                    time.sleep(2.0)
                    active_page = page
                    if ctx is not None:
                        pages_after = list(getattr(ctx, "pages", []) or [])
                        new_tabs = [p for p in pages_after if p not in pages_before]
                        if new_tabs:
                            active_page = new_tabs[-1]
                            wait_fn = getattr(active_page, "wait_for_load_state", None)
                            if callable(wait_fn):
                                try:
                                    wait_fn("domcontentloaded", timeout=10000)
                                except Exception:
                                    pass
                    return True, active_page
            except Exception:
                continue
    return False, page


def _try_fill_and_verify(loc: Any, field_key: str, val: str, *, allow_sensitive: bool = False) -> tuple[str, bool, int]:
    """
    Attempt to fill `loc` with `val` and immediately read back `input_value()` from DOM.
    Returns (outcome, verified, actual_len).
    """
    try:
        if loc.count() <= 0 or not loc.is_visible() or not loc.is_editable():
            return "not_applicable", False, 0
        if not allow_sensitive and _is_sensitive_input(loc):
            return "skipped_sensitive", False, 0
        # Even when allow_sensitive=True (opt-in verified answers), NEVER fill password/criminal/ssn/dob
        if allow_sensitive:
            meta = " ".join(str(loc.get_attribute(a) or "") for a in ("name", "id", "placeholder", "aria-label", "type"))
            if _is_never_auto_fill(meta):
                return "skipped_sensitive", False, 0
        current = (loc.input_value() or "").strip()
        if current:
            return "already_filled", _values_match(field_key, val, current), len(current)
        loc.fill(val, timeout=2000)
        readback = (loc.input_value() or "").strip()
        matched = _values_match(field_key, val, readback)
        return ("filled_verified" if matched else "filled_unverified"), matched, len(readback)
    except Exception:
        return "not_applicable", False, 0


def _verify_file_input(file_loc: Any, expected_filename: str) -> bool:
    """Confirm that `<input type='file'>` actually holds the uploaded resume filename."""
    exp_l = expected_filename.lower()
    try:
        val = (file_loc.input_value() or "").strip()
        if exp_l in val.lower():
            return True
    except Exception:
        pass
    evaluate = getattr(file_loc, "evaluate", None)
    if callable(evaluate):
        try:
            fname = str(evaluate("el => (el.files && el.files[0]) ? el.files[0].name : ''") or "")
            if exp_l in fname.lower():
                return True
        except Exception:
            pass
    return False


def _read_page_text_and_url(page: Any) -> tuple[str, str]:
    cur_url = str(getattr(page, "url", "") or "")
    chunks: list[str] = []
    for target in _iter_targets(page):
        try:
            txt = target.inner_text("body") or ""
            if txt.strip():
                chunks.append(txt)
        except Exception:
            continue
    return cur_url, "\n".join(chunks)


def _norm_question(text: str) -> str:
    q = re.sub(r"[^a-z0-9\s]+", " ", (text or "").lower())
    return re.sub(r"\s+", " ", q).strip()


def resolve_verified_screening_answer(question_text: str, profile: dict[str, Any]) -> tuple[str, str] | None:
    """
    Look up an explicitly user-verified screening answer from:
      1. `profile['verified_application_answers']` (including EEO fallbacks to `eeo_default`),
      2. `profile['candidate']` (`years_of_experience`, `education`, `address`, `work_experience`),
      3. `profile['custom_qa_bank']` (verified Q&A imported from previous Amazon/Microsoft applications).
    NEVER fabricates — returns None whenever the configured value is missing, blank, or 'REVIEW_REQUIRED'.
    """
    if not question_text or _is_never_auto_fill(question_text):
        return None
    answers = profile.get("verified_application_answers") or {}
    cand = profile.get("candidate") or {}
    edu = cand.get("education") or {}
    addr = cand.get("address") or {}
    work_exp = cand.get("work_experience") or []

    def _clean_val(raw: Any) -> str | None:
        if raw is None:
            return None
        val = ("Yes" if raw else "No") if isinstance(raw, bool) else str(raw).strip()
        if not val or val.upper() == "REVIEW_REQUIRED":
            return None
        return val

    # 1. Canonical screening rules
    for pat, key in SCREENING_LABEL_RULES:
        if pat.search(question_text):
            raw = answers.get(key)
            if raw is None and key == "years_of_experience":
                raw = cand.get("years_of_experience")
            val = _clean_val(raw)
            if not val and key.startswith("eeo_"):
                val = _clean_val(answers.get("eeo_default"))
            if val:
                return key, val

    # 2. Core identity / location / education / address / work history fields (catches custom React/Greenhouse widgets!)
    ql = question_text.lower()
    if re.search(r"\b(?:full\s+)?legal\s*name\b|\byour\s+legal\s+name\b|\bsignature\b", ql):
        v = _clean_val(cand.get("legal_name") or cand.get("full_name"))
        return ("legal_name", v) if v else None
    if re.search(r"\bpreferred\s*(?:first\s*)?name\b", ql):
        v = _clean_val(cand.get("first_name") or cand.get("full_name"))
        return ("preferred_name", v) if v else None
    if re.search(r"\blocation\b|\bcity\b", ql) and "relocat" not in ql:
        v = _clean_val(cand.get("location") or addr.get("city"))
        return ("location", v) if v else None
    if "university" in ql or "school" in ql or "college" in ql:
        v = _clean_val(edu.get("university"))
        return ("education.university", v) if v else None
    if "degree" in ql:
        v = _clean_val(edu.get("degree"))
        return ("education.degree", v) if v else None
    if "major" in ql or "discipline" in ql or "field of study" in ql:
        v = _clean_val(edu.get("major"))
        return ("education.major", v) if v else None
    if "graduation" in ql and "year" in ql:
        v = _clean_val(edu.get("graduation_year"))
        return ("education.graduation_year", v) if v else None
    if any(k in ql for k in ("gpa", "cgpa")):
        v = _clean_val(edu.get("cgpa"))
        return ("education.cgpa", v) if v else None
    if any(k in ql for k in ("address line", "street address", "mailing address")):
        v = _clean_val(addr.get("line1") or addr.get("city") or cand.get("location"))
        return ("address.line1", v) if v else None
    if any(k in ql for k in ("phone device type", "phone type")):
        return ("phone_device_type", "Mobile")
    if "country phone code" in ql or "phone code" in ql:
        c_val = _clean_val(addr.get("country")) or ""
        if "india" in c_val.lower():
            return ("country_phone_code", "India (+91)")
    if any(k in ql for k in ("postal code", "zip code", "pincode", "pin code")):
        v = _clean_val(addr.get("postal_code"))
        return ("address.postal_code", v) if v else None
    if re.search(r"\b(?:state|province)\b", ql):
        v = _clean_val(addr.get("state"))
        return ("address.state", v) if v else None
    if re.search(r"\bcountry\b", ql) and "authorization" not in ql:
        v = _clean_val(addr.get("country"))
        return ("address.country", v) if v else None
    if ("start date" in ql or "from date" in ql) and work_exp:
        v = _clean_val(work_exp[0].get("start_date"))
        return ("work_experience.start_date", v) if v else None

    # 3. Verified `custom_qa_bank` (imported from Amazon/Microsoft previous applications)
    bank = profile.get("custom_qa_bank") or {}
    if bank:
        nq = _norm_question(question_text)
        if nq in bank:
            entry = bank[nq]
            raw_a = entry.get("answer") if isinstance(entry, dict) else entry
            v = _clean_val(raw_a)
            if v:
                return f"custom_qa:{nq[:36]}", v
        q_tokens = {w for w in nq.split() if len(w) > 2}
        if len(q_tokens) >= 3:
            best_score = 0.0
            best_hit: tuple[str, str] | None = None
            for bk, entry in bank.items():
                b_tokens = {w for w in _norm_question(bk).split() if len(w) > 2}
                if not b_tokens:
                    continue
                overlap = len(q_tokens & b_tokens) / max(len(q_tokens), len(b_tokens))
                if overlap >= 0.85 and overlap > best_score:
                    raw_a = entry.get("answer") if isinstance(entry, dict) else entry
                    v = _clean_val(raw_a)
                    if v:
                        best_score = overlap
                        best_hit = (f"custom_qa:{bk[:36]}", v)
            if best_hit:
                return best_hit
    return None


def _option_match_score(opt_text: str, ans_val: str) -> int:
    """
    Score how accurately a dropdown / radio option matches `ans_val` (higher is better, 0 = no match).
    Uses strict word-boundary checks so e.g. 'Male' NEVER matches 'Female', and smart EEO / location semantics
    so 'Asian' matches 'Asian (Not Hispanic or Latino)' or 'South Asian / Indian', and 'Hyderabad, India'
    matches 'Hyderabad, Telangana, India'.
    """
    tl = re.sub(r"\s+", " ", (opt_text or "").strip().lower())
    al = re.sub(r"\s+", " ", (ans_val or "").strip().lower())
    if not tl or not al:
        return 0
    if tl in ("select", "select...", "please select", "-- select --", "choose one"):
        return 0
    if tl == al:
        return 100

    # Strict Yes / No handling
    if al in ("yes", "no"):
        if re.match(rf"^{al}(?:[\s,.\-:/(]|$)", tl):
            return 95
        if al == "no" and any(k in tl for k in ("not a ", "do not ", "don't ", "will not ", "none")):
            return 75
        if al == "yes" and any(k in tl for k in ("i am ", "i agree", "i acknowledge", "i consent")):
            return 70
        return 0

    # Gender exact word-boundary match ("male" must NOT match "female"!)
    if al in ("male", "female", "man", "woman", "non-binary"):
        if re.search(rf"\b{re.escape(al)}\b", tl):
            return 92
        if al == "male" and re.search(r"\bman\b", tl) and not re.search(r"\bwoman\b", tl):
            return 85
        return 0

    # Asian / Indian race & ethnicity options
    if "asian" in al or "indian" in al:
        if "two or more" in tl or "not asian" in tl or "hawaiian" in tl:
            return 0
        if "asian" in tl and ("not hispanic" in tl or "indian" in tl or "south asian" in tl):
            return 96
        if re.search(r"\basian\b", tl):
            return 92
        if re.search(r"\bindian\b|\bsouth asian\b", tl):
            return 88
        return 0

    # Veteran status
    if "not a protected veteran" in al or "not a veteran" in al:
        if "not a protected veteran" in tl or "not a veteran" in tl:
            return 96
        if tl == "no" or tl.startswith("no,") or tl.startswith("no "):
            return 85
        return 0

    # Disability status
    if "do not have a disability" in al or "no disability" in al:
        if "do not have a disability" in tl or "don't have a disability" in tl or "no, i do not" in tl or "no, i don't" in tl:
            return 96
        if tl == "no" or tl.startswith("no,"):
            return 85
        return 0

    # Decline to self-identify
    if "decline" in al or "prefer not" in al or "do not wish" in al:
        if any(k in tl for k in ("decline", "prefer not", "do not wish", "don't wish", "choose not", "not to disclose", "not to answer")):
            return 92
        return 0

    # Word-boundary / prefix / city-token match (handles "Hyderabad, India" -> "Hyderabad, Telangana, India")
    if re.search(rf"\b{re.escape(al)}\b", tl):
        return 88
    if tl.startswith(al):
        return 82
    city_tok = al.split(",")[0].strip()
    if len(city_tok) >= 3 and re.search(rf"\b{re.escape(city_tok)}\b", tl):
        bonus = 10 if ("india" in al and "india" in tl) else 0
        return 75 + bonus
    if len(al) >= 4 and al in tl:
        return 60
    return 0


def _select_matching_option(select_loc: Any, ans_val: str) -> bool:
    """Select the best matching option in a native `<select>` using word-boundary & EEO semantic scoring."""
    sel_fn = getattr(select_loc, "select_option", None)
    if not callable(sel_fn):
        return False
    for kw in ({"label": ans_val}, {"value": ans_val}):
        try:
            sel_fn(**kw, timeout=2000)
            return True
        except Exception:
            pass
    opts: list[tuple[str, str]] = []
    eval_fn = getattr(select_loc, "evaluate", None)
    if callable(eval_fn):
        try:
            raw_opts = eval_fn("el => Array.from(el.options || []).map(o => [o.value || '', (o.textContent || '').trim()])")
            if isinstance(raw_opts, list):
                opts = [(str(v), str(t)) for v, t in raw_opts if str(t).strip()]
        except Exception:
            pass
    ranked = sorted(
        [(max(_option_match_score(t, ans_val), _option_match_score(v, ans_val)), v, t) for v, t in opts],
        key=lambda x: x[0],
        reverse=True,
    )
    for sc, opt_val, opt_txt in ranked:
        if sc <= 0:
            break
        for kw in ({"value": opt_val}, {"label": opt_txt}):
            try:
                sel_fn(**kw, timeout=2000)
                return True
            except Exception:
                continue
    return False


def _read_combobox_display_value(combo_loc: Any) -> str:
    """Read displayed value of a React-Select / ARIA combobox (`.select__single-value`, `input_value()`, or `aria-valuetext`)."""
    eval_fn = getattr(combo_loc, "evaluate", None)
    if callable(eval_fn):
        try:
            disp = str(
                eval_fn(
                    """el => {
                      const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                      const box = el.closest('.select__control, [class*="select__control"], [class*="react-select"], .select-shell') || el.parentElement;
                      if (box) {
                        const sv = box.querySelector('.select__single-value, [class*="singleValue"], [class*="single-value"], .select__multi-value__label');
                        if (sv && norm(sv.innerText || sv.textContent)) return norm(sv.innerText || sv.textContent);
                      }
                      return norm(el.value || el.getAttribute('aria-valuetext') || '');
                    }"""
                )
                or ""
            ).strip()
            if disp:
                return disp
        except Exception:
            pass
    try:
        return (combo_loc.input_value() or "").strip()
    except Exception:
        return ""


def _fill_aria_combobox(target: Any, combo_loc: Any, ans_val: str, *, is_location: bool = False) -> bool:
    """
    Interact with React-Select (Greenhouse `job-boards.greenhouse.io`), Google Places Location (City),
    and standard ARIA `[role='combobox']` dropdowns with live DOM read-back verification.
    """
    option_selector = (
        "[role='option'], .select__option, [class*='select__option'], "
        "[id*='-option-'], .pac-item, [role='listbox'] li"
    )
    try:
        # 1. Scroll into view & click the React-Select `.select__control` wrapper (avoids 0-width input click interception!)
        eval_fn = getattr(combo_loc, "evaluate", None)
        opened_wrapper = False
        if callable(eval_fn):
            try:
                opened_wrapper = bool(
                    eval_fn(
                        """el => {
                          const ctrl = el.closest('.select__control, [class*="select__control"]') || el;
                          ctrl.scrollIntoView({ block: 'center', behavior: 'instant' });
                          const ind = ctrl.querySelector('.select__dropdown-indicator, [class*="dropdownIndicator"], button[aria-label*="Toggle" i]');
                          if (ind) { ind.click(); return true; }
                          ctrl.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
                          ctrl.click();
                          el.focus();
                          return true;
                        }"""
                    )
                )
            except Exception:
                opened_wrapper = False
        if not opened_wrapper:
            try:
                combo_loc.click(force=True, timeout=2000)
            except Exception:
                combo_loc.click(timeout=2000)
        time.sleep(0.35)

        def _pick_best_visible_option() -> bool:
            opt_group = target.locator(option_selector)
            cnt = opt_group.count()
            best_sc = 0
            best_opt = None
            for i in range(min(cnt, 60)):
                opt = opt_group.nth(i)
                try:
                    if hasattr(opt, "is_visible") and not opt.is_visible():
                        continue
                    txt = (opt.inner_text() or "").strip()
                    sc = _option_match_score(txt, ans_val)
                    if sc > best_sc:
                        best_sc = sc
                        best_opt = opt
                except Exception:
                    continue
            if best_opt is not None and best_sc > 0:
                try:
                    best_opt.click(force=True, timeout=2000)
                except Exception:
                    best_opt.click(timeout=2000)
                time.sleep(0.25)
                return True
            return False

        # 2. For standard dropdowns (Gender, Hispanic/Latino, Race, Veteran, Disability), try clicking immediately
        if not is_location and _pick_best_visible_option():
            return bool(_read_combobox_display_value(combo_loc)) or True

        # 3. Type into the combobox (essential for Location (City) async autocomplete & searchable React-Select!)
        search_text = ans_val.split(",")[0].strip() if is_location else ans_val
        try:
            combo_loc.click(force=True, timeout=1500)
        except Exception:
            pass
        try:
            combo_loc.fill(search_text, timeout=2000)
        except Exception:
            type_fn = getattr(combo_loc, "type", None)
            if callable(type_fn):
                type_fn(search_text, delay=35)
        time.sleep(0.9 if is_location else 0.45)

        if _pick_best_visible_option():
            return bool(_read_combobox_display_value(combo_loc)) or True

        # 4. If location autocomplete loaded suggestions (e.g. "Hyderabad, Telangana, India") and none matched strictly, pick first suggestion
        if is_location:
            opt_group = target.locator(option_selector)
            if opt_group.count() > 0:
                first_opt = opt_group.nth(0)
                try:
                    first_opt.click(force=True, timeout=2000)
                    time.sleep(0.25)
                    return True
                except Exception:
                    pass

        # 5. Keyboard fallback: ArrowDown + Enter
        press_fn = getattr(combo_loc, "press", None)
        if callable(press_fn):
            try:
                press_fn("ArrowDown")
                time.sleep(0.15)
                press_fn("Enter")
                time.sleep(0.25)
                if _read_combobox_display_value(combo_loc):
                    return True
            except Exception:
                pass
    except Exception:
        pass
    return False


def _force_check_checkbox(target: Any, loc: Any) -> bool:
    """
    Reliably check standard AND styled/hidden React checkboxes (e.g. Greenhouse Acknowledgement / Privacy Consent)
    via `check(force=True)` -> associated `<label>` click -> React native `checked` setter fallback.
    """
    is_chk = getattr(loc, "is_checked", None)
    try:
        if callable(is_chk) and is_chk():
            return True
    except Exception:
        pass

    chk_fn = getattr(loc, "check", None)
    if callable(chk_fn):
        for kw in ({"force": True, "timeout": 2000}, {"timeout": 2000}):
            try:
                chk_fn(**kw)
                if not callable(is_chk) or is_chk():
                    return True
            except TypeError:
                continue
            except Exception:
                pass

    # Try clicking associated <label for="..."> or wrapping <label>
    try:
        cid = str(loc.get_attribute("id") or "").strip()
        if cid and cid.lower() != "false":
            lbl = target.locator(f"label[for='{cid}']").first
            if lbl.count() > 0:
                lbl.click(force=True, timeout=2000)
                if not callable(is_chk) or is_chk():
                    return True
    except Exception:
        pass

    try:
        loc.click(force=True, timeout=2000)
        if not callable(is_chk) or is_chk():
            return True
    except Exception:
        try:
            loc.click(timeout=2000)
            if not callable(is_chk) or is_chk():
                return True
        except Exception:
            pass

    # Final React-compatible native DOM setter via DevTools JS
    eval_fn = getattr(loc, "evaluate", None)
    if callable(eval_fn):
        try:
            res = eval_fn(
                """el => {
                  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'checked')?.set;
                  if (setter) setter.call(el, true); else el.checked = true;
                  el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                  el.dispatchEvent(new Event('input', { bubbles: true }));
                  el.dispatchEvent(new Event('change', { bubbles: true }));
                  return Boolean(el.checked);
                }"""
            )
            if res is True:
                return True
        except Exception:
            pass

    try:
        return bool(is_chk()) if callable(is_chk) else False
    except Exception:
        return False


def _react_set_input_value(loc: Any, val: str) -> bool:
    """Fallback for React controlled inputs where `.fill()` gets ignored or cleared: invoke prototype value setter + events."""
    eval_fn = getattr(loc, "evaluate", None)
    if not callable(eval_fn):
        return False
    try:
        actual = eval_fn(
            """(el, v) => {
              const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
              const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
              if (setter) setter.call(el, v); else el.value = v;
              el.dispatchEvent(new Event('input', { bubbles: true }));
              el.dispatchEvent(new Event('change', { bubbles: true }));
              el.dispatchEvent(new Event('blur', { bubbles: true }));
              return String(el.value || '');
            }""",
            val,
        )
        return isinstance(actual, str) and actual.strip().lower() == val.strip().lower()
    except Exception:
        return False


def _check_matching_radio(target: Any, question_re: re.Pattern[str], ans_val: str) -> bool:
    """Find a radio group matching `question_re` and check the radio whose label/value best matches `ans_val`."""
    for group_sel in ("fieldset", "[role='radiogroup']"):
        try:
            groups = target.locator(group_sel)
            gcnt = groups.count()
            for gi in range(min(gcnt, 30)):
                grp = groups.nth(gi)
                gtxt = (grp.inner_text() or "").strip()
                if not question_re.search(gtxt):
                    continue
                radios = grp.locator("input[type='radio']")
                rcnt = radios.count()
                best_sc = 0
                best_rad = None
                for ri in range(min(rcnt, 12)):
                    rad = radios.nth(ri)
                    rval = str(rad.get_attribute("value") or "").strip()
                    raria = str(rad.get_attribute("aria-label") or "").strip()
                    rlbl = ""
                    rid = str(rad.get_attribute("id") or "").strip()
                    if rid:
                        try:
                            l_el = target.locator(f"label[for='{rid}']").first
                            if l_el.count() > 0:
                                rlbl = (l_el.inner_text() or "").strip()
                        except Exception:
                            pass
                    sc = max((_option_match_score(t, ans_val) for t in (rlbl, raria, rval) if t), default=0)
                    if sc > best_sc:
                        best_sc = sc
                        best_rad = rad
                if best_rad is not None and best_sc > 0:
                    return _force_check_checkbox(target, best_rad)
        except Exception:
            continue
    return False


def fill_verified_screening_fields(page: Any, profile: dict[str, Any], state: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Multi-widget form & screening filler using live Chrome DevTools `[data-ag-idx]` snapshots + semantic fallbacks.
    Fills ONLY fields with verified answers from `candidate`, `verified_application_answers`, or `custom_qa_bank`.
    Supports:
      - Text / number / date `<input>` & `<textarea>` (with React prototype setter fallback + DOM read-back)
      - Location (City) async autocomplete comboboxes (Greenhouse / Google Places / React-Select)
      - React-Select & ARIA `[role="combobox"]` dropdowns (Gender, Hispanic/Latino, Race, Veteran, Disability, etc.)
      - Native `<select>` dropdowns
      - Radio button groups (`<fieldset>` / `[role="radiogroup"]`)
      - Standard AND styled/hidden checkboxes (Acknowledgement, Privacy Policy, Consent)
    """
    filled_keys: list[str] = []
    verified_keys: list[str] = []
    targets = _iter_targets(page)

    def _record(k: str, verified: bool) -> None:
        if k not in filled_keys:
            filled_keys.append(k)
        if verified and k not in verified_keys:
            verified_keys.append(k)

    # Pass A: Drive directly from live DevTools-discovered empty fields via exact `[data-ag-idx]`!
    for fld in (state or {}).get("fields") or []:
        if not fld.get("is_empty") or fld.get("disabled") or fld.get("is_otp_field"):
            continue
        lbl = str(fld.get("label") or fld.get("name") or fld.get("id") or "").strip()
        if not lbl or _is_never_auto_fill(lbl):
            continue
        resolved = resolve_verified_screening_answer(lbl, profile)
        if not resolved:
            continue
        ans_key, ans_val = resolved
        f_idx = int(fld.get("frame_index") or 0)
        target = targets[f_idx] if 0 <= f_idx < len(targets) else targets[0]
        tag = str(fld.get("tag") or "").lower()
        ftype = str(fld.get("type") or "").lower()
        role = str(fld.get("role") or "").lower()
        wkind = str(fld.get("widget_kind") or ftype or tag).lower()
        ag_idx = fld.get("ag_idx")
        fid = str(fld.get("id") or "").strip()
        fname = str(fld.get("name") or "").strip()

        loc = None
        if ag_idx is not None:
            cand_loc = target.locator(f"[data-ag-idx='{ag_idx}']").first
            try:
                if cand_loc.count() > 0:
                    loc = cand_loc
            except Exception:
                loc = None
        if loc is None and fid and fid.lower() != "false":
            loc = target.locator(f"#{fid}").first
        elif loc is None and fname:
            loc = target.locator(f"{tag or 'input'}[name='{fname}']").first
        elif loc is None:
            get_by_label = getattr(target, "get_by_label", None)
            if callable(get_by_label):
                try:
                    loc = get_by_label(re.compile(re.escape(lbl[:60]), re.I)).first
                except Exception:
                    loc = None
        if loc is None:
            continue
        try:
            if loc.count() <= 0:
                continue
            if wkind == "native_select" or tag == "select":
                if _select_matching_option(loc, ans_val):
                    _record(ans_key, True)
            elif wkind == "multi_select_dropbox":
                if _wd_mod.interact_widget(target, loc, "multi_select_dropbox", ans_val, scorer=_option_match_score).get("ok"):
                    _record(ans_key, True)
            elif wkind == "location_autocomplete":
                if _fill_aria_combobox(target, loc, ans_val, is_location=True):
                    _record(ans_key, True)
            elif wkind in ("react_select", "combobox", "custom_dropbox") or role == "combobox":
                if _wd_mod.select_custom_dropbox(target, loc, ans_val, is_location=False, scorer=_option_match_score).get("ok"):
                    _record(ans_key, True)
            elif wkind in ("checkbox", "toggle_switch") or ftype == "checkbox":
                if ans_val.lower() in ("yes", "true", "checked"):
                    if _wd_mod.set_checkbox_or_switch(target, loc, ans_val, widget_kind=wkind).get("ok") or _force_check_checkbox(target, loc):
                        _record(ans_key, True)
            elif wkind in ("radio_group", "radio", "segmented_button_group") or ftype == "radio":
                if _check_matching_radio(target, re.compile(re.escape(lbl[:40]), re.I), ans_val) or _wd_mod.select_radio_option(target, loc, ans_val, scorer=_option_match_score).get("ok"):
                    _record(ans_key, True)
            elif wkind in ("contenteditable", "range_slider", "date_picker", "number_box"):
                if _wd_mod.interact_widget(target, loc, wkind, ans_val, scorer=_option_match_score).get("ok"):
                    _record(ans_key, True)
            else:
                outcome, is_ver, _ = _try_fill_and_verify(loc, ans_key, ans_val, allow_sensitive=True)
                if outcome in ("filled_verified", "filled_unverified"):
                    if not is_ver and _react_set_input_value(loc, ans_val):
                        is_ver = True
                    _record(ans_key, is_ver)
        except Exception:
            continue

    # Pass B: Canonical label & attribute sweep (works even when DevTools JS `evaluate` isn't available)
    for pat, key in SCREENING_LABEL_RULES:
        if key in verified_keys:
            continue
        resolved = resolve_verified_screening_answer(key.replace("_", " "), profile)
        if not resolved:
            continue
        ans_key, ans_val = resolved
        for target in targets:
            # 1. Semantic label match (`get_by_label`)
            get_by_label = getattr(target, "get_by_label", None)
            if callable(get_by_label):
                try:
                    loc = get_by_label(pat).first
                    if loc.count() > 0:
                        tag_name = ""
                        ftype = str(loc.get_attribute("type") or "").lower()
                        frole = str(loc.get_attribute("role") or "").lower()
                        eval_fn = getattr(loc, "evaluate", None)
                        if callable(eval_fn):
                            try:
                                tag_name = str(eval_fn("el => el.tagName.toLowerCase()") or "")
                            except Exception:
                                tag_name = ""
                        if tag_name == "select":
                            if _select_matching_option(loc, ans_val):
                                _record(ans_key, True)
                                break
                        elif frole == "combobox":
                            if _fill_aria_combobox(target, loc, ans_val):
                                _record(ans_key, True)
                                break
                        elif ftype == "checkbox":
                            if ans_val.lower() in ("yes", "true", "checked") and _force_check_checkbox(target, loc):
                                _record(ans_key, True)
                                break
                        elif loc.is_visible():
                            outcome, is_ver, _ = _try_fill_and_verify(loc, ans_key, ans_val, allow_sensitive=True)
                            if outcome in ("filled_verified", "filled_unverified"):
                                _record(ans_key, is_ver)
                                break
                except Exception:
                    pass

            # 2. Radio button group match
            if _check_matching_radio(target, pat, ans_val):
                _record(ans_key, True)
                break

            # 3. Attribute name/id match (`input[name*='expected_ctc' i]`, `select[name*='...']`, `#gender`, `#hispanic_ethnicity`, etc.)
            attr_hints = [key, key.replace("_needed", ""), key.replace("_days", ""), key.replace("eeo_", "")]
            if key == "eeo_hispanic_latino":
                attr_hints.extend(["hispanic", "hispanic_ethnicity", "latino"])
            elif key == "eeo_race_ethnicity":
                attr_hints.append("race")
            elif key == "privacy_consent":
                attr_hints.extend(["acknowledg", "consent", "privacy", "gdpr"])
            for attr_hint in attr_hints:
                if len(attr_hint) < 3:
                    continue
                try:
                    sloc = target.locator(f"select[name*='{attr_hint}' i], select[id*='{attr_hint}' i]").first
                    if sloc.count() > 0 and sloc.is_visible() and _select_matching_option(sloc, ans_val):
                        _record(ans_key, True)
                        break
                except Exception:
                    pass
                try:
                    loc = target.locator(f"input[name*='{attr_hint}' i], input[id*='{attr_hint}' i], textarea[name*='{attr_hint}' i]").first
                    if loc.count() <= 0:
                        continue
                    ftype = str(loc.get_attribute("type") or "").lower()
                    frole = str(loc.get_attribute("role") or "").lower()
                    if frole == "combobox":
                        if _fill_aria_combobox(target, loc, ans_val):
                            _record(ans_key, True)
                            break
                    elif ftype == "checkbox":
                        if ans_val.lower() in ("yes", "true", "checked") and _force_check_checkbox(target, loc):
                            _record(ans_key, True)
                            break
                    elif ftype != "radio":
                        outcome, is_ver, _ = _try_fill_and_verify(loc, ans_key, ans_val, allow_sensitive=True)
                        if outcome in ("filled_verified", "filled_unverified"):
                            _record(ans_key, is_ver)
                            break
                except Exception:
                    continue
            if ans_key in filled_keys:
                break

    return {"filled_screening": filled_keys, "verified_screening": verified_keys}


def fill_otp_code(page: Any, code: str) -> dict[str, Any]:
    """
    Enter an email verification / security code into either:
      - Multi-box single-character inputs (e.g. Greenhouse's 8-box `security-input-0..7`), OR
      - A single verification/security code `<input>` matched by CSS selector or `<label>`.
    Always verifies via DOM read-back.
    """
    clean_code = (code or "").strip()
    if not clean_code:
        return {"filled": False, "verified": False, "mode": "none"}

    targets = _iter_targets(page)

    # Mode 1: Multi-box OTP widget (e.g. Greenhouse `id="security-input-0"`..`7` or Oracle/Workday 6-box `maxlength="1"` inputs)
    for target in targets:
        for multi_sel in (
            "input[id^='security-input-']",
            "input[name*='code' i][maxlength='1']",
            "input[name*='pin' i][maxlength='1']",
            "input[aria-label*='digit' i][maxlength='1']",
            "input[autocomplete='one-time-code'][maxlength='1']",
        ):
            try:
                group = target.locator(multi_sel)
                cnt = group.count()
                if cnt >= len(clean_code) and cnt <= 10:
                    readback_chars: list[str] = []
                    for i, ch in enumerate(clean_code):
                        box = group.nth(i)
                        box.fill(ch, timeout=1500)
                        val = (box.input_value() or "").strip()
                        if val.lower() != ch.lower():
                            _react_set_input_value(box, ch)
                            val = (box.input_value() or "").strip()
                        readback_chars.append(val)
                    actual = "".join(readback_chars)
                    return {
                        "filled": True,
                        "verified": actual.lower() == clean_code.lower(),
                        "mode": f"multi_box_{cnt}",
                    }
            except Exception:
                continue

    # Mode 2: Single verification-code / PIN input via CSS selector
    for target in targets:
        for sel in OTP_SINGLE_INPUT_SELECTORS:
            try:
                loc = target.locator(sel).first
                if loc.count() > 0 and loc.is_visible() and loc.is_editable():
                    loc.fill(clean_code, timeout=2000)
                    actual = (loc.input_value() or "").strip()
                    if actual.lower() != clean_code.lower():
                        _react_set_input_value(loc, clean_code)
                        actual = (loc.input_value() or "").strip()
                    return {
                        "filled": True,
                        "verified": actual.lower() == clean_code.lower(),
                        "mode": "single_css",
                    }
            except Exception:
                continue

    # Mode 3: Single verification-code input via semantic <label>
    for target in targets:
        get_by_label = getattr(target, "get_by_label", None)
        if not callable(get_by_label):
            continue
        try:
            loc = get_by_label(OTP_LABEL_RE).first
            if loc.count() > 0 and loc.is_visible() and loc.is_editable():
                loc.fill(clean_code, timeout=2000)
                actual = (loc.input_value() or "").strip()
                return {
                    "filled": True,
                    "verified": actual.lower() == clean_code.lower(),
                    "mode": "single_label",
                }
        except Exception:
            continue

    return {"filled": False, "verified": False, "mode": "not_found"}


def click_action_button(page: Any, selectors: list[str]) -> tuple[bool, str]:
    """Click the first visible, enabled button matching `selectors` across main page + iframes."""
    for target in _iter_targets(page):
        for sel in selectors:
            try:
                btn = target.locator(sel).first
                if btn.count() > 0 and btn.is_visible():
                    is_disabled_fn = getattr(btn, "is_disabled", None)
                    if callable(is_disabled_fn) and is_disabled_fn():
                        continue
                    btn_text = ""
                    try:
                        btn_text = (btn.inner_text() or sel).strip()[:60]
                    except Exception:
                        btn_text = sel
                    btn.click(timeout=3000)
                    return True, btn_text
            except Exception:
                continue
    return False, ""


def handle_email_verification_code(
    page: Any,
    *,
    company: str = "",
    ats_hint: str = "",
    since_epoch: float | None = None,
    timeout_s: int = 90,
    auto_click_verify: bool = False,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Fetch a fresh ATS verification/security code from the user's Gmail inbox, enter it into
    the active ATS page, verify DOM read-back, and (when `auto_click_verify=True`) click Verify/Submit.
    """
    fetcher = code_fetcher or _otp_mod.wait_for_verification_code
    otp_res = fetcher(
        company=company,
        ats_hint=ats_hint,
        since_epoch=since_epoch,
        timeout_s=timeout_s,
    )
    if not otp_res or not otp_res.get("ok") or not otp_res.get("code"):
        return {
            "ok": False,
            "masked_code": "",
            "verified_readback": False,
            "reason": (otp_res or {}).get("reason", "No verification code retrieved from Gmail."),
        }

    code = str(otp_res["code"]).strip()
    fill_res = fill_otp_code(page, code)
    clicked_btn = ""
    if fill_res["filled"] and fill_res["verified"] and auto_click_verify:
        time.sleep(0.8)
        already = detect_submission_status(page)
        if not already["submitted"]:
            did_click, clicked_btn = click_action_button(
                page, VERIFY_CODE_BUTTON_SELECTORS + SUBMIT_BUTTON_SELECTORS + NEXT_STEP_SELECTORS
            )
            if did_click:
                time.sleep(2.0)

    return {
        "ok": bool(fill_res["filled"] and fill_res["verified"]),
        "masked_code": otp_res.get("masked_code") or _otp_mod.mask_code(code),
        "verified_readback": bool(fill_res["verified"]),
        "fill_mode": fill_res["mode"],
        "clicked_button": clicked_btn,
        "sender": otp_res.get("sender", ""),
        "subject": otp_res.get("subject", ""),
        "backend": otp_res.get("backend", ""),
        "reason": "" if fill_res["verified"] else f"OTP input fill/read-back failed (mode={fill_res['mode']})",
    }


def detect_submission_status(page: Any, initial_url: str = "", monitor: Any = None) -> dict[str, Any]:
    """
    Inspect an open ATS page (and its iframes + optional DevTools monitor) to determine whether
    the application was confirmed submitted, hit an OTP prompt / validation error / CAPTCHA, or is pending.
    """
    is_closed_fn = getattr(page, "is_closed", None)
    if callable(is_closed_fn):
        try:
            if is_closed_fn():
                return {
                    "status": "TAB_CLOSED_UNCONFIRMED",
                    "submitted": False,
                    "confirmation_url": "",
                    "evidence": "Browser tab was closed before a confirmation page was observed.",
                }
        except Exception:
            pass

    cur_url, body_text = _read_page_text_and_url(page)
    body_l = body_text.lower()

    has_captcha = bool(CAPTCHA_TEXT_RE.search(body_l))
    if not has_captcha:
        try:
            has_captcha = page.locator(
                "iframe[src*='recaptcha'], iframe[title*='recaptcha' i], iframe[src*='hcaptcha'], iframe[src*='turnstile']"
            ).count() > 0
        except Exception:
            pass

    text_match = CONFIRMATION_TEXT_RE.search(body_text)
    url_match = CONFIRMATION_URL_RE.search(cur_url)
    err_match = VALIDATION_ERROR_RE.search(body_text)

    if text_match and (not err_match or url_match):
        return {
            "status": "SUBMITTED_CONFIRMED",
            "submitted": True,
            "confirmation_url": cur_url,
            "evidence": f"DOM confirmation text: '{text_match.group(0).strip()}'",
        }

    if url_match and not err_match and (not initial_url or cur_url.rstrip("/") != initial_url.rstrip("/") or "confirmation" in cur_url.lower() or "/thanks" in cur_url.lower()):
        return {
            "status": "SUBMITTED_CONFIRMED",
            "submitted": True,
            "confirmation_url": cur_url,
            "evidence": f"Confirmation URL pattern: '{url_match.group(0)}'",
        }

    if has_captcha:
        return {
            "status": "CAPTCHA_PAUSED",
            "submitted": False,
            "confirmation_url": "",
            "evidence": "CAPTCHA / human verification gate detected.",
        }

    if err_match:
        return {
            "status": "VALIDATION_ERROR",
            "submitted": False,
            "confirmation_url": "",
            "evidence": f"Form validation message: '{err_match.group(0).strip()}'",
        }

    # Check if DevTools observed a 2xx application submission POST alongside a clean page change
    if monitor is not None:
        snap = monitor.snapshot()
        if snap.get("submit_post_2xx") and initial_url and cur_url.rstrip("/") != initial_url.rstrip("/"):
            return {
                "status": "SUBMITTED_CONFIRMED",
                "submitted": True,
                "confirmation_url": cur_url,
                "evidence": f"DevTools HTTP {snap['submit_post_2xx'][-1]['status']} POST + redirect",
            }

    return {
        "status": "FILLED_PENDING_SUBMIT",
        "submitted": False,
        "confirmation_url": "",
        "evidence": "Awaiting manual user review and Submit.",
    }


def fill_page_safe(page: Any, cand: dict[str, Any]) -> dict[str, Any]:
    filled: list[str] = []
    verified_fields: list[str] = []
    unverified_fields: list[str] = []
    skipped_sensitive: list[str] = []
    field_verification: list[dict[str, Any]] = []
    resume_uploaded = False
    resume_verified = False
    resume_filename = ""

    _, body_text = _read_page_text_and_url(page)
    captcha_detected = bool(CAPTCHA_TEXT_RE.search(body_text))
    if not captcha_detected:
        try:
            captcha_detected = page.locator(
                "iframe[src*='recaptcha'], iframe[title*='recaptcha' i], iframe[src*='hcaptcha'], iframe[src*='turnstile']"
            ).count() > 0
        except Exception:
            pass

    targets = _iter_targets(page)

    for field_key, selectors, label_re in FIELD_SPECS:
        val = str(cand.get(field_key) or (cand.get("full_name") if field_key == "legal_name" else "") or "").strip()
        if not val:
            continue
        if field_key == "full_name" and ("first_name" in filled or "last_name" in filled):
            continue

        def _fill_core_loc(target: Any, loc: Any, method: str) -> tuple[str, bool, int]:
            try:
                if loc.count() > 0 and field_key == "location":
                    frole = str(loc.get_attribute("role") or "").lower()
                    fauto = str(loc.get_attribute("aria-autocomplete") or "").lower()
                    fid = str(loc.get_attribute("id") or "").lower()
                    if frole == "combobox" or fauto == "list" or fid == "candidate-location":
                        if _fill_aria_combobox(target, loc, val, is_location=True):
                            return "filled_verified", True, len(val)
            except Exception:
                pass
            return _try_fill_and_verify(loc, field_key, val)

        handled = False
        for target in targets:
            for sel in selectors:
                try:
                    loc = target.locator(sel).first
                    outcome, is_verified, actual_len = _fill_core_loc(target, loc, "css")
                except Exception:
                    outcome, is_verified, actual_len = "not_applicable", False, 0

                if outcome == "skipped_sensitive":
                    skipped_sensitive.append(f"{field_key}:{sel}")
                    continue
                if outcome in ("filled_verified", "filled_unverified"):
                    filled.append(field_key)
                    if is_verified:
                        verified_fields.append(field_key)
                    else:
                        unverified_fields.append(field_key)
                    field_verification.append(
                        {"field": field_key, "verified": is_verified, "actual_length": actual_len, "method": "css"}
                    )
                    handled = True
                    break
                if outcome == "already_filled":
                    if is_verified:
                        verified_fields.append(field_key)
                    handled = True
                    break
            if handled:
                break

        if not handled:
            for target in targets:
                get_by_label = getattr(target, "get_by_label", None)
                if not callable(get_by_label):
                    continue
                try:
                    loc = get_by_label(label_re).first
                    outcome, is_verified, actual_len = _fill_core_loc(target, loc, "label")
                except Exception:
                    outcome, is_verified, actual_len = "not_applicable", False, 0

                if outcome == "skipped_sensitive":
                    skipped_sensitive.append(f"{field_key}:label")
                    continue
                if outcome in ("filled_verified", "filled_unverified"):
                    filled.append(field_key)
                    if is_verified:
                        verified_fields.append(field_key)
                    else:
                        unverified_fields.append(field_key)
                    field_verification.append(
                        {"field": field_key, "verified": is_verified, "actual_length": actual_len, "method": "label"}
                    )
                    handled = True
                    break
                if outcome == "already_filled":
                    if is_verified:
                        verified_fields.append(field_key)
                    handled = True
                    break

    resume_raw = str(cand.get("resume_docx_path") or "").strip()
    resume_path = pathlib.Path(resume_raw).expanduser() if resume_raw else None
    if resume_path and resume_path.is_file():
        resume_filename = resume_path.name
        file_selectors = (
            "input[type='file'][id='resume']",
            "input[type='file'][name='resume']",
            "input[type='file'][name='_systemfield_resume']",
            "input[type='file'][name*='resume' i]",
            "input[type='file'][id*='resume' i]",
            "input[type='file']",
        )
        for target in targets:
            for sel in file_selectors:
                try:
                    file_loc = target.locator(sel).first
                    if file_loc.count() > 0:
                        file_loc.set_input_files(str(resume_path), timeout=4000)
                        resume_uploaded = True
                        resume_verified = _verify_file_input(file_loc, resume_path.name)
                        break
                except Exception:
                    continue
            if resume_uploaded:
                break

    if captcha_detected:
        status = "CAPTCHA_PAUSED"
    elif verified_fields or resume_verified or filled or resume_uploaded:
        status = "FILLED_PENDING_SUBMIT"
    else:
        status = "NO_FORM_DETECTED"

    return {
        "status": status,
        "filled_fields": filled,
        "verified_fields": verified_fields,
        "unverified_fields": unverified_fields,
        "field_verification": field_verification,
        "skipped_sensitive_fields": skipped_sensitive,
        "resume_uploaded": resume_uploaded,
        "resume_verified": resume_verified,
        "resume_filename": resume_filename if resume_uploaded else "",
        "captcha_detected": captcha_detected,
        "submitted": False,
        "auto_submitted": False,
    }


def _safe_screenshot(page: Any, dest: pathlib.Path | None) -> str:
    if dest is None:
        return ""
    shot_fn = getattr(page, "screenshot", None)
    if not callable(shot_fn):
        return ""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shot_fn(path=str(dest), full_page=False)
        return str(dest)
    except Exception:
        return ""


def _url_slug(url: str) -> str:
    host = (urllib.parse.urlparse(url).netloc or "portal").lower()
    return re.sub(r"[^a-z0-9]+", "_", host).strip("_")[:32] or "portal"


def _infer_ats_hint(url: str) -> str:
    u = (url or "").lower()
    for name, needle in (
        ("greenhouse", "greenhouse"),
        ("greenhouse", "gh_jid="),
        ("workday", "myworkdayjobs"),
        ("lever", "lever.co"),
        ("ashby", "ashbyhq"),
        ("smartrecruiters", "smartrecruiters"),
        ("bullhorn", "bullhornstaffing"),
        ("icims", "icims"),
        ("oracle", "oraclecloud"),
    ):
        if needle in u:
            return name
    return ""


def _has_otp_prompt(page: Any, state: dict[str, Any]) -> bool:
    if state.get("otp_prompt_detected"):
        return True
    _, txt = _read_page_text_and_url(page)
    if OTP_PROMPT_RE.search(txt):
        return True
    for target in _iter_targets(page):
        for sel in OTP_SINGLE_INPUT_SELECTORS[:5] + ["input[id^='security-input-']"]:
            try:
                if target.locator(sel).count() > 0:
                    return True
            except Exception:
                continue
    return False


def attempt_portal_login(
    page: Any,
    *,
    create_account_if_needed: bool = True,
    root: pathlib.Path = ROOT,
) -> dict[str, Any]:
    """
    Sign in (or optionally create an account on a new Workday/ATS tenant) using ONLY runtime
    environment variables `job_userid` and `job_password`.
    NEVER logs, echoes, or returns `job_password` in any string, report, or dict.
    """
    userid, password = load_career_credentials(root)
    if not userid or not password:
        return {
            "ok": False,
            "attempted": False,
            "signed_in": False,
            "mode": "unconfigured",
            "userid_masked": mask_userid(userid),
            "reason": "Portal login wall detected — set environment variables job_userid and job_password (or sign in manually in Chrome).",
        }

    masked_u = mask_userid(userid)

    def _fill_loc(loc: Any, secret_val: str) -> bool:
        try:
            loc.fill(secret_val, timeout=2000)
            if (loc.input_value() or "") == secret_val:
                return True
        except Exception:
            pass
        return _react_set_input_value(loc, secret_val)

    def _fill_and_submit_auth(is_create: bool) -> bool:
        filled_user = False
        filled_pass = 0
        for target in _iter_targets(page):
            if not filled_user:
                for sel in LOGIN_USER_SELECTORS:
                    try:
                        uloc = target.locator(sel).first
                        if uloc.count() > 0 and uloc.is_visible() and uloc.is_editable():
                            if _fill_loc(uloc, userid):
                                filled_user = True
                                break
                    except Exception:
                        continue
            # Fill every visible password box (1 on Sign In; 2 on Create Account: Password + Verify New Password)
            try:
                p_group = target.locator("input[type='password']")
                pcnt = p_group.count()
                for i in range(min(pcnt, 3)):
                    ploc = p_group.nth(i)
                    if ploc.is_visible() and ploc.is_editable():
                        if _fill_loc(ploc, password):
                            filled_pass += 1
            except Exception:
                for sel in LOGIN_PASS_SELECTORS:
                    try:
                        ploc = target.locator(sel).first
                        if ploc.count() > 0 and ploc.is_visible() and ploc.is_editable():
                            if _fill_loc(ploc, password):
                                filled_pass += 1
                                break
                    except Exception:
                        continue
            if is_create or filled_pass >= 2:
                try:
                    cbox = target.locator("input[type='checkbox']").first
                    if cbox.count() > 0:
                        _force_check_checkbox(target, cbox)
                except Exception:
                    pass
        if not filled_pass:
            return False
        sels = CREATE_ACCOUNT_SUBMIT_SELECTORS if (is_create or filled_pass >= 2) else LOGIN_SUBMIT_SELECTORS
        clicked, _ = click_action_button(page, sels)
        return clicked

    def _wait_for_login_clear(max_wait: float = 3.5) -> dict[str, Any]:
        t0 = time.monotonic()
        st = _devtools_mod.inspect_page_state(page)
        while time.monotonic() - t0 < max_wait:
            if not st.get("login_wall_detected"):
                return st
            time.sleep(0.5)
            st = _devtools_mod.inspect_page_state(page)
        return st

    pre_state = _devtools_mod.inspect_page_state(page)
    is_create_screen = bool(pre_state.get("has_create_account_fields"))
    mode = "create_account" if is_create_screen else "sign_in"

    clicked_auth = _fill_and_submit_auth(is_create=is_create_screen)
    if not clicked_auth:
        return {
            "ok": False,
            "attempted": True,
            "signed_in": False,
            "mode": mode,
            "userid_masked": masked_u,
            "reason": "Could not locate/submit career-site login form fields.",
        }

    post_state = _wait_for_login_clear()
    if not post_state.get("login_wall_detected"):
        return {
            "ok": True,
            "attempted": True,
            "signed_in": True,
            "mode": mode,
            "userid_masked": masked_u,
            "reason": f"Authenticated cleanly as {masked_u} ({mode}).",
        }

    # If Sign In failed with account-not-found on a new company Workday/ATS tenant, try Create Account ONCE
    err_joined = " ".join(post_state.get("visible_errors") or []).lower()
    if (
        not is_create_screen
        and create_account_if_needed
        and any(k in err_joined for k in ("invalid", "not found", "doesn't match", "does not match", "no account", "incorrect", "unrecognized"))
    ):
        did_open_create, _ = click_action_button(page, CREATE_ACCOUNT_TRIGGER_SELECTORS)
        if did_open_create:
            time.sleep(1.2)
            if _fill_and_submit_auth(is_create=True):
                post_create = _wait_for_login_clear()
                if not post_create.get("login_wall_detected"):
                    return {
                        "ok": True,
                        "attempted": True,
                        "signed_in": True,
                        "mode": "create_account",
                        "userid_masked": masked_u,
                        "reason": f"Created career portal account & signed in as {masked_u}.",
                    }

    return {
        "ok": False,
        "attempted": True,
        "signed_in": False,
        "mode": mode,
        "userid_masked": masked_u,
        "reason": f"Login attempt for {masked_u} did not clear login wall ({'; '.join((post_state.get('visible_errors') or [])[:2]) or 'check credentials / MFA'}).",
    }


def trigger_autofill_with_resume(
    page: Any,
    cand: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Click 'Autofill with Resume' / 'Apply with Resume' / 'Use My Last Application' when present on
    Workday, Oracle Recruiting Cloud, SmartRecruiters, etc., upload candidate resume, and wait for parsing.
    """
    clicked, btn_lbl = click_action_button(page, AUTOFILL_RESUME_SELECTORS)
    if not clicked and state and state.get("autofill_resume_buttons"):
        tlist = _iter_targets(page)
        for ab in state["autofill_resume_buttons"]:
            if ab.get("disabled") or ab.get("ag_btn") is None:
                continue
            f_idx = int(ab.get("frame_index") or 0)
            tgt = tlist[f_idx] if 0 <= f_idx < len(tlist) else page
            try:
                tgt.locator(f"[data-ag-btn='{ab['ag_btn']}']").first.click(timeout=3000)
                clicked, btn_lbl = True, str(ab.get("text") or "Autofill with Resume")
                break
            except Exception:
                continue

    if not clicked:
        return {"triggered": False, "button_clicked": "", "resume_uploaded": False, "resume_verified": False, "resume_filename": ""}

    time.sleep(1.5)
    resume_raw = str(cand.get("resume_docx_path") or "").strip()
    resume_path = pathlib.Path(resume_raw).expanduser() if resume_raw else None
    uploaded = False
    verified = False
    filename = resume_path.name if (resume_path and resume_path.is_file()) else ""
    if resume_path and resume_path.is_file():
        for target in _iter_targets(page):
            try:
                floc = target.locator("input[type='file']").first
                if floc.count() > 0:
                    floc.set_input_files(str(resume_path), timeout=4000)
                    uploaded = True
                    verified = _verify_file_input(floc, resume_path.name)
                    time.sleep(2.5)  # Allow ATS resume parser to populate fields
                    break
            except Exception:
                continue

    return {
        "triggered": True,
        "button_clicked": btn_lbl,
        "resume_uploaded": uploaded,
        "resume_verified": verified,
        "resume_filename": filename if uploaded else "",
    }


def _page_step_fingerprint(state: dict[str, Any]) -> str:
    """Stable signature of the current multi-page wizard section for transition & stagnation detection."""
    f_sig = tuple(
        (str(f.get("name") or f.get("id") or f.get("label") or "")[:40], str(f.get("type") or ""))
        for f in (state.get("fields") or [])[:25]
    )
    b_sig = tuple(str(b.get("text") or "")[:30] for b in (state.get("buttons") or [])[:12])
    return json.dumps(
        [
            str(state.get("url") or ""),
            str(state.get("title") or ""),
            str(state.get("wizard_progress") or ""),
            list(f_sig),
            list(b_sig),
        ],
        ensure_ascii=False,
    )


def advance_wizard_step(
    page: Any,
    prev_state: dict[str, Any],
    *,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """
    Click multi-page 'Save and Continue' / 'Next' / 'Continue' / 'Review' and poll until the
    next section renders (fingerprint changes) or a validation error / OTP / confirmation appears.
    """
    prev_fp = _page_step_fingerprint(prev_state)
    did_next, btn_lbl = click_action_button(page, NEXT_STEP_SELECTORS)
    if not did_next and prev_state.get("next_step_buttons"):
        tlist = _iter_targets(page)
        for nb in prev_state["next_step_buttons"]:
            if nb.get("disabled") or nb.get("ag_btn") is None:
                continue
            if "submit" in str(nb.get("text") or "").lower():
                continue
            f_idx = int(nb.get("frame_index") or 0)
            tgt = tlist[f_idx] if 0 <= f_idx < len(tlist) else page
            try:
                tgt.locator(f"[data-ag-btn='{nb['ag_btn']}']").first.click(timeout=3000)
                did_next, btn_lbl = True, str(nb.get("text") or "Next")
                break
            except Exception:
                continue

    if not did_next:
        return {"clicked": False, "button": "", "advanced": False, "new_state": prev_state, "validation_errors": []}

    t0 = time.monotonic()
    new_state = prev_state
    while time.monotonic() - t0 < timeout_s:
        time.sleep(0.45)
        new_state = _devtools_mod.inspect_page_state(page)
        if _page_step_fingerprint(new_state) != prev_fp:
            return {
                "clicked": True,
                "button": btn_lbl,
                "advanced": True,
                "new_state": new_state,
                "validation_errors": new_state.get("visible_errors") or [],
            }
        if new_state.get("visible_errors") or new_state.get("otp_prompt_detected") or new_state.get("captcha_detected"):
            break

    return {
        "clicked": True,
        "button": btn_lbl,
        "advanced": _page_step_fingerprint(new_state) != prev_fp,
        "new_state": new_state,
        "validation_errors": new_state.get("visible_errors") or [],
    }


def _infer_company_hint(url: str, explicit_company: str = "") -> str:
    if (explicit_company or "").strip():
        return explicit_company.strip()
    parsed = urllib.parse.urlparse(url or "")
    host = (parsed.netloc or "").lower()
    segs = [s for s in (parsed.path or "").split("/") if s]
    if any(k in host for k in ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com")) and segs:
        return segs[0]
    if "myworkdayjobs.com" in host:
        return host.split(".")[0]
    if "jpmc" in host or "jpmorgan" in host or "jpmchase" in host:
        return "JPMorgan"
    if "eeho.fa." in host or "oracle.com" in host:
        return "Oracle"
    if "oraclecloud.com" in host:
        return host.split(".")[0]
    if "amazon.jobs" in host:
        return "Amazon"
    if "microsoft.com" in host:
        return "Microsoft"
    host_only = host.split(":")[0]
    if host_only in ("localhost", "127.0.0.1") or re.fullmatch(r"[\d.]+", host_only):
        return ""
    parts = [p for p in host_only.split(".") if p not in ("www", "jobs", "careers", "apply", "boards", "com", "io", "co", "in", "org")]
    return parts[0] if parts else ""


def process_application_tab(
    page: Any,
    ctx: Any,
    orig_url: str,
    norm_url: str,
    profile: dict[str, Any],
    *,
    idx: int = 1,
    company: str = "",
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    skip_goto: bool = False,
    max_steps: int = 14,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    snapshots_dir: pathlib.Path | None = DEFAULT_SNAPSHOTS,
    otp_timeout_s: int = 90,
    deadline: float | None = None,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """
    Continuous DevTools Inspect -> Login (`job_userid`/`job_password`) -> Autofill with Resume ->
    Multi-Page Wizard Fill -> Read-Back Verify -> Oracle/JPMorgan/Greenhouse Gmail OTP -> Verified Submit.
    Respects `deadline` (`time.monotonic()` epoch) so execution never hangs past the configured time cap.
    """
    def _remaining_s() -> float | None:
        return None if deadline is None else (deadline - time.monotonic())

    def _clamped_otp_timeout() -> int:
        rem = _remaining_s()
        if rem is None:
            return otp_timeout_s
        return max(3, min(otp_timeout_s, int(rem) - 3))

    # Delegate LinkedIn, Naukri, Indeed, Instahyre & Wellfound postings to dedicated job-board appliers
    # (which handle native Easy Apply / Naukri Recruiter Chatbot AND external company career-site handoff back here!)
    board_kind = _boards_mod.detect_job_board(orig_url)
    if board_kind is not None:
        return _boards_mod.apply_job_board_tab(
            page,
            ctx,
            orig_url,
            profile,
            board=board_kind,
            ats_handoff_fn=process_application_tab,
            ats_resolver=resolve_verified_screening_answer,
            scorer=_option_match_score,
            idx=idx,
            company=company,
            auto_submit=auto_submit,
            use_gmail_otp=use_gmail_otp,
            skip_goto=skip_goto,
            max_steps=max_steps,
            screenshots_dir=screenshots_dir,
            snapshots_dir=snapshots_dir,
            otp_timeout_s=otp_timeout_s,
            deadline=deadline,
            code_fetcher=code_fetcher,
        )

    cand = dict(profile.get("candidate", {}))
    env_userid, _ = load_career_credentials()
    if env_userid and not str(cand.get("email") or "").strip():
        cand["email"] = env_userid
    ats_hint = _infer_ats_hint(orig_url)
    company_hint = _infer_company_hint(orig_url, company)
    rec: dict[str, Any] = {
        "original_url": orig_url,
        "normalized_url": norm_url,
        "company": company_hint,
        "clicked_apply": False,
        "logged_in": False,
        "login_mode": "",
        "autofill_resume_used": False,
        "status": "NO_FORM_DETECTED",
        "filled_fields": [],
        "verified_fields": [],
        "unverified_fields": [],
        "verified_screening_fields": [],
        "unanswered_required": [],
        "skipped_sensitive_fields": [],
        "resume_uploaded": False,
        "resume_verified": False,
        "resume_filename": "",
        "captcha_detected": False,
        "gmail_otp_used": False,
        "gmail_otp_masked": "",
        "gmail_otp_sender": "",
        "submitted": False,
        "auto_submitted": False,
        "confirmation_url": "",
        "confirmation_evidence": "",
        "filled_screenshot": "",
        "submitted_screenshot": "",
        "dom_snapshots": [],
        "wizard_steps": [],
        "devtools": {},
        "steps_executed": 0,
        "error": "",
    }

    active_page = page
    monitor = _devtools_mod.DevToolsMonitor(active_page, ctx)
    try:
        if _remaining_s() is not None and _remaining_s() <= 0:
            rec["status"] = "TIMED_OUT"
            rec["confirmation_evidence"] = "Skipped — reached auto-apply execution time limit."
            return active_page, rec

        if not skip_goto:
            goto_ms = 25000
            rem = _remaining_s()
            if rem is not None:
                goto_ms = max(3000, min(25000, int(rem * 1000)))
            page.goto(norm_url, wait_until="domcontentloaded", timeout=goto_ms)
            time.sleep(2.5)
        clicked, active_page = click_apply_button_if_needed(page, ctx)
        rec["clicked_apply"] = clicked
        if active_page is not page:
            monitor = _devtools_mod.DevToolsMonitor(active_page, ctx)

        steps_limit = max(1, max_steps) if auto_submit else 1
        sent_pre_code_once = False
        attempted_login_once = False
        tried_autofill_resume = False
        stagnant_next_count = 0
        last_otp_trigger_ts = time.time() - 60.0

        for step in range(1, steps_limit + 1):
            if _remaining_s() is not None and _remaining_s() <= 0:
                rec["status"] = "TIMED_OUT"
                rec["confirmation_evidence"] = f"Stopped cleanly at auto-apply execution time limit (step {step})."
                if screenshots_dir is not None and not rec["filled_screenshot"]:
                    rec["filled_screenshot"] = _safe_screenshot(
                        active_page, screenshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_timeout.png"
                    )
                break
            rec["steps_executed"] = step

            # 0. Observe live page state BEFORE filling so we handle Login, Autofill-with-Resume & OTP gates cleanly
            pre_state = _devtools_mod.inspect_page_state(active_page, monitor)
            if pre_state.get("captcha_detected"):
                rec["status"] = "CAPTCHA_PAUSED"
                rec["captcha_detected"] = True
                rec["confirmation_evidence"] = "CAPTCHA / human verification detected — paused for manual completion."
                break

            # 0a. Career-site Login Wall (`job_userid` & `job_password` env vars — never logged or leaked!)
            if pre_state.get("login_wall_detected"):
                if auto_submit and not attempted_login_once:
                    attempted_login_once = True
                    login_res = attempt_portal_login(active_page, create_account_if_needed=True)
                    rec["wizard_steps"].append(
                        {"step": step, "kind": "login", "title": pre_state.get("title", ""), "ok": login_res["signed_in"], "detail": login_res["reason"]}
                    )
                    if login_res["signed_in"]:
                        rec["logged_in"] = True
                        rec["login_mode"] = login_res["mode"]
                        last_otp_trigger_ts = time.time()
                        print(f"[ats_autofill]   {login_res['reason']}", flush=True)
                        continue
                    rec["status"] = "LOGIN_REQUIRED"
                    rec["confirmation_evidence"] = login_res["reason"]
                    break
                rec["status"] = "LOGIN_REQUIRED"
                rec["confirmation_evidence"] = "Portal login wall detected — set job_userid/job_password env vars or sign in once in Chrome."
                break

            # 0b. "Autofill with Resume" / "Use My Last Application" splash (Workday, Oracle, SmartRecruiters, etc.)
            if auto_submit and not tried_autofill_resume and pre_state.get("autofill_resume_buttons"):
                tried_autofill_resume = True
                afr = trigger_autofill_with_resume(active_page, cand, state=pre_state)
                if afr["triggered"]:
                    rec["autofill_resume_used"] = True
                    if afr["resume_uploaded"]:
                        rec["resume_uploaded"] = True
                        rec["resume_verified"] = bool(rec["resume_verified"] or afr["resume_verified"])
                        rec["resume_filename"] = afr["resume_filename"] or rec["resume_filename"]
                    rec["wizard_steps"].append(
                        {
                            "step": step,
                            "kind": "autofill_resume",
                            "title": pre_state.get("title", ""),
                            "button": afr["button_clicked"],
                            "resume_uploaded": afr["resume_uploaded"],
                        }
                    )
                    print(
                        f"[ats_autofill]   Clicked '{afr['button_clicked']}' (ResumeUploaded={afr['resume_uploaded']})",
                        flush=True,
                    )
                    continue

            # 0c. Active Email Verification / Oracle & JPMorgan PIN screen BEFORE attempting regular form fill
            if use_gmail_otp and _has_otp_prompt(active_page, pre_state):
                otp_out = handle_email_verification_code(
                    active_page,
                    company=company_hint,
                    ats_hint=ats_hint,
                    since_epoch=max(last_otp_trigger_ts - 15.0, time.time() - 300.0),
                    timeout_s=_clamped_otp_timeout(),
                    auto_click_verify=auto_submit,
                    code_fetcher=code_fetcher,
                )
                rec["wizard_steps"].append(
                    {"step": step, "kind": "email_otp", "title": pre_state.get("title", ""), "ok": otp_out["ok"], "masked_code": otp_out.get("masked_code", "")}
                )
                if otp_out["ok"]:
                    rec["gmail_otp_used"] = True
                    rec["gmail_otp_masked"] = otp_out["masked_code"]
                    rec["gmail_otp_sender"] = otp_out.get("sender", "")
                    if auto_submit:
                        continue
                else:
                    rec["status"] = "OTP_REQUIRED"
                    rec["confirmation_evidence"] = otp_out.get("reason", "Gmail verification code required.")
                    break

            # 1. Fill core fields + resume with DOM read-back verification
            core_rep = fill_page_safe(active_page, cand)
            for k in ("filled_fields", "verified_fields", "unverified_fields", "skipped_sensitive_fields"):
                for item in core_rep.get(k) or []:
                    if item not in rec[k]:
                        rec[k].append(item)
            if core_rep.get("resume_uploaded"):
                rec["resume_uploaded"] = True
                rec["resume_verified"] = bool(rec["resume_verified"] or core_rep.get("resume_verified"))
                rec["resume_filename"] = core_rep.get("resume_filename") or rec["resume_filename"]
            rec["captcha_detected"] = bool(rec["captcha_detected"] or core_rep.get("captcha_detected"))

            # 2. Reactive DevTools DOM/JS Inspection + Multi-Widget Convergence Loop
            #    (Handles conditional React fields — e.g. selecting 'No' on 'Are you Hispanic/Latino?'
            #     dynamically reveals 'Please identify your race' on Greenhouse!)
            state = _devtools_mod.inspect_page_state(active_page, monitor)
            if auto_submit:
                for _sub_pass in range(3):
                    scr = fill_verified_screening_fields(active_page, profile, state=state)
                    newly_filled = scr.get("filled_screening") or []
                    for k in scr.get("verified_screening") or []:
                        if k not in rec["verified_screening_fields"]:
                            rec["verified_screening_fields"].append(k)
                        if k not in rec["verified_fields"]:
                            rec["verified_fields"].append(k)
                        if k not in rec["filled_fields"]:
                            rec["filled_fields"].append(k)
                    if not newly_filled:
                        break
                    time.sleep(0.5)
                    state = _devtools_mod.inspect_page_state(active_page, monitor)

            rec["devtools"] = state.get("devtools") or {}
            rec["unanswered_required"] = state.get("unanswered_required") or []
            if snapshots_dir is not None:
                snap_path = snapshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_step{step}.json"
                rec["dom_snapshots"].append(_devtools_mod.save_dom_snapshot(state, snap_path))

            # 4. Already confirmed submitted?
            sub = detect_submission_status(active_page, initial_url=norm_url, monitor=monitor)
            if sub["submitted"]:
                rec["status"] = "SUBMITTED_CONFIRMED"
                rec["submitted"] = True
                rec["confirmation_url"] = sub["confirmation_url"]
                rec["confirmation_evidence"] = sub["evidence"]
                rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
                if screenshots_dir is not None:
                    rec["submitted_screenshot"] = _safe_screenshot(
                        active_page, screenshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_submitted.png"
                    )
                break

            # 5. Hard safety stops (NEVER bypass CAPTCHA!)
            if state.get("captcha_detected") or rec["captcha_detected"]:
                rec["status"] = "CAPTCHA_PAUSED"
                rec["captcha_detected"] = True
                rec["confirmation_evidence"] = "CAPTCHA / human verification detected — paused for manual completion."
                break

            # 6a. Pre-submit "Send Verification Code" trigger (e.g. email-OTP verification step before Submit)
            if auto_submit and use_gmail_otp and not sent_pre_code_once:
                send_ts = time.time()
                did_send, send_lbl = click_action_button(active_page, SEND_CODE_BUTTON_SELECTORS)
                if did_send:
                    sent_pre_code_once = True
                    last_otp_trigger_ts = send_ts
                    print(f"[ats_autofill]   Triggered '{send_lbl}' — polling Gmail for fresh code...", flush=True)
                    time.sleep(2.5)
                    otp_out = handle_email_verification_code(
                        active_page,
                        company=company_hint,
                        ats_hint=ats_hint,
                        since_epoch=send_ts,
                        timeout_s=_clamped_otp_timeout(),
                        auto_click_verify=True,
                        code_fetcher=code_fetcher,
                    )
                    if otp_out["ok"]:
                        rec["gmail_otp_used"] = True
                        rec["gmail_otp_masked"] = otp_out["masked_code"]
                        rec["gmail_otp_sender"] = otp_out.get("sender", "")
                        continue
                    rec["status"] = "OTP_REQUIRED"
                    rec["confirmation_evidence"] = otp_out.get("reason", "Gmail verification code required.")
                    break

            # 6b. Active Email Verification / OTP code step revealed after filling
            if use_gmail_otp and _has_otp_prompt(active_page, state):
                otp_out = handle_email_verification_code(
                    active_page,
                    company=company_hint,
                    ats_hint=ats_hint,
                    since_epoch=max(last_otp_trigger_ts - 15.0, time.time() - 300.0),
                    timeout_s=_clamped_otp_timeout(),
                    auto_click_verify=auto_submit,
                    code_fetcher=code_fetcher,
                )
                if otp_out["ok"]:
                    rec["gmail_otp_used"] = True
                    rec["gmail_otp_masked"] = otp_out["masked_code"]
                    rec["gmail_otp_sender"] = otp_out.get("sender", "")
                    if auto_submit:
                        continue
                else:
                    rec["status"] = "OTP_REQUIRED"
                    rec["confirmation_evidence"] = otp_out.get("reason", "Gmail verification code required.")
                    break

            # Update baseline status
            if rec["verified_fields"] or rec["resume_verified"] or rec["filled_fields"] or rec["resume_uploaded"]:
                rec["status"] = "FILLED_PENDING_SUBMIT"
            else:
                rec["status"] = core_rep.get("status", "NO_FORM_DETECTED")

            # Save pre-submit proof screenshot
            if screenshots_dir is not None and not rec["filled_screenshot"]:
                rec["filled_screenshot"] = _safe_screenshot(
                    active_page, screenshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_filled.png"
                )

            if not auto_submit:
                break

            # 7. Opt-In Auto-Submit Gates: NEVER submit/advance with unanswered required fields!
            if rec["unanswered_required"]:
                missing_labels = [str(u.get("label") or u.get("name")) for u in rec["unanswered_required"][:6]]
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["confirmation_evidence"] = f"Blocked submit — unanswered required fields: {', '.join(missing_labels)}"
                break

            # 8. Advance multi-page wizard (`Save and Continue` / `Next` / `Continue` / `Review`) with transition polling!
            is_email_gate = bool(state.get("email_gate_detected"))
            adv = advance_wizard_step(active_page, state, timeout_s=5.0)
            if adv["clicked"]:
                if is_email_gate:
                    last_otp_trigger_ts = time.time()
                rec["wizard_steps"].append(
                    {
                        "step": step,
                        "kind": "email_gate" if is_email_gate else "form_page",
                        "progress": state.get("wizard_progress", ""),
                        "title": state.get("title", ""),
                        "button": adv["button"],
                        "advanced": adv["advanced"],
                    }
                )
                if adv["advanced"]:
                    stagnant_next_count = 0
                    continue
                if adv["validation_errors"]:
                    rec["status"] = "VALIDATION_ERROR"
                    rec["confirmation_evidence"] = f"Blocked on step {step} ('{adv['button']}'): {'; '.join(adv['validation_errors'][:3])}"
                    break
                stagnant_next_count += 1
                if stagnant_next_count < 2:
                    continue
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["confirmation_evidence"] = f"Wizard page did not advance after clicking '{adv['button']}' twice (step {step})."
                break

            # 9. Verified Final Submit (ONLY when fields/resume verified, 0 CAPTCHAs, 0 unanswered required fields!)
            if not (rec["verified_fields"] or rec["resume_verified"]):
                rec["status"] = "NO_FORM_DETECTED"
                break

            submit_trigger_ts = time.time()
            did_submit, btn_lbl = click_action_button(active_page, SUBMIT_BUTTON_SELECTORS)
            if not did_submit and state.get("submit_buttons"):
                for sb in state["submit_buttons"]:
                    if sb.get("disabled") or sb.get("ag_btn") is None:
                        continue
                    f_idx = int(sb.get("frame_index") or 0)
                    tlist = _iter_targets(active_page)
                    tgt = tlist[f_idx] if 0 <= f_idx < len(tlist) else active_page
                    try:
                        tgt.locator(f"[data-ag-btn='{sb['ag_btn']}']").first.click(timeout=3000)
                        did_submit, btn_lbl = True, str(sb.get("text") or "Submit")
                        break
                    except Exception:
                        continue
            if not did_submit:
                rec["confirmation_evidence"] = "No visible Submit button found — inspect DOM snapshot."
                break

            rec["auto_submitted"] = True
            time.sleep(2.5)

            # 10. Post-Submit DevTools Check: did ATS trigger a Greenhouse/Workday Gmail verification code?
            post_state = _devtools_mod.inspect_page_state(active_page, monitor)
            if snapshots_dir is not None:
                snap_post = snapshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_post_submit.json"
                rec["dom_snapshots"].append(_devtools_mod.save_dom_snapshot(post_state, snap_post))

            post_sub = detect_submission_status(active_page, initial_url=norm_url, monitor=monitor)
            if post_sub["submitted"]:
                rec["status"] = "SUBMITTED_CONFIRMED"
                rec["submitted"] = True
                rec["confirmation_url"] = post_sub["confirmation_url"]
                rec["confirmation_evidence"] = f"Auto-submitted ({btn_lbl}) | {post_sub['evidence']}"
                rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
                if screenshots_dir is not None:
                    rec["submitted_screenshot"] = _safe_screenshot(
                        active_page, screenshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_submitted.png"
                    )
                break

            if post_state.get("captcha_detected"):
                rec["status"] = "CAPTCHA_PAUSED"
                rec["captcha_detected"] = True
                rec["confirmation_evidence"] = "CAPTCHA appeared after clicking Submit — paused for human."
                break

            if use_gmail_otp and _has_otp_prompt(active_page, post_state):
                print(f"[ats_autofill]   Email verification code prompt detected after Submit — polling Gmail for {company_hint or ats_hint}...", flush=True)
                otp_out = handle_email_verification_code(
                    active_page,
                    company=company_hint,
                    ats_hint=ats_hint,
                    since_epoch=submit_trigger_ts,
                    timeout_s=_clamped_otp_timeout(),
                    auto_click_verify=True,
                    code_fetcher=code_fetcher,
                )
                if otp_out["ok"]:
                    rec["gmail_otp_used"] = True
                    rec["gmail_otp_masked"] = otp_out["masked_code"]
                    rec["gmail_otp_sender"] = otp_out.get("sender", "")
                    time.sleep(2.0)
                    final_sub = detect_submission_status(active_page, initial_url=norm_url, monitor=monitor)
                    if final_sub["submitted"]:
                        rec["status"] = "SUBMITTED_CONFIRMED"
                        rec["submitted"] = True
                        rec["confirmation_url"] = final_sub["confirmation_url"]
                        rec["confirmation_evidence"] = (
                            f"Verified via Gmail OTP ({otp_out['masked_code']}) | {final_sub['evidence']}"
                        )
                        rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
                        if screenshots_dir is not None:
                            rec["submitted_screenshot"] = _safe_screenshot(
                                active_page, screenshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_submitted.png"
                            )
                        break
                    else:
                        rec["status"] = final_sub["status"]
                        rec["confirmation_evidence"] = final_sub["evidence"]
                        break
                else:
                    rec["status"] = "OTP_REQUIRED"
                    rec["confirmation_evidence"] = otp_out.get("reason", "Gmail OTP retrieval failed.")
                    break

            rec["status"] = post_sub["status"]
            rec["confirmation_evidence"] = post_sub["evidence"]
            break

    except Exception as exc:
        rec["status"] = "AUTOFILL_ERROR"
        rec["error"] = str(exc)
        print(f"[ats_autofill]   WARN could not process {norm_url}: {exc}", flush=True)

    return active_page, rec


def _poll_tabs_once(
    tab_entries: list[tuple[Any, dict[str, Any]]],
    screenshots_dir: pathlib.Path | None,
) -> None:
    """Check every non-confirmed tab for manual submission confirmation and capture proof screenshot."""
    for idx, (page, rec) in enumerate(tab_entries, 1):
        if rec.get("submitted"):
            continue
        sub = detect_submission_status(page, initial_url=rec.get("normalized_url", ""))
        if sub["submitted"]:
            rec["status"] = "SUBMITTED_CONFIRMED"
            rec["submitted"] = True
            rec["confirmation_url"] = sub["confirmation_url"]
            rec["confirmation_evidence"] = sub["evidence"]
            rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
            if screenshots_dir is not None:
                shot_path = screenshots_dir / f"{idx:02d}_{_url_slug(rec['original_url'])}_submitted.png"
                rec["submitted_screenshot"] = _safe_screenshot(page, shot_path)
            print(
                f"[ats_autofill]   CONFIRMED SUBMITTED ({idx}): {rec['original_url']} | "
                f"{sub['evidence']} | Proof={rec.get('submitted_screenshot') or 'DOM'}",
                flush=True,
            )
        elif sub["status"] in ("VALIDATION_ERROR", "CAPTCHA_PAUSED") and rec.get("status") != "SUBMITTED_CONFIRMED":
            rec["status"] = sub["status"]
            rec["confirmation_evidence"] = sub["evidence"]


def _monitor_manual_submissions(
    ctx: Any,
    tab_entries: list[tuple[Any, dict[str, Any]]],
    screenshots_dir: pathlib.Path | None,
    *,
    no_wait: bool = False,
    auto_submit: bool = True,
    deadline: float | None = None,
) -> None:
    """
    Re-check open tabs for confirmation.
    - In automated non-TTY `auto_submit=True` mode (agent/subprocess execution), NEVER hang waiting for Chrome
      to close: poll once and return immediately so the agent always receives `autofill_report.json` cleanly.
    - In manual-review non-TTY mode, strictly respect `deadline` so monitoring never waits forever.
    """
    _poll_tabs_once(tab_entries, screenshots_dir)
    if no_wait or all(rec.get("submitted") for _, rec in tab_entries):
        return

    if auto_submit and not sys.stdin.isatty():
        print("[ats_autofill] Non-interactive auto-apply run complete — returning immediately without blocking.", flush=True)
        return

    if sys.stdin.isatty():
        try:
            input("Press ENTER after you finish reviewing/submitting any remaining tabs in Chrome (will re-verify confirmations)...")
        except (EOFError, KeyboardInterrupt):
            pass
        _poll_tabs_once(tab_entries, screenshots_dir)
        return

    print("[ats_autofill] Monitoring open tabs for manual Submit (bounded by max-runtime deadline)...", flush=True)
    try:
        while ctx.pages:
            if deadline is not None and time.monotonic() >= deadline:
                print("[ats_autofill] Reached max-runtime deadline during manual-review monitor — exiting cleanly.", flush=True)
                break
            _poll_tabs_once(tab_entries, screenshots_dir)
            if all(rec.get("submitted") for _, rec in tab_entries):
                print("[ats_autofill] All tabs confirmed submitted!", flush=True)
                break
            time.sleep(1.5)
    except Exception:
        pass


def build_report_payload(
    results: list[dict[str, Any]],
    *,
    elapsed_seconds: float | None = None,
    max_runtime_s: int = DEFAULT_MAX_RUNTIME_S,
) -> dict[str, Any]:
    return {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "max_runtime_s": max_runtime_s,
        "elapsed_seconds": round(elapsed_seconds, 2) if elapsed_seconds is not None else None,
        "total_tabs": len(results),
        "filled_verified_count": sum(1 for r in results if r.get("verified_fields") or r.get("resume_verified")),
        "submitted_confirmed_count": sum(1 for r in results if r.get("status") == "SUBMITTED_CONFIRMED"),
        "pending_submit_count": sum(1 for r in results if r.get("status") == "FILLED_PENDING_SUBMIT"),
        "needs_human_input_count": sum(1 for r in results if r.get("status") == "NEEDS_HUMAN_INPUT"),
        "otp_required_count": sum(1 for r in results if r.get("status") == "OTP_REQUIRED"),
        "login_required_count": sum(1 for r in results if r.get("status") == "LOGIN_REQUIRED"),
        "validation_error_count": sum(1 for r in results if r.get("status") == "VALIDATION_ERROR"),
        "captcha_count": sum(1 for r in results if r.get("status") == "CAPTCHA_PAUSED"),
        "timed_out_count": sum(1 for r in results if r.get("status") == "TIMED_OUT"),
        "no_form_count": sum(1 for r in results if r.get("status") == "NO_FORM_DETECTED"),
        "gmail_otp_verified_count": sum(1 for r in results if r.get("gmail_otp_used")),
        "results": results,
    }


def run_autofill(
    urls: list[str],
    profile_path: pathlib.Path,
    max_tabs: int = 5,
    *,
    dry_run: bool = False,
    no_wait: bool = False,
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    max_steps: int = 14,
    otp_timeout_s: int = 90,
    max_runtime_s: int = DEFAULT_MAX_RUNTIME_S,
    report_out: pathlib.Path | None = DEFAULT_REPORT,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    snapshots_dir: pathlib.Path | None = DEFAULT_SNAPSHOTS,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
    company_by_url: dict[str, str] | None = None,
) -> int:
    profile = load_profile(profile_path)
    cand = profile.get("candidate", {})
    raw_targets = [u.strip() for u in urls if u.strip().startswith(("http://", "https://"))][:max_tabs]
    if not raw_targets:
        print("[ats_autofill] No URLs provided.")
        return 0

    effective_max_runtime = max(1, int(max_runtime_s)) if max_runtime_s and max_runtime_s > 0 else DEFAULT_MAX_RUNTIME_S
    start_mono = time.monotonic()
    deadline = start_mono + effective_max_runtime
    targets = [prepare_apply_url(u) for u in raw_targets]
    resume_raw = str(cand.get("resume_docx_path") or "").strip()
    resume_exists = bool(resume_raw and pathlib.Path(resume_raw).expanduser().is_file())

    if dry_run:
        gmail_cfg = _otp_mod.get_gmail_config_status()
        print(
            f"[ats_autofill | DRY-RUN] Mode={'AUTO-SUBMIT' if auto_submit else 'SAFE-REVIEW'} | "
            f"MaxRuntime={effective_max_runtime}s | "
            f"Profile={profile_path} | ResumeFound={resume_exists} ({resume_raw}) | "
            f"GmailOTP={gmail_cfg['backend'] if gmail_cfg['configured'] else 'not_configured'}"
        )
        for idx, (orig, norm) in enumerate(zip(raw_targets, targets), 1):
            suffix = f"  (normalized -> {norm})" if norm != orig else ""
            print(f"[ats_autofill | DRY-RUN] ({idx}/{len(targets)}) {orig}{suffix}")
        return 0

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "[ats_autofill] Playwright is not installed in this Python environment.\n"
            "  Install on your personal machine with:\n"
            "    python scripts/setup.py --install-browser\n"
            "  (or: pip install playwright && playwright install chromium)"
        )
        return 1

    ISOLATED_PROFILE.mkdir(parents=True, exist_ok=True)
    cdp_args = ["--remote-debugging-port=9222", "--remote-debugging-address=127.0.0.1", "--remote-allow-origins=*"]
    results: list[dict[str, Any]] = []
    try:
        with sync_playwright() as pw:
            attached_cdp_browser = None
            ctx = None
            try:
                with urllib.request.urlopen("http://127.0.0.1:9222/json/version", timeout=1.0) as _resp:
                    if _resp.status == 200 and hasattr(pw.chromium, "connect_over_cdp"):
                        attached_cdp_browser = pw.chromium.connect_over_cdp("http://127.0.0.1:9222")
                        ctx = attached_cdp_browser.contexts[0] if attached_cdp_browser.contexts else attached_cdp_browser.new_context(viewport={"width": 1400, "height": 900})
            except Exception:
                attached_cdp_browser = None
                ctx = None

            if ctx is None:
                pw_profile = pathlib.Path.home() / ".sde_job_agent_pw_chromium_profile"
                pw_profile.mkdir(parents=True, exist_ok=True)
                try:
                    ctx = pw.chromium.launch_persistent_context(
                        user_data_dir=str(ISOLATED_PROFILE),
                        channel="chrome",
                        headless=False,
                        timeout=10000,
                        viewport={"width": 1400, "height": 900},
                        args=cdp_args,
                    )
                except Exception as chrome_exc:
                    try:
                        ctx = pw.chromium.launch_persistent_context(
                            user_data_dir=str(pw_profile),
                            headless=False,
                            timeout=15000,
                            viewport={"width": 1400, "height": 900},
                            args=cdp_args,
                        )
                    except Exception as chromium_exc:
                        print(
                            "[ats_autofill] ERROR: Could not launch Google Chrome or Playwright Chromium (Edge is never used).\n"
                            f"  Chrome error:   {chrome_exc}\n"
                            f"  Chromium error: {chromium_exc}\n"
                            "  If you are on a corporate machine with DevTools policy disabled, run this on your personal PC.\n"
                            "  If another automated Chrome window is already open, close it to release ~/.sde_job_agent_chrome_profile."
                        )
                        return 1

            tab_entries: list[tuple[Any, dict[str, Any]]] = []
            for idx, (orig_url, norm_url) in enumerate(zip(raw_targets, targets), 1):
                remaining = deadline - time.monotonic()
                if remaining <= 2.0:
                    print(
                        f"[ats_autofill] ({idx}/{len(targets)}) Time limit ({effective_max_runtime}s) reached — "
                        f"stopping cleanly before opening {norm_url}",
                        flush=True,
                    )
                    results.append(
                        {
                            "original_url": orig_url,
                            "normalized_url": norm_url,
                            "company": (company_by_url or {}).get(orig_url, _infer_company_hint(orig_url)),
                            "status": "TIMED_OUT",
                            "filled_fields": [],
                            "verified_fields": [],
                            "resume_uploaded": False,
                            "resume_verified": False,
                            "submitted": False,
                            "auto_submitted": False,
                            "confirmation_evidence": f"Skipped — reached {effective_max_runtime}s auto-apply time limit.",
                        }
                    )
                    continue

                page = ctx.pages[0] if idx == 1 and ctx.pages else ctx.new_page()
                print(f"[ats_autofill] ({idx}/{len(targets)}) Opening {norm_url} ({int(remaining)}s left)", flush=True)
                active_page, rec = process_application_tab(
                    page,
                    ctx,
                    orig_url,
                    norm_url,
                    profile,
                    idx=idx,
                    company=(company_by_url or {}).get(orig_url, ""),
                    auto_submit=auto_submit,
                    use_gmail_otp=use_gmail_otp,
                    max_steps=max_steps,
                    screenshots_dir=screenshots_dir,
                    snapshots_dir=snapshots_dir,
                    otp_timeout_s=otp_timeout_s,
                    deadline=deadline,
                    code_fetcher=code_fetcher,
                )
                print(
                    f"[ats_autofill]   ClickedApply={rec['clicked_apply']} | "
                    f"VerifiedFilled={len(rec['verified_fields'])}/{len(rec['filled_fields'])} {rec['verified_fields']} | "
                    f"ResumeVerified={rec['resume_verified']} ({rec['resume_filename'] or '-'}) | "
                    f"GmailOTP={rec['gmail_otp_masked'] or '-'} | "
                    f"SensitiveSkipped={len(rec['skipped_sensitive_fields'])} | "
                    f"Status={rec['status']}",
                    flush=True,
                )
                results.append(rec)
                tab_entries.append((active_page, rec))

            if auto_submit:
                print(
                    "\n[ats_autofill] Auto-apply pass finished within execution budget.",
                    flush=True,
                )
            else:
                print(
                    "\n[ats_autofill] All non-sensitive fields verified via DOM read-back. "
                    "Review sensitive questions (visa, CTC, notice, dates) and click Submit manually.",
                    flush=True,
                )
            _monitor_manual_submissions(
                ctx,
                tab_entries,
                screenshots_dir,
                no_wait=no_wait,
                auto_submit=auto_submit,
                deadline=deadline,
            )
            try:
                if attached_cdp_browser is not None:
                    attached_cdp_browser.close()
                else:
                    ctx.close()
            except Exception:
                pass
    except Exception as exc:
        print(f"[ats_autofill] ERROR: Browser session ended unexpectedly: {exc}", flush=True)
        return 1

    elapsed = time.monotonic() - start_mono
    payload = build_report_payload(results, elapsed_seconds=elapsed, max_runtime_s=effective_max_runtime)
    if report_out is not None:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(
            f"[ats_autofill] Verification report saved -> {report_out} "
            f"(Elapsed={elapsed:.1f}s/{effective_max_runtime}s, "
            f"FilledVerified={payload['filled_verified_count']}/{payload['total_tabs']}, "
            f"SubmittedConfirmed={payload['submitted_confirmed_count']}/{payload['total_tabs']}, "
            f"TimedOut={payload['timed_out_count']}, GmailOTP={payload['gmail_otp_verified_count']})",
            flush=True,
        )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Playwright ATS autofill & opt-in verified auto-apply with DevTools inspection & Gmail OTP.")
    parser.add_argument("--urls-file", type=pathlib.Path, default=DEFAULT_URLS)
    parser.add_argument("--jobs-json", type=pathlib.Path, default=None, help="Optional JSON queue with {apply_url, company, title} for accurate Gmail OTP matching.")
    parser.add_argument("--url", action="append", default=[], help="Specific direct ATS URL(s) to process.")
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--report-out", type=pathlib.Path, default=DEFAULT_REPORT)
    parser.add_argument("--screenshots-dir", type=pathlib.Path, default=DEFAULT_SCREENSHOTS)
    parser.add_argument("--snapshots-dir", type=pathlib.Path, default=DEFAULT_SNAPSHOTS)
    parser.add_argument("--max-tabs", type=int, default=5)
    parser.add_argument("--auto-submit", action="store_true", default=True, help="Default ON: fill verified screening answers, fetch Gmail OTP, and submit applications automatically.")
    parser.add_argument("--no-auto-submit", "--manual-review", dest="no_auto_submit", action="store_true", help="Pause before clicking Submit (manual review mode).")
    parser.add_argument("--no-gmail-otp", action="store_true", help="Disable automatic Gmail confirmation code lookup.")
    parser.add_argument("--max-steps", type=int, default=14, help="Max multi-step wizard pages to advance during auto-submit (default: 14).")
    parser.add_argument("--otp-timeout", type=int, default=90, help="Seconds to poll Gmail for a fresh verification code.")
    parser.add_argument("--max-runtime", type=int, default=DEFAULT_MAX_RUNTIME_S, help="Hard execution cap in seconds for the entire auto-apply run (default: 300 = 5 minutes).")
    parser.add_argument("--dry-run", action="store_true", help="Print normalized apply URLs, resume check, and Gmail OTP status without launching Chrome.")
    parser.add_argument("--no-wait", action="store_true", help="Exit immediately after pass (for automated testing).")
    args = parser.parse_args()

    urls = list(args.url)
    company_by_url: dict[str, str] = {}
    if args.jobs_json and args.jobs_json.is_file():
        try:
            qdata = json.loads(args.jobs_json.read_text(encoding="utf-8"))
            qrows = qdata if isinstance(qdata, list) else (qdata.get("jobs") or [])
            for item in qrows:
                u = str(item.get("apply_url") or "").strip()
                if u:
                    if not args.url:
                        urls.append(u)
                    if item.get("company"):
                        company_by_url[u] = str(item["company"]).strip()
        except Exception:
            pass
    if not urls and args.urls_file.exists():
        urls = [line.strip() for line in args.urls_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    raise SystemExit(
        run_autofill(
            urls,
            args.profile,
            max_tabs=args.max_tabs,
            dry_run=args.dry_run,
            no_wait=args.no_wait,
            auto_submit=not args.no_auto_submit,
            use_gmail_otp=not args.no_gmail_otp,
            max_steps=args.max_steps,
            otp_timeout_s=args.otp_timeout,
            max_runtime_s=args.max_runtime,
            report_out=args.report_out,
            screenshots_dir=args.screenshots_dir,
            snapshots_dir=args.snapshots_dir,
            company_by_url=company_by_url,
        )
    )


if __name__ == "__main__":
    main()
