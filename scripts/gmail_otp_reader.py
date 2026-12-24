#!/usr/bin/env python3
"""
Self-Contained Gmail Verification / Confirmation Code Reader (`scripts/gmail_otp_reader.py`).

Retrieves ATS email verification & security codes (Greenhouse 8-char alphanumeric security codes,
Workday / Lever / Ashby / iCIMS / SmartRecruiters / Oracle Cloud 4-8 digit OTPs) from the user's
own Gmail inbox using sanctioned, user-authorized backends (zero credentials in Git):

  Backend 1 (Zero-Config in Antigravity) — Official Antigravity `gmail` Plugin CLI (`gmail readonly read`):
      Automatically detected whenever `gmail` is on PATH (from `antigravity-plugins-official/plugin/gmail`).
      Uses OAuth2 managed by Antigravity — no App Password required!

  Backend 2 — Official Gmail IMAP over TLS (`imap.gmail.com:993`, Python stdlib `imaplib`):
      GMAIL_EMAIL="you@gmail.com"
      GMAIL_APP_PASSWORD="xxxx xxxx xxxx xxxx"   # Google Account App Password

  Backend 3 — Official Gmail REST API (Python stdlib `urllib.request`):
      GMAIL_OAUTH_ACCESS_TOKEN="ya29...."

Security & Privacy:
  - Read-only inbox lookup (never deletes, sends, or modifies emails; uses BODY.PEEK[]).
  - Filters strictly by timestamp (`since_epoch`) so stale verification codes are never reused.
  - Masks codes in logs/reports via `mask_code()` so raw OTPs are never written to trackers.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import email
import email.header
import email.utils
import html
import imaplib
import json
import os
import pathlib
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")

ATS_EMAIL_HINTS = (
    "greenhouse", "greenhouse-mail", "workday", "myworkday", "myworkdayjobs", "lever", "ashby", "smartrecruiters",
    "icims", "oraclecloud", "oracle", "jpmorgan", "jpmchase", "jpmc", "chase",
    "rippling", "workable", "bamboohr", "eightfold",
    "successfactors", "taleo", "jobvite", "recruitee", "amazon", "amazon.jobs",
    "microsoft", "careers.microsoft", "career", "recruit",
    "talent", "application", "security code", "verification code",
    "confirmation code", "confirm your email", "verify your email",
    "confirm your identity", "verify your identity", "identity verification",
    "verification pin", "one-time", "passcode", "otp", "pin",
)

# Common English/ATS words that must NEVER be misread as an alphanumeric security code
STOPWORDS_LOWER = {
    "security", "confirm", "verify", "account", "careers", "working", "applied",
    "applying", "message", "support", "noreply", "privacy", "company", "profile",
    "address", "browser", "website", "request", "details", "expires", "minutes",
    "seconds", "because", "through", "welcome", "subject", "please", "thanks",
    "submit", "resume", "portal", "review", "update", "status", "access",
    "number", "button", "copied", "github", "google", "mailto", "https", "http",
    "greenhouse", "workday", "application", "password", "candidate", "complete",
    "continue", "received", "position", "required", "question", "entering",
}

# Ordered from most specific labeled prompts to standalone codes inside verified ATS emails
LABELED_CODE_PATTERNS: list[re.Pattern[str]] = [
    # Greenhouse / Workday / Oracle Cloud / JPMorgan: "verification code is 482910" or "PIN: 482910"
    re.compile(
        r"(?:security\s+code|verification\s+(?:code|pin)|confirmation\s+code|identity\s+(?:verification\s+)?(?:code|pin)|"
        r"one[- ]time\s+(?:code|passcode|password|pin)|verify\s+code|login\s+code|email\s+code|passcode|otp|\bpin\b)"
        r"\s*(?:field[^:\n]{0,40})?(?:is|are|:|\-|\s)+[\s*`\"'<\[]*([A-Za-z0-9]{4,10})\b",
        re.I,
    ),
    # "Enter the code: 482913" or "Use code Ab3K9mP2 to verify" or "Enter this 6-digit PIN: 519204"
    re.compile(
        r"\b(?:enter|use|paste|copy|type)\s+(?:this\s+|the\s+|following\s+)?(?:8-character\s+|6-digit\s+|4-digit\s+)?"
        r"(?:security\s+|verification\s+|confirmation\s+|one[- ]time\s+)?(?:code|pin|passcode)\s*(?:below)?\s*(?:is|:|\-)?\s*[\s*`\"'<\[]*([A-Za-z0-9]{4,10})\b",
        re.I,
    ),
    # Code followed by "is your verification/security code/PIN"
    re.compile(
        r"\b([A-Za-z0-9]{4,10})\s+is\s+your\s+(?:security|verification|confirmation|identity|one[- ]time|login)\s+(?:code|passcode|pin)\b",
        re.I,
    ),
]

STANDALONE_NUMERIC_RE = re.compile(r"(?<!\d)(\d{6}|\d{4}|\d{8})(?!\d)")
STANDALONE_ALNUM_LINE_RE = re.compile(r"^\s*([A-Za-z0-9]{6,10})\s*$")


def load_local_env(root: pathlib.Path = ROOT) -> None:
    """Load git-ignored `.env` / `.env.local` key=value pairs into os.environ (without overwriting existing env vars)."""
    for fname in (".env.local", ".env"):
        p = root / fname
        if not p.is_file():
            continue
        try:
            for raw_line in p.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
        except Exception:
            continue


def mask_code(code: str) -> str:
    c = (code or "").strip()
    if len(c) <= 3:
        return "*" * len(c)
    return f"{c[:2]}{'*' * max(2, len(c) - 3)}{c[-1]}"


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    cleaned = re.sub(r"<(?:br|p|div|tr|li|h[1-6])\b[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = TAG_RE.sub(" ", html.unescape(cleaned))
    lines = [WS_RE.sub(" ", ln).strip() for ln in cleaned.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _decode_mime_header(value: str) -> str:
    if not value:
        return ""
    parts = email.header.decode_header(value)
    out: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(str(chunk))
    return "".join(out).strip()


def _is_plausible_code(token: str) -> bool:
    t = (token or "").strip()
    if not (4 <= len(t) <= 10):
        return False
    if t.lower() in STOPWORDS_LOWER:
        return False
    # Reject calendar years like 2024, 2025, 2026, 2027
    if t.isdigit() and 1990 <= int(t) <= 2035:
        return False
    # Pure alphabetic tokens are usually normal English words, not verification codes
    # (Greenhouse 8-char security codes almost always mix letters+digits, or are all-digits OTPs)
    if t.isalpha():
        # Only accept mixed-case non-dictionary-like 8-char tokens with at least 2 uppercase + 2 lowercase
        if len(t) == 8 and sum(c.isupper() for c in t) >= 2 and sum(c.islower() for c in t) >= 2:
            return True
        return False
    return any(c.isdigit() for c in t)


def is_ats_verification_email(subject: str, sender: str, body: str, company: str = "", ats_hint: str = "") -> bool:
    hay = f"{subject}\n{sender}\n{body[:1200]}".lower()
    if company and company.lower() in hay:
        if any(k in hay for k in ("code", "pin", "verify", "verification", "confirm", "otp", "passcode", "security", "identity")):
            return True
    if ats_hint and ats_hint.lower() in hay:
        if any(k in hay for k in ("code", "pin", "verify", "verification", "confirm", "otp", "passcode", "security", "identity")):
            return True
    has_code_intent = any(
        k in hay
        for k in (
            "security code", "verification code", "verification pin", "confirmation code",
            "verify your email", "confirm your email", "confirm your identity", "verify your identity",
            "identity verification", "one-time", "passcode", "otp", "6-digit pin",
        )
    )
    has_ats_context = any(h in hay for h in ATS_EMAIL_HINTS)
    return has_code_intent and has_ats_context


def extract_verification_code(
    subject: str,
    body: str,
    sender: str = "",
    *,
    company: str = "",
    ats_hint: str = "",
) -> str | None:
    """Extract a 4-10 char verification/security code from an ATS email subject/body."""
    clean_body = _strip_html(body)
    combined = f"{subject}\n{clean_body}"

    if not is_ats_verification_email(subject, sender, clean_body, company=company, ats_hint=ats_hint):
        return None

    # Pass 1: Explicit labeled code patterns (highest precision — handles Greenhouse 8-char & Workday 6-digit)
    for pat in LABELED_CODE_PATTERNS:
        for m in pat.finditer(combined):
            cand = m.group(1).strip()
            if _is_plausible_code(cand):
                return cand

    # Pass 2: Isolated line containing only the code (very common in HTML verification emails)
    for line in clean_body.splitlines():
        m = STANDALONE_ALNUM_LINE_RE.match(line)
        if m and _is_plausible_code(m.group(1)):
            return m.group(1)

    # Pass 3: Standalone 6-digit / 4-digit / 8-digit OTP in body
    for m in STANDALONE_NUMERIC_RE.finditer(combined):
        cand = m.group(1)
        if _is_plausible_code(cand):
            return cand

    return None


def _extract_email_body(msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)
    return "\n".join(plain_parts) if plain_parts else "\n".join(html_parts)


def fetch_latest_code_imap(
    gmail_email: str,
    app_password: str,
    *,
    company: str = "",
    ats_hint: str = "",
    since_epoch: float = 0.0,
    max_scan: int = 20,
    imap_host: str = "imap.gmail.com",
) -> dict[str, Any] | None:
    """Read-only Gmail IMAP scan of recent INBOX messages for a fresh ATS verification code."""
    conn = imaplib.IMAP4_SSL(imap_host, 993)
    try:
        conn.login(gmail_email, app_password.replace(" ", ""))
        conn.select("INBOX", readonly=True)
        typ, data = conn.search(None, "ALL")
        if typ != "OK" or not data or not data[0]:
            return None
        msg_ids = data[0].split()[-max_scan:]
        # Scan newest messages first
        for mid in reversed(msg_ids):
            ftyp, fdata = conn.fetch(mid, "(BODY.PEEK[])")
            if ftyp != "OK" or not fdata or not isinstance(fdata[0], tuple):
                continue
            msg = email.message_from_bytes(fdata[0][1])
            date_hdr = msg.get("Date") or ""
            msg_epoch = 0.0
            try:
                parsed_dt = email.utils.parsedate_to_datetime(date_hdr)
                if parsed_dt:
                    if parsed_dt.tzinfo is None:
                        parsed_dt = parsed_dt.replace(tzinfo=dt.timezone.utc)
                    msg_epoch = parsed_dt.timestamp()
            except Exception:
                pass

            if since_epoch > 0 and msg_epoch > 0 and msg_epoch < (since_epoch - 20.0):
                # Older than trigger time (with 20s clock-skew tolerance)
                continue

            subject = _decode_mime_header(msg.get("Subject") or "")
            sender = _decode_mime_header(msg.get("From") or "")
            body = _extract_email_body(msg)
            code = extract_verification_code(subject, body, sender, company=company, ats_hint=ats_hint)
            if code:
                return {
                    "ok": True,
                    "code": code,
                    "masked_code": mask_code(code),
                    "sender": sender,
                    "subject": subject,
                    "received_at": date_hdr,
                    "backend": "imap",
                }
        return None
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def fetch_latest_code_gmail_api(
    access_token: str,
    *,
    company: str = "",
    ats_hint: str = "",
    since_epoch: float = 0.0,
    max_scan: int = 12,
) -> dict[str, Any] | None:
    """Read-only Gmail REST API lookup using a user-provided OAuth2 Bearer access token."""
    q_parts = ["(verification OR security OR confirmation OR passcode OR otp OR greenhouse OR workday)"]
    if since_epoch > 0:
        q_parts.append(f"after:{max(0, int(since_epoch) - 60)}")
    params = urllib.parse.urlencode({"q": " ".join(q_parts), "maxResults": str(max_scan)})
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}

    req = urllib.request.Request(f"https://gmail.googleapis.com/gmail/v1/users/me/messages?{params}", headers=headers)
    with urllib.request.urlopen(req, timeout=12) as resp:
        listing = json.loads(resp.read().decode("utf-8", errors="replace"))

    for item in listing.get("messages") or []:
        mid = item.get("id")
        if not mid:
            continue
        mreq = urllib.request.Request(
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{urllib.parse.quote(mid)}?format=full",
            headers=headers,
        )
        with urllib.request.urlopen(mreq, timeout=12) as mresp:
            mdata = json.loads(mresp.read().decode("utf-8", errors="replace"))

        internal_ms = float(mdata.get("internalDate") or 0)
        if since_epoch > 0 and internal_ms > 0 and (internal_ms / 1000.0) < (since_epoch - 20.0):
            continue

        payload = mdata.get("payload") or {}
        hdrs = {h.get("name", "").lower(): h.get("value", "") for h in (payload.get("headers") or [])}
        subject = hdrs.get("subject", "")
        sender = hdrs.get("from", "")
        date_hdr = hdrs.get("date", "")

        body_chunks: list[str] = []
        stack = [payload]
        while stack:
            node = stack.pop()
            bdata = (node.get("body") or {}).get("data")
            if bdata:
                try:
                    padded = bdata + "=" * (-len(bdata) % 4)
                    body_chunks.append(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace"))
                except Exception:
                    pass
            for child in node.get("parts") or []:
                stack.append(child)
        body = "\n".join(body_chunks) or str(mdata.get("snippet") or "")

        code = extract_verification_code(subject, body, sender, company=company, ats_hint=ats_hint)
        if code:
            return {
                "ok": True,
                "code": code,
                "masked_code": mask_code(code),
                "sender": sender,
                "subject": subject,
                "received_at": date_hdr,
                "backend": "gmail_api",
            }
    return None


def parse_gmail_cli_read_output(raw_output: str) -> list[dict[str, Any]]:
    """
    Parse output from `gmail readonly read "<query>" --max N` (plain-text multi-message blocks
    or JSON array/object). Returns normalized list of {sender, subject, date, epoch, body}.
    """
    text = (raw_output or "").strip()
    if not text:
        return []

    # JSON output format (if caller or CLI emitted JSON)
    if text.startswith(("[", "{")):
        try:
            parsed = json.loads(text)
            rows = parsed if isinstance(parsed, list) else (parsed.get("messages") or [parsed])
            out: list[dict[str, Any]] = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                date_str = str(item.get("date") or item.get("Date") or "")
                epoch = 0.0
                if item.get("internalDate"):
                    try:
                        epoch = float(item["internalDate"]) / 1000.0
                    except Exception:
                        pass
                elif date_str:
                    try:
                        pdt = email.utils.parsedate_to_datetime(date_str)
                        if pdt:
                            epoch = (pdt if pdt.tzinfo else pdt.replace(tzinfo=dt.timezone.utc)).timestamp()
                    except Exception:
                        pass
                out.append(
                    {
                        "sender": str(item.get("from") or item.get("From") or ""),
                        "subject": str(item.get("subject") or item.get("Subject") or ""),
                        "date": date_str,
                        "epoch": epoch,
                        "body": str(item.get("body") or item.get("text") or item.get("snippet") or ""),
                    }
                )
            return out
        except Exception:
            pass

    # Standard plain-text output of `gmail readonly read`:
    # Messages separated by --- / === dividers or repeated `From:` / `Message ID:` headers
    blocks = re.split(r"(?m)^(?:={3,}|-{3,}|Message\s+ID:[^\n]*)\s*$", text)
    if len(blocks) == 1:
        blocks = re.split(r"(?m)(?=^From:\s)", text)

    messages: list[dict[str, Any]] = []
    for blk in blocks:
        blk = blk.strip()
        if not blk:
            continue
        sender = ""
        subject = ""
        date_str = ""
        body_lines: list[str] = []
        in_headers = True
        for ln in blk.splitlines():
            if in_headers:
                m_from = re.match(r"^From:\s*(.+)$", ln, re.I)
                m_subj = re.match(r"^Subject:\s*(.+)$", ln, re.I)
                m_date = re.match(r"^Date:\s*(.+)$", ln, re.I)
                if m_from:
                    sender = m_from.group(1).strip()
                    continue
                if m_subj:
                    subject = m_subj.group(1).strip()
                    continue
                if m_date:
                    date_str = m_date.group(1).strip()
                    continue
                if re.match(r"^(To|Cc|Bcc|ID|Thread|Labels|Message-ID):", ln, re.I):
                    continue
                if not ln.strip():
                    in_headers = False
                    continue
                in_headers = False
            body_lines.append(ln)

        epoch = 0.0
        if date_str:
            try:
                pdt = email.utils.parsedate_to_datetime(date_str)
                if pdt:
                    epoch = (pdt if pdt.tzinfo else pdt.replace(tzinfo=dt.timezone.utc)).timestamp()
            except Exception:
                pass

        body = "\n".join(body_lines).strip() or blk
        if sender or subject or body:
            messages.append({"sender": sender, "subject": subject, "date": date_str, "epoch": epoch, "body": body})
    return messages


def fetch_latest_code_gmail_cli(
    *,
    company: str = "",
    ats_hint: str = "",
    since_epoch: float = 0.0,
    max_scan: int = 8,
    cli_bin: str = "gmail",
) -> dict[str, Any] | None:
    """Read-only lookup via the official Antigravity Gmail plugin CLI (`gmail readonly read`)."""
    exe = shutil.which(cli_bin)
    if not exe:
        return None
    query = "(verification OR security OR confirmation OR passcode OR \"one-time\" OR otp OR greenhouse OR workday OR amazon OR microsoft) newer_than:1d"
    if company and len(company.strip()) >= 3:
        safe_comp = re.sub(r"[^A-Za-z0-9 ]+", "", company).strip()
        if safe_comp:
            query = f"({safe_comp} OR verification OR security OR confirmation OR passcode OR otp) newer_than:1d"

    res = subprocess.run(
        [exe, "readonly", "read", query, "--max", str(max_scan)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=25,
        check=False,
    )
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        raise RuntimeError(f"gmail CLI exited {res.returncode}: {err[:220]}")

    for msg in parse_gmail_cli_read_output(res.stdout):
        msg_epoch = float(msg.get("epoch") or 0.0)
        if since_epoch > 0 and msg_epoch > 0 and msg_epoch < (since_epoch - 20.0):
            continue
        code = extract_verification_code(
            msg["subject"],
            msg["body"],
            msg["sender"],
            company=company,
            ats_hint=ats_hint,
        )
        if code:
            return {
                "ok": True,
                "code": code,
                "masked_code": mask_code(code),
                "sender": msg["sender"],
                "subject": msg["subject"],
                "received_at": msg["date"],
                "backend": "gmail_plugin_cli",
            }
    return None


def get_gmail_config_status() -> dict[str, Any]:
    load_local_env()
    gmail_cli = shutil.which("gmail")
    gmail_email = os.environ.get("GMAIL_EMAIL", "").strip()
    app_pwd = os.environ.get("GMAIL_APP_PASSWORD", "").strip()
    oauth_tok = os.environ.get("GMAIL_OAUTH_ACCESS_TOKEN", "").strip()
    if gmail_cli:
        return {
            "configured": True,
            "backend": "gmail_plugin_cli",
            "cli_path": gmail_cli,
            "email": gmail_email or "(managed by Antigravity Gmail plugin OAuth)",
            "fallback_imap_configured": bool(gmail_email and app_pwd),
        }
    if gmail_email and app_pwd:
        return {"configured": True, "backend": "imap", "email": gmail_email}
    if oauth_tok:
        return {"configured": True, "backend": "gmail_api", "email": gmail_email or "(oauth)"}
    return {
        "configured": False,
        "backend": "none",
        "note": (
            "Install & sign in to the official Antigravity Gmail plugin (zero-config `gmail` CLI), OR set "
            "GMAIL_EMAIL and GMAIL_APP_PASSWORD (Google Account App Password) or GMAIL_OAUTH_ACCESS_TOKEN "
            "in your environment or git-ignored .env.local."
        ),
    }


def wait_for_verification_code(
    *,
    company: str = "",
    ats_hint: str = "",
    since_epoch: float | None = None,
    timeout_s: int = 90,
    poll_interval_s: float = 4.0,
) -> dict[str, Any]:
    """
    Poll the user's configured Gmail account until a fresh ATS verification/security code arrives.
    Order of backends:
      1. Official Antigravity `gmail` plugin CLI (`gmail readonly read`) if installed on PATH
      2. Official Gmail IMAP TLS (`GMAIL_EMAIL` + `GMAIL_APP_PASSWORD`)
      3. Official Gmail REST API (`GMAIL_OAUTH_ACCESS_TOKEN`)
    """
    load_local_env()
    cfg = get_gmail_config_status()
    if not cfg["configured"]:
        return {"ok": False, "code": "", "masked_code": "", "reason": cfg["note"], "backend": "none"}

    cutoff = since_epoch if since_epoch is not None else (time.time() - 300.0)
    deadline = time.time() + max(1, timeout_s)
    last_err = ""
    has_imap = bool(os.environ.get("GMAIL_EMAIL", "").strip() and os.environ.get("GMAIL_APP_PASSWORD", "").strip())
    has_api = bool(os.environ.get("GMAIL_OAUTH_ACCESS_TOKEN", "").strip())

    while True:
        # 1. Try official Antigravity Gmail plugin CLI first when available
        if cfg["backend"] == "gmail_plugin_cli":
            try:
                hit = fetch_latest_code_gmail_cli(company=company, ats_hint=ats_hint, since_epoch=cutoff)
                if hit:
                    return hit
            except Exception as exc:
                last_err = str(exc)

        # 2. Fallback / primary: Gmail IMAP TLS
        if has_imap:
            try:
                hit = fetch_latest_code_imap(
                    os.environ["GMAIL_EMAIL"].strip(),
                    os.environ["GMAIL_APP_PASSWORD"].strip(),
                    company=company,
                    ats_hint=ats_hint,
                    since_epoch=cutoff,
                )
                if hit:
                    return hit
            except Exception as exc:
                last_err = str(exc)

        # 3. Fallback / primary: Gmail REST API OAuth token
        if has_api:
            try:
                hit = fetch_latest_code_gmail_api(
                    os.environ["GMAIL_OAUTH_ACCESS_TOKEN"].strip(),
                    company=company,
                    ats_hint=ats_hint,
                    since_epoch=cutoff,
                )
                if hit:
                    return hit
            except Exception as exc:
                last_err = str(exc)

        if time.time() >= deadline:
            break
        time.sleep(max(0.2, poll_interval_s))

    return {
        "ok": False,
        "code": "",
        "masked_code": "",
        "reason": last_err or f"Timed out after {timeout_s}s waiting for a fresh verification code in Gmail.",
        "backend": cfg["backend"],
    }


APP_CONFIRMATION_SUBJECT_RE = re.compile(
    r"(thank\s+you\s+for\s+applying|application\s+(?:received|submitted|confirmation)|"
    r"we\s+received\s+your\s+application|your\s+application\s+(?:to|for|at))",
    re.I,
)
JOB_ID_IN_EMAIL_RE = re.compile(r"(?:job\s*id|requisition\s*id|req\s*#?|id)\s*[:#-]?\s*([A-Z0-9-]{4,18})", re.I)


def parse_application_confirmation_messages(
    messages: list[dict[str, Any]],
    companies: tuple[str, ...] = ("amazon", "microsoft"),
) -> list[dict[str, Any]]:
    """Extract normalized past-application records from Gmail confirmation emails."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    comp_lows = [c.strip().lower() for c in companies if c.strip()]

    for msg in messages:
        subj = str(msg.get("subject") or "")
        sender = str(msg.get("sender") or "")
        body = _strip_html(str(msg.get("body") or ""))
        hay = f"{subj}\n{sender}\n{body[:1500]}"
        hay_l = hay.lower()

        matched_comp = next((c for c in comp_lows if c in hay_l), "")
        if comp_lows and not matched_comp:
            continue
        if not (APP_CONFIRMATION_SUBJECT_RE.search(subj) or APP_CONFIRMATION_SUBJECT_RE.search(body[:800])):
            continue

        m_jid = JOB_ID_IN_EMAIL_RE.search(hay)
        job_id = m_jid.group(1).strip() if m_jid else ""
        # Infer role title from subject ("Thank you for applying for Software Engineer at ...")
        title = subj.strip()
        m_title = re.search(r"(?:applying\s+(?:for|to)|application\s+for)\s+(.+?)(?:\s+at\s+|\s*\(|\s*-\s*|$)", subj, re.I)
        if m_title and len(m_title.group(1).strip()) >= 4:
            title = m_title.group(1).strip()

        comp_label = matched_comp.title() if matched_comp else sender.split("<")[0].strip()[:40]
        dedupe_key = (comp_label.lower(), (job_id or title).lower())
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        out.append(
            {
                "portal": "gmail",
                "company": comp_label,
                "job_id": job_id,
                "title": title[:140],
                "status": "APPLIED_CONFIRMED_IN_GMAIL",
                "applied_at": str(msg.get("date") or ""),
            }
        )
    return out


