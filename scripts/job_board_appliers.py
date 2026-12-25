#!/usr/bin/env python3
"""
Direct Job-Board Application Engine (`scripts/job_board_appliers.py`).

Handles postings discovered via Google Jobs that point to major job boards instead of
direct company career pages — supporting BOTH native job-board apply flows AND seamless
external company career-site handoff into `scripts/ats_autofill.py`:

  - LinkedIn (`linkedin.com/jobs/...`):
      * External Apply ("Apply" redirecting off LinkedIn) -> follows to company ATS/career site
        and delegates directly to `ats_autofill.process_application_tab()`.
      * LinkedIn Easy Apply (`.jobs-easy-apply-modal`) -> multi-step form fill using verified
        answers from `config/candidate_profile.json` + git-ignored `config/board_answers.json`,
        resume upload, optional unfollow-company toggle, daily-limit & premium-redirect guards,
        stagnation guard, clean pause (`NEEDS_HUMAN_INPUT`) on unseen required questions, and
        `--no-submit` pause before clicking `Submit application`.

  - Naukri.com (`naukri.com/job-listings-...`):
      * "Apply on company site" (`#company-site-button`) -> follows to employer career portal
        and delegates directly to `ats_autofill.process_application_tab()`.
      * Naukri 1-Click Apply & Recruiter Chatbot Drawer (`[id*='ChatbotContainer']`, `.chatbot_Drawer`):
        reads `.botItem .msg` questions, answers `.singleselect-radiobutton-container` radios
        and `div.textArea[contenteditable='true']` text inputs strictly from verified profile +
        `config/board_answers.json` (fuzzy-matched via `difflib`), clicks `.sendMsg`, and pauses
        cleanly (`NEEDS_HUMAN_INPUT`) on any unseen question without fabricating.

  - Indeed (`indeed.com`, `in.indeed.com`, `smartapply.indeed.com`):
      * Hard CAPTCHA / Cloudflare Turnstile pause (`CAPTCHA_PAUSED` — NEVER bypasses!).
      * "Apply on company site" -> follows to employer portal and delegates to `ats_autofill.py`.
      * Indeed Apply (`div.ia-BasePage`) -> resume upload, verified `ia-Questions-item` Q&A,
        `Continue` / `Review` steps, and `auto_submit` gate on `Submit`.

  - Instahyre & Wellfound (`instahyre.com`, `wellfound.com`):
      * Wellfound external modal redirect -> delegates to `ats_autofill.py`.
      * Native Apply modals with CAPTCHA, login, already-applied, rate-limit, and `--no-submit` guards.

Zero core external dependencies (Python 3.11+ stdlib); works seamlessly with live Playwright
or offline HTML-backed Playwright test adapters.
"""

from __future__ import annotations

import datetime as dt
import difflib
import importlib.util
import json
import pathlib
import re
import time
import urllib.parse
from typing import Any, Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_BOARD_ANSWERS = ROOT / "config" / "board_answers.json"
DEFAULT_BOARD_ANSWERS_EXAMPLE = ROOT / "config" / "board_answers.example.json"
DEFAULT_SCREENSHOTS = ROOT / "data" / "matched" / "screenshots"

# Hard redaction: NEVER auto-fill or store these in board_answers.json
NEVER_AUTO_FILL_RE = re.compile(
    r"(password|passphrase|\bssn\b|social\s+security|aadhaar|aadhar|\bpan\s*(?:card|number|no)\b|"
    r"passport\s*(?:number|no|id)?|driver'?s?\s*licen[cs]e|bank\s*account|routing\s*number|"
    r"credit\s*card|\bcvv\b|date\s+of\s+birth|\bdob\b)",
    re.I,
)

CAPTCHA_GATE_RE = re.compile(
    r"(verify\s+you\s+are\s+human|not\s+a\s+robot|recaptcha|hcaptcha|cloudflare\s+turnstile|"
    r"additional\s+verification\s+required|security\s+verification|access\s+denied|attention\s+required)",
    re.I,
)

BOARD_CONFIRM_RE = re.compile(
    r"(application\s+(?:was\s+)?sent|application\s+submitted|you\s+have\s+successfully\s+applied|"
    r"successfully\s+applied|applied\s+successfully|your\s+application\s+has\s+been\s+submitted|"
    r"thank\s+you\s+for\s+applying|thanks\s+for\s+applying)",
    re.I,
)

ALREADY_APPLIED_RE = re.compile(
    r"(already\s+applied|you\s+applied\s+on|applied\s+\d+\s+(?:day|days|week|weeks|hour|hours|month|months)\s+ago)",
    re.I,
)

LINKEDIN_LIMIT_RE = re.compile(
    r"(reached\s+today'?s?\s+easy\s+apply\s+limit|limit\s+daily\s+submissions|continue\s+applying\s+tomorrow)",
    re.I,
)

NAUKRI_QUOTA_RE = re.compile(r"(daily\s+quota\s+has\s+been\s+expired|application\s+limit\s+reached)", re.I)

WELLFOUND_LIMIT_RE = re.compile(
    r"(maximum\s+number\s+of\s+active\s+applications|too\s+many\s+active\s+applications)",
    re.I,
)

SKILL_YOE_QUESTION_RE = re.compile(
    r"(?:how\s+many\s+years?|years?\s+of\s+(?:work\s+|hands[- ]?on\s+|relevant\s+)?experience|experience\s+(?:in|with))\b",
    re.I,
)

# --- Selectors (compiled from live 2025/2026 HTML & MIT reference analysis) ---

LINKEDIN_EASY_APPLY_SELECTORS = [
    "button#jobs-apply-button-id:has-text('Easy Apply')",
    "button.jobs-apply-button:has-text('Easy Apply')",
    "button[aria-label*='Easy Apply' i]",
    "a[aria-label*='Easy Apply' i]",
]

LINKEDIN_EXTERNAL_APPLY_SELECTORS = [
    "a.apply-button--offsite",
    "button#jobs-apply-button-id:not(:has-text('Easy Apply'))",
    "button.jobs-apply-button:not(:has-text('Easy Apply'))",
    "a.jobs-apply-button:not(:has-text('Easy Apply'))",
    "button[aria-label*='Apply' i]:not([aria-label*='Easy Apply' i])",
    "a[aria-label*='Apply' i]:not([aria-label*='Easy Apply' i])",
    "a:has-text('Apply on company')",
]

LINKEDIN_NEXT_SELECTORS = [
    "button[aria-label*='Continue to next step' i]",
    "button[aria-label*='Review your application' i]",
    "button:has-text('Review')",
    "button:has-text('Next')",
    "button:has-text('Continue')",
]

LINKEDIN_SUBMIT_SELECTORS = [
    "button[aria-label*='Submit application' i]",
    "button:has-text('Submit application')",
    "button:has-text('Submit Application')",
]

NAUKRI_COMPANY_SITE_SELECTORS = [
    "button#company-site-button",
    "a#company-site-button",
    "button[class*='company-site-button']",
    "button:has-text('Apply on company site')",
    "a:has-text('Apply on company site')",
]

NAUKRI_NATIVE_APPLY_SELECTORS = [
    "button#apply-button",
    "a#apply-button",
    "button.apply-button",
    "a.apply-button",
    "[class*='apply-button-container'] button:has-text('Apply')",
    "button:has-text('Apply')",
]

NAUKRI_CHAT_DRAWER_SELECTORS = [
    "[id*='ChatbotContainer']",
    ".chatbot_Drawer",
    ".chatbot_MessageContainer",
]

NAUKRI_CHAT_BOT_MSG_SELECTOR = ".chatbot_ListItem.botItem .msg, .chatbot_ListItem .botMsg .msg, .botItem .msg"
NAUKRI_CHAT_RADIO_CONTAINER_SELECTOR = ".singleselect-radiobutton-container"
NAUKRI_CHAT_TEXTAREA_SELECTORS = [
    ".chatbot_SendMessageContainer .textArea[contenteditable='true']",
    ".chatbot_InputContainer .textArea[contenteditable='true']",
    "div.textArea[contenteditable='true']",
    "[id*='ChatbotContainer'] [contenteditable='true']",
    ".chatbot_Drawer [contenteditable='true']",
    "[id*='ChatbotContainer'] input[type='text']",
    ".chatbot_Drawer input[type='text']",
    "[id*='ChatbotContainer'] textarea",
    ".chatbot_Drawer textarea",
]
NAUKRI_CHAT_SAVE_SELECTORS = [
    ".sendMsgbtn_container .sendMsg",
    ".sendMsg",
    "[class*='sendMsg']",
    "button:has-text('Save')",
    "button:has-text('Send')",
]

INDEED_EXTERNAL_SELECTORS = [
    "#applyButtonLinkContainer a",
    "a:has-text('Apply on company site')",
    "button:has-text('Apply on company site')",
    "a[aria-label*='Apply on company site' i]",
]

INDEED_APPLY_SELECTORS = [
    "button#indeedApplyButton",
    "#indeedApplyButtonContainer button",
    "span.indeed-apply-status-not-applied button",
    "button[aria-label*='Apply with Indeed' i]",
    "button[aria-label*='Indeed Apply' i]",
    ".ia-IndeedApplyButton",
    "button:has-text('Apply now')",
]

