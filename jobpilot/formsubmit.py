"""Guarded cloud form submission (opt-in, OFF by default).

Unlike the local assisted-fill flow (which never submits), this module can
press a real submit button on an employer's public application form during
an unattended cloud run — but only inside a tight safety envelope:

  * Setting `form_autosubmit_enabled` must be "true" AND the daily cap
    (`form_daily_cap`, default 3) must not be reached.
  * CAPTCHA / login / account walls / verification steps abort the attempt
    (detected via formfill.detect_blockers — never bypassed).
  * Any REQUIRED field we cannot map to a confirmed profile fact aborts
    (dropdowns always count as unmappable — a human decision).
  * Exactly one unambiguous submit control must exist.
  * Success requires visible confirmation text after submit; an
    unverified submit is reported as NOT submitted (the handoff stays).
  * Before/after screenshots are saved as evidence next to the draft.

Field filling itself reuses formfill.fill_page (confirmed facts only,
never overwrites entered values, sensitive fields left blank).
"""
import re
from pathlib import Path

from . import formfill

_CONFIRM_RE = re.compile(
    r"(thank you|application (has been )?(received|submitted)|successfully submitted|"
    r"we have received your application|application complete|your application has been sent)",
    re.I)
_SENSITIVE_REQUIRED = ("password", "date of birth", "salary", "work authori",
                       "right to work", "national id", "passport", "bank account",
                       "kra pin", "pin number", "expected salary")

_COLLECT_REQUIRED_JS = """() => Array.from(document.querySelectorAll('input, textarea, select')).map((el, i) => {
  let label = '';
  if (el.labels && el.labels[0]) label += el.labels[0].innerText + ' ';
  if (el.getAttribute('aria-label')) label += el.getAttribute('aria-label') + ' ';
  if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) label += l.innerText; }
  return {i, tag: el.tagName.toLowerCase(), type: (el.type || '').toLowerCase(),
          name: el.name || '', id: el.id || '', autocomplete: el.autocomplete || '',
          placeholder: el.placeholder || '', value: el.value || '',
          required: !!(el.required || el.getAttribute('aria-required') === 'true'),
          label: label.trim()};
})"""


def enabled(settings):
    return str((settings or {}).get("form_autosubmit_enabled") or "").strip().lower() == "true"


def daily_cap(settings):
    try:
        return max(0, int(str((settings or {}).get("form_daily_cap") or "3").strip() or 3))
    except Exception:
        return 3


def daily_form_count():
    """Cloud form submissions already recorded today (UTC date of event)."""
    try:
        from . import db
        r = db.row("SELECT COUNT(*) c FROM app_events WHERE event='Submitted via cloud form-fill' "
                   "AND substr(created_at,1,10)=?", (db.now_iso()[:10],))
        return int((r or {}).get("c") or 0)
    except Exception:
        return 0


def required_unmapped(fields, profile, application):
    """Labels of REQUIRED fields we would leave blank (or that are sensitive
    questions a form-fill must never answer). Pure helper — unit tested."""
    bad = []
    for f in fields or []:
        if not f.get("required"):
            continue
        if (f.get("type") or "text").lower() in formfill._SKIP_TYPES:
            continue
        if (f.get("value") or "").strip():
            continue
        hay = formfill._haystack(f)
        label = f.get("label") or f.get("name") or f.get("id") or f.get("tag") or "required field"
        if any(s in hay for s in _SENSITIVE_REQUIRED):
            bad.append(label)
            continue
        if formfill.field_value(f, profile, application) is None:
            bad.append(label)
    return bad


def _launch_headless(pw, settings):
    """Headless launch cascade: settings path → bundled Chromium → system browser."""
    attempts = []
    override = ((settings or {}).get("form_browser_path") or "").strip()
    if override:
        attempts.append({"headless": True, "executable_path": override})
    if formfill._playwright_browser_present():
        attempts.append({"headless": True})
    sys_path = formfill.detect_system_browser()
    if sys_path:
        attempts.append({"headless": True, "executable_path": sys_path})
    if not attempts:
        attempts.append({"headless": True})
    last = None
    for kw in attempts:
        try:
            return pw.chromium.launch(**kw)
        except Exception as e:
            last = e
    raise last if last else RuntimeError("no browser available")


