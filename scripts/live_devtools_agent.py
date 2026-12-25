#!/usr/bin/env python3
"""
Interactive Live Chrome DevTools (CDP) Controller (`scripts/live_devtools_agent.py`).

Gives any AI agent (via CLI or `scripts/mcp_server.py`) real-time, turn-by-turn visibility and
interactive control over a persistent Chrome window via Chrome DevTools Protocol (CDP):
  - Launch or attach to persistent Chrome (`--remote-debugging-port=9222`, `~/.sde_job_agent_chrome_profile`)
  - Inspect live frontend state: DOM, Shadow DOM, iframes, React/Vue/Angular props, `.select__single-value`,
    checkbox/radio checked states, `[data-ag-idx]` element handles, `[data-ag-btn]` button handles,
    visible errors, and `<form>` HTML excerpt
  - Capture fresh PNG screenshots (`data/matched/screenshots/live_*.png`) for visual inspection
  - Interact with any widget: fill text/React controlled inputs, select native `<select>`,
    open & select React-Select / Google Places `Location (City)` autocomplete dropdowns,
    force-check styled checkboxes (`Acknowledgement`, `Privacy`), click radios/buttons, upload resume
  - Run arbitrary JavaScript directly in the Chrome DevTools Console (`eval`) to inspect React Fiber/Props
    or directly edit HTML/DOM state
  - Run the upgraded multi-pass verified auto-apply + Gmail OTP + Submit loop on any open tab

Guardrails preserved:
  - Never bypasses CAPTCHAs, login walls, or corporate IT Group Policies.
  - Never stores or auto-fills passwords, SSN, Aadhaar, PAN, passport, bank/card numbers, or DOB.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "config" / "candidate_profile.json"
DEFAULT_SHOTS = ROOT / "data" / "matched" / "screenshots"
DEFAULT_SNAPSHOTS = ROOT / "data" / "matched" / "dom_snapshots"
DEFAULT_CDP_LOG = ROOT / "data" / "logs" / "chrome_cdp_launch.log"
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"
ISOLATED_CDP_PROFILE = pathlib.Path.home() / ".sde_job_agent_cdp_profile"
ISOLATED_PW_CHROMIUM_PROFILE = pathlib.Path.home() / ".sde_job_agent_pw_chromium_profile"
DEFAULT_CDP_PORT = 9222
DEFAULT_MAX_RUNTIME_S = 300  # 5-minute hard cap so agent never waits indefinitely


def _load_sibling(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS_DIR / filename))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_af = _load_sibling("af_live_mod", "ats_autofill.py")
_dt = _load_sibling("dt_live_mod", "devtools_inspector.py")
_wd = _load_sibling("wd_live_mod", "dom_widget_driver.py")
_s4 = _load_sibling("s4_live_mod", "04_prepare_and_autofill.py")


def _is_edge_binary(path_str: str) -> bool:
    low = (path_str or "").lower()
    return "msedge" in low or "\\edge\\" in low or "/edge/" in low


def find_playwright_chromium() -> str | None:
    """Locate Playwright's bundled Chromium binary (never Microsoft Edge)."""
    local_app = os.environ.get("LOCALAPPDATA") or ""
    home = pathlib.Path.home()
    pw_roots = [
        pathlib.Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")) if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") else None,
        pathlib.Path(local_app) / "ms-playwright" if local_app else None,
        home / ".cache" / "ms-playwright",
        home / "Library" / "Caches" / "ms-playwright",
    ]
    for root in pw_roots:
        if not root or not root.is_dir():
            continue
        # Pick newest installed chromium-* build first
        dirs = sorted(root.glob("chromium-*"), key=lambda p: p.name, reverse=True)
        for d in dirs:
            for rel in (
                "chrome-win64/chrome.exe",
                "chrome-win/chrome.exe",
                "chrome-linux/chrome",
                "chrome-mac/Chromium.app/Contents/MacOS/Chromium",
                "chrome-mac-arm64/Chromium.app/Contents/MacOS/Chromium",
            ):
                cand = d / rel
                if cand.is_file() and not _is_edge_binary(str(cand)):
                    return str(cand)
    # Fallback: ask Playwright directly if installed
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            ep = str(getattr(pw.chromium, "executable_path", "") or "")
            if ep and pathlib.Path(ep).is_file() and not _is_edge_binary(ep):
                return ep
    except Exception:
        pass
    return None


