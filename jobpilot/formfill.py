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
The browser is AUTO-CONFIGURED with NO large downloads, in this order:
explicit Settings path → Playwright's Chromium (when already installed) →
auto-detected system Chrome/Edge/Chromium (Edge ships with Windows, Chrome
is on most desktops). Nothing is downloaded or bundled for this.
"""
import os, re, shutil, threading, time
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


def remote_headless():
    """True when there is no human at this machine to drive a headed browser:
    a server deployment (non-loopback bind, e.g. VPS/Cloudflare Tunnel) or a
    headless Linux host (no DISPLAY/WAYLAND_DISPLAY). Form assist is a
    desktop-only feature — remotely, handoffs are completed manually."""
    try:
        from . import account as _acct
        if _acct.server_exposed():
            return True
    except Exception:
        pass
    if os.name == "posix" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return True
    return False


REMOTE_ASSIST_HINT = ("✦ Assist form needs the desktop app — this server has no "
                      "interactive browser for you to review/submit in. Open the "
                      "handoff link yourself, complete the form, then mark it complete.")


def _playwright_browser_present():
    """True when Playwright's own Chromium build is already downloaded."""
    roots = []
    lad = os.environ.get("LOCALAPPDATA")
    if lad: roots.append(Path(lad) / "ms-playwright")
    roots.append(Path.home() / ".cache" / "ms-playwright")
    roots.append(Path.home() / "AppData" / "Local" / "ms-playwright")
    for root in roots:
        try:
            if root.is_dir() and (list(root.glob("chromium-*/chrome-win/chrome.exe"))
                                  or list(root.glob("chromium-*/chrome-linux/chrome"))
                                  or list(root.glob("chromium-*/chrome-mac/Chromium.app"))):
                return True
        except Exception:
            continue
    return False


