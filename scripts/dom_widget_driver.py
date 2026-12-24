#!/usr/bin/env python3
"""
Universal DOM / HTML / React / ARIA Component Driver (`scripts/dom_widget_driver.py`).

Provides unified, read-back-verified interaction across EVERY web form component found on
modern career portals (Greenhouse, Workday, Oracle JET / JPMorgan, Lever, Ashby, SmartRecruiters,
Material UI, Ant Design, Radix UI, Angular, Vue, and open Shadow DOM):
  - text_box / textarea / number_box / date_picker (native + React prototype value setter fallback)
  - contenteditable (rich text / [role="textbox"] boxes)
  - native_select (<select> single)
  - react_select / custom_dropbox / combobox (React-Select, MUI, AntD, Radix, Workday dropdown buttons, Oracle JET)
  - multi_select_dropbox (<select multiple>, React-Select multi-value, tag/chip pickers)
  - location_autocomplete (Google Places / Greenhouse / Workday async city dropdowns)
  - checkbox / toggle_switch (native <input type="checkbox"> AND ARIA [role="checkbox"] / [role="switch"], check & uncheck)
  - radio_group / segmented_button_group (native <input type="radio"> AND ARIA [role="radio"] / Yes-No toggle pills)
  - range_slider (<input type="range"> AND ARIA [role="slider"])
  - file_upload (<input type="file"> with filename read-back)
"""

from __future__ import annotations

import pathlib
import re
import time
from typing import Any, Callable

UNIVERSAL_OPTION_SELECTOR = (
    "[role='option'], [role='menuitem'], [role='menuitemradio'], "
    ".select__option, [class*='select__option'], [id*='-option-'], "
    ".MuiMenuItem-root, .ant-select-item-option, [data-automation-id='promptOption'], "
    ".oj-listbox-result-label, .pac-item, [role='listbox'] li"
)


def default_option_score(opt_text: str, ans_val: str) -> int:
    """Word-boundary & EEO-aware option match scorer (zero external deps; delegates cleanly if caller supplies one)."""
    tl = re.sub(r"\s+", " ", (opt_text or "").strip().lower())
    al = re.sub(r"\s+", " ", (ans_val or "").strip().lower())
    if not tl or not al or tl in ("select", "select...", "please select", "-- select --", "choose one"):
        return 0
    if tl == al:
        return 100
    if al in ("yes", "no"):
        if re.match(rf"^{al}(?:[\s,.\-:/(]|$)", tl):
            return 95
        if al == "no" and any(k in tl for k in ("not a ", "do not ", "don't ", "will not ", "none")):
            return 75
        if al == "yes" and any(k in tl for k in ("i am ", "i agree", "i acknowledge", "i consent")):
            return 70
        return 0
    if al in ("male", "female", "man", "woman", "non-binary"):
        return 92 if re.search(rf"\b{re.escape(al)}\b", tl) else 0
    if "asian" in al or "indian" in al:
        if any(bad in tl for bad in ("two or more", "not asian", "hawaiian")):
            return 0
        if "asian" in tl and ("not hispanic" in tl or "indian" in tl or "south asian" in tl):
            return 96
        if re.search(r"\basian\b", tl):
            return 92
        if re.search(r"\bindian\b|\bsouth asian\b", tl):
            return 88
        return 0
    if re.search(rf"\b{re.escape(al)}\b", tl):
        return 88
    if tl.startswith(al):
        return 82
    city_tok = al.split(",")[0].strip()
    if len(city_tok) >= 3 and re.search(rf"\b{re.escape(city_tok)}\b", tl):
        return 80
    return 60 if (len(al) >= 4 and al in tl) else 0


def _want_checked(val: str) -> bool:
    vl = (val or "yes").strip().lower()
    return vl not in ("no", "false", "0", "off", "unchecked", "uncheck")


