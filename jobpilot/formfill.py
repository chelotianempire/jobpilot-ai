"""Playwright-assisted online-form filling (design Phase 4, assisted mode).

Safety contract — this module NEVER submits an application:
  * user-initiated only (a button on a manual handoff; the background agent
    never spawns a browser),
  * fills only EMPTY fields it can map to confirmed profile facts
    (name/email/phone/location/summary/skills/education/experience/
    availability/languages, cover-letter text, CV file upload),
  * sensitive or unknown questions (passwords, DOB, salary, work
    authorisation, equality monitoring, free-text assessment questions...)
    are left blank for the user,
  * CAPTCHA / MFA / login walls are detected and reported, never bypassed —
    the headed browser stays open so the user can complete those steps and
    press submit themselves, then mark the handoff complete as before.
Requires Playwright + Chromium (`pip install playwright && playwright
install chromium`); degrades to a clear instruction when unavailable.
"""
import re, threading
from pathlib import Path
from urllib.parse import urlparse

_SKIP_TYPES = {"hidden", "password", "checkbox", "radio", "file", "submit",
               "button", "reset", "search", "image", "range", "color", "date"}
_BLOCKERS = [
    ("captcha", "CAPTCHA present — solve it in the browser yourself"),
    ("recaptcha", "reCAPTCHA present — solve it in the browser yourself"),
    ("hcaptcha", "hCaptcha present — solve it in the browser yourself"),
    ("turnstile", "Cloudflare Turnstile present — complete it in the browser"),
    ("verify you are human", "human-verification challenge — complete it in the browser"),
    ("verification code", "verification-code step — enter the code yourself"),
    ("two-factor", "two-factor authentication — complete it yourself"),
    ("two factor", "two-factor authentication — complete it yourself"),
    ("one-time code", "one-time-code step — enter the code yourself"),
    ("sign in to", "login wall — sign in yourself if you have an account"),
    ("create an account", "account creation required — create it yourself"),
]


def available():
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:
        return False


def _launch_kwargs(settings):
    """Chromium launch kwargs: always headed (the user must be able to act);
    a custom browser path from Settings → Optional tools wins when set."""
    kw = {"headless": False}
    path = ((settings or {}).get("form_browser_path") or "").strip()
    if path:
        kw["executable_path"] = path
    return kw


def detect_blockers(text):
    """Human-action blockers visible on the page (reported, never bypassed)."""
    t = (text or "").lower()
    out = []
    for kw, reason in _BLOCKERS:
        if kw in t and reason not in out:
            out.append(reason)
    return out


def _haystack(field):
    return " ".join(str(field.get(k) or "") for k in
                    ("name", "id", "autocomplete", "label", "placeholder")).lower().replace("_", " ")


def field_value(field, profile, application):
    """Confirmed-fact value for one form field, or None to leave it blank."""
    if field.get("tag") == "select":
        return None  # dropdowns are a human decision
    if (field.get("type") or "text").lower() in _SKIP_TYPES:
        return None
    if (field.get("value") or "").strip():
        return None  # never overwrite anything already entered
    h = _haystack(field)
    tag = field.get("tag") or "input"
    first = ((profile.get("full_name") or "").strip().split() or [""])[0]
    rest = " ".join(((profile.get("full_name") or "").strip().split())[1:])
    if "first" in h and "name" in h or "given-name" in h or "given_name" in h:
        return first or None
    if "last" in h and "name" in h or "family-name" in h or "family_name" in h or "surname" in h:
        return rest or None
    if "email" in h:
        return (profile.get("email") or "").strip() or None
    if "phone" in h or "mobile" in h or "telephone" in h or "tel" == (field.get("autocomplete") or ""):
        return (profile.get("phone") or "").strip() or None
    if "linkedin" in h:
        return None  # profile has no verified LinkedIn field — never guess
    if "full name" in h or "your name" in h or h.strip() == "name" or \
            (field.get("autocomplete") or "") == "name" or "applicant name" in h:
        return (profile.get("full_name") or "").strip() or None
    if "cover letter" in h or "why do you want" in h or "why are you" in h or \
            "about you" in h or "introduce yourself" in h:
        return ((application or {}).get("cover_letter") or profile.get("summary") or "").strip() or None
    if tag == "textarea" and ("message" in h or "summary" in h or "profile" in h or "objective" in h):
        return ((application or {}).get("cover_letter") if "message" in h
                else profile.get("summary") or "").strip() or None
    if "years" in h and "experience" in h:
        m = re.search(r"(\d+)\+?\s*(?:years|yrs)", (profile.get("experience") or "") + " " + (profile.get("summary") or ""), re.I)
        return m.group(1) if m else None
    if "skill" in h:
        return (profile.get("skills") or "").strip() or None
    if "experience" in h and tag == "textarea":
        return (profile.get("experience") or "").strip() or None
    if "education" in h and tag == "textarea":
        return (profile.get("education") or "").strip() or None
    if "certification" in h and tag == "textarea":
        return (profile.get("certifications") or "").strip() or None
    if "language" in h:
        return (profile.get("languages") or "").strip() or None
    if "availab" in h:
        return (profile.get("availability") or "").strip() or None
    if "location" in h or ("city" in h and "name" not in h) or "address" in h:
        return (profile.get("location") or "").strip() or None
    return None


