#!/usr/bin/env python3
"""
HTML / JavaScript / React Validation-Driven Script Generator (`scripts/generate_validated_script.py`).

Inspects a live DevTools validation snapshot (HTML5 constraints, JS frameworks, React Fiber
component names & props, Shadow DOM flags, and EVERY DOM component — dropboxes, checkboxes,
switches, radio groups, text/number/date/contenteditable boxes, sliders, multi-selects, file uploads)
and generates a clean, PII-free, guardrail-audited, runnable Playwright/CDP script INSIDE
`scripts/custom/<slug>.py`.

Usage:
  python scripts/generate_validated_script.py --from-live-tab --name oracle_apply
  python scripts/generate_validated_script.py --snapshot data/matched/dom_snapshots/live_state.json --name workday_cisco
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import pathlib
import pprint
import re
import sys
import urllib.parse
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
CUSTOM_DIR = SCRIPTS / "custom"


def _load(name: str, file_name: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS / file_name))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_af = _load("gvs_af_mod", "ats_autofill.py")
_ct = _load("gvs_ct_mod", "run_custom_task.py")
_dt = _load("gvs_dt_mod", "devtools_inspector.py")

CORE_LABEL_TO_PROFILE_PATH: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\s*first\s*name\b|given[- ]name", re.I), "candidate.first_name"),
    (re.compile(r"^\s*last\s*name\b|^\s*surname\b|family[- ]name", re.I), "candidate.last_name"),
    (re.compile(r"\b(?:full\s+)?legal\s*name\b|\bsignature\b", re.I), "candidate.legal_name"),
    (re.compile(r"^\s*(?:full\s*)?name\s*\*?\s*$", re.I), "candidate.full_name"),
    (re.compile(r"\bemail\b", re.I), "candidate.email"),
    (re.compile(r"\bphone\b|\bmobile\b", re.I), "candidate.phone"),
    (re.compile(r"\blinkedin\b", re.I), "candidate.linkedin_url"),
    (re.compile(r"\bgithub\b", re.I), "candidate.github_url"),
    (re.compile(r"\b(?:portfolio|personal\s+website|other\s+website)\b", re.I), "candidate.leetcode_url"),
    (re.compile(r"^\s*current\s+(?:company|employer|organization)\b", re.I), "candidate.current_company"),
    (re.compile(r"^\s*(?:current\s+)?(?:job\s+)?title\b", re.I), "candidate.current_title"),
    (re.compile(r"^\s*(?:current\s+)?location\b|\blocation\s*\(\s*city\s*\)|^\s*city\b", re.I), "candidate.location"),
]


def _infer_profile_key(field: dict[str, Any], profile: dict[str, Any]) -> tuple[str, str]:
    """
    Map a validated DOM field to a PII-free `config/candidate_profile.json` lookup path
    (returns `(profile_path, resolution_note)` — NEVER returns hardcoded PII or passwords!).
    """
    wk = str(field.get("widget_kind") or field.get("type") or "text_box").lower()
    if wk == "password" or field.get("type") == "password":
        return "__ENV_LOGIN__", "Handled securely via live_chrome_login / job_userid & job_password env vars"
    if field.get("is_otp_field"):
        return "__GMAIL_OTP__", "Handled at runtime via scripts/gmail_otp_reader.py"
    if wk == "file_upload" or field.get("type") == "file":
        return "candidate.resume_docx_path", "Resume file upload"

    joined = " ".join(
        str(field.get(k) or "") for k in ("label", "name", "id", "autocomplete", "placeholder", "data_automation_id")
    ).strip()
    if _af._is_never_auto_fill(joined):
        return "__BLOCKED_SECRET__", "Blocked by strict secret / government-ID guardrail"

    for pat, ppath in CORE_LABEL_TO_PROFILE_PATH:
        if pat.search(joined):
            return ppath, "core_identity"

    resolved = _af.resolve_verified_screening_answer(joined, profile)
    if resolved:
        key, _val = resolved
        if key in ("legal_name", "preferred_name", "location"):
            return f"candidate.{key}", "candidate_profile"
        if key.startswith(("education.", "address.", "work_experience.")):
            return f"candidate.{key}", "candidate_nested"
        if key.startswith("custom_qa:"):
            return f"custom_qa_bank.{key.split(':', 1)[1]}", "custom_qa_bank"
        if key in ("phone_device_type", "country_phone_code"):
            return f"literal:{_val}", "default_contact_format"
        return f"verified_application_answers.{key}", "verified_screening"

    return "__REVIEW_REQUIRED__", "Unmapped field — agent/user to supply verified answer"


def build_validated_field_plan(
    state: dict[str, Any],
    profile: dict[str, Any],
    *,
    explicit_plan: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build a deduplicated, selector-validated plan covering EVERY detected DOM component on the page."""
    if explicit_plan:
        return [dict(item) for item in explicit_plan]

    plan: list[dict[str, Any]] = []
    seen_radios: set[str] = set()
    for f in state.get("fields") or []:
        if f.get("disabled"):
            continue
        wk = str(f.get("widget_kind") or f.get("type") or "text_box")
        if wk == "radio_group":
            rkey = str(f.get("name") or f.get("label") or f.get("ag_idx"))
            if rkey in seen_radios:
                continue
            seen_radios.add(rkey)
        pkey, note = _infer_profile_key(f, profile)
        if pkey in ("__ENV_LOGIN__", "__GMAIL_OTP__", "__BLOCKED_SECRET__"):
            continue
        plan.append(
            {
                "ag_idx": f.get("ag_idx"),
                "frame_index": int(f.get("frame_index") or 0),
                "stable_selector": str(f.get("stable_selector") or f"[data-ag-idx='{f.get('ag_idx')}']"),
                "widget_kind": wk,
                "label": str(f.get("label") or f.get("name") or f.get("id") or wk)[:140],
                "required": bool(f.get("required")),
                "in_shadow_dom": bool(f.get("in_shadow_dom")),
                "react_components": list(f.get("react_components") or [])[:4],
                "constraints": dict(f.get("constraints") or {}),
                "options_sample": list(f.get("options") or [])[:12],
                "profile_key": pkey,
                "mapping_note": note,
            }
        )
    return plan


