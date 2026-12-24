#!/usr/bin/env python3
"""
Chrome DevTools Protocol (CDP) & Live DOM/JS State Inspector (`scripts/devtools_inspector.py`).

Continuously inspects any open job application tab in Chrome via Playwright + CDP:
  - Full live DOM inventory across main document, Shadow DOM, and embedded `<iframe>`s:
    every visible `<input>`, `<textarea>`, `<select>`, `[role="combobox"]`, radio, checkbox,
    file input, required marker, options list, current value, and validation error.
  - Detects active buttons: Apply triggers, multi-step Next/Continue buttons, OTP Verify buttons,
    and final Submit buttons.
  - Captures real Chrome DevTools telemetry: JS console errors, uncaught page errors,
    failed XHR/Fetch responses (4xx/5xx), and successful application POST responses (2xx).
  - Detects CAPTCHA / Turnstile / hCaptcha / login walls / Gmail verification code prompts.
  - Saves structured JSON state snapshots under `data/matched/dom_snapshots/` so either
    `ats_autofill.py` or an AI agent can continuously observe the website state and generate
    tailored scripts in `scripts/custom/`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import time
import urllib.parse
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT_DIR = ROOT / "data" / "matched" / "dom_snapshots"
ISOLATED_CHROME_PROFILE = pathlib.Path.home() / ".sde_job_agent_chrome_profile"

OTP_HINT_RE = re.compile(
    r"(security\s*code|verification\s*(?:code|pin)|confirmation\s*code|email\s*code|"
    r"confirm\s+your\s+identity|verify\s+your\s+identity|identity\s+verification|"
    r"one[- ]time|passcode|\botp\b|\bpin\b|8[- ]character\s+code|6[- ]digit\s+(?:code|pin)|enter\s+the\s+(?:code|pin))",
    re.I,
)
SENSITIVE_HINT_RE = re.compile(
    r"(visa|sponsor|authoriz|eligib|salary|ctc|compensation|pay\b|notice|criminal|felony|convict|"
    r"gender|sex\b|race|ethnic|hispanic|veteran|disabilit|eeo|pronoun|relocat|password|ssn|birth|dob|start.?date|end.?date)",
    re.I,
)

# Executed inside the real browser page / iframe to inspect HTML, Shadow DOM, React/ARIA widgets & JS frameworks
DOM_INSPECT_JS = r"""
() => {
  const norm = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const isEffectivelyVisible = (el, type, role) => {
    if (isVisible(el)) return true;
    if (type === 'file') return true;
    if (role === 'combobox' || type === 'checkbox' || type === 'radio') {
      const wrap = el.closest('.select__control, [class*="select__control"], [class*="select-shell"], [class*="checkbox"], label, fieldset, [role="radiogroup"]') || el.parentElement;
      if (wrap && isVisible(wrap)) return true;
      if (el.id) {
        try {
          const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
          if (lbl && isVisible(lbl)) return true;
        } catch (e) {}
      }
    }
    return false;
  };

  // Walk regular DOM + open ShadowRoots
  const allElements = [];
  const walk = (root) => {
    if (!root || !root.querySelectorAll) return;
    for (const el of root.querySelectorAll('*')) {
      allElements.push(el);
      if (el.shadowRoot) walk(el.shadowRoot);
    }
  };
  walk(document);

  const labelFor = (el, type) => {
    const parts = [];
    const push = (t) => {
      const c = norm(t);
      if (c && !parts.some((p) => p.toLowerCase().includes(c.toLowerCase()))) parts.push(c);
    };

    const fs = el.closest('fieldset, [role="radiogroup"], [role="group"]');
    if (fs) {
      const leg = fs.querySelector('legend, .legend, [class*="legend"], h3, h4');
      if (leg && leg !== el) push(leg.innerText);
    }

    if (el.getAttribute('aria-label')) push(el.getAttribute('aria-label'));
    const lbBy = el.getAttribute('aria-labelledby');
    if (lbBy) {
      const txt = lbBy.split(/\s+/).map((id) => norm(document.getElementById(id)?.innerText)).filter(Boolean).join(' ');
      if (txt) push(txt);
    }
    if (el.id && el.id !== 'false') {
      try {
        const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl) push(lbl.innerText);
      } catch (e) {}
    }

    const wrap = el.closest(
      'label, .select-shell, .select__container, .input-wrapper, .checkbox, .checkbox__wrapper, ' +
      '.field, .form-group, .application-question, [class*="question"], [class*="field-wrapper"], [data-automation-id]'
    );
    if (wrap) {
      if (wrap.tagName === 'LABEL') {
        push(wrap.innerText);
      } else {
        const lbl = wrap.querySelector('label, legend, .label, [class*="label"], [class*="question-text"]');
        if (lbl && lbl !== el) push(lbl.innerText);
      }
    }

    // Check immediate previous sibling label/heading (common on Greenhouse custom sections)
    if (!parts.length && el.parentElement) {
      const prev = el.parentElement.previousElementSibling;
      if (prev && ['LABEL', 'SPAN', 'P', 'DIV', 'H3', 'H4'].includes(prev.tagName) && norm(prev.innerText).length <= 160) {
        push(prev.innerText);
      }
    }

    if (!parts.length) {
      const ph = el.getAttribute('placeholder') || '';
      if (ph) push(ph);
      else if (type === 'checkbox' && wrap) push(wrap.innerText.slice(0, 180));
    }
    return parts.join(' — ').slice(0, 240);
  };

  // Pre-compute radio group checked states by `name`
  const radioGroupChecked = {};
  for (const el of allElements) {
    if (el.tagName === 'INPUT' && (el.getAttribute('type') || '').toLowerCase() === 'radio') {
      const nm = el.getAttribute('name') || el.id || '';
      if (nm) radioGroupChecked[nm] = Boolean(radioGroupChecked[nm] || el.checked);
    }
  }

  const fields = [];
  let agIdx = 0;
  for (const el of allElements) {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const isControl = (
      tag === 'input' || tag === 'textarea' || tag === 'select' || role === 'combobox' || role === 'listbox'
    );
    if (!isControl) continue;
    if (type === 'hidden') continue;
    const vis = isEffectivelyVisible(el, type, role);
    if (!vis) continue;

    const myIdx = agIdx++;
    try { el.setAttribute('data-ag-idx', String(myIdx)); } catch (e) {}

    const lbl = labelFor(el, type);
    const selectCtrl = el.closest('.select__control, [class*="select__control"], [class*="react-select"], .select-shell');
    const isReactSelect = Boolean(
      selectCtrl ||
      (role === 'combobox' && (el.getAttribute('aria-autocomplete') === 'list' || String(el.className || '').includes('select')))
    );
    const isLocationAuto = Boolean(
      (role === 'combobox' || isReactSelect || el.getAttribute('aria-autocomplete') === 'list') &&
      /(location|city|address)/i.test(lbl + ' ' + (el.id || '') + ' ' + (el.getAttribute('name') || ''))
    );

    const wrapReq = Boolean(
      el.required ||
      el.getAttribute('aria-required') === 'true' ||
      /\*/.test(lbl) ||
      (selectCtrl && selectCtrl.getAttribute('aria-required') === 'true')
    );

    let val = '';
    if (type === 'file') {
      val = (el.files && el.files[0]) ? el.files[0].name : (el.value || '');
    } else if (type === 'checkbox') {
      val = el.checked ? (el.value || 'checked') : '';
    } else if (type === 'radio') {
      const nm = el.getAttribute('name') || el.id || '';
      val = (el.checked || (nm && radioGroupChecked[nm])) ? (el.value || 'checked') : '';
    } else {
      val = norm(el.value || el.getAttribute('aria-valuetext') || '');
      if (!val && (isReactSelect || role === 'combobox')) {
        const box = selectCtrl || el.closest('[role="combobox"], .select-shell, .field, .form-group') || el.parentElement;
        if (box) {
          const sv = box.querySelector(
            '.select__single-value, [class*="singleValue"], [class*="single-value"], ' +
            '.select__multi-value__label, [class*="multiValueLabel"]'
          );
          if (sv) val = norm(sv.innerText || sv.textContent || '');
        }
      }
    }

    let options = [];
    if (tag === 'select') {
      options = Array.from(el.options || []).slice(0, 40).map((o) => norm(o.textContent || o.value)).filter(Boolean);
    }

    let widgetKind = type || tag;
    if (tag === 'select') widgetKind = 'native_select';
    else if (isLocationAuto) widgetKind = 'location_autocomplete';
    else if (isReactSelect) widgetKind = 'react_select';
    else if (role === 'combobox') widgetKind = 'combobox';

    const hasReactProps = Object.keys(el).some((k) => k.startsWith('__reactProps') || k.startsWith('__reactFiber'));

    fields.push({
      ag_idx: myIdx,
      tag,
      role,
      type: type || tag,
      widget_kind: widgetKind,
      has_react_props: hasReactProps,
      name: el.getAttribute('name') || '',
      id: el.id || '',
      autocomplete: el.getAttribute('autocomplete') || '',
      placeholder: el.getAttribute('placeholder') || '',
      data_automation_id: el.getAttribute('data-automation-id') || '',
      label: lbl,
      required: wrapReq,
      visible: vis,
      disabled: Boolean(el.disabled || el.getAttribute('aria-disabled') === 'true'),
      is_empty: !val,
      current_value: type === 'password' ? (val ? '***' : '') : val.slice(0, 120),
      value_length: val.length,
      aria_invalid: el.getAttribute('aria-invalid') === 'true',
      validation_message: el.validationMessage || '',
      options,
    });
  }

  const buttons = [];
  let btnIdx = 0;
  for (const el of allElements) {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (!(tag === 'button' || (tag === 'a' && el.getAttribute('href')) || (tag === 'input' && (type === 'submit' || type === 'button')) || role === 'button')) {
      continue;
    }
    if (!isVisible(el)) continue;
    const text = norm(el.innerText || el.value || el.getAttribute('aria-label') || '');
    if (!text || text.length > 80) continue;
    const myBtn = btnIdx++;
    try { el.setAttribute('data-ag-btn', String(myBtn)); } catch (e) {}
    buttons.push({
      ag_btn: myBtn,
      tag,
      type,
      text,
      id: el.id || '',
      data_automation_id: el.getAttribute('data-automation-id') || '',
      disabled: Boolean(el.disabled || el.getAttribute('aria-disabled') === 'true'),
    });
  }

  const errors = [];
  for (const el of allElements) {
    const role = (el.getAttribute('role') || '').toLowerCase();
    const cls = String(el.className || '').toLowerCase();
    if ((role === 'alert' || cls.includes('error') || cls.includes('invalid') || el.getAttribute('aria-invalid') === 'true') && isVisible(el)) {
      const t = norm(el.innerText || '');
      if (t && t.length <= 240 && !errors.includes(t)) errors.push(t);
    }
  }

  const frameworks = [];
  if (window.__NEXT_DATA__) frameworks.push('nextjs');
  if (document.querySelector('[data-reactroot], #__next') || Object.keys(document.body || {}).some((k) => k.startsWith('__react')) || fields.some((f) => f.has_react_props)) frameworks.push('react');
  if (document.querySelector('[class*="select__control"], [class*="react-select"], .select-shell')) frameworks.push('react_select');
  if (document.querySelector('[data-automation-id]')) frameworks.push('workday_ui');
  if (window.angular || document.querySelector('[ng-app], [ng-version]')) frameworks.push('angular');
  if (window.__VUE__ || document.querySelector('[data-v-app]')) frameworks.push('vue');

  const stepNodes = document.querySelectorAll(
    '[aria-current="step"], [data-automation-id*="progressBarActive" i], .oj-train-button-selected, ' +
    '[class*="stepper"] [class*="active"], [class*="progress"] [class*="active"], [class*="wizard"] [class*="active"]'
  );
  const activeStepLabels = Array.from(stepNodes).map((n) => norm(n.innerText || n.getAttribute('aria-label') || '')).filter(Boolean).slice(0, 4);
  const bodyExcerpt = norm(document.body ? document.body.innerText : '').slice(0, 2500);
  const stepTextMatch = bodyExcerpt.match(/\bstep\s+\d+\s+of\s+\d+\b/i);
  const wizardProgress = activeStepLabels.join(' | ') || (stepTextMatch ? stepTextMatch[0] : '');

  const formEl = document.querySelector('form') || document.querySelector('[role="main"]') || document.body;
  const htmlExcerpt = (formEl ? formEl.outerHTML : '').slice(0, 6000);

  return {
    url: window.location.href,
    title: document.title || '',
    ready_state: document.readyState || '',
    frameworks,
    wizard_progress: wizardProgress,
    fields,
    buttons: buttons.slice(0, 50),
    visible_errors: errors.slice(0, 20),
    has_captcha_widget: Boolean(
      document.querySelector('iframe[src*="recaptcha"], iframe[title*="recaptcha" i], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .cf-turnstile, .g-recaptcha, .h-captcha, altcha-widget')
    ),
    body_text_excerpt: bodyExcerpt,
    form_html_excerpt: htmlExcerpt,
  };
}
"""


class DevToolsMonitor:
    """Attaches to Playwright page + optional Chrome DevTools Protocol (CDP) session for console & network telemetry."""

    def __init__(self, page: Any, ctx: Any = None) -> None:
        self.page = page
        self.console_errors: list[str] = []
        self.page_errors: list[str] = []
        self.failed_requests: list[dict[str, Any]] = []
        self.submit_responses: list[dict[str, Any]] = []
        self.cdp_enabled = False
        self._cdp = None

        on_fn = getattr(page, "on", None)
        if callable(on_fn):
            try:
                on_fn("console", self._on_console)
                on_fn("pageerror", self._on_page_error)
                on_fn("response", self._on_response)
            except Exception:
                pass

        if ctx is not None:
            new_cdp = getattr(ctx, "new_cdp_session", None)
            if callable(new_cdp):
                try:
                    self._cdp = new_cdp(page)
                    self._cdp.send("Runtime.enable")
                    self._cdp.send("Log.enable")
                    self._cdp.send("Network.enable")
                    self.cdp_enabled = True
                except Exception:
                    self.cdp_enabled = False

    def _on_console(self, msg: Any) -> None:
        try:
            mtype = str(getattr(msg, "type", "") or "").lower()
            if mtype in ("error", "assert"):
                txt = str(getattr(msg, "text", "") or "")[:240]
                if txt and len(self.console_errors) < 30:
                    self.console_errors.append(txt)
        except Exception:
            pass

    def _on_page_error(self, err: Any) -> None:
        txt = str(err)[:240]
        if txt and len(self.page_errors) < 20:
            self.page_errors.append(txt)

    def _on_response(self, resp: Any) -> None:
        try:
            status = int(getattr(resp, "status", 0) or 0)
            url = str(getattr(resp, "url", "") or "")
            req = getattr(resp, "request", None)
            method = str(getattr(req, "method", "") or "").upper() if req else ""
            if status >= 400 and len(self.failed_requests) < 30:
                self.failed_requests.append({"status": status, "method": method, "url": url[:180]})
            elif method in ("POST", "PUT") and 200 <= status < 300:
                if any(k in url.lower() for k in ("apply", "application", "submit", "candidate", "posting", "job")):
                    if len(self.submit_responses) < 15:
                        self.submit_responses.append({"status": status, "method": method, "url": url[:180]})
        except Exception:
            pass

    def snapshot(self) -> dict[str, Any]:
        return {
            "cdp_enabled": self.cdp_enabled,
            "console_errors": list(self.console_errors[-10:]),
            "page_errors": list(self.page_errors[-10:]),
            "failed_requests": list(self.failed_requests[-10:]),
            "submit_post_2xx": list(self.submit_responses[-5:]),
        }


def _classify_button(text: str, data_auto: str = "", btn_type: str = "") -> str:
    tl = (text or "").strip().lower()
    dal = (data_auto or "").lower()
    if dal in ("autofillwithresume", "usemylastapplication") or any(
        k in tl for k in ("autofill with resume", "apply with resume", "import resume", "parse resume", "use my last application")
    ):
        return "autofill_resume"
    if dal in ("signinsubmitbutton", "createaccountsubmitbutton") or tl in (
        "sign in", "log in", "login", "create account", "sign up", "register"
    ):
        return "login"
    if dal == "adventurebutton" or tl in ("apply", "apply now", "apply for this job", "i'm interested", "easy apply"):
        return "apply"
    if any(k in tl for k in ("verify code", "verify pin", "confirm code", "confirm identity", "verify email", "send code", "resend code", "submit code")) or tl == "verify":
        return "verify_code"
    if any(k in tl for k in ("submit application", "submit my application", "complete application", "send application")) or (tl == "submit" or btn_type == "submit"):
        return "submit"
    if any(k in tl for k in ("save and continue", "save & continue", "save and next", "save & next", "continue", "next", "proceed", "review")):
        return "next_step"
    return "other"


def inspect_page_state(page: Any, monitor: DevToolsMonitor | None = None) -> dict[str, Any]:
    """Inspect live HTML, Shadow DOM, iframes, JS frameworks, buttons, required gaps, OTP prompts & DevTools errors."""
    targets: list[Any] = [page]
    frames = getattr(page, "frames", None) or []
    for fr in frames:
        if fr is not page and fr not in targets:
            targets.append(fr)

    all_fields: list[dict[str, Any]] = []
    all_buttons: list[dict[str, Any]] = []
    all_errors: list[str] = []
    frameworks: set[str] = set()
    body_parts: list[str] = []
    html_excerpts: list[str] = []
    has_captcha_widget = False
    page_url = str(getattr(page, "url", "") or "")
    page_title = ""
    wizard_progress = ""

    for f_idx, target in enumerate(targets):
        eval_fn = getattr(target, "evaluate", None)
        if callable(eval_fn):
            try:
                snap = eval_fn(DOM_INSPECT_JS)
                if isinstance(snap, dict):
                    if f_idx == 0:
                        page_url = snap.get("url") or page_url
                        page_title = snap.get("title") or ""
                    if snap.get("wizard_progress") and not wizard_progress:
                        wizard_progress = str(snap.get("wizard_progress"))
                    frameworks.update(snap.get("frameworks") or [])
                    has_captcha_widget = has_captcha_widget or bool(snap.get("has_captcha_widget"))
                    if snap.get("body_text_excerpt"):
                        body_parts.append(snap["body_text_excerpt"])
                    if snap.get("form_html_excerpt"):
                        html_excerpts.append(snap["form_html_excerpt"])
                    for fld in snap.get("fields") or []:
                        joined_meta = " ".join(
                            str(fld.get(k) or "") for k in ("name", "id", "label", "placeholder", "autocomplete", "data_automation_id")
                        )
                        fld["frame_index"] = f_idx
                        fld["is_otp_field"] = bool(
                            fld.get("autocomplete", "").lower() == "one-time-code" or OTP_HINT_RE.search(joined_meta)
                        )
                        fld["is_sensitive"] = bool(
                            not fld["is_otp_field"] and (fld.get("type") == "password" or SENSITIVE_HINT_RE.search(joined_meta))
                        )
                        all_fields.append(fld)
                    for btn in snap.get("buttons") or []:
                        btn["frame_index"] = f_idx
                        btn["action_kind"] = _classify_button(
                            btn.get("text", ""), btn.get("data_automation_id", ""), btn.get("type", "")
                        )
                        all_buttons.append(btn)
                    for err in snap.get("visible_errors") or []:
                        if err not in all_errors:
                            all_errors.append(err)
                    continue
            except Exception:
                pass

        # Pure fallback when `evaluate` isn't implemented (e.g. lightweight unit test mocks)
        try:
            txt = target.inner_text("body") or ""
            if txt.strip():
                body_parts.append(txt[:2500])
        except Exception:
            pass

    body_joined = "\n".join(body_parts)
    body_l = body_joined.lower()

    captcha_detected = has_captcha_widget or any(
        k in body_l for k in ("not a robot", "recaptcha", "hcaptcha", "cloudflare turnstile", "verify you are human")
    )
    otp_fields = [f for f in all_fields if f.get("is_otp_field")]
    otp_prompt_detected = bool(otp_fields) or bool(OTP_HINT_RE.search(body_joined))

    password_fields = [f for f in all_fields if f.get("type") == "password" and f.get("visible")]
    non_login_fields = [f for f in all_fields if f.get("type") not in ("password", "checkbox") and not f.get("is_otp_field")]
    login_wall_detected = bool(password_fields) and len(non_login_fields) <= 2
    has_create_account_fields = len(password_fields) >= 2

    # Oracle Recruiting Cloud (Oracle, JPMorgan) / pre-application Email-First Identity Verification gate:
    # shows ONLY an Email input (+ optional consent checkbox) and Next/Send Code/Verify button before any password or form!
    email_inputs = [
        f for f in all_fields
        if f.get("type") == "email"
        or "email" in f"{f.get('name', '')} {f.get('id', '')} {f.get('label', '')}".lower()
    ]
    non_check_fields = [f for f in all_fields if f.get("type") not in ("checkbox", "radio", "file") and not f.get("is_otp_field")]
    email_gate_detected = (
        (not password_fields)
        and (not otp_fields)
        and bool(email_inputs)
        and len(non_check_fields) <= 2
        and any(b["action_kind"] in ("next_step", "verify_code", "submit") for b in all_buttons)
    )

    unanswered_required = []
    seen_req_radios: set[str] = set()
    for f in all_fields:
        if not (f.get("required") and f.get("is_empty") and not f.get("disabled") and not f.get("is_otp_field")):
            continue
        if f.get("type") == "radio" and f.get("name"):
            if f["name"] in seen_req_radios:
                continue
            seen_req_radios.add(f["name"])
        unanswered_required.append(
            {
                "ag_idx": f.get("ag_idx"),
                "label": f.get("label") or f.get("name") or f.get("id") or f.get("type"),
                "name": f.get("name", ""),
                "type": f.get("type", ""),
                "widget_kind": f.get("widget_kind", f.get("type", "")),
                "is_sensitive": f.get("is_sensitive", False),
                "options": f.get("options", [])[:15],
            }
        )

    return {
        "captured_at": dt.datetime.now().isoformat(timespec="seconds"),
        "url": page_url,
        "title": page_title,
        "frame_count": len(targets),
        "frameworks": sorted(frameworks),
        "field_count": len(all_fields),
        "fields": all_fields,
        "unanswered_required": unanswered_required,
        "buttons": all_buttons,
        "apply_buttons": [b for b in all_buttons if b["action_kind"] == "apply"],
        "autofill_resume_buttons": [b for b in all_buttons if b["action_kind"] == "autofill_resume"],
        "login_buttons": [b for b in all_buttons if b["action_kind"] == "login"],
        "next_step_buttons": [b for b in all_buttons if b["action_kind"] == "next_step"],
        "verify_code_buttons": [b for b in all_buttons if b["action_kind"] == "verify_code"],
        "submit_buttons": [b for b in all_buttons if b["action_kind"] == "submit"],
        "visible_errors": all_errors,
        "wizard_progress": wizard_progress,
        "captcha_detected": captcha_detected,
        "login_wall_detected": login_wall_detected,
        "has_create_account_fields": has_create_account_fields,
        "email_gate_detected": email_gate_detected,
        "otp_prompt_detected": otp_prompt_detected,
        "otp_fields": otp_fields,
        "devtools": monitor.snapshot() if monitor else {"cdp_enabled": False},
        "form_html_excerpt": html_excerpts[0][:4000] if html_excerpts else "",
    }


def save_dom_snapshot(state: dict[str, Any], out_path: pathlib.Path) -> str:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    return str(out_path)


def inspect_url_live(url: str, *, out_path: pathlib.Path | None = None, headless: bool = False) -> dict[str, Any]:
    """Open a live URL in isolated Chrome with CDP enabled, inspect HTML/JS/fields/buttons, and save snapshot."""
    from playwright.sync_api import sync_playwright

    ISOLATED_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_CHROME_PROFILE),
                channel="chrome",
                headless=headless,
                viewport={"width": 1400, "height": 900},
            )
        except Exception:
            ctx = pw.chromium.launch_persistent_context(
                user_data_dir=str(ISOLATED_CHROME_PROFILE),
                headless=headless,
                viewport={"width": 1400, "height": 900},
            )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        monitor = DevToolsMonitor(page, ctx)
        page.goto(url, wait_until="domcontentloaded", timeout=25000)
        time.sleep(2.5)
        state = inspect_page_state(page, monitor)
        ctx.close()

    if out_path is not None:
        save_dom_snapshot(state, out_path)
    return state


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect a live job application URL via Chrome DevTools (CDP) & DOM/JS walker.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", type=pathlib.Path, default=None)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()

    out = args.out
    if out is None:
        slug = re.sub(r"[^a-z0-9]+", "_", (urllib.parse.urlparse(args.url).netloc or "site").lower()).strip("_")[:30]
        out = DEFAULT_SNAPSHOT_DIR / f"inspect_{slug}.json"
    state = inspect_url_live(args.url, out_path=out, headless=args.headless)
    summary = {
        "url": state["url"],
        "title": state["title"],
        "frameworks": state["frameworks"],
        "field_count": state["field_count"],
        "unanswered_required_count": len(state["unanswered_required"]),
        "captcha_detected": state["captcha_detected"],
        "login_wall_detected": state["login_wall_detected"],
        "otp_prompt_detected": state["otp_prompt_detected"],
        "submit_buttons": [b["text"] for b in state["submit_buttons"]],
        "snapshot_saved": str(out),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
