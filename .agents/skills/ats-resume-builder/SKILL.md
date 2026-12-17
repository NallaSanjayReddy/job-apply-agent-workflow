---
name: ats-resume-builder
description: Build clean, single-column ATS-parseable .docx and .txt resumes from config/resume_data.json using Python stdlib only while enforcing Workday's 2,000-character Role Description cap per job.
---

# ATS Resume Builder & Career-Portal Character Cap Guard (`ats-resume-builder`)

## Why This Matters
Career portals like **Workday** truncate individual Work Experience **Role Description** boxes at **2,000 characters** (causing cut-off bullets mid-sentence). `scripts/build_resume_docx.py` generates both a clean single-column OpenXML `.docx` and a synced `.txt` resume while validating every role description stays under `--max-role-chars` (default `1950`).

## Step 1: Initialize or Edit Structured Resume Data (Git-Ignored)
1. Run `python scripts/setup.py` to copy `config/resume_data.example.json` → `config/resume_data.json` (git-ignored).
2. Update `config/resume_data.json` with verified contact info, summary, categorized technical skills, experience entries, projects, education, and certifications.
3. Never fabricate metrics or skills; keep every role's bullet list concise enough to stay under 1,950 characters total.

## Step 2: Generate ATS `.docx` & `.txt` Resume
```bash
python scripts/build_resume_docx.py \
  --input config/resume_data.json \
  --out-docx resume/ATS_Resume.docx \
  --out-txt resume/ATS_Resume.txt \
  --max-role-chars 1950
```
- Prints exact character count per role (`ROLE CHARS [Company]: 1658 / 1950`).
- Fails fast with a clear `ValueError` if any role exceeds the limit.
- Produces a zero-dependency standard `.docx` file readable by Workday, Greenhouse, Lever, Ashby, Naukri, and Microsoft Word.

## Step 3: Point Your Candidate Profile to the Built Resume
Update `resume_docx_path` and `resume_txt_path` in `config/candidate_profile.json` (and `resume_file_path` in `config/naukri_preferences.md` if using Naukri) so `scripts/ats_autofill.py` and `naukri-resume-refresh` upload the freshly built file automatically.