_COLLECT_JS = """() => Array.from(document.querySelectorAll('input, textarea, select')).map((el, i) => {
  let label = '';
  if (el.labels && el.labels[0]) label += el.labels[0].innerText + ' ';
  if (el.getAttribute('aria-label')) label += el.getAttribute('aria-label') + ' ';
  if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) label += l.innerText; }
  return {i, tag: el.tagName.toLowerCase(), type: (el.type || '').toLowerCase(),
          name: el.name || '', id: el.id || '', autocomplete: el.autocomplete || '',
          placeholder: el.placeholder || '', value: el.value || '',
          accept: el.getAttribute('accept') || '', label: label.trim()};
})"""


def fill_page(page, profile, application, cv_path=None):
    """Fill known empty fields on an open Playwright page. Never submits.
    Returns {'filled': [field labels], 'blockers': [...], 'url': final url}."""
    fields = page.evaluate(_COLLECT_JS)
    filled = []
    loc = page.locator("input, textarea, select")
    for f in fields:
        try:
            if f["type"] == "file":
                if cv_path and Path(cv_path).exists():
                    acc = (f.get("accept") or "").lower()
                    if not acc or "pdf" in acc or "doc" in acc or "*" in acc:
                        loc.nth(f["i"]).set_input_files(str(cv_path), timeout=5000)
                        filled.append(f.get("label") or f.get("name") or "CV upload")
                continue
            value = field_value(f, profile, application)
            if value is None:
                continue
            loc.nth(f["i"]).fill(str(value)[:4000], timeout=5000)
            filled.append(f.get("label") or f.get("name") or f.get("id") or f["tag"])
        except Exception:
            continue
    try:
        body_text = page.inner_text("body")[:20000]
    except Exception:
        body_text = ""
    try:
        html = page.content()[:60000]
    except Exception:
        html = ""
    blockers = detect_blockers(body_text + "\n" + html)
    return {"filled": filled, "blockers": blockers, "url": page.url}


def _assist_thread(url, profile, application, cv_path, handoff_id, job_title):
    from . import db
    app_id = (application or {}).get("id", "")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            try:
                launch_kw = _launch_kwargs(db.get_settings())
            except Exception:
                launch_kw = {"headless": False}
            try:
                browser = pw.chromium.launch(**launch_kw)
            except Exception as e:
                db.log_activity("handoff", "Assisted form could not open a browser",
                                f"{job_title}: {type(e).__name__} — install the browser once with: playwright install chromium "
                                "(or set an existing Chrome/Chromium path under Settings → Optional tools)")
                return
            page = browser.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try: page.wait_for_timeout(1500)
            except Exception: pass
            res = fill_page(page, profile, application, cv_path)
            note = (f"Assisted fill {db.now_iso()[:16].replace('T', ' ')}: filled "
                    f"{len(res['filled'])} field(s)"
                    + (f" ({', '.join(res['filled'][:6])})" if res["filled"] else "")
                    + ("; still needs you: " + "; ".join(res["blockers"]) if res["blockers"] else "")
                    + ". Browser left open — review, complete anything blank, submit yourself, then mark this handoff complete.")
            db.log_activity("handoff", f"Assisted form filled: {job_title}", note)
            if app_id:
                db.add_event(app_id, "Assisted form opened", note)
            if handoff_id:
                h = db.row("SELECT remaining FROM handoffs WHERE id=?", (handoff_id,))
                if h:
                    db.execute("UPDATE handoffs SET remaining=? WHERE id=?",
                               (((h.get("remaining") or "") + " " + note).strip()[-900:], handoff_id))
            try:
                page.wait_for_event("close", timeout=0)  # stays open for the user
            except Exception:
                pass
            try: browser.close()
            except Exception: pass
    except Exception as e:
        try:
            db.log_activity("handoff", "Assisted form failed", f"{job_title}: {type(e).__name__}: {e}")
            if app_id:
                db.add_event(app_id, "Assisted form failed", f"{type(e).__name__}: {e}")
        except Exception:
            pass


def start_assist(job, application, profile, cv_path=None, handoff_id=None):
    """User-initiated: opens the job form in a headed browser and fills known
    fields. Returns (started, detail). The browser is NEVER submitted."""
    url = ((job or {}).get("url") or "").strip()
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.netloc:
        return False, "this job has no valid application URL to open"
    if not available():
        return False, ("Playwright is not installed — run: pip install playwright && playwright install chromium")
    t = threading.Thread(
        target=_assist_thread,
        args=(url, dict(profile or {}), dict(application or {}), cv_path, handoff_id,
              (job or {}).get("title", "application")),
        daemon=True, name="jobpilot-form-assist")
    t.start()
    return True, "Opening the application form in a browser and filling known fields — it will never submit for you; review and submit yourself."
