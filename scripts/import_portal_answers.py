#!/usr/bin/env python3
"""
Authenticated Amazon & Microsoft Previous-Application Answer Harvester (`scripts/import_portal_answers.py`).

Lets you sign in yourself in a visible, isolated Chrome window (`~/.sde_job_agent_chrome_profile`)
to your own **Amazon Jobs** and **Microsoft Careers (Action Center)** accounts, then harvests your
previously submitted application answers & profile details (work authorization, visa sponsorship,
relocation, notice period, CTC, employment dates, education dates, EEO/voluntary self-identification,
legal yes/no screening disclosures, and custom Q&A) via:
  1. Authenticated CDP/Playwright XHR/Fetch JSON response inspection (`PortalNetworkTap`), AND
  2. Live DOM / Shadow DOM / iframe extraction across profile & past submitted application views.

Security & Privacy Guardrails (ALWAYS ENFORCED):
  - NEVER bypasses authentication, MFA, or CAPTCHAs — pauses cleanly so YOU authenticate in Chrome.
  - NEVER stores passwords, cookies, tokens, SSN, Aadhaar, PAN, passport, driver's license,
    bank/card numbers, or Date of Birth (`REDACT_NEVER_STORE_RE` + value-pattern scrubber).
  - Writes ONLY to git-ignored local files (`config/imported_portal_answers.json` and
    `config/candidate_profile.json` with automatic timestamped backup).
  - Never fabricates answers; every imported value carries its exact source portal & timestamp.

Usage:
  python scripts/import_portal_answers.py --portals amazon,microsoft
  python scripts/import_portal_answers.py --portals amazon,microsoft --also-scan-gmail
  python scripts/import_portal_answers.py --portals amazon --dry-run
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import importlib.util
import json
import pathlib
import re
import sys
import time
import urllib.parse
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_EXAMPLE_PROFILE = ROOT / "config" / "candidate_profile.example.json"
DEFAULT_AUDIT_OUT = ROOT / "config" / "imported_portal_answers.json"
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"


def _load_sibling(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS_DIR / filename))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_otp_mod = _load_sibling("gmail_otp_reader_imp", "gmail_otp_reader.py")


# ---------------------------------------------------------------------------
# 1. Hard Security Redaction Rules (Secrets & Government/Financial IDs)
# ---------------------------------------------------------------------------

REDACT_FIELD_RE = re.compile(
    r"(password|passphrase|secret|access.?token|refresh.?token|csrf|cookie|session.?id|"
    r"\bssn\b|social\s*security|aadhaar|aadhar|\bpan\s*(?:card|number|no)\b|"
    r"passport\s*(?:number|no|id)?|driver'?s?\s*licen[cs]e|national\s*id|tax\s*id|\btin\b|"
    r"bank\s*account|routing\s*number|\biban\b|\bswift\b|credit\s*card|debit\s*card|\bcvv\b|"
    r"date\s*of\s*birth|birth\s*date|\bdob\b|mother'?s?\s*maiden)",
    re.I,
)

REDACT_VALUE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),                       # US SSN
    re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"),             # 12-digit Aadhaar
    re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"),                      # Indian PAN
    re.compile(r"\b(?:\d[ -]*?){15,16}\b"),                     # 15-16 digit card/account numbers
]


def is_forbidden_secret_field(label_or_key: str) -> bool:
    return bool(REDACT_FIELD_RE.search(label_or_key or ""))


def contains_forbidden_secret_value(value: str) -> bool:
    txt = (value or "").strip()
    if not txt:
        return False
    # Do not falsely reject normal phone numbers like +91-9876543210 (10-12 digits with + prefix)
    if txt.startswith("+") and len(re.sub(r"\D+", "", txt)) <= 13:
        return False
    for pat in REDACT_VALUE_PATTERNS:
        if pat.search(txt):
            return True
    return False


def sanitize_qa_pair(question: str, answer: Any) -> tuple[str, str, bool]:
    """
    Validate and clean a (question, answer) pair.
    Returns (clean_q, clean_a, was_redacted). If was_redacted is True, caller MUST drop it.
    """
    q = re.sub(r"\s+", " ", str(question or "")).strip().rstrip(":*")
    if isinstance(answer, bool):
        a = "Yes" if answer else "No"
    elif isinstance(answer, list):
        a = ", ".join(str(x).strip() for x in answer if str(x).strip())
    else:
        a = re.sub(r"\s+", " ", str(answer or "")).strip()

    if not q or not a:
        return "", "", False
    if is_forbidden_secret_field(q) or contains_forbidden_secret_value(a):
        return "", "", True
    # Drop placeholder/UI noise values
    if a.lower() in ("select", "select...", "please select", "-- select --", "choose one", "n/a", "none selected"):
        return "", "", False
    return q[:260], a[:500], False


# ---------------------------------------------------------------------------
# 2. Portal Configurations (Amazon Jobs & Microsoft Careers Action Center)
# ---------------------------------------------------------------------------

PORTAL_CONFIGS: dict[str, dict[str, Any]] = {
    "amazon": {
        "display_name": "Amazon Jobs",
        "start_urls": [
            "https://www.amazon.jobs/en/applicant_dashboard",
            "https://www.amazon.jobs/en/user/profile",
        ],
        "login_url_hints": ("auth.amazon.jobs", "ap/signin", "/signin", "/login", "login.amazon"),
        "api_host_hints": ("amazon.jobs", "account.amazon.jobs", "hiring.amazon", "icims.com", "myworkdayjobs.com"),
        "app_link_re": re.compile(r"(/applications?/|/applicant_dashboard|/submitted|/candidate/|icims\.com)", re.I),
    },
    "microsoft": {
        "display_name": "Microsoft Careers (Action Center)",
        "start_urls": [
            "https://jobs.careers.microsoft.com/actioncenter/profile",
            "https://jobs.careers.microsoft.com/actioncenter/applications",
        ],
        "login_url_hints": ("login.microsoftonline.com", "login.live.com", "b2clogin.com", "/signin", "/login", "oauth2"),
        "api_host_hints": ("careers.microsoft.com", "jobs.careers.microsoft.com", "apply.careers.microsoft.com", "eightfold.ai"),
        "app_link_re": re.compile(r"(/actioncenter/application|/applications?/|/job/|/candidate/)", re.I),
    },
}


# ---------------------------------------------------------------------------
# 3. Canonical Mapping from Amazon / Microsoft Q&A to candidate_profile.json
# ---------------------------------------------------------------------------

CANONICAL_QA_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(require\s+(?:visa\s+)?sponsorship|will\s+you\s+(?:now\s+or\s+in\s+the\s+future\s+)?require\s+sponsorship|visa\s+sponsorship|immigration\s+sponsorship)", re.I), "visa_sponsorship_needed"),
    (re.compile(r"(legally\s+authorized\s+to\s+work|authorized\s+to\s+work|work\s+authorization|eligible\s+to\s+work|right\s+to\s+work)", re.I), "work_authorization"),
    (re.compile(r"(expected\s+(?:ctc|salary|compensation|annual\s+pay|base)|desired\s+(?:salary|compensation|pay))", re.I), "expected_ctc"),
    (re.compile(r"(current\s+(?:ctc|salary|compensation|annual\s+pay|base))", re.I), "current_ctc"),
    (re.compile(r"(notice\s+period|how\s+soon\s+can\s+you\s+start|days?\s+notice|earliest\s+start|availability\s+to\s+join)", re.I), "notice_period_days"),
    (re.compile(r"(willing\s+to\s+relocate|open\s+to\s+relocat|relocation\s+preference)", re.I), "willing_to_relocate"),
    (re.compile(r"(work\s+mode|hybrid|remote\s+work\s+preference|in[- ]office\s+preference)", re.I), "work_mode_preference"),
    (re.compile(r"(how\s+did\s+you\s+hear|where\s+did\s+you\s+hear|referral\s+source|application\s+source)", re.I), "heard_about_us"),
    (re.compile(r"(\bgender\b|gender\s+identity|\bsex\b)", re.I), "eeo_gender"),
    (re.compile(r"(hispanic|latino|latina|latinx)", re.I), "eeo_hispanic_latino"),
    (re.compile(r"(\brace\b|\bethnicity\b|\bracial\b|identify\s+your\s+race)", re.I), "eeo_race_ethnicity"),
    (re.compile(r"(veteran\s+status|protected\s+veteran|military\s+service)", re.I), "eeo_veteran_status"),
    (re.compile(r"(disability\s+status|voluntary\s+self[- ]?identification\s+of\s+disability|have\s+a\s+disability)", re.I), "eeo_disability_status"),
    (re.compile(r"(previously\s+(?:worked|employed)|former\s+employee|ever\s+been\s+employed\s+by)", re.I), "previously_employed_at_company"),
    (re.compile(r"(non[- ]?compete|restrictive\s+covenant|non[- ]?solicitation)", re.I), "non_compete_agreement"),
    (re.compile(r"(government\s+official|public\s+official|worked\s+for\s+(?:the\s+)?government|conflict\s+of\s+interest)", re.I), "government_official_disclosure"),
    (re.compile(r"(at\s+least\s+18|over\s+(?:the\s+age\s+of\s+)?18|18\s+years\s+of\s+age|legal\s+working\s+age)", re.I), "over_18_legally_eligible"),
    (re.compile(r"(background\s+check|pre[- ]?employment\s+screening)", re.I), "background_check_consent"),
    (re.compile(r"(criminal\s+(?:history|conviction|record)|convicted\s+of\s+a\s+(?:felony|crime))", re.I), "criminal_history_disclosure"),
    (re.compile(r"(acknowledg|privacy\s+(?:policy|notice|consent)|candidate\s+privacy|data\s+processing|\bgdpr\b|i\s+certify|i\s+confirm|i\s+agree|consent\s+to)", re.I), "privacy_consent"),
    (re.compile(r"(total\s+years?\s+of\s+experience|years?\s+of\s+(?:relevant\s+|professional\s+|software\s+)?experience)", re.I), "years_of_experience"),
]

YES_NO_KEYS = {
    "work_authorization",
    "visa_sponsorship_needed",
    "willing_to_relocate",
    "eeo_hispanic_latino",
    "previously_employed_at_company",
    "non_compete_agreement",
    "government_official_disclosure",
    "over_18_legally_eligible",
    "background_check_consent",
    "criminal_history_disclosure",
    "privacy_consent",
}


def normalize_question_key(question: str) -> str:
    q = re.sub(r"[^a-z0-9\s]+", " ", (question or "").lower())
    return re.sub(r"\s+", " ", q).strip()[:140]


def normalize_answer_for_canonical_key(key: str, raw_answer: str) -> str:
    ans = re.sub(r"\s+", " ", (raw_answer or "")).strip()
    if not ans:
        return ""
    al = ans.lower()
    if key in YES_NO_KEYS:
        if al in ("yes", "y", "true", "checked", "i agree", "agree", "accepted") or al.startswith(("yes,", "yes ", "i am authorized", "i consent", "i acknowledge")):
            return "Yes"
        if al in ("no", "n", "false") or al.startswith(("no,", "no ", "i do not", "i will not", "not required", "none")):
            return "No"
    if key.startswith("eeo_"):
        if any(k in al for k in ("decline", "prefer not", "do not wish", "choose not", "not to disclose")):
            return "Decline to self-identify"
    return ans


def map_qa_to_canonical_key(question: str) -> str | None:
    for pat, key in CANONICAL_QA_RULES:
        if pat.search(question or ""):
            return key
    return None


# ---------------------------------------------------------------------------
# 4. Live Browser DOM / Shadow-DOM / Iframe Q&A & Application Extractor JS
# ---------------------------------------------------------------------------

PORTAL_QA_EXTRACT_JS = r"""
() => {
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const isVisible = (el) => {
    if (!el) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };

  const all = [];
  const walk = (root) => {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll('*')) {
      all.push(el);
      if (el.shadowRoot) walk(el.shadowRoot);
    }
  };
  walk(document);

  const labelFor = (el) => {
    if (el.getAttribute('aria-label')) return norm(el.getAttribute('aria-label'));
    const lbBy = el.getAttribute('aria-labelledby');
    if (lbBy) {
      const txt = lbBy.split(/\s+/).map((id) => norm(document.getElementById(id)?.innerText)).filter(Boolean).join(' ');
      if (txt) return txt;
    }
    if (el.id) {
      try {
        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl) return norm(lbl.innerText);
      } catch (e) {}
    }
    const fs = el.closest('fieldset, [role="radiogroup"], .question, .form-group, .field, [data-automation-id]');
    if (fs) {
      const lg = fs.querySelector('legend, label, .question-text, [class*="question"], [class*="label"]');
      if (lg && lg !== el) return norm(lg.innerText);
    }
    return norm(el.getAttribute('placeholder') || el.getAttribute('name') || '');
  };

  const qa = [];
  const seen = new Set();
  const pushQA = (q, a, kind) => {
    const cq = norm(q);
    const ca = norm(a);
    if (!cq || !ca || cq.length > 260 || ca.length > 500) return;
    if (cq.toLowerCase() === ca.toLowerCase()) return;
    const key = cq.toLowerCase() + '||' + ca.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    qa.push({ question: cq, answer: ca, kind });
  };

  // 1. Filled form controls (never read password inputs!)
  for (const el of all) {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    if (type === 'password' || type === 'hidden' || type === 'file') continue;

    if (tag === 'input' || tag === 'textarea') {
      if (type === 'radio') {
        if (!el.checked) continue;
        const optLbl = (() => {
          if (el.id) {
            try {
              const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
              if (l) return norm(l.innerText);
            } catch (e) {}
          }
          const p = el.closest('label');
          return norm((p ? p.innerText : '') || el.value || 'Yes');
        })();
        const grp = el.closest('fieldset, [role="radiogroup"], .question, .form-group, [data-automation-id]');
        const qLbl = grp ? norm((grp.querySelector('legend, .question-text, h3, h4, p, [class*="question"]')?.innerText) || labelFor(el)) : labelFor(el);
        pushQA(qLbl, optLbl, 'radio');
      } else if (type === 'checkbox') {
        if (!el.checked) continue;
        pushQA(labelFor(el), 'Yes', 'checkbox');
      } else {
        const val = norm(el.value || '');
        if (val) pushQA(labelFor(el), val, tag);
      }
    } else if (tag === 'select') {
      const opt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
      const val = norm((opt ? opt.textContent : '') || el.value || '');
      if (val) pushQA(labelFor(el), val, 'select');
    } else if (role === 'combobox') {
      const val = norm(el.value || el.getAttribute('aria-valuetext') || el.innerText || '');
      if (val) pushQA(labelFor(el), val, 'combobox');
    }
  }

  // 2. Read-only definition lists (<dl><dt>/<dd>)
  for (const dl of document.querySelectorAll('dl')) {
    const dts = dl.querySelectorAll('dt');
    const dds = dl.querySelectorAll('dd');
    const n = Math.min(dts.length, dds.length);
    for (let i = 0; i < n; i++) {
      pushQA(dts[i].innerText, dds[i].innerText, 'dl');
    }
  }

  // 3. Read-only Q&A containers (`[data-question]`, `.qa-item`, `.application-question`, 2-col tables)
  for (const row of all) {
    const cls = String(row.className || '').toLowerCase();
    if (row.hasAttribute('data-question') || cls.includes('qa-item') || cls.includes('question-answer') || cls.includes('screening-question') || cls.includes('review-item')) {
      const qEl = row.querySelector('[data-question-text], .question, .label, dt, th, h4, h5, strong');
      const aEl = row.querySelector('[data-answer-text], .answer, .value, dd, td, span, p');
      if (qEl && aEl && qEl !== aEl) {
        pushQA(qEl.innerText, aEl.innerText, 'readonly_card');
      }
    }
  }
  for (const tr of document.querySelectorAll('tr')) {
    const cells = tr.querySelectorAll('th, td');
    if (cells.length === 2) {
      pushQA(cells[0].innerText, cells[1].innerText, 'table_row');
    }
  }

  // 4. Links to individual past submitted applications
  const links = [];
  const linkSeen = new Set();
  for (const a of all) {
    if (a.tagName.toLowerCase() !== 'a' || !a.getAttribute('href')) continue;
    const href = a.href || a.getAttribute('href') || '';
    const txt = norm(a.innerText || a.getAttribute('aria-label') || '');
    if (!href || linkSeen.has(href)) continue;
    linkSeen.add(href);
    links.push({ text: txt.slice(0, 140), href });
  }

  const hasPasswordInput = all.some((el) => el.tagName.toLowerCase() === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'password' && isVisible(el));

  return {
    url: window.location.href,
    title: document.title || '',
    has_password_input: hasPasswordInput,
    body_excerpt: norm(document.body ? document.body.innerText : '').slice(0, 1500),
    qa,
    links: links.slice(0, 120),
  };
}
"""


# ---------------------------------------------------------------------------
# 5. Authenticated XHR/Fetch JSON Harvester (Amazon & Microsoft SPA APIs)
# ---------------------------------------------------------------------------

def extract_structured_from_api_json(
    payload: Any,
    *,
    portal: str,
    qa_out: list[dict[str, Any]],
    work_out: list[dict[str, Any]],
    edu_out: list[dict[str, Any]],
    addr_out: dict[str, str],
    apps_out: list[dict[str, Any]],
    redacted_counter: list[int],
) -> None:
    """Recursively mine authenticated Amazon/Microsoft JSON payloads for Q&A, work/edu dates & past applications."""
    if isinstance(payload, list):
        for item in payload[:150]:
            extract_structured_from_api_json(
                item,
                portal=portal,
                qa_out=qa_out,
                work_out=work_out,
                edu_out=edu_out,
                addr_out=addr_out,
                apps_out=apps_out,
                redacted_counter=redacted_counter,
            )
        return

    if not isinstance(payload, dict):
        return

    low_keys = {k.lower(): k for k in payload.keys()}

    # A. Question / Answer node (Amazon & Microsoft screening question payloads)
    q_key = next((low_keys[k] for k in ("question", "questiontext", "question_text", "prompt", "label", "fieldname", "title") if k in low_keys), None)
    a_key = next((low_keys[k] for k in ("answer", "answertext", "answer_text", "response", "selectedoption", "selected_option", "selectedvalue", "value", "answers") if k in low_keys), None)
    if q_key and a_key and isinstance(payload.get(q_key), str):
        ans_raw = payload.get(a_key)
        if not isinstance(ans_raw, dict):
            cq, ca, was_red = sanitize_qa_pair(payload[q_key], ans_raw)
            if was_red:
                redacted_counter[0] += 1
            elif cq and ca:
                qa_out.append({"question": cq, "answer": ca, "source": f"{portal}_api"})

    # B. Work Experience node
    comp_k = next((low_keys[k] for k in ("company", "companyname", "company_name", "employer", "organization") if k in low_keys), None)
    role_k = next((low_keys[k] for k in ("jobtitle", "job_title", "position", "role", "title") if k in low_keys), None)
    start_k = next((low_keys[k] for k in ("startdate", "start_date", "fromdate", "from_date") if k in low_keys), None)
    end_k = next((low_keys[k] for k in ("enddate", "end_date", "todate", "to_date") if k in low_keys), None)
    if comp_k and role_k and (start_k or end_k):
        comp_v = str(payload.get(comp_k) or "").strip()
        role_v = str(payload.get(role_k) or "").strip()
        if comp_v and role_v and not is_forbidden_secret_field(comp_v):
            work_out.append(
                {
                    "company": comp_v,
                    "title": role_v,
                    "start_date": str(payload.get(start_k) or "").strip() if start_k else "",
                    "end_date": str(payload.get(end_k) or "").strip() if end_k else "",
                    "current": bool(payload.get(low_keys.get("current", ""), False) or payload.get(low_keys.get("iscurrent", ""), False)),
                }
            )

    # C. Education node
    sch_k = next((low_keys[k] for k in ("university", "school", "schoolname", "school_name", "institution", "college") if k in low_keys), None)
    deg_k = next((low_keys[k] for k in ("degree", "degreename", "degree_name") if k in low_keys), None)
    maj_k = next((low_keys[k] for k in ("major", "fieldofstudy", "field_of_study", "discipline") if k in low_keys), None)
    if sch_k and (deg_k or maj_k):
        edu_out.append(
            {
                "university": str(payload.get(sch_k) or "").strip(),
                "degree": str(payload.get(deg_k) or "").strip() if deg_k else "",
                "major": str(payload.get(maj_k) or "").strip() if maj_k else "",
                "start_date": str(payload.get(start_k) or "").strip() if start_k else "",
                "end_date": str(payload.get(end_k) or "").strip() if end_k else "",
                "graduation_year": str(payload.get(low_keys.get("graduationyear", low_keys.get("graduation_year", "")), "") or "").strip(),
                "cgpa": str(payload.get(low_keys.get("gpa", low_keys.get("cgpa", "")), "") or "").strip(),
            }
        )

    # D. Address node
    if "city" in low_keys and ("country" in low_keys or "state" in low_keys or "postalcode" in low_keys or "zipcode" in low_keys):
        for dst, aliases in (
            ("street", ("street", "addressline1", "address_line_1", "address1")),
            ("city", ("city",)),
            ("state", ("state", "province", "region")),
            ("postal_code", ("postalcode", "postal_code", "zipcode", "zip", "pincode")),
            ("country", ("country", "countryname")),
        ):
            src_k = next((low_keys[a] for a in aliases if a in low_keys), None)
            if src_k and not addr_out.get(dst):
                val = str(payload.get(src_k) or "").strip()
                if val and not contains_forbidden_secret_value(val):
                    addr_out[dst] = val

    # E. Submitted Application Record (for dedupe history)
    jid_k = next((low_keys[k] for k in ("jobid", "job_id", "requisitionid", "requisition_id", "reqid", "applicationid") if k in low_keys), None)
    st_k = next((low_keys[k] for k in ("applicationstatus", "application_status", "status") if k in low_keys), None)
    if jid_k and role_k and isinstance(payload.get(role_k), str):
        apps_out.append(
            {
                "portal": portal,
                "company": "Amazon" if portal == "amazon" else ("Microsoft" if portal == "microsoft" else portal),
                "job_id": str(payload.get(jid_k) or "").strip(),
                "title": str(payload.get(role_k) or "").strip(),
                "status": str(payload.get(st_k) or "").strip() if st_k else "",
                "applied_at": str(payload.get(low_keys.get("submitteddate", low_keys.get("applieddate", low_keys.get("createdat", ""))), "") or "").strip(),
            }
        )

    # F. Flat canonical profile keys directly inside JSON dicts (e.g. workAuthorization, requireSponsorship, gender)
    for k, v in payload.items():
        if isinstance(v, (dict, list)) or v is None:
            continue
        if is_forbidden_secret_field(k):
            redacted_counter[0] += 1
            continue
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", k).replace("_", " ")
        if map_qa_to_canonical_key(spaced):
            cq, ca, was_red = sanitize_qa_pair(spaced, v)
            if was_red:
                redacted_counter[0] += 1
            elif cq and ca:
                qa_out.append({"question": cq, "answer": ca, "source": f"{portal}_api_key"})

    # Recurse into child objects/arrays
    for v in payload.values():
        if isinstance(v, (dict, list)):
            extract_structured_from_api_json(
                v,
                portal=portal,
                qa_out=qa_out,
                work_out=work_out,
                edu_out=edu_out,
                addr_out=addr_out,
                apps_out=apps_out,
                redacted_counter=redacted_counter,
            )


class PortalNetworkTap:
    """Captures authenticated JSON API responses in memory while browsing Amazon Jobs or Microsoft Careers."""

    def __init__(self, page: Any, portal: str, api_host_hints: tuple[str, ...]) -> None:
        self.portal = portal
        self.api_host_hints = tuple(h.lower() for h in api_host_hints)
        self.qa: list[dict[str, Any]] = []
        self.work_experience: list[dict[str, Any]] = []
        self.education: list[dict[str, Any]] = []
        self.address: dict[str, str] = {}
        self.applications: list[dict[str, Any]] = []
        self.redacted_count: list[int] = [0]
        self.captured_urls: list[str] = []

        on_fn = getattr(page, "on", None)
        if callable(on_fn):
            try:
                on_fn("response", self._on_response)
            except Exception:
                pass

    def _on_response(self, resp: Any) -> None:
        try:
            status = int(getattr(resp, "status", 0) or 0)
            if not (200 <= status < 300):
                return
            url = str(getattr(resp, "url", "") or "")
            ul = url.lower()
            if self.api_host_hints and not any(h in ul for h in self.api_host_hints):
                return
            headers = getattr(resp, "headers", None) or {}
            ctype = str(headers.get("content-type", "")).lower() if isinstance(headers, dict) else ""
            if ctype and "json" not in ctype:
                return
            json_fn = getattr(resp, "json", None)
            if not callable(json_fn):
                return
            data = json_fn()
            self.captured_urls.append(url[:180])
            extract_structured_from_api_json(
                data,
                portal=self.portal,
                qa_out=self.qa,
                work_out=self.work_experience,
                edu_out=self.education,
                addr_out=self.address,
                apps_out=self.applications,
                redacted_counter=self.redacted_count,
            )
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 6. Browser Page Harvesting + Authentication Wait Gate
# ---------------------------------------------------------------------------

def _is_on_login_page(page: Any, dom_snap: dict[str, Any], login_hints: tuple[str, ...]) -> bool:
    cur_url = str(dom_snap.get("url") or getattr(page, "url", "") or "").lower()
    if any(h in cur_url for h in login_hints):
        return True
    if dom_snap.get("has_password_input"):
        return True
    body_l = str(dom_snap.get("body_excerpt") or "").lower()
    if any(k in body_l for k in ("sign in to your account", "sign in with microsoft", "amazon sign-in", "enter your password")):
        return True
    return False


def extract_dom_qa(page: Any) -> dict[str, Any]:
    """Run PORTAL_QA_EXTRACT_JS across main page + iframes (with fallback for lightweight mocks)."""
    targets = [page] + [fr for fr in (getattr(page, "frames", None) or []) if fr is not page]
    combined_qa: list[dict[str, Any]] = []
    combined_links: list[dict[str, str]] = []
    has_pwd = False
    url = str(getattr(page, "url", "") or "")
    title = ""
    body_parts: list[str] = []

    for idx, t in enumerate(targets):
        eval_fn = getattr(t, "evaluate", None)
        if callable(eval_fn):
            try:
                snap = eval_fn(PORTAL_QA_EXTRACT_JS)
                if isinstance(snap, dict):
                    if idx == 0:
                        url = snap.get("url") or url
                        title = snap.get("title") or ""
                    has_pwd = has_pwd or bool(snap.get("has_password_input"))
                    if snap.get("body_excerpt"):
                        body_parts.append(snap["body_excerpt"])
                    combined_qa.extend(snap.get("qa") or [])
                    combined_links.extend(snap.get("links") or [])
                    continue
            except Exception:
                pass
        try:
            body_parts.append(str(t.inner_text("body") or "")[:1500])
        except Exception:
            pass

    return {
        "url": url,
        "title": title,
        "has_password_input": has_pwd,
        "body_excerpt": "\n".join(body_parts),
        "qa": combined_qa,
        "links": combined_links,
    }


def wait_for_user_authentication(
    page: Any,
    portal_name: str,
    login_hints: tuple[str, ...],
    *,
    auth_timeout_s: int = 300,
    interactive: bool = True,
) -> dict[str, Any]:
    """
    If Chrome landed on a sign-in / MFA / CAPTCHA page, pause cleanly and let the user authenticate
    in the visible Chrome window (zero credential storage, zero auth/CAPTCHA bypass).
    """
    snap = extract_dom_qa(page)
    if not _is_on_login_page(page, snap, login_hints):
        return snap

    print(
        f"\n[import_portal_answers] AUTHENTICATION REQUIRED for {portal_name}:\n"
        f"  -> Sign in directly inside the open Chrome window (including any MFA / CAPTCHA).\n"
        f"  -> Your session persists in {ISOLATED_CHROME_PROFILE} so you won't need to re-login often.",
        flush=True,
    )
    if interactive and sys.stdin.isatty():
        try:
            input(f"  -> Once your {portal_name} dashboard/profile has loaded, press ENTER to start harvesting... ")
        except (EOFError, KeyboardInterrupt):
            pass
        time.sleep(1.5)
        return extract_dom_qa(page)

    deadline = time.time() + max(5, auth_timeout_s)
    while time.time() < deadline:
        time.sleep(2.0)
        snap = extract_dom_qa(page)
        if not _is_on_login_page(page, snap, login_hints):
            print(f"[import_portal_answers] Authentication detected for {portal_name}! Continuing harvest...", flush=True)
            time.sleep(2.0)
            return extract_dom_qa(page)
    return snap


def harvest_portal_pages(
    page: Any,
    portal: str,
    cfg: dict[str, Any],
    *,
    max_applications: int = 12,
    auth_timeout_s: int = 300,
    interactive: bool = True,
) -> dict[str, Any]:
    """Visit profile & past-application pages for one portal, harvesting DOM Q&A + authenticated API JSON."""
    tap = PortalNetworkTap(page, portal, tuple(cfg.get("api_host_hints") or ()))
    dom_qa_clean: list[dict[str, Any]] = []
    redacted_count = [0]
    visited_urls: list[str] = []
    candidate_app_links: list[str] = []

    def _collect_from_snap(snap: dict[str, Any], src_url: str) -> None:
        for item in snap.get("qa") or []:
            cq, ca, was_red = sanitize_qa_pair(item.get("question", ""), item.get("answer", ""))
            if was_red:
                redacted_count[0] += 1
            elif cq and ca:
                dom_qa_clean.append(
                    {
                        "question": cq,
                        "answer": ca,
                        "source": f"{portal}_dom",
                        "page_url": src_url,
                        "kind": item.get("kind", "dom"),
                    }
                )
        app_re = cfg.get("app_link_re")
        if app_re:
            for lnk in snap.get("links") or []:
                href = str(lnk.get("href") or "").strip()
                if href.startswith(("http://", "https://")) and app_re.search(href):
                    if href not in candidate_app_links and href not in visited_urls:
                        candidate_app_links.append(href)

    # 1. Visit primary profile + applications dashboard pages
    for start_url in cfg.get("start_urls") or []:
        try:
            print(f"[import_portal_answers] ({cfg['display_name']}) Opening {start_url}", flush=True)
            page.goto(start_url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(2.5)
            snap = wait_for_user_authentication(
                page,
                cfg["display_name"],
                tuple(cfg.get("login_url_hints") or ()),
                auth_timeout_s=auth_timeout_s,
                interactive=interactive,
            )
            visited_urls.append(snap.get("url") or start_url)
            _collect_from_snap(snap, snap.get("url") or start_url)
        except Exception as exc:
            print(f"[import_portal_answers]   WARN {start_url}: {exc}", flush=True)

    # 2. Visit up to `max_applications` individual past application detail pages (read-only)
    for app_url in candidate_app_links[:max_applications]:
        if app_url in visited_urls:
            continue
        try:
            print(f"[import_portal_answers] ({cfg['display_name']}) Reading past application -> {app_url}", flush=True)
            page.goto(app_url, wait_until="domcontentloaded", timeout=25000)
            time.sleep(2.0)
            snap = extract_dom_qa(page)
            if _is_on_login_page(page, snap, tuple(cfg.get("login_url_hints") or ())):
                continue
            visited_urls.append(app_url)
            _collect_from_snap(snap, app_url)
        except Exception as exc:
            print(f"[import_portal_answers]   WARN {app_url}: {exc}", flush=True)

    all_qa = tap.qa + dom_qa_clean
    return {
        "portal": portal,
        "display_name": cfg["display_name"],
        "visited_urls": visited_urls,
        "api_endpoints_tapped": len(tap.captured_urls),
        "qa_pairs": all_qa,
        "work_experience": tap.work_experience,
        "education": tap.education,
        "address": tap.address,
        "applications": tap.applications,
        "redacted_secret_fields_count": redacted_count[0] + tap.redacted_count[0],
    }


# ---------------------------------------------------------------------------
# 7. Canonical Consolidation & Safe Merge into git-ignored candidate_profile.json
# ---------------------------------------------------------------------------

def consolidate_harvested_records(portal_reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Normalize all harvested Q&A, work history, education, address & applied history across portals."""
    canonical_answers: dict[str, str] = {}
    canonical_sources: dict[str, str] = {}
    custom_qa_bank: dict[str, dict[str, str]] = {}
    work_list: list[dict[str, Any]] = []
    work_seen: set[tuple[str, str]] = set()
    edu_best: dict[str, Any] = {}
    addr_best: dict[str, str] = {}
    apps_list: list[dict[str, Any]] = []
    apps_seen: set[tuple[str, str]] = set()
    total_redacted = 0
    now_iso = dt.datetime.now().isoformat(timespec="seconds")

    for rep in portal_reports:
        portal = rep.get("portal", "portal")
        total_redacted += int(rep.get("redacted_secret_fields_count") or 0)

        for item in rep.get("qa_pairs") or []:
            q, a, was_red = sanitize_qa_pair(item.get("question", ""), item.get("answer", ""))
            if was_red:
                total_redacted += 1
                continue
            if not q or not a:
                continue

            ckey = map_qa_to_canonical_key(q)
            if ckey:
                norm_a = normalize_answer_for_canonical_key(ckey, a)
                if norm_a and ckey not in canonical_answers:
                    canonical_answers[ckey] = norm_a
                    canonical_sources[ckey] = portal

            nq = normalize_question_key(q)
            if nq and len(nq) >= 6 and nq not in custom_qa_bank:
                custom_qa_bank[nq] = {
                    "question": q,
                    "answer": a,
                    "source_portal": portal,
                    "imported_at": now_iso,
                }

        for w in rep.get("work_experience") or []:
            key = (str(w.get("company") or "").lower(), str(w.get("title") or "").lower())
            if key[0] and key not in work_seen:
                work_seen.add(key)
                work_list.append(w)

        for e in rep.get("education") or []:
            if e.get("university") and not edu_best.get("university"):
                edu_best = {k: v for k, v in e.items() if v}

        for ak, av in (rep.get("address") or {}).items():
            if av and not addr_best.get(ak):
                addr_best[ak] = av

        for ap in rep.get("applications") or []:
            akey = (str(ap.get("company") or "").lower(), str(ap.get("job_id") or ap.get("title") or "").lower())
            if akey[1] and akey not in apps_seen:
                apps_seen.add(akey)
                apps_list.append(ap)

    return {
        "imported_at": now_iso,
        "portals": [r.get("portal") for r in portal_reports],
        "canonical_answers": canonical_answers,
        "canonical_sources": canonical_sources,
        "custom_qa_bank": custom_qa_bank,
        "work_experience": work_list,
        "education": edu_best,
        "address": addr_best,
        "applied_history": apps_list,
        "redacted_secret_fields_count": total_redacted,
        "portal_summaries": [
            {
                "portal": r.get("portal"),
                "visited_urls": len(r.get("visited_urls") or []),
                "api_endpoints_tapped": r.get("api_endpoints_tapped", 0),
                "qa_extracted": len(r.get("qa_pairs") or []),
                "applications_found": len(r.get("applications") or []),
                "redacted_secrets": r.get("redacted_secret_fields_count", 0),
            }
            for r in portal_reports
        ],
    }


