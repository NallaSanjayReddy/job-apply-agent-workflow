#!/usr/bin/env python3
"""
End-to-End Validation Suite for job-apply-agent-workflow:
  - Self-hosted local Mock ATS HTTP Server (Greenhouse, Lever, Embedded Iframe, Workday,
    Validation Error, and CAPTCHA Gate) — zero external traffic, zero spam to real companies.
  - Deterministic E2E tests (Python stdlib only — run in CI & restricted corporate machines)
    validating:
      * DOM read-back verification of every filled field + resume filename verification
      * Detection of silently-reset React inputs (`verified=False`)
      * Hard exclusion of sensitive fields (visa sponsorship, expected CTC, notice period)
      * Post-submit confirmation detection (`SUBMITTED_CONFIRMED` vs `FILLED_PENDING_SUBMIT`
        vs `VALIDATION_ERROR` vs `CAPTCHA_PAUSED` vs `TAB_CLOSED_UNCONFIRMED`)
      * Pre-submit & post-submit proof screenshots + `autofill_report.json` generation
      * Full 4-stage CLI pipeline (Stage 2 -> Stage 3 -> Stage 4 dry-run -> Stage 4 autofill
        -> Stage 4 tracker reconciliation & duplicate-submission prevention)
  - Optional Real Chrome/Playwright E2E test (`--live-browser` or `RUN_LIVE_BROWSER_E2E=1`)
    for running on your personal PC against the local Mock ATS Server!

Usage:
  python tests/test_e2e_validation.py                  # Deterministic E2E suite (stdlib only)
  python tests/test_e2e_validation.py --live-browser   # Also launches real Chrome via Playwright
"""

from __future__ import annotations

import csv
import http.server
import importlib.util
import json
import os
import pathlib
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
RUN_LIVE_BROWSER = os.environ.get("RUN_LIVE_BROWSER_E2E", "").strip() == "1"


def load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


af = load_module("af_e2e", SCRIPTS / "ats_autofill.py")
s4 = load_module("s4_e2e", SCRIPTS / "04_prepare_and_autofill.py")
pimp = load_module("pimp_e2e", SCRIPTS / "import_portal_answers.py")
jba = load_module("jba_e2e", SCRIPTS / "job_board_appliers.py")


# ---------------------------------------------------------------------------
# 1. Self-Hosted Local Mock ATS Server (Greenhouse, Lever, Embedded, Workday)
# ---------------------------------------------------------------------------

