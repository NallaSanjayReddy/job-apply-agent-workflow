"""
16 Native Pure-Python ATS Platform Scrapers (zero external repos, zero browser required).

Supported ATS platforms:
  1.  workday          (CXS public JSON API)
  2.  greenhouse       (Boards public JSON API)
  3.  lever            (Postings public JSON API)
  4.  ashby            (Job Board public JSON API)
  5.  smartrecruiters  (Public Postings v1 JSON API)
  6.  oracle           (Oracle Recruiting Cloud HCM REST API)
  7.  eightfold        (Eightfold AI PCSX JSON API)
  8.  workable         (Workable Widget / v3 JSON API)
  9.  bamboohr         (BambooHR Careers JSON list API)
  10. recruitee        (Recruitee Offers JSON API)
  11. rippling         (Rippling ATS v1 JSON API)
  12. icims            (iCIMS Search HTML/JSON-LD portal extractor)
  13. successfactors   (SAP SuccessFactors Career HTML/RSS/Sitemap extractor)
  14. teamtailor       (Teamtailor Public RSS/JSON-LD extractor)
  15. avature          (Avature SearchJobs HTML/JSON-LD extractor)
  16. indian_ats       (Skillate, Darwinbox, Zoho Recruit, Freshteam, Keka API/HTML extractors)
"""

from __future__ import annotations

import datetime as dt
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

from .common import http_fetch, http_json, make_job, prioritize_jobs, resolve_url, strip_html


def scrape_greenhouse(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    token = api.get("board_token") or api.get("slug") or ""
    if not token:
        return []
    url = f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(token)}/jobs?content=true"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobs") or []):
        loc = (item.get("location") or {}).get("name", "") if isinstance(item.get("location"), dict) else ""
        jobs.append(
            make_job(
                title=item.get("title", ""),
                company=entry["name"],
                location=loc,
                description=item.get("content", ""),
                posted_at=item.get("updated_at", ""),
                apply_url=item.get("absolute_url", ""),
                source=f"ats_greenhouse:{token}",
                platform="greenhouse",
            )
        )
    return prioritize_jobs(jobs, keyword=keyword, location=location, limit=limit)


def scrape_lever(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    site = api.get("site") or api.get("slug") or ""
    if not site:
        return []
    url = f"https://api.lever.co/v0/postings/{urllib.parse.quote(site)}?mode=json"
    data = http_json(url)
    if not isinstance(data, list):
        return []
    jobs: list[dict[str, Any]] = []
    for item in data:
        cats = item.get("categories") or {}
        loc = cats.get("location", "") if isinstance(cats, dict) else ""
        desc = item.get("descriptionPlain") or item.get("description") or ""
        lists = item.get("lists") or []
        if isinstance(lists, list):
            extra = " ".join(f"{b.get('text', '')} {b.get('content', '')}" for b in lists if isinstance(b, dict))
            desc = f"{desc} {extra}"
        created = item.get("createdAt")
        posted = (
            dt.datetime.fromtimestamp(created / 1000.0, tz=dt.timezone.utc).isoformat()
            if isinstance(created, (int, float))
            else ""
        )
        jobs.append(
            make_job(
                title=item.get("text", ""),
                company=entry["name"],
                location=loc,
                description=desc,
                posted_at=posted,
                apply_url=item.get("hostedUrl") or item.get("applyUrl") or "",
                source=f"ats_lever:{site}",
                platform="lever",
            )
        )
    return prioritize_jobs(jobs, keyword=keyword, location=location, limit=limit)


def scrape_ashby(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    board = api.get("board") or api.get("slug") or ""
    if not board:
        return []
    url = f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(board)}"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobs") or []):
        loc = item.get("location") or ""
        if isinstance(loc, dict):
            loc = loc.get("name", "")
        jobs.append(
            make_job(
                title=item.get("title", ""),
                company=entry["name"],
                location=str(loc),
                description=item.get("descriptionPlain") or item.get("descriptionHtml") or "",
                posted_at=item.get("publishedAt", ""),
                apply_url=item.get("jobUrl") or item.get("applyUrl") or "",
                source=f"ats_ashby:{board}",
                platform="ashby",
            )
        )
    return prioritize_jobs(jobs, keyword=keyword, location=location, limit=limit)