def find_chrome_candidates() -> list[tuple[str, str]]:
    """
    Return ordered `(label, executable_path)` browser candidates:
    1. User-specified `CHROME_PATH` (if not Edge)
    2. System Google Chrome (Program Files, Program Files (x86), %LOCALAPPDATA%\\Google\\Chrome, PATH)
    3. Playwright bundled Chromium
    NEVER returns Microsoft Edge (`msedge.exe`).
    """
    local_app = os.environ.get("LOCALAPPDATA") or ""
    raw: list[tuple[str, str | None]] = [
        ("env_chrome", os.environ.get("CHROME_PATH")),
        ("chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        ("chrome", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        ("chrome", str(pathlib.Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe") if local_app else None),
        ("chrome", shutil.which("chrome")),
        ("chrome", shutil.which("google-chrome")),
        ("chrome", shutil.which("google-chrome-stable")),
        ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ("chrome", "/usr/bin/google-chrome"),
        ("playwright_chromium", find_playwright_chromium()),
        ("chromium", shutil.which("chromium")),
        ("chromium", "/usr/bin/chromium"),
    ]
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label, path_str in raw:
        if not path_str or _is_edge_binary(path_str):
            continue
        p = pathlib.Path(path_str)
        if not p.is_file():
            continue
        key = str(p.resolve()).lower()
        if key not in seen:
            seen.add(key)
            out.append((label, str(p)))
    return out


def find_chrome_binary() -> str | None:
    cands = find_chrome_candidates()
    return cands[0][1] if cands else None


