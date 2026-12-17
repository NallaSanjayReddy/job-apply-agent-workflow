#!/usr/bin/env python3
"""
Stage 4: Self-Contained Application Prep Packets, Queue Tracker, and Safe Autofill / Portal Opener

Safety Guardrails:
  - Default mode is --mode dry-run (prepares all artifacts without touching any browser).
  - NEVER clicks final Submit automatically.
  - Flags all sensitive fields (work authorization, sponsorship, salary/CTC, notice period,
    criminal history, relocation, education & employment dates) for manual review.
  - Uses our built-in scripts/ats_autofill.py for safe non-sensitive Playwright autofill.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import subprocess
import sys
import webbrowser
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "data" / "matched" / "high_relevance_jobs.json"
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_TRACKER_CSV = ROOT / "data" / "applications_tracker.csv"
DEFAULT_TRACKER_MD = ROOT / "data" / "applications_tracker.md"
PACKETS_DIR = ROOT / "data" / "matched" / "packets"
AUTOFILL_URLS_TXT = ROOT / "data" / "matched" / "autofill_urls.txt"
ATS_AUTOFILL_SCRIPT = ROOT / "scripts" / "ats_autofill.py"

AUTOFILL_SUPPORTED_ATS = {
    "workday", "lever", "greenhouse", "ashby",
    "smartrecruiters", "workable", "bamboohr", "recruitee", "rippling",
}
ACTIONED_STATUSES = {"OPENED_FOR_MANUAL_REVIEW", "QUEUED_AUTOFILL_REVIEW", "APPLIED", "SUBMITTED"}


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60] or "job"


def load_existing_tracker_urls(csv_path: pathlib.Path, *, mode: str = "dry-run") -> set[str]:
    """
    In dry-run mode, skip any URL already in the tracker to avoid duplicate dry-run rows.
    In autofill / open-portals mode, ONLY skip URLs whose latest status was already actioned
    (so PREPARED_DRY_RUN or AUTOFILL_FAILED jobs flow cleanly into Chrome on the next step!).
    """
    if not csv_path.exists():
        return set()
    latest_status: dict[str, str] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            u = (row.get("apply_url") or "").strip()
            if u:
                latest_status[u] = (row.get("status") or "").strip()
    if mode == "dry-run":
        return set(latest_status.keys())
    return {u for u, st in latest_status.items() if st in ACTIONED_STATUSES}


def write_job_packet(job: dict[str, Any], profile: dict[str, Any]) -> pathlib.Path:
    PACKETS_DIR.mkdir(parents=True, exist_ok=True)
    cand = profile["candidate"]
    filename = f"{job['relevance_score']:03d}_{slugify(job['company'])}_{slugify(job['title'])}.md"
    packet_path = PACKETS_DIR / filename

    matched = ", ".join(job.get("matched_skills") or []) or "General SDE match"
    bd = job.get("score_breakdown") or {}
    resume_name = pathlib.Path(str(cand.get("resume_docx_path") or "resume.docx")).name
    content = f"""# Application Prep Packet — {job['company']} | {job['title']}

- **Direct Career Portal URL:** {job['apply_url']}
- **ATS Platform:** `{job['ats_platform']}`
- **Location:** {job.get('location') or 'Unspecified'}
- **Relevance Score:** **{job['relevance_score']}/100** (`{job['tier']}`)
  - Title Fit: {bd.get('title_fit', '-')}/28 | Skills: {bd.get('skill_overlap', '-')}/42 | Exp: {bd.get('experience_fit', '-')}/12 | Location: {bd.get('location_fit', '-')}/10 | ATS: {bd.get('ats_readiness', '-')}/8
- **Matched Skills:** {matched}
- **Detected Experience Requirement:** {job.get('required_years_detected', 'unspecified')}

## Ready-to-Use Factual Profile Data
- **Full Name:** {cand['full_name']}
- **Email:** {cand['email']}
- **Phone:** {cand['phone']}
- **LinkedIn:** {cand['linkedin_url']}
- **GitHub:** {cand['github_url']}
- **Resume File:** `{cand['resume_docx_path']}`

## Suggested Short "Why I'm a Fit" Pitch (Grounded in Candidate Profile)
> {cand.get('current_title', 'Software Engineer')} with {cand.get('years_of_experience', '')}+ years of experience and direct alignment with this role's stack ({matched}). Focused on building reliable, scalable production systems.