def fetch_application_confirmation_emails(
    *,
    companies: tuple[str, ...] = ("amazon", "microsoft"),
    max_scan: int = 25,
) -> list[dict[str, Any]]:
    """Read-only Gmail scan for past application confirmation receipts (used for deduplication & audit)."""
    load_local_env()
    cfg = get_gmail_config_status()
    if not cfg["configured"]:
        return []

    messages: list[dict[str, Any]] = []
    if cfg["backend"] == "gmail_plugin_cli":
        exe = shutil.which("gmail")
        if exe:
            comp_q = " OR ".join(re.sub(r"[^A-Za-z0-9]+", "", c) for c in companies if c.strip()) or "careers"
            query = f"({comp_q}) (\"thank you for applying\" OR \"application received\" OR \"application submitted\")"
            res = subprocess.run(
                [exe, "readonly", "read", query, "--max", str(max_scan)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
            if res.returncode == 0:
                messages = parse_gmail_cli_read_output(res.stdout)
    elif os.environ.get("GMAIL_EMAIL") and os.environ.get("GMAIL_APP_PASSWORD"):
        conn = imaplib.IMAP4_SSL("imap.gmail.com", 993)
        try:
            conn.login(os.environ["GMAIL_EMAIL"].strip(), os.environ["GMAIL_APP_PASSWORD"].replace(" ", ""))
            conn.select("INBOX", readonly=True)
            typ, data = conn.search(None, "ALL")
            if typ == "OK" and data and data[0]:
                for mid in reversed(data[0].split()[-max_scan:]):
                    ftyp, fdata = conn.fetch(mid, "(BODY.PEEK[])")
                    if ftyp == "OK" and fdata and isinstance(fdata[0], tuple):
                        m = email.message_from_bytes(fdata[0][1])
                        messages.append(
                            {
                                "sender": _decode_mime_header(m.get("From") or ""),
                                "subject": _decode_mime_header(m.get("Subject") or ""),
                                "date": m.get("Date") or "",
                                "body": _extract_email_body(m),
                            }
                        )
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    return parse_application_confirmation_messages(messages, companies=companies)


def main() -> None:
    parser = argparse.ArgumentParser(description="Read a fresh ATS confirmation/security code from your Gmail inbox.")
    parser.add_argument("--company", default="", help="Optional company name hint (e.g. 'Databricks').")
    parser.add_argument("--ats", default="", help="Optional ATS hint (e.g. 'greenhouse', 'workday').")
    parser.add_argument("--lookback-seconds", type=int, default=300, help="Only match emails received within the last N seconds.")
    parser.add_argument("--timeout", type=int, default=30, help="Seconds to poll Gmail before giving up.")
    parser.add_argument("--check-config", action="store_true", help="Verify whether Gmail env vars are configured.")
    args = parser.parse_args()

    if args.check_config:
        print(json.dumps(get_gmail_config_status(), indent=2))
        return

    res = wait_for_verification_code(
        company=args.company,
        ats_hint=args.ats,
        since_epoch=time.time() - args.lookback_seconds,
        timeout_s=args.timeout,
    )
    # Redact raw code on stdout unless caller imports programmatically? Print full JSON for CLI piping.
    print(json.dumps(res, indent=2, ensure_ascii=False))
    raise SystemExit(0 if res.get("ok") else 1)


if __name__ == "__main__":
    main()