def _system_browser_candidates():
    """Well-known install locations for Chrome / Edge / Chromium."""
    out = []
    def add(p):
        if p and p not in out: out.append(p)
    lad = os.environ.get("LOCALAPPDATA") or ""
    for base in (lad, os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        if not base: continue
        add(str(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"))
        add(str(Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
        add(str(Path(base) / "Chromium" / "Application" / "chrome.exe"))
    # Registry App Paths (Windows): resolves non-default install dirs.
    try:
        import winreg
        for exe in ("chrome.exe", "msedge.exe", "chromium.exe"):
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                        add(winreg.QueryValue(k, None))
                except Exception:
                    continue
    except Exception:
        pass
    for name in ("chrome", "google-chrome", "msedge", "microsoft-edge", "chromium"):
        add(shutil.which(name))
    return [p for p in out if p]


def detect_system_browser():
    """First existing system Chrome/Edge/Chromium executable, or None."""
    for p in _system_browser_candidates():
        try:
            if Path(p).is_file():
                return p
        except Exception:
            continue
    return None


def _launch_kwargs(settings, bundled=None):
    """Chromium launch kwargs (always headed — the user must be able to act).
    Precedence: explicit Settings path → Playwright Chromium (if present) →
    auto-detected system browser."""
    kw = {"headless": False}
    path = ((settings or {}).get("form_browser_path") or "").strip()
    if path:
        kw["executable_path"] = path
        return kw
    if bundled is None:
        bundled = _playwright_browser_present()
    if not bundled:
        sys_path = detect_system_browser()
        if sys_path:
            kw["executable_path"] = sys_path
    return kw


_STATUS_CACHE = {"at": 0.0, "key": None, "val": None}


def browser_status(settings=None):
    """Auto-configuration state for Settings display + readiness checks (cached 60s)."""
    _ckey = (((settings or {}).get("form_browser_path") or "").strip(), remote_headless())
    _now = time.time()
    if _STATUS_CACHE["val"] is not None and _STATUS_CACHE["key"] == _ckey and _now - _STATUS_CACHE["at"] < 60:
        return dict(_STATUS_CACHE["val"])
    bundled = _playwright_browser_present()
    system = detect_system_browser() or ""
    override = ((settings or {}).get("form_browser_path") or "").strip()
    pw = available()
    if override:
        effective = f"custom path ({Path(override).name})"
    elif bundled:
        effective = "Playwright Chromium (auto)"
    elif system:
        effective = f"{Path(system).name} (auto-detected)"
    else:
        effective = "no browser detected — install Chrome/Edge"
    remote = remote_headless()
    if remote:
        effective = "desktop-only — unavailable on this server (complete handoffs manually)"
    _val = {"playwright": pw, "bundled": bundled, "system_browser": system,
            "override": override, "effective": effective, "remote_headless": remote,
            "ready": (not remote) and pw and (bool(override) or bundled or bool(system))}
    _STATUS_CACHE.update(at=_now, key=_ckey, val=_val)
    return dict(_val)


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
    if "portfolio" in h or "personal website" in h or "your website" in h:
        _pf = (profile.get("portfolio_url") or "").strip()
        return _pf or None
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


def _launch_browser(pw, settings, job_title=""):
    """Auto-configuring launch cascade with no downloads: configured path →
    Playwright Chromium (when present) → auto-detected system Chrome/Edge.
    Raises the last launch error when every option fails."""
    from . import db
    attempts = [_launch_kwargs(settings)]
    if "executable_path" not in attempts[0]:
        sys_path = detect_system_browser()
        if sys_path:
            attempts.append({"headless": False, "executable_path": sys_path})
    last = None
    for kw in attempts:
        try:
            browser = pw.chromium.launch(**kw)
            used = kw.get("executable_path") or "Playwright Chromium"
            db.log_activity("handoff", f"Assisted form browser ready: {job_title}",
                            f"Using {Path(used).name} (auto-configured)")
            return browser
        except Exception as e:
            last = e
    raise last if last else RuntimeError("no browser available")


def _assist_thread(url, profile, application, cv_path, handoff_id, job_title):
    from . import db
    app_id = (application or {}).get("id", "")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            try:
                settings = db.get_settings()
            except Exception:
                settings = {}
            try:
                browser = _launch_browser(pw, settings, job_title)
            except Exception as e:
                db.log_activity("handoff", "Assisted form could not open a browser",
                                f"{job_title}: {type(e).__name__}: {e} — no browser could be auto-configured; "
                                "set a Chrome/Chromium path under Settings → Optional tools")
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
    # Duplicate guard (v1.1.62): never open/fill a form for a position this
    # profile already sent (email or form) — a second submission to the same
    # employer reads as spam. Same checks as the email send path.
    _dup = None
    try:
        from . import agent as _agent
        _dup = _agent._find_sent_duplicate_by_company(
            (job or {}).get("company") or "", (job or {}).get("title") or "",
            location=(job or {}).get("location") or "",
            exclude_app_id=(application or {}).get("id") or "")
        if not _dup:
            _rec = _agent._usable_board_email(((job or {}).get("apply_email") or "").strip())
            if _rec:
                _dup = _agent._find_sent_duplicate(
                    _rec, (job or {}).get("title") or "",
                    location=(job or {}).get("location") or "",
                    exclude_app_id=(application or {}).get("id") or "",
                    exclude_job_id=(job or {}).get("id") or "")
    except Exception:
        _dup = None
    if _dup:
        return False, (f"Already applied to this position at this employer "
                       f"(application {_dup.get('id','')}) — duplicate form assist blocked "
                       f"so the employer is not contacted twice.")
    if remote_headless():
        return False, REMOTE_ASSIST_HINT
    if not available():
        return False, ("The form-assist browser engine is unavailable in this build — "
                       "for source runs: pip install playwright (the browser itself auto-configures)")
    t = threading.Thread(
        target=_assist_thread,
        args=(url, dict(profile or {}), dict(application or {}), cv_path, handoff_id,
              (job or {}).get("title", "application")),
        daemon=True, name="jobpilot-form-assist")
    t.start()
    return True, "Opening the application form in a browser and filling known fields — it will never submit for you; review and submit yourself."