INDEED_NEXT_SELECTORS = [
    "button[data-testid='continue-button']",
    "button[data-testid^='hp-continue-button']",
    "button[data-testid='ia-continueButton']",
    "button:has-text('Review your application')",
    "button:has-text('Continue')",
]

INDEED_SUBMIT_SELECTORS = [
    "button[data-testid='ia-submitButton']",
    "button.ia-submitButton",
    "button[data-testid='submit-application-button']",
    "button:has-text('Submit your application')",
    "button:has-text('Submit application')",
]

WELLFOUND_EXTERNAL_SELECTORS = [
    "button:has-text('Apply on company website')",
    "a:has-text('Apply on company website')",
    "button:has-text('Continue to company site')",
    "[data-test='external-apply']",
    "[data-testid='external-apply']",
]

WELLFOUND_SUBMIT_SELECTORS = [
    "button:has-text('Send Application')",
    "button:has-text('Submit Application')",
    "button:has-text('Confirm Application')",
]


def _load_sibling(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS_DIR / filename))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_wd = _load_sibling("wd_board_mod", "dom_widget_driver.py")


def detect_job_board(url: str) -> str | None:
    """Return canonical board name ('linkedin', 'naukri', 'indeed', 'instahyre', 'wellfound') or None."""
    host = (urllib.parse.urlparse(url or "").netloc or "").lower().removeprefix("www.")
    if not host:
        return None
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "linkedin"
    if host == "naukri.com" or host.endswith(".naukri.com"):
        return "naukri"
    if host == "indeed.com" or host.endswith(".indeed.com"):
        return "indeed"
    if host == "instahyre.com" or host.endswith(".instahyre.com"):
        return "instahyre"
    if host == "wellfound.com" or host.endswith(".wellfound.com"):
        return "wellfound"
    return None


def _norm_q(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]+", " ", (text or "").lower())).strip()


def _clean_verified_value(raw: Any) -> str | None:
    if raw is None:
        return None
    val = ("Yes" if raw else "No") if isinstance(raw, bool) else str(raw).strip()
    if not val or val.upper() == "REVIEW_REQUIRED":
        return None
    return val


def load_board_answers(path: pathlib.Path | None = None) -> dict[str, Any]:
    target = path or DEFAULT_BOARD_ANSWERS
    if not target.is_file():
        target = DEFAULT_BOARD_ANSWERS_EXAMPLE
    if not target.is_file():
        return {"qa_pairs": {}, "skill_experience_years": {}, "unfollow_company_on_linkedin": True, "fuzzy_match_cutoff": 0.78}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"qa_pairs": {}}
    except Exception:
        return {"qa_pairs": {}}


def save_board_answer(
    question_text: str,
    answer: str,
    *,
    path: pathlib.Path = DEFAULT_BOARD_ANSWERS,
) -> dict[str, Any]:
    """Persist a user-verified Q&A pair into git-ignored config/board_answers.json (strictly blocking secrets)."""
    q_clean = _norm_q(question_text)
    a_clean = _clean_verified_value(answer)
    if not q_clean:
        return {"ok": False, "error": "Question text is empty."}
    if not a_clean:
        return {"ok": False, "error": "Answer is empty or REVIEW_REQUIRED."}
    if NEVER_AUTO_FILL_RE.search(question_text) or NEVER_AUTO_FILL_RE.search(a_clean):
        return {"ok": False, "error": "Refused to store sensitive credential / government ID / DOB field."}

    data = load_board_answers(path if path.is_file() else DEFAULT_BOARD_ANSWERS_EXAMPLE)
    qa = dict(data.get("qa_pairs") or {})
    qa[q_clean] = a_clean
    data["qa_pairs"] = qa
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"ok": True, "saved_key": q_clean, "path": str(path), "total_qa_pairs": len(qa)}


def resolve_board_answer(
    question_text: str,
    profile: dict[str, Any],
    board_answers: dict[str, Any] | None = None,
    *,
    ats_resolver: Callable[[str, dict[str, Any]], tuple[str, str] | None] | None = None,
) -> tuple[str, str] | None:
    """
    Resolve a verified answer for a LinkedIn Easy Apply / Naukri Chatbot / Indeed question.
    NEVER fabricates — returns None if no verified non-REVIEW_REQUIRED answer is configured.
    """
    if not question_text or NEVER_AUTO_FILL_RE.search(question_text):
        return None

    ba = board_answers if board_answers is not None else load_board_answers()
    nq = _norm_q(question_text)
    ql = question_text.lower()

    # 1. Exact & fuzzy match against user-verified board_answers["qa_pairs"]
    raw_qa = ba.get("qa_pairs") or {}
    norm_qa: dict[str, str] = {}
    for k, v in raw_qa.items():
        nk = _norm_q(str(k))
        cv = _clean_verified_value(v)
        if nk and cv:
            norm_qa[nk] = cv

    if nq in norm_qa:
        return f"board_qa:{nq[:36]}", norm_qa[nq]

    # 2. Skill-specific years-of-experience lookup BEFORE fuzzy match (prevents "years with Kubernetes" fuzzy-matching "total experience"!)
    skill_yoe = ba.get("skill_experience_years") or {}
    if skill_yoe and SKILL_YOE_QUESTION_RE.search(ql):
        for sk in sorted(skill_yoe.keys(), key=lambda s: -len(str(s))):
            sk_l = str(sk).strip().lower()
            cv = _clean_verified_value(skill_yoe.get(sk))
            if sk_l and cv and re.search(rf"(?<![a-z0-9]){re.escape(sk_l)}(?![a-z0-9])", ql):
                return f"skill_yoe:{sk_l}", cv

    # 3. Fuzzy match against user-verified board_answers["qa_pairs"]
    cutoff = float(ba.get("fuzzy_match_cutoff") or 0.78)
    if nq and norm_qa:
        matches = difflib.get_close_matches(nq, list(norm_qa.keys()), n=1, cutoff=cutoff)
        if matches:
            return f"board_qa_fuzzy:{matches[0][:32]}", norm_qa[matches[0]]

    # 3. Delegate to ats_autofill.resolve_verified_screening_answer (profile verified_application_answers + custom_qa_bank)
    if callable(ats_resolver):
        hit = ats_resolver(question_text, profile)
        if hit:
            return hit

    # 4. Verified core candidate profile identity fields
    cand = profile.get("candidate") or {}
    if re.search(r"\bemail\b", ql):
        v = _clean_verified_value(cand.get("email"))
        return ("email", v) if v else None
    if re.search(r"\b(phone|mobile)\b", ql) and "code" not in ql and "type" not in ql:
        v = _clean_verified_value(cand.get("phone"))
        return ("phone", v) if v else None
    if re.search(r"\bfirst\s*name\b", ql):
        v = _clean_verified_value(cand.get("first_name"))
        return ("first_name", v) if v else None
    if re.search(r"\blast\s*name\b|\bsurname\b", ql):
        v = _clean_verified_value(cand.get("last_name"))
        return ("last_name", v) if v else None
    if re.search(r"\bfull\s*name\b", ql):
        v = _clean_verified_value(cand.get("full_name"))
        return ("full_name", v) if v else None
    if "linkedin" in ql:
        v = _clean_verified_value(cand.get("linkedin_url"))
        return ("linkedin_url", v) if v else None
    if "github" in ql:
        v = _clean_verified_value(cand.get("github_url"))
        return ("github_url", v) if v else None
    if re.search(r"\bcurrent\s+(?:company|employer|organization)\b", ql):
        v = _clean_verified_value(cand.get("current_company"))
        return ("current_company", v) if v else None

    return None


def _unwrap_board_redirect(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.netloc or "").lower()
    if "linkedin.com" in host and ("redir" in parsed.path.lower() or "externalapply" in parsed.path.lower()):
        qs = urllib.parse.parse_qs(parsed.query)
        for k in ("url", "session_redirect", "dest"):
            vals = qs.get(k)
            if vals and vals[0].startswith(("http://", "https://")):
                return urllib.parse.unquote(vals[0]).strip()
    return raw


def _read_text(page: Any) -> str:
    try:
        return str(page.inner_text("body") or "")
    except Exception:
        return ""


def _has_captcha_gate(page: Any, body_text: str = "") -> bool:
    txt = body_text or _read_text(page)
    if CAPTCHA_GATE_RE.search(txt):
        return True
    for sel in (
        "iframe[src*='recaptcha']",
        "iframe[title*='recaptcha' i]",
        "iframe[src*='hcaptcha']",
        "iframe[src*='turnstile']",
        "iframe[src*='challenges.cloudflare.com']",
        ".g-recaptcha",
    ):
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            continue
    return False


def _has_login_wall(page: Any, board: str, body_text: str = "") -> bool:
    cur_url = str(getattr(page, "url", "") or "").lower()
    if any(seg in cur_url for seg in ("/login", "/uas/login", "/authwall", "login.naukri.com", "secure.indeed.com/auth")):
        return True
    try:
        pwd = page.locator("input[type='password']").first
        if pwd.count() > 0 and pwd.is_visible():
            # Confirm it looks like a login prompt rather than an embedded unrelated widget
            txt = (body_text or _read_text(page)).lower()
            if any(k in txt for k in ("sign in", "log in", "login", "password")):
                return True
    except Exception:
        pass
    return False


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


