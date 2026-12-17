#!/usr/bin/env python3
"""
Self-contained Playwright ATS Autofill Helper (Human-in-the-Loop — NEVER Clicks Submit).

Supports common repetitive non-sensitive fields across Greenhouse (boards + job-boards +
embedded ?gh_jid= iframes), Lever, Ashby, Workday, SmartRecruiters, Workable, BambooHR,
Recruitee, and Rippling:
  - First Name, Last Name, Full Name, Email, Phone, Location, Current Company
  - LinkedIn URL, GitHub URL, Portfolio/Website URL
  - Resume file upload (.docx / .pdf)

Safety Rules:
  - Uses an isolated browser profile (~/.sde_job_agent_chrome_profile).
  - NEVER fills legal/visa/sponsorship/CTC/salary/notice-period/EEO/criminal-history fields.
  - NEVER bypasses CAPTCHAs or login prompts.
  - NEVER clicks final Submit — leaves Chrome open for manual user review and submission.
"""

from __future__ import annotations

import argparse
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
ISOLATED_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"

# Hard guard: NEVER fill any input whose name/id/placeholder/aria-label hints at sensitive/legal/comp fields
SENSITIVE_FIELD_RE = re.compile(
    r"(visa|sponsor|authoriz|eligib|salary|ctc|compensation|pay\b|notice|criminal|felony|convict|"
    r"gender|sex\b|race|ethnic|hispanic|veteran|disabilit|eeo|pronoun|relocat|password|ssn|birth|dob|start.?date|end.?date)",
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


def click_apply_button_if_needed(page: Any) -> bool:
    """If the page landed on a JD overview without form inputs yet, click the non-submit 'Apply' trigger."""
    if _has_application_inputs(page):
        return False
    for target in _iter_targets(page):
        for sel in APPLY_BUTTON_SELECTORS:
            try:
                btn = target.locator(sel).first
                if btn.count() > 0 and btn.is_visible():
                    btn.click(timeout=3000)
                    time.sleep(2.0)
                    return True
            except Exception:
                continue
    return False


def _try_fill_locator(loc: Any, val: str) -> bool:
    try:
        if loc.count() <= 0 or not loc.is_visible() or not loc.is_editable():
            return False
        if _is_sensitive_input(loc):
            return False
        current = (loc.input_value() or "").strip()
        if current:
            return False
        loc.fill(val, timeout=2000)
        return True
    except Exception:
        return False


def fill_page_safe(page: Any, cand: dict[str, Any]) -> dict[str, Any]:
    filled: list[str] = []
    resume_uploaded = False

    # Detect CAPTCHA / human-verification / sign-in gate — pause, never bypass
    try:
        body_text = (page.inner_text("body") or "").lower()
    except Exception:
        body_text = ""
    captcha_detected = any(k in body_text for k in ("not a robot", "recaptcha", "hcaptcha", "verify you are human"))

    targets = _iter_targets(page)

    for field_key, selectors, label_re in FIELD_SPECS:
        val = str(cand.get(field_key) or "").strip()
        if not val:
            continue
        # Avoid filling full_name if first_name + last_name were already filled on the same form
        if field_key == "full_name" and ("first_name" in filled or "last_name" in filled):
            continue

        did_fill = False
        for target in targets:
            for sel in selectors:
                try:
                    loc = target.locator(sel).first
                    if _try_fill_locator(loc, val):
                        filled.append(field_key)
                        did_fill = True
                        break
                except Exception:
                    continue
            if did_fill:
                break

        # Semantic <label> fallback (essential for modern job-boards.greenhouse.io where inputs have id="false")
        if not did_fill:
            for target in targets:
                get_by_label = getattr(target, "get_by_label", None)
                if not callable(get_by_label):
                    continue
                try:
                    loc = get_by_label(label_re).first
                    if _try_fill_locator(loc, val):
                        filled.append(field_key)
                        did_fill = True
                        break
                except Exception:
                    continue

    # Upload resume if a file input exists (main page or embedded iframe) and local resume file exists
    resume_raw = str(cand.get("resume_docx_path") or "").strip()
    resume_path = pathlib.Path(resume_raw).expanduser() if resume_raw else None
    if resume_path and resume_path.is_file():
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
                        break
                except Exception:
                    continue
            if resume_uploaded:
                break

    return {
        "filled_fields": filled,
        "resume_uploaded": resume_uploaded,
        "captcha_detected": captcha_detected,
        "submitted": False,  # Always False — human review & Submit required
    }


def _wait_for_manual_review(ctx: Any, no_wait: bool = False) -> None:
    if no_wait:
        return
    if sys.stdin.isatty():
        try:
            input("Press ENTER after you finish reviewing/submitting in Chrome to close the browser...")
            return
        except (EOFError, KeyboardInterrupt):
            return
    # Non-interactive shell: keep Chrome alive until user manually closes all tabs/window
    print("[ats_autofill] Keeping Chrome open for manual review & Submit. Close the Chrome window when done.")
    try:
        while ctx.pages:
            time.sleep(1.0)
    except Exception:
        pass


def run_autofill(
    urls: list[str],
    profile_path: pathlib.Path,
    max_tabs: int = 5,
    *,
    dry_run: bool = False,
    no_wait: bool = False,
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

            for idx, url in enumerate(targets, 1):
                page = ctx.pages[0] if idx == 1 and ctx.pages else ctx.new_page()
                print(f"[ats_autofill] ({idx}/{len(targets)}) Opening {url}", flush=True)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    time.sleep(2.5)
                    clicked = click_apply_button_if_needed(page)
                    report = fill_page_safe(page, cand)
                    print(
                        f"[ats_autofill]   ClickedApply={clicked} | Filled={report['filled_fields']} | "
                        f"ResumeUploaded={report['resume_uploaded']} | "
                        f"Captcha={report['captcha_detected']} | Submitted=False (manual review)",
                        flush=True,
                    )
                except Exception as exc:
                    print(f"[ats_autofill]   WARN could not autofill {url}: {exc}", flush=True)

            print(
                "\n[ats_autofill] All non-sensitive fields prepared. "
                "Review sensitive questions (visa, CTC, notice, dates) and click Submit manually.",
                flush=True,
            )
            _wait_for_manual_review(ctx, no_wait=no_wait)
            try:
                ctx.close()
            except Exception:
                pass
    except Exception as exc:
        print(f"[ats_autofill] ERROR: Browser session ended unexpectedly: {exc}", flush=True)
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Safe human-in-the-loop Playwright ATS autofill (never clicks Submit).")
    parser.add_argument("--urls-file", type=pathlib.Path, default=DEFAULT_URLS)
    parser.add_argument("--url", action="append", default=[], help="Specific direct ATS URL(s) to autofill.")
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--max-tabs", type=int, default=5)
    parser.add_argument("--dry-run", action="store_true", help="Print normalized apply URLs and verify resume without launching Chrome.")
    parser.add_argument("--no-wait", action="store_true", help="Exit immediately after filling (for automated testing only).")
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
        )
    )


if __name__ == "__main__":
    main()