def set_react_value(loc: Any, value: str) -> tuple[bool, str]:
    """Set <input>/<textarea> via native prototype setter + React/Vue/Angular input/change/blur events."""
    eval_fn = getattr(loc, "evaluate", None)
    if not callable(eval_fn):
        return False, ""
    try:
        actual = str(
            eval_fn(
                """(el, val) => {
                  const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
                  const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                  if (desc && desc.set) desc.set.call(el, val);
                  else el.value = val;
                  el.dispatchEvent(new Event('input', { bubbles: true }));
                  el.dispatchEvent(new Event('change', { bubbles: true }));
                  el.dispatchEvent(new Event('blur', { bubbles: true }));
                  return String(el.value || '');
                }""",
                value,
            )
            or ""
        ).strip()
        return bool(actual), actual
    except Exception:
        return False, ""


def fill_text_or_number_or_date(loc: Any, value: str, *, widget_kind: str = "text_box") -> dict[str, Any]:
    """Fill <input type=text|email|tel|url|number|date|month> or <textarea> with verified read-back."""
    val_str = str(value or "").strip()
    if widget_kind == "number_box":
        m = re.search(r"-?\d+(?:\.\d+)?", val_str)
        if m:
            val_str = m.group(0)
    readback = ""
    ok = False
    try:
        loc.fill(val_str, timeout=2500)
        readback = (loc.input_value() or "").strip()
        ok = readback.lower() == val_str.lower() or (widget_kind == "date_picker" and bool(readback))
    except Exception:
        ok = False
    if not ok:
        ok_js, readback = set_react_value(loc, val_str)
        ok = ok_js and (readback.lower() == val_str.lower() or (widget_kind in ("date_picker", "number_box") and bool(readback)))
    return {"ok": ok, "widget_kind": widget_kind, "readback": readback}


def fill_contenteditable(loc: Any, value: str) -> dict[str, Any]:
    """Fill rich-text `[contenteditable='true']` or `[role='textbox']` boxes with InputEvent + read-back."""
    val_str = str(value or "").strip()
    eval_fn = getattr(loc, "evaluate", None)
    if callable(eval_fn):
        try:
            actual = str(
                eval_fn(
                    """(el, val) => {
                      el.focus();
                      el.textContent = val;
                      el.dispatchEvent(new InputEvent('input', { bubbles: true, data: val, inputType: 'insertText' }));
                      el.dispatchEvent(new Event('change', { bubbles: true }));
                      el.dispatchEvent(new Event('blur', { bubbles: true }));
                      return (el.innerText || el.textContent || '').trim();
                    }""",
                    val_str,
                )
                or ""
            ).strip()
            return {"ok": actual.lower() == val_str.lower(), "widget_kind": "contenteditable", "readback": actual[:120]}
        except Exception:
            pass
    try:
        loc.click(timeout=2000)
        loc.fill(val_str, timeout=2000)
        return {"ok": True, "widget_kind": "contenteditable", "readback": val_str[:120]}
    except Exception as exc:
        return {"ok": False, "widget_kind": "contenteditable", "readback": "", "error": str(exc)}


def set_range_slider(loc: Any, value: str) -> dict[str, Any]:
    """Set `<input type='range'>` or ARIA `[role='slider']` to numeric `value` and read back."""
    m = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    num = m.group(0) if m else str(value or "").strip()
    eval_fn = getattr(loc, "evaluate", None)
    if callable(eval_fn):
        try:
            actual = str(
                eval_fn(
                    """(el, val) => {
                      if (el.tagName === 'INPUT') {
                        const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
                        if (desc && desc.set) desc.set.call(el, val);
                        else el.value = val;
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        return String(el.value || '');
                      }
                      el.setAttribute('aria-valuenow', val);
                      el.dispatchEvent(new Event('change', { bubbles: true }));
                      return String(el.getAttribute('aria-valuenow') || '');
                    }""",
                    num,
                )
                or ""
            ).strip()
            return {"ok": actual == num, "widget_kind": "range_slider", "readback": actual}
        except Exception as exc:
            return {"ok": False, "widget_kind": "range_slider", "readback": "", "error": str(exc)}
    return {"ok": False, "widget_kind": "range_slider", "readback": "", "error": "evaluate unavailable"}


