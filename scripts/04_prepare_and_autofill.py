#!/usr/bin/env python3
"""
Stage 4: Self-Contained Application Prep Packets, Verified Queue Tracker & Automated Chrome Apply

Modes:
  - --mode dry-run      : Prepares prep packets & URL queue without opening Chrome.
  - --mode auto-apply   : Launches scripts/ats_autofill.py with continuous Chrome DevTools DOM/JS
                          inspection, verified answers from config/candidate_profile.json, Gmail OTP
                          verification code lookup, and automatic verified Submit.
  - --mode autofill     : Same verified auto-apply flow (pass --no-submit to pause before Submit).
  - --mode open-portals : Opens direct career portal tabs in the default browser.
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
AUTOFILL_REPORT_JSON = ROOT / "data" / "matched" / "autofill_report.json"
ATS_AUTOFILL_SCRIPT = ROOT / "scripts" / "ats_autofill.py"

AUTOFILL_SUPPORTED_ATS = {
    "workday", "lever", "greenhouse", "ashby", "bullhorn",
    "smartrecruiters", "workable", "bamboohr", "recruitee", "rippling",
    "oracle_cloud", "icims", "eightfold", "phenom", "jobvite", "successfactors", "taleo",
    "company_career_site", "linkedin", "naukri", "indeed", "instahyre", "wellfound",
}
# Once a job reaches one of these statuses, subsequent autofill/open-portals runs skip it to prevent duplicates.
# PREPARED_DRY_RUN, AUTOFILL_FAILED, FILLED_PENDING_SUBMIT, NO_FORM_DETECTED, and VALIDATION_ERROR remain retryable!
ACTIONED_STATUSES = {
    "SUBMITTED_CONFIRMED",
    "APPLIED",
    "SUBMITTED",
    "QUEUED_AUTOFILL_REVIEW",
    "OPENED_FOR_MANUAL_REVIEW",
}

TRACKER_FIELDNAMES = [
    "timestamp",
    "company",
    "title",
    "location",
    "relevance_score",
    "ats_platform",
    "status",
    "verified_fields",
    "resume_verified",
    "confirmation_evidence",
    "apply_url",
    "packet_file",
]


def _open_in_chrome(url: str) -> None:
    """Open URL explicitly in Google Chrome (or Playwright Chromium), avoiding Windows default Edge."""
    import os
    import shutil

    local_app = os.environ.get("LOCALAPPDATA") or ""
    candidates = [
        os.environ.get("CHROME_PATH"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        str(pathlib.Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe") if local_app else None,
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
    ]
    chrome_bin = next((c for c in candidates if c and "msedge" not in c.lower() and pathlib.Path(c).is_file()), None)
    if chrome_bin:
        try:
            subprocess.Popen([chrome_bin, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except Exception:
            pass
    webbrowser.open_new_tab(url)


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:60] or "job"


def load_existing_tracker_urls(csv_path: pathlib.Path, *, mode: str = "dry-run") -> set[str]:
    """
    In dry-run mode, skip any URL already in the tracker to avoid duplicate dry-run rows.
    In autofill / open-portals mode, ONLY skip URLs whose latest status is confirmed/actioned
    (so PREPARED_DRY_RUN, AUTOFILL_FAILED, or FILLED_PENDING_SUBMIT jobs flow cleanly into Chrome!).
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


def load_autofill_report_by_url(report_path: pathlib.Path) -> dict[str, dict[str, Any]]:
    if not report_path.exists():
        return {}
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for rec in data.get("results") or []:
        orig = (rec.get("original_url") or "").strip()
        if orig:
            out[orig] = rec
    return out


