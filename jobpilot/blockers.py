"""Blockers centre: things preventing progress, each with a Review target
and an approve-before-apply fix. Fixes are proposed (by AI when configured,
else deterministically for email/profile) and only applied after the user
approves them in the UI. Nothing here silently changes settings."""
import json, re

from . import account as account_mod
from . import db, llm, mailer
from .documents import suggest_profile_fields

PRESETS = [
    # domain fragment -> (host, port, tls)
    ("gmail.com", "smtp.gmail.com", 587, "true"), ("googlemail.com", "smtp.gmail.com", 587, "true"),
    ("outlook.", "smtp-mail.outlook.com", 587, "true"), ("hotmail.", "smtp-mail.outlook.com", 587, "true"),
    ("live.", "smtp-mail.outlook.com", 587, "true"), ("yahoo.", "smtp.mail.yahoo.com", 465, "true"),
    ("zoho.", "smtp.zoho.com", 587, "true"), ("icloud.com", "smtp.mail.me.com", 587, "true"),
    ("proton.me", "127.0.0.1", 1025, "false"),
]
def email_preset(email):
    e = (email or "").lower()
    for frag, host, port, tls in PRESETS:
        if frag in e:
            return {"smtp_host": host, "smtp_port": str(port), "smtp_from": email,
                    "smtp_user": email, "smtp_tls": tls}
    return None

# Mirror of discovery.TRANSIENT_HTTP_CODES — duplicated here so blockers
# stays import-light; keep the two in step.
_TRANSIENT_HTTP = (401, 403, 404, 407, 408, 409, 410, 425, 429, 500, 502, 503, 504)
_TRANSIENT_TYPES = {"URLError", "TimeoutError", "ConnectionError"}

def _transient_only_errors(detail):
    """True when every error token in a scan detail's errors segment is a
    network/rate-limit failure (DNS, timeout, HTTP 403/429/5xx...). Those
    are already health-tracked and backed off per source by the scan, so
    they must not raise the recurring source-errors blocker — genuine
    fetcher bugs (any other exception type) still do."""
    detail = detail or ""
    if "errors:" not in detail:
        return False
    seg = detail.split("errors:", 1)[1]
    toks = re.findall(r": ([A-Za-z]+(?:Error|Exception)):(?: HTTP Error (\d+))?", seg)
    if not toks:
        return False
    for typ, code in toks:
        if typ == "HTTPError":
            if code and int(code) not in _TRANSIENT_HTTP:
                return False
            continue
        if typ not in _TRANSIENT_TYPES:
            return False
    return True

def _failing_sources(detail, settings=None):
    """Source names named by '<source>: <Error>:' tokens in a scan
    detail's errors segment, restricted to known/enabled sources."""
    settings = settings or {}
    try:
        from . import discovery as _disc
        known = set(_disc.FETCHERS)
    except Exception:
        known = set()
    known |= {s.strip().lower() for s in (settings.get("sources") or "").split(",") if s.strip()}
    seg = (detail or "").split("errors:", 1)[1] if "errors:" in (detail or "") else (detail or "")
    found = []
    for m in re.finditer(r"(?<![\w-])([a-z0-9][a-z0-9_-]*): [A-Za-z]+(?:Error|Exception):", seg):
        nm = m.group(1).lower()
        if nm in known and nm not in found:
            found.append(nm)
    return found