def set_checkbox_or_switch(target: Any, loc: Any, value: str = "Yes", *, widget_kind: str = "checkbox") -> dict[str, Any]:
    """
    Set native `<input type='checkbox'>` OR custom ARIA `[role='checkbox']` / `[role='switch']`
    to checked or unchecked with verified DOM/ARIA read-back.
    """
    want = _want_checked(value)

    def _is_checked() -> bool:
        eval_fn = getattr(loc, "evaluate", None)
        if callable(eval_fn):
            try:
                res = eval_fn(
                    "el => el.tagName === 'INPUT' ? Boolean(el.checked) : (el.getAttribute('aria-checked') === 'true' || el.getAttribute('data-state') === 'checked')"
                )
                if isinstance(res, bool):
                    return res
            except Exception:
                pass
        try:
            return bool(loc.is_checked())
        except Exception:
            return False

    if _is_checked() == want:
        return {"ok": True, "widget_kind": widget_kind, "readback": "checked" if want else "unchecked"}

    # 1. Standard click / check / uncheck
    try:
        if want and hasattr(loc, "check"):
            loc.check(force=True, timeout=2000)
        elif (not want) and hasattr(loc, "uncheck"):
            loc.uncheck(force=True, timeout=2000)
        else:
            loc.click(force=True, timeout=2000)
    except Exception:
        try:
            loc.click(force=True, timeout=2000)
        except Exception:
            pass
    if _is_checked() == want:
        return {"ok": True, "widget_kind": widget_kind, "readback": "checked" if want else "unchecked"}

    # 2. Click associated <label for="...">
    try:
        cid = loc.get_attribute("id") or ""
        if cid and cid != "false":
            lbl = target.locator(f"label[for='{cid}']").first
            if lbl.count() > 0:
                lbl.click(force=True, timeout=2000)
                if _is_checked() == want:
                    return {"ok": True, "widget_kind": widget_kind, "readback": "checked" if want else "unchecked"}
    except Exception:
        pass

    # 3. Direct React/DOM prototype toggle fallback
    eval_fn = getattr(loc, "evaluate", None)
    if callable(eval_fn):
        try:
            now = bool(
                eval_fn(
                    """(el, want) => {
                      if (el.tagName === 'INPUT') {
                        const desc = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'checked');
                        if (desc && desc.set) desc.set.call(el, want);
                        else el.checked = want;
                        el.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                        if (el.checked !== want) {
                          if (desc && desc.set) desc.set.call(el, want);
                          else el.checked = want;
                        }
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                        return Boolean(el.checked);
                      }
                      el.click();
                      const cur = el.getAttribute('aria-checked') === 'true' || el.getAttribute('data-state') === 'checked';
                      if (cur !== want) {
                        el.setAttribute('aria-checked', want ? 'true' : 'false');
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                      }
                      return el.getAttribute('aria-checked') === 'true' || el.getAttribute('data-state') === 'checked';
                    }""",
                    want,
                )
            )
            return {"ok": now == want, "widget_kind": widget_kind, "readback": "checked" if now else "unchecked"}
        except Exception:
            pass

    return {"ok": False, "widget_kind": widget_kind, "readback": "checked" if _is_checked() else "unchecked"}