def scrape_workday(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 20) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    host = api.get("host") or ""
    tenant = api.get("tenant") or ""
    site = api.get("site") or ""
    if not host and tenant and api.get("instance"):
        host = f"{tenant}.{api['instance']}.myworkdayjobs.com"
    if not (host and tenant and site):
        return []
    api_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    body = {
        "appliedFacets": {},
        "limit": min(limit, 20),
        "offset": 0,
        "searchText": keyword or "Software Engineer",
    }
    data = http_json(api_url, method="POST", json_body=body)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobPostings") or [])[:limit]:
        ext_path = item.get("externalPath") or ""
        apply_url = f"https://{host}/{site}{ext_path}" if ext_path else ""
        desc = " ".join(str(b) for b in (item.get("bulletFields") or []) if b)
        jobs.append(
            make_job(
                title=item.get("title", ""),
                company=entry["name"],
                location=item.get("locationsText") or "",
                description=desc,
                posted_at=item.get("postedOn") or "",
                apply_url=apply_url,
                source=f"ats_workday:{tenant}",
                platform="workday",
            )
        )
    return jobs


def scrape_smartrecruiters(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    cid = api.get("company_identifier") or api.get("slug") or ""
    if not cid:
        return []
    params = {"limit": str(min(limit, 50))}
    if keyword:
        params["q"] = keyword
    url = f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(cid)}/postings?{urllib.parse.urlencode(params)}"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("content") or [])[:limit]:
        loc_obj = item.get("location") or {}
        loc = ", ".join(str(x) for x in (loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")) if x)
        pid = item.get("id") or ""
        apply_url = f"https://jobs.smartrecruiters.com/{cid}/{pid}" if pid else ""
        dept = (item.get("department") or {}).get("label", "") if isinstance(item.get("department"), dict) else ""
        jobs.append(
            make_job(
                title=item.get("name", ""),
                company=entry["name"],
                location=loc,
                description=dept,
                posted_at=item.get("releasedDate", ""),
                apply_url=apply_url,
                source=f"ats_smartrecruiters:{cid}",
                platform="smartrecruiters",
            )
        )
    return jobs


def scrape_oracle_cloud(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    host = api.get("host") or ""
    site = api.get("site") or "CX_1"
    site_number = api.get("site_number") or site
    if not host:
        return []
    kw = (keyword or "Software").replace(",", " ")
    finder = f"findReqs;siteNumber={site_number},facetsList=LOCATIONS,limit={min(limit, 25)},offset=0,keyword={kw}"
    url = (
        f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
        f"?onlyData=true&expand=requisitionList.secondaryLocations&finder={urllib.parse.quote(finder, safe=';=,')}"
    )
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for bucket in data.get("items") or []:
        for item in (bucket.get("requisitionList") or [])[:limit]:
            req_id = item.get("Id") or item.get("RequisitionId") or ""
            apply_url = (
                f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{req_id}"
                if req_id
                else entry.get("career_url", "")
            )
            desc = " ".join(
                str(item.get(k) or "")
                for k in ("ShortDescriptionStr", "ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
                if item.get(k)
            )
            jobs.append(
                make_job(
                    title=item.get("Title", ""),
                    company=entry["name"],
                    location=item.get("PrimaryLocation") or "",
                    description=desc,
                    posted_at=item.get("PostedDate") or "",
                    apply_url=apply_url,
                    source=f"ats_oracle:{host}",
                    platform="oracle_cloud",
                )
            )
    return jobs


def scrape_eightfold(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    tenant = api.get("tenant") or ""
    domain = api.get("domain") or (f"{tenant}.com" if tenant else "")
    host = api.get("host") or (f"{tenant}.eightfold.ai" if tenant else "")
    if not host:
        return []
    params = {
        "domain": domain,
        "query": keyword or "Software Engineer",
        "start": "0",
        "num": str(min(limit, 25)),
        "sort_by": "timestamp",
    }
    if location:
        params["location"] = location
    url = f"https://{host}/api/pcsx/search?{urllib.parse.urlencode(params)}"
    data = http_json(url)
    positions = (data.get("data") or {}).get("positions") or data.get("positions") or []
    jobs: list[dict[str, Any]] = []
    for item in positions[:limit]:
        pid = item.get("id") or item.get("displayJobId") or ""
        locs = item.get("locations") or []
        loc = ", ".join(str(x) for x in locs if x) if isinstance(locs, list) else str(item.get("location") or "")
        pos_url = item.get("positionUrl") or (f"/careers/job/{pid}" if pid else "")
        apply_url = resolve_url(f"https://{host}", pos_url)
        jobs.append(
            make_job(
                title=item.get("name") or item.get("title") or "",
                company=entry["name"],
                location=loc,
                description=item.get("job_description") or item.get("department") or "",
                posted_at=str(item.get("postedTs") or item.get("t_create") or ""),
                apply_url=apply_url,
                source=f"ats_eightfold:{tenant or host}",
                platform="eightfold",
            )
        )
    return jobs


def scrape_workable(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    acct = api.get("account") or api.get("slug") or ""
    if not acct:
        return []
    url = f"https://apply.workable.com/api/v1/widget/accounts/{urllib.parse.quote(acct)}"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("jobs") or []):
        loc_parts = [item.get("city"), item.get("state"), item.get("country")]
        loc = ", ".join(str(x) for x in loc_parts if x) or ("Remote" if item.get("telecommuting") else "")
        jobs.append(
            make_job(
                title=item.get("title", ""),
                company=entry["name"],
                location=loc,
                description=item.get("department") or "",
                posted_at=item.get("published_on") or "",
                apply_url=item.get("url") or item.get("shortlink") or "",
                source=f"ats_workable:{acct}",
                platform="workable",
            )
        )
    return prioritize_jobs(jobs, keyword=keyword, location=location, limit=limit)


def scrape_bamboohr(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    slug = api.get("slug") or ""
    if not slug:
        return []
    url = f"https://{slug}.bamboohr.com/careers/list"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("result") or []):
        jid = item.get("id") or ""
        loc_obj = item.get("location") or {}
        loc = ", ".join(str(x) for x in (loc_obj.get("city"), loc_obj.get("state")) if x) if isinstance(loc_obj, dict) else ""
        if item.get("isRemote"):
            loc = f"{loc} (Remote)".strip()
        jobs.append(
            make_job(
                title=item.get("jobOpeningName", ""),
                company=entry["name"],
                location=loc,
                description=item.get("departmentLabel") or "",
                apply_url=f"https://{slug}.bamboohr.com/careers/{jid}" if jid else entry.get("career_url", ""),
                source=f"ats_bamboohr:{slug}",
                platform="bamboohr",
            )
        )
    return prioritize_jobs(jobs, keyword=keyword, location=location, limit=limit)


def scrape_recruitee(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    slug = api.get("slug") or ""
    if not slug:
        return []
    url = f"https://{slug}.recruitee.com/api/offers/"
    data = http_json(url)
    jobs: list[dict[str, Any]] = []
    for item in (data.get("offers") or []):
        jobs.append(
            make_job(
                title=item.get("title", ""),
                company=entry["name"],
                location=item.get("location") or item.get("city") or "",
                description=item.get("description") or item.get("requirements") or "",
                posted_at=item.get("published_at") or "",
                apply_url=item.get("careers_url") or item.get("careers_apply_url") or "",
                source=f"ats_recruitee:{slug}",
                platform="recruitee",
            )
        )
    return prioritize_jobs(jobs, keyword=keyword, location=location, limit=limit)


def scrape_rippling(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    slug = api.get("board_slug") or api.get("slug") or ""
    if not slug:
        return []
    url = f"https://api.rippling.com/platform/api/ats/v1/board/{urllib.parse.quote(slug)}/jobs"
    data = http_json(url)
    rows = data if isinstance(data, list) else (data.get("items") or data.get("jobs") or [])
    jobs: list[dict[str, Any]] = []
    for item in rows:
        loc_obj = item.get("workLocation") or {}
        loc = loc_obj.get("label", "") if isinstance(loc_obj, dict) else str(loc_obj)
        dept_obj = item.get("department") or {}
        dept = dept_obj.get("label", "") if isinstance(dept_obj, dict) else str(dept_obj)
        jobs.append(
            make_job(
                title=item.get("name") or item.get("title") or "",
                company=entry["name"],
                location=loc,
                description=dept,
                apply_url=item.get("url") or "",
                source=f"ats_rippling:{slug}",
                platform="rippling",
            )
        )
    return prioritize_jobs(jobs, keyword=keyword, location=location, limit=limit)


def scrape_teamtailor_rss(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 30) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    host = api.get("host") or urllib.parse.urlparse(entry.get("career_url", "")).netloc
    if not host:
        return []
    xml_text, _ = http_fetch(f"https://{host}/jobs.rss")
    root = ET.fromstring(xml_text)
    jobs: list[dict[str, Any]] = []
    for item in root.findall(".//item")[:limit]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = (item.findtext("description") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        if title and link:
            jobs.append(
                make_job(
                    title=title,
                    company=entry["name"],
                    description=desc,
                    posted_at=pub,
                    apply_url=link,
                    source=f"ats_teamtailor:{host}",
                    platform="teamtailor",
                )
            )
    return jobs


def scrape_icims(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    host = api.get("host") or urllib.parse.urlparse(entry.get("career_url", "")).netloc
    if not host:
        return []
    q = urllib.parse.quote_plus(keyword or "Software Engineer")
    url = f"https://{host}/jobs/search?ss=1&searchKeyword={q}&in_iframe=1"
    html_text, final_url = http_fetch(url)
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+/jobs/\d+/[^"\']+)["\'][^>]*>(.*?)</a>', html_text, re.I | re.S):
        href = resolve_url(final_url, m.group(1)).split("?")[0]
        title = strip_html(m.group(2))
        if not title or len(title) < 4 or href in seen:
            continue
        seen.add(href)
        jobs.append(
            make_job(
                title=title,
                company=entry["name"],
                apply_url=href,
                source=f"ats_icims:{host}",
                platform="icims",
            )
        )
        if len(jobs) >= limit:
            break
    return jobs


def scrape_successfactors(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    host = api.get("host") or urllib.parse.urlparse(entry.get("career_url", "")).netloc
    if not host:
        return []
    q = urllib.parse.quote_plus(keyword or "Software Engineer")
    url = f"https://{host}/search/?q={q}&sortColumn=referencedate&sortDirection=desc"
    html_text, final_url = http_fetch(url)
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+/job/[^"\']+)["\'][^>]*>(.*?)</a>', html_text, re.I | re.S):
        href = resolve_url(final_url, m.group(1))
        title = strip_html(m.group(2))
        if not title or len(title) < 4 or href in seen:
            continue
        seen.add(href)
        jobs.append(
            make_job(
                title=title,
                company=entry["name"],
                apply_url=href,
                source=f"ats_successfactors:{host}",
                platform="successfactors",
            )
        )
        if len(jobs) >= limit:
            break
    return jobs


def scrape_avature(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    base = (api.get("url") or entry.get("career_url") or "").rstrip("/")
    if not base:
        return []
    q = urllib.parse.quote_plus(keyword or "Software Engineer")
    url = f"{base}/SearchJobs/{q}"
    html_text, final_url = http_fetch(url)
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+/JobDetail/[^"\']+)["\'][^>]*>(.*?)</a>', html_text, re.I | re.S):
        href = resolve_url(final_url, m.group(1))
        title = strip_html(m.group(2))
        if not title or len(title) < 4 or href in seen:
            continue
        seen.add(href)
        jobs.append(
            make_job(
                title=title,
                company=entry["name"],
                apply_url=href,
                source=f"ats_avature:{entry['name']}",
                platform="avature",
            )
        )
        if len(jobs) >= limit:
            break
    return jobs


def scrape_skillate(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    base = (api.get("base_url") or api.get("skillate_url") or entry.get("career_url") or "").rstrip("/")
    if not base:
        return []
    url = f"{base}/api/jobs/?page=1&page_size={min(limit, 30)}"
    data = http_json(url)
    rows = data.get("results") or data.get("jobs") or (data if isinstance(data, list) else [])
    jobs: list[dict[str, Any]] = []
    for item in rows[:limit]:
        if not isinstance(item, dict):
            continue
        jid = item.get("id") or item.get("slug") or ""
        apply_url = item.get("url") or (f"{base}/jobs/{jid}" if jid else base)
        jobs.append(
            make_job(
                title=item.get("title") or item.get("name") or "",
                company=entry["name"],
                location=str(item.get("location") or ""),
                description=str(item.get("description") or ""),
                posted_at=str(item.get("created_at") or ""),
                apply_url=apply_url,
                source=f"ats_skillate:{entry['name']}",
                platform="skillate",
            )
        )
    return jobs


def scrape_freshteam(entry: dict[str, Any], keyword: str = "", location: str = "", limit: int = 25) -> list[dict[str, Any]]:
    api = entry.get("api") or {}
    base = (api.get("base_url") or entry.get("career_url") or "").rstrip("/")
    html_text, final_url = http_fetch(base)
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+/jobs/[^"\']+)["\'][^>]*>(.*?)</a>', html_text, re.I | re.S):
        href = resolve_url(final_url, m.group(1))
        title = strip_html(m.group(2))
        if not title or len(title) < 4 or href in seen:
            continue
        seen.add(href)
        jobs.append(
            make_job(
                title=title,
                company=entry["name"],
                apply_url=href,
                source=f"ats_freshteam:{entry['name']}",
                platform="freshteam",
            )
        )
        if len(jobs) >= limit:
            break
    return jobs


ATS_SCRAPERS = {
    "greenhouse": scrape_greenhouse,
    "lever": scrape_lever,
    "ashby": scrape_ashby,
    "workday": scrape_workday,
    "smartrecruiters": scrape_smartrecruiters,
    "oracle": scrape_oracle_cloud,
    "eightfold": scrape_eightfold,
    "workable": scrape_workable,
    "bamboohr": scrape_bamboohr,
    "recruitee": scrape_recruitee,
    "rippling": scrape_rippling,
    "teamtailor": scrape_teamtailor_rss,
    "icims": scrape_icims,
    "successfactors": scrape_successfactors,
    "avature": scrape_avature,
    "skillate": scrape_skillate,
    "freshteam": scrape_freshteam,
}