def _first_visible(root: Any, selectors: list[str]) -> tuple[Any | None, str]:
    for sel in selectors:
        try:
            loc = root.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                dis_fn = getattr(loc, "is_disabled", None)
                if callable(dis_fn) and dis_fn():
                    continue
                return loc, sel
        except Exception:
            continue
    return None, ""


def _is_external_destination(initial_url: str, dest_url: str, board_domain: str) -> bool:
    """Return True if `dest_url` left the job board for an external employer/ATS career site."""
    init_p = urllib.parse.urlparse(initial_url or "")
    dest_p = urllib.parse.urlparse(dest_url or "")
    init_host = (init_p.netloc or "").lower()
    dest_host = (dest_p.netloc or "").lower()
    if not dest_host:
        return False
    if board_domain in init_host:
        return board_domain not in dest_host
    # Local mock server (127.0.0.1/localhost): external if host changed or path moved into an employer ATS path
    if dest_host != init_host:
        return True
    board_slug = board_domain.split(".")[0]
    init_path = (init_p.path or "").lower()
    dest_path = (dest_p.path or "").lower()
    return (board_slug in init_path) and (board_slug not in dest_path)


def _click_and_capture_redirect(
    page: Any,
    ctx: Any,
    btn_loc: Any,
    *,
    board_domain: str,
) -> tuple[bool, Any, str]:
    """
    Click an external-apply trigger on a job board and detect whether it opened a new employer tab
    or redirected the current tab off `board_domain`.
    """
    initial_url = str(getattr(page, "url", "") or "")
    href = ""
    try:
        href = _unwrap_board_redirect(str(btn_loc.get_attribute("href") or ""))
    except Exception:
        href = ""

    # If the anchor already carries a clean external https:// destination, navigate directly
    if href.startswith(("http://", "https://")) and _is_external_destination(initial_url, href, board_domain):
        try:
            page.goto(href, wait_until="domcontentloaded", timeout=25000)
            time.sleep(1.5)
            return True, page, str(getattr(page, "url", "") or href)
        except Exception:
            pass

    pages_before = list(getattr(ctx, "pages", []) or []) if ctx is not None else []
    try:
        btn_loc.click(timeout=3500)
    except Exception:
        return False, page, initial_url
    time.sleep(2.0)

    if ctx is not None:
        pages_after = list(getattr(ctx, "pages", []) or [])
        new_tabs = [p for p in pages_after if p not in pages_before]
        if new_tabs:
            new_p = new_tabs[-1]
            wait_fn = getattr(new_p, "wait_for_load_state", None)
            if callable(wait_fn):
                try:
                    wait_fn("domcontentloaded", timeout=10000)
                except Exception:
                    pass
            new_u = str(getattr(new_p, "url", "") or "")
            return _is_external_destination(initial_url, new_u, board_domain), new_p, new_u

    cur_u = str(getattr(page, "url", "") or "")
    return _is_external_destination(initial_url, cur_u, board_domain), page, cur_u


def _handoff_external_career_site(
    target_page: Any,
    ctx: Any,
    orig_board_url: str,
    external_url: str,
    board: str,
    profile: dict[str, Any],
    *,
    ats_handoff_fn: Callable[..., tuple[Any, dict[str, Any]]] | None,
    idx: int,
    company: str,
    auto_submit: bool,
    use_gmail_otp: bool,
    max_steps: int,
    screenshots_dir: pathlib.Path | None,
    snapshots_dir: pathlib.Path | None,
    otp_timeout_s: int,
    deadline: float | None,
    code_fetcher: Callable[..., dict[str, Any]] | None,
) -> tuple[Any, dict[str, Any]]:
    """Delegate an external company career-site redirect straight into `ats_autofill.process_application_tab`."""
    if not callable(ats_handoff_fn):
        return target_page, {
            "original_url": orig_board_url,
            "normalized_url": external_url,
            "redirected_to_url": external_url,
            "board_platform": board,
            "apply_route": f"{board}_external_career_site",
            "company": company,
            "status": "REDIRECTED_EXTERNAL",
            "filled_fields": [],
            "verified_fields": [],
            "unanswered_required": [],
            "resume_uploaded": False,
            "resume_verified": False,
            "submitted": False,
            "auto_submitted": False,
            "confirmation_evidence": f"Redirected from {board} to external company portal: {external_url}",
        }

    print(f"[job_board:{board}]   External company career-site redirect -> handing off to ats_autofill: {external_url}", flush=True)
    active_p, rec = ats_handoff_fn(
        target_page,
        ctx,
        external_url,
        external_url,
        profile,
        idx=idx,
        company=company,
        auto_submit=auto_submit,
        use_gmail_otp=use_gmail_otp,
        skip_goto=True,
        max_steps=max_steps,
        screenshots_dir=screenshots_dir,
        snapshots_dir=snapshots_dir,
        otp_timeout_s=otp_timeout_s,
        deadline=deadline,
        code_fetcher=code_fetcher,
    )
    rec["original_url"] = orig_board_url
    rec["redirected_to_url"] = external_url
    rec["board_platform"] = board
    rec["apply_route"] = f"{board}_external_career_site"
    return active_p, rec


def _base_board_record(orig_url: str, board: str, company: str = "") -> dict[str, Any]:
    return {
        "original_url": orig_url,
        "normalized_url": orig_url,
        "redirected_to_url": "",
        "board_platform": board,
        "apply_route": board,
        "company": company,
        "clicked_apply": False,
        "status": "NO_FORM_DETECTED",
        "filled_fields": [],
        "verified_fields": [],
        "unverified_fields": [],
        "verified_screening_fields": [],
        "unanswered_required": [],
        "skipped_sensitive_fields": [],
        "chatbot_transcript": [],
        "resume_uploaded": False,
        "resume_verified": False,
        "resume_filename": "",
        "captcha_detected": False,
        "gmail_otp_used": False,
        "gmail_otp_masked": "",
        "submitted": False,
        "auto_submitted": False,
        "confirmation_url": "",
        "confirmation_evidence": "",
        "filled_screenshot": "",
        "submitted_screenshot": "",
        "steps_executed": 0,
        "error": "",
    }


def _extract_label_for_element(root: Any, el_loc: Any) -> str:
    """Resolve readable question/label text for a form control inside a job-board modal."""
    eval_fn = getattr(el_loc, "evaluate", None)
    if callable(eval_fn):
        try:
            lbl = str(
                eval_fn(
                    """el => {
                      const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                      if (el.id) {
                        try {
                          const lf = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                          if (lf && norm(lf.innerText || lf.textContent)) return norm(lf.innerText || lf.textContent);
                        } catch (e) {}
                      }
                      const wrap = el.closest('.fb-dash-form-element, .jobs-easy-apply-form-section__grouping, .ia-Questions-item, [data-testid="ia-Questions-item"], fieldset, .field');
                      if (wrap) {
                        const l = wrap.querySelector('legend, label, .fb-dash-form-element__label, [data-test-text-entity-list-form-title]');
                        if (l && norm(l.innerText || l.textContent)) return norm(l.innerText || l.textContent);
                      }
                      return norm(el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '');
                    }"""
                )
                or ""
            ).strip()
            if lbl:
                return lbl
        except Exception:
            pass

    for attr in ("aria-label", "placeholder", "name", "id"):
        try:
            v = str(el_loc.get_attribute(attr) or "").strip()
            if v and v.lower() != "false":
                return v
        except Exception:
            continue
    return ""


def _is_required_control(el_loc: Any) -> bool:
    for attr in ("required", "aria-required"):
        try:
            v = el_loc.get_attribute(attr)
            if v is not None and str(v).strip().lower() not in ("false", "0"):
                return True
        except Exception:
            continue
    return False


