#!/usr/bin/env python3
"""
Stage 1: Self-Contained Multi-Source Job Discovery

Sources (--source):
  google   : (DEFAULT PRIMARY) Scrapes Google Jobs directly in Chrome via Playwright
             (attaches to live CDP port 9222 if running, else isolated Chrome profile),
             capturing direct company career/ATS links AND LinkedIn/Naukri/Indeed/Bullhorn/
             Instahyre/Wellfound links. Pauses cleanly on consent/CAPTCHA gates (never bypasses).
  portals  : Queries public read-only direct company career portal JSON APIs
             (Greenhouse, Lever, Ashby, Workday CXS, SmartRecruiters, Amazon Jobs)
             concurrently using Python 3 stdlib only (zero CAPTCHA, zero login).
  linkedin : Searches LinkedIn Jobs via public read-only guest endpoints (unwrapping
             direct company ATS links) with authenticated Chrome fallback.
  naukri   : Collects Naukri.com Recommended Jobs + keyword search results via live
             Chrome CDP / isolated profile (pauses cleanly on login/CAPTCHA).
  registry : Scrapes direct career sites across the 830+ company registry.
  all      : Runs Google Jobs + LinkedIn + Naukri + Direct Portals together.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import gzip
import html
import importlib.util
import json
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "config" / "search_queries.json"
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_REGISTRY = ROOT / "config" / "companies_registry.json"
DEFAULT_CATALOG = ROOT / "config" / "career_pages_catalog.json"
DEFAULT_OUTPUT = ROOT / "data" / "raw" / "discovered_jobs.json"


def _preferred_locations() -> list[str]:
    for p in (DEFAULT_PROFILE, ROOT / "config" / "candidate_profile.example.json"):
        if p.exists():
            try:
                locs = json.loads(p.read_text(encoding="utf-8")).get("candidate", {}).get("preferred_locations") or []
                if locs:
                    return [str(x) for x in locs if x]
            except Exception:
                pass
    return ["Bengaluru", "Bangalore", "Hyderabad", "India", "Remote"]


def _prioritize_portal_jobs(jobs: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from scrapers.common import prioritize_jobs
    return prioritize_jobs(
        jobs,
        keyword="Software Engineer Backend Java Distributed Systems AI",
        preferred_locations=_preferred_locations(),
        limit=limit,
    )


def _load_google_jobs_module():
    spec = importlib.util.spec_from_file_location("google_jobs_search", str(SCRIPTS_DIR / "google_jobs_search.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_linkedin_jobs_module():
    spec = importlib.util.spec_from_file_location("linkedin_jobs_search", str(SCRIPTS_DIR / "linkedin_jobs_search.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_naukri_jobs_module():
    spec = importlib.util.spec_from_file_location("naukri_jobs_search", str(SCRIPTS_DIR / "naukri_jobs_search.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_registry_runner():
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from scrapers import scrape_all_companies
    return scrape_all_companies

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Job-Apply-Agent-Workflow/1.0"
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = TAG_RE.sub(" ", text)
    return WS_RE.sub(" ", text).strip()


def http_json(url: str, method: str = "GET", payload: dict[str, Any] | None = None, timeout: int = 12) -> Any:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8", errors="replace"))


def fetch_greenhouse(slug: str, limit_per_board: int) -> list[dict[str, Any]]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(slug)}/jobs?content=true"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobs") or []):
        loc = (item.get("location") or {}).get("name", "") if isinstance(item.get("location"), dict) else ""
        jobs.append(
            {
                "title": item.get("title", ""),
                "company": slug.replace("-", " ").title(),
                "location": loc,
                "description": strip_html(item.get("content", "")),
                "posted_at": item.get("updated_at", ""),
                "apply_url": item.get("absolute_url", ""),
                "source": f"portal_greenhouse:{slug}",
            }
        )
    return _prioritize_portal_jobs(jobs, limit_per_board)


def fetch_lever(slug: str, limit_per_board: int) -> list[dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{urllib.parse.quote(slug)}?mode=json"
    data = http_json(url)
    if not isinstance(data, list):
        return []
    jobs: list[dict[str, Any]] = []
    for item in data:
        cats = item.get("categories") or {}
        loc = cats.get("location", "") if isinstance(cats, dict) else ""
        desc = strip_html(item.get("descriptionPlain") or item.get("description") or "")
        lists = item.get("lists") or []
        if isinstance(lists, list):
            extra = " ".join(
                f"{blk.get('text', '')} {strip_html(blk.get('content', ''))}"
                for blk in lists
                if isinstance(blk, dict)
            )
            desc = f"{desc} {extra}".strip()
        created = item.get("createdAt")
        posted = (
            dt.datetime.fromtimestamp(created / 1000.0, tz=dt.timezone.utc).isoformat()
            if isinstance(created, (int, float))
            else ""
        )
        jobs.append(
            {
                "title": item.get("text", ""),
                "company": slug.replace("-", " ").title(),
                "location": loc,
                "description": desc,
                "posted_at": posted,
                "apply_url": item.get("hostedUrl") or item.get("applyUrl") or "",
                "source": f"portal_lever:{slug}",
            }
        )
    return _prioritize_portal_jobs(jobs, limit_per_board)


def fetch_ashby(slug: str, limit_per_board: int) -> list[dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(slug)}"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobs") or []):
        loc = item.get("location") or ""
        if isinstance(loc, dict):
            loc = loc.get("name", "")
        jobs.append(
            {
                "title": item.get("title", ""),
                "company": slug.replace("-", " ").title(),
                "location": str(loc),
                "description": strip_html(item.get("descriptionPlain") or item.get("descriptionHtml") or ""),
                "posted_at": item.get("publishedAt", ""),
                "apply_url": item.get("jobUrl") or item.get("applyUrl") or "",
                "source": f"portal_ashby:{slug}",
            }
        )
    return _prioritize_portal_jobs(jobs, limit_per_board)


def fetch_smartrecruiters(slug: str, limit_per_board: int) -> list[dict[str, Any]]:
    url = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(slug)}/postings?limit={min(limit_per_board, 50)}"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("content") or [])[:limit_per_board]:
        loc_obj = item.get("location") or {}
        loc_parts = [loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")]
        loc = ", ".join(str(x) for x in loc_parts if x)
        posting_id = item.get("id") or ""
        apply_url = f"https://jobs.smartrecruiters.com/{slug}/{posting_id}" if posting_id else ""
        jobs.append(
            {
                "title": item.get("name", ""),
                "company": (item.get("company") or {}).get("name") or slug,
                "location": loc,
                "description": strip_html(item.get("department", {}).get("label", "") if isinstance(item.get("department"), dict) else ""),
                "posted_at": item.get("releasedDate", ""),
                "apply_url": apply_url,
                "source": f"portal_smartrecruiters:{slug}",
            }
        )
    return jobs


def fetch_workday(spec: dict[str, Any], limit_per_board: int) -> list[dict[str, Any]]:
    host = spec["host"]
    tenant = spec["tenant"]
    site = spec["site"]
    company = spec.get("company") or tenant.title()
    api_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    body = {
        "appliedFacets": {},
        "limit": min(limit_per_board, 20),
        "offset": 0,
        "searchText": spec.get("search_text", "Software Engineer"),
    }
    data = http_json(api_url, method="POST", payload=body)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobPostings") or [])[:limit_per_board]:
        ext_path = item.get("externalPath") or ""
        apply_url = f"https://{host}/{site}{ext_path}" if ext_path else ""
        bullet_fields = item.get("bulletFields") or []
        desc = " ".join(str(b) for b in bullet_fields if b)
        jobs.append(
            {
                "title": item.get("title", ""),
                "company": company,
                "location": item.get("locationsText") or "",
                "description": desc,
                "posted_at": item.get("postedOn") or "",
                "apply_url": apply_url,
                "source": f"portal_workday:{tenant}",
            }
        )
    return jobs


def fetch_amazon(qspec: dict[str, Any]) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode(
        {
            "base_query": qspec.get("keyword", "Software Development Engineer"),
            "city": qspec.get("city", ""),
            "result_limit": int(qspec.get("limit", 15)),
            "offset": 0,
            "sort": "recent",
        }
    )
    url = f"https://www.amazon.jobs/en/search.json?{params}"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in data.get("jobs") or []:
        job_path = item.get("job_path") or ""
        apply_url = f"https://www.amazon.jobs{job_path}" if job_path.startswith("/") else job_path
        desc = " ".join(
            strip_html(str(item.get(k) or ""))
            for k in ("description_short", "description", "basic_qualifications", "preferred_qualifications")
            if item.get(k)
        ).strip()
        jobs.append(
            {
                "title": item.get("title", ""),
                "company": "Amazon",
                "location": item.get("normalized_location") or item.get("location") or qspec.get("city", ""),
                "description": desc,
                "posted_at": item.get("posted_date") or "",
                "apply_url": apply_url,
                "source": f"portal_amazon:{qspec.get('city', 'all')}",
            }
        )
    return jobs


def discover_from_direct_portals(
    cfg: dict[str, Any],
    limit_per_board: int,
    catalog_portals: int = 0,
    catalog_offset: int = 0,
) -> tuple[list[dict[str, Any]], list[str]]:
    portals = cfg.get("direct_career_portals", {})
    collected: list[dict[str, Any]] = []
    errors: list[str] = []

    work_items: list[tuple[str, Any]] = []
    seen_labels: set[str] = set()

    def _add(label: str, fn: Any) -> None:
        if label.lower() not in seen_labels:
            seen_labels.add(label.lower())
            work_items.append((label, fn))

    for slug in portals.get("greenhouse", []):
        _add(f"greenhouse:{slug}", lambda s=slug: fetch_greenhouse(s, limit_per_board))
    for slug in portals.get("lever", []):
        _add(f"lever:{slug}", lambda s=slug: fetch_lever(s, limit_per_board))
    for slug in portals.get("ashby", []):
        _add(f"ashby:{slug}", lambda s=slug: fetch_ashby(s, limit_per_board))
    for slug in portals.get("smartrecruiters", []):
        _add(f"smartrecruiters:{slug}", lambda s=slug: fetch_smartrecruiters(s, limit_per_board))
    for wspec in portals.get("workday", []):
        label = f"workday:{wspec.get('company', wspec.get('tenant'))}"
        _add(label, lambda sp=wspec: fetch_workday(sp, limit_per_board))
    for aspec in portals.get("amazon_queries", []):
        label = f"amazon:{aspec.get('city', 'all')}"
        _add(label, lambda sp=aspec: fetch_amazon(sp))

    # Optionally append a batch of extra portals from a local config/career_pages_catalog.json if present
    if catalog_portals > 0 and DEFAULT_CATALOG.exists():
        try:
            cat = json.loads(DEFAULT_CATALOG.read_text(encoding="utf-8"))
            ready = cat.get("direct_portals_ready") or {}
            extra_items: list[tuple[str, Any]] = []
            for slug in ready.get("greenhouse", []):
                extra_items.append((f"greenhouse:{slug}", lambda s=slug: fetch_greenhouse(s, limit_per_board)))
            for slug in ready.get("lever", []):
                extra_items.append((f"lever:{slug}", lambda s=slug: fetch_lever(s, limit_per_board)))
            for slug in ready.get("ashby", []):
                extra_items.append((f"ashby:{slug}", lambda s=slug: fetch_ashby(s, limit_per_board)))
            for slug in ready.get("smartrecruiters", []):
                extra_items.append((f"smartrecruiters:{slug}", lambda s=slug: fetch_smartrecruiters(s, limit_per_board)))
            for wspec in ready.get("workday", []):
                lbl = f"workday:{wspec.get('company', wspec.get('tenant'))}"
                extra_items.append((lbl, lambda sp=wspec: fetch_workday(sp, limit_per_board)))
            batch = extra_items[catalog_offset : catalog_offset + catalog_portals]
            for lbl, fn in batch:
                _add(lbl, fn)
            print(
                f"[Stage 1 | Catalog] Added {len(batch)} portals from career_pages_catalog.json "
                f"(offset={catalog_offset}, total queued={len(work_items)})",
                flush=True,
            )
        except Exception as exc:
            print(f"[Stage 1 | Catalog] WARN failed reading career_pages_catalog.json: {exc}", flush=True)

    def _exec(label: str, fn: Any) -> tuple[str, list[dict[str, Any]], str | None]:
        try:
            return label, fn(), None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, Exception) as exc:
            return label, [], f"{label} failed: {exc}"

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    futs = {pool.submit(_exec, lbl, fn): lbl for lbl, fn in work_items}
    try:
        for fut in concurrent.futures.as_completed(futs, timeout=30):
            label, batch, err = fut.result()
            if err:
                errors.append(err)
                print(f"[Stage 1 | Portal] WARN {err}", flush=True)
            else:
                collected.extend(batch)
                print(f"[Stage 1 | Portal] {label} -> {len(batch)} jobs", flush=True)
    except concurrent.futures.TimeoutError:
        for fut, label in futs.items():
            if not fut.done():
                msg = f"{label} skipped (exceeded 30s portal discovery budget)"
                errors.append(msg)
                print(f"[Stage 1 | Portal] WARN {msg}", flush=True)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    return collected, errors


def run_google_jobs_discovery(
    queries: list[dict[str, Any]],
    backend: str = "auto",
    headless: bool = False,
    pause_on_captcha: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Run active Google Jobs discovery via scripts/google_jobs_search.py."""
    gmod = _load_google_jobs_module()
    return gmod.search_google_jobs(
        queries,
        backend=backend,
        headless=headless,
        pause_on_captcha=pause_on_captcha,
    )


