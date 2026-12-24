#!/usr/bin/env python3
"""
Self-Contained LinkedIn Jobs Discovery Engine (`scripts/linkedin_jobs_search.py`).

Two clean, user-sanctioned backends (zero credential storage, zero CAPTCHA bypass):
  1. `guest` (default primary — Python stdlib only, zero login required):
     - Queries LinkedIn's public read-only job-search guest pages
       (`https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search`) and public
       job detail cards (`.../jobPosting/<id>`), supporting keyword, location, recency (`f_TPR`),
       company filter IDs (`f_C`), OR any pasted LinkedIn Jobs search/alert URL!
     - Unwraps LinkedIn `/redir/redirect?url=...` links so direct employer/ATS career URLs
       (Workday, Greenhouse, Lever, Ashby, etc.) are extracted alongside the LinkedIn posting URL.
  2. `chrome` (Playwright persistent isolated Chrome / live CDP port 9222):
     - Opens LinkedIn Jobs search (or your saved LinkedIn Job Alert URL) in visible isolated Chrome
       (`~/.sde_job_agent_chrome_profile`), pauses cleanly if login/CAPTCHA appears, scrolls job
       cards, and extracts titles, companies, locations, descriptions, Easy Apply flags & external URLs.

Usage:
  python scripts/linkedin_jobs_search.py --query "Senior Java Spring Boot Engineer" --location "Bengaluru, India" --days-ago 7 --limit 25
  python scripts/linkedin_jobs_search.py --linkedin-url "https://www.linkedin.com/jobs/search/?keywords=java&geoId=102713980" --limit 30
"""

from __future__ import annotations

import argparse
import concurrent.futures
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
DEFAULT_OUT = ROOT / "data" / "raw" / "linkedin_jobs.json"
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")

# Public guest HTML patterns
CARD_SPLIT_RE = re.compile(r"<li\b[^>]*>(.*?)</li>", re.I | re.S)
JOB_URN_RE = re.compile(r"data-entity-urn=['\"]urn:li:jobPosting:(\d+)['\"]", re.I)
JOB_LINK_RE = re.compile(r"href=['\"](https?://[^'\"]*linkedin\.com/jobs/view/[^'\"?#]+)", re.I)
TITLE_RE = re.compile(r"<h3[^>]*base-search-card__title[^>]*>(.*?)</h3>", re.I | re.S)
COMPANY_RE = re.compile(r"<h4[^>]*base-search-card__subtitle[^>]*>(.*?)</h4>", re.I | re.S)
LOCATION_RE = re.compile(r"<span[^>]*job-search-card__location[^>]*>(.*?)</span>", re.I | re.S)
DATE_RE = re.compile(r"<time[^>]*datetime=['\"]([^'\"]+)['\"][^>]*>(.*?)</time>", re.I | re.S)

DETAIL_DESC_RE = re.compile(r"<div[^>]*show-more-less-html__markup[^>]*>(.*?)</div>", re.I | re.S)
DETAIL_APPLY_CODE_RE = re.compile(r"<code[^>]*id=['\"]applyUrl['\"][^>]*>\s*<!--\s*\"([^\"]+)\"\s*-->", re.I | re.S)
DETAIL_APPLY_A_RE = re.compile(r"<a[^>]*apply-button[^>]*href=['\"]([^'\"]+)['\"]", re.I | re.S)


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    cleaned = TAG_RE.sub(" ", html.unescape(cleaned))
    return WS_RE.sub(" ", cleaned).strip()


def unwrap_linkedin_redirect(url: str) -> str:
    """Unwrap LinkedIn `/redir/redirect?url=...` or `externalApply` redirect URLs to the direct company ATS URL."""
    raw = html.unescape((url or "").strip())
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    if "linkedin.com" in (parsed.netloc or "").lower() and ("redir" in parsed.path.lower() or "externalapply" in parsed.path.lower()):
        qs = urllib.parse.parse_qs(parsed.query)
        for k in ("url", "session_redirect", "dest"):
            vals = qs.get(k)
            if vals and vals[0].startswith(("http://", "https://")):
                return urllib.parse.unquote(vals[0]).strip()
    return raw


