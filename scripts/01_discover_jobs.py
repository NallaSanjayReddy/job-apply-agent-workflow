#!/usr/bin/env python3
"""
Stage 1: Self-Contained Multi-Source Job Discovery

Sources (--source):
  portals : Queries public read-only direct company career portal JSON APIs
            (Greenhouse, Lever, Ashby, Workday CXS, SmartRecruiters, Amazon Jobs)
            concurrently using Python 3 stdlib only (zero CAPTCHA, zero login).
  google  : Scrapes Google Jobs directly in an isolated visible Chrome profile via
            Playwright, pausing cleanly on consent/CAPTCHA gates (never bypasses).
  all     : Runs Google Jobs (when Playwright is available) + all direct portals.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import gzip
import html
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "search_queries.json"
DEFAULT_OUTPUT = ROOT / "data" / "raw" / "discovered_jobs.json"
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SDE-Job-Agent-Workflow/1.0"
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
    for item in (data.get("jobs") or [])[:limit_per_board]:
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
    return jobs


def fetch_lever(slug: str, limit_per_board: int) -> list[dict[str, Any]]:
    url = f"https://api.lever.co/v0/postings/{urllib.parse.quote(slug)}?mode=json"
    data = http_json(url)
    if not isinstance(data, list):
        return []
    jobs: list[dict[str, Any]] = []
    for item in data[:limit_per_board]:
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
    return jobs


def fetch_ashby(slug: str, limit_per_board: int) -> list[dict[str, Any]]:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(slug)}"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobs") or [])[:limit_per_board]:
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
    return jobs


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


def discover_from_direct_portals(cfg: dict[str, Any], limit_per_board: int) -> tuple[list[dict[str, Any]], list[str]]:
    portals = cfg.get("direct_career_portals", {})
    collected: list[dict[str, Any]] = []
    errors: list[str] = []

    work_items: list[tuple[str, Any]] = []
    for slug in portals.get("greenhouse", []):
        work_items.append((f"greenhouse:{slug}", lambda s=slug: fetch_greenhouse(s, limit_per_board)))
    for slug in portals.get("lever", []):
        work_items.append((f"lever:{slug}", lambda s=slug: fetch_lever(s, limit_per_board)))
    for slug in portals.get("ashby", []):
        work_items.append((f"ashby:{slug}", lambda s=slug: fetch_ashby(s, limit_per_board)))
    for slug in portals.get("smartrecruiters", []):
        work_items.append((f"smartrecruiters:{slug}", lambda s=slug: fetch_smartrecruiters(s, limit_per_board)))
    for wspec in portals.get("workday", []):
        label = f"workday:{wspec.get('company', wspec.get('tenant'))}"
        work_items.append((label, lambda sp=wspec: fetch_workday(sp, limit_per_board)))
    for aspec in portals.get("amazon_queries", []):
        label = f"amazon:{aspec.get('city', 'all')}"
        work_items.append((label, lambda sp=aspec: fetch_amazon(sp)))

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


def run_chrome_google_scraper(
    queries: list[dict[str, Any]],
    headless: bool = False,
    pause_on_captcha: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Native Playwright + Chrome Google Jobs scraper using an ISOLATED browser profile.
    Respects CAPTCHA/consent gates: if detected, pauses for manual human action or stops cleanly.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        msg = (
            "Playwright is not installed in this Python environment. "
            "Install with: pip install playwright && playwright install chromium"
        )
        print(f"[Stage 1 | Google Chrome] SKIP: {msg}", flush=True)
        return [], [msg]

    collected: list[dict[str, Any]] = []
    errors: list[str] = []
    ISOLATED_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as pw:
            try:
                context = pw.chromium.launch_persistent_context(
                    user_data_dir=str(ISOLATED_CHROME_PROFILE),
                    channel="chrome",
                    headless=headless,
                    viewport={"width": 1440, "height": 900},
                )
            except Exception:
                context = pw.chromium.launch_persistent_context(
                    user_data_dir=str(ISOLATED_CHROME_PROFILE),
                    headless=headless,
                    viewport={"width": 1440, "height": 900},
                )

            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(12000)

            for q in queries:
                term = f"{q['query']} {q.get('location', '')}".strip()
                limit = int(q.get("limit", 25))
                encoded = urllib.parse.quote_plus(term)
                url = f"https://www.google.com/search?q={encoded}&ibp=htl;jobs"
                if int(q.get("days_ago", 7)) <= 3:
                    url += "#htichips=date_posted:3days"
                elif int(q.get("days_ago", 7)) <= 7:
                    url += "#htichips=date_posted:week"

                print(f"[Stage 1 | Google Chrome] Opening: {url}", flush=True)
                page.goto(url, wait_until="domcontentloaded")
                time.sleep(2.5)

                body_text = (page.inner_text("body") or "").lower()
                if any(gate in body_text for gate in ("unusual traffic", "not a robot", "recaptcha", "before you continue to google")):
                    if not headless and pause_on_captcha and sys.stdin.isatty():
                        print("[Stage 1 | Google Chrome] Consent/CAPTCHA page detected in Chrome.")
                        input("Complete it manually in Chrome, then press ENTER to continue (or Ctrl+C to stop)...")
                        time.sleep(2.0)
                    else:
                        msg = f"CAPTCHA or consent gate encountered for '{term}' — stopping Google scrape cleanly."
                        errors.append(msg)
                        print(f"[Stage 1 | Google Chrome] BLOCKED: {msg}", flush=True)
                        break

                cards = page.query_selector_all("li.iFjolb, div[role='treeitem'], li[data-encoded-docid], ul > li")
                seen_titles: set[str] = set()
                count = 0
                for card in cards:
                    if count >= limit:
                        break
                    try:
                        card.scroll_into_view_if_needed()
                        card.click(timeout=3000)
                        time.sleep(0.8)
                    except Exception:
                        continue

                    panel = page.query_selector("#tl_ditc") or page.query_selector("div[role='main']") or page
                    title_el = panel.query_selector("h2.KLsYvd, h1, h2")
                    title = title_el.inner_text().strip() if title_el else ""
                    if not title or title.lower() in seen_titles:
                        continue

                    comp_el = panel.query_selector(".nJlQNd.sMzDkb, [class*='vNEEBe']")
                    company = comp_el.inner_text().strip() if comp_el else ""

                    desc_el = panel.query_selector("[class*='HBvzbc'], .YgLbBe")
                    desc = desc_el.inner_text().strip() if desc_el else ""

                    link_els = panel.query_selector_all("a[href^='http']")
                    apply_links = []
                    for a in link_els:
                        href = a.get_attribute("href") or ""
                        label = (a.inner_text() or "").strip()
                        if href and "google.com/search" not in href and ("apply" in label.lower() or "careers" in href.lower()):
                            apply_links.append({"url": href, "platform": label})

                    if title and company and apply_links:
                        seen_titles.add(title.lower())
                        collected.append(
                            {
                                "title": title,
                                "company": company,
                                "location": q.get("location", ""),
                                "description": desc,
                                "application_links": apply_links,
                                "source": f"google_jobs_chrome:{q['query']}",
                            }
                        )
                        count += 1

                print(f"[Stage 1 | Google Chrome] Extracted {count} jobs for '{term}'", flush=True)
                time.sleep(3.0)

            context.close()
    except Exception as exc:
        msg = f"Google Chrome Playwright error: {exc}"
        errors.append(msg)
        print(f"[Stage 1 | Google Chrome] WARN: {msg}", flush=True)

    return collected, errors


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover SDE jobs from direct company portals and/or Google Jobs.")
    parser.add_argument("--config", type=pathlib.Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--source", choices=("portals", "google", "all"), default="all")
    parser.add_argument("--headless", action="store_true", help="Run Chrome headless (not recommended for Google Jobs).")
    parser.add_argument("--limit-per-board", type=int, default=40)
    args = parser.parse_args()

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    all_jobs: list[dict[str, Any]] = []
    all_errors: list[str] = []

    if args.source in ("google", "all"):
        g_jobs, g_err = run_chrome_google_scraper(cfg.get("google_jobs_queries", []), headless=args.headless)
        all_jobs.extend(g_jobs)
        all_errors.extend(g_err)

    if args.source in ("portals", "all"):
        p_jobs, p_err = discover_from_direct_portals(cfg, limit_per_board=args.limit_per_board)
        all_jobs.extend(p_jobs)
        all_errors.extend(p_err)

    payload = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "source": args.source,
        "total_discovered": len(all_jobs),
        "warnings": all_errors,
        "jobs": all_jobs,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Stage 1] Total discovered: {len(all_jobs)} jobs -> {args.output}")


if __name__ == "__main__":
    main()
