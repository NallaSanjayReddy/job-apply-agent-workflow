#!/usr/bin/env python3
"""
Self-Contained Naukri.com Job Discovery Engine (`scripts/naukri_jobs_search.py`).

Collects live jobs from your **Naukri Recommended Jobs** (`https://www.naukri.com/mnjuser/recommendedjobs`)
AND **Naukri Keyword Search** pages (`https://www.naukri.com/<slug>-jobs-in-<city>`) using a real
Chrome session (attaches to live CDP port `9222` if running, or opens `~/.sde_job_agent_chrome_profile`):
  - Taps Naukri's own SPA JSON responses (`jobapi/v3/search`, `jobapi/v4/search`, `recommended`, `jobDetails`)
    in memory AND runs a live DOM card extractor (`NAUKRI_DOM_EXTRACT_JS`).
  - Zero credential storage, zero CAPTCHA/OTP bypass: pauses cleanly if login or verification appears.
  - Strictly bounded by `max_runtime_s` (default 180s) so the agent never waits indefinitely.

Usage:
  python scripts/naukri_jobs_search.py --query "Java Spring Boot Microservices" --location "Bengaluru" --experience 4 --days-ago 7 --limit 25
  python scripts/naukri_jobs_search.py --recommended-only --limit 30
"""

from __future__ import annotations

import argparse
import html
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "raw" / "naukri_jobs.json"
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"
NAUKRI_RECOMMENDED_URL = "https://www.naukri.com/mnjuser/recommendedjobs"

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    cleaned = TAG_RE.sub(" ", html.unescape(raw))
    return WS_RE.sub(" ", cleaned).strip()


def _slugify_naukri(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")


def build_naukri_search_url(
    *,
    query: str = "Java Spring Boot Software Engineer",
    location: str = "Bengaluru",
    experience_years: int | None = 4,
    days_ago: int = 7,
) -> str:
    """Build a canonical Naukri.com search URL (e.g. `https://www.naukri.com/java-spring-boot-jobs-in-bengaluru?experience=4&jobAge=7`)."""
    q_slug = _slugify_naukri(query) or "software-engineer"
    loc_slug = _slugify_naukri(location.split(",")[0]) if location.strip() else ""
    if loc_slug and loc_slug != "india":
        path = f"/{q_slug}-jobs-in-{loc_slug}"
    else:
        path = f"/{q_slug}-jobs"

    params: dict[str, str] = {}
    if experience_years is not None and experience_years >= 0:
        params["experience"] = str(int(experience_years))
    if days_ago and days_ago > 0:
        params["jobAge"] = str(int(days_ago))
    qs = f"?{urllib.parse.urlencode(params)}" if params else ""
    return f"https://www.naukri.com{path}{qs}"


def parse_naukri_api_json(payload: Any, *, source_tag: str = "naukri_api") -> list[dict[str, Any]]:
    """Parse Naukri SPA JSON responses (`jobDetails` list from `/jobapi/v3/search` or recommended endpoints)."""
    if not isinstance(payload, dict):
        return []
    raw_items = (
        payload.get("jobDetails")
        or payload.get("jobs")
        or (payload.get("data") or {}).get("jobDetails")
        or []
    )
    if not isinstance(raw_items, list):
        return []

    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("jobTitle") or "").strip()
        company = str(item.get("companyName") or item.get("company") or "").strip()
        if not title or not company:
            continue

        job_id = str(item.get("jobId") or item.get("id") or "").strip()
        jd_url = str(item.get("jdURL") or item.get("jobUrl") or item.get("url") or "").strip()
        if jd_url.startswith("/"):
            jd_url = f"https://www.naukri.com{jd_url}"
        elif not jd_url and job_id:
            jd_url = f"https://www.naukri.com/job-listings-{job_id}"
        if not jd_url or jd_url in seen:
            continue
        seen.add(jd_url)

        placeholders = {
            str(p.get("type") or "").lower(): str(p.get("label") or "").strip()
            for p in (item.get("placeholders") or [])
            if isinstance(p, dict)
        }
        location = str(item.get("location") or placeholders.get("location") or "").strip()
        salary = str(item.get("salary") or placeholders.get("salary") or "").strip()
        exp_str = str(item.get("experience") or placeholders.get("experience") or "").strip()
        tags = str(item.get("tagsAndSkills") or "").strip()
        if isinstance(item.get("tagsAndSkills"), list):
            tags = ", ".join(str(x) for x in item["tagsAndSkills"] if x)
        desc_raw = strip_html(str(item.get("jobDescription") or item.get("description") or ""))
        desc = " | ".join(part for part in (desc_raw, f"Skills: {tags}" if tags else "", f"Experience: {exp_str}" if exp_str else "") if part)

        ext_url = str(item.get("companySiteUrl") or item.get("externalApplyUrl") or item.get("applyRedirectUrl") or "").strip()
        app_links = [{"url": jd_url, "platform": "Naukri"}]
        primary_url = jd_url
        if ext_url.startswith(("http://", "https://")) and "naukri.com" not in urllib.parse.urlparse(ext_url).netloc.lower():
            app_links.insert(0, {"url": ext_url, "platform": "Company Direct"})
            primary_url = ext_url

        jobs.append(
            {
                "job_id": job_id,
                "title": title,
                "company": company,
                "location": location,
                "salary": salary,
                "experience": exp_str,
                "description": desc[:6000],
                "posted_at": str(item.get("footerPlaceholderLabel") or item.get("createdDate") or ""),
                "apply_url": primary_url,
                "naukri_url": jd_url,
                "application_links": app_links,
                "apply_type": "company_site" if primary_url != jd_url else "naukri_native",
                "source": source_tag,
            }
        )
    return jobs


