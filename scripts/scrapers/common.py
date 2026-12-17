"""Shared HTTP, HTML cleaning, and job-normalization utilities for all career portal scrapers."""

from __future__ import annotations

import gzip
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
SCRIPT_STYLE_RE = re.compile(r"<(script|style|noscript)\b[^>]*>.*?</\1>", re.I | re.S)


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    cleaned = SCRIPT_STYLE_RE.sub(" ", raw)
    cleaned = html.unescape(cleaned)
    cleaned = TAG_RE.sub(" ", cleaned)
    return WS_RE.sub(" ", cleaned).strip()


def http_fetch(
    url: str,
    *,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 12,
    retries_429: int = 1,
) -> tuple[str, str]:
    """Fetch URL returning (decoded_text, final_url) with gzip support and polite 429 retry."""
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html, application/xml;q=0.9, */*;q=0.8",
        "Accept-Encoding": "gzip",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if headers:
        req_headers.update(headers)
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    attempt = 0
    while True:
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return raw.decode("utf-8", errors="replace"), resp.geturl()
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < retries_429:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                delay = min(4.0, float(retry_after)) if (retry_after and retry_after.isdigit()) else 2.0
                time.sleep(delay)
                attempt += 1
                continue
            raise


def http_json(
    url: str,
    *,
    method: str = "GET",
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 12,
) -> Any:
    text, _ = http_fetch(
        url,
        method=method,
        json_body=json_body,
        headers={"Accept": "application/json", **(headers or {})},
        timeout=timeout,
    )
    return json.loads(text)


def make_job(
    *,
    title: str,
    company: str,
    apply_url: str,
    location: str = "",
    description: str = "",
    posted_at: str = "",
    salary: str = "",
    source: str = "",
    platform: str = "",
) -> dict[str, Any]:
    return {
        "title": (title or "").strip(),
        "company": (company or "").strip(),
        "location": (location or "").strip(),
        "description": strip_html(description or ""),
        "posted_at": str(posted_at or "").strip(),
        "salary": str(salary or "").strip(),
        "apply_url": (apply_url or "").strip(),
        "source": source or f"scraper:{platform}",
        "platform": platform or "unknown",
    }


def resolve_url(base_url: str, href: str) -> str:
    if not href:
        return ""
    return urllib.parse.urljoin(base_url, href.strip())


ENG_TITLE_HINTS = (
    "software engineer", "software developer", "sde", "backend", "java",
    "distributed", "platform", "microservices", "full stack", "fullstack",
    "ai engineer", "ml engineer", "llm", "engineer", "developer", "architect",
)


def prioritize_jobs(
    jobs: list[dict[str, Any]],
    *,
    keyword: str = "",
    location: str = "",
    preferred_locations: list[str] | None = None,
    limit: int = 30,
) -> list[dict[str, Any]]:
    """Rank scraped board openings so engineering/keyword & preferred-location roles come before unrelated roles."""
    if not jobs:
        return []
    kw_tokens = [t.lower() for t in re.split(r"[^a-zA-Z0-9]+", keyword or "") if len(t) >= 3]
    loc_hints: list[str] = []
    if location:
        loc_hints.extend(p.strip().lower() for p in re.split(r"[,;/]+", location) if p.strip())
    if preferred_locations:
        loc_hints.extend(p.strip().lower() for p in preferred_locations if p and p.strip())
    if any(h in ("india", "bengaluru", "bangalore", "hyderabad") for h in loc_hints):
        for extra in ("bengaluru", "bangalore", "hyderabad", "india", "remote"):
            if extra not in loc_hints:
                loc_hints.append(extra)

    def _score(idx_job: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
        idx, j = idx_job
        title_l = (j.get("title") or "").lower()
        loc_l = (j.get("location") or "").lower()
        desc_l = (j.get("description") or "")[:600].lower()

        kw_pts = 0
        if keyword and keyword.lower() in title_l:
            kw_pts += 6
        kw_pts += sum(2 for tok in kw_tokens if tok in title_l)
        if any(h in title_l for h in ENG_TITLE_HINTS):
            kw_pts += 3
        elif kw_tokens and any(tok in desc_l for tok in kw_tokens):
            kw_pts += 1

        loc_pts = 0
        if loc_hints and any(lh in loc_l for lh in loc_hints):
            loc_pts += 5
        elif "remote" in loc_l or "remote" in title_l:
            loc_pts += 2

        return (kw_pts + loc_pts, loc_pts, -idx)

    ranked = [j for _, j in sorted(enumerate(jobs), key=_score, reverse=True)]
    return ranked[:limit]

