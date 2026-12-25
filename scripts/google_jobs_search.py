#!/usr/bin/env python3
"""
Self-Contained Active Google Jobs Search Engine (Chrome/Playwright + Optional JSON API Backend).

Features:
  - Constructs accurate Google Jobs URLs (ibp=htl;jobs, hl=en, auto country gl=, date_posted chips, remote filter).
  - Unwraps Google redirect links (/url?q=...) into direct employer / ATS destination URLs.
  - Actively scrolls the Google Jobs left results rail to load up to --limit listings (beyond the first 10).
  - Clicks "Show full description" on every selected card so skill matching sees the entire JD.
  - Parses metadata pills (posted_at, salary, job_type) and extracts ALL "Apply on ..." links.
  - Uses an isolated Chrome profile (~/.sde_job_agent_chrome_profile) and NEVER bypasses CAPTCHAs or consent screens.
  - Optional `serpapi` backend (when SERPAPI_API_KEY env var is set) for headless/restricted environments.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import pathlib
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

COUNTRY_HINTS: dict[str, str] = {
    "india": "in",
    "bengaluru": "in",
    "bangalore": "in",
    "hyderabad": "in",
    "pune": "in",
    "mumbai": "in",
    "chennai": "in",
    "noida": "in",
    "gurgaon": "in",
    "gurugram": "in",
    "delhi": "in",
    "united states": "us",
    "usa": "us",
    "san francisco": "us",
    "new york": "us",
    "seattle": "us",
    "austin": "us",
    "united kingdom": "uk",
    "london": "uk",
    "germany": "de",
    "berlin": "de",
    "singapore": "sg",
    "canada": "ca",
    "toronto": "ca",
}

SALARY_RE = re.compile(r"(\$|₹|€|£|\bINR\b|\bUSD\b|\bLPA\b|a year|an hour|a month)", re.I)
POSTED_RE = re.compile(r"(\bago\b|\bposted\b|\btoday\b|\byesterday\b|\bjust now\b|\d+\s*(?:d|h|hr|hrs|day|days|hour|hours|week|weeks)\b)", re.I)
JOB_TYPE_RE = re.compile(r"\b(full[- ]?time|part[- ]?time|contract|contractor|temporary|internship|remote|hybrid|on[- ]?site)\b", re.I)


def infer_country_code(location: str) -> str:
    loc_l = (location or "").lower()
    for hint, code in COUNTRY_HINTS.items():
        if hint in loc_l:
            return code
    return ""


def build_google_jobs_url(
    query: str,
    location: str = "",
    days_ago: int = 7,
    country_code: str = "",
    remote_only: bool = False,
) -> str:
    """Build a canonical Google Jobs search URL with English locale, country hint, and freshness chips."""
    term = f"{query} {location}".strip()
    params: dict[str, str] = {
        "q": term,
        "ibp": "htl;jobs",
        "hl": "en",
    }
    gl = (country_code or infer_country_code(location)).strip().lower()
    if gl:
        params["gl"] = gl

    url = "https://www.google.com/search?" + urllib.parse.urlencode(params)

    chips: list[str] = []
    if days_ago and days_ago > 0:
        if days_ago <= 1:
            chips.append("date_posted:today")
        elif days_ago <= 3:
            chips.append("date_posted:3days")
        elif days_ago <= 7:
            chips.append("date_posted:week")
        elif days_ago <= 30:
            chips.append("date_posted:month")
    if remote_only or "remote" in (query or "").lower():
        chips.append("work_from_home:1")

    if chips:
        url += "#htivrt=jobs&htichips=" + ",".join(chips)
    return url


def unwrap_google_redirect(href: str) -> str:
    """Unwrap Google /url?q=<target> or /url?url=<target> links to clean destination URLs."""
    raw = (href or "").strip()
    if not raw:
        return ""
    if raw.startswith("/url?"):
        raw = "https://www.google.com" + raw
    parsed = urllib.parse.urlparse(raw)
    if "google." in (parsed.netloc or "").lower() and parsed.path == "/url":
        qs = urllib.parse.parse_qs(parsed.query)
        target = (qs.get("q") or qs.get("url") or [""])[0].strip()
        if target.startswith(("http://", "https://")):
            return target
    return raw


def parse_metadata_pills(pills: list[str]) -> dict[str, str]:
    """Extract posted_at, salary, and job_type from Google Jobs detail metadata badges."""
    posted_at = ""
    salary = ""
    job_type = ""
    for raw in pills:
        text = re.sub(r"\s+", " ", (raw or "").replace("\u2013", "-")).strip()
        if not text:
            continue
        if not posted_at and POSTED_RE.search(text):
            posted_at = text
        elif not salary and SALARY_RE.search(text):
            salary = text
        elif not job_type and JOB_TYPE_RE.search(text):
            job_type = text
    return {"posted_at": posted_at, "salary": salary, "job_type": job_type}


def extract_apply_links_from_anchors(anchors: list[tuple[str, str]]) -> list[dict[str, str]]:
    """Filter and normalize (href, label) anchor pairs from a Google Jobs detail panel."""
    seen: set[str] = set()
    links: list[dict[str, str]] = []
    for raw_href, raw_label in anchors:
        url = unwrap_google_redirect(raw_href)
        if not url.startswith(("http://", "https://")):
            continue
        parsed = urllib.parse.urlparse(url)
        host = (parsed.netloc or "").lower()
        path = (parsed.path or "").lower()
        # Drop internal Google navigation/search/support links (keep Google's own direct careers site)
        if "google." in host and not (host == "careers.google.com" or "/about/careers" in path):
            continue
        if any(skip in host for skip in ("accounts.", "policies.", "support.google", "maps.google")):
            continue

        label = re.sub(r"\s+", " ", (raw_label or "").strip())
        platform = label.split("Apply on ", 1)[-1].strip() if "Apply on " in label else (label or host)
        looks_like_apply = (
            "apply" in label.lower()
            or any(
                hint in host or hint in path
                for hint in (
                    "myworkdayjobs", "greenhouse", "lever.co", "ashbyhq", "smartrecruiters",
                    "bullhornstaffing", "icims", "oraclecloud", "bamboohr", "workable",
                    "linkedin.com/jobs", "naukri.com", "indeed.com", "instahyre.com", "wellfound.com",
                    "career", "jobs", "apply", "job",
                )
            )
        )
        if looks_like_apply and url not in seen:
            seen.add(url)
            links.append({"url": url, "platform": platform})
    return links


def _click_expand_description(panel: Any) -> None:
    expand_selectors = [
        "button[aria-label*='description' i]",
        "button[aria-label*='Show full' i]",
        "[class='atHusc']",
        "button:has-text('Show full description')",
        "span:has-text('Show full description')",
    ]
    for sel in expand_selectors:
        try:
            btn = panel.query_selector(sel)
            if btn and btn.is_visible():
                btn.click(timeout=1500)
                time.sleep(0.25)
                return
        except Exception:
            continue


def _scroll_job_list(page: Any, target_count: int) -> list[Any]:
    """Scroll the Google Jobs left rail until target_count cards are loaded or the rail stops growing."""
    card_selector = (
        "li.iFjolb, div[role='treeitem'], li[data-encoded-docid], "
        "div.PwjeAc, div.EimVGf, a[href*='#htidocid=']"
    )
    prev_len = 0
    stagnant_rounds = 0
    for _ in range(10):
        cards = page.query_selector_all(card_selector)
        if len(cards) >= target_count:
            return cards
        if len(cards) == prev_len:
            stagnant_rounds += 1
            if stagnant_rounds >= 2:
                return cards
        else:
            stagnant_rounds = 0
            prev_len = len(cards)
        if cards:
            try:
                cards[-1].scroll_into_view_if_needed(timeout=2000)
            except Exception:
                pass
        try:
            page.mouse.wheel(0, 1200)
        except Exception:
            pass
        time.sleep(random.uniform(0.8, 1.4))
    return page.query_selector_all(card_selector)


def scrape_google_jobs_chrome(
    queries: list[dict[str, Any]],
    headless: bool = False,
    pause_on_captcha: bool = True,
    cdp_port: int = 9222,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Actively search Google Jobs in Chrome via Playwright (attaches to live CDP Chrome on port 9222
    if already open, otherwise launches isolated Chrome / Playwright Chromium — never Microsoft Edge).
    Pauses cleanly for human completion on any consent/CAPTCHA gate (never bypasses).
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        msg = (
            "Playwright is not installed. Run `python scripts/setup.py --install-browser` "
            "(or `pip install -r requirements.txt && playwright install chromium`) to enable active Chrome Google Jobs search."
        )
        print(f"[Google Jobs | Chrome] SKIP: {msg}", flush=True)
        return [], [msg]

    collected: list[dict[str, Any]] = []
    errors: list[str] = []
    ISOLATED_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)

    def _cdp_available() -> bool:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"http://127.0.0.1:{cdp_port}/json/version", timeout=1.0) as r:
                if r.status == 200:
                    banner = str(json.loads(r.read().decode("utf-8", errors="replace")).get("Browser") or "").lower()
                    return "edg/" not in banner
        except Exception:
            pass
        return False

    try:
        with sync_playwright() as pw:
            attached_browser = None
            if not headless and _cdp_available() and hasattr(pw.chromium, "connect_over_cdp"):
                attached_browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
                context = attached_browser.contexts[0] if attached_browser.contexts else attached_browser.new_context(viewport={"width": 1440, "height": 900}, locale="en-US")
                page = context.new_page()
            else:
                try:
                    context = pw.chromium.launch_persistent_context(
                        user_data_dir=str(ISOLATED_CHROME_PROFILE),
                        channel="chrome",
                        headless=headless,
                        viewport={"width": 1440, "height": 900},
                        locale="en-US",
                    )
                except Exception:
                    context = pw.chromium.launch_persistent_context(
                        user_data_dir=str(ISOLATED_CHROME_PROFILE),
                        headless=headless,
                        viewport={"width": 1440, "height": 900},
                        locale="en-US",
                    )
                page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(12000)

            for q in queries:
                query_text = str(q.get("query", "")).strip()
                location = str(q.get("location", "")).strip()
                days_ago = int(q.get("days_ago", 7))
                limit = int(q.get("limit", 25))
                remote_only = bool(q.get("remote_only", False))
                url = build_google_jobs_url(
                    query=query_text,
                    location=location,
                    days_ago=days_ago,
                    country_code=str(q.get("country_code", "")),
                    remote_only=remote_only,
                )

                print(f"[Google Jobs | Chrome] Searching: '{query_text}' ({location or 'Any'}) -> {url}", flush=True)
                page.goto(url, wait_until="domcontentloaded")
                time.sleep(random.uniform(2.0, 3.0))

                cur_url = (getattr(page, "url", "") or "").lower()
                body_text = (page.inner_text("body") or "").lower()
                has_recaptcha_iframe = False
                try:
                    has_recaptcha_iframe = page.locator("iframe[src*='recaptcha'], iframe[title*='recaptcha' i]").count() > 0
                except Exception:
                    pass
                is_gate = (
                    "/sorry/" in cur_url
                    or "consent.google." in cur_url
                    or has_recaptcha_iframe
                    or any(
                        gate in body_text
                        for gate in ("unusual traffic from your computer", "not a robot", "before you continue to google")
                    )
                )
                if is_gate:
                    if not headless and pause_on_captcha and sys.stdin.isatty():
                        print("[Google Jobs | Chrome] Consent or CAPTCHA page detected in Chrome.")
                        input("Complete it manually in the open Chrome window, then press ENTER to continue (or Ctrl+C to stop)...")
                        time.sleep(2.0)
                    else:
                        msg = f"Consent/CAPTCHA gate encountered for '{query_text}' — stopping Chrome Google Jobs search cleanly."
                        errors.append(msg)
                        print(f"[Google Jobs | Chrome] BLOCKED: {msg}", flush=True)
                        break

                cards = _scroll_job_list(page, target_count=limit)
                seen_keys: set[tuple[str, str]] = set()
                prev_panel_title = ""
                count = 0

                for card in cards:
                    if count >= limit:
                        break
                    try:
                        card.scroll_into_view_if_needed(timeout=2500)
                        card.click(timeout=3000)
                    except Exception:
                        continue

                    # Wait briefly for right-hand detail panel to update past the previous job's title
                    panel = None
                    title = ""
                    for _ in range(6):
                        time.sleep(0.3)
                        panel = (
                            page.query_selector("#tl_ditc")
                            or page.query_selector("div[data-share-url]")
                            or page.query_selector("div[role='main']")
                            or page
                        )
                        title_el = panel.query_selector("h2.KLsYvd, h1.LZAQDf, h1, h2")
                        cand_title = title_el.inner_text().strip() if title_el else ""
                        if cand_title and cand_title != prev_panel_title:
                            title = cand_title
                            break
                        title = cand_title

                    if panel is None:
                        continue
                    _click_expand_description(panel)

                    comp_el = panel.query_selector(".nJlQNd.sMzDkb, [class*='vNEEBe'], .a3jPc, .nJlQNd")
                    company = comp_el.inner_text().strip() if comp_el else ""

                    if not title or not company:
                        continue
                    prev_panel_title = title
                    card_key = (company.lower(), title.lower())
                    if card_key in seen_keys:
                        continue

                    # Extract actual job location from header metadata when present
                    loc_els = panel.query_selector_all(".sMzDkb, [class*='Qk80Jf'], .pwO9Dc")
                    loc_candidates = [el.inner_text().strip() for el in loc_els if el.inner_text().strip() and el.inner_text().strip() != company]
                    detected_loc = loc_candidates[0] if loc_candidates else location

                    pill_els = panel.query_selector_all("div.I2Cbhb, span.LL4CDc, div.ocResc")
                    meta = parse_metadata_pills([el.inner_text().strip() for el in pill_els])

                    desc_el = panel.query_selector("[class*='HBvzbc'], .YgLbBe, .NgUYpe, .HKW7df")
                    desc = desc_el.inner_text().strip() if desc_el else ""

                    # Expand any collapsed "More options" apply list so direct employer career links surface
                    for more_sel in ("button:has-text('More options')", "span:has-text('More options')", "button[aria-label*='more apply' i]"):
                        try:
                            mbtn = panel.query_selector(more_sel)
                            if mbtn and mbtn.is_visible():
                                mbtn.click(timeout=1200)
                                time.sleep(0.25)
                                break
                        except Exception:
                            continue

                    anchors: list[tuple[str, str]] = []
                    for a in panel.query_selector_all("a[href], a[data-url], [data-apply-url]"):
                        href = (
                            a.get_attribute("href")
                            or a.get_attribute("data-url")
                            or a.get_attribute("data-apply-url")
                            or ""
                        )
                        label = (a.inner_text() or a.get_attribute("aria-label") or a.get_attribute("title") or "").strip()
                        anchors.append((href, label))
                    apply_links = extract_apply_links_from_anchors(anchors)

                    if apply_links:
                        seen_keys.add(card_key)
                        collected.append(
                            {
                                "title": title,
                                "company": company,
                                "location": detected_loc,
                                "description": desc,
                                "posted_at": meta["posted_at"],
                                "salary": meta["salary"],
                                "job_type": meta["job_type"],
                                "application_links": apply_links,
                                "source": f"google_jobs_chrome:{query_text}",
                            }
                        )
                        count += 1

                print(f"[Google Jobs | Chrome] Extracted {count} jobs for '{query_text}' ({location or 'Any'})", flush=True)
                time.sleep(random.uniform(2.5, 4.0))

            if attached_browser is not None:
                try:
                    page.close()
                except Exception:
                    pass
                attached_browser.close()
            else:
                context.close()
    except Exception as exc:
        msg = f"Google Jobs Chrome Playwright error: {exc}"
        errors.append(msg)
        print(f"[Google Jobs | Chrome] WARN: {msg}", flush=True)

    return collected, errors


def search_google_jobs_serpapi(queries: list[dict[str, Any]], api_key: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Optional structured Google Jobs JSON search via SerpApi when SERPAPI_API_KEY is configured."""
    collected: list[dict[str, Any]] = []
    errors: list[str] = []

    for q in queries:
        query_text = str(q.get("query", "")).strip()
        location = str(q.get("location", "")).strip()
        days_ago = int(q.get("days_ago", 7))
        limit = int(q.get("limit", 25))

        params: dict[str, str] = {
            "engine": "google_jobs",
            "q": query_text,
            "hl": "en",
            "api_key": api_key,
        }
        if location:
            params["location"] = location
        gl = str(q.get("country_code") or infer_country_code(location)).strip().lower()
        if gl:
            params["gl"] = gl
        if days_ago <= 1:
            params["chips"] = "date_posted:today"
        elif days_ago <= 3:
            params["chips"] = "date_posted:3days"
        elif days_ago <= 7:
            params["chips"] = "date_posted:week"

        url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                payload = json.loads(raw.decode("utf-8", errors="replace"))

            count = 0
            for item in (payload.get("jobs_results") or [])[:limit]:
                anchors = [
                    (str(opt.get("link") or ""), str(opt.get("title") or ""))
                    for opt in (item.get("apply_options") or [])
                    if isinstance(opt, dict)
                ]
                apply_links = extract_apply_links_from_anchors(anchors)
                if not apply_links and item.get("share_link"):
                    apply_links = extract_apply_links_from_anchors([(str(item["share_link"]), "Apply")])
                exts = item.get("detected_extensions") or {}
                if item.get("title") and item.get("company_name") and apply_links:
                    collected.append(
                        {
                            "title": item.get("title", ""),
                            "company": item.get("company_name", ""),
                            "location": item.get("location") or location,
                            "description": item.get("description", ""),
                            "posted_at": str(exts.get("posted_at") or ""),
                            "salary": str(exts.get("salary") or ""),
                            "job_type": str(exts.get("schedule_type") or ""),
                            "application_links": apply_links,
                            "source": f"google_jobs_serpapi:{query_text}",
                        }
                    )
                    count += 1
            print(f"[Google Jobs | SerpApi] Extracted {count} jobs for '{query_text}' ({location or 'Any'})", flush=True)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, Exception) as exc:
            msg = f"Google Jobs SerpApi '{query_text}' failed: {exc}"
            errors.append(msg)
            print(f"[Google Jobs | SerpApi] WARN: {msg}", flush=True)

    return collected, errors


