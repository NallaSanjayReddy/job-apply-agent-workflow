#!/usr/bin/env python3
"""
Master 600+ Company Career Portal Batch Scraper (`scripts/scrapers/scrape_all_companies.py`).

Routes every company in `config/companies_registry.json` (602+ companies spanning
Microsoft, Uber, Google, Amazon, Apple, Meta, Atlassian, Groww, Flipkart, Myntra,
Swiggy, Zomato, Razorpay, PhonePe, Meesho, Zepto, CRED, Paytm, Oracle, Goldman Sachs,
NVIDIA, Cisco, Salesforce, Stripe, Databricks, and 575+ more) to its optimal scraper:
  1. Dedicated First-Party Portal Scrapers (`company_portals.py`)
  2. 16 Native ATS JSON/HTML Scrapers (`ats_platforms.py`)
  3. Universal Auto-ATS / JSON-LD / __NEXT_DATA__ / HTML Scraper (`universal_scraper.py`)
  4. Optional Playwright JS SPA fallback (`--js-fallback`) or Google Jobs fallback (`--google-fallback`)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import importlib.util
import json
import pathlib
import sys
from typing import Any

# Support running either as `python scripts/scrapers/scrape_all_companies.py` or imported as a module
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent.parent
ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from scrapers.ats_platforms import ATS_SCRAPERS
from scrapers.company_portals import COMPANY_PORTAL_SCRAPERS
from scrapers.universal_scraper import scrape_universal_url

DEFAULT_REGISTRY = ROOT / "config" / "companies_registry.json"
DEFAULT_OUTPUT = ROOT / "data" / "raw" / "discovered_jobs.json"
DEFAULT_REPORT = ROOT / "data" / "raw" / "scrape_report.json"


def _load_google_jobs_module():
    spec = importlib.util.spec_from_file_location("google_jobs_search", str(SCRIPTS_DIR / "google_jobs_search.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def scrape_single_company(
    entry: dict[str, Any],
    *,
    keyword: str = "Software Engineer",
    location: str = "India",
    limit: int = 20,
    js_fallback: bool = False,
) -> tuple[str, str, list[dict[str, Any]], str | None]:
    name = entry["name"]
    platform = (entry.get("platform") or "universal").lower()
    try:
        if platform in COMPANY_PORTAL_SCRAPERS:
            jobs = COMPANY_PORTAL_SCRAPERS[platform](entry, keyword=keyword, location=location, limit=limit)
        elif platform in ATS_SCRAPERS:
            jobs = ATS_SCRAPERS[platform](entry, keyword=keyword, location=location, limit=limit)
        else:
            jobs = scrape_universal_url(entry, keyword=keyword, location=location, limit=limit, js_fallback=js_fallback)

        # If a structured ATS returned empty or failed silently and we have a career_url, try universal fallback
        if not jobs and platform != "universal" and entry.get("career_url"):
            try:
                jobs = scrape_universal_url(entry, keyword=keyword, location=location, limit=limit, js_fallback=js_fallback)
            except Exception:
                pass
        return name, platform, jobs, None
    except Exception as exc:
        return name, platform, [], f"{name} ({platform}): {exc}"


def scrape_registry(
    registry_path: pathlib.Path = DEFAULT_REGISTRY,
    *,
    companies_filter: list[str] | None = None,
    category: str = "all",
    platform_filter: str = "all",
    priority_only: bool = False,
    native_ats_only: bool = False,
    keyword: str = "Software Engineer",
    location: str = "India",
    limit_per_company: int = 20,
    max_companies: int = 50,
    offset: int = 0,
    workers: int = 12,
    timeout_budget: int = 90,
    js_fallback: bool = False,
    google_fallback: bool = False,
    google_backend: str = "auto",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    reg = json.loads(registry_path.read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = reg.get("companies") or []

    if companies_filter:
        import re as _re
        wanted = [c.strip().lower() for c in companies_filter if c.strip()]
        entries = [
            e for e in entries
            if any(
                w == e["name"].lower()
                or (len(w) >= 4 and _re.search(rf"\b{_re.escape(w)}\b", e["name"].lower()))
                for w in wanted
            )
        ]
    else:
        if priority_only:
            entries = [e for e in entries if e.get("priority")]
        if native_ats_only:
            entries = [e for e in entries if (e.get("platform") or "universal").lower() != "universal"]
        if category != "all":
            entries = [e for e in entries if (e.get("category") or "").lower() == category.lower()]
        if platform_filter != "all":
            entries = [e for e in entries if (e.get("platform") or "").lower() == platform_filter.lower()]
        if priority_only:
            # Order high-yield native ATS & first-party portals ahead of universal HTML sites
            entries = sorted(entries, key=lambda e: (1 if (e.get("platform") or "universal") == "universal" else 0, e["name"].lower()))
        entries = entries[offset : offset + max_companies]

    all_jobs: list[dict[str, Any]] = []
    succeeded: list[dict[str, Any]] = []
    empty_or_spa: list[str] = []
    errors: list[str] = []

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, 20)))
    futs = {
        pool.submit(
            scrape_single_company,
            entry,
            keyword=keyword,
            location=location,
            limit=limit_per_company,
            js_fallback=js_fallback,
        ): entry
        for entry in entries
    }

    try:
        for fut in concurrent.futures.as_completed(futs, timeout=timeout_budget):
            name, plat, jobs, err = fut.result()
            if err:
                errors.append(err)
                print(f"[Registry] WARN {err}", flush=True)
            elif jobs:
                all_jobs.extend(jobs)
                succeeded.append({"company": name, "platform": plat, "jobs_found": len(jobs)})
                print(f"[Registry] OK   {name:28} ({plat:15}) -> {len(jobs)} jobs", flush=True)
            else:
                empty_or_spa.append(name)
    except concurrent.futures.TimeoutError:
        for fut, entry in futs.items():
            if not fut.done():
                msg = f"{entry['name']} ({entry.get('platform')}): exceeded {timeout_budget}s batch budget"
                errors.append(msg)
                print(f"[Registry] WARN {msg}", flush=True)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    # Optional Google Jobs fallback for JS-only SPA portals (Flipkart, Myntra, Swiggy, etc.) that returned 0 jobs directly
    if google_fallback and empty_or_spa:
        gmod = _load_google_jobs_module()
        g_queries = [
            {"query": f"{keyword} {cname}".strip(), "location": location, "days_ago": 14, "limit": 10}
            for cname in empty_or_spa[:10]
        ]
        g_jobs, g_errs = gmod.search_google_jobs(g_queries, backend=google_backend, headless=False)
        all_jobs.extend(g_jobs)
        errors.extend(g_errs)

    report = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "companies_attempted": len(entries),
        "companies_with_jobs": len(succeeded),
        "companies_zero_or_spa": len(empty_or_spa),
        "companies_errored": len(errors),
        "total_jobs_collected": len(all_jobs),
        "succeeded": sorted(succeeded, key=lambda x: -x["jobs_found"]),
        "zero_or_spa_sample": empty_or_spa[:50],
        "errors": errors[:50],
    }
    return all_jobs, report


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape career portals across the 600+ company registry.")
    parser.add_argument("--registry", type=pathlib.Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--report", type=pathlib.Path, default=DEFAULT_REPORT)
    parser.add_argument("--companies", default="", help="Comma-separated company names (e.g. 'Uber,Microsoft,Groww,Flipkart,Myntra').")
    parser.add_argument("--category", choices=("all", "big_tech", "product", "startup", "service"), default="all")
    parser.add_argument("--platform", default="all", help="Filter by platform (workday, greenhouse, oracle, eightfold, universal, etc.).")
    parser.add_argument("--priority-only", action="store_true", help="Scrape only the curated priority target companies (priority=true, native ATS first).")
    parser.add_argument("--native-ats-only", action="store_true", help="Skip universal HTML portals and scrape only native ATS / first-party APIs.")
    parser.add_argument("--keyword", default="Software Engineer")
    parser.add_argument("--location", default="India")
    parser.add_argument("--limit-per-company", type=int, default=20)
    parser.add_argument("--max-companies", type=int, default=60, help="Batch size (set 900 to scrape the entire 831-company registry).")
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--timeout-budget", type=int, default=90)
    parser.add_argument("--js-fallback", action="store_true", help="Use Playwright JS rendering on client-rendered SPAs.")
    parser.add_argument("--google-fallback", action="store_true", help="Search Google Jobs for companies whose SPA portal returned 0 jobs.")
    parser.add_argument("--google-backend", choices=("auto", "chrome", "serpapi"), default="auto")
    args = parser.parse_args()

    comp_list = [c.strip() for c in args.companies.split(",") if c.strip()] if args.companies.strip() else None
    jobs, report = scrape_registry(
        args.registry,
        companies_filter=comp_list,
        category=args.category,
        platform_filter=args.platform,
        priority_only=args.priority_only,
        native_ats_only=args.native_ats_only,
        keyword=args.keyword,
        location=args.location,
        limit_per_company=args.limit_per_company,
        max_companies=args.max_companies,
        offset=args.offset,
        workers=args.workers,
        timeout_budget=args.timeout_budget,
        js_fallback=args.js_fallback,
        google_fallback=args.google_fallback,
        google_backend=args.google_backend,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {
                "generated_at": report["generated_at"],
                "source": "company_registry",
                "total_discovered": len(jobs),
                "warnings": report["errors"],
                "jobs": jobs,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"\n[Registry] Done: {report['total_jobs_collected']} jobs from "
        f"{report['companies_with_jobs']}/{report['companies_attempted']} companies -> {args.output}"
    )


if __name__ == "__main__":
    main()
