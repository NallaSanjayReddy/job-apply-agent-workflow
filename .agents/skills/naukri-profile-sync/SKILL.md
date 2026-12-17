---
name: naukri-profile-sync
description: Audit and sync Naukri.com Resume Headline, Key Skills, and Profile Summary against the user's verified master resume in config/resume_data.json or config/naukri_preferences.md.
---

# Naukri Profile Sync & Optimizer (`naukri-profile-sync`)

## Step 1: Read Verified Master Resume
Read `config/resume_data.json` (or the resume referenced in `config/naukri_preferences.md` / `config/candidate_profile.json`) to extract verified target titles, core technical skills, and quantified highlights.

## Step 2: Audit Current Naukri Profile via `browser` Subagent
Delegate to the `browser` subagent (`invoke_subagent` with `TypeName: "browser"`, `Role: "Naukri Profile Auditor"`):
- Navigate to `https://www.naukri.com/mnjuser/profile` (pause immediately for login/OTP/CAPTCHA).
- Capture current **Resume Headline** (max 250 chars), **Key Skills**, **Profile Summary**, **Career Profile**, and **Profile Completeness %**.

## Step 3: Draft Truthful Updates & Confirm Before Saving
- Propose concise, keyword-rich improvements grounded strictly in the verified resume (never fabricate skills or metrics).
- **Always confirm edits with the user before clicking Save**, then resume the same browser subagent via `send_message` to apply approved edits and verify *"Profile last updated - Today"*.