def run_linkedin_jobs_discovery(
    queries: list[dict[str, Any]],
    backend: str = "auto",
    headless: bool = False,
    enrich_details: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Run LinkedIn Jobs discovery via scripts/linkedin_jobs_search.py."""
    try:
        lmod = _load_linkedin_jobs_module()
        return lmod.search_linkedin_jobs(
            queries,
            backend=backend,
            headless=headless,
            enrich_details=enrich_details,
        )
    except Exception as exc:
        return [], [f"LinkedIn discovery failed: {exc}"]


def run_naukri_jobs_discovery(
    queries: list[dict[str, Any]],
    include_recommended: bool = True,
    headless: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Run Naukri Recommended + Search Jobs discovery via scripts/naukri_jobs_search.py."""
    try:
        nmod = _load_naukri_jobs_module()
        return nmod.search_naukri_jobs(
            queries,
            include_recommended=include_recommended,
            headless=headless,
        )
    except Exception as exc:
        return [], [f"Naukri discovery failed: {exc}"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover SDE jobs actively from Google Jobs, LinkedIn, Naukri, direct portals, and the 600+ company registry.")
    parser.add_argument("--config", type=pathlib.Path, default=DEFAULT_CONFIG)
    parser.add_argument("--registry", type=pathlib.Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--source", choices=("google", "portals", "registry", "linkedin", "naukri", "all"), default="google")
    parser.add_argument("--google-backend", choices=("auto", "chrome", "serpapi"), default="auto")
    parser.add_argument("--linkedin-backend", choices=("auto", "guest", "chrome"), default="auto")
    parser.add_argument("--linkedin-url", default="", help="Optional pasted LinkedIn Jobs search or alert URL.")
    parser.add_argument("--no-naukri-recommended", action="store_true", help="Skip Naukri Recommended Jobs page when querying Naukri.")
    parser.add_argument("--google-query", default="", help="Override config with a single ad-hoc search query.")
    parser.add_argument("--google-location", default="", help="Location for --google-query (e.g. 'Bengaluru, India').")
    parser.add_argument("--days-ago", type=int, default=7, help="Recency window in days for --google-query.")
    parser.add_argument("--google-limit", type=int, default=25, help="Max listings to extract for --google-query.")
    parser.add_argument("--headless", action="store_true", help="Run Chrome headless (not recommended for Google Jobs/Naukri).")
    parser.add_argument("--limit-per-board", type=int, default=40)
    parser.add_argument("--companies", default="", help="Comma-separated company names from companies_registry.json (e.g. 'Uber,Microsoft,Groww,Flipkart,Myntra').")
    parser.add_argument("--registry-category", choices=("all", "big_tech", "product", "startup", "service"), default="all")
    parser.add_argument("--registry-companies", type=int, default=0, help="Scrape N companies from config/companies_registry.json (default: 60 when --source registry, 0 unless set in --source all).")
    parser.add_argument("--registry-offset", type=int, default=0)
    parser.add_argument("--priority-only", action="store_true", help="Restrict registry scraping to priority target companies (priority=true, native ATS first).")
    parser.add_argument("--native-ats-only", action="store_true", help="Restrict registry scraping to native ATS & first-party APIs (skip universal HTML sites).")
    parser.add_argument("--js-fallback", action="store_true", help="Enable Playwright JS rendering for client-rendered SPA career sites.")
    parser.add_argument("--google-fallback", action="store_true", help="Fall back to Google Jobs for companies whose SPA portal yields 0 jobs directly.")
    parser.add_argument("--catalog-portals", type=int, default=0, help="Optionally scan N extra portals from local config/career_pages_catalog.json.")
    parser.add_argument("--catalog-offset", type=int, default=0, help="Starting offset into local config/career_pages_catalog.json.")
    args = parser.parse_args()

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    all_jobs: list[dict[str, Any]] = []
    all_errors: list[str] = []

    if args.source in ("google", "all"):
        if args.source == "google" and args.companies.strip():
            # Company-targeted Google Jobs queries (keeps discovery strictly on Google Jobs!)
            base_q = args.google_query.strip() or "Senior Software Engineer Java Backend"
            base_loc = args.google_location.strip() or "India"
            queries = [
                {
                    "query": f"{base_q} {c.strip()}",
                    "location": base_loc,
                    "days_ago": args.days_ago,
                    "limit": min(args.google_limit, 15),
                }
                for c in args.companies.split(",")
                if c.strip()
            ]
        elif args.google_query.strip():
            queries = [
                {
                    "query": args.google_query.strip(),
                    "location": args.google_location.strip(),
                    "days_ago": args.days_ago,
                    "limit": args.google_limit,
                }
            ]
        else:
            queries = cfg.get("google_jobs_queries", [])
        g_jobs, g_err = run_google_jobs_discovery(
            queries,
            backend=args.google_backend,
            headless=args.headless,
        )
        all_jobs.extend(g_jobs)
        all_errors.extend(g_err)

    if args.source in ("linkedin", "all") or args.linkedin_url.strip():
        if args.linkedin_url.strip():
            li_queries = [
                {
                    "linkedin_url": args.linkedin_url.strip(),
                    "days_ago": args.days_ago,
                    "limit": args.google_limit,
                }
            ]
        elif args.google_query.strip():
            li_queries = [
                {
                    "query": args.google_query.strip(),
                    "location": args.google_location.strip() or "Bengaluru, India",
                    "days_ago": args.days_ago,
                    "limit": args.google_limit,
                }
            ]
        else:
            li_queries = cfg.get("linkedin_jobs_queries") or cfg.get("google_jobs_queries", [])[:3]
        li_jobs, li_err = run_linkedin_jobs_discovery(
            li_queries,
            backend=args.linkedin_backend,
            headless=args.headless,
        )
        all_jobs.extend(li_jobs)
        all_errors.extend(li_err)

    if args.source in ("naukri", "all"):
        if args.google_query.strip():
            nk_queries = [
                {
                    "query": args.google_query.strip(),
                    "location": args.google_location.strip() or "Bengaluru",
                    "experience_years": 4,
                    "days_ago": args.days_ago,
                    "limit": args.google_limit,
                }
            ]
        else:
            nk_queries = cfg.get("naukri_jobs_queries", [])
        nk_jobs, nk_err = run_naukri_jobs_discovery(
            nk_queries,
            include_recommended=not args.no_naukri_recommended,
            headless=args.headless,
        )
        all_jobs.extend(nk_jobs)
        all_errors.extend(nk_err)

    if args.source in ("portals", "all") and not args.companies.strip():
        p_jobs, p_err = discover_from_direct_portals(
            cfg,
            limit_per_board=args.limit_per_board,
            catalog_portals=args.catalog_portals,
            catalog_offset=args.catalog_offset,
        )
        all_jobs.extend(p_jobs)
        all_errors.extend(p_err)

    run_reg = (args.source == "registry") or (args.source != "google" and bool(args.companies.strip())) or (args.registry_companies > 0) or (args.source != "google" and args.priority_only)
    if run_reg and args.registry.exists():
        runner = _load_registry_runner()
        comp_filter = [c.strip() for c in args.companies.split(",") if c.strip()] if args.companies.strip() else None
        batch_n = args.registry_companies if args.registry_companies > 0 else 60
        r_jobs, r_report = runner.scrape_registry(
            args.registry,
            companies_filter=comp_filter,
            category=args.registry_category,
            priority_only=args.priority_only,
            native_ats_only=args.native_ats_only,
            keyword=args.google_query.strip() or "Software Engineer",
            location=args.google_location.strip() or "India",
            limit_per_company=min(args.limit_per_board, 25),
            max_companies=batch_n,
            offset=args.registry_offset,
            js_fallback=args.js_fallback,
            google_fallback=args.google_fallback,
            google_backend=args.google_backend,
        )
        all_jobs.extend(r_jobs)
        all_errors.extend(r_report.get("errors") or [])

    payload = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source": args.source,
        "google_backend": args.google_backend,
        "total_discovered": len(all_jobs),
        "warnings": all_errors,
        "jobs": all_jobs,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Stage 1] Total discovered: {len(all_jobs)} jobs -> {args.output}")


if __name__ == "__main__":
    main()
