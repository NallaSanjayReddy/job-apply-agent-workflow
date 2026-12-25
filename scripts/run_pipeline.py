#!/usr/bin/env python3
"""
Master CLI Orchestrator for the Self-Contained Google-Jobs-First SDE Application Workflow:
  Stage 1: Discover jobs (Google Jobs Search EXCLUSIVE DEFAULT via Chrome/Playwright or SerpApi; optional --source portals/registry/linkedin/naukri/all)
  Stage 2: Deduplicate, prioritize direct employer/ATS links (Workday, Greenhouse, Lever, Ashby, Bullhorn, etc.), and retain job-board links (LinkedIn, Naukri, Indeed, Instahyre, Wellfound)
  Stage 3: SDE Job Role Matcher (0-100 relevance scoring + pending queue + Markdown scorecard)
  Stage 4: Generate per-job prep packets + verified Chrome DevTools auto-apply across direct ATS portals AND job boards (LinkedIn Easy Apply + external redirect, Naukri 1-click & Recruiter Chatbot + company-site redirect, Indeed Apply + external redirect, Bullhorn, Instahyre, Wellfound)
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


def run_step(label: str, cmd: list[str]) -> None:
    print(f"\n==================== {label} ====================")
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise SystemExit(f"{label} failed with exit code {res.returncode}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the 4-stage self-contained Google-Jobs-First SDE application workflow (with LinkedIn, Naukri, Indeed, Bullhorn & direct ATS apply).")
    parser.add_argument("--source", choices=("google", "portals", "registry", "linkedin", "naukri", "all"), default="google")
    parser.add_argument("--google-backend", choices=("auto", "chrome", "serpapi"), default="auto")
    parser.add_argument("--linkedin-backend", choices=("auto", "guest", "chrome"), default="auto")
    parser.add_argument("--linkedin-url", default="", help="Optional pasted LinkedIn Jobs search or alert URL.")
    parser.add_argument("--no-naukri-recommended", action="store_true", help="Skip Naukri Recommended Jobs page.")
    parser.add_argument("--google-query", default="", help="Optional ad-hoc search query override.")
    parser.add_argument("--google-location", default="", help="Location for --google-query.")
    parser.add_argument("--days-ago", type=int, default=7, help="Recency filter in days for --google-query.")
    parser.add_argument("--google-limit", type=int, default=25, help="Max Google Jobs listings for --google-query.")
    parser.add_argument("--companies", default="", help="Comma-separated target companies from the 830+ registry (e.g. 'Uber,Microsoft,Groww,Flipkart,Myntra').")
    parser.add_argument("--registry-category", choices=("all", "big_tech", "product", "startup", "service"), default="all")
    parser.add_argument("--registry-companies", type=int, default=0, help="Scrape N companies from config/companies_registry.json (set 900 for all 831).")
    parser.add_argument("--registry-offset", type=int, default=0)
    parser.add_argument("--priority-only", action="store_true", help="Scrape curated priority target companies (382 companies, native ATS first).")
    parser.add_argument("--native-ats-only", action="store_true", help="Scrape only native ATS / first-party APIs (skip universal HTML sites).")
    parser.add_argument("--js-fallback", action="store_true")
    parser.add_argument("--google-fallback", action="store_true")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--limit-per-board", type=int, default=40)
    parser.add_argument("--catalog-portals", type=int, default=0, help="Optionally scan N extra direct portals from local config/career_pages_catalog.json.")
    parser.add_argument("--catalog-offset", type=int, default=0)
    parser.add_argument("--min-score", type=int, default=70)
    parser.add_argument("--mode", choices=("dry-run", "open-portals", "autofill", "auto-apply"), default="dry-run")
    parser.add_argument("--no-submit", action="store_true", help="Optional: pause before final Submit during Stage 4.")
    parser.add_argument("--max-runtime", type=int, default=300, help="Hard execution cap in seconds for Stage 4 auto-apply (default: 300 = 5 minutes).")
    parser.add_argument("--max-apply", type=int, default=10)
    parser.add_argument("--skip-discover", action="store_true", help="Reuse existing data/raw/discovered_jobs.json")
    parser.add_argument("--include-already-tracked", action="store_true")
    args = parser.parse_args()

    py = sys.executable

    if not args.skip_discover:
        s1_cmd = [
            py,
            str(SCRIPTS / "01_discover_jobs.py"),
            "--source", args.source,
            "--google-backend", args.google_backend,
            "--linkedin-backend", args.linkedin_backend,
            "--limit-per-board", str(args.limit_per_board),
            "--registry-category", args.registry_category,
            "--registry-companies", str(args.registry_companies),
            "--registry-offset", str(args.registry_offset),
            "--catalog-portals", str(args.catalog_portals),
            "--catalog-offset", str(args.catalog_offset),
        ]
        if args.linkedin_url.strip():
            s1_cmd.extend(["--linkedin-url", args.linkedin_url.strip()])
        if args.no_naukri_recommended:
            s1_cmd.append("--no-naukri-recommended")
        if args.companies.strip():
            s1_cmd.extend(["--companies", args.companies.strip()])
        if args.priority_only:
            s1_cmd.append("--priority-only")
        if args.native_ats_only:
            s1_cmd.append("--native-ats-only")
        if args.js_fallback:
            s1_cmd.append("--js-fallback")
        if args.google_fallback:
            s1_cmd.append("--google-fallback")
        if args.google_query.strip():
            s1_cmd.extend([
                "--google-query", args.google_query.strip(),
                "--google-location", args.google_location.strip(),
                "--days-ago", str(args.days_ago),
                "--google-limit", str(args.google_limit),
            ])
        if args.headless:
            s1_cmd.append("--headless")
        run_step("STAGE 1: DISCOVER JOBS", s1_cmd)

    run_step("STAGE 2: DEDUPE & FILTER DIRECT ATS LINKS", [py, str(SCRIPTS / "02_dedupe_and_filter_ats.py")])

    run_step(
        "STAGE 3: SDE JOB ROLE MATCHER",
        [py, str(SCRIPTS / "03_job_role_matcher.py"), "--min-score", str(args.min_score)],
    )

    s4_cmd = [
        py,
        str(SCRIPTS / "04_prepare_and_autofill.py"),
        "--mode", args.mode,
        "--max-apply", str(args.max_apply),
        "--max-runtime", str(args.max_runtime),
    ]
    if args.no_submit:
        s4_cmd.append("--no-submit")
    if args.include_already_tracked:
        s4_cmd.append("--include-already-tracked")
    run_step("STAGE 4: PREPARE PACKETS & VERIFIED AUTO-APPLY", s4_cmd)

    print("\nPipeline complete!")
    print(f"  Scorecard:      {ROOT / 'data' / 'matched' / 'match_report.md'}")
    print(f"  Pending Queue:  {ROOT / 'data' / 'matched' / 'pending_queue.md'}")
    print(f"  Autofill URLs:  {ROOT / 'data' / 'matched' / 'autofill_urls.txt'}")
    print(f"  Tracker:        {ROOT / 'data' / 'applications_tracker.md'}")


if __name__ == "__main__":
    main()
