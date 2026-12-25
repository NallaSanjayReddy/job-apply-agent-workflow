#!/usr/bin/env python3
"""
Stage 3: SDE Job Role Matcher
Scores every direct-employer/ATS job (0-100) against candidate_profile.json,
tags HIGH / MEDIUM / LOW / EXCLUDED, writes scored JSON + Markdown scorecard,
and exports a pending review queue for Stage 4.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_INPUT = ROOT / "data" / "filtered" / "filtered_jobs.json"
DEFAULT_OUT_DIR = ROOT / "data" / "matched"

YEARS_PATTERN = re.compile(
    r"(?:minimum\s+of\s+|at\s+least\s+)?(\d{1,2})\s*(?:\+|plus|\s*-\s*(\d{1,2})|\s+to\s+(\d{1,2}))?\s*(?:years?|yrs?)\b",
    re.I,
)

SENIOR_SDE_HINTS = ("sde", "software engineer", "backend", "java", "distributed", "platform", "microservices", "ai engineer", "llm")


def word_match(text: str, term: str) -> bool:
    escaped = re.escape(term.lower())
    # Allow symbols like c++ or ci/cd
    if re.search(r"[^a-z0-9\s]", term.lower()):
        return term.lower() in text
    return re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", text) is not None


def extract_required_years(text: str) -> tuple[int | None, int | None]:
    candidates: list[tuple[int, int | None]] = []
    for m in YEARS_PATTERN.finditer(text):
        lo = int(m.group(1))
        hi = int(m.group(2) or m.group(3)) if (m.group(2) or m.group(3)) else None
        if 0 <= lo <= 20:
            candidates.append((lo, hi))
    if not candidates:
        return None, None
    # Pick the lowest plausible experience floor mentioned in the JD
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0]


def score_job(job: dict[str, Any], profile: dict[str, Any], min_score: int | None = None) -> dict[str, Any]:
    matching = profile["matching"]
    cand = profile["candidate"]
    title = job.get("title", "")
    company = job.get("company", "")
    location = job.get("location", "")
    description = job.get("description", "")
    ats_platform = job.get("ats_platform", "")

    title_l = title.lower()
    company_l = company.lower()
    loc_l = location.lower()
    full_text = f"{title}\n{description}".lower()

    # Hard exclusions: current employer or irrelevant roles
    for ex_comp in matching.get("excluded_companies", []):
        if ex_comp.lower() in company_l:
            return {
                **job,
                "relevance_score": 0,
                "tier": "EXCLUDED",
                "excluded_reason": f"Excluded company: {ex_comp}",
                "score_breakdown": {},
                "matched_skills": [],
                "required_years_detected": None,
            }

    for ex_title in matching.get("excluded_titles", []):
        if ex_title.lower() in title_l:
            return {
                **job,
                "relevance_score": 0,
                "tier": "EXCLUDED",
                "excluded_reason": f"Excluded title keyword: {ex_title}",
                "score_breakdown": {},
                "matched_skills": [],
                "required_years_detected": None,
            }

    # 1. Title & Role Fit (0-28 pts)
    title_hits = [t for t in matching.get("target_titles", []) if t.lower() in title_l]
    if title_hits:
        # Higher points for more specific senior/backend/java/sde/ai matches
        title_score = min(28, 18 + 4 * len(title_hits))
    elif any(h in title_l for h in ("developer", "engineer", "architect")):
        title_score = 12
    else:
        title_score = 0

    # 2. Core Technical Skill Overlap (0-42 pts)
    core_skills: dict[str, int] = matching.get("core_skills", {})
    matched_skills: list[str] = []
    raw_skill_weight = 0
    for skill, weight in core_skills.items():
        if word_match(full_text, skill):
            matched_skills.append(skill)
            raw_skill_weight += int(weight)

    # 40+ weighted skill points => full 42 score (e.g., Java + Spring Boot + Microservices + Kafka + Redis + AWS)
    # If description is short/empty (title-only listing), scale gently from title hits
    if len(description.strip()) < 80:
        skill_score = min(42, round((raw_skill_weight / 20.0) * 32))
        if title_hits and skill_score < 22:
            skill_score = 22
    else:
        skill_score = min(42, round((raw_skill_weight / 44.0) * 42))

    # 3. Experience Fit (0-12 pts)
    min_req, max_req = extract_required_years(full_text)
    yoe = float(cand.get("years_of_experience", 4.5))
    min_ok = float(matching.get("min_years_acceptable", 2))
    max_ok = float(matching.get("max_years_acceptable", 8))
    if min_req is None:
        exp_score = 9  # Unspecified -> neutral-positive
    elif min_ok <= min_req <= yoe + 1.5:
        exp_score = 12
    elif min_req <= max_ok:
        exp_score = 8
    elif min_req > max_ok + 2:
        exp_score = 1  # Too senior (e.g., 10-12+ yrs)
    else:
        exp_score = 5

    # 4. Location Fit (0-10 pts; penalize clear non-preferred foreign locations so preferred/remote roles lead)
    pref_locs = [l.lower() for l in cand.get("preferred_locations", [])]
    loc_penalty = 0
    if not pref_locs or any(pl in loc_l for pl in pref_locs) or "remote" in loc_l or "remote" in title_l:
        loc_score = 10
    elif not loc_l:
        loc_score = 5
    else:
        loc_score = 0
        loc_penalty = 8

    # 5. Direct ATS & Portal Autofillability Bonus (0-8 pts)
    if ats_platform in ("greenhouse", "lever", "ashby", "workday"):
        ats_score = 8
    elif ats_platform == "bullhorn":
        ats_score = 7
    elif ats_platform in ("smartrecruiters", "company_career_site", "oracle_cloud", "icims", "rippling", "workable", "bamboohr", "recruitee"):
        ats_score = 6
    elif ats_platform in ("linkedin", "naukri", "indeed", "instahyre", "wellfound"):
        ats_score = 5
    else:
        ats_score = 4

    total = max(0, min(100, int(title_score + skill_score + exp_score + loc_score + ats_score - loc_penalty)))
    thresholds = matching.get("thresholds", {"high": 70, "medium": 50})
    high_cut = int(min_score) if min_score is not None else int(thresholds["high"])
    med_cut = min(int(thresholds.get("medium", 50)), high_cut)
    if total >= high_cut:
        tier = "HIGH"
    elif total >= med_cut:
        tier = "MEDIUM"
    else:
        tier = "LOW"

    return {
        **job,
        "relevance_score": total,
        "tier": tier,
        "excluded_reason": None,
        "score_breakdown": {
            "title_fit": title_score,
            "skill_overlap": skill_score,
            "experience_fit": exp_score,
            "location_fit": loc_score,
            "ats_readiness": ats_score,
        },
        "matched_skills": sorted(matched_skills),
        "required_years_detected": (
            f"{min_req}-{max_req}" if (min_req is not None and max_req is not None)
            else (f"{min_req}+" if min_req is not None else "unspecified")
        ),
    }


def write_outputs(scored: list[dict[str, Any]], out_dir: pathlib.Path, min_score: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    scored.sort(key=lambda x: (-x["relevance_score"], x["company"].lower(), x["title"].lower()))

    high = [j for j in scored if j["relevance_score"] >= min_score and j["tier"] != "EXCLUDED"]
    medium = [j for j in scored if 50 <= j["relevance_score"] < min_score and j["tier"] != "EXCLUDED"]
    low = [j for j in scored if 0 < j["relevance_score"] < 50 and j["tier"] != "EXCLUDED"]
    excluded = [j for j in scored if j["tier"] == "EXCLUDED"]

    summary = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "total_scored": len(scored),
        "high_relevance_count": len(high),
        "medium_relevance_count": len(medium),
        "low_relevance_count": len(low),
        "excluded_count": len(excluded),
        "min_high_score": min_score,
    }

    (out_dir / "matched_jobs.json").write_text(
        json.dumps({"summary": summary, "jobs": scored}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (out_dir / "high_relevance_jobs.json").write_text(
        json.dumps({"summary": summary, "jobs": high}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # Pending review queue for Stage 4 tailoring & human-reviewed applications
    pipeline_lines = [
        "# Pending Application Queue (High-Relevance SDE Jobs)",
        f"_Generated: {summary['generated_at']} | Threshold: >= {min_score}/100_",
        "",
        "## Pending",
        "",
    ]
    for j in high:
        skills_preview = ", ".join(j["matched_skills"][:6]) or "SDE match"
        pipeline_lines.append(
            f"- [ ] **{j['company']}** — {j['title']} ({j['location'] or 'Unspecified'}) "
            f"| Score: **{j['relevance_score']}/100** | ATS: `{j['ats_platform']}` "
            f"| Skills: {skills_preview} | {j['apply_url']}"
        )
    (out_dir / "pending_queue.md").write_text("\n".join(pipeline_lines) + "\n", encoding="utf-8")

    # Human-readable Markdown scorecard
    md_lines = [
        "# SDE Job Role Matcher Scorecard",
        "",
        f"- **Generated:** {summary['generated_at']}",
        f"- **Total Direct Jobs Evaluated:** {len(scored)}",
        f"- **HIGH Relevance (>= {min_score}):** {len(high)} | **MEDIUM:** {len(medium)} | **LOW:** {len(low)} | **EXCLUDED:** {len(excluded)}",
        "",
        "## High-Relevance Shortlist (Ready for Tailoring & Safe Autofill)",
        "",
        "| Score | Tier | Company | Role | Location | ATS | Matched Skills | Direct Career Link |",
        "| :---: | :---: | :--- | :--- | :--- | :---: | :--- | :--- |",
    ]
    for j in high:
        skills_str = ", ".join(j["matched_skills"][:8])
        safe_comp = str(j["company"]).replace("|", "/")
        safe_title = str(j["title"]).replace("|", "/")
        safe_loc = str(j["location"] or "-").replace("|", ";")
        md_lines.append(
            f"| **{j['relevance_score']}** | {j['tier']} | {safe_comp} | {safe_title} | "
            f"{safe_loc} | `{j['ats_platform']}` | {skills_str} | [Apply Portal]({j['apply_url']}) |"
        )
    if not high:
        md_lines.append("| - | - | _No jobs met threshold_ | - | - | - | - | - |")

    (out_dir / "match_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"[Stage 3] Summary: {json.dumps(summary)}")
    print(f"[Stage 3] Wrote shortlist -> {out_dir / 'high_relevance_jobs.json'}")
    print(f"[Stage 3] Wrote pending queue -> {out_dir / 'pending_queue.md'}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Score filtered jobs against candidate_profile.json.")
    parser.add_argument("--input", type=pathlib.Path, default=DEFAULT_INPUT)
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--out-dir", type=pathlib.Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--min-score", type=int, default=None)
    args = parser.parse_args()

    profile_path = args.profile if args.profile.exists() else (ROOT / "config" / "candidate_profile.example.json")
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    min_score = args.min_score if args.min_score is not None else int(profile["matching"]["thresholds"]["high"])

    data = json.loads(args.input.read_text(encoding="utf-8"))
    jobs = data if isinstance(data, list) else data.get("jobs", [])

    scored = [score_job(j, profile, min_score=min_score) for j in jobs]
    write_outputs(scored, args.out_dir, min_score)


if __name__ == "__main__":
    main()
