"""
Dedicated First-Party Career Portal Scrapers for Big Tech & Indian Tech Leaders:
  - Microsoft Careers (careers.microsoft.com Search API + Eightfold PCSX fallback)
  - Uber Careers (uber.com/api/loadSearchJobsResults + SmartRecruiters fallback)
  - Google Careers (google.com/about/careers AF_initDataCallback parser)
  - Amazon Jobs (amazon.jobs/en/search.json)
  - Apple Careers (jobs.apple.com/api/v1/search)
  - Atlassian Careers (atlassian.com/endpoint/careers/listings)
  - Meta Careers, Netflix Careers
  - Groww, Flipkart, Myntra, Swiggy (first-party API + __NEXT_DATA__/JSON-LD fallback)
"""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

from .ats_platforms import scrape_eightfold, scrape_greenhouse, scrape_skillate, scrape_smartrecruiters
from .common import http_fetch, http_json, make_job, resolve_url, strip_html

AMAZON_COUNTRY_CODES = {
    "india": "IND",
    "united states": "USA",
    "usa": "USA",
    "us": "USA",
    "united kingdom": "GBR",
    "uk": "GBR",
    "canada": "CAN",
    "germany": "DEU",
    "singapore": "SGP",
    "australia": "AUS",
}


def scrape_microsoft(entry: dict[str, Any], keyword: str = "Software Engineer", location: str = "India", limit: int = 25) -> list[dict[str, Any]]:
    # Primary: Microsoft Eightfold PCSX API (reliably returns live Microsoft roles)
    msft_ef = {**entry, "api": {"host": "apply.careers.microsoft.com", "tenant": "microsoft", "domain": "microsoft.com"}}
    try:
        ef_jobs = scrape_eightfold(msft_ef, keyword=keyword, location=location, limit=limit)
        if ef_jobs:
            return ef_jobs
    except Exception:
        pass

    # Fallback: Microsoft Careers GCS Search API
    params = urllib.parse.urlencode(
        {
            "q": keyword or "Software Engineer",
            "lc": location or "India",
            "l": "en_us",
            "pg": "1",
            "pgSz": str(min(limit, 20)),
            "o": "Recent",
            "flt": "true",
        }
    )
    data = http_json(f"https://gcsservices.careers.microsoft.com/search/api/v1/search?{params}")
    raw_jobs = (((data.get("operationResult") or {}).get("result") or {}).get("jobs") or [])
    jobs: list[dict[str, Any]] = []
    for item in raw_jobs[:limit]:
        jid = item.get("jobId") or ""
        props = item.get("properties") or {}
        locs = props.get("locations") or []
        loc_str = ", ".join(str(x) for x in locs[:3]) if isinstance(locs, list) else str(props.get("primaryLocation") or "")
        jobs.append(
            make_job(
                title=item.get("title", ""),
                company="Microsoft",
                location=loc_str,
                description=props.get("description") or "",
                posted_at=item.get("postingDate") or "",
                apply_url=f"https://jobs.careers.microsoft.com/global/en/job/{jid}" if jid else entry["career_url"],
                source="portal_microsoft:gcs",
                platform="microsoft",
            )
        )
    return jobs


def scrape_uber(entry: dict[str, Any], keyword: str = "Software Engineer", location: str = "India", limit: int = 25) -> list[dict[str, Any]]:
    # Primary: Uber Careers loadSearchJobsResults JSON API
    payload: dict[str, Any] = {
        "limit": min(limit, 25),
        "page": 0,
        "params": {"query": keyword or "Software Engineer"},
    }
    if location and "india" in location.lower():
        payload["params"]["location"] = [{"country": "IND", "region": "Karnataka", "city": "Bangalore"}]
    try:
        data = http_json(
            "https://www.uber.com/api/loadSearchJobsResults?localeCode=en",
            method="POST",
            json_body=payload,
            headers={
                "x-csrf-token": "x",
                "Origin": "https://www.uber.com",
                "Referer": "https://www.uber.com/us/en/careers/list/",
            },
        )
        rows = (data.get("data") or {}).get("results") or []
        jobs: list[dict[str, Any]] = []
        for item in rows[:limit]:
            jid = item.get("id") or ""
            loc_obj = item.get("location") or {}
            loc_str = ", ".join(str(x) for x in (loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("countryName")) if x)
            jobs.append(
                make_job(
                    title=item.get("title", ""),
                    company="Uber",
                    location=loc_str,
                    description=item.get("description") or item.get("department") or "",
                    posted_at=item.get("creationDate") or "",
                    apply_url=f"https://www.uber.com/global/en/careers/list/{jid}/" if jid else entry["career_url"],
                    source="portal_uber:api",
                    platform="uber",
                )
            )
        if jobs:
            return jobs
    except Exception:
        pass

    return scrape_smartrecruiters({**entry, "api": {"company_identifier": "Uber"}}, keyword=keyword, location=location, limit=limit)