def _fill_board_form_controls(
    scope: Any,
    page: Any,
    profile: dict[str, Any],
    board_answers: dict[str, Any],
    rec: dict[str, Any],
    *,
    ats_resolver: Callable[[str, dict[str, Any]], tuple[str, str] | None] | None,
    scorer: Callable[[str, str], int],
    unfollow_linkedin: bool = False,
) -> list[dict[str, Any]]:
    """
    Inspect & fill visible `<select>`, `<fieldset>` radio groups, `<input>`, `<textarea>`,
    and `<input type='file'>` controls inside a job-board modal (LinkedIn Easy Apply / Indeed Apply / Wellfound).
    Returns a list of unanswered required controls (`[{"label": ..., "widget": ...}]`).
    """
    unanswered: list[dict[str, Any]] = []
    cand = profile.get("candidate") or {}

    def _record_fill(k: str, verified: bool) -> None:
        if k not in rec["filled_fields"]:
            rec["filled_fields"].append(k)
        if verified and k not in rec["verified_fields"]:
            rec["verified_fields"].append(k)

    # 1. File upload (Resume)
    resume_raw = str(cand.get("resume_docx_path") or "").strip()
    resume_path = pathlib.Path(resume_raw).expanduser() if resume_raw else None
    if resume_path and resume_path.is_file() and not rec["resume_uploaded"]:
        for fsel in (
            "input[data-testid='resume-selection-file-resume-upload-radio-card-file-input']",
            "input[type='file'][name*='resume' i]",
            "input[type='file']",
        ):
            try:
                floc = scope.locator(fsel).first
                if floc.count() > 0:
                    up = _wd.upload_file_widget(floc, str(resume_path))
                    if up.get("ok"):
                        rec["resume_uploaded"] = True
                        rec["resume_verified"] = True
                        rec["resume_filename"] = resume_path.name
                        break
            except Exception:
                continue

    # 2. Native <select> dropdowns (LinkedIn Email, Phone country code, Yes/No screening dropdowns)
    try:
        selects = scope.locator("select")
        scnt = selects.count()
    except Exception:
        scnt = 0
    for i in range(min(scnt, 25)):
        sloc = selects.nth(i)
        try:
            if not sloc.is_visible():
                continue
            lbl = _extract_label_for_element(scope, sloc)
            cur_val = ""
            try:
                cur_val = (sloc.input_value() or "").strip()
            except Exception:
                cur_val = ""
            is_placeholder = (not cur_val) or cur_val.lower() in ("select an option", "select", "-- select --", "please select")
            if not is_placeholder:
                continue
            resolved = resolve_board_answer(lbl, profile, board_answers, ats_resolver=ats_resolver)
            if resolved:
                ans_key, ans_val = resolved
                res = _wd.select_native_dropbox(sloc, ans_val, scorer=scorer)
                if res.get("ok"):
                    _record_fill(ans_key, True)
                    continue
            if _is_required_control(sloc) or "*" in lbl:
                unanswered.append({"label": lbl or f"select_{i}", "widget": "native_select"})
        except Exception:
            continue

    # 3. Radio button groups (<fieldset> / [role="radiogroup"])
    handled_radio_names: set[str] = set()
    for grp_sel in ("fieldset", "[role='radiogroup']"):
        try:
            groups = scope.locator(grp_sel)
            gcnt = groups.count()
        except Exception:
            gcnt = 0
        for gi in range(min(gcnt, 25)):
            grp = groups.nth(gi)
            try:
                radios = grp.locator("input[type='radio']")
                rcnt = radios.count()
                if rcnt <= 0:
                    continue
                rname = str(radios.nth(0).get_attribute("name") or f"{grp_sel}_{gi}")
                if rname in handled_radio_names:
                    continue
                handled_radio_names.add(rname)

                # Skip if already answered
                already_checked = False
                is_req = False
                for ri in range(min(rcnt, 12)):
                    rad = radios.nth(ri)
                    if _is_required_control(rad):
                        is_req = True
                    try:
                        if rad.is_checked():
                            already_checked = True
                            break
                    except Exception:
                        pass
                if already_checked:
                    continue

                gtxt = ""
                try:
                    gtxt = (grp.inner_text() or "").strip()
                except Exception:
                    gtxt = rname
                first_line = next((ln.strip() for ln in gtxt.splitlines() if ln.strip()), gtxt[:120])
                resolved = resolve_board_answer(first_line or gtxt, profile, board_answers, ats_resolver=ats_resolver)
                if resolved:
                    ans_key, ans_val = resolved
                    res = _wd.select_radio_option(page, radios.nth(0), ans_val, scorer=scorer)
                    if res.get("ok"):
                        _record_fill(ans_key, True)
                        continue
                if is_req or "*" in first_line:
                    unanswered.append({"label": first_line[:120], "widget": "radio_group"})
            except Exception:
                continue

    # 4. Text / number / tel / email / date <input> and <textarea>
    for inp_sel in ("input", "textarea"):
        try:
            inps = scope.locator(inp_sel)
            icnt = inps.count()
        except Exception:
            icnt = 0
        for i in range(min(icnt, 40)):
            loc = inps.nth(i)
            try:
                itype = str(loc.get_attribute("type") or ("textarea" if inp_sel == "textarea" else "text")).lower()
                if itype in ("hidden", "file", "submit", "button", "radio"):
                    continue
                if not loc.is_visible() or not loc.is_editable():
                    continue
                lbl = _extract_label_for_element(scope, loc)

                # Checkbox handling (including optional LinkedIn "Follow company" uncheck!)
                if itype == "checkbox":
                    lbl_l = lbl.lower()
                    if unfollow_linkedin and ("stay up to date" in lbl_l or "follow " in lbl_l):
                        _wd.set_checkbox_or_switch(page, loc, "No", widget_kind="checkbox")
                        continue
                    try:
                        if loc.is_checked():
                            continue
                    except Exception:
                        pass
                    resolved = resolve_board_answer(lbl, profile, board_answers, ats_resolver=ats_resolver)
                    if resolved:
                        ans_key, ans_val = resolved
                        if ans_val.lower() in ("yes", "true", "checked"):
                            res = _wd.set_checkbox_or_switch(page, loc, "Yes", widget_kind="checkbox")
                            if res.get("ok"):
                                _record_fill(ans_key, True)
                                continue
                    if _is_required_control(loc):
                        unanswered.append({"label": lbl or f"checkbox_{i}", "widget": "checkbox"})
                    continue

                if itype == "password" or NEVER_AUTO_FILL_RE.search(lbl):
                    rec["skipped_sensitive_fields"].append(lbl or itype)
                    continue

                cur = (loc.input_value() or "").strip()
                if cur:
                    continue

                resolved = resolve_board_answer(lbl, profile, board_answers, ats_resolver=ats_resolver)
                if resolved:
                    ans_key, ans_val = resolved
                    wk = "number_box" if itype == "number" else ("date_picker" if itype == "date" else ("textarea" if inp_sel == "textarea" else "text_box"))
                    res = _wd.fill_text_or_number_or_date(loc, ans_val, widget_kind=wk)
                    if res.get("ok"):
                        _record_fill(ans_key, True)
                        continue
                if _is_required_control(loc) or "*" in lbl:
                    unanswered.append({"label": lbl or f"input_{i}", "widget": itype})
            except Exception:
                continue

    return unanswered


# ---------------------------------------------------------------------------
# 1. LinkedIn Applier (Easy Apply Multi-Step Modal + External Career Redirect)
# ---------------------------------------------------------------------------

