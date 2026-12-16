#!/usr/bin/env python3
"""
Self-contained setup script for job-apply-agent-workflow (Google Jobs + Direct Career Portals).

Initializes private git-ignored local config from config/candidate_profile.example.json
and ensures data/ output directories exist.
Pass --install-browser to install Playwright and Chromium for active Chrome Google Jobs search & ATS autofill.
"""

from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize local config and optional Playwright browser for Google Jobs.")
    parser.add_argument(
        "--install-browser",
        action="store_true",
        help="Install Playwright (from requirements.txt) and Chromium browser for active Google Jobs Chrome search & autofill.",
    )
    args = parser.parse_args()

    src = ROOT / "config" / "candidate_profile.example.json"
    dst = ROOT / "config" / "candidate_profile.json"
    if src.exists() and not dst.exists():
        shutil.copy2(src, dst)
        print(f"[setup] Created private config template: {dst}")
    elif dst.exists():
        print(f"[setup] Keeping existing private config: {dst}")

    for sub in ("data/raw", "data/filtered", "data/matched/packets"):
        (ROOT / sub).mkdir(parents=True, exist_ok=True)
    print("[setup] Data directories ready.")

    if args.install_browser:
        print("[setup] Installing Playwright & Chromium for active Google Jobs Chrome search...")
        subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")], check=True)
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
        print("[setup] Playwright & Chromium ready!")

    print("\nNext steps:")
    print("  1. Edit config/candidate_profile.json with your real skills, target roles, and resume path.")
    print("  2. Run active Google Jobs + direct portals discovery (safe dry-run):")
    print("       python scripts/run_pipeline.py --source all --min-score 70 --mode dry-run")
    print("  3. Or search Google Jobs directly for a specific role:")
    print('       python scripts/run_pipeline.py --source google --google-query "Senior Java Backend Engineer" --google-location "Bengaluru, India"')


if __name__ == "__main__":
    main()