def get_cdp_endpoint(port: int = DEFAULT_CDP_PORT, timeout_s: float = 1.5) -> tuple[str | None, str]:
    """
    Probe IPv4 (`127.0.0.1`), `localhost`, and IPv6 (`[::1]`) directly (bypassing any HTTP proxy
    for loopback only) for a live Chrome/Chromium CDP endpoint.
    Returns `(base_url, browser_version_banner)` or `(None, '')`.
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for host in ("127.0.0.1", "localhost", "[::1]"):
        base = f"http://{host}:{port}"
        try:
            with opener.open(f"{base}/json/version", timeout=timeout_s) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                    banner = str(data.get("Browser") or "")
                    if "edg/" in banner.lower():
                        continue  # Never attach to Microsoft Edge
                    return base, banner
        except Exception:
            continue
    return None, ""


def is_cdp_reachable(port: int = DEFAULT_CDP_PORT, timeout_s: float = 1.5) -> bool:
    ep, _ = get_cdp_endpoint(port, timeout_s=timeout_s)
    return ep is not None


def _spawn_cdp_browser(binary: str, profile_dir: pathlib.Path, port: int, start_url: str) -> tuple[subprocess.Popen, pathlib.Path]:
    profile_dir.mkdir(parents=True, exist_ok=True)
    DEFAULT_CDP_LOG.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        binary,
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile_dir}",
        "--window-size=1440,920",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        start_url,
    ]
    log_fh = DEFAULT_CDP_LOG.open("wb")
    popen_kw: dict[str, Any] = {"stdout": subprocess.DEVNULL, "stderr": log_fh}
    if sys.platform == "win32":
        # Use CREATE_NEW_PROCESS_GROUP (avoid DETACHED_PROCESS which breaks CDP/GPU init on some Windows builds)
        popen_kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, **popen_kw)
    finally:
        log_fh.close()
    return proc, DEFAULT_CDP_LOG


def ensure_cdp_chrome(port: int = DEFAULT_CDP_PORT, *, start_url: str = "about:blank", wait_s: float = 12.0) -> dict[str, Any]:
    """
    Ensure an isolated Google Chrome (or Playwright Chromium) window with CDP bound on `port` is running.
    NEVER launches or falls back to Microsoft Edge (`msedge`).

    Multi-strategy launch sequence (solves Windows `SingletonLock` handoff & IPv6/origin issues):
      1. System Chrome + `~/.sde_job_agent_chrome_profile` (reuses saved career-portal sessions)
      2. System Chrome + dedicated `~/.sde_job_agent_cdp_profile` (if primary profile was locked without CDP)
      3. Playwright bundled Chromium + `~/.sde_job_agent_cdp_profile` (if system Chrome blocks/fails CDP)
    """
    ep, banner = get_cdp_endpoint(port)
    if ep:
        return {"ok": True, "launched": False, "cdp_url": ep, "browser_banner": banner}

    cands = find_chrome_candidates()
    if not cands:
        return {
            "ok": False,
            "launched": False,
            "error": (
                "Neither Google Chrome nor Playwright Chromium was found (Edge is intentionally excluded). "
                "Install Google Chrome or run: python -m playwright install chromium"
            ),
        }

    # Build ordered (label, binary, profile_dir) launch attempts — separate profile for Playwright Chromium
    # so a non-CDP system Chrome window can NEVER lock Playwright Chromium via SingletonLock!
    attempts: list[tuple[str, str, pathlib.Path]] = []
    for label, binary in cands:
        if label in ("env_chrome", "chrome"):
            attempts.append((f"{label}:primary_profile", binary, ISOLATED_CHROME_PROFILE))
            attempts.append((f"{label}:dedicated_cdp_profile", binary, ISOLATED_CDP_PROFILE))
        else:
            attempts.append((f"{label}:pw_chromium_profile", binary, ISOLATED_PW_CHROMIUM_PROFILE))

    attempt_errors: list[str] = []
    per_attempt_wait = max(4.0, min(wait_s, 6.0))

    for attempt_name, binary, prof_dir in attempts:
        try:
            proc, log_path = _spawn_cdp_browser(binary, prof_dir, port, start_url)
        except Exception as exc:
            attempt_errors.append(f"{attempt_name}: spawn failed ({exc})")
            continue

        deadline = time.time() + per_attempt_wait
        exited_early = False
        while time.time() < deadline:
            ep, banner = get_cdp_endpoint(port, timeout_s=1.0)
            if ep:
                return {
                    "ok": True,
                    "launched": True,
                    "cdp_url": ep,
                    "browser_banner": banner,
                    "chrome": binary,
                    "profile_dir": str(prof_dir),
                    "attempt": attempt_name,
                }
            if proc.poll() is not None:
                exited_early = True
                break
            time.sleep(0.35)

        # Clean up failed process so it doesn't hold SingletonLock or leave an orphan non-CDP window!
        if not exited_early and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        stderr_tail = ""
        try:
            if log_path.is_file():
                stderr_tail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-260:]
        except Exception:
            pass
        reason = "exited immediately (profile likely locked by non-CDP browser)" if exited_early else f"CDP port {port} did not bind in {per_attempt_wait:.0f}s"
        if stderr_tail:
            reason = f"{reason} | stderr: {stderr_tail}"
        attempt_errors.append(f"{attempt_name} ({binary}): {reason}")

    return {
        "ok": False,
        "launched": True,
        "error": (
            f"Could not bind Chrome or Playwright Chromium to CDP port {port} (Microsoft Edge is NEVER used). "
            f"Attempts: {' ; '.join(attempt_errors[:4])}"
        ),
    }


def _select_page(ctx: Any, tab_index: int = -1, url_contains: str = "") -> Any:
    pages = list(ctx.pages or [])
    if not pages:
        return ctx.new_page()
    if url_contains:
        needle = url_contains.lower()
        for p in pages:
            if needle in str(getattr(p, "url", "") or "").lower():
                return p
    if 0 <= tab_index < len(pages):
        return pages[tab_index]
    return pages[-1]


def _list_tabs(ctx: Any) -> list[dict[str, Any]]:
    tabs = []
    for i, p in enumerate(ctx.pages or []):
        try:
            title = p.title()
        except Exception:
            title = ""
        tabs.append({"index": i, "url": str(getattr(p, "url", "") or ""), "title": title})
    return tabs


def _with_cdp_page(
    port: int,
    tab_index: int,
    url_contains: str,
    fn,
    *,
    auto_launch: bool = True,
    launch_url: str = "about:blank",
) -> dict[str, Any]:
    if auto_launch:
        # Always boot with about:blank so slow/proxied external URLs never stall connect_over_cdp()!
        boot = ensure_cdp_chrome(port, start_url="about:blank")
        if not boot.get("ok"):
            return boot
        cdp_url = str(boot.get("cdp_url") or f"http://127.0.0.1:{port}")
    else:
        ep, _ = get_cdp_endpoint(port)
        if not ep:
            return {"ok": False, "error": f"No Chrome DevTools session listening on port {port}. Run `open` first."}
        cdp_url = ep

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(cdp_url, timeout=15000)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context(viewport={"width": 1440, "height": 920})
        page = _select_page(ctx, tab_index=tab_index, url_contains=url_contains)
        result = fn(ctx, page)
        # Keep Chrome open! Only disconnect the CDP client cleanly.
        try:
            browser.close()
        except Exception:
            pass
        return result


def open_url(url: str, *, port: int = DEFAULT_CDP_PORT, new_tab: bool = True) -> dict[str, Any]:
    norm_url = _af.prepare_apply_url(url)

    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        target = ctx.new_page() if (new_tab and str(getattr(page, "url", "")) not in ("", "about:blank")) else page
        target.goto(norm_url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2.0)
        clicked, active = _af.click_apply_button_if_needed(target, ctx)
        state = _dt.inspect_page_state(active)
        tabs = _list_tabs(ctx)
        active_idx = next((t["index"] for t in tabs if t["url"] == active.url), len(tabs) - 1)
        return {
            "ok": True,
            "cdp_port": port,
            "tab_index": active_idx,
            "clicked_apply": clicked,
            "url": active.url,
            "title": state.get("title", ""),
            "frameworks": state.get("frameworks", []),
            "field_count": state.get("field_count", 0),
            "unanswered_required_count": len(state.get("unanswered_required") or []),
            "tabs": tabs,
        }

    return _with_cdp_page(port, -1, "", _op, auto_launch=True, launch_url=norm_url)


def get_live_state(
    *,
    port: int = DEFAULT_CDP_PORT,
    tab_index: int = -1,
    url_contains: str = "",
    include_html: bool = True,
    save_snapshot: bool = True,
) -> dict[str, Any]:
    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        monitor = _dt.DevToolsMonitor(page, ctx)
        state = _dt.inspect_page_state(page, monitor)
        snap_file = ""
        if save_snapshot:
            ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            snap_file = _dt.save_dom_snapshot(state, DEFAULT_SNAPSHOTS / f"live_state_{ts}.json")
        if not include_html:
            state = {**state, "form_html_excerpt": ""}
        return {
            "ok": True,
            "tabs": _list_tabs(ctx),
            "snapshot_file": snap_file,
            "state": state,
        }

    return _with_cdp_page(port, tab_index, url_contains, _op, auto_launch=False)


def take_live_screenshot(
    *,
    port: int = DEFAULT_CDP_PORT,
    tab_index: int = -1,
    url_contains: str = "",
    full_page: bool = True,
    out_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = out_path or (DEFAULT_SHOTS / f"live_tab_{ts}.png")
        dest.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(dest), full_page=full_page)
        return {
            "ok": True,
            "url": page.url,
            "title": page.title(),
            "screenshot_path": str(dest),
            "tabs": _list_tabs(ctx),
        }

    return _with_cdp_page(port, tab_index, url_contains, _op, auto_launch=False)


def _execute_single_action(
    page: Any,
    action: str,
    *,
    ag_idx: int | None = None,
    ag_btn: int | None = None,
    selector: str = "",
    value: str = "",
    frame_index: int = 0,
) -> dict[str, Any]:
    """Execute one atomic, stateless browser hand action on an already-connected Playwright `page`."""
    act = (action or "").strip().lower()
    targets = _af._iter_targets(page)
    target = targets[frame_index] if 0 <= frame_index < len(targets) else page

    if act == "login":
        create_if_missing = value.strip().lower() not in ("false", "0", "no", "sign_in_only")
        res = _af.attempt_portal_login(page, create_account_if_needed=create_if_missing)
        return {"ok": bool(res.get("signed_in")), "action": act, "login": res}

    if act == "autofill_resume":
        cand = _af.load_candidate(DEFAULT_PROFILE)
        if value.strip():
            cand = {**cand, "resume_docx_path": value.strip()}
        cur_st = _dt.inspect_page_state(page)
        res = _af.trigger_autofill_with_resume(page, cand, state=cur_st)
        return {"ok": bool(res.get("triggered")), "action": act, "autofill_resume": res}

    if act == "next_step":
        cur_st = _dt.inspect_page_state(page)
        adv = _af.advance_wizard_step(page, cur_st, timeout_s=5.0)
        return {
            "ok": bool(adv.get("clicked") and adv.get("advanced")),
            "action": act,
            "clicked_button": adv.get("button", ""),
            "advanced": bool(adv.get("advanced")),
            "validation_errors": adv.get("validation_errors") or [],
        }

    if act == "fill_otp":
        res = _af.fill_otp_code(page, value)
        return {"ok": bool(res.get("filled") and res.get("verified")), "action": act, "readback": res.get("mode", ""), "otp_fill": res}

    if act == "submit":
        did_sub, btn_lbl = _af.click_action_button(page, _af.SUBMIT_BUTTON_SELECTORS)
        if not did_sub:
            st = _dt.inspect_page_state(page)
            for sb in st.get("submit_buttons") or []:
                if sb.get("ag_btn") is not None and not sb.get("disabled"):
                    t2 = targets[int(sb.get("frame_index") or 0)] if int(sb.get("frame_index") or 0) < len(targets) else page
                    t2.locator(f"[data-ag-btn='{sb['ag_btn']}']").first.click(timeout=3000)
                    did_sub, btn_lbl = True, str(sb.get("text") or "Submit")
                    break
        time.sleep(2.0)
        sub = _af.detect_submission_status(page)
        return {"ok": did_sub, "action": act, "clicked_button": btn_lbl, "submission": sub}

    sel = selector.strip()
    if not sel and ag_idx is not None:
        sel = f"[data-ag-idx='{ag_idx}']"
    elif not sel and ag_btn is not None:
        sel = f"[data-ag-btn='{ag_btn}']"
    if not sel:
        return {"ok": False, "action": act, "error": "Provide ag_idx, ag_btn, or selector."}

    loc = target.locator(sel).first
    if loc.count() <= 0:
        _dt.inspect_page_state(page)
        loc = target.locator(sel).first
        if loc.count() <= 0:
            return {"ok": False, "action": act, "selector": sel, "error": f"Element not found in frame {frame_index}: {sel}"}

    meta = " ".join(str(loc.get_attribute(a) or "") for a in ("name", "id", "placeholder", "aria-label", "type"))
    if act != "list_options" and _af._is_never_auto_fill(meta):
        return {"ok": False, "action": act, "selector": sel, "error": f"Blocked by secret/government-ID guard: {meta}"}

    if act == "list_options":
        # Pure stateless "Eye": open a dropdown/select and return the exact visible options so the AGENT picks!
        opts: list[str] = []
        eval_fn = getattr(loc, "evaluate", None)
        if callable(eval_fn):
            try:
                tag_name = str(eval_fn("el => el.tagName.toLowerCase()") or "")
                if tag_name == "select":
                    raw = eval_fn("el => Array.from(el.options || []).map(o => (o.textContent || o.value || '').trim()).filter(Boolean)")
                    if isinstance(raw, list):
                        opts = [str(x) for x in raw[:60]]
                        return {"ok": True, "action": act, "selector": sel, "options": opts}
                # React-Select / ARIA combobox: click `.select__control` wrapper to reveal options
                eval_fn(
                    """el => {
                      const ctrl = el.closest('.select__control, [class*="select__control"]') || el;
                      ctrl.scrollIntoView({ block: 'center', behavior: 'instant' });
                      const ind = ctrl.querySelector('.select__dropdown-indicator, [class*="dropdownIndicator"]');
                      if (ind) ind.click(); else { ctrl.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); ctrl.click(); el.focus(); }
                    }"""
                )
            except Exception:
                try:
                    loc.click(force=True, timeout=2000)
                except Exception:
                    pass
        if value:
            try:
                loc.fill(value, timeout=1500)
            except Exception:
                pass
        time.sleep(0.5 if value else 0.35)
        opt_sel = _wd.UNIVERSAL_OPTION_SELECTOR
        group = target.locator(opt_sel)
        cnt = group.count()
        for i in range(min(cnt, 60)):
            o = group.nth(i)
            try:
                if hasattr(o, "is_visible") and not o.is_visible():
                    continue
                t = (o.inner_text() or "").strip()
                if t and t not in opts:
                    opts.append(t)
            except Exception:
                continue
        return {"ok": True, "action": act, "selector": sel, "options": opts}

    ok = False
    readback = ""
    if act == "fill":
        wres = _wd.fill_text_or_number_or_date(loc, value, widget_kind="text_box")
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "date":
        wres = _wd.fill_text_or_number_or_date(loc, value, widget_kind="date_picker")
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "contenteditable":
        wres = _wd.fill_contenteditable(loc, value)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "slider":
        wres = _wd.set_range_slider(loc, value)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "select":
        wres = _wd.select_native_dropbox(loc, value, scorer=_af._option_match_score)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "multiselect":
        wres = _wd.interact_widget(target, loc, "multi_select_dropbox", value, scorer=_af._option_match_score)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act in ("combobox", "dropbox", "location"):
        wres = _wd.select_custom_dropbox(target, loc, value, is_location=(act == "location"), scorer=_af._option_match_score)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act in ("check", "uncheck", "switch"):
        want_val = "No" if act == "uncheck" else (value or "Yes")
        wkind = "toggle_switch" if act == "switch" else "checkbox"
        wres = _wd.set_checkbox_or_switch(target, loc, want_val, widget_kind=wkind)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "radio":
        wres = _wd.select_radio_option(target, loc, value, scorer=_af._option_match_score)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "auto_widget":
        st_now = _dt.inspect_page_state(page)
        wk_guess = "text_box"
        if ag_idx is not None:
            for fl in st_now.get("fields") or []:
                if fl.get("ag_idx") == ag_idx and int(fl.get("frame_index") or 0) == frame_index:
                    wk_guess = str(fl.get("widget_kind") or "text_box")
                    break
        wres = _wd.interact_widget(target, loc, wk_guess, value, scorer=_af._option_match_score)
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    elif act == "click":
        try:
            loc.click(force=True, timeout=2500)
            ok = True
        except Exception:
            loc.click(timeout=2500)
            ok = True
        readback = "clicked"
    elif act == "upload":
        wres = _wd.upload_file_widget(loc, value)
        if wres.get("error"):
            return {"ok": False, "action": act, "selector": sel, "error": wres["error"]}
        ok, readback = bool(wres.get("ok")), str(wres.get("readback") or "")
    else:
        return {"ok": False, "action": act, "error": f"Unknown action: {act}"}

    return {"ok": ok, "action": act, "selector": sel, "readback": readback}


def perform_live_action(
    action: str,
    *,
    ag_idx: int | None = None,
    ag_btn: int | None = None,
    selector: str = "",
    value: str = "",
    frame_index: int = 0,
    port: int = DEFAULT_CDP_PORT,
    tab_index: int = -1,
    url_contains: str = "",
) -> dict[str, Any]:
    """
    Stateless browser hand: execute ONE agent-decided action (`fill`, `select`, `combobox`, `location`,
    `list_options`, `check`, `click`, `upload`, `fill_otp`, `submit`) and return fresh DOM state.
    """
    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        step_res = _execute_single_action(
            page,
            action,
            ag_idx=ag_idx,
            ag_btn=ag_btn,
            selector=selector,
            value=value,
            frame_index=frame_index,
        )
        time.sleep(0.35)
        post_state = _dt.inspect_page_state(page)
        step_res["url"] = page.url
        step_res["wizard_progress"] = post_state.get("wizard_progress", "")
        step_res["unanswered_required_count"] = len(post_state.get("unanswered_required") or [])
        step_res["unanswered_required"] = post_state.get("unanswered_required") or []
        step_res["visible_errors"] = post_state.get("visible_errors") or []
        step_res["login_wall_detected"] = post_state.get("login_wall_detected", False)
        step_res["email_gate_detected"] = post_state.get("email_gate_detected", False)
        step_res["otp_prompt_detected"] = post_state.get("otp_prompt_detected", False)
        step_res["autofill_resume_buttons"] = post_state.get("autofill_resume_buttons") or []
        step_res["next_step_buttons"] = post_state.get("next_step_buttons") or []
        step_res["submit_buttons"] = post_state.get("submit_buttons") or []
        return step_res

    return _with_cdp_page(port, tab_index, url_contains, _op, auto_launch=False)


def perform_live_batch_actions(
    actions: list[dict[str, Any]],
    *,
    take_screenshot: bool = True,
    max_runtime_s: int = DEFAULT_MAX_RUNTIME_S,
    port: int = DEFAULT_CDP_PORT,
    tab_index: int = -1,
    url_contains: str = "",
) -> dict[str, Any]:
    """
    Stateless batch hand: execute an AGENT-DECIDED sequence of atomic actions in one CDP session,
    bounded by `max_runtime_s` (default 300s = 5 minutes), then re-inspect live DOM state (+ screenshot).
    """
    start_mono = time.monotonic()
    deadline = start_mono + max(5, int(max_runtime_s or DEFAULT_MAX_RUNTIME_S))

    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        timed_out = False
        for spec in actions:
            if time.monotonic() >= deadline:
                timed_out = True
                results.append({"ok": False, "action": str(spec.get("action") or ""), "error": f"Stopped at {max_runtime_s}s time limit."})
                break
            res = _execute_single_action(
                page,
                str(spec.get("action") or ""),
                ag_idx=spec.get("ag_idx"),
                ag_btn=spec.get("ag_btn"),
                selector=str(spec.get("selector") or ""),
                value=str(spec.get("value") or ""),
                frame_index=int(spec.get("frame_index") or 0),
            )
            results.append(res)
            time.sleep(0.25)

        time.sleep(0.5)
        monitor = _dt.DevToolsMonitor(page, ctx)
        post_state = _dt.inspect_page_state(page, monitor)
        shot_path = ""
        if take_screenshot:
            ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
            dest = DEFAULT_SHOTS / f"live_batch_{ts}.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                page.screenshot(path=str(dest), full_page=True)
                shot_path = str(dest)
            except Exception:
                shot_path = ""
        return {
            "ok": (not timed_out) and all(r.get("ok") for r in results),
            "timed_out": timed_out,
            "elapsed_seconds": round(time.monotonic() - start_mono, 2),
            "max_runtime_s": max_runtime_s,
            "executed": len(results),
            "succeeded": sum(1 for r in results if r.get("ok")),
            "results": results,
            "screenshot_path": shot_path,
            "url": page.url,
            "wizard_progress": post_state.get("wizard_progress", ""),
            "unanswered_required_count": len(post_state.get("unanswered_required") or []),
            "unanswered_required": post_state.get("unanswered_required") or [],
            "visible_errors": post_state.get("visible_errors") or [],
            "login_wall_detected": post_state.get("login_wall_detected", False),
            "email_gate_detected": post_state.get("email_gate_detected", False),
            "otp_prompt_detected": post_state.get("otp_prompt_detected", False),
            "captcha_detected": post_state.get("captcha_detected", False),
            "autofill_resume_buttons": post_state.get("autofill_resume_buttons") or [],
            "next_step_buttons": post_state.get("next_step_buttons") or [],
            "submit_buttons": post_state.get("submit_buttons") or [],
            "fields": post_state.get("fields") or [],
        }

    return _with_cdp_page(port, tab_index, url_contains, _op, auto_launch=False)


def record_application_result(
    *,
    company: str,
    title: str,
    apply_url: str,
    status: str,
    location: str = "",
    relevance_score: int = 0,
    ats_platform: str = "company_career_site",
    verified_fields: str = "",
    resume_verified: str = "YES",
    confirmation_evidence: str = "",
    packet_file: str = "",
    tracker_csv: pathlib.Path | None = None,
    tracker_md: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Stateless hand: append one agent-verified application status row into applications_tracker.csv & .md."""
    csv_p = tracker_csv or (ROOT / "data" / "applications_tracker.csv")
    md_p = tracker_md or (ROOT / "data" / "applications_tracker.md")
    row = {
        "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "company": company,
        "title": title,
        "location": location,
        "relevance_score": str(relevance_score),
        "ats_platform": ats_platform,
        "status": status,
        "verified_fields": verified_fields,
        "resume_verified": resume_verified,
        "confirmation_evidence": confirmation_evidence,
        "apply_url": apply_url,
        "packet_file": packet_file,
    }
    _s4.append_tracker([row], csv_p, md_p)
    return {"ok": True, "tracker_csv": str(csv_p), "tracker_md": str(md_p), "recorded": row}