## Mandatory Manual Review Checklist Before Clicking Submit
- [ ] Work authorization & visa sponsorship status
- [ ] Current CTC / Expected CTC / Notice Period
- [ ] Relocation / Hybrid / Remote expectations
- [ ] Education dates & Employment start/end dates
- [ ] Criminal history / EEO / legal disclosures
- [ ] Final review of uploaded resume (`{resume_name}`) — **Click Submit manually**
"""
    packet_path.write_text(content, encoding="utf-8")
    return packet_path


def append_tracker(rows: list[dict[str, Any]], csv_path: pathlib.Path, md_path: pathlib.Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["timestamp", "company", "title", "location", "relevance_score", "ats_platform", "status", "apply_url", "packet_file"]
    write_header = not csv_path.exists()
    with csv_path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        for r in rows:
            writer.writerow(r)

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        all_rows = list(csv.DictReader(f))

    md_lines = [
        "# SDE Direct Career Portal Applications Tracker",
        "",
        f"_Last updated: {dt.datetime.now().isoformat(timespec='seconds')} | Total tracked: {len(all_rows)}_",
        "",
        "| Date | Score | Company | Role | ATS | Status | Portal |",
        "| :--- | :---: | :--- | :--- | :---: | :--- | :--- |",
    ]
    for r in reversed(all_rows):
        safe_comp = str(r["company"]).replace("|", "/")
        safe_title = str(r["title"]).replace("|", "/")
        md_lines.append(
            f"| {r['timestamp'][:10]} | **{r['relevance_score']}** | {safe_comp} | {safe_title} "
            f"| `{r['ats_platform']}` | `{r['status']}` | [Open]({r['apply_url']}) |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare tailoring packets, autofill URL queue, and safe review actions.")
    parser.add_argument("--input", type=pathlib.Path, default=DEFAULT_INPUT)
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--mode", choices=("dry-run", "open-portals", "autofill"), default="dry-run")
    parser.add_argument("--max-apply", type=int, default=10, help="Max high-relevance jobs to queue per run.")
    parser.add_argument("--include-already-tracked", action="store_true")
    args = parser.parse_args()

    profile_path = args.profile if args.profile.exists() else (ROOT / "config" / "candidate_profile.example.json")
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    data = json.loads(args.input.read_text(encoding="utf-8"))
    jobs: list[dict[str, Any]] = data if isinstance(data, list) else data.get("jobs", [])

    already_tracked = set() if args.include_already_tracked else load_existing_tracker_urls(DEFAULT_TRACKER_CSV, mode=args.mode)
    selected = [j for j in jobs if j["apply_url"] not in already_tracked][: args.max_apply]

    if not selected:
        print("[Stage 4] No new high-relevance jobs to process.")
        return

    autofill_urls: list[str] = []
    other_urls: list[str] = []
    packets_by_url: dict[str, pathlib.Path] = {}
    now = dt.datetime.now().isoformat(timespec="seconds")

    for j in selected:
        pkt = write_job_packet(j, profile)
        packets_by_url[j["apply_url"]] = pkt
        if j.get("ats_platform") in AUTOFILL_SUPPORTED_ATS:
            autofill_urls.append(j["apply_url"])
        else:
            other_urls.append(j["apply_url"])

    AUTOFILL_URLS_TXT.parent.mkdir(parents=True, exist_ok=True)
    AUTOFILL_URLS_TXT.write_text("\n".join(autofill_urls) + ("\n" if autofill_urls else ""), encoding="utf-8")
    print(f"[Stage 4] Wrote {len(autofill_urls)} direct ATS autofill URLs -> {AUTOFILL_URLS_TXT}")
    print(f"[Stage 4] Generated {len(selected)} application prep packets -> {PACKETS_DIR}")

    autofill_ok = False
    if args.mode == "open-portals":
        for j in selected:
            print(f"[Stage 4 | Open Portal] {j['company']} - {j['title']} ({j['apply_url']})")
            webbrowser.open_new_tab(j["apply_url"])

    elif args.mode == "autofill":
        if autofill_urls:
            print(f"[Stage 4 | Autofill] Launching built-in ats_autofill.py (manual Submit required) for {len(autofill_urls)} ATS jobs...")
            res = subprocess.run(
                [sys.executable, str(ATS_AUTOFILL_SCRIPT), "--urls-file", str(AUTOFILL_URLS_TXT), "--profile", str(profile_path), "--max-tabs", str(args.max_apply)],
                check=False,
            )
            autofill_ok = (res.returncode == 0)
            if not autofill_ok:
                print(
                    f"[Stage 4 | Autofill] WARN ats_autofill.py exited with code {res.returncode}. "
                    "Jobs marked AUTOFILL_FAILED so they can be retried once Playwright/Chrome is available.",
                    flush=True,
                )
        for u in other_urls:
            print(f"[Stage 4 | Open Portal] Opening direct company career site for manual review: {u}")
            webbrowser.open_new_tab(u)

    tracker_rows: list[dict[str, Any]] = []
    for j in selected:
        status = "PREPARED_DRY_RUN"
        if args.mode == "open-portals":
            status = "OPENED_FOR_MANUAL_REVIEW"
        elif args.mode == "autofill":
            if j.get("ats_platform") in AUTOFILL_SUPPORTED_ATS:
                status = "QUEUED_AUTOFILL_REVIEW" if autofill_ok else "AUTOFILL_FAILED"
            else:
                status = "OPENED_FOR_MANUAL_REVIEW"
        tracker_rows.append(
            {
                "timestamp": now,
                "company": j["company"],
                "title": j["title"],
                "location": j.get("location", ""),
                "relevance_score": j["relevance_score"],
                "ats_platform": j["ats_platform"],
                "status": status,
                "apply_url": j["apply_url"],
                "packet_file": str(packets_by_url[j["apply_url"]]),
            }
        )

    append_tracker(tracker_rows, DEFAULT_TRACKER_CSV, DEFAULT_TRACKER_MD)
    print(f"[Stage 4] Updated application tracker -> {DEFAULT_TRACKER_MD}")


if __name__ == "__main__":
    main()
