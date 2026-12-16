#!/usr/bin/env python3
"""
Self-contained Playwright ATS Autofill Helper (Human-in-the-Loop — NEVER Clicks Submit).

Supports common repetitive non-sensitive fields across Greenhouse, Lever, Ashby, and Workday:
  - First Name, Last Name, Full Name, Email, Phone, Location
  - LinkedIn URL, GitHub URL, Portfolio/Website URL
  - Resume file upload (.docx / .pdf)

Safety Rules:
  - Uses an isolated browser profile (~/.sde_job_agent_chrome_profile).
  - NEVER fills legal/visa/sponsorship/CTC/salary/notice-period/EEO/criminal-history fields.
  - NEVER bypasses CAPTCHAs or login prompts.
  - NEVER clicks final Submit — leaves each filled page open for manual user review.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_URLS = ROOT / "data" / "matched" / "autofill_urls.txt"
ISOLATED_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"

# Strictly non-sensitive repetitive field selectors (never legal/visa/salary/EEO!)
FIELD_SELECTORS: list[tuple[str, list[str]]] = [
    ("first_name", ["input[name*='first_name' i]", "input[id*='first_name' i]", "input[autocomplete='given-name']", "input[data-automation-id*='legalNameSection_firstName']"]),
    ("last_name", ["input[name*='last_name' i]", "input[id*='last_name' i]", "input[autocomplete='family-name']", "input[data-automation-id*='legalNameSection_lastName']"]),
    ("full_name", ["input[name='name']", "input[name*='full_name' i]", "input[id*='full_name' i]", "input[autocomplete='name']"]),
    ("email", ["input[type='email']", "input[name*='email' i]", "input[id*='email' i]", "input[autocomplete='email']"]),
    ("phone", ["input[type='tel']", "input[name*='phone' i]", "input[id*='phone' i]", "input[autocomplete='tel']"]),
    ("linkedin_url", ["input[name*='linkedin' i]", "input[id*='linkedin' i]", "input[placeholder*='linkedin' i]"]),
    ("github_url", ["input[name*='github' i]", "input[id*='github' i]", "input[placeholder*='github' i]"]),
    ("leetcode_url", ["input[name*='website' i]", "input[name*='portfolio' i]", "input[placeholder*='portfolio' i]"]),
]


def load_candidate(profile_path: pathlib.Path) -> dict[str, Any]:
    path = profile_path if profile_path.exists() else (ROOT / "config" / "candidate_profile.example.json")
    return json.loads(path.read_text(encoding="utf-8")).get("candidate", {})


def fill_page_safe(page: Any, cand: dict[str, Any]) -> dict[str, Any]:
    filled: list[str] = []
    resume_uploaded = False

    # Detect CAPTCHA / human-verification gate — pause, never bypass
    body_text = (page.inner_text("body") or "").lower()
    captcha_detected = any(k in body_text for k in ("not a robot", "recaptcha", "hcaptcha", "verify you are human"))

    for field_key, selectors in FIELD_SELECTORS:
        val = str(cand.get(field_key) or "").strip()
        if not val:
            continue
        for sel in selectors:
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible() and loc.is_editable():
                    current = (loc.input_value() or "").strip()
                    if not current:
                        loc.fill(val, timeout=2000)
                        filled.append(field_key)
                    break
            except Exception:
                continue

    # Upload resume if a file input exists and the local resume path is valid
    resume_path = pathlib.Path(str(cand.get("resume_docx_path") or "")).expanduser()
    if resume_path.is_file():
        for sel in ("input[type='file'][name*='resume' i]", "input[type='file'][id*='resume' i]", "input[type='file']"):
            try:
                file_loc = page.locator(sel).first
                if file_loc.count() > 0:
                    file_loc.set_input_files(str(resume_path), timeout=4000)
                    resume_uploaded = True
                    break
            except Exception:
                continue

    return {
        "filled_fields": filled,
        "resume_uploaded": resume_uploaded,
        "captcha_detected": captcha_detected,
        "submitted": False,  # Always False — human review & Submit required
    }


def run_autofill(urls: list[str], profile_path: pathlib.Path, max_tabs: int = 5) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "[ats_autofill] Playwright is not installed in this Python environment.\n"
            "  Install on your machine with:\n"
            "    pip install playwright && playwright install chromium"
        )
        return 1

    cand = load_candidate(profile_path)
    targets = [u.strip() for u in urls if u.strip().startswith(("http://", "https://"))][:max_tabs]
    if not targets:
        print("[ats_autofill] No URLs provided.")
        return 0

    ISOLATED_PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_PROFILE),
                channel="chrome",
                headless=False,
                viewport={"width": 1400, "height": 900},
            )
        except Exception:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_PROFILE),
                headless=False,
                viewport={"width": 1400, "height": 900},
            )

        for idx, url in enumerate(targets, 1):
            page = ctx.pages[0] if idx == 1 and ctx.pages else ctx.new_page()
            print(f"[ats_autofill] ({idx}/{len(targets)}) Opening {url}")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=20000)
                time.sleep(2.0)
                report = fill_page_safe(page, cand)
                print(
                    f"[ats_autofill]   Filled={report['filled_fields']} | "
                    f"ResumeUploaded={report['resume_uploaded']} | "
                    f"Captcha={report['captcha_detected']} | Submitted=False (manual review)"
                )
            except Exception as exc:
                print(f"[ats_autofill]   WARN could not autofill {url}: {exc}")

        print("\n[ats_autofill] All non-sensitive fields prepared. Review sensitive questions (visa, CTC, notice, dates) and click Submit manually.")
        if sys.stdin.isatty():
            input("Press ENTER after you finish reviewing/submitting in Chrome to close the browser...")
        ctx.close()
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Safe human-in-the-loop Playwright ATS autofill (never clicks Submit).")
    parser.add_argument("--urls-file", type=pathlib.Path, default=DEFAULT_URLS)
    parser.add_argument("--url", action="append", default=[], help="Specific direct ATS URL(s) to autofill.")
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--max-tabs", type=int, default=5)
    args = parser.parse_args()

    urls = list(args.url)
    if not urls and args.urls_file.exists():
        urls = [line.strip() for line in args.urls_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    raise SystemExit(run_autofill(urls, args.profile, max_tabs=args.max_tabs))


if __name__ == "__main__":
    main()