def apply_linkedin_job(
    page: Any,
    ctx: Any,
    orig_url: str,
    profile: dict[str, Any],
    *,
    board_answers: dict[str, Any] | None = None,
    ats_handoff_fn: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
    ats_resolver: Callable[[str, dict[str, Any]], tuple[str, str] | None] | None = None,
    scorer: Callable[[str, str], int] = _wd.default_option_score,
    idx: int = 1,
    company: str = "",
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    skip_goto: bool = False,
    max_steps: int = 12,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    snapshots_dir: pathlib.Path | None = None,
    otp_timeout_s: int = 90,
    deadline: float | None = None,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
) -> tuple[Any, dict[str, Any]]:
    rec = _base_board_record(orig_url, "linkedin", company=company)
    ba = board_answers if board_answers is not None else load_board_answers()
    unfollow_co = bool(ba.get("unfollow_company_on_linkedin", True))

    if not skip_goto:
        page.goto(orig_url, wait_until="domcontentloaded", timeout=25000)
        time.sleep(2.0)

    body = _read_text(page)
    if _has_captcha_gate(page, body):
        rec["status"] = "CAPTCHA_PAUSED"
        rec["captcha_detected"] = True
        rec["confirmation_evidence"] = "LinkedIn security verification / CAPTCHA detected — paused without bypassing."
        return page, rec

    if _has_login_wall(page, "linkedin", body):
        rec["status"] = "LOGIN_REQUIRED"
        rec["confirmation_evidence"] = "LinkedIn login required — sign in once inside the isolated Chrome profile."
        return page, rec

    if LINKEDIN_LIMIT_RE.search(body):
        rec["status"] = "RATE_LIMITED"
        rec["confirmation_evidence"] = "LinkedIn daily Easy Apply submission limit reached."
        return page, rec

    if ALREADY_APPLIED_RE.search(body) and not _first_visible(page, LINKEDIN_EASY_APPLY_SELECTORS + LINKEDIN_EXTERNAL_APPLY_SELECTORS)[0]:
        rec["status"] = "ALREADY_APPLIED"
        rec["confirmation_evidence"] = "LinkedIn job already shows Applied status."
        return page, rec

    # Check Easy Apply button vs External Apply button
    easy_btn, _ = _first_visible(page, LINKEDIN_EASY_APPLY_SELECTORS)
    if easy_btn is None:
        ext_btn, _ = _first_visible(page, LINKEDIN_EXTERNAL_APPLY_SELECTORS)
        if ext_btn is not None:
            rec["clicked_apply"] = True
            redirected, target_page, target_url = _click_and_capture_redirect(page, ctx, ext_btn, board_domain="linkedin.com")
            if redirected:
                return _handoff_external_career_site(
                    target_page,
                    ctx,
                    orig_url,
                    target_url,
                    "linkedin",
                    profile,
                    ats_handoff_fn=ats_handoff_fn,
                    idx=idx,
                    company=company,
                    auto_submit=auto_submit,
                    use_gmail_otp=use_gmail_otp,
                    max_steps=max_steps,
                    screenshots_dir=screenshots_dir,
                    snapshots_dir=snapshots_dir,
                    otp_timeout_s=otp_timeout_s,
                    deadline=deadline,
                    code_fetcher=code_fetcher,
                )
            rec["status"] = "NO_FORM_DETECTED"
            rec["confirmation_evidence"] = "Clicked LinkedIn Apply button but did not leave linkedin.com or open Easy Apply modal."
            return target_page, rec

        # Could an Easy Apply modal already be open (e.g. live CDP tab)?
        modal_already, _ = _first_visible(page, ["div.jobs-easy-apply-modal", "div[role='dialog']"])
        if modal_already is None:
            rec["status"] = "NO_FORM_DETECTED"
            rec["confirmation_evidence"] = "No Easy Apply or External Apply button found on LinkedIn job page."
            return page, rec
    else:
        easy_btn.click(timeout=3500)
        rec["clicked_apply"] = True
        time.sleep(1.5)
        # Guard against LinkedIn Premium upsell redirect
        if "linkedin.com/premium" in str(getattr(page, "url", "") or "").lower():
            rec["status"] = "NO_FORM_DETECTED"
            rec["confirmation_evidence"] = "LinkedIn redirected to Premium upsell page; stopped cleanly."
            return page, rec
        cont_btn, _ = _first_visible(page, ["button:has-text('Continue applying')", "a:has-text('Continue applying')"])
        if cont_btn is not None:
            cont_btn.click(timeout=2500)
            time.sleep(1.0)

    rec["apply_route"] = "linkedin_easy_apply"
    prev_fp = ""
    stagnant = 0

    for step in range(1, max(1, max_steps) + 1):
        if deadline is not None and time.monotonic() >= deadline:
            rec["status"] = "TIMED_OUT"
            rec["confirmation_evidence"] = f"LinkedIn Easy Apply stopped at execution time limit (step {step})."
            break
        rec["steps_executed"] = step

        body_now = _read_text(page)
        if _has_captcha_gate(page, body_now):
            rec["status"] = "CAPTCHA_PAUSED"
            rec["captcha_detected"] = True
            rec["confirmation_evidence"] = "CAPTCHA detected inside LinkedIn Easy Apply."
            break

        if BOARD_CONFIRM_RE.search(body_now) and not _first_visible(page, LINKEDIN_SUBMIT_SELECTORS + LINKEDIN_NEXT_SELECTORS)[0]:
            rec["status"] = "SUBMITTED_CONFIRMED"
            rec["submitted"] = True
            rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
            rec["confirmation_evidence"] = "LinkedIn Easy Apply confirmed submitted."
            rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
            rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_linkedin_submitted.png" if screenshots_dir else None)
            break

        modal_loc, _ = _first_visible(page, ["div.jobs-easy-apply-modal", "div[role='dialog']"])
        scope = modal_loc if modal_loc is not None else page

        unanswered = _fill_board_form_controls(
            scope,
            page,
            profile,
            ba,
            rec,
            ats_resolver=ats_resolver,
            scorer=scorer,
            unfollow_linkedin=unfollow_co,
        )
        rec["unanswered_required"] = unanswered

        # Check LinkedIn inline validation feedback
        inline_errs: list[str] = []
        for esel in (".artdeco-inline-feedback--error", "[data-testid='text-input-helper-text']"):
            try:
                eg = scope.locator(esel)
                for ei in range(min(eg.count(), 6)):
                    et = (eg.nth(ei).inner_text() or "").strip()
                    if et:
                        inline_errs.append(et)
            except Exception:
                continue

        if unanswered:
            labels = [u["label"] for u in unanswered[:6]]
            rec["status"] = "NEEDS_HUMAN_INPUT"
            rec["confirmation_evidence"] = f"LinkedIn Easy Apply paused — unanswered required question(s): {', '.join(labels)}"
            rec["filled_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_linkedin_needs_input.png" if screenshots_dir else None)
            break

        submit_btn, _ = _first_visible(scope, LINKEDIN_SUBMIT_SELECTORS)
        if submit_btn is not None:
            rec["filled_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_linkedin_review.png" if screenshots_dir else None)
            if not auto_submit:
                rec["status"] = "FILLED_PENDING_SUBMIT"
                rec["confirmation_evidence"] = "LinkedIn Easy Apply reached Review/Submit step (--no-submit). Click Submit manually."
                break
            submit_btn.click(timeout=3500)
            rec["auto_submitted"] = True
            time.sleep(2.0)
            post_body = _read_text(page)
            if BOARD_CONFIRM_RE.search(post_body) or ALREADY_APPLIED_RE.search(post_body) or not _first_visible(page, LINKEDIN_SUBMIT_SELECTORS)[0]:
                rec["status"] = "SUBMITTED_CONFIRMED"
                rec["submitted"] = True
                rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
                rec["confirmation_evidence"] = "LinkedIn Easy Apply submitted and confirmed."
                rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
                rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_linkedin_submitted.png" if screenshots_dir else None)
            else:
                rec["status"] = "VALIDATION_ERROR"
                rec["confirmation_evidence"] = f"Submit clicked but modal remained open ({'; '.join(inline_errs[:2]) or 'check modal'})."
            break

        next_btn, _ = _first_visible(scope, LINKEDIN_NEXT_SELECTORS)
        if next_btn is None:
            rec["status"] = "VALIDATION_ERROR" if inline_errs else "FILLED_PENDING_SUBMIT"
            rec["confirmation_evidence"] = "; ".join(inline_errs[:3]) if inline_errs else "No Next or Submit button found in LinkedIn Easy Apply modal."
            break

        cur_fp = f"{len(rec['filled_fields'])}|{body_now[:400]}"
        if cur_fp == prev_fp:
            stagnant += 1
            if stagnant >= 2:
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["confirmation_evidence"] = f"LinkedIn Easy Apply stalled on step {step} ({'; '.join(inline_errs[:2]) or 'check required inputs'})."
                break
        else:
            stagnant = 0
            prev_fp = cur_fp

        next_btn.click(timeout=3000)
        time.sleep(1.2)

    return page, rec


# ---------------------------------------------------------------------------
# 2. Naukri Applier (Company-Site Redirect + 1-Click + Recruiter Chatbot Drawer)
# ---------------------------------------------------------------------------

def _read_latest_naukri_bot_question(page: Any) -> str:
    try:
        msgs = page.locator(NAUKRI_CHAT_BOT_MSG_SELECTOR)
        cnt = msgs.count()
        if cnt > 0:
            for i in range(cnt - 1, -1, -1):
                txt = (msgs.nth(i).inner_text() or "").strip()
                if txt:
                    return txt
    except Exception:
        pass
    return ""


def _is_naukri_drawer_open(page: Any) -> bool:
    for sel in NAUKRI_CHAT_DRAWER_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                return True
        except Exception:
            continue
    return False