MOCK_PAGES: dict[str, str] = {
    "/greenhouse/job/101": """<!doctype html>
<html><head><title>Senior Java Backend Engineer - AcmeCloud</title></head>
<body>
  <h1>Apply for Senior Java Backend Engineer</h1>
  <form id="application_form" action="/greenhouse/confirmation" method="POST">
    <label for="gh_fn">First Name *</label>
    <input id="false" type="text" autocomplete="given-name" />

    <label for="gh_ln">Last Name *</label>
    <input id="false" type="text" autocomplete="family-name" />

    <label for="gh_em">Email *</label>
    <input id="false" type="text" autocomplete="email" />

    <label for="gh_ph">Phone *</label>
    <input id="false" type="tel" />

    <label for="resume">Resume/CV *</label>
    <input id="resume" type="file" />

    <label for="q_li">LinkedIn Profile</label>
    <input id="q_li" type="text" />

    <label for="q_gh">GitHub URL</label>
    <input id="q_gh" type="text" />

    <label for="q_visa">Do you require visa sponsorship?</label>
    <input id="q_visa" name="visa_sponsorship" type="text" />

    <label for="q_ctc">Expected CTC / Salary</label>
    <input id="q_ctc" name="expected_ctc" type="text" />

    <button id="submit_app" type="submit">Submit Application</button>
  </form>
</body></html>""",
    "/greenhouse/confirmation": """<!doctype html>
<html><head><title>Application Confirmed</title></head>
<body>
  <h1>Thank you for applying!</h1>
  <p>Your application has been submitted. Application confirmation number: #GH-2026-99104.</p>
</body></html>""",
    "/lever/acme/abc-123": """<!doctype html>
<html><head><title>Backend Engineer - Lever</title></head>
<body>
  <h1>Backend Software Engineer (Java)</h1>
  <p>Build high-throughput distributed services.</p>
  <a href="/lever/acme/abc-123/apply">Apply for this job</a>
</body></html>""",
    "/lever/acme/abc-123/apply": """<!doctype html>
<html><head><title>Apply - Backend Engineer</title></head>
<body>
  <h1>Submit your application</h1>
  <form action="/lever/acme/abc-123/thanks" method="POST">
    <input id="resume-upload-input" name="resume" type="file" />
    <input type="text" name="name" />
    <input type="email" name="email" />
    <input type="text" name="phone" />
    <input id="location-input" type="text" name="location" />
    <input type="text" name="org" />
    <input type="text" name="urls[LinkedIn]" />
    <input type="text" name="urls[GitHub]" />
    <input type="text" name="urls[Portfolio]" />
    <input type="text" name="notice_period_days" placeholder="Notice period" />
    <button type="submit">Submit application</button>
  </form>
</body></html>""",
    "/lever/acme/abc-123/thanks": """<!doctype html>
<html><head><title>Thanks for applying</title></head>
<body>
  <h2>Application received</h2>
  <p>Thanks for applying! We have received your application and will review it shortly.</p>
</body></html>""",
    "/embedded-careers": """<!doctype html>
<html><head><title>MongoDB Style Embedded Careers</title></head>
<body>
  <h1>Staff Backend Engineer</h1>
  <button id="open_apply" onclick="document.getElementById('apply_wrap').style.display='block'">Apply Now</button>
  <div id="apply_wrap" style="display:none">
    <iframe id="grnhse_iframe" src="/greenhouse/job/101" width="900" height="700"></iframe>
  </div>
</body></html>""",
    "/workday/job/555": """<!doctype html>
<html><head><title>Workday Job Overview</title></head>
<body>
  <h1>Senior Software Engineer (Java)</h1>
  <a data-automation-id="adventureButton" href="/workday/apply/555">Apply</a>
</body></html>""",
    "/workday/apply/555": """<!doctype html>
<html><head><title>Workday Application</title></head>
<body>
  <h1>My Information</h1>
  <form action="/workday/confirmation" method="POST">
    <input type="text" data-automation-id="legalNameSection_firstName" />
    <input type="text" data-automation-id="legalNameSection_lastName" />
    <input type="email" name="email" />
    <input type="tel" data-automation-id="phone-number" />
    <input type="text" data-automation-id="addressSection_city" />
    <input type="file" name="resume" />
    <input type="text" name="salary_expectation" />
    <button type="submit">Submit</button>
  </form>
</body></html>""",
    "/workday/confirmation": """<!doctype html>
<html><head><title>Submitted</title></head>
<body>
  <h1>Application Submitted</h1>
  <p>Your application is complete. Thank you for applying.</p>
</body></html>""",
    "/workday-multi/job/700": """<!doctype html>
<html><head><title>Workday Multi-Page Job Overview</title></head>
<body>
  <h1>Senior Backend Engineer (Java)</h1>
  <a data-automation-id="adventureButton" href="/workday-multi/login">Apply</a>
</body></html>""",
    "/workday-multi/login": """<!doctype html>
<html><head><title>Workday Sign In</title></head>
<body>
  <h1>Sign In to Workday</h1>
  <form action="/workday-multi/resume-splash" method="POST">
    <label for="wd_email">Email Address *</label>
    <input id="wd_email" data-automation-id="email" type="email" required="required" />
    <label for="wd_pass">Password *</label>
    <input id="wd_pass" data-automation-id="password" type="password" required="required" />
    <button data-automation-id="signInSubmitButton" type="submit">Sign In</button>
  </form>
</body></html>""",
    "/workday-multi/resume-splash": """<!doctype html>
<html><head><title>Start Your Application</title></head>
<body>
  <h1>How would you like to apply?</h1>
  <a data-automation-id="autofillWithResume" href="/workday-multi/resume-upload">Autofill with Resume</a>
  <a href="/workday-multi/step1">Apply Manually</a>
</body></html>""",
    "/workday-multi/resume-upload": """<!doctype html>
<html><head><title>Autofill with Resume - Step 1 of 4</title></head>
<body>
  <h1>Step 1 of 4: Upload Your Resume</h1>
  <form action="/workday-multi/step1" method="POST">
    <label for="wd_resume">Upload Resume *</label>
    <input id="wd_resume" name="resume" type="file" required="required" />
    <button data-automation-id="bottom-navigation-next-button" type="submit">Continue</button>
  </form>
</body></html>""",
    "/workday-multi/step1": """<!doctype html>
<html><head><title>My Information - Step 2 of 4</title></head>
<body>
  <h1>Step 2 of 4: My Information</h1>
  <form action="/workday-multi/step2" method="POST">
    <label for="wm_fn">First Name *</label>
    <input id="wm_fn" data-automation-id="legalNameSection_firstName" type="text" required="required" />
    <label for="wm_ln">Last Name *</label>
    <input id="wm_ln" data-automation-id="legalNameSection_lastName" type="text" required="required" />
    <label for="wm_em">Email *</label>
    <input id="wm_em" type="email" name="email" required="required" />
    <label for="wm_ph">Phone *</label>
    <input id="wm_ph" type="tel" data-automation-id="phone-number" required="required" />
    <label for="wm_city">City *</label>
    <input id="wm_city" type="text" data-automation-id="addressSection_city" required="required" />
    <button data-automation-id="bottom-navigation-next-button" type="submit">Save and Continue</button>
  </form>
</body></html>""",
    "/workday-multi/step2": """<!doctype html>
<html><head><title>Application Questions - Step 3 of 4</title></head>
<body>
  <h1>Step 3 of 4: Application Questions</h1>
  <form action="/workday-multi/review" method="POST">
    <label for="wm_auth">Are you legally authorized to work in India? *</label>
    <select id="wm_auth" name="work_authorization" required="required">
      <option value="">-- Select --</option>
      <option value="Yes">Yes</option>
      <option value="No">No</option>
    </select>
    <label for="wm_ctc">Expected CTC *</label>
    <input id="wm_ctc" name="expected_ctc" type="text" required="required" />
    <label for="wm_priv">I acknowledge and agree to the Privacy Policy *</label>
    <input id="wm_priv" name="privacy_consent" type="checkbox" required="required" />
    <button data-automation-id="bottom-navigation-next-button" type="submit">Save and Continue</button>
  </form>
</body></html>""",
    "/workday-multi/review": """<!doctype html>
<html><head><title>Review - Step 4 of 4</title></head>
<body>
  <h1>Step 4 of 4: Review and Submit</h1>
  <form action="/workday-multi/confirmation" method="POST">
    <p>Please review your application before submitting.</p>
    <button data-automation-id="bottom-navigation-next-button" type="submit">Submit</button>
  </form>
</body></html>""",
    "/workday-multi/confirmation": """<!doctype html>
<html><head><title>Workday Submitted</title></head>
<body>
  <h1>Thank you for applying!</h1>
  <p>Your application has been submitted. Confirmation #WD-MULTI-700.</p>
</body></html>""",
    "/oracle-jpmc/job/800": """<!doctype html>
<html><head><title>JPMorgan Chase - Oracle Recruiting Cloud</title></head>
<body>
  <h1>Senior Software Engineer (Java) - JPMorgan Chase</h1>
  <a href="/oracle-jpmc/identity">Apply Now</a>
</body></html>""",
    "/oracle-jpmc/identity": """<!doctype html>
<html><head><title>Confirm Your Identity - Step 1 of 4</title></head>
<body>
  <h1>Step 1 of 4: Enter Your Email Address</h1>
  <form action="/oracle-jpmc/pin" method="POST">
    <label for="oj_email">Email Address *</label>
    <input id="oj_email" name="email" type="email" required="required" />
    <label for="oj_terms">I agree to the terms and conditions *</label>
    <input id="oj_terms" name="privacy_consent" type="checkbox" required="required" />
    <button type="submit">Next</button>
  </form>
</body></html>""",
    "/oracle-jpmc/pin": """<!doctype html>
<html><head><title>Confirm Your Identity - Verification PIN</title></head>
<body>
  <h1>Confirm Your Identity</h1>
  <p>Enter the 6-digit verification PIN sent to your email address.</p>
  <form action="/oracle-jpmc/step1" method="POST">
    <label for="oj_pin">Verification PIN *</label>
    <input id="oj_pin" name="verification_pin" type="text" required="required" />
    <button type="submit">Verify PIN</button>
  </form>
</body></html>""",
    "/oracle-jpmc/step1": """<!doctype html>
<html><head><title>Contact Info &amp; Resume - Step 3 of 4</title></head>
<body>
  <h1>Step 3 of 4: Contact Information &amp; Resume</h1>
  <form action="/oracle-jpmc/step2" method="POST">
    <label for="oj_fn">First Name *</label>
    <input id="oj_fn" type="text" autocomplete="given-name" required="required" />
    <label for="oj_ln">Last Name *</label>
    <input id="oj_ln" type="text" autocomplete="family-name" required="required" />
    <label for="oj_ph">Phone *</label>
    <input id="oj_ph" type="tel" required="required" />
    <label for="oj_resume">Resume *</label>
    <input id="oj_resume" name="resume" type="file" required="required" />
    <button type="submit">Continue</button>
  </form>
</body></html>""",
    "/oracle-jpmc/step2": """<!doctype html>
<html><head><title>Screening Questions - Step 4 of 4</title></head>
<body>
  <h1>Step 4 of 4: Application Questions &amp; Submit</h1>
  <form action="/oracle-jpmc/confirmation" method="POST">
    <label for="oj_auth">Are you legally authorized to work in India? *</label>
    <select id="oj_auth" name="work_authorization" required="required">
      <option value="">-- Select --</option>
      <option value="Yes">Yes</option>
      <option value="No">No</option>
    </select>
    <label for="oj_ctc">Expected CTC *</label>
    <input id="oj_ctc" name="expected_ctc" type="text" required="required" />
    <button type="submit">Submit Application</button>
  </form>
</body></html>""",
    "/oracle-jpmc/confirmation": """<!doctype html>
<html><head><title>Oracle Application Submitted</title></head>
<body>
  <h1>Thank you for applying!</h1>
  <p>Your application has been received. Confirmation #JPMC-ORC-800.</p>
</body></html>""",
    "/validation-error": """<!doctype html>
<html><head><title>Form Error</title></head>
<body>
  <h1>Apply for Senior Engineer</h1>
  <div class="error">Please fix the errors below: Required field Expected CTC cannot be blank.</div>
  <input type="email" name="email" />
</body></html>""",
    "/captcha-gate": """<!doctype html>
<html><head><title>Security Check</title></head>
<body>
  <h1>Verify you are human</h1>
  <p>Please complete the reCAPTCHA challenge below.</p>
  <iframe title="reCAPTCHA" src="about:blank"></iframe>
</body></html>""",
    "/greenhouse-otp/job/202": """<!doctype html>
<html><head><title>Senior Java Engineer - Greenhouse OTP Flow</title></head>
<body>
  <h1>Apply for Senior Java Engineer</h1>
  <form id="application_form" action="/greenhouse-otp/verify-code" method="POST">
    <label for="otp_fn">First Name *</label>
    <input id="otp_fn" type="text" autocomplete="given-name" required="required" />

    <label for="otp_ln">Last Name *</label>
    <input id="otp_ln" type="text" autocomplete="family-name" required="required" />

    <label for="otp_em">Email *</label>
    <input id="otp_em" type="text" autocomplete="email" required="required" />

    <label for="otp_ph">Phone *</label>
    <input id="otp_ph" type="tel" required="required" />

    <label for="resume">Resume/CV *</label>
    <input id="resume" type="file" required="required" />

    <label for="otp_ctc">Expected CTC / Salary *</label>
    <input id="otp_ctc" name="expected_ctc" type="text" required="required" />

    <button id="submit_app" type="submit">Submit Application</button>
  </form>
</body></html>""",
    "/greenhouse-otp/verify-code": """<!doctype html>
<html><head><title>Verify Your Email</title></head>
<body>
  <h1>Verify your email address</h1>
  <p>Enter the 8-character security code sent to your email to complete your application.</p>
  <form id="otp_form" action="/greenhouse-otp/confirmation" method="POST">
    <input id="security-input-0" type="text" maxlength="1" />
    <input id="security-input-1" type="text" maxlength="1" />
    <input id="security-input-2" type="text" maxlength="1" />
    <input id="security-input-3" type="text" maxlength="1" />
    <input id="security-input-4" type="text" maxlength="1" />
    <input id="security-input-5" type="text" maxlength="1" />
    <input id="security-input-6" type="text" maxlength="1" />
    <input id="security-input-7" type="text" maxlength="1" />
    <button id="verify_code_btn" type="submit">Verify Code</button>
  </form>
</body></html>""",
    "/greenhouse-otp/confirmation": """<!doctype html>
<html><head><title>Application Confirmed</title></head>
<body>
  <h1>Thank you for applying!</h1>
  <p>Your application has been submitted. Application confirmation number: #GH-OTP-777.</p>
</body></html>""",
    "/mock-amazon/dashboard": """<!doctype html>
<html><head><title>Amazon Jobs Applicant Dashboard</title></head>
<body>
  <h1>Your Amazon Applications</h1>
  <a href="/mock-amazon/applications/AMZ-901">SDE II - Distributed Systems (Submitted)</a>
  <dl>
    <dt>Are you legally authorized to work in India?</dt><dd>Yes</dd>
    <dt>Will you now or in the future require visa sponsorship?</dt><dd>No</dd>
    <dt>Account Password</dt><dd>DoNotStorePwd99!</dd>
    <dt>Social Security Number</dt><dd>123-45-6789</dd>
  </dl>
</body></html>""",
    "/mock-amazon/applications/AMZ-901": """<!doctype html>
<html><head><title>Amazon Application AMZ-901</title></head>
<body>
  <h1>Submitted Application Details</h1>
  <dl>
    <dt>Expected CTC</dt><dd>36 LPA</dd>
    <dt>Notice Period</dt><dd>30</dd>
    <dt>Are you willing to relocate?</dt><dd>Yes</dd>
    <dt>Have you signed a non-compete agreement?</dt><dd>No</dd>
  </dl>
</body></html>""",
    "/mock-microsoft/profile": """<!doctype html>
<html><head><title>Microsoft Careers Action Center Profile</title></head>
<body>
  <h1>Microsoft Action Center</h1>
  <dl>
    <dt>Gender Identity</dt><dd>Decline to self-identify</dd>
    <dt>Veteran Status</dt><dd>I do not wish to answer</dd>
    <dt>Do you acknowledge and agree to the Privacy Policy?</dt><dd>Yes</dd>
    <dt>Date of Birth</dt><dd>1999-04-20</dd>
  </dl>
</body></html>""",
    "/multi-widget-otp/job/303": """<!doctype html>
<html><head><title>Senior Java SDE - Multi-Widget ATS</title></head>
<body>
  <h1>Apply for Senior Java SDE</h1>
  <form id="mw_form" action="/multi-widget-otp/verify" method="POST">
    <label for="mw_fn">First Name *</label>
    <input id="mw_fn" type="text" autocomplete="given-name" required="required" />

    <label for="mw_ln">Last Name *</label>
    <input id="mw_ln" type="text" autocomplete="family-name" required="required" />

    <label for="mw_em">Email *</label>
    <input id="mw_em" type="email" autocomplete="email" required="required" />

    <label for="mw_ph">Phone *</label>
    <input id="mw_ph" type="tel" required="required" />

    <label for="resume">Resume/CV *</label>
    <input id="resume" type="file" required="required" />

    <label for="mw_auth">Are you legally authorized to work in India? *</label>
    <select id="mw_auth" name="work_authorization" required="required">
      <option value="">-- Select --</option>
      <option value="Yes">Yes</option>
      <option value="No">No</option>
    </select>

    <fieldset id="fs_sponsor">
      <legend>Will you require visa sponsorship? *</legend>
      <input id="rad_sp_yes" type="radio" name="visa_sponsorship" value="Yes" required="required" />
      <label for="rad_sp_yes">Yes</label>
      <input id="rad_sp_no" type="radio" name="visa_sponsorship" value="No" required="required" />
      <label for="rad_sp_no">No</label>
    </fieldset>

    <label for="mw_ctc">Expected CTC *</label>
    <input id="mw_ctc" name="expected_ctc" type="text" required="required" />

    <label for="mw_nc">Have you signed a non-compete agreement? *</label>
    <input id="mw_nc" name="non_compete" type="text" required="required" />

    <label for="mw_priv">I acknowledge and agree to the Privacy Policy *</label>
    <input id="mw_priv" name="privacy_consent" type="checkbox" required="required" />

    <button id="submit_app" type="submit">Submit Application</button>
  </form>
</body></html>""",
    "/multi-widget-otp/verify": """<!doctype html>
<html><head><title>Email Confirmation Code</title></head>
<body>
  <h1>Confirm your email</h1>
  <p>Enter the 6-digit verification code sent to your Gmail.</p>
  <form action="/multi-widget-otp/confirmation" method="POST">
    <label for="otp_code">Verification Code</label>
    <input id="otp_code" name="verification_code" autocomplete="one-time-code" type="text" />
    <button type="submit">Verify Code</button>
  </form>
</body></html>""",
    "/multi-widget-otp/confirmation": """<!doctype html>
<html><head><title>Application Confirmed</title></head>
<body>
  <h1>Thank you for applying!</h1>
  <p>Your application has been submitted. Confirmation #MW-303-OK.</p>
</body></html>""",
    "/greenhouse-react-select/job/404": """<!doctype html>
<html><head><title>Senior Java SDE - Greenhouse React-Select Full Flow</title></head>
<body>
  <h1>Apply for Senior Java SDE</h1>
  <form id="gh_rs_form" action="/greenhouse-react-select/confirmation" method="POST">
    <div class="field"><label for="fn">First Name *</label><input id="fn" type="text" autocomplete="given-name" required /></div>
    <div class="field"><label for="ln">Last Name *</label><input id="ln" type="text" autocomplete="family-name" required /></div>
    <div class="field"><label for="em">Email *</label><input id="em" type="email" autocomplete="email" required /></div>
    <div class="field"><label for="ph">Phone *</label><input id="ph" type="tel" required /></div>
    <div class="field"><label for="resume">Resume/CV *</label><input id="resume" type="file" required /></div>

    <div class="select-shell">
      <label for="candidate-location">Location (City) *</label>
      <div class="select__control" onclick="openMenu('loc_menu')">
        <span class="select__single-value" id="val_loc"></span>
        <input id="candidate-location" role="combobox" aria-autocomplete="list" aria-required="true" oninput="openMenu('loc_menu')" />
      </div>
      <div id="loc_menu" role="listbox" style="display:none">
        <div role="option" class="select__option" onclick="pick('val_loc','candidate-location','loc_menu','Hyderabad, Telangana, India')">Hyderabad, Telangana, India</div>
        <div role="option" class="select__option" onclick="pick('val_loc','candidate-location','loc_menu','Bengaluru, Karnataka, India')">Bengaluru, Karnataka, India</div>
      </div>
    </div>

    <div class="field"><label for="legal_name_inp">Legal Name *</label><input id="legal_name_inp" type="text" required /></div>

    <div class="select-shell">
      <label for="gender">Gender *</label>
      <div class="select__control" onclick="openMenu('gender_menu')">
        <span class="select__single-value" id="val_gender"></span>
        <input id="gender" role="combobox" aria-autocomplete="list" aria-required="true" />
      </div>
      <div id="gender_menu" role="listbox" style="display:none">
        <div role="option" class="select__option" onclick="pick('val_gender','gender','gender_menu','Female')">Female</div>
        <div role="option" class="select__option" onclick="pick('val_gender','gender','gender_menu','Male')">Male</div>
        <div role="option" class="select__option" onclick="pick('val_gender','gender','gender_menu','Decline To Self Identify')">Decline To Self Identify</div>
      </div>
    </div>

    <div class="select-shell">
      <label for="hispanic_ethnicity">Are you Hispanic/Latino? *</label>
      <div class="select__control" onclick="openMenu('hisp_menu')">
        <span class="select__single-value" id="val_hisp"></span>
        <input id="hispanic_ethnicity" role="combobox" aria-autocomplete="list" aria-required="true" />
      </div>
      <div id="hisp_menu" role="listbox" style="display:none">
        <div role="option" class="select__option" onclick="pick('val_hisp','hispanic_ethnicity','hisp_menu','Yes')">Yes</div>
        <div role="option" class="select__option" onclick="pick('val_hisp','hispanic_ethnicity','hisp_menu','No'); document.getElementById('race_wrap').style.display='block';">No</div>
        <div role="option" class="select__option" onclick="pick('val_hisp','hispanic_ethnicity','hisp_menu','Decline To Self Identify')">Decline To Self Identify</div>
      </div>
    </div>

    <div class="select-shell" id="race_wrap" style="display:none">
      <label for="race">Please identify your race *</label>
      <div class="select__control" onclick="openMenu('race_menu')">
        <span class="select__single-value" id="val_race"></span>
        <input id="race" role="combobox" aria-autocomplete="list" aria-required="true" />
      </div>
      <div id="race_menu" role="listbox" style="display:none">
        <div role="option" class="select__option" onclick="pick('val_race','race','race_menu','American Indian or Alaskan Native')">American Indian or Alaskan Native</div>
        <div role="option" class="select__option" onclick="pick('val_race','race','race_menu','Asian (Not Hispanic or Latino)')">Asian (Not Hispanic or Latino)</div>
        <div role="option" class="select__option" onclick="pick('val_race','race','race_menu','White')">White</div>
      </div>
    </div>

    <fieldset>
      <legend>Acknowledgement *</legend>
      <input id="ack_chk" type="checkbox" required />
      <label for="ack_chk">Acknowledge</label>
    </fieldset>

    <button id="submit_app" type="submit">Submit Application</button>
  </form>
  <script>
    function openMenu(id) {
      document.querySelectorAll('[role="listbox"]').forEach(m => m.style.display = 'none');
      const el = document.getElementById(id);
      if (el) el.style.display = 'block';
    }
    function pick(valId, inpId, menuId, text) {
      document.getElementById(valId).textContent = text;
      document.getElementById(inpId).value = '';
      document.getElementById(menuId).style.display = 'none';
    }
  </script>
</body></html>""",
    "/greenhouse-react-select/confirmation": """<!doctype html>
<html><head><title>Application Confirmed</title></head>
<body>
  <h1>Thank you for applying!</h1>
  <p>Your application has been submitted. Confirmation #GH-RS-404-OK.</p>
</body></html>""",
    "/mock-linkedin/easy-job": """<!doctype html>
<html><head><title>Senior Java Engineer - LinkedIn</title></head>
<body>
  <h1>Senior Java Backend Engineer at Razorpay</h1>
  <a id="jobs-apply-button-id" class="jobs-apply-button" aria-label="Easy Apply to Senior Java Backend Engineer" href="/mock-linkedin/easy-step1">Easy Apply</a>
</body></html>""",
    "/mock-linkedin/easy-step1": """<!doctype html>
<html><head><title>Easy Apply Step 1</title></head>
<body>
  <div role="dialog" class="jobs-easy-apply-modal">
    <h2>Apply to Razorpay</h2>
    <form action="/mock-linkedin/easy-step2" method="POST">
      <label for="li_email">Email *</label>
      <select id="li_email" required="required">
        <option value="Select an option">Select an option</option>
        <option value="alex.rivera@example.com">alex.rivera@example.com</option>
      </select>
      <label for="li_code">Phone country code *</label>
      <select id="li_code" required="required">
        <option value="Select an option">Select an option</option>
        <option value="India (+91)">India (+91)</option>
        <option value="United States (+1)">United States (+1)</option>
      </select>
      <label for="li_phone">Mobile phone number *</label>
      <input id="li_phone" type="tel" required="required" />
      <label for="li_resume">Resume *</label>
      <input id="li_resume" name="resume" type="file" />
      <button type="submit" aria-label="Continue to next step">Next</button>
    </form>
  </div>
</body></html>""",
    "/mock-linkedin/easy-step2": """<!doctype html>
<html><head><title>Easy Apply Step 2</title></head>
<body>
  <div role="dialog" class="jobs-easy-apply-modal">
    <h2>Additional Questions</h2>
    <form action="/mock-linkedin/easy-review" method="POST">
      <label for="li_java_yoe">How many years of work experience do you have with Java? *</label>
      <input id="li_java_yoe" type="number" required="required" />
      <label for="li_follow">Follow Razorpay to stay up to date with their page.</label>
      <input id="li_follow" type="checkbox" checked="checked" />
      <button type="submit" aria-label="Review your application">Review</button>
    </form>
  </div>
</body></html>""",
    "/mock-linkedin/easy-review": """<!doctype html>
<html><head><title>Easy Apply Review</title></head>
<body>
  <div role="dialog" class="jobs-easy-apply-modal">
    <h2>Review your application</h2>
    <form action="/mock-linkedin/easy-sent" method="POST">
      <button type="submit" aria-label="Submit application">Submit application</button>
    </form>
  </div>
</body></html>""",
    "/mock-linkedin/easy-sent": """<!doctype html>
<html><head><title>Application Sent</title></head>
<body>
  <h1>Application sent</h1>
  <p>Your application was sent to Razorpay.</p>
</body></html>""",
    "/mock-linkedin/easy-unseen": """<!doctype html>
<html><head><title>Easy Apply Unseen Question</title></head>
<body>
  <div role="dialog" class="jobs-easy-apply-modal">
    <h2>Additional Questions</h2>
    <form action="/mock-linkedin/easy-sent" method="POST">
      <label for="li_weird">What is your lunar mission security clearance ID? *</label>
      <input id="li_weird" type="text" required="required" />
      <button type="submit" aria-label="Submit application">Submit application</button>
    </form>
  </div>
</body></html>""",
    "/mock-linkedin/external-job": """<!doctype html>
<html><head><title>Senior Java Engineer - LinkedIn External</title></head>
<body>
  <h1>Senior Java Backend Engineer at AcmeCloud</h1>
  <a class="apply-button--offsite" aria-label="Apply on AcmeCloud company site" href="/greenhouse/job/101">Apply</a>
</body></html>""",
    "/mock-naukri/chat-job": """<!doctype html>
<html><head><title>Senior Java Engineer - Naukri</title></head>
<body>
  <h1>Senior Java Spring Boot Engineer at Swiggy</h1>
  <a id="apply-button" class="apply-button" href="/mock-naukri/chat-step1">Apply</a>
</body></html>""",
    "/mock-naukri/chat-step1": """<!doctype html>
<html><head><title>Naukri Chatbot Step 1</title></head>
<body>
  <div id="SwiggyChatbotContainer" class="chatbot_Drawer">
    <div class="chatbot_ListItem botItem"><span class="msg">Are you comfortable working in a hybrid setting?</span></div>
    <form action="/mock-naukri/chat-step2" method="POST">
      <div class="singleselect-radiobutton-container">
        <input id="nk_r_yes" class="ssrc__radio" type="radio" name="hybrid" value="Yes" />
        <label for="nk_r_yes" class="ssrc__label">Yes</label>
        <input id="nk_r_no" class="ssrc__radio" type="radio" name="hybrid" value="No" />
        <label for="nk_r_no" class="ssrc__label">No</label>
      </div>
      <button type="submit" class="sendMsg">Save</button>
    </form>
  </div>
</body></html>""",
    "/mock-naukri/chat-step2": """<!doctype html>
<html><head><title>Naukri Chatbot Step 2</title></head>
<body>
  <div id="SwiggyChatbotContainer" class="chatbot_Drawer">
    <div class="chatbot_ListItem botItem"><span class="msg">How many years of total experience do you have?</span></div>
    <form action="/mock-naukri/chat-done" method="POST">
      <div class="chatbot_SendMessageContainer">
        <div class="textArea" contenteditable="true"></div>
      </div>
      <button type="submit" class="sendMsg">Save</button>
    </form>
  </div>
</body></html>""",
    "/mock-naukri/chat-done": """<!doctype html>
<html><head><title>Naukri Applied</title></head>
<body>
  <h1>You have successfully applied to Swiggy</h1>
</body></html>""",
    "/mock-naukri/chat-unseen": """<!doctype html>
<html><head><title>Naukri Chatbot Unseen</title></head>
<body>
  <div id="SwiggyChatbotContainer" class="chatbot_Drawer">
    <div class="chatbot_ListItem botItem"><span class="msg">What is your favorite submarine propulsion system?</span></div>
    <form action="/mock-naukri/chat-done" method="POST">
      <div class="chatbot_SendMessageContainer">
        <div class="textArea" contenteditable="true"></div>
      </div>
      <button type="submit" class="sendMsg">Save</button>
    </form>
  </div>
</body></html>""",
    "/mock-naukri/external-job": """<!doctype html>
<html><head><title>Senior Java Engineer - Naukri External</title></head>
<body>
  <h1>Senior Java Engineer at WorkdayCo</h1>
  <a id="company-site-button" class="company-site-button" href="/workday/apply/555">Apply on company site</a>
</body></html>""",
    "/mock-indeed/turnstile": """<!doctype html>
<html><head><title>Additional Verification Required</title></head>
<body>
  <h1>Additional Verification Required</h1>
  <p>Please verify you are human via Cloudflare Turnstile.</p>
  <iframe src="https://challenges.cloudflare.com/turnstile/v0/mock"></iframe>
</body></html>""",
    "/mock-indeed/external-job": """<!doctype html>
<html><head><title>Senior Java Engineer - Indeed External</title></head>
<body>
  <h1>Senior Java Engineer at AcmeCloud</h1>
  <div id="applyButtonLinkContainer"><a href="/greenhouse/job/101">Apply on company site</a></div>
</body></html>""",
    "/bullhorn/job/402": """<!doctype html>
<html><head><title>Bullhorn Career Portal</title></head>
<body>
  <novo-modal>
    <h1>Senior Java Backend Engineer</h1>
    <form action="/bullhorn/confirmation" method="POST">
      <label for="bh_fn">First Name *</label>
      <input id="bh_fn" name="firstName" type="text" required="required" />
      <label for="bh_ln">Last Name *</label>
      <input id="bh_ln" name="lastName" type="text" required="required" />
      <label for="bh_em">Email *</label>
      <input id="bh_em" name="email" type="email" required="required" />
      <label for="bh_ph">Phone</label>
      <input id="bh_ph" name="phone" type="tel" />
      <label for="bh_res">Resume *</label>
      <input id="bh_res" name="resume" type="file" required="required" />
      <label for="bh_consent">By checking this box I agree to the Privacy Policy *</label>
      <input id="bh_consent" name="consent" type="checkbox" required="required" />
      <button type="submit" data-automation-id="apply-modal-save">Apply</button>
    </form>
  </novo-modal>
</body></html>""",
    "/bullhorn/confirmation": """<!doctype html>
<html><head><title>Bullhorn Applied</title></head>
<body>
  <h1>Thank you!</h1>
  <p>You will be contacted by our recruiting team.</p>
</body></html>""",
}