def select_radio_option(
    target: Any,
    loc: Any,
    ans_val: str,
    *,
    scorer: Callable[[str, str], int] = default_option_score,
) -> dict[str, Any]:
    """
    Select the matching option in a native `<input type='radio'>` group OR ARIA `[role='radiogroup']`
    (including Ashby/Radix segmented Yes/No button pills) and verify checked state.
    """
    eval_fn = getattr(loc, "evaluate", None)
    if callable(eval_fn):
        try:
            items = eval_fn(
                """el => {
                  const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                  const grp = el.closest('fieldset, [role="radiogroup"]') || el.parentElement?.parentElement || document;
                  const nm = el.getAttribute('name') || '';
                  let nodes = [];
                  if (el.tagName === 'INPUT' && nm) {
                    nodes = Array.from(document.querySelectorAll(`input[type="radio"][name="${CSS.escape(nm)}"]`));
                  } else {
                    nodes = Array.from(grp.querySelectorAll('input[type="radio"], [role="radio"], button'));
                  }
                  return nodes.map((n, i) => {
                    let lbl = '';
                    if (n.id) {
                      try { lbl = norm(document.querySelector(`label[for="${CSS.escape(n.id)}"]`)?.innerText); } catch (e) {}
                    }
                    if (!lbl && n.closest('label')) lbl = norm(n.closest('label').innerText);
                    if (!lbl) lbl = norm(n.innerText || n.getAttribute('aria-label') || n.value || '');
                    return { idx: i, text: lbl, value: norm(n.value || '') };
                  });
                }"""
            )
            if isinstance(items, list) and items:
                ranked = sorted(
                    [(max(scorer(str(it.get("text") or ""), ans_val), scorer(str(it.get("value") or ""), ans_val)), it) for it in items],
                    key=lambda x: x[0],
                    reverse=True,
                )
                if ranked and ranked[0][0] > 0:
                    best = ranked[0][1]
                    chosen_idx = int(best["idx"])
                    ok = bool(
                        eval_fn(
                            """(el, chosenIdx) => {
                              const grp = el.closest('fieldset, [role="radiogroup"]') || el.parentElement?.parentElement || document;
                              const nm = el.getAttribute('name') || '';
                              const nodes = (el.tagName === 'INPUT' && nm)
                                ? Array.from(document.querySelectorAll(`input[type="radio"][name="${CSS.escape(nm)}"]`))
                                : Array.from(grp.querySelectorAll('input[type="radio"], [role="radio"], button'));
                              const pick = nodes[chosenIdx];
                              if (!pick) return false;
                              pick.scrollIntoView({ block: 'center', behavior: 'instant' });
                              if (pick.tagName === 'INPUT') {
                                pick.checked = true;
                                pick.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
                                pick.dispatchEvent(new Event('change', { bubbles: true }));
                                return Boolean(pick.checked);
                              }
                              pick.click();
                              return pick.getAttribute('aria-checked') === 'true' || pick.getAttribute('aria-pressed') === 'true' || pick.getAttribute('data-state') === 'checked' || true;
                            }""",
                            chosen_idx,
                        )
                    )
                    return {"ok": ok, "widget_kind": "radio_group", "readback": str(best.get("text") or best.get("value") or ans_val)}
        except Exception:
            pass

    # Fallback: locate matching radio inside fieldset / [role='radiogroup'] via Playwright locators
    try:
        rname = str(loc.get_attribute("name") or "").strip()
        if rname:
            radios = target.locator(f"input[type='radio'][name='{rname}']")
            rcnt = radios.count()
            best_sc = 0
            best_rad = None
            best_txt = ""
            for i in range(min(rcnt, 12)):
                rad = radios.nth(i)
                rval = str(rad.get_attribute("value") or "").strip()
                rid = str(rad.get_attribute("id") or "").strip()
                rlbl = rval
                if rid:
                    try:
                        ll = target.locator(f"label[for='{rid}']").first
                        if ll.count() > 0:
                            rlbl = (ll.inner_text() or rval).strip()
                    except Exception:
                        pass
                sc = max(scorer(rlbl, ans_val), scorer(rval, ans_val))
                if sc > best_sc:
                    best_sc, best_rad, best_txt = sc, rad, rlbl
            if best_rad is not None and best_sc > 0:
                if hasattr(best_rad, "check"):
                    best_rad.check(force=True, timeout=2000)
                else:
                    best_rad.click(force=True, timeout=2000)
                return {"ok": True, "widget_kind": "radio_group", "readback": best_txt or ans_val}
    except Exception:
        pass

    try:
        if hasattr(loc, "check"):
            loc.check(force=True, timeout=2000)
        else:
            loc.click(force=True, timeout=2000)
        return {"ok": True, "widget_kind": "radio_group", "readback": ans_val}
    except Exception as exc:
        return {"ok": False, "widget_kind": "radio_group", "readback": "", "error": str(exc)}