def apply_naukri_job(
    page: Any,
    ctx: Any,
    orig_url: str,
    profile: dict[str, Any],
    *,
    board_answers: dict[str, Any] | None = None,
    ats_handoff_fn: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
    ats_resolver: Callable[[str, dict[str, Any]], tuple[str, str] | None] | None = None,
    scorer: Callable[[str, str], int] = _wd.default_option_score,
    idx: int = 1,
    company: str = "",
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    skip_goto: bool = False,
    max_steps: int = 20,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    snapshots_dir: pathlib.Path | None = None,
    otp_timeout_s: int = 90,
    deadline: float | None = None,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
) -> tuple[Any, dict[str, Any]]:
    rec = _base_board_record(orig_url, "naukri", company=company)
    ba = board_answers if board_answers is not None else load_board_answers()
    cand = profile.get("candidate") or {}

    if not skip_goto:
        page.goto(orig_url, wait_until="domcontentloaded", timeout=25000)
        time.sleep(2.0)

    body = _read_text(page)
    if _has_captcha_gate(page, body):
        rec["status"] = "CAPTCHA_PAUSED"
        rec["captcha_detected"] = True
        rec["confirmation_evidence"] = "Naukri CAPTCHA / access check detected — paused without bypassing."
        return page, rec

    if _has_login_wall(page, "naukri", body):
        rec["status"] = "LOGIN_REQUIRED"
        rec["confirmation_evidence"] = "Naukri login required — sign in directly inside Chrome."
        return page, rec

    if NAUKRI_QUOTA_RE.search(body):
        rec["status"] = "RATE_LIMITED"
        rec["confirmation_evidence"] = "Naukri daily application quota expired."
        return page, rec

    if ALREADY_APPLIED_RE.search(body) and not _is_naukri_drawer_open(page):
        rec["status"] = "ALREADY_APPLIED"
        rec["confirmation_evidence"] = "Naukri job already marked Applied."
        return page, rec

    # Branch A: "Apply on company site" -> external employer career portal handoff!
    ext_btn, _ = _first_visible(page, NAUKRI_COMPANY_SITE_SELECTORS)
    if ext_btn is not None:
        rec["clicked_apply"] = True
        redirected, target_page, target_url = _click_and_capture_redirect(page, ctx, ext_btn, board_domain="naukri.com")
        if redirected:
            return _handoff_external_career_site(
                target_page,
                ctx,
                orig_url,
                target_url,
                "naukri",
                profile,
                ats_handoff_fn=ats_handoff_fn,
                idx=idx,
                company=company,
                auto_submit=auto_submit,
                use_gmail_otp=use_gmail_otp,
                max_steps=max_steps,
                screenshots_dir=screenshots_dir,
                snapshots_dir=snapshots_dir,
                otp_timeout_s=otp_timeout_s,
                deadline=deadline,
                code_fetcher=code_fetcher,
            )
        rec["status"] = "NO_FORM_DETECTED"
        rec["confirmation_evidence"] = "Clicked Naukri 'Apply on company site' but no external company portal opened."
        return target_page, rec

    # Branch B: Naukri Native Apply + Recruiter Chatbot Drawer
    if not _is_naukri_drawer_open(page):
        apply_btn, _ = _first_visible(page, NAUKRI_NATIVE_APPLY_SELECTORS)
        if apply_btn is None:
            rec["status"] = "NO_FORM_DETECTED"
            rec["confirmation_evidence"] = "No Apply button found on Naukri listing."
            return page, rec
        if not auto_submit:
            rec["status"] = "FILLED_PENDING_SUBMIT"
            rec["confirmation_evidence"] = "Paused before Naukri native Apply (--no-submit). Review listing and click Apply manually."
            rec["filled_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_naukri_pending.png" if screenshots_dir else None)
            return page, rec
        apply_btn.click(timeout=3500)
        rec["clicked_apply"] = True
        time.sleep(1.5)

        # Inline custom first/last name prompt (rare Naukri legacy form)
        for cid, cval, ckey in (
            ("#CUSTOM-FIRSTNAME", str(cand.get("first_name") or ""), "first_name"),
            ("#CUSTOM-LASTNAME", str(cand.get("last_name") or ""), "last_name"),
        ):
            if cval:
                try:
                    floc = page.locator(cid).first
                    if floc.count() > 0 and floc.is_visible():
                        if _wd.fill_text_or_number_or_date(floc, cval).get("ok"):
                            rec["filled_fields"].append(ckey)
                            rec["verified_fields"].append(ckey)
                except Exception:
                    pass
        sub_inline, _ = _first_visible(page, ["button:has-text('Submit and Apply')"])
        if sub_inline is not None:
            sub_inline.click(timeout=3000)
            time.sleep(1.5)

    # If no chatbot drawer appeared, check 1-click Apply confirmation
    if not _is_naukri_drawer_open(page):
        post_body = _read_text(page)
        if BOARD_CONFIRM_RE.search(post_body) or ALREADY_APPLIED_RE.search(post_body):
            rec["apply_route"] = "naukri_one_click"
            rec["status"] = "SUBMITTED_CONFIRMED"
            rec["submitted"] = True
            rec["auto_submitted"] = True
            rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
            rec["confirmation_evidence"] = "Naukri 1-click Apply confirmed."
            rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
            rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_naukri_submitted.png" if screenshots_dir else None)
            return page, rec

    # Naukri Recruiter Chatbot Drawer loop
    rec["apply_route"] = "naukri_chatbot"
    last_question = ""
    repeated_same_q = 0

    for turn in range(1, max(1, max_steps) + 1):
        if deadline is not None and time.monotonic() >= deadline:
            rec["status"] = "TIMED_OUT"
            rec["confirmation_evidence"] = f"Naukri chatbot stopped at execution time limit (turn {turn})."
            break
        rec["steps_executed"] = turn

        body_now = _read_text(page)
        if _has_captcha_gate(page, body_now):
            rec["status"] = "CAPTCHA_PAUSED"
            rec["captcha_detected"] = True
            rec["confirmation_evidence"] = "CAPTCHA detected during Naukri chatbot."
            break

        if not _is_naukri_drawer_open(page) or (BOARD_CONFIRM_RE.search(body_now) and not _first_visible(page, NAUKRI_CHAT_TEXTAREA_SELECTORS + [NAUKRI_CHAT_RADIO_CONTAINER_SELECTOR])[0]):
            rec["status"] = "SUBMITTED_CONFIRMED"
            rec["submitted"] = True
            rec["auto_submitted"] = True
            rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
            rec["confirmation_evidence"] = f"Naukri Recruiter Chatbot completed ({len(rec['chatbot_transcript'])} verified answers)."
            rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
            rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_naukri_chat_submitted.png" if screenshots_dir else None)
            break

        question_text = _read_latest_naukri_bot_question(page)
        if question_text and question_text == last_question:
            repeated_same_q += 1
            if repeated_same_q >= 2:
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["unanswered_required"].append({"label": question_text, "widget": "naukri_chatbot"})
                rec["confirmation_evidence"] = f"Naukri chatbot question did not advance: '{question_text}'"
                rec["filled_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_naukri_chat_stuck.png" if screenshots_dir else None)
                break
        else:
            repeated_same_q = 0
            last_question = question_text

        # 1. Check Radio options inside Chatbot Drawer (.singleselect-radiobutton-container)
        radio_container, _ = _first_visible(page, [NAUKRI_CHAT_RADIO_CONTAINER_SELECTOR])
        if radio_container is not None:
            radios = radio_container.locator(".ssrc__radio, input[type='radio']")
            labels = radio_container.locator(".ssrc__label, label")
            rcnt = radios.count()
            lcnt = labels.count()
            options: list[tuple[Any, str]] = []
            for ri in range(min(max(rcnt, lcnt), 15)):
                r_el = radios.nth(ri) if ri < rcnt else labels.nth(ri)
                lbl_txt = ""
                if ri < lcnt:
                    try:
                        lbl_txt = (labels.nth(ri).inner_text() or "").strip()
                    except Exception:
                        lbl_txt = ""
                if not lbl_txt and ri < rcnt:
                    try:
                        lbl_txt = str(radios.nth(ri).get_attribute("value") or "").strip()
                    except Exception:
                        lbl_txt = ""
                if lbl_txt:
                    options.append((r_el, lbl_txt))

            resolved = resolve_board_answer(question_text, profile, ba, ats_resolver=ats_resolver)
            if not resolved:
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["unanswered_required"].append({"label": question_text or "Naukri Chatbot Radio", "widget": "naukri_radio", "options": [o[1] for o in options]})
                rec["confirmation_evidence"] = f"Naukri chatbot paused on unseen radio question: '{question_text}' (options: {[o[1] for o in options]})"
                rec["filled_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_naukri_chat_unseen.png" if screenshots_dir else None)
                break

            ans_key, ans_val = resolved
            best_sc = 0
            best_opt = None
            best_lbl = ""
            for el, otxt in options:
                sc = scorer(otxt, ans_val)
                if sc > best_sc:
                    best_sc, best_opt, best_lbl = sc, el, otxt

            if best_opt is None or best_sc <= 0:
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["unanswered_required"].append({"label": question_text, "widget": "naukri_radio", "options": [o[1] for o in options]})
                rec["confirmation_evidence"] = f"Verified answer '{ans_val}' did not match Naukri radio options {[o[1] for o in options]}."
                break

            if hasattr(best_opt, "check"):
                try:
                    best_opt.check(timeout=2000)
                except Exception:
                    best_opt.click(timeout=2000)
            else:
                best_opt.click(timeout=2000)
            time.sleep(0.4)
            save_btn, _ = _first_visible(page, NAUKRI_CHAT_SAVE_SELECTORS)
            if save_btn is not None:
                save_btn.click(timeout=2500)
            rec["chatbot_transcript"].append({"question": question_text, "answer_key": ans_key, "selected": best_lbl, "widget": "radio"})
            if ans_key not in rec["filled_fields"]:
                rec["filled_fields"].append(ans_key)
                rec["verified_fields"].append(ans_key)
            time.sleep(0.8)
            continue

        # 2. Check Contenteditable / Text Input inside Chatbot Drawer
        chat_box, _ = _first_visible(page, NAUKRI_CHAT_TEXTAREA_SELECTORS)
        if chat_box is not None:
            resolved = resolve_board_answer(question_text, profile, ba, ats_resolver=ats_resolver)
            if not resolved:
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["unanswered_required"].append({"label": question_text or "Naukri Chatbot Text", "widget": "naukri_text"})
                rec["confirmation_evidence"] = f"Naukri chatbot paused on unseen question: '{question_text}'. Add verified answer to config/board_answers.json."
                rec["filled_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_naukri_chat_unseen.png" if screenshots_dir else None)
                break

            ans_key, ans_val = resolved
            is_ce = str(chat_box.get_attribute("contenteditable") or "").lower() == "true"
            if is_ce:
                fill_r = _wd.fill_contenteditable(chat_box, ans_val)
            else:
                fill_r = _wd.fill_text_or_number_or_date(chat_box, ans_val)
            if not fill_r.get("ok"):
                rec["status"] = "VALIDATION_ERROR"
                rec["confirmation_evidence"] = f"Could not fill Naukri chatbot input for '{question_text}'."
                break

            time.sleep(0.3)
            save_btn, _ = _first_visible(page, NAUKRI_CHAT_SAVE_SELECTORS)
            if save_btn is not None:
                save_btn.click(timeout=2500)
            rec["chatbot_transcript"].append({"question": question_text, "answer_key": ans_key, "widget": "contenteditable" if is_ce else "text"})
            if ans_key not in rec["filled_fields"]:
                rec["filled_fields"].append(ans_key)
                rec["verified_fields"].append(ans_key)
            time.sleep(0.8)
            continue

        # 3. Standalone Save/Submit button ready in drawer footer
        save_btn, _ = _first_visible(page, NAUKRI_CHAT_SAVE_SELECTORS)
        if save_btn is not None:
            save_btn.click(timeout=2500)
            time.sleep(1.0)
            continue

        rec["status"] = "NEEDS_HUMAN_INPUT"
        rec["confirmation_evidence"] = f"Naukri chatbot open with unrecognized widget (last prompt: '{question_text}')."
        break

    return page, rec


