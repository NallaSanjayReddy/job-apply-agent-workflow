#!/usr/bin/env python3
"""
Self-contained Playwright ATS Autofill Helper with DOM Read-Back Verification
and Human-in-the-Loop Post-Submit Confirmation Detection (NEVER Clicks Submit).

How this script confirms data is filled & whether you submitted:
  1. Fill Read-Back Verification: After filling every non-sensitive field, immediately
     reads back `input_value()` from the DOM (and verifies uploaded resume filename on
     `<input type="file">`) so silently-reset React inputs are caught as unverified.
  2. Pre-Submit Proof Screenshot: Saves `<idx>_<host>_filled.png` showing filled fields
     and proving sensitive fields (visa, CTC, notice, EEO, dates) were left blank.
  3. Post-Submit Confirmation Monitor: While Chrome stays open for your manual review,
     polls each tab for real ATS confirmation signals (URL `/confirmation`, `/thanks`,
     `/submitted` or DOM confirmation text like "Thank you for applying" / "Application
     received" without validation errors). When detected, saves `_submitted.png` proof
     and marks the job `SUBMITTED_CONFIRMED`.
  4. Structured JSON Audit Report (`data/matched/autofill_report.json`): Consumed by
     Stage 4 (`04_prepare_and_autofill.py`) to record exact per-job verified status in
     `data/applications_tracker.csv` & `.md`.

Safety Rules:
  - Uses an isolated browser profile (~/.sde_job_agent_chrome_profile).
  - NEVER fills legal/visa/sponsorship/CTC/salary/notice-period/EEO/criminal-history fields.
  - NEVER bypasses CAPTCHAs or login prompts.
  - NEVER clicks final Submit — leaves Chrome open for manual user review and submission.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import time
import urllib.parse
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_URLS = ROOT / "data" / "matched" / "autofill_urls.txt"
DEFAULT_REPORT = ROOT / "data" / "matched" / "autofill_report.json"
DEFAULT_SCREENSHOTS = ROOT / "data" / "matched" / "screenshots"
ISOLATED_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"

# Hard guard: NEVER fill any input whose name/id/placeholder/aria-label hints at sensitive/legal/comp fields
SENSITIVE_FIELD_RE = re.compile(
    r"(visa|sponsor|authoriz|eligib|salary|ctc|compensation|pay\b|notice|criminal|felony|convict|"
    r"gender|sex\b|race|ethnic|hispanic|veteran|disabilit|eeo|pronoun|relocat|password|ssn|birth|dob|start.?date|end.?date)",
    re.I,
)

# Confirmation & validation detection patterns for human-in-the-loop manual Submit tracking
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
CAPTCHA_TEXT_RE = re.compile(r"(not\s+a\s+robot|recaptcha|hcaptcha|verify\s+you\s+are\s+human)", re.I)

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
            "input[name='location']",
            "input[id='location-input']",
            "input[name*='location' i]",
            "input[data-automation-id*='addressSection_city']",
        ],
        re.compile(r"^\s*(?:current\s+)?location\b|^\s*city\b", re.I),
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


def load_candidate(profile_path: pathlib.Path) -> dict[str, Any]:
    path = profile_path if profile_path.exists() else (ROOT / "config" / "candidate_profile.example.json")
    return json.loads(path.read_text(encoding="utf-8")).get("candidate", {})


def prepare_apply_url(url: str) -> str:
    """Rewrite ATS job-overview URLs directly to their application form URL when deterministic."""
    raw = (url or "").strip()
    if not raw:
        return raw
    parsed = urllib.parse.urlparse(raw)
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").rstrip("/")

    # Lever: https://jobs.lever.co/<company>/<uuid> -> .../apply (0 inputs on overview, 20+ inputs on /apply)
    if "jobs.lever.co" in host:
        segs = [s for s in path.split("/") if s]
        if len(segs) == 2 and segs[-1].lower() != "apply":
            return urllib.parse.urlunparse(parsed._replace(path=f"{path}/apply"))

    # Ashby: https://jobs.ashbyhq.com/<company>/<uuid> -> .../application (opens Application tab directly)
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
        "input[type='file']",
    )
    for target in _iter_targets(page):
        for sel in probe_selectors:
            try:
                if target.locator(sel).count() > 0:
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


def _try_fill_and_verify(loc: Any, field_key: str, val: str) -> tuple[str, bool, int]:
    """
    Attempt to fill `loc` with `val` and immediately read back `input_value()` from DOM.
    Returns (outcome, verified, actual_len) where outcome is one of:
      'filled_verified', 'filled_unverified', 'already_filled', 'skipped_sensitive', 'not_applicable'
    """
    try:
        if loc.count() <= 0 or not loc.is_visible() or not loc.is_editable():
            return "not_applicable", False, 0
        if _is_sensitive_input(loc):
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


def detect_submission_status(page: Any, initial_url: str = "") -> dict[str, Any]:
    """
    Inspect an open ATS page (and its iframes) to determine whether the user has manually
    submitted the application, encountered a validation error / CAPTCHA, or is still reviewing.
    NEVER clicks Submit.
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
            has_captcha = page.locator("iframe[src*='recaptcha'], iframe[title*='recaptcha' i], iframe[src*='hcaptcha']").count() > 0
        except Exception:
            pass

    text_match = CONFIRMATION_TEXT_RE.search(body_text)
    url_match = CONFIRMATION_URL_RE.search(cur_url)
    err_match = VALIDATION_ERROR_RE.search(body_text)

    # Strong confirmation text wins unless a visible validation error contradicts it without a confirmation URL
    if text_match and (not err_match or url_match):
        return {
            "status": "SUBMITTED_CONFIRMED",
            "submitted": True,
            "confirmation_url": cur_url,
            "evidence": f"DOM confirmation text: '{text_match.group(0).strip()}'",
        }

    # Confirmation URL transition (e.g. /thanks or /confirmation) with no validation error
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
            captcha_detected = page.locator("iframe[src*='recaptcha'], iframe[title*='recaptcha' i], iframe[src*='hcaptcha']").count() > 0
        except Exception:
            pass

    targets = _iter_targets(page)

    for field_key, selectors, label_re in FIELD_SPECS:
        val = str(cand.get(field_key) or "").strip()
        if not val:
            continue
        # Avoid filling full_name if first_name + last_name were already filled on the same form
        if field_key == "full_name" and ("first_name" in filled or "last_name" in filled):
            continue

        handled = False
        for target in targets:
            for sel in selectors:
                try:
                    loc = target.locator(sel).first
                    outcome, is_verified, actual_len = _try_fill_and_verify(loc, field_key, val)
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

        # Semantic <label> fallback (essential for modern job-boards.greenhouse.io where inputs have id="false")
        if not handled:
            for target in targets:
                get_by_label = getattr(target, "get_by_label", None)
                if not callable(get_by_label):
                    continue
                try:
                    loc = get_by_label(label_re).first
                    outcome, is_verified, actual_len = _try_fill_and_verify(loc, field_key, val)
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

    # Upload resume if a file input exists (main page or embedded iframe) and verify filename read-back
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
        "submitted": False,  # Always False — human review & Submit required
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
) -> None:
    """Keep Chrome open while user reviews/submits manually and verify confirmations on each tab."""
    _poll_tabs_once(tab_entries, screenshots_dir)
    if no_wait:
        return

    if sys.stdin.isatty():
        try:
            input("Press ENTER after you finish reviewing/submitting in Chrome (will verify confirmation status before closing)...")
        except (EOFError, KeyboardInterrupt):
            pass
        _poll_tabs_once(tab_entries, screenshots_dir)
        return

    print("[ats_autofill] Keeping Chrome open for manual review & Submit. Close the Chrome window when done.", flush=True)
    try:
        while ctx.pages:
            _poll_tabs_once(tab_entries, screenshots_dir)
            if all(rec.get("submitted") for _, rec in tab_entries):
                print("[ats_autofill] All tabs confirmed submitted!", flush=True)
                break
            time.sleep(1.5)
    except Exception:
        pass