def search_google_jobs(
    queries: list[dict[str, Any]],
    backend: str = "auto",
    headless: bool = False,
    pause_on_captcha: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Active Google Jobs search dispatcher:
      - chrome  : Live Chrome/Playwright search in an isolated browser profile.
      - serpapi : Structured Google Jobs JSON API using SERPAPI_API_KEY env var.
      - auto    : Runs Chrome/Playwright first; falls back to SerpApi if Chrome/Playwright is unavailable and SERPAPI_API_KEY is set.
    """
    api_key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if backend == "serpapi":
        if not api_key:
            msg = "SERPAPI_API_KEY environment variable is not set."
            print(f"[Google Jobs | SerpApi] SKIP: {msg}", flush=True)
            return [], [msg]
        return search_google_jobs_serpapi(queries, api_key)

    if backend == "chrome":
        return scrape_google_jobs_chrome(queries, headless=headless, pause_on_captcha=pause_on_captcha)

    # backend == "auto"
    jobs, errs = scrape_google_jobs_chrome(queries, headless=headless, pause_on_captcha=pause_on_captcha)
    if not jobs and api_key:
        print("[Google Jobs | Auto] Chrome returned 0 jobs; falling back to SERPAPI_API_KEY Google Jobs JSON API...", flush=True)
        s_jobs, s_errs = search_google_jobs_serpapi(queries, api_key)
        return s_jobs, errs + s_errs
    return jobs, errs


def main() -> None:
    parser = argparse.ArgumentParser(description="Actively search Google Jobs and extract direct employer/ATS links.")
    parser.add_argument("--query", required=True, help="Job search query (e.g. 'Senior Java Backend Engineer').")
    parser.add_argument("--location", default="", help="Location (e.g. 'Bengaluru, India').")
    parser.add_argument("--days-ago", type=int, default=7, help="Recency filter in days (1, 3, 7, 30).")
    parser.add_argument("--limit", type=int, default=25, help="Maximum jobs to extract.")
    parser.add_argument("--remote-only", action="store_true")
    parser.add_argument("--backend", choices=("auto", "chrome", "serpapi"), default="auto")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--output", type=pathlib.Path, default=None)
    args = parser.parse_args()

    q = {
        "query": args.query,
        "location": args.location,
        "days_ago": args.days_ago,
        "limit": args.limit,
        "remote_only": args.remote_only,
    }
    jobs, warnings = search_google_jobs([q], backend=args.backend, headless=args.headless)
    result = {"total": len(jobs), "warnings": warnings, "jobs": jobs}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[Google Jobs] Wrote {len(jobs)} jobs -> {args.output}")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
