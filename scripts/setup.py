#!/usr/bin/env python3
"""
Self-contained zero-dependency setup script for sde-job-agent-workflow.

Initializes private git-ignored local config from config/candidate_profile.example.json
and ensures data/ output directories exist. Clones zero external repos and downloads zero binaries.
"""

from __future__ import annotations

import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main() -> None:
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
    print("\nNext steps:")
    print("  1. Edit config/candidate_profile.json with your real skills, target roles, and resume path.")
    print("  2. Run a safe dry-run (zero browser required):")
    print("       python scripts/run_pipeline.py --source portals --min-score 70 --mode dry-run")
    print("  3. Optional (for Google Jobs Chrome scraping & local Playwright ATS autofill):")
    print("       pip install playwright && playwright install chromium")


if __name__ == "__main__":
    main()
