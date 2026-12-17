"""
Universal Career Website Scraper for any custom company career portal (400+ websites).

Multi-Pass Extraction Strategy:
  Pass 1: Auto-detect embedded ATS links/iframes/redirects in HTML -> delegate to native JSON API scraper!
  Pass 2: Parse Schema.org `JobPosting` JSON-LD (<script type="application/ld+json">).
  Pass 3: Parse Next.js `<script id="__NEXT_DATA__">` embedded JSON job lists.
  Pass 4: Extract career/job-detail <a> links matching engineering/role URL patterns.
  Pass 5: Optional Playwright JS-rendered DOM fallback (`js_fallback=True`) for client-rendered SPAs.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from .ats_platforms import ATS_SCRAPERS
from .common import http_fetch, make_job, resolve_url, strip_html

JSONLD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)
NEXT_DATA_RE = re.compile(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.I | re.S)
ANCHOR_RE = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)

JOB_URL_HINTS = ("/job/", "/jobs/", "/opening/", "/openings/", "/position/", "/positions/", "/requisition/", "/role/", "/vacancy/", "gh_jid=", "jobid=", "job_id=")
NAV_NOISE = {
    "jobs", "all jobs", "view jobs", "view all jobs", "search jobs", "open roles", "open positions",
    "careers", "join us", "apply", "apply now", "learn more", "read more", "see all", "back to jobs",
    "privacy", "privacy policy", "terms", "cookie", "sign in", "login", "saved jobs", "home",
}
ROLE_HINTS_RE = re.compile(
    r"\b(engineer|developer|architect|sde|swe|scientist|analyst|lead|manager|specialist|devops|sre|backend|frontend|full[- ]?stack|platform|data|ml|ai|security|cloud|qa|test|ios|android)\b",
    re.I,
)

# Regex detectors to discover hidden/embedded ATS platforms right from a company's career page HTML
EMBEDDED_ATS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("greenhouse", re.compile(r"https?://(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9_-]+)", re.I)),
    ("lever", re.compile(r"https?://jobs\.lever\.co/([a-z0-9_-]+)", re.I)),
    ("ashby", re.compile(r"https?://jobs\.ashbyhq\.com/([a-z0-9_.-]+)", re.I)),
    ("smartrecruiters", re.compile(r"https?://jobs\.smartrecruiters\.com/([a-z0-9_-]+)", re.I)),
    ("workable", re.compile(r"https?://apply\.workable\.com/([a-z0-9_-]+)", re.I)),
    ("bamboohr", re.compile(r"https?://([a-z0-9-]+)\.bamboohr\.com/careers", re.I)),
    ("recruitee", re.compile(r"https?://([a-z0-9-]+)\.recruitee\.com", re.I)),
    ("rippling", re.compile(r"https?://ats\.rippling\.com/([a-z0-9_-]+)", re.I)),
    ("workday", re.compile(r"https?://(([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)", re.I)),
    ("icims", re.compile(r"https?://([a-z0-9-]+\.icims\.com)", re.I)),
    ("skillate", re.compile(r"(https?://[a-z0-9-]+\.skillate\.com)", re.I)),
    ("teamtailor", re.compile(r"https?://([a-z0-9-]+\.teamtailor\.com)", re.I)),
]


def detect_embedded_ats(html_text: str, final_url: str = "") -> tuple[str, dict[str, str]] | None:
    """Detect whether a custom career page redirects to or embeds a supported ATS platform."""
    haystack = f"{final_url}\n{html_text[:120000]}"
    for platform, pat in EMBEDDED_ATS_PATTERNS:
        m = pat.search(haystack)
        if not m:
            continue
        if platform == "workday":
            return "workday", {"host": m.group(1), "tenant": m.group(2), "instance": m.group(3), "site": m.group(4)}
        if platform == "greenhouse":
            slug = m.group(1)
            if slug.lower() not in {"embed", "jobs", "v1"}:
                return "greenhouse", {"board_token": slug}
        elif platform == "lever":
            return "lever", {"site": m.group(1)}
        elif platform == "ashby":
            return "ashby", {"board": m.group(1)}
        elif platform == "smartrecruiters":
            return "smartrecruiters", {"company_identifier": m.group(1)}
        elif platform == "workable":
            return "workable", {"account": m.group(1)}
        elif platform in ("bamboohr", "recruitee"):
            return platform, {"slug": m.group(1)}
        elif platform == "rippling":
            return "rippling", {"board_slug": m.group(1)}
        elif platform in ("icims", "teamtailor"):
            return platform, {"host": m.group(1)}
        elif platform == "skillate":
            return "skillate", {"base_url": m.group(1)}
    return None


def _extract_location_from_jsonld(loc_obj: Any) -> str:
    if isinstance(loc_obj, str):
        return loc_obj
    if isinstance(loc_obj, list):
        return "; ".join(x for x in (_extract_location_from_jsonld(i) for i in loc_obj) if x)
    if isinstance(loc_obj, dict):
        addr = loc_obj.get("address")
        if isinstance(addr, dict):
            parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
            return ", ".join(str(p) for p in parts if p)
        if isinstance(addr, str):
            return addr
        return str(loc_obj.get("name") or "")
    return ""


def extract_jsonld_jobs(html_text: str, company: str, base_url: str, limit: int = 30) -> list[dict[str, Any]]:
    """Extract Schema.org JobPosting objects from JSON-LD <script> blocks."""
    jobs: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for m in JSONLD_RE.finditer(html_text):
        raw = m.group(1).strip()
        if "JobPosting" not in raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        stack: list[Any] = [data]
        while stack and len(jobs) < limit:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(reversed(node))
            elif isinstance(node, dict):
                typ = node.get("@type")
                is_jp = (typ == "JobPosting") or (isinstance(typ, list) and "JobPosting" in typ)
                if is_jp:
                    title = str(node.get("title") or node.get("name") or "").strip()
                    apply_url = resolve_url(base_url, str(node.get("url") or node.get("sameAs") or base_url))
                    if title and (title.lower(), apply_url) not in seen:
                        seen.add((title.lower(), apply_url))
                        loc = _extract_location_from_jsonld(node.get("jobLocation"))
                        if not loc and str(node.get("jobLocationType") or "").upper() == "TELECOMMUTE":
                            loc = "Remote"
                        jobs.append(
                            make_job(
                                title=title,
                                company=company,
                                location=loc,
                                description=str(node.get("description") or ""),
                                posted_at=str(node.get("datePosted") or ""),
                                apply_url=apply_url,
                                source=f"universal_jsonld:{company}",
                                platform="universal_jsonld",
                            )
                        )
                if "@graph" in node:
                    stack.append(node["@graph"])
    return jobs


def extract_next_data_jobs(html_text: str, company: str, base_url: str, limit: int = 30) -> list[dict[str, Any]]:
    """Walk Next.js __NEXT_DATA__ JSON for arrays of job/opening objects."""
    m = NEXT_DATA_RE.search(html_text)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except Exception:
        return []

    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    stack: list[Any] = [data]
    while stack and len(jobs) < limit:
        node = stack.pop()
        if isinstance(node, list):
            for item in reversed(node):
                if isinstance(item, (dict, list)):
                    stack.append(item)
        elif isinstance(node, dict):
            title = node.get("jobTitle") or node.get("job_title") or node.get("roleName") or node.get("title")
            url_val = node.get("applyUrl") or node.get("apply_url") or node.get("jobUrl") or node.get("url")
            loc_val = node.get("location") or node.get("city") or node.get("office")
            if (
                isinstance(title, str)
                and 4 <= len(title.strip()) <= 140
                and ROLE_HINTS_RE.search(title)
                and (isinstance(url_val, str) or isinstance(loc_val, (str, dict)))
            ):
                apply_url = resolve_url(base_url, url_val) if isinstance(url_val, str) and url_val.strip() else base_url
                key = f"{title.strip().lower()}|{apply_url}"
                if key not in seen:
                    seen.add(key)
                    loc_str = loc_val.get("name", "") if isinstance(loc_val, dict) else str(loc_val or "")
                    jobs.append(
                        make_job(
                            title=title.strip(),
                            company=company,
                            location=loc_str,
                            description=str(node.get("description") or node.get("department") or ""),
                            posted_at=str(node.get("postedAt") or node.get("createdAt") or ""),
                            apply_url=apply_url,
                            source=f"universal_nextdata:{company}",
                            platform="universal_nextdata",
                        )
                    )
            for v in node.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
    return jobs


def extract_html_job_links(html_text: str, company: str, base_url: str, limit: int = 30) -> list[dict[str, Any]]:
    """Extract structured job-detail <a> links from career HTML pages."""
    base_host = (urlparse(base_url).netloc or "").lower().lstrip("www.")
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for m in ANCHOR_RE.finditer(html_text):
        raw_href, raw_inner = m.group(1), m.group(2)
        if raw_href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        href = resolve_url(base_url, raw_href)
        hl = href.lower()
        if not any(hint in hl for hint in JOB_URL_HINTS):
            continue
        title = strip_html(raw_inner)
        if not title or len(title) < 5 or len(title) > 130 or title.lower() in NAV_NOISE:
            continue
        if not ROLE_HINTS_RE.search(title):
            continue
        # Avoid social share links
        if any(bad in hl for bad in ("facebook.com", "twitter.com", "x.com", "instagram.com", "youtube.com")):
            continue
        if href in seen_urls:
            continue
        seen_urls.add(href)
        jobs.append(
            make_job(
                title=title,
                company=company,
                apply_url=href,
                source=f"universal_html:{base_host or company}",
                platform="universal_html",
            )
        )
        if len(jobs) >= limit:
            break
    return jobs


def scrape_html_passes(html_text: str, entry: dict[str, Any], final_url: str, keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    company = entry["name"]

    # Pass 1: Auto-detect embedded ATS -> delegate to native JSON API scraper
    detected = detect_embedded_ats(html_text, final_url=final_url)
    if detected:
        plat, api_cfg = detected
        fn = ATS_SCRAPERS.get(plat)
        if fn:
            try:
                ats_jobs = fn({**entry, "platform": plat, "api": api_cfg}, keyword=keyword, location=location, limit=limit)
                if ats_jobs:
                    return ats_jobs
            except Exception:
                pass

    # Pass 2: Schema.org JobPosting JSON-LD
    jld = extract_jsonld_jobs(html_text, company=company, base_url=final_url, limit=limit)
    if jld:
        return jld

    # Pass 3: Next.js __NEXT_DATA__ embedded JSON
    nxt = extract_next_data_jobs(html_text, company=company, base_url=final_url, limit=limit)
    if nxt:
        return nxt

    # Pass 4: Career HTML job links
    return extract_html_job_links(html_text, company=company, base_url=final_url, limit=limit)


def scrape_universal_url(
    entry: dict[str, Any],
    keyword: str = "",
    location: str = "",
    limit: int = 25,
    js_fallback: bool = False,
) -> list[dict[str, Any]]:
    url = (entry.get("career_url") or "").strip()
    if not url:
        return []

    html_text, final_url = http_fetch(url, timeout=12)
    jobs = scrape_html_passes(html_text, entry, final_url, keyword=keyword, location=location, limit=limit)
    if jobs or not js_fallback:
        return jobs

    # Optional Pass 5: Playwright JS rendering for client-rendered SPAs (Flipkart, Myntra, Swiggy, etc.)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return []

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto(url, wait_until="networkidle", timeout=20000)
            rendered = page.content()
            end_url = page.url
            browser.close()
        return scrape_html_passes(rendered, entry, end_url, keyword=keyword, location=location, limit=limit)
    except Exception:
        return []