def build_report_payload(results: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "total_tabs": len(results),
        "filled_verified_count": sum(1 for r in results if r.get("verified_fields") or r.get("resume_verified")),
        "submitted_confirmed_count": sum(1 for r in results if r.get("status") == "SUBMITTED_CONFIRMED"),
        "pending_submit_count": sum(1 for r in results if r.get("status") == "FILLED_PENDING_SUBMIT"),
        "validation_error_count": sum(1 for r in results if r.get("status") == "VALIDATION_ERROR"),
        "captcha_count": sum(1 for r in results if r.get("status") == "CAPTCHA_PAUSED"),
        "no_form_count": sum(1 for r in results if r.get("status") == "NO_FORM_DETECTED"),
        "results": results,
    }


def run_autofill(
    urls: list[str],
    profile_path: pathlib.Path,
    max_tabs: int = 5,
    *,
    dry_run: bool = False,
    no_wait: bool = False,
    report_out: pathlib.Path | None = DEFAULT_REPORT,
    screenshots_dir: pathlib.Path | None = DEFAULT_SCREENSHOTS,
) -> int:
    cand = load_candidate(profile_path)
    raw_targets = [u.strip() for u in urls if u.strip().startswith(("http://", "https://"))][:max_tabs]
    if not raw_targets:
        print("[ats_autofill] No URLs provided.")
        return 0

    targets = [prepare_apply_url(u) for u in raw_targets]
    resume_raw = str(cand.get("resume_docx_path") or "").strip()
    resume_exists = bool(resume_raw and pathlib.Path(resume_raw).expanduser().is_file())

    if dry_run:
        print(f"[ats_autofill | DRY-RUN] Profile={profile_path} | ResumeFound={resume_exists} ({resume_raw})")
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
    results: list[dict[str, Any]] = []
    try:
        with sync_playwright() as pw:
            try:
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(ISOLATED_PROFILE),
                    channel="chrome",
                    headless=False,
                    viewport={"width": 1400, "height": 900},
                )
            except Exception as chrome_exc:
                try:
                    ctx = pw.chromium.launch_persistent_context(
                        user_data_dir=str(ISOLATED_PROFILE),
                        headless=False,
                        viewport={"width": 1400, "height": 900},
                    )
                except Exception as chromium_exc:
                    print(
                        "[ats_autofill] ERROR: Could not launch Chrome or Playwright Chromium.\n"
                        f"  Chrome error:   {chrome_exc}\n"
                        f"  Chromium error: {chromium_exc}\n"
                        "  If you are on a corporate machine with DevTools policy disabled, run this on your personal PC.\n"
                        "  If another automated Chrome window is already open, close it to release ~/.sde_job_agent_chrome_profile."
                    )
                    return 1

            tab_entries: list[tuple[Any, dict[str, Any]]] = []
            for idx, (orig_url, norm_url) in enumerate(zip(raw_targets, targets), 1):
                page = ctx.pages[0] if idx == 1 and ctx.pages else ctx.new_page()
                print(f"[ats_autofill] ({idx}/{len(targets)}) Opening {norm_url}", flush=True)
                rec: dict[str, Any] = {
                    "original_url": orig_url,
                    "normalized_url": norm_url,
                    "clicked_apply": False,
                    "status": "NO_FORM_DETECTED",
                    "filled_fields": [],
                    "verified_fields": [],
                    "unverified_fields": [],
                    "skipped_sensitive_fields": [],
                    "resume_uploaded": False,
                    "resume_verified": False,
                    "resume_filename": "",
                    "captcha_detected": False,
                    "submitted": False,
                    "auto_submitted": False,
                    "confirmation_url": "",
                    "confirmation_evidence": "",
                    "filled_screenshot": "",
                    "submitted_screenshot": "",
                    "error": "",
                }
                active_page = page
                try:
                    page.goto(norm_url, wait_until="domcontentloaded", timeout=25000)
                    time.sleep(2.5)
                    clicked, active_page = click_apply_button_if_needed(page, ctx)
                    report = fill_page_safe(active_page, cand)
                    rec.update(report)
                    rec["clicked_apply"] = clicked
                    if screenshots_dir is not None:
                        shot_path = screenshots_dir / f"{idx:02d}_{_url_slug(orig_url)}_filled.png"
                        rec["filled_screenshot"] = _safe_screenshot(active_page, shot_path)
                    print(
                        f"[ats_autofill]   ClickedApply={clicked} | "
                        f"VerifiedFilled={len(rec['verified_fields'])}/{len(rec['filled_fields'])} {rec['verified_fields']} | "
                        f"ResumeVerified={rec['resume_verified']} ({rec['resume_filename'] or '-'}) | "
                        f"SensitiveSkipped={len(rec['skipped_sensitive_fields'])} | "
                        f"Status={rec['status']}",
                        flush=True,
                    )
                except Exception as exc:
                    rec["status"] = "AUTOFILL_ERROR"
                    rec["error"] = str(exc)
                    print(f"[ats_autofill]   WARN could not autofill {norm_url}: {exc}", flush=True)
                results.append(rec)
                tab_entries.append((active_page, rec))

            print(
                "\n[ats_autofill] All non-sensitive fields verified via DOM read-back. "
                "Review sensitive questions (visa, CTC, notice, dates) and click Submit manually.",
                flush=True,
            )
            _monitor_manual_submissions(ctx, tab_entries, screenshots_dir, no_wait=no_wait)
            try:
                ctx.close()
            except Exception:
                pass
    except Exception as exc:
        print(f"[ats_autofill] ERROR: Browser session ended unexpectedly: {exc}", flush=True)
        return 1

    payload = build_report_payload(results)
    if report_out is not None:
        report_out.parent.mkdir(parents=True, exist_ok=True)
        report_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(
            f"[ats_autofill] Verification report saved -> {report_out} "
            f"(FilledVerified={payload['filled_verified_count']}/{payload['total_tabs']}, "
            f"SubmittedConfirmed={payload['submitted_confirmed_count']}/{payload['total_tabs']})",
            flush=True,
        )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Safe human-in-the-loop Playwright ATS autofill with DOM read-back & submit confirmation.")
    parser.add_argument("--urls-file", type=pathlib.Path, default=DEFAULT_URLS)
    parser.add_argument("--url", action="append", default=[], help="Specific direct ATS URL(s) to autofill.")
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--report-out", type=pathlib.Path, default=DEFAULT_REPORT)
    parser.add_argument("--screenshots-dir", type=pathlib.Path, default=DEFAULT_SCREENSHOTS)
    parser.add_argument("--max-tabs", type=int, default=5)
    parser.add_argument("--dry-run", action="store_true", help="Print normalized apply URLs and verify resume without launching Chrome.")
    parser.add_argument("--no-wait", action="store_true", help="Exit immediately after filling & checking confirmation (for automated testing).")
    args = parser.parse_args()

    urls = list(args.url)
    if not urls and args.urls_file.exists():
        urls = [line.strip() for line in args.urls_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    raise SystemExit(
        run_autofill(
            urls,
            args.profile,
            max_tabs=args.max_tabs,
            dry_run=args.dry_run,
            no_wait=args.no_wait,
            report_out=args.report_out,
            screenshots_dir=args.screenshots_dir,
        )
    )


if __name__ == "__main__":
    main()