NAUKRI_DOM_EXTRACT_JS = r"""
() => {
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const cards = [];
  const seen = new Set();
  const nodes = document.querySelectorAll(
    'article.jobTuple, div.srp-jobtuple-wrapper, div.cust-job-tuple, div[data-job-id], .jobTuple'
  );
  for (const el of nodes) {
    const titleA = el.querySelector('a.title, a[href*="/job-listings-"], a[title]');
    const compEl = el.querySelector('a.comp-name, a.subTitle, .comp-name, [class*="comp-name"]');
    const locEl = el.querySelector('.locWdth, .loc-wrap, span[title*="Bengaluru" i], span[title*="Hyderabad" i], .location');
    const expEl = el.querySelector('.expwdth, .exp-wrap, .experience');
    const salEl = el.querySelector('.sal-wrap, .salary');
    const descEl = el.querySelector('.job-desc, .job-description');
    const tags = Array.from(el.querySelectorAll('ul.tags-gt li, .tag-li, .dot-gt')).map(t => norm(t.innerText)).filter(Boolean);
    const title = norm(titleA ? (titleA.innerText || titleA.getAttribute('title')) : '');
    const company = norm(compEl ? compEl.innerText : '');
    const href = titleA ? (titleA.href || titleA.getAttribute('href') || '') : '';
    const jobId = el.getAttribute('data-job-id') || (href.match(/(\d{8,})/)?.[1] || '');
    const cleanUrl = href ? href.split('?')[0] : (jobId ? `https://www.naukri.com/job-listings-${jobId}` : '');
    if (!title || !cleanUrl || seen.has(cleanUrl)) continue;
    seen.add(cleanUrl);
    const alreadyApplied = /already applied|applied\b/i.test((el.querySelector('.applied-date, .already-applied')?.innerText) || '');
    cards.push({
      job_id: jobId,
      title,
      company: company || 'Naukri Employer',
      location: norm(locEl ? locEl.innerText : ''),
      experience: norm(expEl ? expEl.innerText : ''),
      salary: norm(salEl ? salEl.innerText : ''),
      description: [norm(descEl ? descEl.innerText : ''), tags.length ? ('Skills: ' + tags.join(', ')) : ''].filter(Boolean).join(' | '),
      apply_url: cleanUrl,
      already_applied: alreadyApplied,
    });
  }
  const body = (document.body ? document.body.innerText : '').toLowerCase();
  return {
    url: window.location.href,
    has_login_wall: Boolean(document.querySelector('input[type="password"]')) && /naukri/i.test(window.location.href),
    has_captcha: /verify you are human|recaptcha|hcaptcha|access denied/i.test(body),
    cards,
  };
}
"""


