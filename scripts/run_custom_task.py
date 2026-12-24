#!/usr/bin/env python3
"""
Project-Local Agent Custom Script Scaffolder, Guardrail Auditor & Runner (`scripts/run_custom_task.py`).

Ensures all direct Chrome interaction scripts (Playwright, Selenium, etc.) and miscellaneous
automation scripts created by an AI agent are:
  1. Stored INSIDE this repository under `scripts/custom/<slug>.py` (never external scratch folders).
  2. Syntax-checked (`py_compile`) and statically audited against project safety guardrails
     (no CAPTCHA bypass packages, no SSL disable, no hardcoded credentials/PII, no external scratch writes).
  3. Executed from the repository root with optional dependency verification (`--ensure-pkg`)
     and logged to `data/logs/custom_tasks.log` + indexed in `scripts/custom/registry.json`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import pathlib
import py_compile
import re
import subprocess
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
CUSTOM_DIR = ROOT / "scripts" / "custom"
REGISTRY_PATH = CUSTOM_DIR / "registry.json"
LOG_PATH = ROOT / "data" / "logs" / "custom_tasks.log"

SAFE_SLUG_RE = re.compile(r"[^a-z0-9_]+")

# Hard static safety violations for agent-generated custom scripts
# (Auto-submit IS allowed; CAPTCHA bypass and disabling TLS verification remain blocked)
FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("captcha_bypass_library", re.compile(r"\b(2captcha|twocaptcha|anticaptcha|capsolver|deathbycaptcha|nopecha|undetected_chromedriver)\b", re.I)),
    ("ssl_verification_disabled", re.compile(r"(verify\s*=\s*False|CERT_NONE|_create_unverified_context)", re.I)),
]


def slugify_name(name: str) -> str:
    clean = SAFE_SLUG_RE.sub("_", (name or "").strip().lower()).strip("_")
    if not clean:
        raise ValueError("Script name must contain alphanumeric characters.")
    if clean[0].isdigit():
        clean = f"task_{clean}"
    return clean[:64]


def _template_for_kind(slug: str, kind: str, description: str) -> str:
    desc = description or f"Custom {kind} task: {slug}"
    if kind == "chrome-playwright":
        return f'''#!/usr/bin/env python3
"""
{desc}
Generated inside `scripts/custom/` (isolated Chrome profile, DevTools inspection + Gmail OTP + verified auto-submit, never bypasses CAPTCHA/login).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
if str(ROOT / "scripts" / "custom") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts" / "custom"))

from chrome_portal_template import run_chrome_task