# ---------------------------------------------------------------------------
# 3. Indeed Applier (Strict Turnstile/CAPTCHA Pause + External Handoff + Indeed Apply)
# ---------------------------------------------------------------------------

def apply_indeed_job(
    page: Any,
    ctx: Any,
    orig_url: str,
    profile: dict[str, Any],
    *,
    board_answers: dict[str, Any] | None = None,
    ats_handoff_fn: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
    ats_resolver: Callable[[str, dict[str, Any]], tuple[str, str] | None] | None = None,
    scorer: Callable[[str, str], int] = _wd.default_option_score,
    idx: int = 1,
    company: str = "",
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    skip_goto: bool = False,
    max_steps: int = 10,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    snapshots_dir: pathlib.Path | None = None,
    otp_timeout_s: int = 90,
    deadline: float | None = None,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
) -> tuple[Any, dict[str, Any]]:
    rec = _base_board_record(orig_url, "indeed", company=company)
    ba = board_answers if board_answers is not None else load_board_answers()

    if not skip_goto:
        page.goto(orig_url, wait_until="domcontentloaded", timeout=25000)
        time.sleep(2.0)

    body = _read_text(page)
    if _has_captcha_gate(page, body):
        rec["status"] = "CAPTCHA_PAUSED"
        rec["captcha_detected"] = True
        rec["confirmation_evidence"] = "Indeed Cloudflare Turnstile / CAPTCHA detected — stopped cleanly without bypassing."
        return page, rec

    if _has_login_wall(page, "indeed", body):
        rec["status"] = "LOGIN_REQUIRED"
        rec["confirmation_evidence"] = "Indeed login required — sign in manually in Chrome."
        return page, rec

    if ALREADY_APPLIED_RE.search(body) and not _first_visible(page, INDEED_APPLY_SELECTORS + INDEED_EXTERNAL_SELECTORS)[0]:
        rec["status"] = "ALREADY_APPLIED"
        rec["confirmation_evidence"] = "Indeed job already applied."
        return page, rec

    # Branch A: External company site redirect
    ext_btn, _ = _first_visible(page, INDEED_EXTERNAL_SELECTORS)
    if ext_btn is not None:
        rec["clicked_apply"] = True
        redirected, target_page, target_url = _click_and_capture_redirect(page, ctx, ext_btn, board_domain="indeed.com")
        if redirected:
            return _handoff_external_career_site(
                target_page,
                ctx,
                orig_url,
                target_url,
                "indeed",
                profile,
                ats_handoff_fn=ats_handoff_fn,
                idx=idx,
                company=company,
                auto_submit=auto_submit,
                use_gmail_otp=use_gmail_otp,
                max_steps=max_steps,
                screenshots_dir=screenshots_dir,
                snapshots_dir=snapshots_dir,
                otp_timeout_s=otp_timeout_s,
                deadline=deadline,
                code_fetcher=code_fetcher,
            )
        page = target_page

    # Branch B: Indeed Apply multi-step flow
    apply_btn, _ = _first_visible(page, INDEED_APPLY_SELECTORS)
    if apply_btn is not None:
        rec["clicked_apply"] = True
        redirected, active_page, target_url = _click_and_capture_redirect(page, ctx, apply_btn, board_domain="indeed.com")
        if redirected:
            return _handoff_external_career_site(
                active_page,
                ctx,
                orig_url,
                target_url,
                "indeed",
                profile,
                ats_handoff_fn=ats_handoff_fn,
                idx=idx,
                company=company,
                auto_submit=auto_submit,
                use_gmail_otp=use_gmail_otp,
                max_steps=max_steps,
                screenshots_dir=screenshots_dir,
                snapshots_dir=snapshots_dir,
                otp_timeout_s=otp_timeout_s,
                deadline=deadline,
                code_fetcher=code_fetcher,
            )
        page = active_page

    rec["apply_route"] = "indeed_apply"
    prev_fp = ""
    stagnant = 0

    for step in range(1, max(1, max_steps) + 1):
        if deadline is not None and time.monotonic() >= deadline:
            rec["status"] = "TIMED_OUT"
            rec["confirmation_evidence"] = f"Indeed Apply stopped at execution time limit (step {step})."
            break
        rec["steps_executed"] = step

        body_now = _read_text(page)
        if _has_captcha_gate(page, body_now):
            rec["status"] = "CAPTCHA_PAUSED"
            rec["captcha_detected"] = True
            rec["confirmation_evidence"] = "Cloudflare Turnstile / CAPTCHA appeared during Indeed Apply — stopped cleanly."
            break

        if BOARD_CONFIRM_RE.search(body_now) and not _first_visible(page, INDEED_SUBMIT_SELECTORS + INDEED_NEXT_SELECTORS)[0]:
            rec["status"] = "SUBMITTED_CONFIRMED"
            rec["submitted"] = True
            rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
            rec["confirmation_evidence"] = "Indeed Apply confirmed submitted."
            rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
            rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_indeed_submitted.png" if screenshots_dir else None)
            break

        scope, _ = _first_visible(page, ["div.ia-BasePage", "div[data-testid='ia-container']"])
        scope = scope if scope is not None else page

        unanswered = _fill_board_form_controls(scope, page, profile, ba, rec, ats_resolver=ats_resolver, scorer=scorer)
        rec["unanswered_required"] = unanswered
        if unanswered:
            rec["status"] = "NEEDS_HUMAN_INPUT"
            rec["confirmation_evidence"] = f"Indeed Apply paused — unanswered required: {', '.join(u['label'] for u in unanswered[:6])}"
            break

        sub_btn, _ = _first_visible(scope, INDEED_SUBMIT_SELECTORS)
        if sub_btn is not None:
            rec["filled_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_indeed_review.png" if screenshots_dir else None)
            if not auto_submit:
                rec["status"] = "FILLED_PENDING_SUBMIT"
                rec["confirmation_evidence"] = "Indeed Apply ready for manual Submit (--no-submit)."
                break
            sub_btn.click(timeout=3500)
            rec["auto_submitted"] = True
            time.sleep(2.0)
            post_body = _read_text(page)
            if _has_captcha_gate(page, post_body):
                rec["status"] = "CAPTCHA_PAUSED"
                rec["captcha_detected"] = True
                rec["confirmation_evidence"] = "CAPTCHA appeared after Indeed Submit — paused."
            elif BOARD_CONFIRM_RE.search(post_body):
                rec["status"] = "SUBMITTED_CONFIRMED"
                rec["submitted"] = True
                rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
                rec["confirmation_evidence"] = "Indeed Apply submitted and confirmed."
                rec["submitted_at"] = dt.datetime.now().isoformat(timespec="seconds")
                rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_indeed_submitted.png" if screenshots_dir else None)
            else:
                rec["status"] = "FILLED_PENDING_SUBMIT"
                rec["confirmation_evidence"] = "Clicked Indeed Submit; confirmation text not yet detected."
            break

        next_btn, _ = _first_visible(scope, INDEED_NEXT_SELECTORS)
        if next_btn is None:
            rec["status"] = "NO_FORM_DETECTED" if not rec["filled_fields"] else "FILLED_PENDING_SUBMIT"
            rec["confirmation_evidence"] = "No Continue or Submit button detected on Indeed page."
            break

        cur_fp = f"{len(rec['filled_fields'])}|{body_now[:400]}"
        if cur_fp == prev_fp:
            stagnant += 1
            if stagnant >= 2:
                rec["status"] = "NEEDS_HUMAN_INPUT"
                rec["confirmation_evidence"] = f"Indeed Apply stalled on step {step}."
                break
        else:
            stagnant = 0
            prev_fp = cur_fp

        next_btn.click(timeout=3000)
        time.sleep(1.2)

    return page, rec


# ---------------------------------------------------------------------------
# 4. Instahyre & Wellfound Appliers (Bonus Indian/Startup Boards from Google Jobs)
# ---------------------------------------------------------------------------