def write_job_packet(job: dict[str, Any], profile: dict[str, Any], packets_dir: pathlib.Path | None = None) -> pathlib.Path:
    target_dir = packets_dir or PACKETS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    cand = profile["candidate"]
    filename = f"{job['relevance_score']:03d}_{slugify(job['company'])}_{slugify(job['title'])}.md"
    packet_path = target_dir / filename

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
    existing_rows: list[dict[str, Any]] = []
    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            existing_rows = list(csv.DictReader(f))

    normalized_all: list[dict[str, Any]] = []
    for r in existing_rows + rows:
        normalized_all.append({k: r.get(k, "") for k in TRACKER_FIELDNAMES})

    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TRACKER_FIELDNAMES)
        writer.writeheader()
        for r in normalized_all:
            writer.writerow(r)

    md_lines = [
        "# SDE Direct Career Portal Applications Tracker",
        "",
        f"_Last updated: {dt.datetime.now().isoformat(timespec='seconds')} | Total tracked: {len(normalized_all)}_",
        "",
        "| Date | Score | Company | Role | ATS | Status | Filled | Resume | Confirmation | Portal |",
        "| :--- | :---: | :--- | :--- | :---: | :--- | :---: | :---: | :--- | :--- |",
    ]
    for r in reversed(normalized_all):
        safe_comp = str(r["company"]).replace("|", "/")
        safe_title = str(r["title"]).replace("|", "/")
        safe_ev = str(r.get("confirmation_evidence") or "-").replace("|", "/")[:60]
        filled_col = str(r.get("verified_fields") or "-")
        resume_col = str(r.get("resume_verified") or "-")
        md_lines.append(
            f"| {r['timestamp'][:10]} | **{r['relevance_score']}** | {safe_comp} | {safe_title} "
            f"| `{r['ats_platform']}` | `{r['status']}` | {filled_col} | {resume_col} | {safe_ev} | [Open]({r['apply_url']}) |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare tailoring packets, autofill URL queue, and verified review actions.")
    parser.add_argument("--input", type=pathlib.Path, default=DEFAULT_INPUT)
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--tracker-csv", type=pathlib.Path, default=DEFAULT_TRACKER_CSV)
    parser.add_argument("--tracker-md", type=pathlib.Path, default=DEFAULT_TRACKER_MD)
    parser.add_argument("--packets-dir", type=pathlib.Path, default=PACKETS_DIR)
    parser.add_argument("--autofill-urls-file", type=pathlib.Path, default=AUTOFILL_URLS_TXT)
    parser.add_argument("--autofill-report", type=pathlib.Path, default=AUTOFILL_REPORT_JSON)
    parser.add_argument("--autofill-script", type=pathlib.Path, default=ATS_AUTOFILL_SCRIPT)
    parser.add_argument("--mode", choices=("dry-run", "open-portals", "autofill", "auto-apply"), default="dry-run")
    parser.add_argument("--no-submit", action="store_true", help="Optional: fill fields & pause before clicking final Submit.")
    parser.add_argument("--max-runtime", type=int, default=300, help="Hard execution time limit in seconds for auto-apply (default: 300 = 5 minutes).")
    parser.add_argument("--max-apply", type=int, default=10, help="Max high-relevance jobs to queue per run.")
    parser.add_argument("--include-already-tracked", action="store_true")
    args = parser.parse_args()

    profile_path = args.profile if args.profile.exists() else (ROOT / "config" / "candidate_profile.example.json")
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    data = json.loads(args.input.read_text(encoding="utf-8"))
    jobs: list[dict[str, Any]] = data if isinstance(data, list) else data.get("jobs", [])

    already_tracked = set() if args.include_already_tracked else load_existing_tracker_urls(args.tracker_csv, mode=args.mode)
    selected = [j for j in jobs if j["apply_url"] not in already_tracked][: args.max_apply]

    if not selected:
        print("[Stage 4] No new high-relevance jobs to process.")
        return

    autofill_urls: list[str] = []
    autofill_jobs_meta: list[dict[str, str]] = []
    other_urls: list[str] = []
    packets_by_url: dict[str, pathlib.Path] = {}
    now = dt.datetime.now().isoformat(timespec="seconds")

    for j in selected:
        pkt = write_job_packet(j, profile, packets_dir=args.packets_dir)
        packets_by_url[j["apply_url"]] = pkt
        if j.get("ats_platform") in AUTOFILL_SUPPORTED_ATS:
            autofill_urls.append(j["apply_url"])
            autofill_jobs_meta.append(
                {
                    "apply_url": j["apply_url"],
                    "company": str(j.get("company") or ""),
                    "title": str(j.get("title") or ""),
                    "ats_platform": str(j.get("ats_platform") or ""),
                }
            )
        else:
            other_urls.append(j["apply_url"])

    args.autofill_urls_file.parent.mkdir(parents=True, exist_ok=True)
    args.autofill_urls_file.write_text("\n".join(autofill_urls) + ("\n" if autofill_urls else ""), encoding="utf-8")
    autofill_jobs_json = args.autofill_urls_file.with_name("autofill_jobs.json")
    autofill_jobs_json.write_text(json.dumps({"jobs": autofill_jobs_meta}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[Stage 4] Wrote {len(autofill_urls)} direct ATS autofill URLs -> {args.autofill_urls_file}")
    print(f"[Stage 4] Generated {len(selected)} application prep packets -> {args.packets_dir}")

    autofill_ok = False
    autofill_timed_out = False
    autofill_results_by_url: dict[str, dict[str, Any]] = {}
    if args.mode == "open-portals":
        for j in selected:
            print(f"[Stage 4 | Open Portal] {j['company']} - {j['title']} ({j['apply_url']})")
            _open_in_chrome(j["apply_url"])

    elif args.mode in ("autofill", "auto-apply"):
        if autofill_urls:
            # Clear stale report so we never mix previous run results with this run
            if args.autofill_report.exists():
                try:
                    args.autofill_report.unlink()
                except Exception:
                    pass
            is_auto = not args.no_submit
            max_rt = max(5, int(args.max_runtime))
            mode_label = "VERIFIED AUTO-APPLY + GMAIL OTP + AUTO-SUBMIT" if is_auto else "AUTOFILL (pause before Submit)"
            print(f"[Stage 4 | {mode_label}] Launching built-in ats_autofill.py for {len(autofill_urls)} ATS jobs (limit: {max_rt}s)...")
            af_cmd = [
                sys.executable,
                str(args.autofill_script),
                "--urls-file", str(args.autofill_urls_file),
                "--profile", str(profile_path),
                "--report-out", str(args.autofill_report),
                "--max-tabs", str(args.max_apply),
            ]
            if args.autofill_script.resolve() == ATS_AUTOFILL_SCRIPT.resolve():
                af_cmd.extend(["--jobs-json", str(autofill_jobs_json), "--max-runtime", str(max_rt)])
                if args.no_submit:
                    af_cmd.append("--no-auto-submit")
                else:
                    af_cmd.append("--auto-submit")
            try:
                res = subprocess.run(af_cmd, timeout=max_rt + 20, check=False)
                autofill_ok = (res.returncode == 0)
            except subprocess.TimeoutExpired:
                autofill_timed_out = True
                autofill_ok = False
                print(
                    f"[Stage 4 | Autofill] WARN ats_autofill.py exceeded hard execution cap ({max_rt}s) and was stopped cleanly. "
                    "Unfinished jobs marked AUTO_APPLY_TIMEOUT so they remain retryable.",
                    flush=True,
                )
            autofill_results_by_url = load_autofill_report_by_url(args.autofill_report)
            if not autofill_ok and not autofill_timed_out:
                print(
                    f"[Stage 4 | Autofill] WARN ats_autofill.py exited with code {res.returncode}. "
                    "Jobs marked AUTOFILL_FAILED so they can be retried once Playwright/Chrome is available.",
                    flush=True,
                )
        for u in other_urls:
            print(f"[Stage 4 | Open Portal] Opening direct company career site for manual review: {u}")
            _open_in_chrome(u)

    tracker_rows: list[dict[str, Any]] = []
    for j in selected:
        status = "PREPARED_DRY_RUN"
        verified_fields_col = ""
        resume_verified_col = ""
        evidence_col = ""

        if args.mode == "open-portals":
            status = "OPENED_FOR_MANUAL_REVIEW"
        elif args.mode in ("autofill", "auto-apply"):
            if j.get("ats_platform") in AUTOFILL_SUPPORTED_ATS:
                rec = autofill_results_by_url.get(j["apply_url"])
                if rec:
                    status = str(rec.get("status") or ("SUBMITTED_CONFIRMED" if rec.get("submitted") else "FILLED_PENDING_SUBMIT"))
                    vf = rec.get("verified_fields") or []
                    ff = rec.get("filled_fields") or []
                    verified_fields_col = f"{len(vf)}/{len(ff)}" if ff else "0"
                    resume_verified_col = "YES" if rec.get("resume_verified") else ("UPLOADED" if rec.get("resume_uploaded") else "NO")
                    evidence_col = str(rec.get("confirmation_evidence") or rec.get("error") or "")
                else:
                    if autofill_timed_out:
                        status = "AUTO_APPLY_TIMEOUT"
                        evidence_col = f"Stopped at {args.max_runtime}s execution limit."
                    else:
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
                "verified_fields": verified_fields_col,
                "resume_verified": resume_verified_col,
                "confirmation_evidence": evidence_col,
                "apply_url": j["apply_url"],
                "packet_file": str(packets_by_url[j["apply_url"]]),
            }
        )

    append_tracker(tracker_rows, args.tracker_csv, args.tracker_md)
    print(f"[Stage 4] Updated application tracker -> {args.tracker_md}")


if __name__ == "__main__":
    main()