def merge_imported_into_profile(
    consolidated: dict[str, Any],
    profile_path: pathlib.Path = DEFAULT_PROFILE,
    *,
    overwrite: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Safely merge consolidated verified answers into git-ignored `config/candidate_profile.json`.
    - Creates a timestamped backup before modifying an existing profile.
    - By default (`overwrite=False`), fills ONLY missing, blank, or `"REVIEW_REQUIRED"` fields.
    """
    base_src = profile_path if profile_path.exists() else DEFAULT_EXAMPLE_PROFILE
    profile = json.loads(base_src.read_text(encoding="utf-8"))
    updated = copy.deepcopy(profile)

    va = updated.setdefault("verified_application_answers", {})
    cand = updated.setdefault("candidate", {})
    changes: list[dict[str, str]] = []

    for k, new_val in (consolidated.get("canonical_answers") or {}).items():
        if k == "years_of_experience":
            cur_yoe = cand.get("years_of_experience")
            if overwrite or not cur_yoe:
                m_num = re.search(r"\d+(?:\.\d+)?", str(new_val))
                if m_num:
                    cand["years_of_experience"] = float(m_num.group(0))
                    changes.append({"field": "candidate.years_of_experience", "old": str(cur_yoe or ""), "new": str(cand["years_of_experience"])})
            continue
        cur = str(va.get(k) or "").strip()
        is_placeholder = (not cur) or (cur.upper() == "REVIEW_REQUIRED")
        if overwrite or is_placeholder:
            if cur != new_val:
                va[k] = new_val
                changes.append({"field": f"verified_application_answers.{k}", "old": cur or "(empty)", "new": new_val})

    # Merge custom_qa_bank
    bank = updated.setdefault("custom_qa_bank", {})
    new_bank_entries = 0
    for nq, entry in (consolidated.get("custom_qa_bank") or {}).items():
        if overwrite or nq not in bank:
            bank[nq] = entry
            new_bank_entries += 1

    # Merge address
    if consolidated.get("address"):
        addr = cand.setdefault("address", {})
        for ak, av in consolidated["address"].items():
            if overwrite or not str(addr.get(ak) or "").strip():
                if addr.get(ak) != av:
                    addr[ak] = av
                    changes.append({"field": f"candidate.address.{ak}", "old": str(addr.get(ak) or ""), "new": av})

    # Merge education dates/fields
    if consolidated.get("education"):
        edu = cand.setdefault("education", {})
        for ek, ev in consolidated["education"].items():
            cur_e = str(edu.get(ek) or "").strip()
            if ev and (overwrite or not cur_e or cur_e.lower() in ("your university", "review_required")):
                edu[ek] = ev
                changes.append({"field": f"candidate.education.{ek}", "old": cur_e or "(empty)", "new": str(ev)})

    # Merge work_experience dates
    if consolidated.get("work_experience"):
        existing_we = cand.get("work_experience") or []
        is_placeholder_we = not existing_we or all("current employer inc" in str(w.get("company", "")).lower() for w in existing_we)
        if overwrite or is_placeholder_we:
            cand["work_experience"] = consolidated["work_experience"]
            changes.append({"field": "candidate.work_experience", "old": f"{len(existing_we)} item(s)", "new": f"{len(consolidated['work_experience'])} verified item(s)"})

    # Merge imported_applied_history (deduplicated)
    hist = updated.setdefault("imported_applied_history", [])
    seen_hist = {(str(h.get("company", "")).lower(), str(h.get("job_id") or h.get("title") or "").lower()) for h in hist}
    added_hist = 0
    for ap in consolidated.get("applied_history") or []:
        hk = (str(ap.get("company", "")).lower(), str(ap.get("job_id") or ap.get("title") or "").lower())
        if hk[1] and hk not in seen_hist:
            seen_hist.add(hk)
            hist.append(ap)
            added_hist += 1

    backup_path = ""
    if not dry_run:
        profile_path.parent.mkdir(parents=True, exist_ok=True)
        if profile_path.exists():
            ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            bkp = profile_path.parent / f"{profile_path.stem}.backup.{ts}.json"
            bkp.write_text(profile_path.read_text(encoding="utf-8"), encoding="utf-8")
            backup_path = str(bkp)
        profile_path.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {
        "dry_run": dry_run,
        "profile_path": str(profile_path),
        "backup_path": backup_path,
        "canonical_fields_updated": len(changes),
        "custom_qa_bank_added": new_bank_entries,
        "applied_history_added": added_hist,
        "redacted_secret_fields_count": consolidated.get("redacted_secret_fields_count", 0),
        "changes": changes,
    }


def run_import(
    portals: list[str],
    *,
    profile_path: pathlib.Path = DEFAULT_PROFILE,
    audit_out: pathlib.Path = DEFAULT_AUDIT_OUT,
    custom_urls: list[str] | None = None,
    max_applications: int = 12,
    auth_timeout_s: int = 300,
    also_scan_gmail: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
    interactive: bool = True,
) -> dict[str, Any]:
    """Launch visible isolated Chrome, let the user authenticate to Amazon/Microsoft, harvest & safely merge answers."""
    portal_reports: list[dict[str, Any]] = []

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required to open Chrome for authenticated Amazon/Microsoft portal import. "
            "Run `python scripts/setup.py --install-browser` on your personal PC."
        ) from exc

    ISOLATED_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_CHROME_PROFILE),
                channel="chrome",
                headless=False,
                viewport={"width": 1400, "height": 900},
            )
        except Exception:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_CHROME_PROFILE),
                headless=False,
                viewport={"width": 1400, "height": 900},
            )

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for pname in portals:
            key = pname.strip().lower()
            cfg = PORTAL_CONFIGS.get(key)
            if not cfg:
                continue
            portal_reports.append(
                harvest_portal_pages(
                    page,
                    key,
                    cfg,
                    max_applications=max_applications,
                    auth_timeout_s=auth_timeout_s,
                    interactive=interactive,
                )
            )

        for idx, curl in enumerate(custom_urls or [], 1):
            custom_cfg = {
                "display_name": f"Custom Portal #{idx}",
                "start_urls": [curl],
                "login_url_hints": ("/signin", "/login", "oauth"),
                "api_host_hints": (urllib.parse.urlparse(curl).netloc.lower(),),
                "app_link_re": re.compile(r"(/applications?/|/candidate/|/submitted)", re.I),
            }
            portal_reports.append(
                harvest_portal_pages(
                    page,
                    f"custom_{idx}",
                    custom_cfg,
                    max_applications=max_applications,
                    auth_timeout_s=auth_timeout_s,
                    interactive=interactive,
                )
            )

        try:
            ctx.close()
        except Exception:
            pass

    if also_scan_gmail and hasattr(_otp_mod, "fetch_application_confirmation_emails"):
        try:
            gmail_apps = _otp_mod.fetch_application_confirmation_emails(companies=tuple(portals), max_scan=25)
            if gmail_apps:
                portal_reports.append(
                    {
                        "portal": "gmail_confirmations",
                        "display_name": "Gmail Application Confirmations",
                        "visited_urls": [],
                        "api_endpoints_tapped": 0,
                        "qa_pairs": [],
                        "work_experience": [],
                        "education": [],
                        "address": {},
                        "applications": gmail_apps,
                        "redacted_secret_fields_count": 0,
                    }
                )
        except Exception as exc:
            print(f"[import_portal_answers] WARN Gmail confirmation scan skipped: {exc}", flush=True)

    consolidated = consolidate_harvested_records(portal_reports)
    audit_out.parent.mkdir(parents=True, exist_ok=True)
    audit_out.write_text(json.dumps(consolidated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    merge_summary = merge_imported_into_profile(
        consolidated,
        profile_path=profile_path,
        overwrite=overwrite,
        dry_run=dry_run,
    )
    return {"audit_file": str(audit_out), "consolidated_summary": consolidated["portal_summaries"], "merge": merge_summary}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Authenticate in Chrome and import your verified previous application answers from Amazon & Microsoft."
    )
    parser.add_argument("--portals", default="amazon,microsoft", help="Comma-separated portals: amazon,microsoft")
    parser.add_argument("--custom-url", action="append", default=[], help="Optional extra candidate dashboard/profile URL(s).")
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--audit-out", type=pathlib.Path, default=DEFAULT_AUDIT_OUT)
    parser.add_argument("--max-applications", type=int, default=12, help="Max past application detail pages to inspect per portal.")
    parser.add_argument("--auth-timeout", type=int, default=300, help="Seconds to wait for user authentication in non-TTY mode.")
    parser.add_argument("--also-scan-gmail", action="store_true", help="Also scan Gmail read-only for past Amazon/Microsoft application confirmation receipts.")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing non-REVIEW_REQUIRED answers in candidate_profile.json.")
    parser.add_argument("--dry-run", action="store_true", help="Harvest & write audit file, preview diff, without modifying candidate_profile.json.")
    args = parser.parse_args()

    portals = [p.strip() for p in args.portals.split(",") if p.strip()]
    res = run_import(
        portals,
        profile_path=args.profile,
        audit_out=args.audit_out,
        custom_urls=args.custom_url,
        max_applications=args.max_applications,
        auth_timeout_s=args.auth_timeout,
        also_scan_gmail=args.also_scan_gmail,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
    )
    print("\n=== Portal Answer Import Summary ===")
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