def compute(settings=None, profile=None):
    settings = settings or db.get_settings(); profile = profile or db.get_profile()
    out = []
    def n(q, a=()):
        r = db.row(q, a); return list(r.values())[0] if r else 0
    _af, _aargs = db.profile_scope("profile_id", "a")
    _a0f, _a0args = db.profile_scope("profile_id", "")
    _actf, _actargs = db.profile_scope("profile_id", "")
    _runf, _runargs = db.profile_scope("profile_id", "")
    _handf = f"EXISTS (SELECT 1 FROM applications a WHERE a.id=h.application_id AND {_af})"
    missing_email = mailer.smtp_missing(settings)
    if missing_email:
        out.append({"id": "email-not-configured", "severity": "blocker",
                    "title": "Email setup required before sending",
                    "detail": "Missing: " + ", ".join(missing_email) + ". Applications can be prepared/approved but not sent.",
                    "view": "settings", "fix": "email_preset"})
    needed = [("full_name","full name"),("email","email"),("skills","skills"),
              ("target_titles","target job titles"),("home_country","home country")]
    missing_p = [label for k, label in needed if not str(profile.get(k) or "").strip()]
    if missing_p:
        out.append({"id": "profile-incomplete", "severity": "blocker",
                    "title": "Profile incomplete — matching is only a preview",
                    "detail": "Missing: " + ", ".join(missing_p) + ".",
                    "view": "profile", "fix": "profile_from_cv"})
    # Only warn when the LATEST send outcome is a failure: a transient
    # disconnect (wifi drop) that later sends fine must not flag forever.
    # Mirrors the IMAP blocker below.
    _last_fail = db.row(f"SELECT e.created_at, e.detail FROM app_events e JOIN applications a ON a.id=e.application_id "
                        f"WHERE e.event='Send failed' AND ({_af}) ORDER BY e.created_at DESC LIMIT 1", _aargs)
    if _last_fail:
        _ok_row = db.row(f"SELECT MAX(e.created_at) AS mx FROM app_events e JOIN applications a ON a.id=e.application_id "
                         f"WHERE e.event IN ('Submitted by email', 'Corrected resend sent') AND ({_af})", _aargs) or {}
        _ok_at = _ok_row.get("mx") or ""
        if not _ok_at or (_last_fail.get("created_at") or "") > _ok_at:
            _cnt_row = db.row(f"SELECT COUNT(*) AS c FROM app_events e JOIN applications a ON a.id=e.application_id "
                              f"WHERE e.event='Send failed' AND ({_af}) AND e.created_at>?", list(_aargs) + [_ok_at])
            failed_sends = int((_cnt_row or {}).get("c") or 0) or 1
            out.append({"id": "smtp-send-failing", "severity": "warning",
                        "title": f"SMTP send failing ({failed_sends} failed attempt{'s' if failed_sends>1 else ''} since last successful send)",
                        "detail": (_last_fail.get("detail") or "")[:220],
                        "view": "settings", "fix": "diagnose"})
    last_run = db.row(f"SELECT detail FROM agent_runs WHERE ({_runf}) ORDER BY started_at DESC LIMIT 1", _runargs) or {}
    if last_run.get("detail") and "errors:" in (last_run.get("detail") or ""):
        _sdetail = last_run.get("detail") or ""
        _failed = _failing_sources(_sdetail, settings)
        _enabled = {s.strip().lower() for s in (settings.get("sources") or "").split(",") if s.strip()}
        # Silent when every named failure is transient (health-tracked +
        # backed off by the scan), or when the named sources have since
        # been disabled (stale detail from before the removal).
        if not _transient_only_errors(_sdetail) and not (_failed and not (set(_failed) & _enabled)):
            out.append({"id": "source-errors", "severity": "warning",
                        "title": "A job source had errors on the last scan",
                        "detail": _sdetail[:260], "view": "jobs", "fix": "rescan"})
    inbox_fail = db.row(f"SELECT detail, created_at FROM activity WHERE kind='inbox' AND title LIKE '%failed%' AND ({_actf}) ORDER BY created_at DESC LIMIT 1", _actargs)
    if inbox_fail:
        # Only flag if no later scan completed its inbox check — a fixed/
        # transient failure from long ago must not warn forever.
        later_ok = db.row(f"SELECT id FROM agent_runs WHERE started_at > ? AND ({_runf}) AND detail NOT LIKE '%inbox failed%' ORDER BY started_at DESC LIMIT 1",
                          [(inbox_fail.get("created_at") or "")] + list(_runargs))
        if not later_ok:
            out.append({"id": "imap-failing", "severity": "warning",
                        "title": "Inbox check failing (IMAP)",
                        "detail": (inbox_fail.get("detail") or "")[:220], "view": "settings", "fix": "diagnose"})
    awaiting = n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Awaiting approval'", _a0args)
    if awaiting:
        out.append({"id": "awaiting-approval", "severity": "info",
                    "title": f"{awaiting} application(s) awaiting your approval",
                    "detail": "Review and approve, or switch to Hybrid/Auto approval in Settings.",
                    "view": "applications", "fix": "none"})
    handoffs = n(f"SELECT COUNT(*) FROM handoffs h WHERE h.status='pending' AND {_handf}", _aargs)
    if handoffs:
        out.append({"id": "handoffs-pending", "severity": "info",
                    "title": f"{handoffs} manual handoff(s) need you",
                    "detail": "Open each continuation link, submit, then mark it complete.",
                    "view": "handoffs", "fix": "none"})
    if account_mod.server_exposed():
        _acct = account_mod.public()
        if not _acct.get("has_password"):
            out.append({"id": "remote-no-password", "severity": "blocker",
                        "title": "No app password on a network-exposed server",
                        "detail": "This deployment is reachable at your public (tunnel/VPS) URL and no JobPilot password is set — anyone who can reach the URL can open the app, change settings and send mail as you. Set a strong password in Settings → Account & sign-in.",
                        "view": "settings", "fix": "goto-account"})
        out.append({"id": "remote-single-executor", "severity": "info",
                    "title": "Live server must be the ONLY executor",
                    "detail": "Pause the GitHub Actions schedule (repo variable JOBPILOT_ACTIONS_SCHEDULE=false, the workflow-disable switch, or the Cloud Command page) and stop the desktop app/agent — never run two executors against copies of the data or applications can duplicate.",
                    "view": "cloud", "fix": "none"})
    _frag, _args = db.doc_scope()
    docs = n(f"SELECT COUNT(*) FROM documents WHERE {_frag}", _args)
    if not docs:
        out.append({"id": "no-cv", "severity": "warning",
                    "title": "No CV in Career Vault yet",
                    "detail": "Upload your CV — applications attach it and Profile can auto-complete from it.",
                    "view": "vault", "fix": "profile_from_cv"})
    return out