class _MockATSHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        body = MOCK_PAGES.get(path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"Not Found")
            return
        raw = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        path = urllib.parse.urlparse(self.path).path
        self.send_response(303)
        self.send_header("Location", path)
        self.end_headers()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


class MockATSServer:
    def __init__(self) -> None:
        self._httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _MockATSHandler)
        self._httpd.allow_reuse_address = True
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self) -> "MockATSServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


# ---------------------------------------------------------------------------
# 2. HTML-Backed Playwright Page Adapter (parses REAL served HTML from MockATSServer)
# ---------------------------------------------------------------------------

class _SimpleDOMParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inputs: list[dict[str, str]] = []
        self.selects: list[dict[str, Any]] = []
        self.fieldsets: list[dict[str, Any]] = []
        self.dl_pairs: list[tuple[str, str]] = []
        self.buttons: list[dict[str, str]] = []
        self.iframes: list[dict[str, str]] = []
        self.forms: list[dict[str, str]] = []
        self.divs: list[dict[str, Any]] = []
        self.spans: list[dict[str, Any]] = []
        self.text_parts: list[str] = []
        self._labels_by_for: dict[str, str] = {}
        self._pending_label_text: str | None = None
        self._current_label_for: str | None = None
        self._current_label_buf: list[str] = []
        self._current_btn: dict[str, str] | None = None
        self._current_span: dict[str, Any] | None = None
        self._current_select: dict[str, Any] | None = None
        self._current_option: dict[str, str] | None = None
        self._current_fieldset: dict[str, Any] | None = None
        self._in_legend = False
        self._in_dt = False
        self._in_dd = False
        self._dt_buf: list[str] = []
        self._dd_buf: list[str] = []
        self._last_dt: str = ""
        self._in_title_or_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t in ("script", "style", "title"):
            self._in_title_or_script = True
        elif t == "form":
            self.forms.append(ad)
        elif t == "div":
            d_entry: dict[str, Any] = {**ad, "_tag": "div", "_text": "", "_value": ""}
            self.divs.append(d_entry)
        elif t == "span":
            self._current_span = {**ad, "_tag": "span", "_text": ""}
        elif t == "fieldset":
            self._current_fieldset = {**ad, "_legend": "", "_radios": []}
        elif t == "legend" and self._current_fieldset is not None:
            self._in_legend = True
        elif t == "dt":
            self._in_dt = True
            self._dt_buf = []
        elif t == "dd":
            self._in_dd = True
            self._dd_buf = []
        elif t == "label":
            self._current_label_for = ad.get("for", "")
            self._current_label_buf = []
        elif t == "select":
            lbl = self._labels_by_for.get(ad.get("id", ""), "") or (self._pending_label_text or "")
            self._pending_label_text = None
            self._current_select = {**ad, "_tag": "select", "_label": lbl, "_value": "", "_options": []}
        elif t == "option" and self._current_select is not None:
            self._current_option = {"value": ad.get("value", ""), "text": ""}
        elif t == "input":
            lbl = self._labels_by_for.get(ad.get("id", ""), "") or (self._pending_label_text or "")
            self._pending_label_text = None
            entry: dict[str, Any] = {**ad, "_tag": "input", "_label": lbl, "_value": ad.get("value", ""), "_checked": ("checked" in ad)}
            self.inputs.append(entry)
            if self._current_fieldset is not None and ad.get("type", "").lower() == "radio":
                self._current_fieldset["_radios"].append(entry)
        elif t in ("button", "a"):
            self._current_btn = {"tag": t, **ad, "_text": ""}
        elif t == "iframe":
            self.iframes.append(ad)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "title"):
            self._in_title_or_script = False
        elif t == "legend":
            self._in_legend = False
        elif t == "fieldset" and self._current_fieldset is not None:
            self.fieldsets.append(self._current_fieldset)
            self._current_fieldset = None
        elif t == "dt":
            self._in_dt = False
            self._last_dt = " ".join("".join(self._dt_buf).split())
        elif t == "dd":
            self._in_dd = False
            dd_txt = " ".join("".join(self._dd_buf).split())
            if self._last_dt and dd_txt:
                self.dl_pairs.append((self._last_dt, dd_txt))
        elif t == "option" and self._current_select is not None and self._current_option is not None:
            self._current_option["text"] = " ".join(self._current_option["text"].split())
            self._current_select["_options"].append(self._current_option)
            self._current_option = None
        elif t == "select" and self._current_select is not None:
            self.selects.append(self._current_select)
            self._current_select = None
        elif t == "label":
            txt = " ".join("".join(self._current_label_buf).split())
            if self._current_label_for:
                self._labels_by_for[self._current_label_for] = txt
                # Backfill radio labels appearing after <input type="radio" id="...">
                for inp in self.inputs:
                    if inp.get("id") == self._current_label_for and not inp.get("_label"):
                        inp["_label"] = txt
            self._pending_label_text = txt
            self._current_label_for = None
            self._current_label_buf = []
        elif t in ("button", "a") and self._current_btn is not None:
            self._current_btn["_text"] = " ".join(self._current_btn["_text"].split())
            self.buttons.append(self._current_btn)
            self._current_btn = None
        elif t == "span" and self._current_span is not None:
            self._current_span["_text"] = " ".join(self._current_span["_text"].split())
            self.spans.append(self._current_span)
            self._current_span = None

    def handle_data(self, data: str) -> None:
        if self._in_title_or_script:
            return
        if self._in_legend and self._current_fieldset is not None:
            self._current_fieldset["_legend"] += data
        if self._in_dt:
            self._dt_buf.append(data)
        if self._in_dd:
            self._dd_buf.append(data)
        if self._current_option is not None:
            self._current_option["text"] += data
        if self._current_label_for is not None:
            self._current_label_buf.append(data)
        if self._current_btn is not None:
            self._current_btn["_text"] += data
        if self._current_span is not None:
            self._current_span["_text"] += data
        if data.strip():
            self.text_parts.append(data.strip())


class _InputLocator:
    def __init__(self, elem: dict[str, Any] | None, *, simulate_react_reset: bool = False, items: list[dict[str, Any]] | None = None) -> None:
        self.items = items if items is not None else ([elem] if elem is not None else [])
        self.elem = self.items[0] if self.items else None
        self.simulate_react_reset = simulate_react_reset
        self.first = _InputLocator(self.elem, simulate_react_reset=simulate_react_reset) if items is not None else self

    def count(self) -> int:
        return len(self.items)

    def nth(self, idx: int) -> "_InputLocator":
        target = self.items[idx] if 0 <= idx < len(self.items) else None
        return _InputLocator(target, simulate_react_reset=self.simulate_react_reset)

    def is_visible(self) -> bool:
        if self.elem is None:
            return False
        return self.elem.get("type", "").lower() not in ("hidden", "file")

    def is_editable(self) -> bool:
        return self.elem is not None

    def get_attribute(self, name: str) -> str:
        return str((self.elem or {}).get(name.lower(), ""))

    def input_value(self) -> str:
        return str((self.elem or {}).get("_value", ""))

    def fill(self, val: str, timeout: int = 2000) -> None:
        if self.elem is not None:
            self.elem["_value"] = "" if self.simulate_react_reset else val

    def check(self, force: bool = False, timeout: int = 2000) -> None:
        if self.elem is not None:
            self.elem["_checked"] = True
            if not self.elem.get("_value"):
                self.elem["_value"] = "checked"

    def uncheck(self, force: bool = False, timeout: int = 2000) -> None:
        if self.elem is not None:
            self.elem["_checked"] = False

    def click(self, force: bool = False, timeout: int = 2000) -> None:
        if self.elem is not None and self.elem.get("type", "").lower() in ("radio", "checkbox"):
            self.check(timeout=timeout)

    def inner_text(self) -> str:
        return str((self.elem or {}).get("_text") or (self.elem or {}).get("_label") or (self.elem or {}).get("_value") or "")

    def is_checked(self) -> bool:
        return bool((self.elem or {}).get("_checked", False))

    def select_option(self, *, label: str | None = None, value: str | None = None, timeout: int = 2000) -> None:
        if self.elem is None or self.elem.get("_tag") != "select":
            raise ValueError("not a select")
        for opt in self.elem.get("_options") or []:
            if (label is not None and opt["text"] == label) or (value is not None and opt["value"] == value):
                self.elem["_value"] = opt["value"] or opt["text"]
                return
        raise ValueError(f"option not found: label={label} value={value}")

    def set_input_files(self, path: str, timeout: int = 4000) -> None:
        if self.elem is not None:
            fname = pathlib.Path(path).name
            self.elem["_value"] = f"C:\\fakepath\\{fname}"
            self.elem["_file_name"] = fname

    def evaluate(self, script: str, arg=None):
        if self.elem is None:
            return ""
        if "el.textContent = val" in script:
            self.elem["_value"] = str(arg or "")
            self.elem["_text"] = str(arg or "")
            return self.elem["_text"]
        if "el.tagName === 'INPUT' ? Boolean(el.checked)" in script:
            return bool(self.elem.get("_checked", False))
        if "label[for=" in script and "fb-dash-form-element" in script:
            return str(self.elem.get("_label") or "")
        if "el.multiple" in script:
            return False
        if "tagName" in script:
            return self.elem.get("_tag", "input")
        if "el.options" in script:
            return [[o["value"], o["text"]] for o in (self.elem.get("_options") or [])]
        return self.elem.get("_file_name", "")


class _FieldsetLocator:
    def __init__(self, groups: list[dict[str, Any]]) -> None:
        self.groups = groups

    def count(self) -> int:
        return len(self.groups)

    def nth(self, idx: int) -> "_FieldsetItem":
        return _FieldsetItem(self.groups[idx])


class _FieldsetItem:
    def __init__(self, grp: dict[str, Any]) -> None:
        self.grp = grp

    def inner_text(self) -> str:
        return " ".join(str(self.grp.get("_legend", "")).split())

    def locator(self, sel: str):
        if "radio" in sel:
            return _InputLocator(None, items=list(self.grp.get("_radios") or []))
        return _InputLocator(None)


class _ButtonLocator:
    def __init__(self, page: "HtmlBackedPage", btn: dict[str, str] | None) -> None:
        self.page = page
        self.btn = btn
        self.first = self

    def count(self) -> int:
        return 1 if self.btn is not None else 0

    def is_visible(self) -> bool:
        return self.btn is not None

    def get_attribute(self, name: str) -> str:
        if self.btn is None:
            return ""
        val = str(self.btn.get(name.lower(), ""))
        if name.lower() == "href" and val and not val.startswith(("http://", "https://")):
            return urllib.parse.urljoin(self.page.url, val)
        return val

    def click(self, timeout: int = 3000) -> None:
        if self.btn is None:
            return
        href = self.btn.get("href")
        if href:
            next_url = urllib.parse.urljoin(self.page.url, href)
            self.page.goto(next_url)
            return
        if self.btn.get("id") == "open_apply":
            self.page.reveal_iframes()
        elif self.btn.get("type", "").lower() == "submit":
            self.page.manual_submit()