def attempt(job, profile, application, settings, cv_path=""):
    """Try ONE guarded form submission. Returns (ok, reason, evidence_path)."""
    if not enabled(settings):
        return False, "cloud form-submit is disabled in Settings", ""
    if daily_form_count() >= daily_cap(settings):
        return False, f"daily cloud form-submit cap reached ({daily_cap(settings)})", ""
    # Defense in depth (the cloud caller checks too): never auto-submit a
    # form for an employer+position this profile already sent, whatever
    # channel the first submission used.
    _dup = None
    try:
        from . import agent as _agent
        _dup = _agent._find_sent_duplicate_by_company(
            job.get("company") or "", job.get("title") or "",
            location=job.get("location") or "",
            exclude_app_id=(application or {}).get("id") or "")
    except Exception:
        _dup = None
    if _dup:
        return False, (f"duplicate: same employer + position already submitted "
                       f"(application {_dup.get('id','')})"), ""
    url = (job.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return False, "no usable posting URL", ""
    if not formfill.available():
        return False, "Playwright is not installed on this runner (see workflow JOBPILOT_FORM_SUBMIT)", ""
    from . import db
    app_id = (application or {}).get("id") or "form"
    shot_dir = Path(db.GENERATED_DIR)
    try:
        shot_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    before_shot = str(shot_dir / f"form-{app_id}-before.png")
    after_shot = str(shot_dir / f"form-{app_id}-after.png")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = _launch_headless(pw, settings)
            try:
                page = browser.new_page()
                page.goto(url, timeout=30000, wait_until="domcontentloaded")
                try:
                    page.wait_for_timeout(2500)
                except Exception:
                    pass
                try:
                    body0 = page.inner_text("body")[:20000]
                except Exception:
                    body0 = ""
                try:
                    html0 = page.content()[:60000]
                except Exception:
                    html0 = ""
                blockers = formfill.detect_blockers(body0 + "\n" + html0)
                if blockers:
                    return False, "blocked: " + "; ".join(blockers[:2]), ""
                # Required-field safety BEFORE filling anything we can't complete.
                try:
                    fields = page.evaluate(_COLLECT_REQUIRED_JS)
                except Exception:
                    fields = []
                unmapped = required_unmapped(fields, profile, application)
                if unmapped:
                    return False, ("required field(s) cannot be safely completed: "
                                   + ", ".join(unmapped[:3])), ""
                filled = formfill.fill_page(page, profile, application,
                                            cv_path=cv_path or None)
                if filled.get("blockers"):
                    return False, "blocked after fill: " + "; ".join(filled["blockers"][:2]), ""
                done = [str(x).lower() for x in (filled.get("filled") or [])]
                if not any("mail" in x or "name" in x for x in done):
                    return False, "identity fields could not be filled confidently", ""
                # Exactly one unambiguous submit control.
                submit_loc = page.locator(
                    "button[type='submit'], input[type='submit'], "
                    "button:has-text('Submit application'), button:has-text('Send application')")
                if submit_loc.count() != 1:
                    return False, f"submit control not unambiguous (found {submit_loc.count()})", ""
                try:
                    page.screenshot(path=before_shot, full_page=True)
                except Exception:
                    before_shot = ""
                submit_loc.first.click(timeout=10000)
                try:
                    page.wait_for_timeout(5000)
                except Exception:
                    pass
                try:
                    page.screenshot(path=after_shot, full_page=True)
                except Exception:
                    after_shot = ""
                try:
                    body1 = page.inner_text("body")[:20000]
                except Exception:
                    body1 = ""
                if _CONFIRM_RE.search(body1 or ""):
                    return True, "submitted: employer confirmation detected", after_shot or before_shot
                return False, ("submit clicked but NO confirmation detected — treated as "
                               "not submitted (verify manually)"), after_shot or before_shot
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as e:
        return False, f"form-fill error: {type(e).__name__}: {str(e)[:200]}", ""