def _deterministic_fix(blocker_id, settings, profile, detail=""):
    if blocker_id == "email-not-configured":
        email = (settings.get("smtp_from") or profile.get("email") or "").strip()
        patch = email_preset(email) if "@" in email else None
        if patch:
            return {"summary": f"Use {patch['smtp_host']}:{patch['smtp_port']} for {email}. You still need to enter the account password/app password in Settings (AI can't invent it).",
                    "action": "apply_patch", "target": "settings", "patch": patch}
        return {"summary": "No preset matched this email domain — enter your provider's SMTP host/port/username/app password in Settings.",
                "action": "goto", "target": "settings", "patch": {}}
    if blocker_id in ("profile-incomplete", "no-cv"):
        doc = db.latest_cv_document()
        if doc and (doc.get("extracted_text") or "").strip():
            sug = suggest_profile_fields(doc["extracted_text"])
            patch = {k: v for k, v in sug.items() if v and not str(profile.get(k) or "").strip()}
            if patch:
                return {"summary": "Fill blank profile fields from your newest CV: " + ", ".join(patch.keys()) + ". Review in My Profile after applying.",
                        "action": "apply_patch", "target": "profile", "patch": patch}
        return {"summary": "Upload a text-based CV (PDF/DOCX/TXT) in Career Vault or My Profile → Auto-complete, then review the extracted fields.",
                "action": "goto", "target": "vault", "patch": {}}
    if blocker_id == "source-errors":
        # Prefer disabling the named failing source(s): a rescan cannot
        # fix a dead DNS name or a permanently blocked endpoint, and
        # re-running just re-raises the same warning every scan.
        _failed = _failing_sources(detail, settings)
        _cur_raw = (settings.get("sources") or "")
        if not _cur_raw:
            try: _cur_raw = db.get_settings().get("sources") or ""
            except Exception: _cur_raw = ""
        _cur = [s.strip() for s in _cur_raw.split(",") if s.strip()]
        _remaining = [s for s in _cur if s.lower() not in _failed]
        if _failed and _remaining and len(_remaining) < len(_cur):
            return {"summary": f"Disable failing source(s) {', '.join(_failed)} (Settings keeps the full list — re-add any time) so scans stop tripping over them. Their failures stay tracked in source health.",
                    "action": "apply_patch", "target": "settings",
                    "patch": {"sources": ",".join(_remaining)}}
        return {"summary": "Re-run a scan now — transient source errors often clear on retry.",
                "action": "rescan", "target": "jobs", "patch": {}}
    if blocker_id == "remote-no-password":
        return {"summary": "Open Settings → Account & sign-in, set a strong password (at least 8 characters) and save — on this public deployment the password is required automatically.",
                "action": "goto", "target": "settings", "patch": {}}
    if blocker_id in ("smtp-send-failing", "imap-failing"):
        return {"summary": "Open Settings and re-check host/port/username. For Gmail/Outlook use an App Password (not your account password) and confirm the From address matches the signed-in account.",
                "action": "goto", "target": "settings", "patch": {}}
    return {"summary": "Review this item manually.", "action": "goto", "target": "overview", "patch": {}}