def apply_instahyre_job(
    page: Any,
    ctx: Any,
    orig_url: str,
    profile: dict[str, Any],
    *,
    idx: int = 1,
    company: str = "",
    auto_submit: bool = True,
    skip_goto: bool = False,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    **_: Any,
) -> tuple[Any, dict[str, Any]]:
    rec = _base_board_record(orig_url, "instahyre", company=company)
    if not skip_goto:
        page.goto(orig_url, wait_until="domcontentloaded", timeout=25000)
        time.sleep(2.0)

    body = _read_text(page)
    if _has_captcha_gate(page, body):
        rec["status"] = "CAPTCHA_PAUSED"
        rec["captcha_detected"] = True
        rec["confirmation_evidence"] = "Instahyre CAPTCHA detected — paused."
        return page, rec
    if _has_login_wall(page, "instahyre", body):
        rec["status"] = "LOGIN_REQUIRED"
        rec["confirmation_evidence"] = "Instahyre login required — sign in inside Chrome."
        return page, rec
    if ALREADY_APPLIED_RE.search(body):
        rec["status"] = "ALREADY_APPLIED"
        rec["confirmation_evidence"] = "Instahyre job already applied."
        return page, rec

    view_btn, _ = _first_visible(page, ["button.btn-interested", "button:has-text('View job')"])
    if view_btn is not None:
        view_btn.click(timeout=3000)
        time.sleep(1.0)

    scope, _ = _first_visible(page, ["[ng-controller='employerProfileModalCtrl']", ".application-modal-backdrop"])
    scope = scope if scope is not None else page
    apply_btn, _ = _first_visible(scope, ["button:has-text('Apply')"])
    if apply_btn is None:
        rec["status"] = "NO_FORM_DETECTED"
        rec["confirmation_evidence"] = "No Instahyre Apply button found."
        return page, rec

    if not auto_submit:
        rec["status"] = "FILLED_PENDING_SUBMIT"
        rec["confirmation_evidence"] = "Paused before Instahyre Apply (--no-submit)."
        return page, rec

    apply_btn.click(timeout=3000)
    rec["clicked_apply"] = True
    rec["auto_submitted"] = True
    time.sleep(1.5)
    if BOARD_CONFIRM_RE.search(_read_text(page)) or "application sent" in _read_text(page).lower():
        rec["status"] = "SUBMITTED_CONFIRMED"
        rec["submitted"] = True
        rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
        rec["confirmation_evidence"] = "Instahyre application sent."
        rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_instahyre_submitted.png" if screenshots_dir else None)
    else:
        rec["status"] = "FILLED_PENDING_SUBMIT"
        rec["confirmation_evidence"] = "Clicked Instahyre Apply; awaiting confirmation toast."
    return page, rec


def apply_wellfound_job(
    page: Any,
    ctx: Any,
    orig_url: str,
    profile: dict[str, Any],
    *,
    board_answers: dict[str, Any] | None = None,
    ats_handoff_fn: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
    ats_resolver: Callable[[str, dict[str, Any]], tuple[str, str] | None] | None = None,
    scorer: Callable[[str, str], int] = _wd.default_option_score,
    idx: int = 1,
    company: str = "",
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    skip_goto: bool = False,
    max_steps: int = 8,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    snapshots_dir: pathlib.Path | None = None,
    otp_timeout_s: int = 90,
    deadline: float | None = None,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
) -> tuple[Any, dict[str, Any]]:
    rec = _base_board_record(orig_url, "wellfound", company=company)
    ba = board_answers if board_answers is not None else load_board_answers()

    if not skip_goto:
        page.goto(orig_url, wait_until="domcontentloaded", timeout=25000)
        time.sleep(2.0)

    body = _read_text(page)
    if _has_captcha_gate(page, body):
        rec["status"] = "CAPTCHA_PAUSED"
        rec["captcha_detected"] = True
        rec["confirmation_evidence"] = "Wellfound CAPTCHA detected — paused."
        return page, rec
    if _has_login_wall(page, "wellfound", body):
        rec["status"] = "LOGIN_REQUIRED"
        rec["confirmation_evidence"] = "Wellfound login required — sign in inside Chrome."
        return page, rec
    if ALREADY_APPLIED_RE.search(body):
        rec["status"] = "ALREADY_APPLIED"
        rec["confirmation_evidence"] = "Wellfound job already applied."
        return page, rec

    apply_btn, _ = _first_visible(page, ["button:has-text('Easy Apply')", "button:has-text('Apply')", "a:has-text('Apply')"])
    if apply_btn is not None:
        apply_btn.click(timeout=3500)
        rec["clicked_apply"] = True
        time.sleep(1.5)

    if WELLFOUND_LIMIT_RE.search(_read_text(page)):
        rec["status"] = "RATE_LIMITED"
        rec["confirmation_evidence"] = "Wellfound active application limit reached."
        return page, rec

    # Check if Wellfound modal redirects to company website
    ext_btn, _ = _first_visible(page, WELLFOUND_EXTERNAL_SELECTORS)
    if ext_btn is not None:
        redirected, target_page, target_url = _click_and_capture_redirect(page, ctx, ext_btn, board_domain="wellfound.com")
        if redirected:
            return _handoff_external_career_site(
                target_page,
                ctx,
                orig_url,
                target_url,
                "wellfound",
                profile,
                ats_handoff_fn=ats_handoff_fn,
                idx=idx,
                company=company,
                auto_submit=auto_submit,
                use_gmail_otp=use_gmail_otp,
                max_steps=max_steps,
                screenshots_dir=screenshots_dir,
                snapshots_dir=snapshots_dir,
                otp_timeout_s=otp_timeout_s,
                deadline=deadline,
                code_fetcher=code_fetcher,
            )

    modal, _ = _first_visible(page, [".ReactModal__Content", "[role='dialog']", "[aria-modal='true']"])
    scope = modal if modal is not None else page
    unanswered = _fill_board_form_controls(scope, page, profile, ba, rec, ats_resolver=ats_resolver, scorer=scorer)
    rec["unanswered_required"] = unanswered
    if unanswered:
        rec["status"] = "NEEDS_HUMAN_INPUT"
        rec["confirmation_evidence"] = f"Wellfound paused — unanswered required: {', '.join(u['label'] for u in unanswered[:6])}"
        return page, rec

    sub_btn, _ = _first_visible(scope, WELLFOUND_SUBMIT_SELECTORS)
    if sub_btn is None:
        rec["status"] = "NO_FORM_DETECTED"
        rec["confirmation_evidence"] = "No Wellfound Send Application button found."
        return page, rec
    if not auto_submit:
        rec["status"] = "FILLED_PENDING_SUBMIT"
        rec["confirmation_evidence"] = "Paused before Wellfound Send Application (--no-submit)."
        return page, rec

    sub_btn.click(timeout=3500)
    rec["auto_submitted"] = True
    time.sleep(1.5)
    if BOARD_CONFIRM_RE.search(_read_text(page)) or "application sent" in _read_text(page).lower():
        rec["status"] = "SUBMITTED_CONFIRMED"
        rec["submitted"] = True
        rec["confirmation_url"] = str(getattr(page, "url", "") or orig_url)
        rec["confirmation_evidence"] = "Wellfound application sent."
        rec["submitted_screenshot"] = _safe_screenshot(page, screenshots_dir / f"{idx:02d}_wellfound_submitted.png" if screenshots_dir else None)
    else:
        rec["status"] = "FILLED_PENDING_SUBMIT"
        rec["confirmation_evidence"] = "Clicked Wellfound Send Application; awaiting confirmation."
    return page, rec


# ---------------------------------------------------------------------------
# Unified Dispatcher
# ---------------------------------------------------------------------------

def apply_job_board_tab(
    page: Any,
    ctx: Any,
    orig_url: str,
    profile: dict[str, Any],
    *,
    board: str | None = None,
    board_answers: dict[str, Any] | None = None,
    ats_handoff_fn: Callable[..., tuple[Any, dict[str, Any]]] | None = None,
    ats_resolver: Callable[[str, dict[str, Any]], tuple[str, str] | None] | None = None,
    scorer: Callable[[str, str], int] = _wd.default_option_score,
    idx: int = 1,
    company: str = "",
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    skip_goto: bool = False,
    max_steps: int = 14,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
    snapshots_dir: pathlib.Path | None = None,
    otp_timeout_s: int = 90,
    deadline: float | None = None,
    code_fetcher: Callable[..., dict[str, Any]] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Route a job-board URL to its dedicated applier (with external career-site handoff to `ats_autofill.py`)."""
    kind = board or detect_job_board(orig_url)
    common_kw = dict(
        board_answers=board_answers,
        ats_handoff_fn=ats_handoff_fn,
        ats_resolver=ats_resolver,
        scorer=scorer,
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
    if kind == "linkedin":
        return apply_linkedin_job(page, ctx, orig_url, profile, **common_kw)
    if kind == "naukri":
        return apply_naukri_job(page, ctx, orig_url, profile, **common_kw)
    if kind == "indeed":
        return apply_indeed_job(page, ctx, orig_url, profile, **common_kw)
    if kind == "instahyre":
        return apply_instahyre_job(page, ctx, orig_url, profile, **common_kw)
    if kind == "wellfound":
        return apply_wellfound_job(page, ctx, orig_url, profile, **common_kw)
    raise ValueError(f"Unsupported job board for URL: {orig_url}")