def render_validated_script_source(
    *,
    slug: str,
    target_url: str,
    company: str,
    state: dict[str, Any],
    field_plan: list[dict[str, Any]],
    auto_submit: bool = True,
    max_runtime_s: int = 300,
) -> str:
    """Render a standalone, PII-free, audit-passing Python script grounded in the validated HTML/JS/React snapshot."""
    frameworks = sorted(set(state.get("frameworks") or []))
    widget_summary = dict(state.get("widget_summary") or {})
    needs_login = bool(state.get("login_wall_detected"))
    needs_resume_afr = bool(state.get("autofill_resume_buttons"))
    needs_otp = bool(state.get("otp_prompt_detected") or state.get("email_gate_detected"))
    has_next = bool(state.get("next_step_buttons"))
    gen_ts = dt.datetime.now().isoformat(timespec="seconds")

    plan_py = pprint.pformat(field_plan, indent=4, width=120, sort_dicts=False)
    meta_py = pprint.pformat(
        {
            "generated_at": gen_ts,
            "validated_url": target_url,
            "company": company,
            "frameworks": frameworks,
            "widget_summary": widget_summary,
            "wizard_progress": state.get("wizard_progress", ""),
            "login_wall_detected": needs_login,
            "email_gate_detected": bool(state.get("email_gate_detected")),
            "autofill_resume_available": needs_resume_afr,
            "multi_page_next_detected": has_next,
        },
        indent=4,
        width=120,
        sort_dicts=False,
    )

    return f'''#!/usr/bin/env python3
"""
Validation-Generated Page Apply Script: `{slug}`
Generated from live Chrome DevTools HTML / JavaScript / React Fiber / Shadow DOM validation.

  - Target URL       : {target_url}
  - Company          : {company or "(auto)"}
  - Detected Stack   : {", ".join(frameworks) or "standard_html"}
  - DOM Components   : {json.dumps(widget_summary, ensure_ascii=False)}
  - PII Hygiene      : ZERO hardcoded PII or secrets (reads git-ignored config/candidate_profile.json
                       & runtime env vars job_userid/job_password).
  - Execution Budget : Hard-capped at {max_runtime_s}s (default 5 minutes).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
SCRIPTS = ROOT / "scripts"
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_OUT = ROOT / "data" / "custom" / "{slug}_run_report.json"


def _load(name: str, file_name: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS / file_name))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_af = _load("vs_af", "ats_autofill.py")
_dt = _load("vs_dt", "devtools_inspector.py")
_wd = _load("vs_wd", "dom_widget_driver.py")
_live = _load("vs_live", "live_devtools_agent.py")

VALIDATED_PAGE_META: dict[str, Any] = {meta_py}

VALIDATED_FIELD_PLAN: list[dict[str, Any]] = {plan_py}


def resolve_plan_value(profile_key: str, profile: dict[str, Any]) -> str | None:
    """Resolve a PII-free profile key (e.g. 'candidate.legal_name', 'verified_application_answers.eeo_gender') at runtime."""
    if not profile_key or profile_key.startswith("__"):
        return None
    if profile_key.startswith("literal:"):
        return profile_key.split(":", 1)[1].strip() or None
    cur: Any = profile
    for part in profile_key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and cur and isinstance(cur[0], dict) and part in cur[0]:
            cur = cur[0][part]
        else:
            cur = None
            break
    if cur is None:
        return None
    val = ("Yes" if cur else "No") if isinstance(cur, bool) else str(cur).strip()
    if not val or val.upper() == "REVIEW_REQUIRED":
        return None
    return val


def execute_validated_plan_on_page(
    page: Any,
    profile: dict[str, Any],
    *,
    company: str = {company!r},
    auto_submit: bool = {auto_submit!r},
    max_runtime_s: int = {max_runtime_s},
) -> dict[str, Any]:
    """Drive every validated DOM component on `page`, verify HTML/JS/React read-back, advance pages, handle OTP & submit."""
    t0 = time.monotonic()
    deadline = t0 + max(10, int(max_runtime_s))
    cand = profile.get("candidate") or {{}}
    step_results: list[dict[str, Any]] = []

    # 1. Pre-check Login Wall (`job_userid`/`job_password` env vars) & Autofill with Resume
    st = _dt.inspect_page_state(page)
    if st.get("captcha_detected"):
        return {{"ok": False, "status": "CAPTCHA_PAUSED", "steps": step_results}}
    if st.get("login_wall_detected"):
        login_res = _af.attempt_portal_login(page, create_account_if_needed=True)
        step_results.append({{"phase": "login", "ok": login_res["signed_in"], "detail": login_res["reason"]}})
        if not login_res["signed_in"]:
            return {{"ok": False, "status": "LOGIN_REQUIRED", "steps": step_results}}
        st = _dt.inspect_page_state(page)

    if st.get("autofill_resume_buttons"):
        afr = _af.trigger_autofill_with_resume(page, cand, state=st)
        step_results.append({{"phase": "autofill_resume", **afr}})
        st = _dt.inspect_page_state(page)

    # 2. Execute every validated DOM widget entry using universal `dom_widget_driver.interact_widget`
    targets = _af._iter_targets(page)
    for item in VALIDATED_FIELD_PLAN:
        if time.monotonic() >= deadline:
            return {{"ok": False, "status": "TIMED_OUT", "steps": step_results}}
        val = resolve_plan_value(str(item.get("profile_key") or ""), profile)
        if not val:
            step_results.append({{"label": item.get("label"), "widget_kind": item.get("widget_kind"), "skipped": True, "reason": item.get("profile_key")}})
            continue
        f_idx = int(item.get("frame_index") or 0)
        target = targets[f_idx] if 0 <= f_idx < len(targets) else page
        sel = str(item.get("stable_selector") or "")
        loc = target.locator(sel).first if sel else None
        if loc is None or loc.count() <= 0:
            ag_idx = item.get("ag_idx")
            if ag_idx is not None:
                loc = target.locator(f"[data-ag-idx='{{ag_idx}}']").first
        if loc is None or loc.count() <= 0:
            step_results.append({{"label": item.get("label"), "selector": sel, "ok": False, "error": "selector_not_found"}})
            continue
        res = _wd.interact_widget(
            target,
            loc,
            str(item.get("widget_kind") or "text_box"),
            val,
            scorer=_af._option_match_score,
        )
        step_results.append({{"label": item.get("label"), "selector": sel, **res}})

    # 3. Post-fill HTML / JS / React validation & remaining multi-page wizard + Gmail OTP + Submit
    post_st = _dt.inspect_page_state(page)
    _, full_rec = _af.process_application_tab(
        page,
        None,
        str(getattr(page, "url", "") or VALIDATED_PAGE_META["validated_url"]),
        str(getattr(page, "url", "") or VALIDATED_PAGE_META["validated_url"]),
        profile,
        company=company or str(VALIDATED_PAGE_META.get("company") or ""),
        auto_submit=auto_submit,
        use_gmail_otp={needs_otp or True!r},
        skip_goto=True,
        deadline=deadline,
    )
    return {{
        "ok": full_rec.get("status") == "SUBMITTED_CONFIRMED",
        "status": full_rec.get("status"),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "validated_widgets_run": len(step_results),
        "unanswered_after_plan": len(post_st.get("unanswered_required") or []),
        "widget_steps": step_results,
        "tab_result": full_rec,
    }}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run validation-generated page apply script `{slug}`.")
    parser.add_argument("--url", default={target_url!r})
    parser.add_argument("--cdp-port", type=int, default=9222, help="Attach to live CDP Chrome on this port if running.")
    parser.add_argument("--tab-index", type=int, default=-1)
    parser.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    parser.add_argument("--no-submit", action="store_true")
    parser.add_argument("--max-runtime", type=int, default={max_runtime_s})
    parser.add_argument("--output", type=pathlib.Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    profile = _af.load_profile(args.profile)

    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        if args.url and args.url.strip() and str(getattr(page, "url", "")).strip() in ("", "about:blank"):
            page.goto(args.url.strip(), wait_until="domcontentloaded", timeout=25000)
            time.sleep(2.0)
        return execute_validated_plan_on_page(
            page,
            profile,
            auto_submit=not args.no_submit,
            max_runtime_s=args.max_runtime,
        )

    out = _live._with_cdp_page(args.cdp_port, args.tab_index, "", _op, auto_launch=True, launch_url=args.url)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    raise SystemExit(0 if out.get("ok") else 1)


if __name__ == "__main__":
    main()
'''