def build_linkedin_guest_search_url(
    *,
    query: str = "",
    location: str = "",
    days_ago: int = 7,
    start: int = 0,
    linkedin_url: str = "",
    remote_only: bool = False,
) -> str:
    """Build the public LinkedIn guest jobs search API URL from parameters OR a pasted LinkedIn search URL."""
    params: dict[str, str] = {}
    if linkedin_url.strip():
        parsed = urllib.parse.urlparse(linkedin_url.strip())
        qs = urllib.parse.parse_qs(parsed.query)
        for k in ("keywords", "location", "geoId", "f_TPR", "f_C", "f_E", "f_WT", "f_JT", "sortBy"):
            if qs.get(k):
                params[k] = qs[k][0]
    if query.strip():
        params["keywords"] = query.strip()
    if location.strip() and "geoId" not in params:
        params["location"] = location.strip()
    if days_ago and days_ago > 0 and "f_TPR" not in params:
        params["f_TPR"] = f"r{int(days_ago) * 86400}"
    if remote_only and "f_WT" not in params:
        params["f_WT"] = "2"
    params["start"] = str(max(0, int(start)))
    return f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?{urllib.parse.urlencode(params)}"


def build_linkedin_web_search_url(
    *,
    query: str = "",
    location: str = "",
    days_ago: int = 7,
    linkedin_url: str = "",
    remote_only: bool = False,
) -> str:
    if linkedin_url.strip():
        return linkedin_url.strip()
    params: dict[str, str] = {}
    if query.strip():
        params["keywords"] = query.strip()
    if location.strip():
        params["location"] = location.strip()
    if days_ago and days_ago > 0:
        params["f_TPR"] = f"r{int(days_ago) * 86400}"
    if remote_only:
        params["f_WT"] = "2"
    return f"https://www.linkedin.com/jobs/search/?{urllib.parse.urlencode(params)}"


def _http_get_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", errors="replace")


def parse_linkedin_guest_cards(html_text: str, source_tag: str = "linkedin_guest") -> list[dict[str, Any]]:
    """Parse LinkedIn public guest search HTML `<li>` cards into normalized job dicts."""
    jobs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for m in CARD_SPLIT_RE.finditer(html_text or ""):
        card = m.group(1)
        m_title = TITLE_RE.search(card)
        m_comp = COMPANY_RE.search(card)
        if not m_title or not m_comp:
            continue
        title = strip_html(m_title.group(1))
        company = strip_html(m_comp.group(1))
        if not title or not company:
            continue

        m_urn = JOB_URN_RE.search(card)
        m_link = JOB_LINK_RE.search(card)
        job_id = m_urn.group(1) if m_urn else ""
        if not job_id and m_link:
            m_id = re.search(r"-(\d+)(?:/|$)", m_link.group(1)) or re.search(r"/view/(\d+)", m_link.group(1))
            if m_id:
                job_id = m_id.group(1)

        li_url = f"https://www.linkedin.com/jobs/view/{job_id}" if job_id else (m_link.group(1).strip() if m_link else "")
        if not li_url:
            continue
        dedupe = job_id or li_url
        if dedupe in seen_ids:
            continue
        seen_ids.add(dedupe)

        m_loc = LOCATION_RE.search(card)
        m_date = DATE_RE.search(card)
        location = strip_html(m_loc.group(1)) if m_loc else ""
        posted = m_date.group(1).strip() if m_date else ""

        jobs.append(
            {
                "job_id": job_id,
                "title": title,
                "company": company,
                "location": location,
                "description": "",
                "posted_at": posted,
                "apply_url": li_url,
                "application_links": [{"url": li_url, "platform": "LinkedIn"}],
                "easy_apply": False,
                "source": source_tag,
            }
        )
    return jobs


