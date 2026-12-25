#!/usr/bin/env python3
"""
Stage 2: Deduplicate discovered jobs, prefer direct employer/ATS links (Workday, Greenhouse,
Lever, Ashby, Bullhorn, SmartRecruiters, etc.), and retain supported Google Jobs job-board links
(LinkedIn, Naukri, Indeed, Instahyre, Wellfound) at lower priority so direct employer links always
win when both exist while job-board-only postings route cleanly into scripts/job_board_appliers.py.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "search_queries.json"
DEFAULT_REGISTRY = ROOT / "config" / "companies_registry.json"
DEFAULT_CATALOG = ROOT / "config" / "career_pages_catalog.json"
DEFAULT_INPUT = ROOT / "data" / "raw" / "discovered_jobs.json"
DEFAULT_OUTPUT = ROOT / "data" / "filtered" / "filtered_jobs.json"

TRACKING_PARAM_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "trk", "ref", "src", "source", "li_", "gh_src")
TRACKING_EXACT_KEYS = {"sa", "usg", "ved", "ei", "sxsrf", "si", "s", "origin", "from", "campaign", "medium"}
KEEP_QUERY_KEYS = {"gh_jid", "jid", "jobid", "job_id", "id", "req", "reqid", "postingid", "openingid", "pid", "positionid", "jk", "vjk"}

ATS_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("workday", ("myworkdayjobs.com", "workday.com", "wd1.", "wd3.", "wd5.")),
    ("greenhouse", ("greenhouse.io", "boards.greenhouse.io", "job-boards.greenhouse.io")),
    ("lever", ("lever.co", "jobs.lever.co")),
    ("ashby", ("ashbyhq.com", "jobs.ashbyhq.com")),
    ("bullhorn", ("bullhornstaffing.com",)),
    ("smartrecruiters", ("smartrecruiters.com",)),
    ("icims", ("icims.com",)),
    ("bamboohr", ("bamboohr.com",)),
    ("jobvite", ("jobvite.com",)),
    ("taleo", ("taleo.net",)),
    ("successfactors", ("successfactors.com", "successfactors.eu")),
    ("oracle_cloud", ("oraclecloud.com",)),
    ("workable", ("workable.com",)),
    ("eightfold", ("eightfold.ai",)),
    ("phenom", ("phenompeople.com",)),
    ("recruitee", ("recruitee.com",)),
    ("breezy", ("breezy.hr",)),
]

ATS_PRIORITY = {
    "greenhouse": 100,
    "lever": 98,
    "ashby": 96,
    "workday": 94,
    "bullhorn": 91,
    "smartrecruiters": 90,
    "oracle_cloud": 85,
    "icims": 82,
    "bamboohr": 80,
    "workable": 78,
    "eightfold": 76,
    "phenom": 75,
    "jobvite": 74,
    "successfactors": 72,
    "taleo": 70,
    "company_career_site": 88,
    "linkedin": 65,
    "naukri": 64,
    "indeed": 63,
    "instahyre": 62,
    "wellfound": 61,
}


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (value or "").lower())).strip()


def clean_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url or not url.startswith(("http://", "https://")):
        return ""
    parsed = urlparse(url)
    kept_qs = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=False):
        kl = k.lower()
        is_tracking = kl in TRACKING_EXACT_KEYS or any(kl.startswith(p) for p in TRACKING_PARAM_PREFIXES)
        if kl in KEEP_QUERY_KEYS or not is_tracking:
            kept_qs.append((k, v))
    cleaned = parsed._replace(
        scheme="https" if parsed.scheme == "http" else parsed.scheme,
        netloc=parsed.netloc.lower(),
        query=urlencode(kept_qs),
        fragment="",
    )
    return urlunparse(cleaned).rstrip("/")


def domain_matches(host: str, domain_list: list[str]) -> bool:
    host = host.lower().removeprefix("www.")
    for d in domain_list:
        dl = d.lower().removeprefix("www.")
        if host == dl or host.endswith("." + dl):
            return True
    return False


def classify_url(
    url: str,
    company: str,
    allowed_domains: list[str],
    blocked_domains: list[str],
) -> tuple[bool, str, int]:
    """Return (is_direct_employer_or_ats, ats_platform, priority_score)."""
    if not url:
        return False, "invalid", 0
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()

    if not host or domain_matches(host, blocked_domains):
        return False, "aggregator", 0

    # Allow Google's own direct careers portal while blocking Google Search redirect links
    if "google.com" in host:
        if host == "careers.google.com" or "/about/careers" in path:
            return True, "company_career_site", ATS_PRIORITY["company_career_site"]
        return False, "aggregator", 0

    # Allow LinkedIn Job postings (priority 65 -> direct ATS links 70-100 always win on dedupe!)
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        if "/jobs/view/" in path or "/jobs/" in path:
            return True, "linkedin", ATS_PRIORITY["linkedin"]
        return False, "aggregator", 0

    # Allow Naukri job listings (priority 64 -> direct ATS links 70-100 always win on dedupe!)
    if host == "naukri.com" or host.endswith(".naukri.com"):
        if "/job-listings" in path or "/mnjuser/" in path or "/job/" in path:
            return True, "naukri", ATS_PRIORITY["naukri"]
        return False, "aggregator", 0

    # Allow Indeed job postings returned by Google Jobs (priority 63 -> direct ATS 70-100 always wins!)
    if host == "indeed.com" or host.endswith(".indeed.com"):
        ql = (parsed.query or "").lower()
        if any(p in path for p in ("/viewjob", "/rc/clk", "/pagead/clk", "/job/", "/jobs")) or "jk=" in ql or "vjk=" in ql or "smartapply.indeed.com" in host:
            return True, "indeed", ATS_PRIORITY["indeed"]
        return False, "aggregator", 0

    # Allow Instahyre job postings (priority 62)
    if host == "instahyre.com" or host.endswith(".instahyre.com"):
        if any(p in path for p in ("/job-", "/jobs/", "/candidate/opportunities")):
            return True, "instahyre", ATS_PRIORITY["instahyre"]
        return False, "aggregator", 0

    # Allow Wellfound job postings (priority 61)
    if host == "wellfound.com" or host.endswith(".wellfound.com"):
        if "/jobs/" in path or "/l/" in path:
            return True, "wellfound", ATS_PRIORITY["wellfound"]
        return False, "aggregator", 0

    for ats_name, needles in ATS_PATTERNS:
        if any(n in host for n in needles):
            return True, ats_name, ATS_PRIORITY.get(ats_name, 70)

    if "gh_jid=" in (parsed.query or "").lower():
        return True, "greenhouse", ATS_PRIORITY["greenhouse"]

    if domain_matches(host, allowed_domains):
        return True, "company_career_site", ATS_PRIORITY["company_career_site"]

    # Heuristic: direct employer career subdomain/path or company-name domain match
    comp_tokens = [t for t in normalize_text(company).split() if len(t) >= 3 and t not in {"inc", "llc", "ltd", "pvt", "corp", "technologies", "solutions", "india", "software", "systems"}]
    host_clean = re.sub(r"[^a-z0-9]", "", host)
    looks_like_company = any(tok in host_clean for tok in comp_tokens)
    looks_like_career_path = any(
        hint in host or hint in path
        for hint in ("career", "careers", "jobs.", "/jobs", "/apply", "/opening", "/positions", "/requisition")
    )
    if looks_like_company or looks_like_career_path:
        return True, "company_career_site", ATS_PRIORITY["company_career_site"]

    return False, "unknown_third_party", 0


def extract_candidate_urls(job: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for key in ("apply_url", "application_url", "url", "link", "job_url", "direct_url"):
        val = job.get(key)
        if isinstance(val, str) and val.strip():
            urls.append(val.strip())
    for list_key in ("apply_options", "application_links", "apply_links", "links", "urls"):
        opts = job.get(list_key)
        if isinstance(opts, list):
            for item in opts:
                if isinstance(item, str) and item.strip():
                    urls.append(item.strip())
                elif isinstance(item, dict):
                    for uk in ("link", "url", "href", "apply_url"):
                        v = item.get(uk)
                        if isinstance(v, str) and v.strip():
                            urls.append(v.strip())
    # Preserve order while removing exact duplicates
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        cu = clean_url(u)
        if cu and cu not in seen:
            seen.add(cu)
            out.append(cu)
    return out


def normalize_job(raw: dict[str, Any]) -> dict[str, Any]:
    title = str(raw.get("title") or raw.get("job_title") or raw.get("position") or "").strip()
    company = str(raw.get("company") or raw.get("company_name") or raw.get("employer") or raw.get("publisher") or "").strip()
    location = str(raw.get("location") or raw.get("locations") or "").strip()
    description = str(raw.get("description") or raw.get("job_description") or raw.get("desc") or raw.get("snippet") or "").strip()
    posted = str(raw.get("posted_at") or raw.get("time_posted") or raw.get("posted") or raw.get("updated_at") or raw.get("date") or "").strip()
    salary = str(raw.get("salary") or "").strip()
    source = str(raw.get("source") or "unknown").strip()
    return {
        "title": title,
        "company": company,
        "location": location,
        "description": description,
        "posted_at": posted,
        "salary": salary,
        "source": source,
        "candidate_urls": extract_candidate_urls(raw),
    }


def filter_and_dedupe(
    raw_jobs: list[dict[str, Any]],
    allowed_domains: list[str],
    blocked_domains: list[str],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    stats = {
        "total_raw": len(raw_jobs),
        "dropped_missing_fields": 0,
        "dropped_non_direct_or_aggregator": 0,
        "dropped_duplicates": 0,
        "kept_direct_jobs": 0,
    }

    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    seen_urls: set[str] = set()

    for raw in raw_jobs:
        job = normalize_job(raw)
        if not job["title"] or not job["company"]:
            stats["dropped_missing_fields"] += 1
            continue

        best_url = ""
        best_ats = ""
        best_prio = -1
        for u in job["candidate_urls"]:
            ok, ats, prio = classify_url(u, job["company"], allowed_domains, blocked_domains)
            if ok and prio > best_prio:
                best_url, best_ats, best_prio = u, ats, prio

        if not best_url:
            stats["dropped_non_direct_or_aggregator"] += 1
            continue

        dedupe_key = (normalize_text(job["company"]), normalize_text(job["title"]))
        record = {
            "title": job["title"],
            "company": job["company"],
            "location": job["location"],
            "description": job["description"],
            "posted_at": job["posted_at"],
            "salary": job.get("salary", ""),
            "source": job["source"],
            "apply_url": best_url,
            "ats_platform": best_ats,
            "ats_priority": best_prio,
            "all_direct_urls": [
                u for u in job["candidate_urls"]
                if classify_url(u, job["company"], allowed_domains, blocked_domains)[0]
            ],
        }

        if best_url in seen_urls:
            stats["dropped_duplicates"] += 1
            continue

        if dedupe_key in by_key:
            existing = by_key[dedupe_key]
            # Keep the higher-priority ATS link or richer description
            if (best_prio, len(job["description"])) > (existing["ats_priority"], len(existing["description"])):
                seen_urls.discard(existing["apply_url"])
                by_key[dedupe_key] = record
                seen_urls.add(best_url)
            stats["dropped_duplicates"] += 1
            continue

        by_key[dedupe_key] = record
        seen_urls.add(best_url)

    kept = sorted(by_key.values(), key=lambda x: (-x["ats_priority"], x["company"].lower(), x["title"].lower()))
    stats["kept_direct_jobs"] = len(kept)
    return kept, stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Deduplicate jobs and keep only direct employer/ATS links.")
    parser.add_argument("--input", type=pathlib.Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--config", type=pathlib.Path, default=DEFAULT_CONFIG)
    args = parser.parse_args()

    cfg = json.loads(args.config.read_text(encoding="utf-8"))
    allowed_domains = list(cfg.get("allowed_ats_domains", []))
    if DEFAULT_REGISTRY.exists():
        try:
            reg = json.loads(DEFAULT_REGISTRY.read_text(encoding="utf-8"))
            allowed_domains.extend(c.get("domain", "") for c in reg.get("companies", []) if c.get("domain"))
        except Exception:
            pass
    if DEFAULT_CATALOG.exists():
        try:
            cat = json.loads(DEFAULT_CATALOG.read_text(encoding="utf-8"))
            allowed_domains.extend(cat.get("direct_career_domains", []))
        except Exception:
            pass
    raw_data = json.loads(args.input.read_text(encoding="utf-8"))
    raw_jobs = raw_data if isinstance(raw_data, list) else raw_data.get("jobs", [])

    kept, stats = filter_and_dedupe(
        raw_jobs,
        allowed_domains=allowed_domains,
        blocked_domains=cfg.get("blocked_aggregator_domains", []),
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps({"stats": stats, "jobs": kept}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"[Stage 2] Filtered & deduplicated: {json.dumps(stats)}")
    print(f"[Stage 2] Wrote {len(kept)} direct employer/ATS jobs -> {args.output}")


if __name__ == "__main__":
    main()