def parse_naukri_html_cards(html_text: str, *, source_tag: str = "naukri_html") -> list[dict[str, Any]]:
    """Lightweight stdlib HTML parser fallback for Naukri job listing anchors (also used in offline unit tests)."""
    jobs: list[dict[str, Any]] = []
    seen: set[str] = set()
    open_re = re.compile(r"<(?:article|div)[^>]*(?:jobTuple|srp-jobtuple-wrapper|cust-job-tuple)[^>]*>", re.I | re.S)
    title_re = re.compile(r"<a[^>]*class=['\"][^'\"]*title[^'\"]*['\"][^>]*href=['\"]([^'\"]+)['\"][^>]*>(.*?)</a>", re.I | re.S)
    comp_re = re.compile(r"<(?:a|span)[^>]*class=['\"][^'\"]*(?:comp-name|subTitle)[^'\"]*['\"][^>]*>(.*?)</(?:a|span)>", re.I | re.S)
    loc_re = re.compile(r"<span[^>]*class=['\"][^'\"]*(?:locWdth|location)[^'\"]*['\"][^>]*>(.*?)</span>", re.I | re.S)
    desc_re = re.compile(r"<(?:div|span)[^>]*class=['\"][^'\"]*job-desc[^'\"]*['\"][^>]*>(.*?)</(?:div|span)>", re.I | re.S)

    starts = [m.end() for m in open_re.finditer(html_text or "")]
    for idx, pos in enumerate(starts):
        end = starts[idx + 1] if idx + 1 < len(starts) else len(html_text)
        blk = html_text[pos:end]
        mt = title_re.search(blk)
        if not mt:
            continue
        href = mt.group(1).strip()
        if href.startswith("/"):
            href = f"https://www.naukri.com{href}"
        href = href.split("?")[0]
        title = strip_html(mt.group(2))
        mc = comp_re.search(blk)
        company = strip_html(mc.group(1)) if mc else "Naukri Employer"
        ml = loc_re.search(blk)
        location = strip_html(ml.group(1)) if ml else ""
        md = desc_re.search(blk)
        desc = strip_html(md.group(1)) if md else ""
        if not title or not href or href in seen:
            continue
        seen.add(href)
        jobs.append(
            {
                "title": title,
                "company": company,
                "location": location,
                "description": desc,
                "posted_at": "",
                "apply_url": href,
                "naukri_url": href,
                "application_links": [{"url": href, "platform": "Naukri"}],
                "apply_type": "naukri_native",
                "source": source_tag,
            }
        )
    return jobs


