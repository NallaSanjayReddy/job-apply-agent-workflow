#!/usr/bin/env python3
"""
Zero-dependency environment & readiness preflight checker for job-apply-agent-workflow.

Run on a new machine (or anytime before Chrome runs) to verify:
  - Python >= 3.11 and repo-local .venv availability
  - Playwright + Chromium installation (optional --check-chrome live launch test)
  - Private local config presence & placeholder detection (config/candidate_profile.json)
  - Resume file existence & size check (< 2 MB for ATS/Naukri compatibility)
  - Bundled Antigravity plugin & live MCP server wiring (~/.gemini/config/plugins/job-apply-agent-workflow)
  - Parity between .agents/skills/ and plugin/skills/
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import shutil
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PLUGINS_DIR = pathlib.Path.home() / ".gemini" / "config" / "plugins"
PLUGIN_ID = "job-apply-agent-workflow"
PLACEHOLDER_MARKERS = ("jane doe", "jane@example.com", "current employer inc", "/path/to/", "your_name")


def _status(name: str, state: str, detail: str, fix: str = "") -> dict[str, str]:
    item = {"check": name, "status": state, "detail": detail}
    if fix:
        item["fix"] = fix
    return item


def run_checks(
    *,
    root: pathlib.Path = ROOT,
    plugins_dir: pathlib.Path = DEFAULT_PLUGINS_DIR,
    check_chrome: bool = False,
) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []

    # 1. Python version
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 11):
        results.append(_status("python_version", "PASS", f"Python {py_ver} ({sys.executable})"))
    else:
        results.append(
            _status(
                "python_version",
                "FAIL",
                f"Python {py_ver} detected; Python 3.11+ is required.",
                "Install Python 3.11+ from https://www.python.org/downloads/ and re-run bootstrap.",
            )
        )

    # 2. Local virtual environment
    venv_py = (
        root / ".venv" / "Scripts" / "python.exe"
        if sys.platform == "win32"
        else root / ".venv" / "bin" / "python"
    )
    if venv_py.is_file():
        results.append(_status("venv", "PASS", f"Repo .venv ready: {venv_py}"))
    else:
        results.append(
            _status(
                "venv",
                "WARN",
                "No repo-local .venv found (using system Python).",
                "Run ./bootstrap.ps1 (Windows) or ./bootstrap.sh (macOS/Linux) for an isolated .venv.",
            )
        )

    # 3. Playwright availability
    has_pw = importlib.util.find_spec("playwright") is not None
    if has_pw:
        results.append(_status("playwright", "PASS", "Playwright package is importable in this Python environment."))
    else:
        results.append(
            _status(
                "playwright",
                "WARN",
                "Playwright is not installed in this Python interpreter (Chrome Google Jobs & ATS autofill need it).",
                "Run: python scripts/setup.py --install-browser",
            )
        )

    # 4. System Chrome binary check (+ optional live launch check)
    chrome_candidates = [
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    found_chrome = next((c for c in chrome_candidates if c and pathlib.Path(c).is_file()), None)
    if found_chrome:
        results.append(_status("chrome_binary", "PASS", f"Chrome detected: {found_chrome}"))
    else:
        results.append(
            _status(
                "chrome_binary",
                "WARN",
                "System Chrome not found in standard paths (Playwright bundled Chromium can still be used).",
                "Install Google Chrome or run: python -m playwright install chromium",
            )
        )

    if check_chrome:
        if not has_pw:
            results.append(
                _status(
                    "chrome_launch_test",
                    "FAIL",
                    "Cannot test Chrome launch because Playwright is not installed.",
                    "Run: python scripts/setup.py --install-browser",
                )
            )
        else:
            try:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True)
                    browser.close()
                results.append(_status("chrome_launch_test", "PASS", "Playwright Chromium launched & closed cleanly."))
            except Exception as exc:
                results.append(
                    _status(
                        "chrome_launch_test",
                        "FAIL",
                        f"Playwright browser launch failed: {exc}",
                        "Run `python -m playwright install chromium` (or check if corporate IT Group Policy blocks DevTools).",
                    )
                )

    # 5. Private candidate profile & resume file check
    prof_path = root / "config" / "candidate_profile.json"
    if not prof_path.is_file():
        results.append(
            _status(
                "candidate_profile",
                "WARN",
                "config/candidate_profile.json does not exist yet.",
                "Run `python scripts/setup.py` then fill your real details in config/candidate_profile.json.",
            )
        )
    else:
        try:
            raw_prof = prof_path.read_text(encoding="utf-8")
            prof = json.loads(raw_prof)
            low = raw_prof.lower()
            matched_placeholders = [m for m in PLACEHOLDER_MARKERS if m in low]
            if matched_placeholders:
                results.append(
                    _status(
                        "candidate_profile",
                        "WARN",
                        f"config/candidate_profile.json still has example placeholder(s): {', '.join(matched_placeholders)}.",
                        "Edit config/candidate_profile.json with your real name, email, phone, skills, and resume path.",
                    )
                )
            else:
                results.append(_status("candidate_profile", "PASS", f"Private profile loaded: {prof_path}"))

            resume_raw = str((prof.get("candidate") or {}).get("resume_docx_path") or "").strip()
            resume_p = pathlib.Path(resume_raw).expanduser() if resume_raw else None
            if resume_p and resume_p.is_file():
                size_kb = resume_p.stat().st_size / 1024.0
                if size_kb <= 2048:
                    results.append(_status("resume_file", "PASS", f"Resume ready: {resume_p} ({size_kb:.1f} KB)"))
                else:
                    results.append(
                        _status(
                            "resume_file",
                            "WARN",
                            f"Resume exceeds 2 MB ({size_kb:.1f} KB): {resume_p}",
                            "Compress or rebuild via `python scripts/build_resume_docx.py` so ATS/Naukri accept it.",
                        )
                    )
            else:
                results.append(
                    _status(
                        "resume_file",
                        "WARN",
                        f"resume_docx_path not found on disk: '{resume_raw or '(empty)'}'.",
                        "Place your .docx/.pdf in resume/ and set candidate.resume_docx_path in config/candidate_profile.json.",
                    )
                )
        except Exception as exc:
            results.append(
                _status(
                    "candidate_profile",
                    "FAIL",
                    f"Invalid JSON in config/candidate_profile.json: {exc}",
                    "Fix JSON syntax in config/candidate_profile.json.",
                )
            )

    # 6. Bundled skills parity (.agents/skills vs plugin/skills)
    ws_skills = sorted(p.name for p in (root / ".agents" / "skills").iterdir() if p.is_dir()) if (root / ".agents" / "skills").is_dir() else []
    pl_skills = sorted(p.name for p in (root / "plugin" / "skills").iterdir() if p.is_dir()) if (root / "plugin" / "skills").is_dir() else []
    if ws_skills and ws_skills == pl_skills:
        results.append(_status("bundled_skills_parity", "PASS", f"{len(ws_skills)} skills synced across .agents/skills/ and plugin/skills/."))
    else:
        results.append(
            _status(
                "bundled_skills_parity",
                "FAIL",
                f"Skill mismatch: .agents={ws_skills} vs plugin={pl_skills}",
                "Sync plugin/skills/ and .agents/skills/ before pushing.",
            )
        )

    # 7. Installed Antigravity plugin & live MCP server wiring
    inst_dir = plugins_dir / PLUGIN_ID
    mcp_json = inst_dir / "mcp_config.json"
    if mcp_json.is_file():
        try:
            mcp_cfg = json.loads(mcp_json.read_text(encoding="utf-8"))
            srv = (mcp_cfg.get("mcpServers") or {}).get(PLUGIN_ID) or {}
            cmd = str(srv.get("command") or "")
            args = srv.get("args") or []
            srv_script = pathlib.Path(args[0]) if args else None
            if cmd and srv_script and srv_script.is_file():
                results.append(_status("antigravity_plugin", "PASS", f"Plugin & MCP wired: {inst_dir} -> {srv_script}"))
            else:
                results.append(
                    _status(
                        "antigravity_plugin",
                        "WARN",
                        f"Plugin installed at {inst_dir}, but mcp_config.json points to missing path: {args}",
                        "Re-run: python scripts/setup.py --install-plugin",
                    )
                )
        except Exception as exc:
            results.append(_status("antigravity_plugin", "WARN", f"Could not parse {mcp_json}: {exc}", "Re-run: python scripts/setup.py --install-plugin"))
    else:
        results.append(
            _status(
                "antigravity_plugin",
                "WARN",
                f"Global Antigravity plugin not installed yet at {inst_dir} (workspace .agents/ still auto-loads when repo is open).",
                "Run: python scripts/setup.py --install-plugin",
            )
        )

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Preflight readiness check for job-apply-agent-workflow.")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON.")
    parser.add_argument("--check-chrome", action="store_true", help="Also run a headless Playwright Chromium launch probe.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any FAIL check is present.")
    parser.add_argument("--plugins-dir", type=pathlib.Path, default=DEFAULT_PLUGINS_DIR)
    args = parser.parse_args()

    results = run_checks(root=ROOT, plugins_dir=args.plugins_dir, check_chrome=args.check_chrome)
    fails = [r for r in results if r["status"] == "FAIL"]
    warns = [r for r in results if r["status"] == "WARN"]
    passes = [r for r in results if r["status"] == "PASS"]

    summary: dict[str, Any] = {
        "repo_root": str(ROOT),
        "pass": len(passes),
        "warn": len(warns),
        "fail": len(fails),
        "ready_for_personal_pc": len(fails) == 0,
        "checks": results,
    }

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"=== job-apply-agent-workflow Doctor ({ROOT}) ===")
        for r in results:
            tag = f"[{r['status']}]"
            print(f"  {tag:6s} {r['check']}: {r['detail']}")
            if r.get("fix"):
                print(f"         -> Fix: {r['fix']}")
        print(f"\nSummary: {len(passes)} PASS | {len(warns)} WARN | {len(fails)} FAIL")

    if args.strict and fails:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