def eval_live_js(
    js_code: str,
    *,
    frame_index: int = 0,
    port: int = DEFAULT_CDP_PORT,
    tab_index: int = -1,
    url_contains: str = "",
) -> dict[str, Any]:
    """Run arbitrary JavaScript directly in the open Chrome tab's DevTools Runtime (`page.evaluate`)."""
    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        targets = _af._iter_targets(page)
        target = targets[frame_index] if 0 <= frame_index < len(targets) else page
        src = js_code.strip()
        # Wrap bare expressions/statements into an IIFE if caller didn't pass a function
        if not src.startswith(("(", "async ", "function")):
            src = f"() => {{ {src} }}" if (";" in src or "return " in src) else f"() => ({src})"
        res = target.evaluate(src)
        return {"ok": True, "url": page.url, "result": res}

    return _with_cdp_page(port, tab_index, url_contains, _op, auto_launch=False)


def auto_apply_live_tab(
    *,
    profile_path: pathlib.Path = DEFAULT_PROFILE,
    company: str = "",
    auto_submit: bool = True,
    use_gmail_otp: bool = True,
    max_runtime_s: int = DEFAULT_MAX_RUNTIME_S,
    port: int = DEFAULT_CDP_PORT,
    tab_index: int = -1,
    url_contains: str = "",
) -> dict[str, Any]:
    """Run our upgraded multi-pass verified filler + DevTools inspection + Gmail OTP + Submit on the open tab (capped at max_runtime_s)."""
    profile = _af.load_profile(profile_path)
    effective_rt = max(5, int(max_runtime_s or DEFAULT_MAX_RUNTIME_S))
    start_mono = time.monotonic()
    deadline = start_mono + effective_rt

    def _op(ctx: Any, page: Any) -> dict[str, Any]:
        cur_url = str(getattr(page, "url", "") or "")
        _, rec = _af.process_application_tab(
            page,
            ctx,
            cur_url,
            cur_url,
            profile,
            idx=max(1, tab_index + 1),
            company=company,
            auto_submit=auto_submit,
            use_gmail_otp=use_gmail_otp,
            skip_goto=True,
            deadline=deadline,
            screenshots_dir=DEFAULT_SHOTS,
            snapshots_dir=DEFAULT_SNAPSHOTS,
        )
        return {
            "ok": rec.get("status") != "TIMED_OUT",
            "elapsed_seconds": round(time.monotonic() - start_mono, 2),
            "max_runtime_s": effective_rt,
            "result": rec,
        }

    return _with_cdp_page(port, tab_index, url_contains, _op, auto_launch=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive live Chrome DevTools (CDP) controller for job applications.")
    parser.add_argument("--port", type=int, default=DEFAULT_CDP_PORT, help="Chrome DevTools CDP port (default: 9222).")
    parser.add_argument("--tab", type=int, default=-1, help="Tab index (default: -1 = active/last tab).")
    parser.add_argument("--url-contains", default="", help="Optional substring to pick a specific open tab.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_open = sub.add_parser("open", help="Ensure CDP Chrome is running and open a job URL.")
    p_open.add_argument("--url", required=True)
    p_open.add_argument("--same-tab", action="store_true")

    p_state = sub.add_parser("state", help="Inspect live DOM, React-Select values, [data-ag-idx] controls, errors & HTML.")
    p_state.add_argument("--no-html", action="store_true")

    p_shot = sub.add_parser("screenshot", help="Capture a fresh PNG screenshot of the open Chrome tab.")
    p_shot.add_argument("--viewport-only", action="store_true")
    p_shot.add_argument("--out", type=pathlib.Path, default=None)

    p_act = sub.add_parser("act", help="Execute one atomic hand action across ANY DOM component (fill, select, combobox, dropbox, location, multiselect, list_options, check, uncheck, switch, radio, date, slider, contenteditable, auto_widget, click, upload, login, autofill_resume, next_step, fill_otp, submit).")
    p_act.add_argument("--action", required=True, choices=("fill", "select", "combobox", "dropbox", "location", "multiselect", "list_options", "check", "uncheck", "switch", "radio", "date", "slider", "contenteditable", "auto_widget", "click", "upload", "login", "autofill_resume", "next_step", "fill_otp", "submit"))
    p_act.add_argument("--ag-idx", type=int, default=None)
    p_act.add_argument("--ag-btn", type=int, default=None)
    p_act.add_argument("--selector", default="")
    p_act.add_argument("--value", default="")
    p_act.add_argument("--frame", type=int, default=0)

    p_batch = sub.add_parser("batch", help="Execute an agent-authored JSON list of atomic actions in one CDP pass.")
    p_batch.add_argument("--actions-json", required=True, help="JSON string or path to JSON file containing a list of action dicts.")
    p_batch.add_argument("--max-runtime", type=int, default=DEFAULT_MAX_RUNTIME_S, help="Hard cap in seconds (default: 300 = 5 minutes).")
    p_batch.add_argument("--no-screenshot", action="store_true")

    p_rec = sub.add_parser("record", help="Record an agent-verified application status row in applications_tracker.csv/.md.")
    p_rec.add_argument("--company", required=True)
    p_rec.add_argument("--title", required=True)
    p_rec.add_argument("--url", required=True)
    p_rec.add_argument("--status", default="SUBMITTED_CONFIRMED")
    p_rec.add_argument("--location", default="")
    p_rec.add_argument("--score", type=int, default=0)
    p_rec.add_argument("--ats", default="company_career_site")
    p_rec.add_argument("--evidence", default="")

    p_eval = sub.add_parser("eval", help="Execute live JavaScript in the Chrome DevTools Console.")
    p_eval.add_argument("--js", required=True)
    p_eval.add_argument("--frame", type=int, default=0)

    p_auto = sub.add_parser("auto-apply", help="Run full reactive DevTools fill + Gmail OTP + Submit on the open tab.")
    p_auto.add_argument("--profile", type=pathlib.Path, default=DEFAULT_PROFILE)
    p_auto.add_argument("--company", default="")
    p_auto.add_argument("--max-runtime", type=int, default=DEFAULT_MAX_RUNTIME_S, help="Hard cap in seconds (default: 300 = 5 minutes).")
    p_auto.add_argument("--no-submit", action="store_true")

    args = parser.parse_args()
    if args.cmd == "open":
        out = open_url(args.url, port=args.port, new_tab=not args.same_tab)
    elif args.cmd == "state":
        out = get_live_state(port=args.port, tab_index=args.tab, url_contains=args.url_contains, include_html=not args.no_html)
    elif args.cmd == "screenshot":
        out = take_live_screenshot(port=args.port, tab_index=args.tab, url_contains=args.url_contains, full_page=not args.viewport_only, out_path=args.out)
    elif args.cmd == "act":
        out = perform_live_action(
            args.action,
            ag_idx=args.ag_idx,
            ag_btn=args.ag_btn,
            selector=args.selector,
            value=args.value,
            frame_index=args.frame,
            port=args.port,
            tab_index=args.tab,
            url_contains=args.url_contains,
        )
    elif args.cmd == "batch":
        raw_arg = args.actions_json.strip()
        p_maybe = pathlib.Path(raw_arg)
        act_list = json.loads(p_maybe.read_text(encoding="utf-8")) if p_maybe.is_file() else json.loads(raw_arg)
        out = perform_live_batch_actions(
            act_list,
            take_screenshot=not args.no_screenshot,
            max_runtime_s=args.max_runtime,
            port=args.port,
            tab_index=args.tab,
            url_contains=args.url_contains,
        )
    elif args.cmd == "record":
        out = record_application_result(
            company=args.company,
            title=args.title,
            apply_url=args.url,
            status=args.status,
            location=args.location,
            relevance_score=args.score,
            ats_platform=args.ats,
            confirmation_evidence=args.evidence,
        )
    elif args.cmd == "eval":
        out = eval_live_js(args.js, frame_index=args.frame, port=args.port, tab_index=args.tab, url_contains=args.url_contains)
    else:
        out = auto_apply_live_tab(
            profile_path=args.profile,
            company=args.company,
            auto_submit=not args.no_submit,
            max_runtime_s=args.max_runtime,
            port=args.port,
            tab_index=args.tab,
            url_contains=args.url_contains,
        )

    print(json.dumps(out, indent=2, ensure_ascii=False))
    raise SystemExit(0 if out.get("ok") else 1)


if __name__ == "__main__":
    main()