def search_naukri_jobs(
    queries: list[dict[str, Any]] | None = None,
    *,
    include_recommended: bool = True,
    recommended_limit: int = 25,
    headless: bool = False,
    cdp_port: int = 9222,
    max_runtime_s: int = 180,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    Discover Naukri.com Recommended Jobs + keyword search jobs via persistent Chrome (or live CDP port 9222).
    Never stores credentials and never bypasses CAPTCHA/OTP gates.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return [], [
            "Playwright is required to fetch Naukri Recommended & Search jobs via Chrome. "
            "Install on your personal PC with: python scripts/setup.py --install-browser"
        ]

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

        tapped_api_jobs: list[dict[str, Any]] = []
        active_source = ["naukri_chrome"]

        def _on_response(resp: Any) -> None:
            try:
                if int(getattr(resp, "status", 0) or 0) != 200:
                    return
                u = str(getattr(resp, "url", "") or "").lower()
                if "naukri.com" not in u or not any(k in u for k in ("jobapi", "recommended", "search", "jobdetails")):
                    return
                ctype = str((getattr(resp, "headers", None) or {}).get("content-type", "")).lower()
                if ctype and "json" not in ctype:
                    return
                data = resp.json()
                tapped_api_jobs.extend(parse_naukri_api_json(data, source_tag=active_source[0]))
            except Exception:
                pass

        try:
            page.on("response", _on_response)
        except Exception:
            pass

        def _visit_and_collect(target_url: str, label: str, limit: int, src_tag: str) -> None:
            if time.monotonic() >= deadline:
                errors.append(f"Naukri discovery stopped at {max_runtime_s}s budget before '{label}'.")
                return
            tapped_api_jobs.clear()
            active_source[0] = src_tag
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
                time.sleep(3.0)
                snap = page.evaluate(NAUKRI_DOM_EXTRACT_JS)
                if snap.get("has_captcha"):
                    errors.append(f"Naukri CAPTCHA / access check on '{label}' — paused without bypassing.")
                    return
                if snap.get("has_login_wall"):
                    if sys.stdin.isatty():
                        input(f"[Naukri | Chrome] Sign in to Naukri inside Chrome for '{label}', then press ENTER... ")
                        time.sleep(2.5)
                        snap = page.evaluate(NAUKRI_DOM_EXTRACT_JS)
                    else:
                        errors.append(f"Naukri login wall on '{label}' — sign in once in isolated Chrome profile.")
                        return

                for _ in range(2):
                    page.mouse.wheel(0, 1200)
                    time.sleep(1.0)
                snap = page.evaluate(NAUKRI_DOM_EXTRACT_JS)

                added = 0
                # Prefer rich API-tapped records first, then supplement with DOM cards
                for j in tapped_api_jobs:
                    if added >= limit:
                        break
                    if j["apply_url"] not in seen_urls:
                        seen_urls.add(j["apply_url"])
                        all_jobs.append(j)
                        added += 1

                for c in snap.get("cards") or []:
                    if added >= limit:
                        break
                    if c.get("already_applied") or c["apply_url"] in seen_urls:
                        continue
                    seen_urls.add(c["apply_url"])
                    all_jobs.append(
                        {
                            "job_id": c.get("job_id", ""),
                            "title": c["title"],
                            "company": c["company"],
                            "location": c.get("location", ""),
                            "salary": c.get("salary", ""),
                            "experience": c.get("experience", ""),
                            "description": c.get("description", ""),
                            "posted_at": "",
                            "apply_url": c["apply_url"],
                            "naukri_url": c["apply_url"],
                            "application_links": [{"url": c["apply_url"], "platform": "Naukri"}],
                            "apply_type": "naukri_native",
                            "source": src_tag,
                        }
                    )
                    added += 1
                print(f"[Naukri | Chrome] '{label}' -> {added} jobs", flush=True)
            except Exception as exc:
                errors.append(f"Naukri Chrome '{label}' failed: {exc}")

        try:
            if include_recommended:
                _visit_and_collect(NAUKRI_RECOMMENDED_URL, "Recommended Jobs", recommended_limit, "naukri_recommended")
            for qspec in (queries or []):
                q = str(qspec.get("query") or "").strip()
                loc = str(qspec.get("location") or "").strip()
                exp = qspec.get("experience_years", 4)
                days = int(qspec.get("days_ago") or 7)
                lim = int(qspec.get("limit") or 20)
                s_url = build_naukri_search_url(query=q, location=loc, experience_years=exp, days_ago=days)
                _visit_and_collect(s_url, f"{q} ({loc})", lim, f"naukri_search:{q[:28]}")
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover Naukri Recommended & Search Jobs via Chrome.")
    parser.add_argument("--query", default="Java Spring Boot Microservices")
    parser.add_argument("--location", default="Bengaluru")
    parser.add_argument("--experience", type=int, default=4)
    parser.add_argument("--days-ago", type=int, default=7)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--recommended-only", action="store_true")
    parser.add_argument("--no-recommended", action="store_true")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    q_list = [] if args.recommended_only else [
        {"query": args.query, "location": args.location, "experience_years": args.experience, "days_ago": args.days_ago, "limit": args.limit}
    ]
    jobs, errs = search_naukri_jobs(
        q_list,
        include_recommended=not args.no_recommended,
        recommended_limit=args.limit,
        headless=args.headless,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"total": len(jobs), "warnings": errs, "jobs": jobs}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Naukri] Saved {len(jobs)} jobs -> {args.output}")


if __name__ == "__main__":
    main()