def generate_validated_script(
    state: dict[str, Any],
    *,
    name: str = "",
    company: str = "",
    profile_path: pathlib.Path | None = None,
    explicit_plan: list[dict[str, Any]] | None = None,
    auto_submit: bool = True,
    max_runtime_s: int = 300,
    custom_dir: pathlib.Path = CUSTOM_DIR,
    repo_root: pathlib.Path = ROOT,
) -> dict[str, Any]:
    """
    Generate, syntax-check, guardrail-audit, and register a page-specific script in `scripts/custom/<slug>.py`
    derived directly from a live HTML / JS / React DevTools validation snapshot.
    """
    target_url = str(state.get("url") or "").strip()
    inferred_co = company.strip() or _af._infer_company_hint(target_url)
    if not name.strip():
        host_part = re.sub(r"[^a-z0-9]+", "_", (urllib.parse.urlparse(target_url).netloc or "portal").lower()).strip("_")[:24]
        name = f"{(inferred_co or host_part or 'portal').lower()}_validated_apply"
    slug = _ct.slugify_name(name)

    prof_p = profile_path or (ROOT / "config" / "candidate_profile.json")
    profile = _af.load_profile(prof_p)
    field_plan = build_validated_field_plan(state, profile, explicit_plan=explicit_plan)

    source = render_validated_script_source(
        slug=slug,
        target_url=target_url,
        company=inferred_co,
        state=state,
        field_plan=field_plan,
        auto_submit=auto_submit,
        max_runtime_s=max_runtime_s,
    )

    custom_dir.mkdir(parents=True, exist_ok=True)
    target_file = custom_dir / f"{slug}.py"
    target_file.write_text(source, encoding="utf-8")

    audit = _ct.audit_custom_script(target_file, repo_root=repo_root)
    rel_path = (
        target_file.resolve().relative_to(repo_root.resolve()).as_posix()
        if target_file.resolve().is_relative_to(repo_root.resolve())
        else str(target_file)
    )
    if audit["ok"]:
        _ct._update_registry(
            {
                "name": slug,
                "kind": "validated-dom-react",
                "description": f"Validation-generated DOM/React apply script for {inferred_co or target_url} ({len(field_plan)} widgets)",
                "path": rel_path,
                "frameworks": sorted(set(state.get("frameworks") or [])),
                "widget_summary": dict(state.get("widget_summary") or {}),
                "created_at": dt.datetime.now().isoformat(timespec="seconds"),
            },
            registry_path=custom_dir / "registry.json",
        )

    unmapped_required = [
        f["label"] for f in field_plan if f.get("required") and f.get("profile_key") == "__REVIEW_REQUIRED__"
    ]
    return {
        "ok": bool(audit["ok"]),
        "script_path": str(target_file),
        "relative_path": rel_path,
        "slug": slug,
        "company": inferred_co,
        "frameworks": sorted(set(state.get("frameworks") or [])),
        "widget_summary": dict(state.get("widget_summary") or {}),
        "mapped_widgets": sum(1 for f in field_plan if not str(f.get("profile_key") or "").startswith("__")),
        "total_widgets": len(field_plan),
        "unmapped_required": unmapped_required,
        "audit": audit,
        "run_command": f"python scripts/run_custom_task.py --run {rel_path} -- --cdp-port 9222",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a guardrail-audited script in scripts/custom/ from live HTML/JS/React validation.")
    parser.add_argument("--snapshot", type=pathlib.Path, default=None, help="Path to a DevTools DOM/React JSON snapshot.")
    parser.add_argument("--from-live-tab", action="store_true", help="Inspect the currently open CDP Chrome tab (port 9222) directly.")
    parser.add_argument("--cdp-port", type=int, default=9222)
    parser.add_argument("--tab-index", type=int, default=-1)
    parser.add_argument("--url-contains", default="")
    parser.add_argument("--name", default="", help="Custom script slug (saved to scripts/custom/<slug>.py).")
    parser.add_argument("--company", default="")
    parser.add_argument("--profile", type=pathlib.Path, default=ROOT / "config" / "candidate_profile.json")
    parser.add_argument("--no-submit", action="store_true")
    parser.add_argument("--max-runtime", type=int, default=300)
    args = parser.parse_args()

    if args.from_live_tab:
        live = _load("gvs_live", "live_devtools_agent.py")
        snap_res = live.get_live_state(
            port=args.cdp_port,
            tab_index=args.tab_index,
            url_contains=args.url_contains,
            include_html=True,
            save_snapshot=True,
        )
        if not snap_res.get("ok"):
            print(json.dumps(snap_res, indent=2))
            raise SystemExit(1)
        state = snap_res["state"]
    elif args.snapshot and args.snapshot.is_file():
        raw = json.loads(args.snapshot.read_text(encoding="utf-8"))
        state = raw.get("state") if isinstance(raw, dict) and isinstance(raw.get("state"), dict) else raw
    else:
        raise SystemExit("Provide either --from-live-tab or --snapshot <path/to/snapshot.json>")

    out = generate_validated_script(
        state,
        name=args.name,
        company=args.company,
        profile_path=args.profile,
        auto_submit=not args.no_submit,
        max_runtime_s=args.max_runtime,
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))
    raise SystemExit(0 if out["ok"] else 2)


if __name__ == "__main__":
    main()