def parse_google_careers_html(html_text: str, limit: int = 25) -> list[dict[str, Any]]:
    """Extract job listings embedded inside Google Careers AF_initDataCallback(ds:1) JSON payload."""
    jobs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    # Look for AF_initDataCallback data arrays containing Google job result tuples: [id, title, apply_url, ...]
    for m in re.finditer(r"AF_initDataCallback\(\{key:\s*'ds:\d+'[^}]*?data:(\[.*?\]),\s*sideChannel:", html_text, re.S):
        blob = m.group(1)
        if "about/careers" not in blob and "Software" not in blob and "Engineer" not in blob:
            continue
        try:
            parsed = json.loads(blob)
        except Exception:
            continue
        # Walk nested lists for Google job entries: [numeric_id_str, title_str, url_str, ...]
        stack: list[Any] = [parsed]
        while stack and len(jobs) < limit:
            node = stack.pop()
            if isinstance(node, list):
                if (
                    len(node) >= 10
                    and isinstance(node[0], str)
                    and node[0].isdigit()
                    and len(node[0]) >= 12
                    and isinstance(node[1], str)
                    and len(node[1]) >= 4
                ):
                    jid = node[0]
                    if jid in seen_ids:
                        continue
                    seen_ids.add(jid)
                    title = node[1]
                    locs: list[str] = []
                    if len(node) > 9 and isinstance(node[9], list):
                        for loc_entry in node[9]:
                            if isinstance(loc_entry, list) and loc_entry and isinstance(loc_entry[0], str):
                                locs.append(loc_entry[0])
                    desc_parts = [str(node[i]) for i in (3, 4, 10) if i < len(node) and isinstance(node[i], str)]
                    jobs.append(
                        make_job(
                            title=title,
                            company="Google",
                            location="; ".join(locs[:3]),
                            description=" ".join(desc_parts),
                            apply_url=f"https://www.google.com/about/careers/applications/jobs/results/{jid}",
                            source="portal_google:careers",
                            platform="google",
                        )
                    )
                    continue
                for child in reversed(node):
                    if isinstance(child, list):
                        stack.append(child)
    return jobs


def scrape_google(entry: dict[str, Any], keyword: str = "Software Engineer", location: str = "Bengaluru, India", limit: int = 25) -> list[dict[str, Any]]:
    params = urllib.parse.urlencode({"q": keyword or "Software Engineer", "location": location or "India"})
    html_text, _ = http_fetch(f"https://www.google.com/about/careers/applications/jobs/results/?{params}", timeout=15)
    return parse_google_careers_html(html_text, limit=limit)


def scrape_amazon(entry: dict[str, Any], keyword: str = "Software Development Engineer", location: str = "Bengaluru", limit: int = 25) -> list[dict[str, Any]]:
    loc_clean = (location or "").strip()
    country_code = AMAZON_COUNTRY_CODES.get(loc_clean.lower(), "")
    query_params: dict[str, str] = {
        "base_query": keyword or "Software Development Engineer",
        "result_limit": str(min(limit, 25)),
        "offset": "0",
        "sort": "recent",
    }
    if country_code:
        query_params["country"] = country_code
    elif loc_clean:
        parts = [p.strip() for p in loc_clean.split(",") if p.strip()]
        query_params["city"] = parts[0]
        if len(parts) > 1 and parts[-1].lower() in AMAZON_COUNTRY_CODES:
            query_params["country"] = AMAZON_COUNTRY_CODES[parts[-1].lower()]
    params = urllib.parse.urlencode(query_params)
    data = http_json(f"https://www.amazon.jobs/en/search.json?{params}")
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobs") or [])[:limit]:
        job_path = item.get("job_path") or ""
        apply_url = f"https://www.amazon.jobs{job_path}" if job_path.startswith("/") else job_path
        desc = " ".join(
            str(item.get(k) or "")
            for k in ("description_short", "description", "basic_qualifications", "preferred_qualifications")
            if item.get(k)
        )
        jobs.append(
            make_job(
                title=item.get("title", ""),
                company="Amazon",
                location=item.get("normalized_location") or item.get("location") or loc_clean,
                description=desc,
                posted_at=item.get("posted_date") or "",
                apply_url=apply_url,
                source="portal_amazon:json",
                platform="amazon",
            )
        )
    return jobs


