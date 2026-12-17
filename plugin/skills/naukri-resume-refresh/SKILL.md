---
name: naukri-resume-refresh
description: Upload the user's latest .docx/.pdf resume on Naukri.com and refresh the Resume Headline so profile freshness shows "Updated today" for recruiter Resdex searches.
---

# Naukri Resume Refresh & Scheduled Update (`naukri-resume-refresh`)

Keep your Naukri.com profile ranked high in Recruiter Search (Resdex) by uploading your latest resume and refreshing your profile freshness timestamp.

## Step 1: Verify Local Resume File
1. Read `resume_file_path` from `config/naukri_preferences.md` (or build a fresh ATS `.docx` first via `python scripts/build_resume_docx.py`).
2. Confirm the `.docx` or `.pdf` file exists on disk and is under 2 MB.

## Step 2: Upload Resume & Refresh Headline via `browser` Subagent
Delegate to the `browser` subagent (`invoke_subagent` with `TypeName: "browser"`, `Role: "Naukri Profile Refresher"`):
1. Open `https://www.naukri.com/mnjuser/profile` (pause immediately if login, OTP, or CAPTCHA appears).
2. Upload the verified local resume file in the **Resume** section (`Update resume`).
3. Confirm the new filename and *"Uploaded on <today>"* appear, and optionally re-save the **Resume headline** to guarantee **"Profile last updated - Today"**.

## Step 3: Log & Optional Scheduled Automation
- Append a timestamped entry under `## Resume Refresh Log` in `data/naukri_applications.md`.
- For automatic logon/wake sync on Windows, run once on your personal PC:
  ```powershell
  powershell -File scripts/run_scheduled_sync.ps1 -Mode all -RegisterTask
  ```
- When running directly via interactive Python packages (`playwright` / `selenium`), create and store the reusable script inside `scripts/custom/` (`agent-script-builder`) and execute it via `python scripts/run_custom_task.py --run scripts/custom/<script>.py`.