def parse_linkedin_guest_detail(detail_html: str) -> dict[str, Any]:
    """Extract full JD description, direct external employer/ATS apply URL, and Easy Apply flag from guest detail HTML."""
    desc = ""
    m_desc = DETAIL_DESC_RE.search(detail_html or "")
    if m_desc:
        desc = strip_html(m_desc.group(1))[:8000]

    external_url = ""
    m_code = DETAIL_APPLY_CODE_RE.search(detail_html or "")
    if m_code:
        cand = unwrap_linkedin_redirect(m_code.group(1))
        if cand.startswith(("http://", "https://")) and "linkedin.com" not in urllib.parse.urlparse(cand).netloc.lower():
            external_url = cand

    if not external_url:
        m_a = DETAIL_APPLY_A_RE.search(detail_html or "")
        if m_a:
            cand = unwrap_linkedin_redirect(m_a.group(1))
            if cand.startswith(("http://", "https://")) and "linkedin.com" not in urllib.parse.urlparse(cand).netloc.lower():
                external_url = cand

    low = (detail_html or "").lower()
    easy_apply = (not external_url) and (
        "easy apply" in low or "apply-button--default" in low or "apply-link-onsite" in low
    )
    return {"description": desc, "external_apply_url": external_url, "easy_apply": easy_apply}


