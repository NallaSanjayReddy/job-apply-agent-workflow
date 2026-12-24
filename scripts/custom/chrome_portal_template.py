#!/usr/bin/env python3
"""
Reusable Direct Chrome Interaction Template (`scripts/custom/chrome_portal_template.py`).

Agents can clone or scaffold from this template (via `scripts/run_custom_task.py --scaffold`)
to build project-local interactive Playwright scripts for any custom career portal, SPA,
Naukri flow, or miscellaneous browser task while preserving all project safety guardrails.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = ROOT / "scripts"
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"
DEFAULT_OUT = ROOT / "data" / "custom" / "chrome_task_output.json"
DEFAULT_SHOTS = ROOT / "data" / "custom" / "screenshots"


def _load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS_DIR / filename))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_chrome_task(
    url: str,
    *,
    profile_path: pathlib.Path = DEFAULT_PROFILE,
    autofill: bool = True,
    auto_submit: bool = True,
    out_json: pathlib.Path = DEFAULT_OUT,
    screenshots_dir: pathlib.Path = DEFAULT_SHOTS,
    no_wait: bool = False,
) -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed. Run `python scripts/setup.py --install-browser` "
            "(or `pip install playwright && playwright install chromium`)."
        ) from exc

    af = _load_script("ats_autofill_mod", "ats_autofill.py")
    profile = af.load_profile(profile_path)
    target_url = af.prepare_apply_url(url)
    ISOLATED_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)

    result: dict[str, Any] = {
        "url": url,
        "normalized_url": target_url,
        "status": "OPENED",
        "submitted": False,
        "auto_submitted": False,
    }

    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_CHROME_PROFILE),
                channel="chrome",
                headless=False,
                viewport={"width": 1400, "height": 900},
            )
        except Exception:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_CHROME_PROFILE),
                headless=False,
                viewport={"width": 1400, "height": 900},
            )

        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        if autofill or auto_submit:
            active_page, rep = af.process_application_tab(
                page,
                ctx,
                url,
                target_url,
                profile,
                idx=1,
                auto_submit=auto_submit,
                use_gmail_otp=True,
                screenshots_dir=screenshots_dir,
                snapshots_dir=ROOT / "data" / "custom" / "dom_snapshots",
            )
            result.update(rep)
            af._monitor_manual_submissions(ctx, [(active_page, result)], screenshots_dir, no_wait=no_wait)
        else:
            page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            time.sleep(2.0)
            result["title"] = page.title()
            result["final_url"] = page.url
            result["screenshot"] = af._safe_screenshot(page, screenshots_dir / "custom_page.png")
            if not no_wait and sys.stdin.isatty():
                input("Review the page in Chrome, then press ENTER to close...")

        try:
            ctx.close()
        except Exception:
            pass

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Project-local interactive Chrome task with DevTools inspection & Gmail OTP.")
    parser.add_argument("--url", required=True, help="Target career portal or web page URL.")
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--autofill", action="store_true", default=True, help="Default ON: fill verified profile/screening fields via DOM read-back.")
    parser.add_argument("--auto-submit", action="store_true", default=True, help="Default ON: DevTools inspection + Gmail OTP + verified auto-submit.")
    parser.add_argument("--no-auto-submit", action="store_true", help="Optional: fill fields and pause before Submit.")
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUT)
    parser.add_argument("--no-wait", action="store_true")
    args = parser.parse_args()

    res = run_chrome_task(
        args.url,
        profile_path=args.profile,
        autofill=args.autofill,
        auto_submit=not args.no_auto_submit,
        out_json=args.output,
        no_wait=args.no_wait,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