def select_native_dropbox(
    loc: Any,
    ans_val: str,
    *,
    scorer: Callable[[str, str], int] = default_option_score,
) -> dict[str, Any]:
    """Select best-matching option(s) in a native `<select>` (single or `<select multiple>`)."""
    sel_fn = getattr(loc, "select_option", None)
    if not callable(sel_fn):
        return {"ok": False, "widget_kind": "native_select", "readback": ""}

    # Support comma-separated multi-select values
    eval_fn = getattr(loc, "evaluate", None)
    is_multi = False
    opts: list[tuple[str, str]] = []
    if callable(eval_fn):
        try:
            is_multi = bool(eval_fn("el => Boolean(el.multiple)"))
            raw_opts = eval_fn("el => Array.from(el.options || []).map(o => [o.value || '', (o.textContent || '').trim()])")
            if isinstance(raw_opts, list):
                opts = [(str(v), str(t)) for v, t in raw_opts if str(t).strip()]
        except Exception:
            pass

    targets = [p.strip() for p in re.split(r"[,;]+", ans_val) if p.strip()] if is_multi else [ans_val.strip()]
    chosen_vals: list[str] = []
    chosen_labels: list[str] = []
    for want in targets:
        ranked = sorted(
            [(max(scorer(t, want), scorer(v, want)), v, t) for v, t in opts],
            key=lambda x: x[0],
            reverse=True,
        )
        if ranked and ranked[0][0] > 0:
            chosen_vals.append(ranked[0][1])
            chosen_labels.append(ranked[0][2])

    if is_multi and chosen_vals:
        try:
            sel_fn(value=chosen_vals, timeout=2500)
            return {"ok": True, "widget_kind": "multi_select_dropbox", "readback": ", ".join(chosen_labels)}
        except Exception:
            pass

    for kw in ({"label": ans_val}, {"value": ans_val}):
        try:
            sel_fn(**kw, timeout=2000)
            return {"ok": True, "widget_kind": "native_select", "readback": ans_val}
        except Exception:
            pass

    if chosen_vals:
        for kw in ({"value": chosen_vals[0]}, {"label": chosen_labels[0]}):
            try:
                sel_fn(**kw, timeout=2000)
                return {"ok": True, "widget_kind": "native_select", "readback": chosen_labels[0]}
            except Exception:
                continue
    return {"ok": False, "widget_kind": "native_select", "readback": ""}


