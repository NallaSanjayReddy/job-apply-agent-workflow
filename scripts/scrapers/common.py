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
