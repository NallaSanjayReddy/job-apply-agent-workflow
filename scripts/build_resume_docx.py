#!/usr/bin/env python3
"""
Self-Contained Zero-Dependency ATS Resume Builder (.docx + .txt).

Generates a clean, single-column, ATS-parseable Microsoft Word (.docx) resume and
matching plain-text (.txt) resume from a structured JSON file (`config/resume_data.json`),
and enforces career-portal role-description character limits (Workday caps Role Description
at 2,000 characters — default guard: 1,950 chars per role).

Zero third-party packages required (uses Python 3.11+ stdlib `zipfile` + OpenXML).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import zipfile
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "config" / "resume_data.json"
DEFAULT_EXAMPLE = ROOT / "config" / "resume_data.example.json"
DEFAULT_OUT_DOCX = ROOT / "resume" / "ATS_Resume.docx"
DEFAULT_OUT_TXT = ROOT / "resume" / "ATS_Resume.txt"


def xml_esc(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def p_xml(
    text: str,
    *,
    bold: bool = False,
    italic: bool = False,
    size: int = 18,
    space_after: int = 50,
    align: str = "left",
    border_bottom: bool = False,
    prefix_bold: str | None = None,
) -> str:
    ppr = [f'<w:spacing w:before="0" w:after="{space_after}" w:line="250" w:lineRule="auto"/>']
    if align != "left":
        ppr.append(f'<w:jc w:val="{align}"/>')
    if border_bottom:
        ppr.append('<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="2" w:color="0F172A"/></w:pBdr>')

    runs: list[str] = []
    if prefix_bold:
        runs.append(
            f'<w:r><w:rPr><w:b/><w:sz w:val="{size}"/><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/></w:rPr>'
            f'<w:t xml:space="preserve">{xml_esc(prefix_bold)}</w:t></w:r>'
        )
    b_tag = "<w:b/>" if bold else ""
    i_tag = "<w:i/>" if italic else ""
    runs.append(
        f'<w:r><w:rPr>{b_tag}{i_tag}<w:sz w:val="{size}"/><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/></w:rPr>'
        f'<w:t xml:space="preserve">{xml_esc(text)}</w:t></w:r>'
    )
    return f'<w:p><w:pPr>{"".join(ppr)}</w:pPr>{"".join(runs)}</w:p>'


def validate_role_lengths(data: dict[str, Any], max_role_chars: int = 1950) -> list[dict[str, Any]]:
    """Verify every experience role description fits comfortably under Workday's 2,000-character limit."""
    checks: list[dict[str, Any]] = []
    for exp in data.get("experience") or []:
        bullets = exp.get("bullets") or []
        block = "\n".join(f"• {b}" for b in bullets)
        length = len(block)
        comp = str(exp.get("company") or "Unknown")
        checks.append({"company": comp, "role": exp.get("role", ""), "chars": length, "limit": max_role_chars})
        if max_role_chars > 0 and length > max_role_chars:
            raise ValueError(
                f"Role description for '{comp}' is {length} chars, exceeding limit {max_role_chars} "
                "(Workday truncates at 2,000 chars). Tighten bullets or pass --max-role-chars."
            )
    return checks


def render_plain_text(data: dict[str, Any]) -> str:
    lines: list[str] = [
        str(data.get("name") or ""),
        str(data.get("contact") or ""),
        "",
        "PROFESSIONAL SUMMARY",
        str(data.get("summary") or ""),
        "",
        "TECHNICAL SKILLS",
    ]
    for sk in data.get("skills") or []:
        lines.append(f"• {sk.get('category', '')}: {sk.get('items', '')}")

    lines.extend(["", "PROFESSIONAL EXPERIENCE"])
    for exp in data.get("experience") or []:
        lines.append(
            f"{exp.get('role', '')} — {exp.get('company', '')} | {exp.get('location', '')} | {exp.get('dates', '')}"
        )
        for b in exp.get("bullets") or []:
            lines.append(f"• {b}")
        lines.append("")

    if data.get("projects"):
        lines.append("KEY ENGINEERING & AI PROJECTS")
        for prj in data.get("projects") or []:
            lines.append(str(prj.get("title") or ""))
            if prj.get("stack"):
                lines.append(f"Tech Stack: {prj['stack']}")
            for b in prj.get("bullets") or []:
                lines.append(f"• {b}")
            lines.append("")

    lines.append("EDUCATION & CERTIFICATIONS")
    if data.get("education"):
        lines.append(str(data["education"]))
    if data.get("certifications"):
        lines.append(str(data["certifications"]))

    return "\n".join(lines).strip() + "\n"