def scrape_apple(entry: dict[str, Any], keyword: str = "Software Engineer", location: str = "India", limit: int = 25) -> list[dict[str, Any]]:
    filters: dict[str, Any] = {}
    if location and any(k in location.lower() for k in ("india", "bengaluru", "bangalore", "hyderabad")):
        filters["locations"] = ["postLocation-IND"]
    data = http_json(
        "https://jobs.apple.com/api/v1/search",
        method="POST",
        json_body={
            "query": keyword or "Software Engineer",
            "filters": filters,
            "page": 1,
            "locale": "en-us",
            "sort": "newest",
        },
        headers={"Referer": "https://jobs.apple.com/en-us/search"},
    )
    rows = (data.get("res") or {}).get("searchResults") or []
    jobs: list[dict[str, Any]] = []
    for item in rows[:limit]:
        pos_id = item.get("positionId") or item.get("id") or ""
        slug = item.get("transformedPostingTitle") or "role"
        locs = [loc.get("name", "") for loc in (item.get("locations") or []) if isinstance(loc, dict)]
        jobs.append(
            make_job(
                title=item.get("postingTitle") or "",
                company="Apple",
                location=", ".join(x for x in locs if x),
                description=item.get("jobSummary") or "",
                posted_at=item.get("postingDate") or "",
                apply_url=f"https://jobs.apple.com/en-us/details/{pos_id}/{slug}" if pos_id else entry["career_url"],
                source="portal_apple:v1",
                platform="apple",
            )
        )
    return jobs


def scrape_atlassian(entry: dict[str, Any], keyword: str = "Software Engineer", location: str = "India", limit: int = 30) -> list[dict[str, Any]]:
    data = http_json("https://www.atlassian.com/endpoint/careers/listings", timeout=15)
    rows = data if isinstance(data, list) else []
    kw_tokens = [t.lower() for t in (keyword or "").split() if len(t) >= 3]
    loc_l = (location or "").lower()
    jobs: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "")
        locs = item.get("locations") or []
        loc_str = ", ".join(str(x) for x in locs if x) if isinstance(locs, list) else str(locs)
        desc = " ".join(str(item.get(k) or "") for k in ("overview", "responsibilities", "qualifications") if item.get(k))
        # Filter to engineering / keyword-relevant openings using title + category (avoiding company boilerplate)
        title_cat = f"{title} {item.get('category', '')}".lower()
        if kw_tokens and not any(t in title_cat for t in kw_tokens):
            continue
        if loc_l and loc_l not in loc_str.lower() and "remote" not in loc_str.lower() and "india" not in loc_str.lower():
            continue
        portal_post = item.get("portalJobPost") or {}
        apply_url = portal_post.get("portalUrl") or item.get("applyUrl") or entry["career_url"]
        jobs.append(
            make_job(
                title=title,
                company="Atlassian",
                location=loc_str,
                description=desc,
                apply_url=apply_url,
                source="portal_atlassian:listings",
                platform="atlassian",
            )
        )
        if len(jobs) >= limit:
            break
    return jobs


def scrape_groww(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    # Primary: Groww Greenhouse board (job-boards.eu.greenhouse.io/groww -> boards-api.greenhouse.io/v1/boards/groww)
    try:
        gh_jobs = scrape_greenhouse({**entry, "api": {"board_token": "groww"}}, keyword=keyword, location=location, limit=limit)
        if gh_jobs:
            return gh_jobs
    except Exception:
        pass
    try:
        skillate_jobs = scrape_skillate(entry, keyword=keyword, location=location, limit=limit)
        if skillate_jobs:
            return skillate_jobs
    except Exception:
        pass
    from .universal_scraper import scrape_universal_url
    return scrape_universal_url(entry, keyword=keyword, location=location, limit=limit)


def scrape_spa_with_universal_fallback(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    """Shared handler for Flipkart, Myntra, Swiggy, Meta, Netflix — delegates to universal + optional JS/Google fallback."""
    from .universal_scraper import scrape_universal_url
    return scrape_universal_url(entry, keyword=keyword, location=location, limit=limit)


COMPANY_PORTAL_SCRAPERS = {
    "microsoft": scrape_microsoft,
    "uber": scrape_uber,
    "google": scrape_google,
    "amazon": scrape_amazon,
    "apple": scrape_apple,
    "atlassian": scrape_atlassian,
    "groww": scrape_groww,
    "flipkart": scrape_spa_with_universal_fallback,
    "myntra": scrape_spa_with_universal_fallback,
    "swiggy": scrape_spa_with_universal_fallback,
    "meta": scrape_spa_with_universal_fallback,
    "netflix": scrape_spa_with_universal_fallback,
}