def propose_fix(blocker_id, settings=None, profile=None):
    """AI proposal when the Matching/Generation-style AI is configured,
    else the deterministic fix. Returns {summary, action, target, patch, via}."""
    settings = settings or db.get_settings(); profile = profile or db.get_profile()
    blockers = {b["id"]: b for b in compute(settings, profile)}
    b = blockers.get(blocker_id)
    if not b: return None
    det = _deterministic_fix(blocker_id, settings, profile, b.get("detail") or "")
    if llm.configured_for(settings, "matching"):
        system = ("You are JobPilot's problem-solving agent. Propose ONE concrete fix for the blocker. "
                  "Never invent credentials, passwords, hosts for unknown providers, or personal facts. "
                  'Reply ONLY with JSON: {"summary":"...","action":"apply_patch|goto|rescan","target":"settings|profile|jobs|vault|overview","patch":{...}} '
                  "patch may only contain settings keys (smtp_host,smtp_port,smtp_from,smtp_user,smtp_tls) for email blockers, "
                  "profile keys (full_name,email,phone,portfolio_url,location,skills,education,experience,languages,home_country,target_titles) for profile blockers, "
                  "or the remaining sources list (sources) for source blockers.")
        try:
            raw = llm.chat(settings, system, json.dumps({"blocker": b, "deterministic_suggestion": det})[:5000],
                           max_tokens=500, model=llm.agent_cfg(settings, "matching")[1])
            obj = llm._parse_json_obj(raw)
            if obj and obj.get("summary"):
                action = obj.get("action") if obj.get("action") in ("apply_patch", "goto", "rescan") else "goto"
                patch = obj.get("patch") if isinstance(obj.get("patch"), dict) else {}
                if blocker_id == "email-not-configured" and action == "apply_patch":
                    allowed = {"smtp_host","smtp_port","smtp_from","smtp_user","smtp_tls"}
                    patch = {k: str(v) for k, v in patch.items() if k in allowed}
                    # never let AI override the deterministic host unless it matches the preset domain logic
                    preset = email_preset(settings.get("smtp_from") or profile.get("email") or "")
                    if preset: patch = preset
                if blocker_id in ("profile-incomplete", "no-cv") and action == "apply_patch":
                    allowed = {"full_name","email","phone","portfolio_url","location","skills","education","experience","languages","home_country","target_titles"}
                    patch = {k: str(v)[:500] for k, v in patch.items() if k in allowed and str(v or "").strip()}
                if blocker_id == "source-errors":
                    # The AI never picks which sources to drop: keep its
                    # explanation, but the action/patch are deterministic
                    # (disable exactly the sources named in the error).
                    return {"summary": str(obj["summary"])[:600], "action": det["action"],
                            "target": det["target"], "patch": det["patch"], "via": "ai"}
                return {"summary": str(obj["summary"])[:600], "action": action,
                        "target": str(obj.get("target") or det["target"]), "patch": patch, "via": "ai"}
        except Exception:
            pass
    return {**det, "via": "local-rules"}

def apply_fix(blocker_id, proposal, settings=None, profile=None):
    """Execute an APPROVED proposal. Returns (ok, detail)."""
    settings = settings or db.get_settings()
    action = (proposal or {}).get("action", ""); target = (proposal or {}).get("target", "")
    patch = (proposal or {}).get("patch") or {}
    if action == "noop": return False, "no fix to apply"
    if action == "rescan":
        from .agent import AGENT
        AGENT.scan_async("blocker fix: rescan")
        return True, "Rescan started — watch the status panel."
    if action == "apply_patch" and target == "settings":
        if blocker_id == "source-errors":
            # Recompute the removal deterministically — never trust a
            # proposed sources list verbatim (it must be exactly the
            # current list minus the sources named in the blocker).
            _b = next((x for x in compute(settings, profile) if x["id"] == "source-errors"), None)
            _failed = _failing_sources((_b or {}).get("detail") or "", settings)
            _cur_raw = (settings.get("sources") or "")
            if not _cur_raw:
                try: _cur_raw = db.get_settings().get("sources") or ""
                except Exception: _cur_raw = ""
            _cur = [s.strip() for s in _cur_raw.split(",") if s.strip()]
            _remaining = [s for s in _cur if s.lower() not in _failed]
            if not _failed or not _remaining or len(_remaining) == len(_cur):
                return False, "Couldn't identify a failing source to disable — remove it in Settings → Job sources, then re-run a scan."
            db.set_settings({"sources": ",".join(_remaining)})
            db.log_activity("blocker", "Fix applied: disabled failing job source(s)", ", ".join(_failed))
            return True, f"Disabled {', '.join(_failed)} — scans will no longer trip over it. Re-run a scan to confirm; re-add it in Settings → Job sources any time."
        allowed = {"smtp_host","smtp_port","smtp_from","smtp_user","smtp_tls"}
        clean = {k: str(v) for k, v in patch.items() if k in allowed}
        if not clean: return False, "nothing to apply"
        # re-validate through the deterministic preset for known domains
        if blocker_id == "email-not-configured":
            preset = email_preset(clean.get("smtp_from") or "")
            if preset: clean = preset
        db.set_settings(clean)
        db.log_activity("blocker", "Fix applied: email settings", ", ".join(clean.keys()))
        return True, "Email settings applied. Enter your password/app password in Settings, then send."
    if action == "apply_patch" and target == "profile":
        allowed = {"full_name","email","phone","portfolio_url","location","skills","education","experience","languages","home_country","target_titles"}
        clean = {k: str(v)[:500] for k, v in patch.items() if k in allowed and str(v or "").strip()}
        if not clean: return False, "nothing to apply"
        db.update_profile(clean)
        db.log_activity("blocker", "Fix applied: profile fields from CV", ", ".join(clean.keys()))
        return True, "Profile fields filled from your CV — review them in My Profile."
    return False, "This blocker needs a manual step — Review opens the right screen."