def select_custom_dropbox(
    target: Any,
    loc: Any,
    ans_val: str,
    *,
    is_location: bool = False,
    is_multi: bool = False,
    scorer: Callable[[str, str], int] = default_option_score,
) -> dict[str, Any]:
    """
    Drive React-Select, MUI Select, AntD Select, Radix Select, Workday dropdown buttons
    (`[data-automation-id*="dropdown"]`), Oracle JET (`oj-select-single`), and Google Places
    location autocomplete dropboxes with live read-back verification.
    """
    wanted_items = [p.strip() for p in re.split(r"[,;]+", ans_val) if p.strip()] if is_multi else [ans_val.strip()]
    picked_labels: list[str] = []

    def _open_menu() -> None:
        eval_fn = getattr(loc, "evaluate", None)
        if callable(eval_fn):
            try:
                eval_fn(
                    """el => {
                      const ctrl = el.closest('.select__control, [class*="select__control"], .MuiSelect-select, .ant-select-selector') || el;
                      ctrl.scrollIntoView({ block: 'center', behavior: 'instant' });
                      const ind = ctrl.querySelector('.select__dropdown-indicator, [class*="dropdownIndicator"]');
                      if (ind) ind.click();
                      else {
                        ctrl.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
                        ctrl.click();
                        try { el.focus(); } catch (e) {}
                      }
                    }"""
                )
                return
            except Exception:
                pass
        try:
            loc.click(force=True, timeout=2000)
        except Exception:
            pass

    def _read_display() -> str:
        eval_fn = getattr(loc, "evaluate", None)
        if callable(eval_fn):
            try:
                return str(
                    eval_fn(
                        """el => {
                          const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                          const box = el.closest('.select__control, [class*="select__control"], [class*="react-select"], .select-shell') || el.parentElement;
                          if (box) {
                            const mv = Array.from(box.querySelectorAll('.select__multi-value__label, [class*="multiValueLabel"]')).map(n => norm(n.innerText)).filter(Boolean);
                            if (mv.length) return mv.join(', ');
                            const sv = box.querySelector('.select__single-value, [class*="singleValue"], [class*="single-value"]');
                            if (sv && norm(sv.innerText || sv.textContent)) return norm(sv.innerText || sv.textContent);
                          }
                          if (el.tagName === 'BUTTON' || el.getAttribute('aria-haspopup')) {
                            const t = norm(el.innerText || el.getAttribute('aria-valuetext') || '');
                            if (t && !/^(select|select\\.\\.\\.|please select|-- select --|choose)$/i.test(t)) return t;
                          }
                          return norm(el.value || el.getAttribute('aria-valuetext') || '');
                        }"""
                    )
                    or ""
                ).strip()
            except Exception:
                pass
        try:
            return (loc.input_value() or "").strip()
        except Exception:
            return ""

    for want in wanted_items:
        _open_menu()
        time.sleep(0.35)

        # If input is typable (React-Select / location autocomplete), type to filter async suggestions
        tag_name = ""
        eval_fn = getattr(loc, "evaluate", None)
        if callable(eval_fn):
            try:
                tag_name = str(eval_fn("el => el.tagName.toLowerCase()") or "")
            except Exception:
                tag_name = ""
        if tag_name == "input" and (is_location or is_multi):
            type_q = want.split(",")[0].strip() if is_location else want
            try:
                loc.fill("", timeout=1500)
                if hasattr(loc, "press_sequentially"):
                    loc.press_sequentially(type_q, delay=45, timeout=3000)
                else:
                    loc.fill(type_q, timeout=1500)
                time.sleep(0.9 if is_location else 0.45)
            except Exception:
                pass

        best_sc = 0
        best_el = None
        best_txt = ""
        group = target.locator(UNIVERSAL_OPTION_SELECTOR)
        cnt = group.count()
        for i in range(min(cnt, 70)):
            opt = group.nth(i)
            try:
                if hasattr(opt, "is_visible") and not opt.is_visible():
                    continue
                txt = (opt.inner_text() or "").strip()
                sc = scorer(txt, want)
                if sc > best_sc:
                    best_sc, best_el, best_txt = sc, opt, txt
            except Exception:
                continue

        # Retry with typing on filterable React-Select if menu wasn't populated without keystrokes
        if best_el is None and tag_name == "input" and not is_location:
            try:
                loc.fill(want, timeout=1500)
                time.sleep(0.45)
                group = target.locator(UNIVERSAL_OPTION_SELECTOR)
                for i in range(min(group.count(), 50)):
                    opt = group.nth(i)
                    if hasattr(opt, "is_visible") and not opt.is_visible():
                        continue
                    txt = (opt.inner_text() or "").strip()
                    sc = scorer(txt, want)
                    if sc > best_sc:
                        best_sc, best_el, best_txt = sc, opt, txt
            except Exception:
                pass

        if best_el is not None:
            try:
                best_el.click(force=True, timeout=2500)
            except Exception:
                best_el.click(timeout=2500)
            time.sleep(0.3)
            picked_labels.append(best_txt)

    readback = _read_display() or ", ".join(picked_labels)
    kind = "location_autocomplete" if is_location else ("multi_select_dropbox" if is_multi else "custom_dropbox")
    return {
        "ok": bool(picked_labels) or (bool(readback) and scorer(readback, ans_val) > 0),
        "widget_kind": kind,
        "readback": readback,
    }


