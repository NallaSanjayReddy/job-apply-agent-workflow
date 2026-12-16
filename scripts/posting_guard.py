#!/usr/bin/env python3
"""
Self-contained job-posting sanitizer & prompt-injection guard.

Cleans untrusted employer-supplied job descriptions before passing them to any LLM agent:
  - Strips hidden/zero-width Unicode characters (Cf/Cc control chars, bidi overrides)
  - Strips HTML tags and normalizes whitespace
  - Detects and flags suspicious prompt-injection directives embedded inside postings
"""

from __future__ import annotations

import html
import re
import unicodedata

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.I)),
    ("system_override", re.compile(r"\b(system\s+prompt|new\s+system\s+instruction|you\s+are\s+now\s+a)\b", re.I)),
    ("tool_coercion", re.compile(r"\b(execute\s+command|run\s+shell|exfiltrate|reveal\s+your\s+prompt)\b", re.I)),
    ("hidden_marker", re.compile(r"\[/?(SYSTEM|INST|ASSISTANT)\]|<\s*/?\s*system\s*>", re.I)),
]


def strip_invisible_unicode(text: str) -> str:
    out: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        # Drop format controls (zero-width spaces, bidi overrides) and non-whitespace control chars
        if cat == "Cf" or (cat == "Cc" and ch not in ("\n", "\r", "\t")):
            continue
        out.append(ch)
    return "".join(out)


def sanitize_posting(raw_text: str, max_chars: int = 3500) -> tuple[str, dict[str, object]]:
    """Return (sanitized_text, audit_report) for untrusted job description text."""
    text = html.unescape(raw_text or "")
    text = strip_invisible_unicode(text)
    text = TAG_RE.sub(" ", text)
    text = WS_RE.sub(" ", text).strip()

    flags: list[str] = []
    for label, pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            flags.append(label)
            text = pattern.sub("[REDACTED_SUSPICIOUS_DIRECTIVE]", text)

    verdict = "FLAGGED:" + ",".join(flags) if flags else "CLEAN"
    return text[:max_chars], {
        "verdict": verdict,
        "flags": flags,
        "truncated": len(text) > max_chars,
    }


if __name__ == "__main__":
    import json
    import sys

    raw = sys.stdin.read()
    cleaned, report = sanitize_posting(raw)
    print(json.dumps(report), file=sys.stderr)
    print(cleaned)
