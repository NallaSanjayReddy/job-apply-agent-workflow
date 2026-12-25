#!/usr/bin/env python3
"""
Self-contained setup script for job-apply-agent-workflow.

Features:
  - Initializes git-ignored private local configs from .example templates:
      * config/candidate_profile.json
      * config/resume_data.json
      * config/naukri_preferences.md
  - Ensures data/ and resume/ output directories exist.
  - --install-browser : Installs Playwright + Chromium for Chrome Google Jobs search & verified ATS autofill.
  - --install-plugin  : Installs the repo's self-contained plugin/ bundle (7 skills, rules/AGENTS.md,
                        plugin.json, and live mcp_config.json wired to this clone's scripts/mcp_server.py)
                        into ~/.gemini/config/plugins/job-apply-agent-workflow/ (or --plugins-dir).
  - --all             : Runs both --install-browser and --install-plugin.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PLUGINS_DIR = pathlib.Path.home() / ".gemini" / "config" / "plugins"
PLUGIN_ID = "job-apply-agent-workflow"


def init_local_configs(root: pathlib.Path = ROOT) -> list[str]:
    created: list[str] = []
    pairs = [
        (root / "config" / "candidate_profile.example.json", root / "config" / "candidate_profile.json"),
        (root / "config" / "board_answers.example.json", root / "config" / "board_answers.json"),
        (root / "config" / "resume_data.example.json", root / "config" / "resume_data.json"),
        (root / "config" / "naukri_preferences.example.md", root / "config" / "naukri_preferences.md"),
    ]
    for src, dst in pairs:
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
            created.append(str(dst))
            print(f"[setup] Created private config template: {dst}")
        elif dst.exists():
            print(f"[setup] Keeping existing private config: {dst}")

    for sub in ("data/raw", "data/filtered", "data/matched/packets", "data/matched/screenshots", "data/matched/dom_snapshots", "data/custom", "data/logs", "resume"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    print("[setup] Data & resume directories ready.")
    return created


def install_plugin_bundle(
    plugins_dir: pathlib.Path = DEFAULT_PLUGINS_DIR,
    root: pathlib.Path = ROOT,
    python_exe: str | None = None,
) -> pathlib.Path:
    """Install the self-contained plugin/ directory and generate a live mcp_config.json for this local clone."""
    src_plugin = root / "plugin"
    if not src_plugin.is_dir():
        raise FileNotFoundError(f"Plugin directory not found: {src_plugin}")

    dst_plugin = plugins_dir / PLUGIN_ID
    dst_plugin.parent.mkdir(parents=True, exist_ok=True)
    if dst_plugin.exists():
        try:
            shutil.rmtree(dst_plugin)
        except OSError:
            # On Windows, Antigravity may hold a directory handle while running; overwrite in-place cleanly.
            pass
    shutil.copytree(src_plugin, dst_plugin, dirs_exist_ok=True)

    # Wire live mcp_config.json pointing directly to this clone's built-in stdio MCP server
    mcp_server_path = (root / "scripts" / "mcp_server.py").resolve()
    mcp_cfg = {
        "mcpServers": {
            "job-apply-agent-workflow": {
                "command": python_exe or sys.executable,
                "args": [str(mcp_server_path)],
            }
        }
    }
    (dst_plugin / "mcp_config.json").write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")
    skill_count = sum(1 for p in (dst_plugin / "skills").iterdir() if p.is_dir()) if (dst_plugin / "skills").is_dir() else 0
    print(f"[setup] Installed plugin bundle (rules + {skill_count} skills + live MCP server) -> {dst_plugin}")
    return dst_plugin


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize local config, Playwright browser, and bundled Antigravity plugin.")
    parser.add_argument(
        "--install-browser",
        action="store_true",
        help="Install Playwright (from requirements.txt) and Chromium browser for Chrome Google Jobs search & ATS autofill.",
    )
    parser.add_argument(
        "--install-plugin",
        action="store_true",
        help="Install the repo's self-contained plugin/ bundle (7 skills, rules, live MCP server) into ~/.gemini/config/plugins/.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Run both --install-browser and --install-plugin.",
    )
    parser.add_argument(
        "--plugins-dir",
        type=pathlib.Path,
        default=DEFAULT_PLUGINS_DIR,
        help="Target directory for --install-plugin (default: ~/.gemini/config/plugins).",
    )
    args = parser.parse_args()

    init_local_configs(ROOT)

    if args.install_plugin or args.all:
        install_plugin_bundle(plugins_dir=args.plugins_dir, root=ROOT)

    if args.install_browser or args.all:
        print("[setup] Installing Playwright & Chromium for active Google Jobs Chrome search & ATS autofill...")
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")], check=True)
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
        print("[setup] Playwright & Chromium ready!")

    print("\nNext steps:")
    print("  1. Edit config/candidate_profile.json & config/resume_data.json with your real details (git-ignored).")
    print("  2. (Optional) Build an ATS .docx resume with Workday 2,000-char role checks:")
    print("       python scripts/build_resume_docx.py")
    print("  3. Run active Google Jobs discovery (exclusive default, safe dry-run):")
    print("       python scripts/run_pipeline.py --source google --min-score 70 --mode dry-run")
    print("  4. Verify Chrome autofill safely against the local mock ATS server:")
    print("       python tests/test_e2e_validation.py --live-browser")


if __name__ == "__main__":
    main()