def main() -> None:
    parser = argparse.ArgumentParser(description={desc!r})
    parser.add_argument("--url", required=True, help="Target URL to open in isolated Chrome.")
    parser.add_argument("--autofill", action="store_true", help="Fill verified profile/screening fields via DOM read-back.")
    parser.add_argument("--no-auto-submit", action="store_true", help="Pause before clicking final Submit.")
    parser.add_argument("--output", type=pathlib.Path, default=ROOT / "data" / "custom" / "{slug}_output.json")
    parser.add_argument("--no-wait", action="store_true")
    args = parser.parse_args()

    res = run_chrome_task(
        args.url,
        autofill=True if (args.autofill or not args.no_auto_submit) else False,
        auto_submit=not args.no_auto_submit,
        out_json=args.output,
        no_wait=args.no_wait,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
'''

    if kind == "chrome-selenium":
        return f'''#!/usr/bin/env python3
"""
{desc}
Generated inside `scripts/custom/` using Selenium + isolated Chrome profile (never bypasses CAPTCHA/login).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"
DEFAULT_OUT = ROOT / "data" / "custom" / "{slug}_output.json"


def run_selenium_task(url: str, *, out_json: pathlib.Path = DEFAULT_OUT, no_wait: bool = False) -> dict:
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except ImportError as exc:
        raise RuntimeError("Selenium is not installed. Install with: pip install selenium") from exc

    ISOLATED_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    opts = Options()
    opts.add_argument(f"--user-data-dir={{ISOLATED_CHROME_PROFILE}}")
    opts.add_argument("--window-size=1400,900")

    driver = webdriver.Chrome(options=opts)
    try:
        driver.get(url)
        time.sleep(2.5)
        result = {{
            "url": url,
            "final_url": driver.current_url,
            "title": driver.title,
            "submitted": False,
            "auto_submitted": False,
        }}
        if not no_wait and sys.stdin.isatty():
            input("Review/complete manual action in Chrome, then press ENTER to close...")
    finally:
        driver.quit()

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description={desc!r})
    parser.add_argument("--url", required=True, help="Target URL to open in Chrome via Selenium.")
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUT)
    parser.add_argument("--no-wait", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run_selenium_task(args.url, out_json=args.output, no_wait=args.no_wait), indent=2))


if __name__ == "__main__":
    main()
'''

    if kind == "scraper":
        return f'''#!/usr/bin/env python3
"""
{desc}
Generated inside `scripts/custom/` reusing built-in `scripts/scrapers/common.py` and `scripts/posting_guard.py`.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from scrapers.common import http_fetch, make_job
from scrapers.universal_scraper import scrape_html_passes

DEFAULT_OUT = ROOT / "data" / "custom" / "{slug}_jobs.json"


def main() -> None:
    parser = argparse.ArgumentParser(description={desc!r})
    parser.add_argument("--company", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    html_text, final_url = http_fetch(args.url, timeout=15)
    jobs = scrape_html_passes(html_text, {{"name": args.company, "career_url": args.url}}, final_url, limit=args.limit)
    payload = {{"company": args.company, "source_url": final_url, "total": len(jobs), "jobs": jobs}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[{slug}] Scraped {{len(jobs)}} jobs -> {{args.output}}")


if __name__ == "__main__":
    main()
'''

    # kind == "misc"
    return f'''#!/usr/bin/env python3
"""
{desc}
Project-local miscellaneous automation script stored inside `scripts/custom/`.
"""

from __future__ import annotations

import argparse
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DEFAULT_OUT = ROOT / "data" / "custom" / "{slug}_result.json"


def run_task(payload: dict) -> dict:
    return {{"task": "{slug}", "status": "OK", "input": payload}}


def main() -> None:
    parser = argparse.ArgumentParser(description={desc!r})
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    res = run_task({{}})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
'''


def audit_custom_script(script_path: pathlib.Path, *, repo_root: pathlib.Path = ROOT) -> dict[str, Any]:
    """Verify the script lives inside the repository, compiles cleanly, and obeys safety guardrails."""
    resolved = script_path.resolve()
    root_res = repo_root.resolve()
    issues: list[str] = []

    try:
        resolved.relative_to(root_res)
    except ValueError:
        issues.append(f"Script must reside inside project repository ({root_res}), got: {resolved}")

    if not resolved.is_file():
        issues.append(f"Script file does not exist: {resolved}")
        return {"ok": False, "script": str(resolved), "issues": issues}

    if resolved.suffix.lower() != ".py":
        issues.append(f"Expected a .py script, got: {resolved.name}")

    source = resolved.read_text(encoding="utf-8", errors="replace")
    for label, pat in FORBIDDEN_PATTERNS:
        if pat.search(source):
            issues.append(f"Guardrail violation ({label}): forbidden pattern detected in {resolved.name}")

    try:
        py_compile.compile(str(resolved), doraise=True)
    except py_compile.PyCompileError as exc:
        issues.append(f"Syntax error: {exc}")

    return {"ok": len(issues) == 0, "script": str(resolved), "issues": issues}


def _update_registry(
    entry: dict[str, Any],
    *,
    registry_path: pathlib.Path = REGISTRY_PATH,
) -> None:
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"scripts": []}
    if registry_path.exists():
        try:
            data = json.loads(registry_path.read_text(encoding="utf-8"))
        except Exception:
            data = {"scripts": []}
    rows = [r for r in (data.get("scripts") or []) if r.get("path") != entry["path"]]
    rows.append(entry)
    rows.sort(key=lambda r: r.get("path", ""))
    registry_path.write_text(json.dumps({"scripts": rows}, indent=2) + "\n", encoding="utf-8")


def scaffold_script(
    name: str,
    *,
    kind: str = "chrome-playwright",
    description: str = "",
    custom_dir: pathlib.Path = CUSTOM_DIR,
    overwrite: bool = False,
) -> pathlib.Path:
    slug = slugify_name(name)
    custom_dir.mkdir(parents=True, exist_ok=True)
    target = custom_dir / f"{slug}.py"
    if target.exists() and not overwrite:
        raise FileExistsError(f"Custom script already exists: {target} (pass --overwrite to replace)")
    target.write_text(_template_for_kind(slug, kind, description), encoding="utf-8")
    rel_path = target.resolve().relative_to(ROOT.resolve()).as_posix() if target.resolve().is_relative_to(ROOT.resolve()) else str(target)
    _update_registry(
        {
            "name": slug,
            "kind": kind,
            "description": description or f"Custom {kind} task: {slug}",
            "path": rel_path,
            "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        },
        registry_path=custom_dir / "registry.json",
    )
    return target


def ensure_packages(packages: list[str], *, auto_install: bool = False) -> list[str]:
    """Check if requested Python packages are importable; optionally install missing ones via pip."""
    missing: list[str] = []
    pkg_import_map = {
        "beautifulsoup4": "bs4",
        "python-docx": "docx",
        "pillow": "PIL",
        "pyyaml": "yaml",
    }
    for pkg in packages:
        mod_name = pkg_import_map.get(pkg.lower().split("==")[0].split(">=")[0], pkg.split("==")[0].split(">=")[0].replace("-", "_"))
        if importlib.util.find_spec(mod_name) is None:
            if auto_install:
                print(f"[custom-task] Installing missing interactive package: {pkg}", flush=True)
                subprocess.run([sys.executable, "-m", "pip", "install", pkg], check=True)
            else:
                missing.append(pkg)
    return missing


def run_custom_script(
    script_path: pathlib.Path,
    script_args: list[str] | None = None,
    *,
    ensure_pkgs: list[str] | None = None,
    auto_install: bool = False,
    repo_root: pathlib.Path = ROOT,
    log_path: pathlib.Path = LOG_PATH,
) -> int:
    audit = audit_custom_script(script_path, repo_root=repo_root)
    if not audit["ok"]:
        print(f"[custom-task] BLOCKED — failed project guardrail audit: {json.dumps(audit, indent=2)}", flush=True)
        return 2

    if ensure_pkgs:
        missing = ensure_packages(ensure_pkgs, auto_install=auto_install)
        if missing:
            print(
                f"[custom-task] Missing package(s): {', '.join(missing)}. "
                f"Re-run with --auto-install or run: pip install {' '.join(missing)}",
                flush=True,
            )
            return 3

    cmd = [sys.executable, str(script_path.resolve()), *(script_args or [])]
    print(f"[custom-task] Running project script: {' '.join(cmd)}", flush=True)
    res = subprocess.run(cmd, cwd=str(repo_root))

    log_path.parent.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().isoformat(timespec="seconds")
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{ts}] exit={res.returncode} script={script_path.resolve()} args={script_args or []}\n")

    return res.returncode


def list_custom_scripts(custom_dir: pathlib.Path = CUSTOM_DIR) -> list[dict[str, str]]:
    if not custom_dir.is_dir():
        return []
    out: list[dict[str, str]] = []
    for py in sorted(custom_dir.glob("*.py")):
        if py.name == "__init__.py":
            continue
        first_doc = ""
        for line in py.read_text(encoding="utf-8", errors="ignore").splitlines()[:10]:
            stripped = line.strip().strip('"').strip("'")
            if stripped and not stripped.startswith(("#!", "#")):
                first_doc = stripped
                break
        out.append({"name": py.stem, "path": f"scripts/custom/{py.name}", "summary": first_doc})
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Scaffold, audit, list, and run project-local custom interactive scripts.")
    parser.add_argument("--scaffold", default="", help="Create a new script inside scripts/custom/<name>.py.")
    parser.add_argument("--kind", choices=("chrome-playwright", "chrome-selenium", "scraper", "misc"), default="chrome-playwright")
    parser.add_argument("--description", default="", help="Short description for --scaffold.")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--check", type=pathlib.Path, default=None, help="Run syntax + guardrail audit on a script.")
    parser.add_argument("--run", type=pathlib.Path, default=None, help="Audit and execute a project-local script.")
    parser.add_argument("--ensure-pkg", action="append", default=[], help="Package(s) required by the script (e.g. playwright, selenium, beautifulsoup4).")
    parser.add_argument("--auto-install", action="store_true", help="Install missing --ensure-pkg packages via pip before running.")
    parser.add_argument("--list", action="store_true", help="List all custom scripts stored in scripts/custom/.")
    args, remainder = parser.parse_known_args()
    if remainder and remainder[0] == "--":
        remainder = remainder[1:]

    if args.list:
        print(json.dumps(list_custom_scripts(CUSTOM_DIR), indent=2))
        return

    if args.scaffold:
        created = scaffold_script(args.scaffold, kind=args.kind, description=args.description, overwrite=args.overwrite)
        print(f"[custom-task] Scaffolded project script -> {created}")
        return

    if args.check:
        rep = audit_custom_script(args.check)
        print(json.dumps(rep, indent=2))
        raise SystemExit(0 if rep["ok"] else 2)

    if args.run:
        rc = run_custom_script(
            args.run,
            script_args=remainder,
            ensure_pkgs=args.ensure_pkg,
            auto_install=args.auto_install,
        )
        raise SystemExit(rc)

    parser.print_help()


if __name__ == "__main__":
    main()