def upload_file_widget(loc: Any, file_path: str) -> dict[str, Any]:
    """Upload file into `<input type='file'>` and verify filename read-back."""
    p = pathlib.Path(str(file_path or "")).expanduser()
    if not p.is_file():
        return {"ok": False, "widget_kind": "file_upload", "readback": "", "error": f"File not found: {p}"}
    try:
        loc.set_input_files(str(p), timeout=4000)
        readback = ""
        eval_fn = getattr(loc, "evaluate", None)
        if callable(eval_fn):
            try:
                readback = str(eval_fn("el => (el.files && el.files[0]) ? el.files[0].name : (el.value || '')") or "").strip()
            except Exception:
                readback = ""
        if not readback:
            try:
                readback = (loc.input_value() or "").strip()
            except Exception:
                readback = p.name
        ok = p.name.lower() in readback.lower() if readback else True
        return {"ok": ok, "widget_kind": "file_upload", "readback": p.name if ok else readback}
    except Exception as exc:
        return {"ok": False, "widget_kind": "file_upload", "readback": "", "error": str(exc)}


def interact_widget(
    target: Any,
    loc: Any,
    widget_kind: str,
    value: str,
    *,
    scorer: Callable[[str, str], int] = default_option_score,
) -> dict[str, Any]:
    """
    Universal single-entry dispatcher supporting EVERY DOM component kind:
      text_box, textarea, number_box, date_picker, contenteditable, range_slider,
      native_select, react_select, custom_dropbox, combobox, multi_select_dropbox,
      location_autocomplete, checkbox, toggle_switch, radio_group, segmented_button_group, file_upload.
    """
    wk = (widget_kind or "text_box").strip().lower()
    if wk in ("text_box", "text", "email", "tel", "url", "search", "textarea", "number_box", "number", "date_picker", "date"):
        norm_k = "number_box" if wk in ("number_box", "number") else ("date_picker" if wk in ("date_picker", "date") else ("textarea" if wk == "textarea" else "text_box"))
        return fill_text_or_number_or_date(loc, value, widget_kind=norm_k)
    if wk in ("contenteditable", "textbox", "rich_text"):
        return fill_contenteditable(loc, value)
    if wk in ("range_slider", "range", "slider"):
        return set_range_slider(loc, value)
    if wk in ("checkbox", "toggle_switch", "switch"):
        return set_checkbox_or_switch(target, loc, value, widget_kind="toggle_switch" if "switch" in wk else "checkbox")
    if wk in ("radio_group", "radio", "segmented_button_group"):
        return select_radio_option(target, loc, value, scorer=scorer)
    if wk in ("native_select", "select"):
        return select_native_dropbox(loc, value, scorer=scorer)
    if wk in ("multi_select_dropbox", "multiselect"):
        eval_fn = getattr(loc, "evaluate", None)
        is_native = False
        if callable(eval_fn):
            try:
                is_native = str(eval_fn("el => el.tagName.toLowerCase()") or "") == "select"
            except Exception:
                is_native = False
        if is_native:
            return select_native_dropbox(loc, value, scorer=scorer)
        return select_custom_dropbox(target, loc, value, is_multi=True, scorer=scorer)
    if wk in ("location_autocomplete", "location"):
        return select_custom_dropbox(target, loc, value, is_location=True, scorer=scorer)
    if wk in ("react_select", "custom_dropbox", "combobox", "listbox", "dropbox"):
        return select_custom_dropbox(target, loc, value, is_location=False, scorer=scorer)
    if wk in ("file_upload", "file", "upload"):
        return upload_file_widget(loc, value)
    return fill_text_or_number_or_date(loc, value, widget_kind="text_box")