class HtmlBackedPage:
    """Fetches real HTML from MockATSServer and implements the Playwright Page/Frame subset used by ats_autofill."""

    def __init__(self, *, reset_email_field: bool = False) -> None:
        self.url = ""
        self.html = ""
        self.dom = _SimpleDOMParser()
        self.frames: list[HtmlBackedPage] = []
        self._closed = False
        self._reset_email_field = reset_email_field
        self.screenshots_taken: list[str] = []

    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 25000) -> None:
        with urllib.request.urlopen(url, timeout=10) as resp:
            self.url = resp.geturl()
            self.html = resp.read().decode("utf-8", errors="replace")
        self.dom = _SimpleDOMParser()
        self.dom.feed(self.html)
        self.frames = []
        # Mount iframes immediately unless hidden behind Apply Now button
        if "display:none" not in self.html.replace(" ", ""):
            self.reveal_iframes()

    def reveal_iframes(self) -> None:
        self.frames = []
        base_host = urllib.parse.urlparse(self.url).netloc
        for ifr in self.dom.iframes:
            src = ifr.get("src", "")
            if src and src != "about:blank":
                target_u = urllib.parse.urljoin(self.url, src)
                if urllib.parse.urlparse(target_u).netloc != base_host:
                    continue
                child = HtmlBackedPage(reset_email_field=self._reset_email_field)
                child.goto(target_u)
                self.frames.append(child)

    def manual_submit(self) -> None:
        """Simulates the human manually clicking Submit on the form."""
        if not self.dom.forms:
            return
        action = self.dom.forms[0].get("action") or self.url
        target = urllib.parse.urljoin(self.url, action)
        req = urllib.request.Request(target, data=b"submitted=1", method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.url = resp.geturl()
            self.html = resp.read().decode("utf-8", errors="replace")
        self.dom = _SimpleDOMParser()
        self.dom.feed(self.html)
        self.frames = []

    def is_closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        self._closed = True

    def inner_text(self, sel: str) -> str:
        return "\n".join(self.dom.text_parts)

    def evaluate(self, script: str):
        """Synthesize live DOM_INSPECT_JS and PORTAL_QA_EXTRACT_JS output directly from real MockATSServer HTML."""
        if "pushQA" in script:
            qa = [{"question": q, "answer": a, "kind": "dl"} for q, a in self.dom.dl_pairs]
            links = [
                {"text": b.get("_text", ""), "href": urllib.parse.urljoin(self.url, b.get("href", ""))}
                for b in self.dom.buttons
                if b.get("tag") == "a" and b.get("href")
            ]
            has_pwd = any(inp.get("type", "").lower() == "password" for inp in self.dom.inputs)
            return {
                "url": self.url,
                "title": "",
                "has_password_input": has_pwd,
                "body_excerpt": "\n".join(self.dom.text_parts)[:1500],
                "qa": qa,
                "links": links,
            }
        if "form_html_excerpt" in script:
            fields = []
            radio_group_checked: dict[str, bool] = {}
            for inp in self.dom.inputs:
                if inp.get("type", "").lower() == "radio":
                    nm = inp.get("name", "")
                    radio_group_checked[nm] = radio_group_checked.get(nm, False) or bool(inp.get("_checked"))
            seen_radios: set[str] = set()
            for inp in self.dom.inputs:
                t = inp.get("type", "text").lower()
                if t == "hidden":
                    continue
                if t == "radio":
                    nm = inp.get("name", "")
                    if nm in seen_radios:
                        continue
                    seen_radios.add(nm)
                    legend = ""
                    for fs in self.dom.fieldsets:
                        if inp in (fs.get("_radios") or []):
                            legend = " ".join(str(fs.get("_legend", "")).split())
                            break
                    lbl = legend or inp.get("_label", "") or nm
                    req = ("required" in inp) or ("*" in lbl)
                    is_empty = not radio_group_checked.get(nm, False)
                    fields.append({
                        "tag": "input", "role": "", "type": "radio", "name": nm, "id": inp.get("id", ""),
                        "autocomplete": "", "placeholder": "", "data_automation_id": "", "label": lbl,
                        "required": req, "visible": True, "disabled": False, "is_empty": is_empty,
                        "value_length": 0 if is_empty else 3, "aria_invalid": False, "validation_message": "", "options": [],
                    })
                    continue
                if t == "checkbox":
                    lbl = inp.get("_label", "")
                    req = ("required" in inp) or ("*" in lbl)
                    is_empty = not bool(inp.get("_checked"))
                    fields.append({
                        "tag": "input", "role": "", "type": "checkbox", "name": inp.get("name", ""), "id": inp.get("id", ""),
                        "autocomplete": "", "placeholder": "", "data_automation_id": "", "label": lbl,
                        "required": req, "visible": True, "disabled": False, "is_empty": is_empty,
                        "value_length": 0 if is_empty else 3, "aria_invalid": False, "validation_message": "", "options": [],
                    })
                    continue
                val = inp.get("_file_name") or inp.get("_value", "")
                lbl = inp.get("_label", "")
                req = ("required" in inp) or ("*" in lbl)
                fields.append({
                    "tag": "input",
                    "role": "",
                    "type": t,
                    "name": inp.get("name", ""),
                    "id": inp.get("id", ""),
                    "autocomplete": inp.get("autocomplete", ""),
                    "placeholder": inp.get("placeholder", ""),
                    "data_automation_id": inp.get("data-automation-id", ""),
                    "label": lbl,
                    "required": req,
                    "visible": t != "file",
                    "disabled": False,
                    "is_empty": not bool(str(val).strip()),
                    "value_length": len(str(val)),
                    "aria_invalid": False,
                    "validation_message": "",
                    "options": [],
                })
            for sel in self.dom.selects:
                val = str(sel.get("_value") or "").strip()
                lbl = sel.get("_label", "")
                req = ("required" in sel) or ("*" in lbl)
                fields.append({
                    "tag": "select", "role": "", "type": "select", "name": sel.get("name", ""), "id": sel.get("id", ""),
                    "autocomplete": "", "placeholder": "", "data_automation_id": "", "label": lbl,
                    "required": req, "visible": True, "disabled": False, "is_empty": not bool(val),
                    "value_length": len(val), "aria_invalid": False, "validation_message": "",
                    "options": [o["text"] for o in (sel.get("_options") or [])],
                })
            buttons = [
                {
                    "tag": b.get("tag", "button"),
                    "type": b.get("type", ""),
                    "text": b.get("_text", ""),
                    "id": b.get("id", ""),
                    "data_automation_id": b.get("data-automation-id", ""),
                    "disabled": False,
                }
                for b in self.dom.buttons
            ]
            has_cap = any(
                "recaptcha" in (ifr.get("title", "") + ifr.get("src", "")).lower()
                for ifr in self.dom.iframes
            )
            return {
                "url": self.url,
                "title": "",
                "ready_state": "complete",
                "frameworks": ["mock_html"],
                "fields": fields,
                "buttons": buttons,
                "visible_errors": [],
                "has_captcha_widget": has_cap,
                "body_text_excerpt": "\n".join(self.dom.text_parts)[:2500],
                "form_html_excerpt": self.html[:4000],
            }
        return None

    def screenshot(self, path: str, full_page: bool = False) -> None:
        p = pathlib.Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        # Valid minimal 1x1 PNG header bytes for proof file verification
        p.write_bytes(b"\x89PNG\r\n\x1a\nMOCK_PROOF")
        self.screenshots_taken.append(str(p))

    def _matches_input_selector(self, elem: dict[str, Any], sel: str) -> bool:
        tag = elem.get("_tag", "input")
        if sel.startswith("#"):
            return elem.get("id", "") == sel[1:]
        if not sel.startswith(tag):
            return False
        for attr, op, val in re.findall(r"\[([a-z0-9_-]+)(\^=|\*=|=)['\"]([^'\"]+)['\"](?:\s+i)?\]", sel, re.I):
            actual = str(elem.get(attr.lower(), "")).lower()
            target = val.lower()
            if op == "=" and actual != target:
                return False
            if op == "*=" and target not in actual:
                return False
            if op == "^=" and not actual.startswith(target):
                return False
        return True

    def locator(self, sel: str):
        if sel == "fieldset":
            return _FieldsetLocator(self.dom.fieldsets)
        if sel.startswith("label[for="):
            m_for = re.search(r"for=['\"]([^'\"]+)['\"]", sel)
            txt = self.dom._labels_by_for.get(m_for.group(1), "") if m_for else ""
            if txt:
                lbl_obj = types.SimpleNamespace(count=lambda: 1, inner_text=lambda: txt)
                lbl_obj.first = lbl_obj
                return lbl_obj
            return _InputLocator(None)

        # Support iframe detection selectors (e.g. recaptcha)
        if "iframe[" in sel:
            matched = [
                ifr for ifr in self.dom.iframes
                if any(
                    (val.lower() in ifr.get(attr.lower(), "").lower())
                    for attr, val in re.findall(r"\[([a-z0-9_-]+)\*=['\"]([^'\"]+)['\"]", sel, re.I)
                )
            ]
            return _InputLocator(matched[0] if matched else None)

        # Support Naukri chatbot drawer, bot messages, radio container, contenteditable, and LinkedIn dialog containers
        if "botItem .msg" in sel or "botMsg .msg" in sel:
            msgs = [s for s in self.dom.spans if "msg" in s.get("class", "").split()]
            return _InputLocator(None, items=msgs)
        if sel in ("[id*='ChatbotContainer']", ".chatbot_Drawer", ".chatbot_MessageContainer"):
            drawer_divs = [
                d for d in self.dom.divs
                if "chatbotcontainer" in d.get("id", "").lower() or "chatbot_drawer" in d.get("class", "").lower()
            ]
            return _InputLocator(drawer_divs[0] if drawer_divs else None)
        if sel == ".singleselect-radiobutton-container":
            rc_divs = [d for d in self.dom.divs if "singleselect-radiobutton-container" in d.get("class", "")]
            if rc_divs:
                radios = [inp for inp in self.dom.inputs if inp.get("type", "").lower() == "radio"]
                lbls = [{"_tag": "label", "_text": inp.get("_label", "")} for inp in radios]
                rc_obj = types.SimpleNamespace(
                    count=lambda: 1,
                    is_visible=lambda: True,
                    locator=lambda sub: _InputLocator(None, items=radios if "radio" in sub else lbls),
                )
                rc_obj.first = rc_obj
                return rc_obj
            return _InputLocator(None)
        if "contenteditable='true'" in sel:
            ce_divs = [d for d in self.dom.divs if d.get("contenteditable", "").lower() == "true"]
            return _InputLocator(ce_divs[0] if ce_divs else None)
        if sel in ("div.jobs-easy-apply-modal", "div[role='dialog']"):
            modals = [d for d in self.dom.divs if d.get("role") == "dialog" or "jobs-easy-apply-modal" in d.get("class", "")]
            if modals:
                modal_proxy = types.SimpleNamespace(
                    count=lambda: 1,
                    is_visible=lambda: True,
                    locator=self.locator,
                )
                modal_proxy.first = modal_proxy
                return modal_proxy
            return _InputLocator(None)
        if "sendMsg" in sel:
            for b in self.dom.buttons:
                if "sendmsg" in b.get("class", "").lower():
                    return _ButtonLocator(self, b)
            return _ButtonLocator(self, None)
        if sel == "#applyButtonLinkContainer a":
            for b in self.dom.buttons:
                if b["tag"] == "a" and "company site" in b["_text"].lower():
                    return _ButtonLocator(self, b)
            return _ButtonLocator(self, None)

        # Support Apply / Verify / Next / Submit button selectors (including `#id`, `.class`, and `:not(...)`)
        if sel.startswith(("a[", "button[", "a:has-text", "button:has-text", "button#", "a#", "button.", "a.")):
            tag_want = re.split(r"[\[#.:]", sel, maxsplit=1)[0].lower()
            m_not_txt = re.search(r":not\(:has-text\((['\"])(.*?)\1\)\)", sel)
            m_not_attr = re.search(r":not\(\[([a-z0-9_-]+)\*=['\"]([^'\"]+)['\"](?:\s+i)?\]\)", sel, re.I)
            sel_clean = re.sub(r":not\(:has-text\((['\"])(.*?)\1\)\)", "", sel)
            sel_clean = re.sub(r":not\(\[[^\]]+\]\)", "", sel_clean)
            m_txt = re.search(r":has-text\((['\"])(.*?)\1\)", sel_clean)
            m_id = re.search(r"#([a-zA-Z0-9_-]+)", sel_clean)
            m_cls = re.search(r"\.([a-zA-Z0-9_-]+)", sel_clean)
            attrs_eq = re.findall(r"\[([a-z0-9_-]+)=['\"]([^'\"]+)['\"](?:\s+i)?\]", sel_clean, re.I)
            attrs_in = re.findall(r"\[([a-z0-9_-]+)\*=['\"]([^'\"]+)['\"](?:\s+i)?\]", sel_clean, re.I)
            for b in self.dom.buttons:
                if b["tag"] != tag_want:
                    continue
                if m_id and b.get("id", "") != m_id.group(1):
                    continue
                if m_cls and m_cls.group(1) not in b.get("class", "").split():
                    continue
                if attrs_eq and not all(b.get(k.lower(), "").lower() == v.lower() for k, v in attrs_eq):
                    continue
                if attrs_in and not all(v.lower() in b.get(k.lower(), "").lower() for k, v in attrs_in):
                    continue
                if m_not_txt and m_not_txt.group(2).lower() in b["_text"].lower():
                    continue
                if m_not_attr and m_not_attr.group(2).lower() in b.get(m_not_attr.group(1).lower(), "").lower():
                    continue
                if m_txt and m_txt.group(2).lower() not in b["_text"].lower():
                    continue
                return _ButtonLocator(self, b)
            return _ButtonLocator(self, None)

        # Support comma-separated input/select/#id selectors
        sub_sels = [s.strip() for s in sel.split(",") if s.strip()]
        pool = list(self.dom.inputs) + list(self.dom.selects)
        matches = [
            elem for elem in pool
            if any(self._matches_input_selector(elem, sub) for sub in sub_sels)
        ]
        if matches:
            reset = self._reset_email_field and ("email" in sel.lower())
            return _InputLocator(None, simulate_react_reset=reset, items=matches)
        return _InputLocator(None)

    def get_by_label(self, pat: re.Pattern[str]):
        for elem in list(self.dom.inputs) + list(self.dom.selects):
            if pat.search(elem.get("_label", "")):
                return _InputLocator(elem)
        return _InputLocator(None)


# ---------------------------------------------------------------------------
# 3. End-to-End Validation Tests (Deterministic + Optional Live Chrome)
# ---------------------------------------------------------------------------

class TestE2EValidation(unittest.TestCase):
    server: MockATSServer

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = MockATSServer().start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    def setUp(self) -> None:
        self.profile = json.loads((ROOT / "config" / "candidate_profile.example.json").read_text(encoding="utf-8"))
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = pathlib.Path(self.tmpdir.name)
        self.resume_file = self.tmp_path / "Verify_Resume.docx"
        self.resume_file.write_bytes(b"PK\x03\x04mock-docx-content")
        self.cand = {**self.profile["candidate"], "resume_docx_path": str(self.resume_file)}

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    # --- Fill Read-Back & Sensitive-Field Protection Tests ---

    def test_fill_page_safe_modern_greenhouse_html_verifies_readback_and_skips_sensitive(self) -> None:
        page = HtmlBackedPage()
        page.goto(f"{self.server.base_url}/greenhouse/job/101")

        report = af.fill_page_safe(page, self.cand)

        self.assertEqual(report["status"], "FILLED_PENDING_SUBMIT")
        self.assertFalse(report["submitted"])
        self.assertFalse(report["auto_submitted"])
        for expected_field in ("first_name", "last_name", "email", "phone", "linkedin_url", "github_url"):
            self.assertIn(expected_field, report["verified_fields"])
        self.assertEqual(report["unverified_fields"], [])
        self.assertTrue(report["resume_uploaded"])
        self.assertTrue(report["resume_verified"])
        self.assertEqual(report["resume_filename"], "Verify_Resume.docx")

        # Confirm sensitive visa & CTC fields in actual DOM remained completely untouched
        by_name = {inp.get("name", ""): inp.get("_value", "") for inp in page.dom.inputs}
        self.assertEqual(by_name.get("visa_sponsorship"), "")
        self.assertEqual(by_name.get("expected_ctc"), "")

    def test_fill_page_safe_lever_apply_html_verifies_all_fields_and_resume(self) -> None:
        page = HtmlBackedPage()
        page.goto(f"{self.server.base_url}/lever/acme/abc-123")
        # Overview has 0 inputs until Apply is clicked
        self.assertEqual(len(page.dom.inputs), 0)
        with patch.object(af.time, "sleep", lambda _s: None):
            clicked, page = af.click_apply_button_if_needed(page)
        self.assertTrue(clicked)
        self.assertTrue(page.url.endswith("/lever/acme/abc-123/apply"))

        report = af.fill_page_safe(page, self.cand)
        self.assertEqual(report["status"], "FILLED_PENDING_SUBMIT")
        for expected_field in ("full_name", "email", "phone", "location", "current_company", "linkedin_url", "github_url", "leetcode_url"):
            self.assertIn(expected_field, report["verified_fields"])
        self.assertTrue(report["resume_verified"])
        # Sensitive notice_period_days input MUST stay blank
        by_name = {inp.get("name", ""): inp.get("_value", "") for inp in page.dom.inputs}
        self.assertEqual(by_name.get("notice_period_days"), "")

    def test_fill_page_safe_embedded_iframe_clicks_apply_and_fills_child_frame(self) -> None:
        page = HtmlBackedPage()
        page.goto(f"{self.server.base_url}/embedded-careers")
        self.assertEqual(len(page.frames), 0)

        with patch.object(af.time, "sleep", lambda _s: None):
            clicked, page = af.click_apply_button_if_needed(page)
        self.assertTrue(clicked)
        self.assertEqual(len(page.frames), 1)

        report = af.fill_page_safe(page, self.cand)
        self.assertEqual(report["status"], "FILLED_PENDING_SUBMIT")
        self.assertIn("first_name", report["verified_fields"])
        self.assertIn("linkedin_url", report["verified_fields"])
        self.assertTrue(report["resume_verified"])

    def test_fill_page_safe_workday_overview_clicks_adventure_button_and_fills_form(self) -> None:
        page = HtmlBackedPage()
        page.goto(f"{self.server.base_url}/workday/job/555")
        with patch.object(af.time, "sleep", lambda _s: None):
            clicked, page = af.click_apply_button_if_needed(page)
        self.assertTrue(clicked)
        self.assertTrue(page.url.endswith("/workday/apply/555"))

        report = af.fill_page_safe(page, self.cand)
        for expected_field in ("first_name", "last_name", "email", "phone", "location"):
            self.assertIn(expected_field, report["verified_fields"])
        self.assertTrue(report["resume_verified"])
        by_name = {inp.get("name", ""): inp.get("_value", "") for inp in page.dom.inputs}
        self.assertEqual(by_name.get("salary_expectation"), "")

    def test_fill_page_safe_react_reset_input_flags_unverified_readback(self) -> None:
        page = HtmlBackedPage(reset_email_field=True)
        page.goto(f"{self.server.base_url}/greenhouse/job/101")

        report = af.fill_page_safe(page, self.cand)
        self.assertIn("email", report["unverified_fields"])
        self.assertNotIn("email", report["verified_fields"])
        self.assertIn("first_name", report["verified_fields"])

    # --- Post-Submit Confirmation Detection Tests ---

    def test_detect_submission_status_greenhouse_and_lever_confirmation_returns_submitted_confirmed(self) -> None:
        gh_page = HtmlBackedPage()
        gh_url = f"{self.server.base_url}/greenhouse/job/101"
        gh_page.goto(gh_url)
        before = af.detect_submission_status(gh_page, initial_url=gh_url)
        self.assertEqual(before["status"], "FILLED_PENDING_SUBMIT")
        self.assertFalse(before["submitted"])

        # Simulate human manually clicking Submit
        gh_page.manual_submit()
        after = af.detect_submission_status(gh_page, initial_url=gh_url)
        self.assertEqual(after["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(after["submitted"])
        self.assertTrue(after["confirmation_url"].endswith("/greenhouse/confirmation"))
        self.assertIn("Thank you for applying", after["evidence"])

        # Verify Lever /thanks confirmation too
        lv_page = HtmlBackedPage()
        lv_url = f"{self.server.base_url}/lever/acme/abc-123/apply"
        lv_page.goto(lv_url)
        lv_page.manual_submit()
        lv_after = af.detect_submission_status(lv_page, initial_url=lv_url)
        self.assertEqual(lv_after["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(lv_after["submitted"])
        self.assertTrue(lv_after["confirmation_url"].endswith("/thanks"))

    def test_detect_submission_status_validation_error_returns_validation_error_not_submitted(self) -> None:
        page = HtmlBackedPage()
        url = f"{self.server.base_url}/validation-error"
        page.goto(url)
        res = af.detect_submission_status(page, initial_url=url)
        self.assertEqual(res["status"], "VALIDATION_ERROR")
        self.assertFalse(res["submitted"])

    def test_detect_submission_status_captcha_gate_returns_captcha_paused(self) -> None:
        page = HtmlBackedPage()
        url = f"{self.server.base_url}/captcha-gate"
        page.goto(url)
        res = af.detect_submission_status(page, initial_url=url)
        self.assertEqual(res["status"], "CAPTCHA_PAUSED")
        self.assertFalse(res["submitted"])

    def test_detect_submission_status_closed_tab_returns_tab_closed_unconfirmed(self) -> None:
        page = HtmlBackedPage()
        page.goto(f"{self.server.base_url}/greenhouse/job/101")
        page.close()
        res = af.detect_submission_status(page)
        self.assertEqual(res["status"], "TAB_CLOSED_UNCONFIRMED")
        self.assertFalse(res["submitted"])

    # --- Full Autofill Session Monitor + Screenshots + JSON Report ---

    def test_run_autofill_monitors_manual_submit_saves_screenshots_and_report_json(self) -> None:
        """
        End-to-end simulation of run_autofill() with 2 real local mock ATS tabs:
          - Tab 1 (Greenhouse): filled, pre-submit screenshot saved, user manually clicks Submit
            -> monitor detects SUBMITTED_CONFIRMED + saves post-submit screenshot!
          - Tab 2 (Workday): filled, user leaves it open without submitting
            -> stays FILLED_PENDING_SUBMIT (never falsely marked submitted)!
        """
        created_pages: list[HtmlBackedPage] = []

        class MockContext:
            def __init__(self) -> None:
                p0 = HtmlBackedPage()
                created_pages.append(p0)
                self.pages = [p0]

            def new_page(self) -> HtmlBackedPage:
                p = HtmlBackedPage()
                created_pages.append(p)
                self.pages.append(p)
                return p

            def close(self) -> None:
                pass

        class MockChromium:
            def launch_persistent_context(self, **kwargs):
                return MockContext()

        class MockSyncPW:
            def __enter__(self):
                return types.SimpleNamespace(chromium=MockChromium())

            def __exit__(self, *args):
                return False

        fake_pw_mod = types.ModuleType("playwright.sync_api")
        fake_pw_mod.sync_playwright = lambda: MockSyncPW()
        fake_root_mod = types.ModuleType("playwright")
        fake_root_mod.sync_api = fake_pw_mod

        profile_file = self.tmp_path / "profile.json"
        profile_file.write_text(
            json.dumps({**self.profile, "candidate": self.cand}),
            encoding="utf-8",
        )
        report_file = self.tmp_path / "autofill_report.json"
        shots_dir = self.tmp_path / "screenshots"

        # Simulate user manually submitting Tab 1 during the manual review pause (while leaving Tab 2 unsubmitted)
        def _fake_input(_prompt: str = "") -> str:
            created_pages[0].manual_submit()
            return ""

        with patch.dict(sys.modules, {"playwright": fake_root_mod, "playwright.sync_api": fake_pw_mod}), \
             patch.object(af.time, "sleep", lambda _s: None), \
             patch.object(af.sys.stdin, "isatty", lambda: True), \
             patch("builtins.input", _fake_input):
            rc = af.run_autofill(
                [
                    f"{self.server.base_url}/greenhouse/job/101",
                    f"{self.server.base_url}/workday/job/555",
                ],
                profile_file,
                max_tabs=2,
                auto_submit=False,
                report_out=report_file,
                screenshots_dir=shots_dir,
            )

        self.assertEqual(rc, 0)
        self.assertTrue(report_file.exists())
        rep = json.loads(report_file.read_text(encoding="utf-8"))
        self.assertEqual(rep["total_tabs"], 2)
        self.assertEqual(rep["filled_verified_count"], 2)
        self.assertEqual(rep["submitted_confirmed_count"], 1)
        self.assertEqual(rep["pending_submit_count"], 1)

        r0, r1 = rep["results"]
        self.assertEqual(r0["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(r0["submitted"])
        self.assertTrue(pathlib.Path(r0["filled_screenshot"]).is_file())
        self.assertTrue(pathlib.Path(r0["submitted_screenshot"]).is_file())

        self.assertEqual(r1["status"], "FILLED_PENDING_SUBMIT")
        self.assertFalse(r1["submitted"])
        self.assertTrue(pathlib.Path(r1["filled_screenshot"]).is_file())
        self.assertEqual(r1["submitted_screenshot"], "")

    # --- Full 4-Stage CLI Pipeline End-to-End Test (Subprocesses) ---

    def test_e2e_4stage_pipeline_dry_run_to_autofill_reconciles_submitted_vs_pending_in_tracker(self) -> None:
        """
        Runs REAL Stage 2 -> Stage 3 -> Stage 4 (dry-run) -> Stage 4 (autofill) -> Stage 4 (autofill retry)
        subprocesses in an isolated temporary directory and verifies:
          1. Aggregator links are dropped; direct ATS links are kept & cleaned.
          2. Current employer and intern roles are excluded; strong SDE roles score HIGH.
          3. Stage 4 dry-run generates prep packets & PREPARED_DRY_RUN tracker rows.
          4. Stage 4 autofill advances PREPARED_DRY_RUN rows, reads autofill_report.json, and writes
             SUBMITTED_CONFIRMED vs FILLED_PENDING_SUBMIT with verified counts into applications_tracker.csv/.md.
          5. Re-running Stage 4 autofill skips SUBMITTED_CONFIRMED (preventing double-apply!) and retries
             only the FILLED_PENDING_SUBMIT job!
        """
        raw_jobs_file = self.tmp_path / "raw_jobs.json"
        filtered_file = self.tmp_path / "filtered_jobs.json"
        matched_dir = self.tmp_path / "matched"
        packets_dir = self.tmp_path / "packets"
        tracker_csv = self.tmp_path / "applications_tracker.csv"
        tracker_md = self.tmp_path / "applications_tracker.md"
        autofill_urls_file = self.tmp_path / "autofill_urls.txt"
        autofill_report_file = self.tmp_path / "autofill_report.json"
        profile_file = self.tmp_path / "profile.json"
        profile_file.write_text(json.dumps({**self.profile, "candidate": self.cand}), encoding="utf-8")

        raw_payload = {
            "jobs": [
                {
                    "title": "Senior Backend Software Engineer - Java & Distributed Systems",
                    "company": "Stripe",
                    "location": "Bengaluru, India",
                    "description": "4+ years Java 21, Spring Boot, Microservices, Kafka, Redis, PostgreSQL, Kubernetes, AWS, Agentic AI RAG.",
                    "apply_url": "https://boards.greenhouse.io/stripe/jobs/1001?utm_source=test",
                    "source": "google_jobs_chrome",
                },
                {
                    "title": "Senior Java Backend Engineer",
                    "company": "CRED",
                    "location": "Bengaluru, India",
                    "description": "4+ years Java, Spring Boot, Microservices, Kafka, Redis, PostgreSQL, AWS, Docker, System Design.",
                    "apply_url": "https://jobs.lever.co/cred/2002?utm_campaign=abc",
                    "source": "portal_lever:cred",
                },
                {
                    "title": "Senior Java Engineer",
                    "company": "Current Employer Inc",
                    "location": "Bengaluru",
                    "description": "Java Spring Boot Kafka",
                    "apply_url": "https://boards.greenhouse.io/current/jobs/3003",
                    "source": "portal_greenhouse:current",
                },
                {
                    "title": "Java Backend Developer",
                    "company": "AggregatorOnlyCo",
                    "location": "Bengaluru",
                    "description": "Java Spring Boot",
                    "apply_url": "https://www.jooble.org/desc/999",
                    "source": "google_jobs_chrome",
                },
            ]
        }
        raw_jobs_file.write_text(json.dumps(raw_payload), encoding="utf-8")

        # Stage 2 subprocess
        r2 = subprocess.run(
            [sys.executable, str(SCRIPTS / "02_dedupe_and_filter_ats.py"), "--input", str(raw_jobs_file), "--output", str(filtered_file)],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("kept_direct_jobs\": 3", r2.stdout)

        # Stage 3 subprocess
        subprocess.run(
            [sys.executable, str(SCRIPTS / "03_job_role_matcher.py"), "--input", str(filtered_file), "--profile", str(profile_file), "--out-dir", str(matched_dir), "--min-score", "70"],
            capture_output=True, text=True, check=True,
        )
        high_data = json.loads((matched_dir / "high_relevance_jobs.json").read_text(encoding="utf-8"))
        self.assertEqual(len(high_data["jobs"]), 2)

        # Stage 4 (dry-run) subprocess
        subprocess.run(
            [
                sys.executable, str(SCRIPTS / "04_prepare_and_autofill.py"),
                "--input", str(matched_dir / "high_relevance_jobs.json"),
                "--profile", str(profile_file),
                "--tracker-csv", str(tracker_csv),
                "--tracker-md", str(tracker_md),
                "--packets-dir", str(packets_dir),
                "--autofill-urls-file", str(autofill_urls_file),
                "--autofill-report", str(autofill_report_file),
                "--mode", "dry-run", "--max-apply", "5",
            ],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(len(list(packets_dir.glob("*.md"))), 2)

        # Helper stub simulating ats_autofill.py writing verified autofill_report.json
        stub_script = self.tmp_path / "stub_autofill.py"
        stub_script.write_text(
            """import argparse, json, pathlib
p = argparse.ArgumentParser()
p.add_argument("--urls-file", type=pathlib.Path)
p.add_argument("--profile", type=pathlib.Path)
p.add_argument("--report-out", type=pathlib.Path)
p.add_argument("--max-tabs", type=int, default=5)
a = p.parse_args()
urls = [u.strip() for u in a.urls_file.read_text(encoding="utf-8").splitlines() if u.strip()]
results = []
for u in urls:
    if "stripe" in u:
        results.append({
            "original_url": u, "status": "SUBMITTED_CONFIRMED", "submitted": True,
            "filled_fields": ["first_name", "last_name", "email", "phone"],
            "verified_fields": ["first_name", "last_name", "email", "phone"],
            "resume_uploaded": True, "resume_verified": True,
            "confirmation_evidence": "DOM confirmation text: 'Thank you for applying'",
        })
    else:
        results.append({
            "original_url": u, "status": "FILLED_PENDING_SUBMIT", "submitted": False,
            "filled_fields": ["full_name", "email", "phone"],
            "verified_fields": ["full_name", "email", "phone"],
            "resume_uploaded": True, "resume_verified": True,
            "confirmation_evidence": "Awaiting manual user review and Submit.",
        })
a.report_out.write_text(json.dumps({"results": results}, indent=2), encoding="utf-8")
""",
            encoding="utf-8",
        )

        # Stage 4 (autofill) subprocess right after dry-run: must advance BOTH PREPARED_DRY_RUN jobs!
        subprocess.run(
            [
                sys.executable, str(SCRIPTS / "04_prepare_and_autofill.py"),
                "--input", str(matched_dir / "high_relevance_jobs.json"),
                "--profile", str(profile_file),
                "--tracker-csv", str(tracker_csv),
                "--tracker-md", str(tracker_md),
                "--packets-dir", str(packets_dir),
                "--autofill-urls-file", str(autofill_urls_file),
                "--autofill-report", str(autofill_report_file),
                "--autofill-script", str(stub_script),
                "--mode", "autofill", "--max-apply", "5",
            ],
            capture_output=True, text=True, check=True,
        )
        with tracker_csv.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        latest = {r["company"]: r for r in rows}
        self.assertEqual(latest["Stripe"]["status"], "SUBMITTED_CONFIRMED")
        self.assertEqual(latest["Stripe"]["verified_fields"], "4/4")
        self.assertEqual(latest["Stripe"]["resume_verified"], "YES")
        self.assertIn("Thank you for applying", latest["Stripe"]["confirmation_evidence"])
        self.assertEqual(latest["CRED"]["status"], "FILLED_PENDING_SUBMIT")

        # Second Stage 4 (autofill) run: MUST skip Stripe (SUBMITTED_CONFIRMED) and ONLY retry CRED!
        subprocess.run(
            [
                sys.executable, str(SCRIPTS / "04_prepare_and_autofill.py"),
                "--input", str(matched_dir / "high_relevance_jobs.json"),
                "--profile", str(profile_file),
                "--tracker-csv", str(tracker_csv),
                "--tracker-md", str(tracker_md),
                "--packets-dir", str(packets_dir),
                "--autofill-urls-file", str(autofill_urls_file),
                "--autofill-report", str(autofill_report_file),
                "--autofill-script", str(stub_script),
                "--mode", "autofill", "--max-apply", "5",
            ],
            capture_output=True, text=True, check=True,
        )
        queued_second_run = [u.strip() for u in autofill_urls_file.read_text(encoding="utf-8").splitlines() if u.strip()]
        self.assertEqual(len(queued_second_run), 1)
        self.assertIn("jobs.lever.co/cred/2002", queued_second_run[0])

    # --- Opt-In Verified Auto-Apply + DevTools DOM Inspection + Gmail 8-Box OTP Tests ---

    def test_auto_submit_greenhouse_with_gmail_8box_otp_confirms_submission(self) -> None:
        """
        Full verified auto-apply E2E against MockATSServer `/greenhouse-otp/job/202`:
          1. Fills core fields + explicitly verified `expected_ctc` + resume (all DOM read-back verified).
          2. DevTools inspector confirms 0 unanswered required fields & 0 CAPTCHAs -> clicks Submit.
          3. Server transitions to `/greenhouse-otp/verify-code` (Greenhouse 8-box security-input-0..7).
          4. Auto-apply polls Gmail OTP fetcher -> gets `Ab3K9mP2` -> fills all 8 boxes + verifies read-back
             -> clicks Verify Code -> reaches `/greenhouse-otp/confirmation` -> `SUBMITTED_CONFIRMED`!
        """
        profile_with_verified = {
            **self.profile,
            "candidate": self.cand,
            "verified_application_answers": {
                **(self.profile.get("verified_application_answers") or {}),
                "expected_ctc": "35 LPA",
            },
        }
        gmail_calls: list[dict] = []

        def fake_gmail_fetcher(**kwargs):
            gmail_calls.append(kwargs)
            return {
                "ok": True,
                "code": "Ab3K9mP2",
                "masked_code": "Ab*****2",
                "sender": "no-reply@us.greenhouse-mail.io",
                "subject": "Security code for your application",
                "backend": "imap",
            }

        page = HtmlBackedPage()
        fake_ctx = types.SimpleNamespace(pages=[page])
        shots_dir = self.tmp_path / "otp_shots"
        snaps_dir = self.tmp_path / "otp_snaps"

        with patch.object(af.time, "sleep", lambda _s: None):
            _, rec = af.process_application_tab(
                page,
                fake_ctx,
                f"{self.server.base_url}/greenhouse-otp/job/202",
                f"{self.server.base_url}/greenhouse-otp/job/202",
                profile_with_verified,
                idx=1,
                auto_submit=True,
                use_gmail_otp=True,
                screenshots_dir=shots_dir,
                snapshots_dir=snaps_dir,
                code_fetcher=fake_gmail_fetcher,
            )

        self.assertEqual(rec["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(rec["submitted"])
        self.assertTrue(rec["auto_submitted"])
        self.assertTrue(rec["gmail_otp_used"])
        self.assertEqual(rec["gmail_otp_masked"], "Ab*****2")
        self.assertIn("expected_ctc", rec["verified_screening_fields"])
        self.assertTrue(rec["resume_verified"])
        self.assertEqual(len(gmail_calls), 1)
        self.assertTrue(rec["confirmation_url"].endswith("/greenhouse-otp/confirmation"))
        self.assertTrue(pathlib.Path(rec["filled_screenshot"]).is_file())
        self.assertTrue(pathlib.Path(rec["submitted_screenshot"]).is_file())
        self.assertGreaterEqual(len(rec["dom_snapshots"]), 2)
        self.assertTrue(pathlib.Path(rec["dom_snapshots"][0]).is_file())

    def test_auto_submit_blocks_when_required_screening_field_is_review_required(self) -> None:
        """If `expected_ctc` is still `REVIEW_REQUIRED`, auto-submit MUST refuse to guess or submit."""
        profile_unverified = {
            **self.profile,
            "candidate": self.cand,
            "verified_application_answers": {
                **(self.profile.get("verified_application_answers") or {}),
                "expected_ctc": "REVIEW_REQUIRED",
            },
        }
        page = HtmlBackedPage()
        fake_ctx = types.SimpleNamespace(pages=[page])
        snaps_dir = self.tmp_path / "blocked_snaps"

        with patch.object(af.time, "sleep", lambda _s: None):
            _, rec = af.process_application_tab(
                page,
                fake_ctx,
                f"{self.server.base_url}/greenhouse-otp/job/202",
                f"{self.server.base_url}/greenhouse-otp/job/202",
                profile_unverified,
                idx=1,
                auto_submit=True,
                screenshots_dir=None,
                snapshots_dir=snaps_dir,
            )

        self.assertEqual(rec["status"], "NEEDS_HUMAN_INPUT")
        self.assertFalse(rec["submitted"])
        self.assertFalse(rec["auto_submitted"])
        self.assertTrue(any("expected ctc" in str(u.get("label", "")).lower() for u in rec["unanswered_required"]))
        self.assertEqual(len(rec["dom_snapshots"]), 1)

    def test_auto_submit_pauses_cleanly_on_captcha_without_submitting(self) -> None:
        page = HtmlBackedPage()
        fake_ctx = types.SimpleNamespace(pages=[page])
        with patch.object(af.time, "sleep", lambda _s: None):
            _, rec = af.process_application_tab(
                page,
                fake_ctx,
                f"{self.server.base_url}/captcha-gate",
                f"{self.server.base_url}/captcha-gate",
                {**self.profile, "candidate": self.cand},
                idx=1,
                auto_submit=True,
                screenshots_dir=None,
                snapshots_dir=None,
            )
        self.assertEqual(rec["status"], "CAPTCHA_PAUSED")
        self.assertTrue(rec["captcha_detected"])
        self.assertFalse(rec["submitted"])
        self.assertFalse(rec["auto_submitted"])

    def test_e2e_amazon_microsoft_import_feeds_multi_widget_auto_apply_with_gmail_otp_and_submits(self) -> None:
        """
        Full end-to-end chain against local MockATSServer:
          1. Harvest previous application answers from mock Amazon Jobs (dashboard + detail page)
             and mock Microsoft Careers Action Center profile — verifying password/SSN/DOB are REDACTED.
          2. Merge imported verified answers into a fresh `candidate_profile.json`.
          3. Run `ats_autofill.process_application_tab(..., auto_submit=True, company='Databricks')`
             against `/multi-widget-otp/job/303` containing `<input>`, `<select>`, radio `<fieldset>`,
             consent `<input type='checkbox'>`, and a post-submit 6-digit Gmail OTP screen.
          4. Verify EVERY widget was filled via imported answers, `company='Databricks'` was sent to
             Gmail OTP lookup, and final status is `SUBMITTED_CONFIRMED` with screenshots & DOM snapshots!
        """
        amz_cfg = {
            "display_name": "Mock Amazon Jobs",
            "start_urls": [f"{self.server.base_url}/mock-amazon/dashboard"],
            "login_url_hints": ("/signin",),
            "api_host_hints": (),
            "app_link_re": re.compile(r"/mock-amazon/applications/", re.I),
        }
        ms_cfg = {
            "display_name": "Mock Microsoft Careers",
            "start_urls": [f"{self.server.base_url}/mock-microsoft/profile"],
            "login_url_hints": ("/signin",),
            "api_host_hints": (),
            "app_link_re": re.compile(r"/mock-microsoft/applications/", re.I),
        }

        harvest_page = HtmlBackedPage()
        with patch.object(pimp.time, "sleep", lambda _s: None):
            amz_rep = pimp.harvest_portal_pages(harvest_page, "amazon", amz_cfg, interactive=False)
            ms_rep = pimp.harvest_portal_pages(harvest_page, "microsoft", ms_cfg, interactive=False)

        consolidated = pimp.consolidate_harvested_records([amz_rep, ms_rep])
        # Password, SSN, and Date of Birth MUST be redacted (3 secrets across both mock portals)
        self.assertGreaterEqual(consolidated["redacted_secret_fields_count"], 3)
        raw_dump = json.dumps(consolidated)
        for secret in ("DoNotStorePwd99!", "123-45-6789", "1999-04-20"):
            self.assertNotIn(secret, raw_dump)

        prof_file = self.tmp_path / "imported_profile.json"
        prof_file.write_text(json.dumps({**self.profile, "candidate": self.cand}, indent=2), encoding="utf-8")
        merge_out = pimp.merge_imported_into_profile(consolidated, profile_path=prof_file)
        self.assertGreaterEqual(merge_out["canonical_fields_updated"], 7)

        imported_profile = json.loads(prof_file.read_text(encoding="utf-8"))
        gmail_calls: list[dict] = []

        def fake_gmail(**kwargs):
            gmail_calls.append(kwargs)
            return {
                "ok": True,
                "code": "648291",
                "masked_code": "64***1",
                "sender": "no-reply@databricks.careers",
                "subject": "Verification code for your Databricks application",
                "backend": "gmail_plugin_cli",
            }

        apply_page = HtmlBackedPage()
        fake_ctx = types.SimpleNamespace(pages=[apply_page])
        shots_dir = self.tmp_path / "mw_shots"
        snaps_dir = self.tmp_path / "mw_snaps"

        with patch.object(af.time, "sleep", lambda _s: None):
            _, rec = af.process_application_tab(
                apply_page,
                fake_ctx,
                f"{self.server.base_url}/multi-widget-otp/job/303",
                f"{self.server.base_url}/multi-widget-otp/job/303",
                imported_profile,
                idx=1,
                company="Databricks",
                auto_submit=True,
                use_gmail_otp=True,
                screenshots_dir=shots_dir,
                snapshots_dir=snaps_dir,
                code_fetcher=fake_gmail,
            )

        self.assertEqual(rec["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(rec["submitted"])
        self.assertTrue(rec["auto_submitted"])
        self.assertTrue(rec["gmail_otp_used"])
        self.assertEqual(rec["gmail_otp_masked"], "64***1")
        self.assertEqual(len(gmail_calls), 1)
        self.assertEqual(gmail_calls[0].get("company"), "Databricks")
        for key in ("work_authorization", "visa_sponsorship_needed", "expected_ctc", "non_compete_agreement", "privacy_consent"):
            self.assertIn(key, rec["verified_screening_fields"], f"Expected {key} filled from Amazon/Microsoft import")
        self.assertTrue(rec["confirmation_url"].endswith("/multi-widget-otp/confirmation"))
        self.assertTrue(pathlib.Path(rec["filled_screenshot"]).is_file())
        self.assertTrue(pathlib.Path(rec["submitted_screenshot"]).is_file())

    def test_auto_apply_enforces_5min_default_deadline_and_never_hangs_non_tty(self) -> None:
        """
        Verify hard execution-time limits prevent infinite waits:
          1. Default hard cap is 300s (5 minutes) in both `ats_autofill` and `live_devtools_agent`.
          2. Expired `deadline` in `process_application_tab` immediately returns `TIMED_OUT`.
          3. Non-TTY `run_autofill(auto_submit=True)` NEVER hangs in `_monitor_manual_submissions`
             even when a tab remains unsubmitted, and records `max_runtime_s` & `elapsed_seconds`.
          4. Stage 4 (`04_prepare_and_autofill.py`) catches hung subprocess timeout cleanly and marks `AUTO_APPLY_TIMEOUT`.
        """
        import time as _t

        livecdp = load_module("livecdp_t", SCRIPTS / "live_devtools_agent.py")
        self.assertEqual(af.DEFAULT_MAX_RUNTIME_S, 300)
        self.assertEqual(livecdp.DEFAULT_MAX_RUNTIME_S, 300)

        # 1. Expired deadline immediately returns TIMED_OUT without opening/blocking
        page = HtmlBackedPage()
        fake_ctx = types.SimpleNamespace(pages=[page])
        _, timed_rec = af.process_application_tab(
            page,
            fake_ctx,
            f"{self.server.base_url}/greenhouse/job/101",
            f"{self.server.base_url}/greenhouse/job/101",
            {**self.profile, "candidate": self.cand},
            auto_submit=True,
            deadline=_t.monotonic() - 1.0,
            screenshots_dir=None,
            snapshots_dir=None,
        )
        self.assertEqual(timed_rec["status"], "TIMED_OUT")
        self.assertFalse(timed_rec["submitted"])

        # 2. Non-TTY run_autofill(auto_submit=True) with an unsubmitted tab MUST return immediately (never hang!)
        class _MockCtx:
            def __init__(self) -> None:
                self.pages = [HtmlBackedPage()]

            def new_page(self) -> HtmlBackedPage:
                p = HtmlBackedPage()
                self.pages.append(p)
                return p

            def close(self) -> None:
                pass

        class _MockPW:
            def __enter__(self):
                return types.SimpleNamespace(
                    chromium=types.SimpleNamespace(launch_persistent_context=lambda **kw: _MockCtx())
                )

            def __exit__(self, *a):
                return False

        fake_pw_mod = types.ModuleType("playwright.sync_api")
        fake_pw_mod.sync_playwright = lambda: _MockPW()
        fake_root_mod = types.ModuleType("playwright")
        fake_root_mod.sync_api = fake_pw_mod

        prof_file = self.tmp_path / "p_timeout.json"
        prof_file.write_text(json.dumps({**self.profile, "candidate": self.cand}), encoding="utf-8")
        rep_file = self.tmp_path / "rep_timeout.json"

        t0 = _t.monotonic()
        with patch.dict(sys.modules, {"playwright": fake_root_mod, "playwright.sync_api": fake_pw_mod}), \
             patch.object(af.time, "sleep", lambda _s: None), \
             patch.object(af.sys.stdin, "isatty", lambda: False):
            rc = af.run_autofill(
                [f"{self.server.base_url}/captcha-gate"],
                prof_file,
                max_tabs=1,
                auto_submit=True,
                max_runtime_s=300,
                report_out=rep_file,
                screenshots_dir=None,
                snapshots_dir=None,
            )
        self.assertEqual(rc, 0)
        self.assertLess(_t.monotonic() - t0, 5.0)
        rep_data = json.loads(rep_file.read_text(encoding="utf-8"))
        self.assertEqual(rep_data["max_runtime_s"], 300)
        self.assertIsNotNone(rep_data["elapsed_seconds"])
        self.assertEqual(rep_data["results"][0]["status"], "CAPTCHA_PAUSED")

        # 3. Stage 4 cleanly handles subprocess.TimeoutExpired -> records AUTO_APPLY_TIMEOUT
        jobs_in = self.tmp_path / "hi.json"
        jobs_in.write_text(
            json.dumps({
                "jobs": [{
                    "company": "SlowCo",
                    "title": "Senior Java Engineer",
                    "location": "Bengaluru",
                    "relevance_score": 88,
                    "tier": "HIGH",
                    "ats_platform": "greenhouse",
                    "apply_url": "https://boards.greenhouse.io/slowco/jobs/999",
                    "matched_skills": ["java"],
                }]
            }),
            encoding="utf-8",
        )
        tcsv = self.tmp_path / "timeout_tracker.csv"
        tmd = self.tmp_path / "timeout_tracker.md"
        hang_stub = self.tmp_path / "hang_stub.py"
        hang_stub.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")

        orig_sub_run = s4.subprocess.run

        def _fake_timeout_run(cmd, **kw):
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=kw.get("timeout", 300))

        with patch.object(s4.subprocess, "run", _fake_timeout_run), \
             patch.object(sys, "argv", [
                 "04_prepare_and_autofill.py",
                 "--input", str(jobs_in),
                 "--profile", str(prof_file),
                 "--tracker-csv", str(tcsv),
                 "--tracker-md", str(tmd),
                 "--packets-dir", str(self.tmp_path / "pkts_to"),
                 "--autofill-urls-file", str(self.tmp_path / "urls_to.txt"),
                 "--autofill-report", str(self.tmp_path / "rep_to.json"),
                 "--autofill-script", str(hang_stub),
                 "--mode", "auto-apply",
                 "--max-runtime", "300",
             ]):
            s4.main()

        with tcsv.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "AUTO_APPLY_TIMEOUT")
        self.assertIn("300s", rows[0]["confirmation_evidence"])

    # --- Optional Live Chrome / Playwright E2E Test (Personal PC) ---

    def test_live_chrome_browser_e2e_fill_and_manual_submit_confirmation(self) -> None:
        if not RUN_LIVE_BROWSER and os.environ.get("RUN_LIVE_BROWSER_E2E", "").strip() != "1":
            self.skipTest("Pass --live-browser (or RUN_LIVE_BROWSER_E2E=1) on a machine with Chrome/Playwright enabled.")
        from playwright.sync_api import sync_playwright

        shots_dir = self.tmp_path / "live_shots"
        snaps_dir = self.tmp_path / "live_snaps"
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(channel="chrome", headless=False, timeout=8000)
            except Exception:
                try:
                    browser = pw.chromium.launch(headless=False, timeout=15000)
                except Exception:
                    browser = pw.chromium.launch(headless=True, timeout=15000)
            context = browser.new_context(viewport={"width": 1280, "height": 850})
            page = context.new_page()

            # 1. Live Greenhouse page in real Chrome (safe review mode)
            gh_url = f"{self.server.base_url}/greenhouse/job/101"
            page.goto(gh_url, wait_until="domcontentloaded")
            report = af.fill_page_safe(page, self.cand)
            self.assertEqual(report["status"], "FILLED_PENDING_SUBMIT")
            self.assertFalse(report["submitted"])
            self.assertGreaterEqual(len(report["verified_fields"]), 5)
            self.assertTrue(report["resume_verified"])
            self.assertEqual(page.locator("input[name='visa_sponsorship']").input_value(), "")
            self.assertEqual(page.locator("input[name='expected_ctc']").input_value(), "")

            pre_shot = shots_dir / "live_gh_filled.png"
            af._safe_screenshot(page, pre_shot)
            self.assertTrue(pre_shot.read_bytes().startswith(b"\x89PNG"))

            # 2. Simulate human manually clicking Submit in real Chrome
            page.locator("#submit_app").click()
            page.wait_for_load_state("domcontentloaded")
            sub = af.detect_submission_status(page, initial_url=gh_url)
            self.assertEqual(sub["status"], "SUBMITTED_CONFIRMED")
            self.assertTrue(sub["submitted"])

            post_shot = shots_dir / "live_gh_submitted.png"
            af._safe_screenshot(page, post_shot)
            self.assertTrue(post_shot.read_bytes().startswith(b"\x89PNG"))

            # 3. Live Chrome DevTools + Verified Auto-Apply + 8-Box Gmail OTP flow
            otp_page = context.new_page()
            profile_verified = {
                **self.profile,
                "candidate": self.cand,
                "verified_application_answers": {
                    **(self.profile.get("verified_application_answers") or {}),
                    "expected_ctc": "35 LPA",
                },
            }
            _, otp_rec = af.process_application_tab(
                otp_page,
                context,
                f"{self.server.base_url}/greenhouse-otp/job/202",
                f"{self.server.base_url}/greenhouse-otp/job/202",
                profile_verified,
                idx=2,
                auto_submit=True,
                use_gmail_otp=True,
                screenshots_dir=shots_dir,
                snapshots_dir=snaps_dir,
                code_fetcher=lambda **kw: {"ok": True, "code": "Ab3K9mP2", "masked_code": "Ab*****2", "sender": "no-reply@greenhouse.io", "backend": "mock"},
            )
            self.assertEqual(otp_rec["status"], "SUBMITTED_CONFIRMED")
            self.assertTrue(otp_rec["gmail_otp_used"])
            self.assertTrue(otp_rec["devtools"].get("cdp_enabled"))

            # 4. Live Embedded Iframe page (?gh_jid= style) in real Chrome
            page.goto(f"{self.server.base_url}/embedded-careers", wait_until="domcontentloaded")
            _, active_emb = af.click_apply_button_if_needed(page, context)
            emb_report = af.fill_page_safe(active_emb, self.cand)
            self.assertIn("first_name", emb_report["verified_fields"])
            self.assertTrue(emb_report["resume_verified"])

            # 5. Live Amazon/Microsoft DOM Harvester + Multi-Widget (<select>/radio/checkbox) Auto-Apply + Gmail OTP in real Chrome
            harv_page = context.new_page()
            amz_live = pimp.harvest_portal_pages(
                harv_page,
                "amazon",
                {
                    "display_name": "Live Mock Amazon",
                    "start_urls": [f"{self.server.base_url}/mock-amazon/dashboard"],
                    "login_url_hints": ("/signin",),
                    "api_host_hints": (),
                    "app_link_re": re.compile(r"/mock-amazon/applications/", re.I),
                },
                interactive=False,
            )
            ms_live = pimp.harvest_portal_pages(
                harv_page,
                "microsoft",
                {
                    "display_name": "Live Mock Microsoft",
                    "start_urls": [f"{self.server.base_url}/mock-microsoft/profile"],
                    "login_url_hints": ("/signin",),
                    "api_host_hints": (),
                    "app_link_re": re.compile(r"/mock-microsoft/applications/", re.I),
                },
                interactive=False,
            )
            live_cons = pimp.consolidate_harvested_records([amz_live, ms_live])
            live_prof_path = self.tmp_path / "live_imported_profile.json"
            live_prof_path.write_text(json.dumps({**self.profile, "candidate": self.cand}), encoding="utf-8")
            pimp.merge_imported_into_profile(live_cons, profile_path=live_prof_path)
            live_imported = json.loads(live_prof_path.read_text(encoding="utf-8"))

            mw_page = context.new_page()
            _, mw_rec = af.process_application_tab(
                mw_page,
                context,
                f"{self.server.base_url}/multi-widget-otp/job/303",
                f"{self.server.base_url}/multi-widget-otp/job/303",
                live_imported,
                idx=3,
                company="Databricks",
                auto_submit=True,
                use_gmail_otp=True,
                screenshots_dir=shots_dir,
                snapshots_dir=snaps_dir,
                code_fetcher=lambda **kw: {"ok": True, "code": "648291", "masked_code": "64***1", "sender": "no-reply@databricks.careers", "backend": "mock"},
            )
            self.assertEqual(mw_rec["status"], "SUBMITTED_CONFIRMED")
            self.assertTrue(mw_rec["gmail_otp_used"])
            self.assertIn("work_authorization", mw_rec["verified_screening_fields"])
            self.assertIn("visa_sponsorship_needed", mw_rec["verified_screening_fields"])
            self.assertIn("privacy_consent", mw_rec["verified_screening_fields"])

            # 6. Live Greenhouse React-Select page (Location autocomplete + Legal Name + Gender Male!=Female
            #    + Hispanic/Latino=No conditionally revealing Race=Asian + Acknowledgement checkbox + Submit!)
            rs_page = context.new_page()
            rs_profile = {
                **self.profile,
                "candidate": {**self.cand, "legal_name": "Alex Rivera", "location": "Hyderabad, India"},
                "verified_application_answers": {
                    **(self.profile.get("verified_application_answers") or {}),
                    "eeo_gender": "Male",
                    "eeo_hispanic_latino": "No",
                    "eeo_race_ethnicity": "Asian (Indian)",
                    "privacy_consent": "Yes",
                },
            }
            _, rs_rec = af.process_application_tab(
                rs_page,
                context,
                f"{self.server.base_url}/greenhouse-react-select/job/404",
                f"{self.server.base_url}/greenhouse-react-select/job/404",
                rs_profile,
                idx=4,
                auto_submit=True,
                use_gmail_otp=False,
                screenshots_dir=shots_dir,
                snapshots_dir=snaps_dir,
            )
            self.assertEqual(rs_rec["status"], "SUBMITTED_CONFIRMED")
            self.assertTrue(rs_rec["submitted"])
            self.assertIn("legal_name", rs_rec["verified_fields"])
            self.assertIn("location", rs_rec["verified_fields"])
            self.assertIn("eeo_gender", rs_rec["verified_screening_fields"])
            self.assertIn("eeo_hispanic_latino", rs_rec["verified_screening_fields"])
            self.assertIn("eeo_race_ethnicity", rs_rec["verified_screening_fields"])
            self.assertIn("privacy_consent", rs_rec["verified_screening_fields"])

            browser.close()

    def test_e2e_workday_multipage_env_login_autofill_with_resume_and_zero_password_leak(self) -> None:
        """
        End-to-end multi-page Workday flow against MockATSServer:
        Apply -> Login (`job_userid`/`job_password` env vars) -> Autofill with Resume ->
        Resume Upload (`Continue`) -> Step 2 My Information (`Save and Continue`) ->
        Step 3 Application Questions (`Save and Continue`) -> Step 4 Review (`Submit`) -> SUBMITTED_CONFIRMED.
        Also verifies raw `job_password` NEVER appears anywhere in the output report JSON!
        """
        secret_pwd = "MySuperSecretCareerPwd#2026"
        prof = {
            **self.profile,
            "candidate": self.cand,
            "verified_application_answers": {
                **(self.profile.get("verified_application_answers") or {}),
                "work_authorization": "Yes",
                "expected_ctc": "30 LPA",
                "privacy_consent": "Yes",
            },
        }
        page = HtmlBackedPage()
        ctx = types.SimpleNamespace(pages=[page])
        with patch.dict(os.environ, {"job_userid": self.cand["email"], "job_password": secret_pwd}, clear=False), \
             patch.object(af.time, "sleep", lambda _s: None):
            _, rec = af.process_application_tab(
                page,
                ctx,
                f"{self.server.base_url}/workday-multi/job/700",
                f"{self.server.base_url}/workday-multi/job/700",
                prof,
                idx=1,
                company="Cisco",
                auto_submit=True,
                use_gmail_otp=False,
                screenshots_dir=self.tmp_path / "shots",
                snapshots_dir=self.tmp_path / "snaps",
            )

        self.assertEqual(rec["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(rec["submitted"])
        self.assertTrue(rec["logged_in"])
        self.assertEqual(rec["login_mode"], "sign_in")
        self.assertTrue(rec["autofill_resume_used"])
        self.assertTrue(rec["resume_verified"])
        self.assertGreaterEqual(rec["steps_executed"], 5)
        self.assertIn("first_name", rec["verified_fields"])
        self.assertIn("work_authorization", rec["verified_screening_fields"])
        self.assertIn("expected_ctc", rec["verified_screening_fields"])
        self.assertIn("privacy_consent", rec["verified_screening_fields"])
        # Hard security invariant: raw job_password MUST NEVER leak into report or DOM snapshots!
        serialized_rec = json.dumps(rec)
        self.assertNotIn(secret_pwd, serialized_rec)
        for snap_file in rec["dom_snapshots"]:
            self.assertNotIn(secret_pwd, pathlib.Path(snap_file).read_text(encoding="utf-8"))

    def test_e2e_oracle_jpmorgan_email_pin_gate_and_multipage_submit(self) -> None:
        """
        End-to-end Oracle Recruiting Cloud / JPMorgan Chase multi-page flow against MockATSServer:
        Apply Now -> Step 1 Email Gate (email + consent + Next) -> Step 2 Confirm Your Identity
        (6-digit Gmail PIN + Verify PIN) -> Step 3 Contact & Resume (Continue) ->
        Step 4 Application Questions & Submit -> SUBMITTED_CONFIRMED!
        """
        prof = {
            **self.profile,
            "candidate": self.cand,
            "verified_application_answers": {
                **(self.profile.get("verified_application_answers") or {}),
                "work_authorization": "Yes",
                "expected_ctc": "30 LPA",
                "privacy_consent": "Yes",
            },
        }
        otp_calls: list[dict[str, Any]] = []

        def fake_pin_fetcher(**kw):
            otp_calls.append(kw)
            return {
                "ok": True,
                "code": "482910",
                "masked_code": "48***0",
                "sender": "no-reply@jpmchase.com",
                "subject": "Confirm Your Identity",
                "backend": "mock",
            }

        page = HtmlBackedPage()
        ctx = types.SimpleNamespace(pages=[page])
        with patch.object(af.time, "sleep", lambda _s: None):
            _, rec = af.process_application_tab(
                page,
                ctx,
                f"{self.server.base_url}/oracle-jpmc/job/800",
                f"{self.server.base_url}/oracle-jpmc/job/800",
                prof,
                idx=1,
                company="JPMorgan",
                auto_submit=True,
                use_gmail_otp=True,
                screenshots_dir=self.tmp_path / "shots",
                snapshots_dir=self.tmp_path / "snaps",
                code_fetcher=fake_pin_fetcher,
            )

        self.assertEqual(rec["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(rec["submitted"])
        self.assertTrue(rec["gmail_otp_used"])
        self.assertEqual(rec["gmail_otp_masked"], "48***0")
        self.assertEqual(len(otp_calls), 1)
        self.assertEqual(otp_calls[0]["company"], "JPMorgan")
        self.assertTrue(rec["resume_verified"])
        self.assertIn("first_name", rec["verified_fields"])
        self.assertIn("work_authorization", rec["verified_screening_fields"])
        self.assertIn("expected_ctc", rec["verified_screening_fields"])
        kinds = [ws.get("kind") for ws in rec.get("wizard_steps") or []]
        self.assertIn("email_gate", kinds)
        self.assertIn("email_otp", kinds)
        self.assertIn("form_page", kinds)

    def test_e2e_generate_validated_script_from_live_html_and_execute_to_submit(self) -> None:
        """
        End-to-end validation-driven script generation test:
        1. Inspect real MockATSServer multi-widget HTML via devtools_inspector.inspect_page_state().
        2. Generate a clean, audited script inside scripts/custom/ via generate_validated_script().
        3. Import the generated script dynamically and run execute_validated_plan_on_page() on a fresh
           HtmlBackedPage -> verifies every DOM widget (<input>, <select>, radio, checkbox, file)
           + Gmail OTP + SUBMITTED_CONFIRMED!
        """
        gvs_mod = load_module("gvs_e2e_mod", SCRIPTS / "generate_validated_script.py")
        prof = {
            **self.profile,
            "candidate": self.cand,
            "verified_application_answers": {
                **(self.profile.get("verified_application_answers") or {}),
                "work_authorization": "Yes",
                "visa_sponsorship_needed": "No",
                "expected_ctc": "30 LPA",
                "non_compete_agreement": "No",
                "privacy_consent": "Yes",
            },
        }
        prof_file = self.tmp_path / "gen_profile.json"
        prof_file.write_text(json.dumps(prof), encoding="utf-8")

        # 1. Inspect real HTML page
        insp_page = HtmlBackedPage()
        insp_page.goto(f"{self.server.base_url}/multi-widget-otp/job/303")
        state = af._devtools_mod.inspect_page_state(insp_page)
        self.assertGreaterEqual(state["field_count"], 8)

        # 2. Generate & audit page-specific script inside real repo scripts/custom/ (cleaned up after test)
        tmp_slug = "tmp_e2e_multi_widget_apply"
        reg_path = ROOT / "scripts" / "custom" / "registry.json"
        orig_reg = reg_path.read_text(encoding="utf-8") if reg_path.exists() else None
        gen_path = ROOT / "scripts" / "custom" / f"{tmp_slug}.py"
        try:
            gen = gvs_mod.generate_validated_script(
                state,
                name=tmp_slug,
                company="Databricks",
                profile_path=prof_file,
                custom_dir=ROOT / "scripts" / "custom",
                repo_root=ROOT,
            )
            self.assertTrue(gen["ok"], f"Generated script audit failed: {gen}")
            self.assertTrue(gen["audit"]["ok"])
            gen_path = pathlib.Path(gen["script_path"])
            src_text = gen_path.read_text(encoding="utf-8")
            # Confirm ZERO hardcoded PII inside generated script
            self.assertNotIn(self.cand["email"], src_text)
            self.assertNotIn(self.cand["phone"], src_text)

            # 3. Dynamically load & execute the generated script against a fresh HtmlBackedPage!
            gen_mod = load_module("generated_e2e_apply", gen_path)
            run_page = HtmlBackedPage()
            run_page.goto(f"{self.server.base_url}/multi-widget-otp/job/303")
            fake_otp = lambda **kw: {"ok": True, "code": "648291", "masked_code": "64***1", "sender": "no-reply@databricks.careers", "backend": "mock"}
            with patch.object(gen_mod._af.time, "sleep", lambda _s: None), \
                 patch.object(gen_mod._af._otp_mod, "wait_for_verification_code", fake_otp):
                out = gen_mod.execute_validated_plan_on_page(run_page, prof, company="Databricks", auto_submit=True)

            self.assertTrue(out["ok"], f"Generated script run failed: {out}")
            self.assertEqual(out["status"], "SUBMITTED_CONFIRMED")
            self.assertGreaterEqual(out["validated_widgets_run"], 8)
        finally:
            if gen_path.exists():
                gen_path.unlink()
            if orig_reg is not None:
                reg_path.write_text(orig_reg, encoding="utf-8")
            elif reg_path.exists():
                reg_path.unlink()

    def test_e2e_linkedin_easy_apply_multistep_nosubmit_and_unseen_pause(self) -> None:
        """E2E LinkedIn Easy Apply modal: Contact dropdowns + resume + skill YoE + unfollow + Submit, --no-submit pause, and unseen-question pause."""
        ba = json.loads((ROOT / "config" / "board_answers.example.json").read_text(encoding="utf-8"))
        prof = {**self.profile, "candidate": self.cand}

        # 1. Full multi-step Easy Apply (auto_submit=True) -> SUBMITTED_CONFIRMED
        p_auto = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None):
            _, rec_ok = jba.apply_linkedin_job(
                p_auto,
                None,
                f"{self.server.base_url}/mock-linkedin/easy-job",
                prof,
                board_answers=ba,
                ats_resolver=af.resolve_verified_screening_answer,
                scorer=af._option_match_score,
                auto_submit=True,
                screenshots_dir=self.tmp_path / "shots_li",
            )
        self.assertEqual(rec_ok["apply_route"], "linkedin_easy_apply")
        self.assertEqual(rec_ok["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(rec_ok["submitted"])
        self.assertTrue(rec_ok["resume_verified"])
        self.assertIn("skill_yoe:java", rec_ok["verified_fields"])

        # 2. Manual review (--no-submit / auto_submit=False) pauses cleanly at Review without submitting!
        p_rev = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None):
            _, rec_rev = jba.apply_linkedin_job(
                p_rev,
                None,
                f"{self.server.base_url}/mock-linkedin/easy-job",
                prof,
                board_answers=ba,
                ats_resolver=af.resolve_verified_screening_answer,
                scorer=af._option_match_score,
                auto_submit=False,
                screenshots_dir=self.tmp_path / "shots_li",
            )
        self.assertEqual(rec_rev["status"], "FILLED_PENDING_SUBMIT")
        self.assertFalse(rec_rev["submitted"])

        # 3. Unseen required question pauses cleanly (NEEDS_HUMAN_INPUT) — zero fabrication!
        p_unseen = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None):
            _, rec_un = jba.apply_linkedin_job(
                p_unseen,
                None,
                f"{self.server.base_url}/mock-linkedin/easy-unseen",
                prof,
                board_answers=ba,
                ats_resolver=af.resolve_verified_screening_answer,
                scorer=af._option_match_score,
                auto_submit=True,
                screenshots_dir=self.tmp_path / "shots_li",
            )
        self.assertEqual(rec_un["status"], "NEEDS_HUMAN_INPUT")
        self.assertFalse(rec_un["submitted"])
        self.assertTrue(any("lunar" in u["label"].lower() for u in rec_un["unanswered_required"]))

    def test_e2e_linkedin_external_redirect_hands_off_to_ats_autofill(self) -> None:
        """E2E LinkedIn External Apply -> redirects to company Greenhouse page -> hands off directly to ats_autofill."""
        prof = {**self.profile, "candidate": self.cand}
        page = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None), patch.object(af.time, "sleep", lambda _s: None):
            _, rec = jba.apply_linkedin_job(
                page,
                None,
                f"{self.server.base_url}/mock-linkedin/external-job",
                prof,
                ats_handoff_fn=af.process_application_tab,
                ats_resolver=af.resolve_verified_screening_answer,
                scorer=af._option_match_score,
                auto_submit=False,
                screenshots_dir=self.tmp_path / "shots_li_ext",
                snapshots_dir=None,
            )
        self.assertEqual(rec["apply_route"], "linkedin_external_career_site")
        self.assertIn("/greenhouse/job/101", rec["redirected_to_url"])
        self.assertIn("first_name", rec["verified_fields"])
        self.assertIn("email", rec["verified_fields"])
        self.assertTrue(rec["resume_verified"])
        self.assertEqual(rec["status"], "FILLED_PENDING_SUBMIT")

    def test_e2e_naukri_chatbot_drawer_and_company_site_redirect(self) -> None:
        """E2E Naukri Recruiter Chatbot Drawer (radio + contenteditable + unseen pause) AND 'Apply on company site' -> Workday handoff."""
        ba = json.loads((ROOT / "config" / "board_answers.example.json").read_text(encoding="utf-8"))
        prof = {**self.profile, "candidate": self.cand}

        # 1. Naukri Chatbot Drawer: Radio (.singleselect-radiobutton-container) + Contenteditable (div.textArea) -> SUBMITTED_CONFIRMED
        p_chat = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None):
            _, rec_chat = jba.apply_naukri_job(
                p_chat,
                None,
                f"{self.server.base_url}/mock-naukri/chat-job",
                prof,
                board_answers=ba,
                ats_resolver=af.resolve_verified_screening_answer,
                scorer=af._option_match_score,
                auto_submit=True,
                screenshots_dir=self.tmp_path / "shots_nk",
            )
        self.assertEqual(rec_chat["apply_route"], "naukri_chatbot")
        self.assertEqual(rec_chat["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(rec_chat["submitted"])
        self.assertEqual(len(rec_chat["chatbot_transcript"]), 2)
        self.assertEqual(rec_chat["chatbot_transcript"][0]["widget"], "radio")
        self.assertEqual(rec_chat["chatbot_transcript"][1]["widget"], "contenteditable")

        # 2. Naukri Chatbot unseen question -> pauses cleanly (NEEDS_HUMAN_INPUT)
        p_unseen = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None):
            _, rec_un = jba.apply_naukri_job(
                p_unseen,
                None,
                f"{self.server.base_url}/mock-naukri/chat-unseen",
                prof,
                board_answers=ba,
                ats_resolver=af.resolve_verified_screening_answer,
                scorer=af._option_match_score,
                auto_submit=True,
                screenshots_dir=self.tmp_path / "shots_nk",
            )
        self.assertEqual(rec_un["status"], "NEEDS_HUMAN_INPUT")
        self.assertFalse(rec_un["submitted"])
        self.assertTrue(any("submarine" in u["label"].lower() for u in rec_un["unanswered_required"]))

        # 3. Naukri "Apply on company site" (#company-site-button) -> Workday ats_autofill handoff!
        p_ext = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None), patch.object(af.time, "sleep", lambda _s: None):
            _, rec_ext = jba.apply_naukri_job(
                p_ext,
                None,
                f"{self.server.base_url}/mock-naukri/external-job",
                prof,
                ats_handoff_fn=af.process_application_tab,
                ats_resolver=af.resolve_verified_screening_answer,
                scorer=af._option_match_score,
                auto_submit=False,
                screenshots_dir=self.tmp_path / "shots_nk",
                snapshots_dir=None,
            )
        self.assertEqual(rec_ext["apply_route"], "naukri_external_career_site")
        self.assertIn("/workday/apply/555", rec_ext["redirected_to_url"])
        self.assertIn("first_name", rec_ext["verified_fields"])
        self.assertTrue(rec_ext["resume_verified"])

    def test_e2e_indeed_turnstile_pause_external_handoff_and_bullhorn_portal(self) -> None:
        """E2E Indeed Cloudflare Turnstile clean pause, Indeed external career redirect, and Bullhorn Career Portal submit."""
        prof = {
            **self.profile,
            "candidate": self.cand,
            "verified_application_answers": {
                **self.profile.get("verified_application_answers", {}),
                "privacy_consent": "Yes",
            },
        }

        # 1. Indeed Turnstile / CAPTCHA pauses immediately — NEVER bypasses!
        p_cap = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None):
            _, rec_cap = jba.apply_indeed_job(
                p_cap,
                None,
                f"{self.server.base_url}/mock-indeed/turnstile",
                prof,
                auto_submit=True,
                screenshots_dir=None,
            )
        self.assertEqual(rec_cap["status"], "CAPTCHA_PAUSED")
        self.assertTrue(rec_cap["captcha_detected"])
        self.assertFalse(rec_cap["submitted"])

        # 2. Indeed "Apply on company site" -> Greenhouse ats_autofill handoff
        p_ind_ext = HtmlBackedPage()
        with patch.object(jba.time, "sleep", lambda _s: None), patch.object(af.time, "sleep", lambda _s: None):
            _, rec_ind_ext = jba.apply_indeed_job(
                p_ind_ext,
                None,
                f"{self.server.base_url}/mock-indeed/external-job",
                prof,
                ats_handoff_fn=af.process_application_tab,
                auto_submit=False,
                screenshots_dir=None,
                snapshots_dir=None,
            )
        self.assertEqual(rec_ind_ext["apply_route"], "indeed_external_career_site")
        self.assertIn("/greenhouse/job/101", rec_ind_ext["redirected_to_url"])
        self.assertTrue(rec_ind_ext["resume_verified"])

        # 3. Bullhorn Career Portal <novo-modal> form fill + data-automation-id="apply-modal-save" Submit!
        p_bh = HtmlBackedPage()
        with patch.object(af.time, "sleep", lambda _s: None):
            _, rec_bh = af.process_application_tab(
                p_bh,
                None,
                f"{self.server.base_url}/bullhorn/job/402",
                f"{self.server.base_url}/bullhorn/job/402",
                prof,
                auto_submit=True,
                use_gmail_otp=False,
                screenshots_dir=self.tmp_path / "shots_bh",
                snapshots_dir=None,
            )
        self.assertEqual(rec_bh["status"], "SUBMITTED_CONFIRMED")
        self.assertTrue(rec_bh["submitted"])
        self.assertTrue(rec_bh["resume_verified"])
        self.assertIn("first_name", rec_bh["verified_fields"])
        self.assertIn("email", rec_bh["verified_fields"])


if __name__ == "__main__":
    if "--live-browser" in sys.argv:
        RUN_LIVE_BROWSER = True
        os.environ["RUN_LIVE_BROWSER_E2E"] = "1"
        sys.argv.remove("--live-browser")
    unittest.main(verbosity=2)