def build_resume_docx(
    data: dict[str, Any],
    out_docx: pathlib.Path,
    *,
    out_txt: pathlib.Path | None = None,
    max_role_chars: int = 1950,
) -> dict[str, Any]:
    checks = validate_role_lengths(data, max_role_chars=max_role_chars)

    parts: list[str] = [
        p_xml(str(data.get("name") or ""), bold=True, size=30, space_after=35, align="center"),
        p_xml(str(data.get("contact") or ""), size=16, space_after=110, align="center"),
        p_xml("PROFESSIONAL SUMMARY", bold=True, size=20, space_after=55, border_bottom=True),
        p_xml(str(data.get("summary") or ""), size=18, space_after=90),
        p_xml("TECHNICAL SKILLS", bold=True, size=20, space_after=55, border_bottom=True),
    ]
    for sk in data.get("skills") or []:
        parts.append(
            p_xml(str(sk.get("items") or ""), size=18, space_after=40, prefix_bold=f"• {sk.get('category', '')}: ")
        )

    parts.append(p_xml("PROFESSIONAL EXPERIENCE", bold=True, size=20, space_after=55, border_bottom=True))
    for exp in data.get("experience") or []:
        header = f"{exp.get('role', '')} — {exp.get('company', '')} | {exp.get('location', '')} | {exp.get('dates', '')}"
        parts.append(p_xml(header, bold=True, size=19, space_after=35))
        for b in exp.get("bullets") or []:
            parts.append(p_xml(f"• {b}", size=18, space_after=40))

    if data.get("projects"):
        parts.append(p_xml("KEY ENGINEERING & AI PROJECTS", bold=True, size=20, space_after=55, border_bottom=True))
        for prj in data.get("projects") or []:
            parts.append(p_xml(str(prj.get("title") or ""), bold=True, size=19, space_after=20))
            if prj.get("stack"):
                parts.append(p_xml(f"Tech Stack: {prj['stack']}", italic=True, size=17, space_after=35))
            for b in prj.get("bullets") or []:
                parts.append(p_xml(f"• {b}", size=18, space_after=40))

    parts.append(p_xml("EDUCATION & CERTIFICATIONS", bold=True, size=20, space_after=55, border_bottom=True))
    if data.get("education"):
        parts.append(p_xml(str(data["education"]), bold=True, size=18, space_after=35))
    if data.get("certifications"):
        parts.append(p_xml(str(data["certifications"]), size=18, space_after=35))

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + "".join(parts)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="620" w:right="680" w:bottom="620" w:left="680"/></w:sectPr>'
        "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )

    out_docx.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_docx, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", doc_xml)

    txt_written = ""
    if out_txt is not None:
        out_txt.parent.mkdir(parents=True, exist_ok=True)
        out_txt.write_text(render_plain_text(data), encoding="utf-8")
        txt_written = str(out_txt)

    return {
        "docx_path": str(out_docx),
        "docx_bytes": out_docx.stat().st_size,
        "txt_path": txt_written,
        "role_char_checks": checks,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build an ATS-friendly .docx & .txt resume with Workday 2,000-char role checks.")
    parser.add_argument("--input", type=pathlib.Path, default=DEFAULT_INPUT, help="Structured resume JSON path.")
    parser.add_argument("--out-docx", type=pathlib.Path, default=DEFAULT_OUT_DOCX)
    parser.add_argument("--out-txt", type=pathlib.Path, default=DEFAULT_OUT_TXT)
    parser.add_argument("--max-role-chars", type=int, default=1950, help="Max chars per Work Experience description (Workday cap: 2000).")
    args = parser.parse_args()

    src = args.input if args.input.exists() else DEFAULT_EXAMPLE
    data = json.loads(src.read_text(encoding="utf-8"))
    summary = build_resume_docx(data, args.out_docx, out_txt=args.out_txt, max_role_chars=args.max_role_chars)
    for chk in summary["role_char_checks"]:
        print(f"[resume-builder] ROLE CHARS [{chk['company']}]: {chk['chars']} / {chk['limit']}")
    print(f"[resume-builder] Built DOCX -> {summary['docx_path']} ({summary['docx_bytes']} bytes)")
    if summary["txt_path"]:
        print(f"[resume-builder] Built TXT  -> {summary['txt_path']}")


if __name__ == "__main__":
    main()