def scrape_linkedin_guest(
    queries: list[dict[str, Any]],
    *,
    enrich_details: bool = True,
    max_detail_workers: int = 4,
    timeout: int = 12,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Query LinkedIn's public read-only guest job pages (stdlib only, zero login)."""
    all_jobs: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_urls: set[str] = set()

    for qspec in queries:
        q = str(qspec.get("query") or "").strip()
        loc = str(qspec.get("location") or "").strip()
        days = int(qspec.get("days_ago") or 7)
        limit = int(qspec.get("limit") or 20)
        li_url = str(qspec.get("linkedin_url") or "").strip()
        remote_only = bool(qspec.get("remote_only", False))
        label = q or (li_url[:50] if li_url else "LinkedIn")

        collected_q: list[dict[str, Any]] = []
        for start in range(0, min(limit, 75), 25):
            api_url = build_linkedin_guest_search_url(
                query=q,
                location=loc,
                days_ago=days,
                start=start,
                linkedin_url=li_url,
                remote_only=remote_only,
            )
            try:
                page_html = _http_get_text(api_url, timeout=timeout)
                batch = parse_linkedin_guest_cards(page_html, source_tag=f"linkedin_guest:{label[:32]}")
                if not batch:
                    break
                for j in batch:
                    if j["apply_url"] not in seen_urls:
                        seen_urls.add(j["apply_url"])
                        collected_q.append(j)
                if len(collected_q) >= limit:
                    break
                time.sleep(0.6)
            except Exception as exc:
                errors.append(f"LinkedIn guest search '{label}' (start={start}) failed: {exc}")
                break

        collected_q = collected_q[:limit]
        if enrich_details and collected_q:
            def _fetch_detail(job: dict[str, Any]) -> None:
                jid = job.get("job_id")
                if not jid:
                    return
                try:
                    d_html = _http_get_text(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{jid}", timeout=timeout)
                    det = parse_linkedin_guest_detail(d_html)
                    if det["description"]:
                        job["description"] = det["description"]
                    job["easy_apply"] = det["easy_apply"]
                    if det["external_apply_url"]:
                        job["application_links"].insert(0, {"url": det["external_apply_url"], "platform": "Company Direct"})
                        job["apply_url"] = det["external_apply_url"]
                except Exception:
                    pass

            with concurrent.futures.ThreadPoolExecutor(max_workers=max_detail_workers) as pool:
                futs = [pool.submit(_fetch_detail, j) for j in collected_q]
                concurrent.futures.wait(futs, timeout=20)

        print(f"[LinkedIn | Guest] '{label}' ({loc or 'URL'}) -> {len(collected_q)} jobs", flush=True)
        all_jobs.extend(collected_q)

    return all_jobs, errors


LINKEDIN_CHROME_EXTRACT_JS = r"""
() => {
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const cards = [];
  const seen = new Set();
  const nodes = document.querySelectorAll(
    'li[data-occludable-job-id], div.job-card-container, ul.jobs-search__results-list > li, .base-card'
  );
  for (const el of nodes) {
    const a = el.querySelector('a[href*="/jobs/view/"]');
    const href = a ? (a.href || a.getAttribute('href') || '').split('?')[0] : '';
    const titleEl = el.querySelector('a.job-card-list__title, h3.base-search-card__title, a[href*="/jobs/view/"] strong, a[href*="/jobs/view/"]');
    const compEl = el.querySelector('.job-card-container__primary-description, .artdeco-entity-lockup__subtitle, h4.base-search-card__subtitle');
    const locEl = el.querySelector('.job-card-container__metadata-item, .artdeco-entity-lockup__caption, .job-search-card__location');
    const title = norm(titleEl ? titleEl.innerText : '');
    const company = norm(compEl ? compEl.innerText : '');
    const location = norm(locEl ? locEl.innerText : '');
    const jid = el.getAttribute('data-occludable-job-id') || (href.match(/\/jobs\/view\/(\d+)/)?.[1] || '');
    const cleanUrl = jid ? `https://www.linkedin.com/jobs/view/${jid}` : href;
    if (!title || !cleanUrl || seen.has(cleanUrl)) continue;
    seen.add(cleanUrl);
    cards.push({
      job_id: jid,
      title,
      company: company || 'LinkedIn Employer',
      location,
      apply_url: cleanUrl,
      easy_apply: /easy apply/i.test(el.innerText || ''),
    });
  }
  return {
    url: window.location.href,
    has_login_wall: Boolean(document.querySelector('input[name="session_password"], form.login__form')),
    has_captcha: /verify you are human|security verification|captcha/i.test(document.body?.innerText || ''),
    cards,
  };
}
"""


def scrape_linkedin_chrome(
    queries: list[dict[str, Any]],
    *,
    headless: bool = False,
    cdp_port: int = 9222,
    max_runtime_s: int = 180,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Discover LinkedIn jobs via persistent Chrome (connects to open CDP port 9222 if running, else launches isolated Chrome)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return [], ["Playwright not installed for LinkedIn Chrome backend."]

    all_jobs: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_urls: set[str] = set()
    deadline = time.monotonic() + max(15, int(max_runtime_s))

    def _cdp_up() -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/version", timeout=1.0) as r:
                return r.status == 200
        except Exception:
            return False

    ISOLATED_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        attached = False
        browser = None
        if _cdp_up():
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
            ctx = browser.contexts[0] if browser.contexts else browser.new_context(viewport={"width": 1400, "height": 900})
            page = ctx.new_page()
            attached = True
        else:
            try:
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(ISOLATED_CHROME_PROFILE),
                    channel="chrome",
                    headless=headless,
                    viewport={"width": 1400, "height": 900},
                )
            except Exception:
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(ISOLATED_CHROME_PROFILE),
                    headless=headless,
                    viewport={"width": 1400, "height": 900},
                )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

        try:
            for qspec in queries:
                if time.monotonic() >= deadline:
                    errors.append("LinkedIn Chrome discovery stopped at time budget.")
                    break
                q = str(qspec.get("query") or "").strip()
                loc = str(qspec.get("location") or "").strip()
                days = int(qspec.get("days_ago") or 7)
                limit = int(qspec.get("limit") or 20)
                li_url = str(qspec.get("linkedin_url") or "").strip()
                remote_only = bool(qspec.get("remote_only", False))
                url = build_linkedin_web_search_url(query=q, location=loc, days_ago=days, linkedin_url=li_url, remote_only=remote_only)

                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    time.sleep(3.0)
                    snap = page.evaluate(LINKEDIN_CHROME_EXTRACT_JS)
                    if snap.get("has_captcha"):
                        errors.append("LinkedIn CAPTCHA/verification wall detected — paused without bypassing.")
                        break
                    if snap.get("has_login_wall"):
                        if sys.stdin.isatty():
                            input("[LinkedIn | Chrome] Sign in to LinkedIn inside Chrome, then press ENTER to continue... ")
                            time.sleep(2.0)
                            snap = page.evaluate(LINKEDIN_CHROME_EXTRACT_JS)
                        else:
                            errors.append("LinkedIn login wall detected — sign in once in isolated Chrome profile.")
                            continue

                    # Scroll list a couple of times to render cards
                    for _ in range(3):
                        if len(snap.get("cards") or []) >= limit:
                            break
                        page.mouse.wheel(0, 1400)
                        time.sleep(1.2)
                        snap = page.evaluate(LINKEDIN_CHROME_EXTRACT_JS)

                    count_q = 0
                    for c in (snap.get("cards") or [])[:limit]:
                        if c["apply_url"] in seen_urls:
                            continue
                        seen_urls.add(c["apply_url"])
                        all_jobs.append(
                            {
                                "job_id": c.get("job_id", ""),
                                "title": c["title"],
                                "company": c["company"],
                                "location": c.get("location", loc),
                                "description": "",
                                "posted_at": "",
                                "apply_url": c["apply_url"],
                                "application_links": [{"url": c["apply_url"], "platform": "LinkedIn"}],
                                "easy_apply": bool(c.get("easy_apply")),
                                "source": f"linkedin_chrome:{(q or 'url')[:32]}",
                            }
                        )
                        count_q += 1
                    print(f"[LinkedIn | Chrome] '{q or 'alert_url'}' -> {count_q} jobs", flush=True)
                except Exception as exc:
                    errors.append(f"LinkedIn Chrome query '{q or url[:40]}' failed: {exc}")
        finally:
            try:
                if attached:
                    page.close()
                    if browser:
                        browser.close()
                else:
                    ctx.close()
            except Exception:
                pass

    return all_jobs, errors


def search_linkedin_jobs(
    queries: list[dict[str, Any]],
    *,
    backend: str = "auto",
    headless: bool = False,
    cdp_port: int = 9222,
    enrich_details: bool = True,
    max_runtime_s: int = 180,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Unified LinkedIn Jobs discovery (`auto`: public guest first -> Chrome fallback if 0 jobs)."""
    if not queries:
        return [], []
    if backend == "guest":
        return scrape_linkedin_guest(queries, enrich_details=enrich_details)
    if backend == "chrome":
        return scrape_linkedin_chrome(queries, headless=headless, cdp_port=cdp_port, max_runtime_s=max_runtime_s)

    jobs, errs = scrape_linkedin_guest(queries, enrich_details=enrich_details)
    if jobs:
        return jobs, errs
    c_jobs, c_errs = scrape_linkedin_chrome(queries, headless=headless, cdp_port=cdp_port, max_runtime_s=max_runtime_s)
    return c_jobs, errs + c_errs


def main() -> None:
    parser = argparse.ArgumentParser(description="Search LinkedIn Jobs (public guest API + optional authenticated Chrome).")
    parser.add_argument("--query", default="Senior Java Spring Boot Software Engineer")
    parser.add_argument("--location", default="Bengaluru, India")
    parser.add_argument("--linkedin-url", default="", help="Optional pasted LinkedIn Jobs search or alert URL.")
    parser.add_argument("--days-ago", type=int, default=7)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--remote-only", action="store_true")
    parser.add_argument("--backend", choices=("auto", "guest", "chrome"), default="auto")
    parser.add_argument("--no-details", action="store_true", help="Skip per-job detail fetch in guest mode.")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    q = {
        "query": args.query if not args.linkedin_url else "",
        "location": args.location if not args.linkedin_url else "",
        "linkedin_url": args.linkedin_url,
        "days_ago": args.days_ago,
        "limit": args.limit,
        "remote_only": args.remote_only,
    }
    jobs, errs = search_linkedin_jobs([q], backend=args.backend, headless=args.headless, enrich_details=not args.no_details)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"total": len(jobs), "warnings": errs, "jobs": jobs}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[LinkedIn] Saved {len(jobs)} jobs -> {args.output}")


if __name__ == "__main__":
    main()
