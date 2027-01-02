"""HTTP API + static UI server. Stdlib only — binds 127.0.0.1, fast start."""
import base64, json, mimetypes, os, re, threading, time, urllib.request as _urlreq
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import secrets as _secrets
from . import account as account_mod
from . import blockers as blockers_mod
from . import cloudflare as cf_mod
from . import cloudsync as cloudsync_mod
from . import db, discovery, documents as docs_mod, formfill, linked as linked_mod, llm, mailer, notify, places, professions as professions_mod, updater

_SESSIONS = set()
def _session_token(headers):
    for part in (headers.get("Cookie") or "").split(";"):
        kv = part.strip().split("=", 1)
        if len(kv) == 2 and kv[0] == "jp_session": return kv[1]
    return ""

def _request_scheme(headers):
    """Public scheme of this request: 'https' behind Cloudflare Tunnel / a
    TLS reverse proxy (X-Forwarded-Proto / CF-Visitor), else 'http'."""
    for h in ("X-Forwarded-Proto", "X-Forwarded-Protocol"):
        v = (headers.get(h) or "").split(",")[0].strip().lower()
        if v in ("https", "http"): return v
    cf = (headers.get("CF-Visitor") or "").lower()
    if '"scheme":"https"' in cf or '"scheme": "https"' in cf: return "https"
    return "http"

def _is_loopback_host(host):
    h = (host or "").split(":")[0].strip().lower()
    return h in ("127.0.0.1", "localhost", "::1", "[::1]", "")

def _gmail_redirect_uri(headers, settings=None):
    """OAuth redirect URI for the current deployment.
    - Loopback (desktop): http://127.0.0.1:8765/api/gmail/callback
      (Google 'Desktop app' client, arbitrary loopback port).
    - Remote server behind Cloudflare Tunnel + subdomain / TLS proxy:
      https://<subdomain>/api/gmail/callback (Google 'Web application'
      client — register this exact URI in the Google console)."""
    host = headers.get("Host") or "127.0.0.1:8765"
    if _is_loopback_host(host):
        return f"http://{host}/api/gmail/callback"
    scheme = _request_scheme(headers)
    if scheme == "http":
        # Public hostname with no proxy headers: the tunnel/proxy in front
        # terminates TLS (Cloudflare Tunnel always does) — Google requires
        # https for non-loopback redirect URIs.
        scheme = "https"
    return f"{scheme}://{host}/api/gmail/callback"

def _cookie_suffix(headers):
    return "; Secure" if _request_scheme(headers) == "https" else ""

_unlock_fails = {}  # ip -> [timestamps of failed unlock attempts]
def _unlock_rate_limited(ip):
    now = time.time()
    hits = [t for t in _unlock_fails.get(ip, []) if now - t < 300]
    _unlock_fails[ip] = hits
    return len(hits) >= 5
def _unlock_failed(ip):
    _unlock_fails.setdefault(ip, []).append(time.time())
def _unlock_clear(ip):
    _unlock_fails.pop(ip, None)
from .agent import AGENT, _setup_ready, application_checklist_for, prepare_application, regenerate_application, send_report, submit_application
from . import discovery as discovery_mod
from .discovery import find_apply_email
from .matching import score_job

import sys as _sys
_meipass = getattr(_sys, "_MEIPASS", None)
STATIC = (Path(_meipass) / "static") if _meipass else (Path(__file__).resolve().parent.parent / "static")
MAX_B64 = 22_000_000  # ~16 MB file

def _json(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")

def _pub_settings(s):
    out = dict(s)
    out["smtp_pass_set"] = bool(s.get("smtp_pass")); out["imap_pass_set"] = bool(s.get("imap_pass"))
    out["ai_key_set"] = bool(s.get("ai_api_key"))
    out["gmail_client_secret_set"] = bool(s.get("gmail_client_secret"))
    out["gmail_connected"] = bool(s.get("gmail_refresh_token") and s.get("gmail_client_id"))
    out["app_version"] = updater.current_version()
    out["ocr_available"] = docs_mod.ocr_available()
    out["ocr_online_available"] = docs_mod.ocr_online_available()
    out["ocr_space_key_set"] = bool(s.get("ocr_space_key"))
    out["form_browser_status"] = formfill.browser_status(s)
    out["form_browser_available"] = out["form_browser_status"]["ready"]
    out["server_mode"] = account_mod.server_exposed()
    out["email_configured"] = mailer.smtp_ready(s)
    out["email_missing"] = mailer.smtp_missing(s)
    out["ai_configured"] = llm.configured(s)
    out["ai_agents"] = {}
    for a in llm.AGENTS:
        pick = llm.pick_model(s, a)
        out["ai_agents"][a] = {"configured": pick is not None,
                               "model": pick["model"] if pick else "",
                               "reason": llm.TASK_REASON.get(a, "")}
    out["ai_models_pool"] = [{**e, "api_key": "", "api_key_set": bool(e.get("api_key"))}
                             for e in llm.get_pool(s)]
    out.pop("smtp_pass", None); out.pop("imap_pass", None); out.pop("ai_api_key", None)
    out.pop("gmail_client_secret", None); out.pop("gmail_refresh_token", None)
    out.pop("ocr_space_key", None)
    out["github_token_set"] = bool(s.get("github_token"))
    out.pop("github_token", None)
    # Linked machines: never expose remote inspector tokens or this machine's
    # admin-token hash/cache through the settings API — public shape only.
    _linked_pub = linked_mod.public_from_raw(s.get("linked_accounts"))
    out.pop("linked_accounts", None); out.pop("linked_cache", None); out.pop("admin_token_hash", None)
    out["linked_accounts"] = _linked_pub
    out["admin_token_set"] = bool(s.get("admin_token_hash"))
    return out

def _profiles_for_view(authed):
    """Profile directory as this console may see it: the main account sees
    every workspace; another profile's signed-in console sees only ITSELF —
    no other account's entry exists there. Unauthenticated (the sign-in
    picker) still gets the label directory it needs to choose an account."""
    profs = db.list_profiles()
    if authed and db.active_profile_id() != "main":
        pid = db.active_profile_id()
        return [p for p in profs if p["id"] == pid]
    return profs


def _account_view():
    """Identity shown in a console: the MAIN account's public record for the
    main profile; for other profiles their OWN workspace identity (name/email
    from their profile, own-password status, no shared avatar)."""
    out = account_mod.public()
    pid = db.active_profile_id()
    if pid != "main":
        prof = db.get_profile()
        out["name"] = prof.get("full_name") or ""
        out["email"] = prof.get("email") or ""
        out["has_password"] = bool(db.profile_has_password(pid))
        out["avatar_name"] = ""
        out["is_main_profile"] = False
    else:
        out["is_main_profile"] = True
    return out

def agent_status():
    """Live orchestrator view for the status-icon panel: which specialist
    agents exist, what engine each is delegated to, and what's running now."""
    s = db.get_settings()
    def ex(agent):
        pick = llm.pick_model(s, agent)
        if pick: return f"AI · {pick['model']} (auto: {llm.TASK_REASON.get(agent, 'best available')})"
        return "Local rules (add a model in Settings)"
    imap_on = bool(s.get("imap_host") and s.get("imap_user") and s.get("imap_pass"))
    workers = [
        {"name": "Discovery Agent", "task": "Fetch live jobs (Remotive/RemoteOK/Arbeitnow + Kenyan boards + company career pages)" + (" · Beginner mode: internship/entry-level only" if str(s.get("beginner_mode") or "").strip().lower() in ("true", "1", "yes", "on") else "") + (" · Daily: AI source discovery + repair of broken sources" if str(s.get("auto_discover_sources") or "true").strip().lower() not in ("false", "0", "no", "off") else ""), "engine": "Local + online APIs",
         "status": "running" if AGENT.scanning else ("idle" if AGENT.enabled() else "paused")},
        {"name": "Matching Agent", "task": "Score jobs vs your profile + Local/International scope", "engine": ex("matching"),
         "status": "running" if AGENT.scanning else "idle"},
        {"name": "Document Agent", "task": "Extract CV facts for your review", "engine": ex("document"), "status": "ready"},
        {"name": "Generation Agent", "task": "Draft tailored emails & cover letters", "engine": ex("generation"), "status": "ready"},
        {"name": "Email Agent", "task": "Send approved applications via SMTP", "engine": "SMTP" if mailer.smtp_ready(s) else "Locked — email setup required", "status": "ready" if mailer.smtp_ready(s) else "blocked"},
        {"name": "Inbox Agent", "task": "Classify employer replies (IMAP)", "engine": (ex("inbox") if imap_on else ex("inbox") + " · IMAP not configured"),
         "status": "running" if AGENT.scanning and imap_on else "ready"},
        {"name": "Form Agent", "task": "Playwright-assisted form filling (user-triggered, never submits)", "engine": formfill.browser_status(s)["effective"], "status": "ready" if formfill.browser_status(s)["ready"] else ("desktop-only on server" if formfill.remote_headless() else "blocked — install Chrome/Edge")},
        {"name": "Tracking Agent", "task": "Statuses, events, handoffs, follow-ups (SQLite)", "engine": "Local SQLite", "status": "ready"},
    ]
    try:
        _cf = cf_mod.status()
        workers.append({"name": "Cloudflare Tunnel", "task": "Secure public URL to this app",
                        "engine": (_cf["public_url"] or "Quick tunnel available") if _cf["running"] else "Off",
                        "status": "running" if _cf["running"] else "idle"})
    except Exception:
        pass
    snap = AGENT.pipeline_snapshot()
    running = []
    if AGENT.scanning:
        running = ["Discovery Agent: scanning live job sources…",
                   "Matching Agent: scoring new jobs against your profile + scope…",
                   f"Bucket pipeline: {snap['fetched']} fetched · {snap['applications_created']} converted to applications · "
                   f"{snap['auto_approved']} auto-approved · {snap['sent']} sent · {snap['duplicates_skipped']} duplicates skipped · "
                   f"{snap['bucket_depth']} in flight"]
        if imap_on: running.append("Inbox Agent: checking for employer replies…")
    last_run = db.row("SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT 1") or {}
    run_remaining = None
    try:
        _lim = int(s.get("run_limit_minutes") or 0)
        if _lim > 0 and s.get("run_started_at"):
            from datetime import datetime, timezone as _tz
            _t0 = datetime.fromisoformat(s["run_started_at"].replace("Z", "+00:00"))
            run_remaining = max(0, int(_lim * 60 - (datetime.now(_tz.utc) - _t0).total_seconds()))
    except Exception: pass
    return {"enabled": AGENT.enabled(), "scanning": AGENT.scanning, "next_scan_at": AGENT.next_scan_at,
            "last_scan_at": AGENT.last_scan_at, "last_result": AGENT.last_result,
            "run_limit_minutes": s.get("run_limit_minutes", "0"), "run_remaining_sec": run_remaining,
            "mode": s.get("automation_mode"), "workers": workers, "running_tasks": running, "pipeline": snap,
            "last_run": last_run,
            "runs": db.rows("SELECT * FROM agent_runs ORDER BY started_at DESC LIMIT 8")}

def _live_since():
    """Started-at of the latest scan run (ignoring any future-dated rows) —
    'currently on the live feed' means verified at/after that scan began."""
    try:
        from datetime import datetime, timedelta, timezone
        cutoff = datetime.now(timezone.utc) + timedelta(days=1)
        for r in db.rows("SELECT started_at FROM agent_runs ORDER BY started_at DESC LIMIT 5"):
            try:
                if datetime.fromisoformat((r.get("started_at") or "").replace("Z", "+00:00")) <= cutoff:
                    return r.get("started_at") or ""
            except Exception:
                continue
    except Exception:
        pass
    return ""

def _live_clause(since):
    """SQL fragment (jobs aliased `j`) for jobs available on the live feed now:
    not discarded/expired, deadline not past, and verified in the latest scan
    (or discovered in the last day when no scan has run yet)."""
    base = "COALESCE(j.status,'') NOT IN ('discarded','expired') AND (j.closing_at='' OR j.closing_at>=date('now'))"
    if since:
        return base + " AND j.last_verified>=?", (since,)
    return base + " AND j.discovered_at>=datetime('now','-1 day')", ()

def dashboard():
    prof = db.get_profile()
    _since = _live_since(); _lfrag, _largs = _live_clause(_since)
    _jf, _jargs = db.job_scope("j")
    _j0f, _j0args = db.job_scope("")
    _af, _aargs = db.profile_scope("profile_id", "a")
    _a0f, _a0args = db.profile_scope("profile_id", "")
    _actf, _actargs = db.profile_scope("profile_id", "")
    _mf, _margs = db.profile_scope("profile_id", "m")
    _handf = f"EXISTS (SELECT 1 FROM applications a WHERE a.id=h.application_id AND {_af})"
    recent_order = ("COALESCE(m.score,-1) DESC, j.discovered_at DESC"
                    if (prof.get("skills") or prof.get("full_name")) else "j.discovered_at DESC")
    _recent = db.rows(f"SELECT j.*, m.score, m.band, m.recommendation FROM jobs j LEFT JOIN matches m ON m.job_id=j.id AND ({_mf}) WHERE COALESCE(j.status,'') NOT IN ('discarded','expired') AND ({_jf}) ORDER BY {recent_order} LIMIT 30", list(_margs) + list(_jargs))
    if (prof.get("target_titles") or "").strip():
        # Profession-first Top Matches: additive scores alone floated
        # unrelated postings (HR/finance for a social-work graduate) to the
        # top on location/education defaults — only profession-relevant
        # listings may headline, whatever their raw score.
        _recent = [j for j in _recent if discovery.profession_relevant(prof, j)][:6]
    else:
        _recent = _recent[:6]
    def n(q, a=()):
        r = db.row(q, a); return list(r.values())[0] if r else 0
    return {
        "agent_enabled": AGENT.enabled(), "scanning": AGENT.scanning,
        "email_configured": mailer.smtp_ready(db.get_settings()),
        "email_missing": mailer.smtp_missing(db.get_settings()),
        "ai_configured": llm.configured(db.get_settings()),
        "cloud_ready": account_mod.server_exposed(),
        "cloud_schedule_state": cloudsync_mod.schedule_state_cached(),
        "last_scan_at": AGENT.last_scan_at, "last_result": AGENT.last_result, "next_scan_at": AGENT.next_scan_at,
        "jobs_total": n(f"SELECT COUNT(*) FROM jobs WHERE {_j0f}", _j0args),
        "jobs_live": n(f"SELECT COUNT(*) FROM jobs j WHERE ({_jf}) AND ({_lfrag})", list(_jargs) + list(_largs)),
        "matches_live": n(f"SELECT COUNT(*) FROM matches m JOIN jobs j ON j.id=m.job_id WHERE m.score>=55 AND ({_jf}) AND ({_mf}) AND ({_lfrag})", list(_jargs) + list(_margs) + list(_largs)),
        "jobs_today": n(f"SELECT COUNT(*) FROM jobs WHERE ({_j0f}) AND date(discovered_at)=date('now')", _j0args),
        "strong_matches": n(f"SELECT COUNT(*) FROM matches m JOIN jobs j ON j.id=m.job_id WHERE m.score>=85 AND ({_jf}) AND ({_mf}) AND ({_lfrag})", list(_jargs) + list(_margs) + list(_largs)),
        "good_matches": n(f"SELECT COUNT(*) FROM matches m JOIN jobs j ON j.id=m.job_id WHERE m.score>=70 AND m.score<85 AND ({_jf}) AND ({_mf}) AND ({_lfrag})", list(_jargs) + list(_margs) + list(_largs)),
        "apps_total": n(f"SELECT COUNT(*) FROM applications WHERE {_a0f}", _a0args),
        "apps_submitted": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND submitted_at<>''", _a0args),
        "awaiting_approval": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Awaiting approval'", _a0args),
        "handoffs_pending": n(f"SELECT COUNT(*) FROM handoffs h WHERE h.status='pending' AND {_handf}", _aargs),
        "responses": n(f"SELECT COUNT(*) FROM messages m LEFT JOIN applications a ON a.id=m.application_id WHERE m.category<>'Other' AND ({_af})", _aargs),
        "interviews": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Interview'", _a0args),
        "offers": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Offer received'", _a0args),
        "followups_due": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Follow-up due'", _a0args),
        "documents": n(f"SELECT COUNT(*) FROM documents WHERE {db.doc_scope()[0]}", db.doc_scope()[1]),
        "profile": db.get_profile(),
        "settings": _pub_settings(db.get_settings()),
        "activity": db.rows(f"SELECT * FROM activity WHERE {_actf} ORDER BY created_at DESC LIMIT 12", _actargs),
        "unread": n(f"SELECT COUNT(*) FROM activity WHERE ({_actf}) AND is_read=0", _actargs),
        "recent_jobs": _recent,
        "closing_soon": db.rows(f"SELECT * FROM jobs WHERE ({_j0f}) AND closing_at<>'' AND closing_at>=date('now') ORDER BY closing_at LIMIT 5", _j0args),
    }

def analytics():
    def n(q, a=()):
        r = db.row(q, a); return list(r.values())[0] if r else 0
    _since = _live_since(); _lfrag, _largs = _live_clause(_since)
    _jf, _jargs = db.job_scope("j")
    _j0f, _j0args = db.job_scope("")
    _af, _aargs = db.profile_scope("profile_id", "a")
    _a0f, _a0args = db.profile_scope("profile_id", "")
    _actf, _actargs = db.profile_scope("profile_id", "")
    _mf, _margs = db.profile_scope("profile_id", "m")
    _handf = f"EXISTS (SELECT 1 FROM applications a WHERE a.id=h.application_id AND {_af})"
    submitted = n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND submitted_at<>''", _a0args)
    return {
        "jobs_discovered": n(f"SELECT COUNT(*) FROM jobs WHERE {_j0f}", _j0args),
        "jobs_live": n(f"SELECT COUNT(*) FROM jobs j WHERE ({_jf}) AND ({_lfrag})", list(_jargs) + list(_largs)),
        "matches_live": n(f"SELECT COUNT(*) FROM matches m JOIN jobs j ON j.id=m.job_id WHERE m.score>=55 AND ({_jf}) AND ({_mf}) AND ({_lfrag})", list(_jargs) + list(_margs) + list(_largs)),
        "strong_matches": n(f"SELECT COUNT(*) FROM matches m JOIN jobs j ON j.id=m.job_id WHERE m.score>=85 AND ({_jf}) AND ({_mf})", list(_jargs) + list(_margs)),
        "prepared": n(f"SELECT COUNT(*) FROM applications WHERE {_a0f}", _a0args),
        "submitted": submitted,
        "emails_sent": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND method='email' AND submitted_at<>''", _a0args),
        "handoffs": n(f"SELECT COUNT(*) FROM handoffs h WHERE {_handf}", _aargs),
        "handoffs_done": n(f"SELECT COUNT(*) FROM handoffs h WHERE h.status='completed' AND {_handf}", _aargs),
        "responses": n(f"SELECT COUNT(*) FROM messages m LEFT JOIN applications a ON a.id=m.application_id WHERE ({_af})", _aargs),
        "interviews": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Interview'", _a0args),
        "offers": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Offer received'", _a0args),
        "rejected": n(f"SELECT COUNT(*) FROM applications WHERE ({_a0f}) AND status='Rejected'", _a0args),
        "by_status": db.rows(f"SELECT status, COUNT(*) c FROM applications WHERE {_a0f} GROUP BY status ORDER BY c DESC", _a0args),
        "by_source": db.rows(f"SELECT source, COUNT(*) c FROM jobs j WHERE ({_jf}) AND ({_lfrag}) GROUP BY source ORDER BY c DESC", list(_jargs) + list(_largs)),
        "by_method": db.rows(f"SELECT method, COUNT(*) c FROM applications WHERE {_a0f} GROUP BY method", _a0args),
        "conversion": round(100 * submitted / max(1, n(f"SELECT COUNT(*) FROM applications WHERE {_a0f}", _a0args)), 1),
    }

def _admin_summary():
    """READ-ONLY diagnostic summary for a linked-machine admin inspector
    (GET /api/admin/summary, inspector-token or signed-in session only).
    Built to answer 'how is that machine performing and what do I fix?':
    agent/scan health, performance counts, blockers, readiness WITHOUT any
    secret values, and recent activity. No profile internals beyond identity
    + targets, no settings values beyond configured/missing names."""
    s = db.get_settings(); prof = db.get_profile(); dash = dashboard(); ana = analytics()
    st = agent_status()
    try: cf = cf_mod.status()
    except Exception: cf = {}
    try: bl = blockers_mod.compute(s, prof)
    except Exception: bl = []
    last_run = st.get("last_run") or {}
    issues = []
    for b in bl:
        issues.append({"severity": b.get("severity", ""), "title": b.get("title", ""),
                       "detail": (b.get("detail") or "")[:300]})
    if not st.get("enabled"):
        issues.append({"severity": "warning", "title": "Background agent is paused",
                       "detail": "This machine's agent will not scan/apply until started (Overview → Start agent)."})
    if (s.get("cloud_url") or "") and cf and not cf.get("running"):
        issues.append({"severity": "warning", "title": "Cloudflare Tunnel is not running",
                       "detail": f"Named URL {s.get('cloud_url')} is configured but the tunnel connector is off — this admin link only works while the machine and tunnel stay on."})
    if dash.get("jobs_live", 0) == 0 and st.get("enabled"):
        issues.append({"severity": "info", "title": "0 live jobs right now",
                       "detail": "Latest scan found nothing currently available (see last scan detail/activity) — check source errors and target titles."})
    _frag, _fargs = db.doc_scope()
    docs_by_cat = db.rows(f"SELECT category, COUNT(*) c FROM documents WHERE {_frag} GROUP BY category ORDER BY c DESC", _fargs)
    return {
        "kind": "jobpilot-admin-summary", "generated_at": db.now_iso(),
        "app_version": updater.current_version(),
        "account": {"name": (account_mod.public() or {}).get("name", ""),
                    "setup_complete": bool((account_mod.public() or {}).get("setup_complete")),
                    "has_password": bool((account_mod.public() or {}).get("has_password"))},
        "profile": {"full_name": prof.get("full_name") or "", "target_titles": prof.get("target_titles") or "",
                    "home_country": prof.get("home_country") or "", "apply_scope": prof.get("apply_scope") or "all",
                    "automation_mode": prof.get("automation_mode") or s.get("automation_mode") or "",
                    "match_threshold": prof.get("match_threshold", s.get("match_threshold", "")),
                    "has_skills": bool(str(prof.get("skills") or "").strip()),
                    "has_cv": db.has_cv_document()},
        "profiles": db.list_profiles(),
        "agent": {"enabled": bool(st.get("enabled")), "scanning": bool(st.get("scanning")),
                  "last_scan_at": st.get("last_scan_at") or "", "last_result": (st.get("last_result") or "")[:600],
                  "next_scan_at": st.get("next_scan_at") or "",
                  "last_run": {"started_at": last_run.get("started_at", ""), "status": last_run.get("status", ""),
                               "detail": (last_run.get("detail") or "")[:600],
                               "jobs_found": last_run.get("jobs_found", 0), "jobs_new": last_run.get("jobs_new", 0)}},
        "counts": {k: dash.get(k, 0) for k in ("jobs_live", "matches_live", "strong_matches", "good_matches",
                                               "jobs_today", "apps_total", "apps_submitted", "awaiting_approval",
                                               "handoffs_pending", "responses", "interviews", "offers",
                                               "followups_due", "documents")},
        "analytics": {"prepared": ana.get("prepared", 0), "submitted": ana.get("submitted", 0),
                      "conversion_pct": ana.get("conversion", 0),
                      "by_status": ana.get("by_status", []), "by_source_top": (ana.get("by_source") or [])[:6]},
        "readiness": {"email_configured": mailer.smtp_ready(s), "email_missing": mailer.smtp_missing(s),
                      "imap_configured": bool(s.get("imap_host") and s.get("imap_user") and s.get("imap_pass")),
                      "gmail_connected": bool(s.get("gmail_refresh_token") and s.get("gmail_client_id")),
                      "ai_configured": llm.configured(s),
                      "ai_agents": {a: v.get("model", "") for a, v in (_pub_settings(s).get("ai_agents") or {}).items() if v.get("configured")},
                      "tunnel": {"running": bool(cf.get("running")), "mode": cf.get("mode") or "none",
                                 "public_url": cf.get("public_url") or s.get("cloud_url") or "",
                                 "logged_in": bool(cf.get("logged_in"))},
                      "cloud_schedule_state": dash.get("cloud_schedule_state") or "",
                      "server_mode": account_mod.server_exposed()},
        "blockers": issues,
        "documents_by_category": docs_by_cat,
        "recent_activity": [{"kind": a.get("kind", ""), "title": a.get("title", ""),
                             "detail": (a.get("detail") or "")[:300], "created_at": a.get("created_at", "")}
                            for a in db.rows("SELECT kind,title,detail,created_at FROM activity ORDER BY created_at DESC LIMIT 20")],
        "issues": issues,
    }

def _refresh_active_profile_now():
    """After a switch/sign-in: refresh the NEW profile's inbox + follow-ups
    immediately (background) instead of leaving its Applications/Inbox views
    stale until the next completed scan. Both helpers are workspace-scoped."""
    try: AGENT._poll_inbox(db.get_settings())
    except Exception: pass
    try: AGENT._followup_nudges()
    except Exception: pass


def _refresh_active_profile_async():
    threading.Thread(target=_refresh_active_profile_now, daemon=True, name="jobpilot-switch-refresh").start()


def _pause_for_signout():
    """Pause local background work for the outgoing profile and release the
    desktop executor lease before signing out / switching accounts. Queued
    auto-sends are dropped so the old profile cannot keep sending."""
    try:
        if AGENT.enabled():
            AGENT.set_enabled(False)
        else:
            AGENT.next_scan_at = ""
            AGENT.request_scan_stop()   # stop an in-flight one-off scan/rescore too
            AGENT.clear_pending_sends()
    except Exception:
        pass
    try:
        if cloudsync_mod.guard_enabled() and not account_mod.server_exposed():
            cloudsync_mod.publish_local_executor_state(False, False, force=True, timeout=6)
    except Exception:
        pass

def _rescore_background():
    """Rescore all jobs against the ACTIVE profile, serialized with scans:
    takes the agent's scan lock (only ONE profile run at a time — a scan or a
    rescore for the outgoing profile can never overlap the new profile's run)
    and marks scanning=True while it runs. Returns True when started.
    Refused while the cloud is the executor: no local run may race it."""
    try:
        _blocked = cloudsync_mod.local_scan_block_reason()
    except Exception:
        _blocked = ""
    if _blocked:
        return False
    if not AGENT._scan_lock.acquire(blocking=False):
        return False
    def _run():
        AGENT.scanning = True
        try:
            AGENT.rescore_all()
        except Exception:
            pass
        finally:
            AGENT.scanning = False
            try: AGENT._scan_lock.release()
            except Exception: pass
    threading.Thread(target=_run, daemon=True, name="jobpilot-profile-rescore").start()
    return True

def _admin_install_update(body, server):
    """Ship an upgrade to THIS machine (admin action): use the installer_url
    given by the admin when present, else this machine's configured update
    source (local installer / manifest). Silent install + self-shutdown."""
    if not updater.installer_supported():
        return False, updater.SERVER_UPDATE_HINT, {}
    url = str((body or {}).get("installer_url") or "").strip()
    version = str((body or {}).get("version") or "").strip()
    res = {}
    try:
        if url:
            installer = updater.download_installer(url, version or "remote")
            latest = version or updater._version_from_name(installer) or "remote"
        else:
            res = updater.check(db.get_settings())
            if res.get("git_update") and updater.source_checkout_root():
                if res.get("git_dirty"):
                    return False, "source checkout has uncommitted changes — commit/stash there first", res
                ok, detail = updater.apply_git_update()
                if not ok: return False, detail, res
                def _restart_src():
                    time.sleep(4)
                    try: server.shutdown()
                    except Exception: pass
                    time.sleep(2)
                    updater.spawn_source_restart()
                threading.Thread(target=_restart_src, daemon=True, name="jobpilot-admin-update-restart").start()
                return True, detail, {"version": res.get("latest", "")}
            if not res.get("update_available"):
                return False, (res.get("error") or f"Already on the latest version (v{res.get('current','')}) — nothing shipped."), res
            installer = res.get("local_installer") or ""
            if not installer:
                if not res.get("installer_url"):
                    return False, "update found but no installer URL is available — pass installer_url (e.g. a GitHub Release Setup.exe) or set a manifest URL on that machine", res
                installer = updater.download_installer(res["installer_url"], res["latest"])
            latest = res.get("latest", "")
    except Exception as e:
        return False, f"update download failed: {type(e).__name__}: {e}"[:400], res
    if not updater._spawn_upgrade_runner(installer, silent=True):
        return False, "could not detach the close-first upgrade runner — installer not launched, app left running", res
    detail = (f"Remote upgrade to v{latest}: app closing first so files are unlocked, "
              "then silent install + relaunch (data kept).")
    db.log_activity("update", f"Admin remote upgrade to v{latest}", detail)
    def _shutdown():
        time.sleep(1)
        try: AGENT.request_scan_stop()
        except Exception: pass
        try: AGENT.request_stop()
        except Exception: pass
        try: server.shutdown()
        except Exception: pass
    threading.Thread(target=_shutdown, daemon=True, name="jobpilot-admin-update-shutdown").start()
    return True, detail, {"version": latest, "installer": installer}

def _jobs_query(q):
    """Shared jobs-list filter (GET /api/jobs and discard-filtered): q is a
    parse_qs-style dict {key: [value]}. Discarded tombstones are hidden from
    every view except band=discarded."""
    search = (q.get("search", [""])[0] or "").lower(); band = q.get("band", [""])[0]
    source = q.get("source", [""])[0]; only_strong = q.get("strong", [""])[0] == "1"
    scope_f = q.get("scope", [""])[0]
    _ms = (q.get("min_score", [""])[0] or "").strip()
    try: min_score = int(float(_ms)) if _ms else None
    except Exception: min_score = None
    _jf, _jargs = db.job_scope("j")
    _af, _afargs = db.profile_scope("profile_id", "a")
    _mf, _margs = db.profile_scope("profile_id", "m")
    # Per-profile console: only the active profile's jobs (legacy '' = main).
    sql = f"""SELECT j.id,j.title,j.company,j.location,j.arrangement,j.salary,j.url,j.apply_email,j.source,
      j.published_at,j.closing_at,j.discovered_at,j.status,substr(j.description,1,400) AS excerpt,
      m.score,m.band,m.recommendation,m.scope,
      (SELECT status FROM applications a WHERE a.job_id=j.id AND ({_af})) AS app_status
      FROM jobs j LEFT JOIN matches m ON m.job_id=j.id AND ({_mf}) WHERE 1=1 AND ({_jf})"""
    args = list(_afargs) + list(_margs) + list(_jargs)
    if search:
        sql += " AND (lower(j.title) LIKE ? OR lower(j.company) LIKE ? OR lower(j.description) LIKE ?)"; args += [f"%{search}"]*3
    if band == "discarded":
        sql += " AND j.status='discarded'"
    else:
        sql += " AND COALESCE(j.status,'') <> 'discarded'"
        if band: sql += " AND m.band=?"; args.append(band)
        # Currently-available only: verified in the latest scan (or manually
        # added / already applied to) — stale rows from older scans and
        # rotated-out feeds don't show as if they were live listings.
        sql += " AND COALESCE(j.status,'') <> 'expired'"
        _lfrag, _largs = _live_clause(_live_since())
        sql += f" AND (j.source='Added by you' OR EXISTS (SELECT 1 FROM applications a WHERE a.job_id=j.id AND ({_af})) OR ({_lfrag}))"
        args += list(_afargs) + list(_largs)
    if source: sql += " AND j.source=?"; args.append(source)
    if only_strong: sql += " AND m.score>=85"
    if min_score is not None: sql += " AND COALESCE(m.score,-1) >= ?"; args.append(min_score)
    if scope_f in ("local", "international"):
        sql += " AND (m.scope=? OR m.scope IN ('worldwide','unknown'))"; args.append(scope_f)
    elif scope_f == "worldwide":
        sql += " AND m.scope='worldwide'"
    sql += " ORDER BY COALESCE(m.score,-1) DESC, j.discovered_at DESC LIMIT 300"
    return sql, args

_SUBMITTED_LIKE = {"Submitted", "Acknowledged", "Interview", "Assessment requested",
                   "Offer received", "Accepted", "Declined"}

def _discard_application(app):
    """Delete one application draft + its handoff/events/artifact, unlink
    employer replies, and tombstone its job so it is never rediscovered."""
    aid = app["id"]
    if app.get("artifact_path"):
        try: Path(app["artifact_path"]).unlink(missing_ok=True)
        except Exception: pass
    db.execute("UPDATE messages SET application_id='' WHERE application_id=?", (aid,))
    db.execute("DELETE FROM handoffs WHERE application_id=?", (aid,))
    db.execute("DELETE FROM app_events WHERE application_id=?", (aid,))
    db.execute("DELETE FROM applications WHERE id=?", (aid,))
    if app.get("job_id"):
        db.execute("UPDATE jobs SET status='discarded' WHERE id=?", (app["job_id"],))

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass

    # helpers -------------------------------------------------------------
    def _send(self, code, body, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _ok(self, obj, code=200): self._send(code, _json(obj))
    def _err(self, msg, code=400): self._ok({"error": msg}, code)

    def _body(self):
        ln = int(self.headers.get("Content-Length") or 0)
        if ln <= 0: return {}
        raw = self.rfile.read(ln)
        try: return json.loads(raw.decode("utf-8"))
        except Exception: return {}

    # routing ---------------------------------------------------------------
    def _authed(self):
        if not account_mod.locked(): return True
        return _session_token(self.headers) in _SESSIONS

    def _linked_admin_ok(self):
        """True when a valid linked-machine inspector token is presented
        (read-only admin summary access for another machine's admin)."""
        try:
            return linked_mod.verify_admin_token(self.headers.get(linked_mod.TOKEN_HEADER) or "")
        except Exception:
            return False

    def _gate(self, path, method="GET"):
        """True if the request may proceed (local sign-in lock)."""
        if self._authed(): return True
        if path in ("/", "/app.css", "/app.js", "/jobpilot-avatar.png", "/api/health", "/api/unlock", "/api/gmail/callback"): return True
        if method == "GET" and path == "/api/admin/summary" and self._linked_admin_ok(): return True
        if method == "POST" and path == "/api/admin/action" and self._linked_admin_ok(): return True
        return method == "GET" and path == "/api/account"

    def _ok_session(self, obj):
        """JSON response that also signs this browser in (used right after
        setting/changing the account password so setup isn't locked out)."""
        tok = _secrets.token_hex(24); _SESSIONS.add(tok)
        payload = _json(obj)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Set-Cookie", f"jp_session={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{_cookie_suffix(self.headers)}")
        self.send_header("Content-Length", str(len(payload))); self.send_header("Cache-Control", "no-store")
        self.end_headers(); self.wfile.write(payload)

    def do_GET(self):
        u = urlparse(self.path); path = u.path.rstrip("/") or "/"; q = parse_qs(u.query)
        if not self._gate(path): return self._err("locked — sign in required", 401)
        try: self._get(path, q)
        except BrokenPipeError: pass
        except Exception as e: self._err(f"{type(e).__name__}: {e}", 500)

    def _csrf_ok(self):
        # Mutating requests must carry our custom header (set by the app's
        # own fetch). Cross-origin pages can't set it without a CORS
        # preflight, which this server never approves — blocks localhost CSRF.
        return self.headers.get("X-JobPilot") == "1"

    def _mark_data_dirty(self, path):
        """Local UI edits feed the automatic cloud-bundle sync. Cloud control
        and auth/session routes don't change synced data."""
        if not path.startswith("/api/"):
            return
        if (path.startswith("/api/cloud/")
                or path in ("/api/login", "/api/unlock", "/api/logout", "/api/online")):
            return
        try:
            cloudsync_mod.mark_local_dirty(f"{self.command} {path}")
        except Exception:
            pass

    def do_POST(self):
        u = urlparse(self.path); path = u.path.rstrip("/") or "/"
        if not self._gate(path, "POST"): return self._err("locked — sign in required", 401)
        if not self._csrf_ok(): return self._err("forbidden — missing X-JobPilot header", 403)
        self._mark_data_dirty(path)
        try: self._post(path, self._body())
        except BrokenPipeError: pass
        except Exception as e: self._err(f"{type(e).__name__}: {e}", 500)

    def do_PUT(self):
        u = urlparse(self.path); path = u.path.rstrip("/") or "/"
        if not self._gate(path, "PUT"): return self._err("locked — sign in required", 401)
        if not self._csrf_ok(): return self._err("forbidden — missing X-JobPilot header", 403)
        self._mark_data_dirty(path)
        try: self._put(path, self._body())
        except Exception as e: self._err(f"{type(e).__name__}: {e}", 500)

    def do_DELETE(self):
        u = urlparse(self.path); path = u.path.rstrip("/") or "/"
        if not self._gate(path, "DELETE"): return self._err("locked — sign in required", 401)
        if not self._csrf_ok(): return self._err("forbidden — missing X-JobPilot header", 403)
        self._mark_data_dirty(path)
        try: self._delete(path)
        except Exception as e: self._err(f"{type(e).__name__}: {e}", 500)

    # GET -------------------------------------------------------------------
    def _get(self, path, q):
        if path == "/api/gmail/callback":
            # Google redirects here after consent (installed-app loopback flow).
            code = (q.get("code", [""])[0] or ""); state = (q.get("state", [""])[0] or "")
            s = db.get_settings()
            page = lambda msg: self._send(200, f"<!DOCTYPE html><title>JobPilot Gmail</title><body style='font-family:system-ui;background:#0b1220;color:#e5edf9;display:grid;place-items:center;height:100vh;margin:0'><div style='text-align:center'><h2>{msg}</h2><p>You can close this tab and return to JobPilot.</p></div></body>".encode(), "text/html; charset=utf-8")
            if not code or not state or state != (s.get("gmail_oauth_state") or ""):
                return page("✕ Gmail connection failed (state mismatch) — try again from Settings")
            try:
                tok = mailer.gmail_exchange_code(s, code, s.get("gmail_oauth_redirect") or "")
            except Exception as e:
                return page(f"✕ Gmail token exchange failed: {type(e).__name__}")
            if not tok.get("refresh_token"):
                return page("✕ Google did not return a refresh token — revoke prior app access at myaccount.google.com/permissions and reconnect")
            db.set_settings({"gmail_refresh_token": tok["refresh_token"], "gmail_oauth_state": ""})
            db.log_activity("email", "Gmail connected (OAuth2)", "Sending/inbox now use XOAUTH2 with your refresh token")
            return page("✓ Gmail connected to JobPilot")
        if path == "/api/health":
            return self._ok({"ok": True, "agent": AGENT.enabled(), "scanning": AGENT.scanning})
        if path == "/api/account":
            out = _account_view()
            out["locked_now"] = account_mod.locked() and not self._authed()
            try:
                out["profiles"] = [{"id": p["id"], "label": p["label"], "active": bool(p["active"]),
                                    "has_password": bool(p.get("has_password"))}
                                   for p in _profiles_for_view(self._authed())]
                out["active_profile_id"] = db.active_profile_id()
            except Exception:
                out["profiles"] = []; out["active_profile_id"] = "main"
            return self._ok(out)
        if path == "/api/account/avatar":
            if db.active_profile_id() != "main": return self._err("no avatar for this profile", 404)
            f = account_mod.avatar_file()
            if not f: return self._err("no avatar", 404)
            ctype = {".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp",".gif":"image/gif"}.get(f.suffix.lower(), "application/octet-stream")
            return self._send(200, f.read_bytes(), ctype)
        if path == "/api/dashboard": return self._ok(dashboard())
        if path == "/api/analytics": return self._ok(analytics())
        if path == "/api/profile": return self._ok(db.get_profile())
        if path == "/api/admin/summary":
            if self._authed() and not self._linked_admin_ok() and db.active_profile_id() != "main":
                return self._err("Admin summary is a main-account surface — switch to the main profile first", 403)
            return self._ok(_admin_summary())
        if path == "/api/profiles":
            return self._ok({"profiles": _profiles_for_view(self._authed()), "active_id": db.active_profile_id()})
        if path == "/api/linked":
            return self._ok({"accounts": linked_mod.list_accounts(),
                             "admin_token_set": linked_mod.has_admin_token()})
        if path == "/api/profession-templates":
            try: _custom = json.loads(db.get_settings().get("custom_profession_templates") or "[]")
            except Exception: _custom = []
            return self._ok({"templates": professions_mod.templates_public(
                _custom if isinstance(_custom, list) else [])})
        if path == "/api/settings": return self._ok(_pub_settings(db.get_settings()))
        if path == "/api/agent":
            return self._ok(agent_status())
        if path == "/api/places/countries":
            rows = places.load_countries()
            if not rows:
                try: rows = places.refresh()
                except Exception: rows = places.list_countries()
            return self._ok({"source": "mledoze/countries open dataset (cached locally)" if places.load_countries() else "built-in fallback",
                             "count": len(rows),
                             "countries": [{"name": r.get("name"), "code2": r.get("code2",""), "code3": r.get("code3",""),
                                            "capital": (r.get("capital") or [""])[0], "region": r.get("region","")} for r in rows]})
        if path == "/api/places/cities":
            scope = (q.get("scope", [""])[0] or "local").strip().lower()
            country = (q.get("country", [""])[0] or "").strip()
            if not country:
                try: country = (db.get_profile().get("home_country") or "").strip()
                except Exception: country = ""
            if scope == "international":
                return self._ok({"scope": "international", "country": "",
                                 "cities": places.international_cities(exclude_country=country)})
            return self._ok({"scope": "local", "country": country,
                             "cities": places.cities_for(country)})
        if path == "/api/activity":
            _actf2, _acta2 = db.profile_scope("profile_id", "")
            return self._ok(db.rows(f"SELECT * FROM activity WHERE {_actf2} ORDER BY created_at DESC LIMIT 60", _acta2))
        if path == "/api/blockers":
            return self._ok(blockers_mod.compute())
        if path == "/api/online":
            # Same UA as the discovery fetchers (some job boards 403 default UAs)
            last = ""
            for _u in ("https://remoteok.com/api", "https://remotive.com/api/remote-jobs?limit=1"):
                try:
                    req = _urlreq.Request(_u, headers={"User-Agent": "JobPilotAI/1.0 (local app)"})
                    with _urlreq.urlopen(req, timeout=8) as r:
                        r.read(64)
                    return self._ok({"online": True, "via": _u})
                except Exception as e:
                    last = f"{type(e).__name__}: {e}"
            return self._ok({"online": False, "detail": last})
        if path == "/api/cloud/hub":
            _s = db.get_settings(); _p = db.get_profile(); _d = dashboard()
            return self._ok({
                "cloud_mode": os.environ.get("JOBPILOT_CLOUD", "").strip().lower() in ("1", "true", "yes"),
                "agent": agent_status(),
                "dashboard": {k: _d.get(k) for k in ("jobs_live", "matches_live", "jobs_total", "apps_total", "apps_submitted", "handoffs_pending", "responses", "documents")},
                "schedule": {"interval_min": _s.get("agent_interval") or "300",
                             "daily_report_time": _s.get("daily_report_time") or "18:00",
                             "report_email": (_s.get("report_email") or _s.get("smtp_from") or _s.get("smtp_user") or ""),
                             "report_enabled": (_s.get("cloud_report_enabled") or "true") != "false",
                             "last_report_date": _s.get("last_report_date") or ""},
                "scope": {"apply_scope": _p.get("apply_scope") or "all", "target_titles": _p.get("target_titles") or "",
                          "locations_pref": _p.get("locations_pref") or "",
                          "home_country": _p.get("home_country") or "",
                          "restrict_city": _p.get("restrict_city") or "",
                          "restrict_country": _p.get("restrict_country") or ""},
                "sources": _s.get("sources") or "",
                "tunnel": cf_mod.status(),
                "version": _pub_settings(_s).get("app_version", ""),
                "auto_update_mode": _s.get("auto_update_mode") or "install",
                "manifest_url": _s.get("update_manifest_url") or "",
                "smtp_ready": mailer.smtp_ready(_s), "ai_configured": llm.configured(_s),
                "cloud_run": cloudsync_mod.cloud_run_status(),
                "auto_sync": {"enabled": cloudsync_mod.auto_sync_enabled(_s),
                              "state": cloudsync_mod.sync_state_summary()},
                "local_lock": cloudsync_mod.local_executor_state(),
            })
        if path == "/api/cloud/status":
            return self._ok(cf_mod.status())
        if path == "/api/updates/check":
            return self._ok(updater.check(db.get_settings()))
        if path == "/api/documents":
            _frag, _fargs = db.doc_scope()
            return self._ok(db.rows(f"""SELECT id,filename,category,mime,size,extraction_status,verified,issuer,
                issue_date,expiry_date,created_at,substr(extracted_text,1,240) AS excerpt FROM documents WHERE {_frag} ORDER BY created_at DESC""", _fargs))
        if path == "/api/jobs":
            _sql, _args = _jobs_query(q)
            _rows = db.rows(_sql, _args)
            _prof = db.get_profile()
            if (_prof.get("target_titles") or "").strip() and q.get("band", [""])[0] != "discarded":
                # Profession-relevant listings first (score order kept within
                # each tier); unrelated stored rows remain browsable below.
                _rows.sort(key=lambda r: (0 if discovery.profession_relevant(_prof, r) else 1, -(r.get("score") or -1)))
            return self._ok(_rows)
        m = re.match(r"^/api/jobs/([\w-]+)$", path)
        if m:
            job = db.row("SELECT * FROM jobs WHERE id=?", (m.group(1),))
            if not job or not db.job_visible(job): return self._err("job not found", 404)
            _mf3, _ma3 = db.profile_scope("profile_id", "")
            _jm = db.row(f"SELECT * FROM matches WHERE job_id=? AND ({_mf3})", [job["id"]] + list(_ma3))
            job["match"] = _jm if (_jm and db.row_visible(_jm)) else None
            _japp = db.row(f"SELECT * FROM applications WHERE job_id=? AND ({_mf3})", [job["id"]] + list(_ma3))
            job["application"] = _japp if (_japp and db.row_visible(_japp)) else None
            return self._ok(job)
        m = re.match(r"^/api/documents/([\w-]+)$", path)
        if m:
            d = db.row("SELECT * FROM documents WHERE id=?", (m.group(1),))
            return self._ok(d) if (d and db.document_visible(d)) else self._err("not found", 404)
        if path == "/api/applications":
            status = q.get("status", [""])[0]
            _mf2, _ma2 = db.profile_scope("profile_id", "m")
            sql = f"""SELECT a.*, j.title, j.company, j.url AS job_url, j.source, m.score
                     FROM applications a JOIN jobs j ON j.id=a.job_id LEFT JOIN matches m ON m.job_id=j.id AND ({_mf2}) WHERE 1=1"""
            _af2, _aargs2 = db.profile_scope("profile_id", "a")
            sql += f" AND ({_af2})"
            args = list(_ma2) + list(_aargs2)
            if status: sql += " AND a.status=?"; args.append(status)
            return self._ok(db.rows(sql + " ORDER BY a.updated_at DESC LIMIT 300", args))
        m = re.match(r"^/api/applications/([\w-]+)$", path)
        if m:
            _mf3, _ma3 = db.profile_scope("profile_id", "m")
            a = db.row(f"""SELECT a.*, j.title, j.company, j.url AS job_url, j.source, j.description AS job_desc, m.score
                          FROM applications a JOIN jobs j ON j.id=a.job_id LEFT JOIN matches m ON m.job_id=j.id AND ({_mf3}) WHERE a.id=?""",
                       list(_ma3) + [m.group(1)])
            if not a or not db.row_visible(a): return self._err("not found", 404)
            a["events"] = db.rows("SELECT * FROM app_events WHERE application_id=? ORDER BY created_at", (a["id"],))
            a["messages"] = db.rows("SELECT * FROM messages WHERE application_id=? ORDER BY created_at", (a["id"],))
            try:
                a["checklist"] = application_checklist_for(a)
            except Exception:
                a["checklist"] = []
            return self._ok(a)
        m = re.match(r"^/api/applications/([\w-]+)/eml$", path)
        if m:
            a = db.row("SELECT * FROM applications WHERE id=?", (m.group(1),))
            if not a or not db.row_visible(a): return self._err("not found", 404)
            if a.get("method") != "email":
                return self._err("this application has no email draft (manual handoff)", 400)
            if not mailer.smtp_ready(db.get_settings()):
                return self._err("email setup is required before sending — configure SMTP in Settings (missing: "
                                 + ", ".join(mailer.smtp_missing(db.get_settings())) + ")", 400)
            att = []
            for fn in json.loads(a.get("attachments") or "[]"):
                _frag, _fargs = db.doc_scope()
                d = db.row(f"SELECT id, filename, storage_path FROM documents WHERE filename=? AND {_frag} ORDER BY created_at DESC LIMIT 1", [fn] + _fargs) \
                    or db.row("SELECT id, filename, storage_path FROM documents WHERE filename=? ORDER BY created_at DESC LIMIT 1", (fn,))
                p = db.resolve_document_path(d) if d else None
                if p: att.append((fn, p.read_bytes()))
            data = mailer.eml_bytes(db.get_settings(), db.get_profile(), a, att)
            self.send_response(200)
            self.send_header("Content-Type", "message/rfc822")
            self.send_header("Content-Disposition", f'attachment; filename="application-{a["id"][:8]}.eml"')
            self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
            return
        if path == "/api/handoffs":
            _hf, _hargs = db.profile_scope("profile_id", "a")
            return self._ok(db.rows(f"""SELECT h.*, j.title, j.company, j.closing_at AS job_deadline
                FROM handoffs h LEFT JOIN jobs j ON j.id=h.job_id
                WHERE EXISTS (SELECT 1 FROM applications a WHERE a.id=h.application_id AND ({_hf}))
                ORDER BY h.created_at DESC""", _hargs))
        if path == "/api/messages":
            _mf, _margs = db.profile_scope("profile_id", "a")
            _mpf, _mpa = db.profile_scope("profile_id", "m")
            return self._ok(db.rows(f"""SELECT m.*, j.title AS job_title, j.company AS job_company
                FROM messages m LEFT JOIN applications a ON a.id=m.application_id
                LEFT JOIN jobs j ON j.id=a.job_id WHERE (({_mf}) OR (m.application_id='' AND ({_mpf}))) ORDER BY m.created_at DESC LIMIT 200""",
                list(_margs) + list(_mpa)))
        if path == "/api/export":
            _dfx, _dax = db.doc_scope()
            _jfx, _jax = db.profile_scope("profile_id", "")
            _afx, _aax = db.profile_scope("profile_id", "a")
            _a0x, _a0ax = db.profile_scope("profile_id", "")
            _actx, _actax = db.profile_scope("profile_id", "")
            _mfx, _max = db.profile_scope("profile_id", "m")
            data = {"exported_at": db.now_iso(), "profile": db.get_profile(),
                    "documents": db.rows(f"SELECT id,filename,category,size,extraction_status,created_at FROM documents WHERE {_dfx}", _dax),
                    "jobs": db.rows(f"SELECT id,title,company,url,source,discovered_at FROM jobs WHERE {_jfx}", _jax),
                    "applications": db.rows(f"SELECT * FROM applications WHERE {_a0x}", _a0ax),
                    "messages": db.rows(f"SELECT m.* FROM messages m LEFT JOIN applications a ON a.id=m.application_id WHERE (({_afx}) OR (m.application_id='' AND ({_mfx}))) ORDER BY m.created_at DESC", list(_aax) + list(_max)),
                    "activity": db.rows(f"SELECT * FROM activity WHERE {_actx} ORDER BY created_at DESC LIMIT 200", _actax)}
            return self._ok(data)
        # static (only files directly inside static/, no traversal)
        name = "index.html" if path == "/" else path.lstrip("/")
        if "/" in name or "\\" in name or ".." in name:
            return self._err("not found", 404)
        f = STATIC / name
        if f.is_file():
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            if f.suffix == ".html": ctype = "text/html; charset=utf-8"
            elif f.suffix == ".css": ctype = "text/css; charset=utf-8"
            elif f.suffix == ".js": ctype = "application/javascript; charset=utf-8"
            return self._send(200, f.read_bytes(), ctype)
        return self._err("not found", 404)

    # POST --------------------------------------------------------------------
    def _post(self, path, body):
        if path == "/api/profile":
            p = db.update_profile(body or {})
            db.log_activity("profile", "Profile saved", "Career profile updated")
            return self._ok(p)
        # -- person profiles: several profiles, one account login -------------
        if path == "/api/profiles":
            _new_pw = str((body or {}).get("password") or "")
            if _new_pw and len(_new_pw.strip()) < 8:
                return self._err("the new profile's password must be at least 8 characters")
            try:
                prof = db.create_profile((body or {}).get("label", ""), body or {})
                if prof and _new_pw:
                    # Standalone account: the new profile gets its OWN password.
                    prof = db.set_profile_password(prof["id"], _new_pw)
            except Exception as e:
                return self._err(str(e)[:300])
            _lbl = prof.get("label") if prof else "profile"
            db.log_activity("profile", f"Profile added: {_lbl}", "New standalone profile account added" + (" with its own sign-in password" if _new_pw else " (no own password yet — set one in its setup wizard)") + " (switch to it, then its setup wizard fills its fields + CV).")
            return self._ok({"profiles": _profiles_for_view(self._authed()), "active_id": db.active_profile_id(),
                             "created": prof}, 201)
        m = re.match(r"^/api/profiles/([\w-]+)/switch$", path)
        if m:
            # Only ONE profile run at a time: never switch mid-scan/rescore, and
            # the incoming profile's rescore takes the agent scan lock.
            if AGENT.scanning:
                return self._err("a scan/rescore is running — wait for it to finish, then switch profile (only one profile runs at a time)", 409)
            # Protected console: entering another profile's console requires
            # THAT profile's own password (or the account password for
            # main/legacy profiles) — mirrors /api/unlock, rate-limited alike.
            # No-lock installs (no passwords configured) may switch freely.
            _target = m.group(1)
            if _target != db.active_profile_id():
                _ip = (self.client_address[0] if getattr(self, "client_address", None) else "") or ""
                if _unlock_rate_limited(_ip):
                    return self._err("too many failed attempts — wait a few minutes and try again", 429)
                _pw = (body or {}).get("password", "")
                if _target != "main" and db.profile_has_password(_target):
                    _ok = db.verify_profile_password(_target, _pw)
                elif account_mod.public().get("has_password"):
                    _ok = account_mod.verify(_pw)
                else:
                    _ok = True
                if not _ok:
                    _unlock_failed(_ip)
                    return self._err("enter the target profile's password to switch to it", 401)
                _unlock_clear(_ip)
            _pause_for_signout()  # pause the outgoing profile's background work first
            try:
                prof = db.switch_profile(m.group(1))
            except Exception as e:
                return self._err(str(e)[:300], 404)
            db.log_activity("profile", f"Active profile: {prof.get('label') if prof else m.group(1)}",
                            "Profile switched under this account; jobs are being rescored against it (single active run).")
            rescoring = False
            if (body or {}).get("rescore") is not False:
                rescoring = _rescore_background()
            _refresh_active_profile_async()
            return self._ok({"profiles": _profiles_for_view(self._authed()), "active_id": db.active_profile_id(),
                             "profile": db.get_profile(), "rescoring": rescoring})
        m = re.match(r"^/api/profiles/([\w-]+)$", path)
        if m and self.command == "POST":
            _pid, _b = m.group(1), (body or {})
            try:
                _active = db.active_profile_id()
                if str(_b.get("password") or ""):
                    if _active == _pid:
                        # Own console: changing your own password requires the
                        # current one (when one is set).
                        if db.profile_has_password(_pid) and not db.verify_profile_password(_pid, _b.get("current_password", "")):
                            return self._err("current password is wrong", 401)
                    elif _active != "main":
                        return self._err("only the main account or the profile itself (with its current password) can change this password", 403)
                    # main (account owner) may set any profile's password
                    out = db.set_profile_password(_pid, _b.get("password"))
                    db.log_activity("account", f"Password set for profile {_pid}", "That profile now signs in with its own password (settings changes only).")
                    return self._ok(out)
                if _active != _pid and _active != "main":
                    return self._err("only the main account or the profile itself can rename this profile", 403)
                return self._ok(db.rename_profile(_pid, _b.get("label", "")))
            except Exception as e:
                return self._err(str(e)[:300], 404)
        # -- linked machines (admin inspection of other installs) -------------
        if path == "/api/linked":
            if db.active_profile_id() != "main": return self._err("Linked-machine admin actions are main-account only — switch to the main profile first", 403)
            try:
                entry = linked_mod.add_account((body or {}).get("name", ""), (body or {}).get("url", ""),
                                               (body or {}).get("token", ""))
                pub = linked_mod.refresh_account(entry["id"])
            except Exception as e:
                return self._err(str(e)[:400])
            return self._ok({"accounts": linked_mod.list_accounts(), "added": pub}, 201)
        if path == "/api/linked/refresh-all":
            if db.active_profile_id() != "main": return self._err("Linked-machine admin actions are main-account only — switch to the main profile first", 403)
            return self._ok({"accounts": linked_mod.refresh_all()})
        if path == "/api/linked/admin-token":
            if db.active_profile_id() != "main": return self._err("Linked-machine admin actions are main-account only — switch to the main profile first", 403)
            action = str((body or {}).get("action") or "generate").strip().lower()
            if action == "revoke":
                linked_mod.revoke_admin_token()
                db.log_activity("account", "Admin inspector token revoked", "Remote admin links to this machine no longer work until a new token is generated.")
                return self._ok({"admin_token_set": False})
            tok = linked_mod.generate_admin_token()
            db.log_activity("account", "Admin inspector token generated", "A linked-machine admin can now inspect/fix this machine remotely with this token (shown once).")
            return self._ok({"admin_token_set": True, "token": tok})
        m = re.match(r"^/api/linked/([\w-]+)/refresh$", path)
        if m:
            if db.active_profile_id() != "main": return self._err("Linked-machine admin actions are main-account only — switch to the main profile first", 403)
            try:
                linked_mod.refresh_account(m.group(1))
            except Exception as e:
                return self._err(str(e)[:300], 404)
            return self._ok({"accounts": linked_mod.list_accounts()})
        m = re.match(r"^/api/linked/([\w-]+)/(scan|rescore|agent-start|agent-pause|tunnel-start|tunnel-stop|check-update|install-update)$", path)
        if m:
            if db.active_profile_id() != "main": return self._err("Linked-machine admin actions are main-account only — switch to the main profile first", 403)
            entry = linked_mod.get_account(m.group(1))
            if not entry: return self._err("linked account not found", 404)
            extra = {}
            if m.group(2) == "install-update":
                _iu = str((body or {}).get("installer_url") or "").strip()
                if _iu: extra = {"installer_url": _iu, "version": str((body or {}).get("version") or "")}
            _amap = {"scan": "scan_now", "rescore": "rescore", "agent-start": "agent_start",
                     "agent-pause": "agent_pause", "tunnel-start": "tunnel_start", "tunnel-stop": "tunnel_stop",
                     "check-update": "check_update", "install-update": "install_update"}
            try:
                result = linked_mod.post_action(entry, _amap.get(m.group(2), m.group(2)), extra)
            except Exception as e:
                return self._err(str(e)[:500], 502)
            linked_mod.refresh_account(entry["id"])
            return self._ok({"accounts": linked_mod.list_accounts(), "result": result})
        # -- remote admin actions on THIS machine (token or signed-in) ---------
        if path == "/api/admin/action":
            action = str((body or {}).get("action") or "").strip().lower()
            who = "admin token (linked machine)" if self._linked_admin_ok() else "signed-in admin"
            if action == "scan_now":
                _blocked = ""
                try: _blocked = cloudsync_mod.local_scan_block_reason()
                except Exception: pass
                if _blocked: return self._err(_blocked[:600], 409)
                if AGENT.scanning: return self._err("a scan/rescore is already running on this machine", 409)
                AGENT.scan_async("remote admin scan")
                db.log_activity("agent", f"Remote admin action ({who}): scan started", "Scan triggered without physical access to this machine.")
                return self._ok({"ok": True, "action": action, "detail": "scan started"})
            if action == "rescore":
                if AGENT.scanning: return self._err("a scan/rescore is already running on this machine", 409)
                started = _rescore_background()
                db.log_activity("agent", f"Remote admin action ({who}): rescore {'started' if started else 'busy'}", "Jobs rescored against the active profile.")
                return self._ok({"ok": True, "action": action, "started": started})
            if action == "agent_pause":
                AGENT.set_enabled(False)
                db.log_activity("agent", f"Remote admin action ({who}): agent paused", "")
                return self._ok({"ok": True, "action": action})
            if action == "agent_start":
                try: AGENT.set_enabled(True)
                except RuntimeError as e: return self._err(str(e)[:600], 409)
                db.log_activity("agent", f"Remote admin action ({who}): agent started", "")
                return self._ok({"ok": True, "action": action})
            if action == "tunnel_start":
                if cf_mod.server_managed(): return self._err(cf_mod.SERVER_TUNNEL_HINT, 409)
                _s = db.get_settings()
                if not (_s.get("cloud_tunnel_name") and _s.get("cloud_url")):
                    return self._err("no named tunnel is configured on this machine (Settings → Cloud run → create + start it once)", 409)
                return self._ok({"ok": True, "action": action, "tunnel": cf_mod.run_named()})
            if action == "tunnel_stop":
                return self._ok({"ok": True, "action": action, "tunnel": cf_mod.stop()})
            if action == "check_update":
                return self._ok({"ok": True, "action": action, "check": updater.check(db.get_settings())})
            if action == "install_update":
                ok, detail, extra = _admin_install_update(body or {}, self.server)
                if not ok: return self._err(detail[:600], 409)
                return self._ok({"ok": True, "action": action, "detail": detail, **extra})
            return self._err(f"unknown admin action: {action or '(blank)'}", 400)
        if path == "/api/settings":
            # empty string clears a field when explicitly sent as "" — but only
            # for these clearable host/path/URL fields (the settings UI sends
            # "" for them when the input is emptied). Secret fields (passwords,
            # keys) are NOT clearable this way; they use their clear_* flags.
            _clearable = ("smtp_host","smtp_user","smtp_from","imap_host","imap_user",
                          "ai_base_url","cloud_url","update_manifest_url",
                          "update_local_installer","tesseract_cmd","form_browser_path","career_pages","email_signature",
                          "reliefweb_appname")
            patch = {k: v for k, v in (body or {}).items() if v not in (None, "") or k in _clearable}
            for k in _clearable:
                if k in (body or {}): patch[k] = body[k]
            if (body or {}).get("clear_smtp_pass"): patch["smtp_pass"] = ""
            if (body or {}).get("clear_ai_key"): patch["ai_api_key"] = ""
            if (body or {}).get("clear_imap_pass"): patch["imap_pass"] = ""
            if (body or {}).get("clear_github_token"): patch["github_token"] = ""
            # model pool: blank api_key means "keep the saved key" — matched
            # by id, or by (base_url, model) for client flows that mint a
            # fresh entry id (setup wizard), so a saved key can never be
            # silently wiped by re-saving a form with the key field blank.
            if "ai_models_pool" in patch:
                try:
                    new_pool = json.loads(patch["ai_models_pool"])
                    if isinstance(new_pool, list):
                        patch["ai_models_pool"] = json.dumps(
                            llm.preserve_pool_keys(new_pool, db.get_settings()))
                except Exception:
                    patch.pop("ai_models_pool", None)
            s = db.set_settings(patch)
            # keep profile mode/threshold in sync
            if "automation_mode" in patch or "match_threshold" in patch:
                db.update_profile({"automation_mode": s.get("automation_mode","hybrid"),
                                   "match_threshold": s.get("match_threshold",55)})
            return self._ok(_pub_settings(s))
        if path == "/api/agent/start":
            try:
                AGENT.set_enabled(True)
            except RuntimeError as e:
                return self._err(str(e)[:600], 409)
            return self._ok({"enabled": True})
        if path == "/api/agent/pause":
            AGENT.set_enabled(False)
            return self._ok({"enabled": False})
        if path == "/api/agent/scan-now":
            try:
                _blocked = cloudsync_mod.local_scan_block_reason()
            except Exception:
                _blocked = ""
            if _blocked:
                return self._err(_blocked[:600], 409)
            AGENT.scan_async("manual scan now"); return self._ok({"scanning": True})
        if path == "/api/agent/rediscover":
            _rr = AGENT.rediscover()
            if not _rr.get("ok"): return self._err(_rr.get("detail", "cannot rediscover right now"))
            AGENT.scan_async("fresh rediscover")
            return self._ok({**_rr, "scanning": True})
        if path == "/api/agent/recheck-manual":
            return self._ok(AGENT.recheck_manual_queue())
        if path == "/api/agent/send-pending":
            return self._ok(AGENT.send_pending())
        if path == "/api/agent/cleanup":
            from . import cleanup as _cleanup_mod
            from datetime import datetime as _dtc, timezone as _tzc
            _st = _cleanup_mod.cleanup_artifacts()
            db.set_settings({"last_cleanup_at": _dtc.now(_tzc.utc).isoformat()})
            db.log_activity("agent", "Manual cleanup",
                            f"Removed {_st['items']} artefact(s), freed ~{_st['bytes'] / 1048576:.1f} MB (old builds/installers only — no user data).")
            return self._ok(_st)
        if path == "/api/agent/rescore":
            AGENT.rescore_all(); return self._ok({"ok": True})
        if path == "/api/activity/read":
            db.execute("UPDATE activity SET is_read=1"); return self._ok({"ok": True})
        m = re.match(r"^/api/documents/([\w-]+)/reparse$", path)
        if m:
            doc = db.row("SELECT * FROM documents WHERE id=?", (m.group(1),))
            if not doc or not db.document_visible(doc): return self._err("document not found (belongs to another profile — switch to it first)", 404)
            text = doc.get("extracted_text") or ""
            if not text.strip():
                # Re-run extraction on the stored original (now OCR-capable).
                try:
                    _dp = db.resolve_document_path(doc)
                    raw = _dp.read_bytes() if _dp else b""
                except Exception:
                    raw = b""
                if raw:
                    text, status = docs_mod.extract(doc.get("filename", ""), raw)
                    if text.strip():
                        db.execute("UPDATE documents SET extracted_text=?,extraction_status=? WHERE id=?",
                                   (text, status, doc["id"]))
                if not text.strip():
                    return self._err("no extracted text in this document (scanned/image files need OCR) — upload a text-based PDF/DOCX/TXT CV, or install Tesseract OCR + pytesseract and re-parse")
            suggestion = docs_mod.suggest_profile_fields(text)
            ai_used = False
            settings = db.get_settings()
            if llm.configured_for(settings, "document"):
                ai_sug = llm.extract_profile(settings, text)
                if ai_sug:
                    suggestion = llm.merge_suggestions(suggestion, ai_sug, text); ai_used = True
            db.log_activity("document", f"Document Agent re-parsed: {doc.get('filename','')}",
                            ("AI-enhanced" if ai_used else "Built-in parser") + f" · {len(suggestion)} field(s) suggested for review")
            return self._ok({"suggested_profile": suggestion, "ai_used": ai_used, "category": doc.get("category","")})
        if path == "/api/documents":
            return self._upload(body or {})
        if path == "/api/jobs/scan":
            AGENT.scan_async("manual"); return self._ok({"scanning": True})
        if path == "/api/jobs/manual":
            job = {"title": body.get("title",""), "company": body.get("company",""),
                   "description": body.get("description",""), "requirements": body.get("requirements",""),
                   "location": body.get("location",""), "arrangement": body.get("arrangement",""),
                   "salary": body.get("salary",""), "url": body.get("url",""),
                   "apply_email": body.get("apply_email","") or find_apply_email(body.get("description","")),
                   "source": "Added by you", "published_at": "", "closing_at": body.get("closing_at","")}
            if not job["title"].strip(): return self._err("job title is required")
            jid, is_new = db.upsert_job(job)
            res = score_job(db.get_profile(), db.row("SELECT * FROM jobs WHERE id=?", (jid,)))
            AGENT._score_and_maybe_apply(jid, db.get_profile(), db.get_settings())
            return self._ok({"id": jid, "is_new": is_new, "match": res}, 201)
        m = re.match(r"^/api/jobs/([\w-]+)/restore$", path)
        if m:
            _job = db.row("SELECT * FROM jobs WHERE id=?", (m.group(1),))
            if not _job or not db.job_visible(_job): return self._err("job not found", 404)
            db.execute("UPDATE jobs SET status='discovered' WHERE id=?", (m.group(1),))
            db.log_activity("agent", f"Job restored: {_job.get('title','')}", "Discarded tombstone cleared — the job can be prepared and rescanned again.")
            return self._ok(db.row("SELECT * FROM jobs WHERE id=?", (m.group(1),)))
        m = re.match(r"^/api/jobs/([\w-]+)/prepare$", path)
        if m:
            _pj = db.row("SELECT * FROM jobs WHERE id=?", (m.group(1),))
            if not _pj or not db.job_visible(_pj): return self._err("could not prepare (job not found or duplicate)", 404)
            app = prepare_application(m.group(1), db.get_profile())
            if not app: return self._err("could not prepare (job not found or duplicate)", 404)
            return self._ok(app, 201)
        m = re.match(r"^/api/jobs/([\w-]+)/match$", path)
        if m:
            _mj = db.row("SELECT * FROM jobs WHERE id=?", (m.group(1),))
            if _mj and not db.job_visible(_mj): return self._err("job not found", 404)
            AGENT._score_and_maybe_apply(m.group(1), db.get_profile(), db.get_settings())
            _mf4, _ma4 = db.profile_scope("profile_id", "")
            return self._ok(db.row(f"SELECT * FROM matches WHERE job_id=? AND ({_mf4})", [m.group(1)] + list(_ma4)))
        if path == "/api/applications/discard-bulk":
            _ids = (body or {}).get("ids") or []
            _done = _skip = 0
            for _aid in _ids[:200]:
                _app = db.row("SELECT * FROM applications WHERE id=?", (str(_aid),))
                if not _app or not db.row_visible(_app) or (_app.get("status") or "") in _SUBMITTED_LIKE:
                    _skip += 1; continue
                _discard_application(_app); _done += 1
            db.log_activity("apply", "Bulk discard (applications)", f"Discarded {_done} pending application(s), skipped {_skip} (submitted/closed).")
            return self._ok({"discarded": _done, "skipped": _skip})
        if path == "/api/handoffs/discard-bulk":
            _ids = (body or {}).get("ids") or []
            _done = _skip = 0
            for _hid in _ids[:200]:
                _h = db.row("SELECT * FROM handoffs WHERE id=?", (str(_hid),))
                if not _h or _h.get("status") != "pending" or not _h.get("application_id"):
                    _skip += 1; continue
                _app = db.row("SELECT * FROM applications WHERE id=?", (_h["application_id"],))
                if not _app or not db.row_visible(_app) or (_app.get("status") or "") in _SUBMITTED_LIKE:
                    _skip += 1; continue
                _discard_application(_app); _done += 1
            db.log_activity("apply", "Bulk discard (handoffs)", f"Discarded {_done} manual handoff(s), skipped {_skip}.")
            return self._ok({"discarded": _done, "skipped": _skip})
        if path == "/api/jobs/discard-bulk":
            _ids = (body or {}).get("ids") or []
            _done = _skip = 0
            for _jid in _ids[:300]:
                _j = db.row("SELECT id, status, profile_id FROM jobs WHERE id=?", (str(_jid),))
                _af4, _aa4 = db.profile_scope("profile_id", "")
                if not _j or not db.job_visible(_j) or (_j.get("status") or "") == "discarded" or db.row(f"SELECT id FROM applications WHERE job_id=? AND ({_af4})", [str(_jid)] + list(_aa4)):
                    _skip += 1; continue
                db.execute("UPDATE jobs SET status='discarded' WHERE id=?", (str(_jid),)); _done += 1
            db.log_activity("agent", "Bulk discard (jobs)", f"Tombstoned {_done} job(s), skipped {_skip} (already discarded or has an application).")
            return self._ok({"discarded": _done, "skipped": _skip})
        if path == "/api/jobs/discard-filtered":
            _q = {k: [str(v)] for k, v in (body or {}).items() if v not in (None, "")}
            _sql, _args = _jobs_query(_q)
            _rows = db.rows(_sql, _args)
            _done = 0
            for _r in _rows:
                if _r.get("app_status") or (_r.get("status") or "") == "discarded": continue
                db.execute("UPDATE jobs SET status='discarded' WHERE id=?", (_r["id"],)); _done += 1
            db.log_activity("agent", "Discard filtered jobs", f"Tombstoned {_done} of {len(_rows)} job(s) matching the current Jobs filters.")
            return self._ok({"discarded": _done, "matched": len(_rows)})
        m = re.match(r"^/api/applications/([\w-]+)/regenerate$", path)
        if m:
            _ra = db.row("SELECT * FROM applications WHERE id=?", (m.group(1),))
            if not _ra or not db.row_visible(_ra): return self._err("not found", 404)
            _app2, _err = regenerate_application(m.group(1), ((body or {}).get("style") or "standard"))
            if not _app2: return self._err(_err or "could not regenerate", 400)
            return self._ok(_app2)
        m = re.match(r"^/api/applications/([\w-]+)/(approve|submit|status)$", path)
        if m:
            aid, action = m.group(1), m.group(2)
            app = db.row("SELECT * FROM applications WHERE id=?", (aid,))
            if not app or not db.row_visible(app): return self._err("not found", 404)
            if action == "approve":
                if app["status"] == "Awaiting approval":
                    db.execute("UPDATE applications SET status='Prepared',updated_at=? WHERE id=?", (db.now_iso(), aid))
                    db.add_event(aid, "Approved", "Approved by user — ready to send")
                return self._ok(db.row("SELECT * FROM applications WHERE id=?", (aid,)))
            if action == "submit":
                ok, detail = submit_application(aid)
                return self._ok({"ok": ok, "detail": detail, "application": db.row("SELECT * FROM applications WHERE id=?", (aid,))})
            # status
            st = (body or {}).get("status", "")
            allowed = ["Prepared","Awaiting approval","Submitted","Manual action required","Follow-up due",
                       "Interview","Assessment requested","Rejected","Offer received","Accepted","Declined","Withdrawn","Failed / expired"]
            if st not in allowed: return self._err("invalid status")
            db.execute("UPDATE applications SET status=?,updated_at=? WHERE id=?", (st, db.now_iso(), aid))
            db.add_event(aid, f"Status → {st}", (body or {}).get("note",""))
            return self._ok(db.row("SELECT * FROM applications WHERE id=?", (aid,)))
        m = re.match(r"^/api/handoffs/([\w-]+)/assist$", path)
        if m:
            h = db.row("SELECT * FROM handoffs WHERE id=?", (m.group(1),))
            if not h: return self._err("handoff not found", 404)
            if h.get("status") != "pending": return self._err("this handoff is already closed")
            job = db.row("SELECT * FROM jobs WHERE id=?", (h.get("job_id"),))
            if not job: return self._err("job not found", 404)
            app = db.row("SELECT * FROM applications WHERE id=?", (h.get("application_id"),)) if h.get("application_id") else None
            if app is not None and not db.row_visible(app): return self._err("handoff not found", 404)
            cv_doc = db.latest_cv_document()
            _cpath = db.resolve_document_path(cv_doc) if cv_doc else None
            cv_path = str(_cpath) if _cpath else None
            started, detail = formfill.start_assist(job, app or {}, db.get_profile(), cv_path, h["id"])
            if not started: return self._err(detail)
            db.log_activity("handoff", f"Assisted form opening: {job.get('title','')}", detail)
            return self._ok({"ok": True, "detail": detail})
        m = re.match(r"^/api/handoffs/([\w-]+)/(complete|skip)$", path)
        if m:
            hid, action = m.group(1), m.group(2)
            h = db.row("SELECT * FROM handoffs WHERE id=?", (hid,))
            if not h: return self._err("not found", 404)
            if h.get("application_id"):
                _ha = db.row("SELECT * FROM applications WHERE id=?", (h["application_id"],))
                if _ha is not None and not db.row_visible(_ha): return self._err("not found", 404)
            st = "completed" if action == "complete" else "skipped"
            db.execute("UPDATE handoffs SET status=? WHERE id=?", (st, hid))
            if h.get("application_id"):
                if action == "complete":
                    db.execute("UPDATE applications SET status='Submitted',submitted_at=?,updated_at=? WHERE id=?",
                               (db.now_iso(), db.now_iso(), h["application_id"]))
                    db.add_event(h["application_id"], "Handoff completed by user", "User confirmed manual submission")
                else:
                    db.execute("UPDATE applications SET status='Withdrawn',updated_at=? WHERE id=?", (db.now_iso(), h["application_id"]))
                    db.add_event(h["application_id"], "Handoff skipped", "User chose not to pursue")
            return self._ok({"ok": True})
        if path == "/api/messages":
            subj = (body or {}).get("subject",""); excerpt = (body or {}).get("excerpt","") or (body or {}).get("body","")
            cat = (body or {}).get("category") or mailer.classify(subj, excerpt)
            if cat == "Other":
                ai_cat = llm.classify(db.get_settings(), subj, excerpt)
                if ai_cat: cat = ai_cat
            aid = (body or {}).get("application_id","")
            if aid:
                _ma = db.row("SELECT * FROM applications WHERE id=?", (aid,))
                if _ma is not None and not db.row_visible(_ma): return self._err("application not found", 404)
            db.execute("""INSERT INTO messages(id,application_id,sender,subject,excerpt,category,received_at,deadline,origin,created_at)
              VALUES(?,?,?,?,?,?,?,?,?,?)""",
              (db.new_id(), aid, (body or {}).get("sender","You (manual log)"), subj, excerpt[:2000], cat,
               (body or {}).get("received_at",""), (body or {}).get("deadline",""),
               "cloud" if os.environ.get("JOBPILOT_CLOUD","").strip().lower() in ("1","true","yes") else "local",
               db.now_iso()))
            if aid and cat in ("Interview","Assessment","Offer","Rejected","Acknowledgement"):
                st = {"Interview":"Interview","Assessment":"Assessment requested","Offer":"Offer received",
                      "Rejected":"Rejected","Acknowledgement":"Acknowledged"}[cat]
                db.execute("UPDATE applications SET status=?,updated_at=? WHERE id=?", (st, db.now_iso(), aid))
                db.add_event(aid, cat, subj)
            db.log_activity("inbox", f"Response logged: {cat}", subj)
            return self._ok({"ok": True, "category": cat}, 201)
        if path == "/api/updates/apply":
            if not updater.installer_supported():
                return self._err(updater.SERVER_UPDATE_HINT)
            res = updater.check(db.get_settings())
            if not res.get("update_available"):
                detail = (res.get("error") or
                          f"Already on the latest version (v{res['current']}) — no newer installer found.")
                return self._ok({"applied": False, "detail": detail, "check": res})
            installer = res.get("local_installer") or ""
            try:
                if not installer:
                    if not res.get("installer_url"):
                        return self._err("update found but no installer URL/path is available — set an update manifest URL or local installer path in Settings → App updates")
                    installer = updater.download_installer(res["installer_url"], res["latest"])
            except Exception as e:
                return self._err(f"update download failed: {type(e).__name__}: {e}"[:400])
            # Close first, install second: the detached runner waits for this
            # process to exit, then opens the installer (files unlocked);
            # Inno's postinstall step relaunches the upgraded app.
            if not updater._spawn_upgrade_runner(installer, silent=False):
                return self._err("could not schedule the close-first upgrade runner — installer not launched, app left running")
            detail = (f"JobPilot is closing now; the v{res['latest']} installer opens next — "
                      "follow its steps, your data is kept, and the upgraded app reopens automatically.")
            db.log_activity("update", f"Upgrading to v{res['latest']}", detail)
            notify.push("update", f"Upgrading to v{res['latest']}…",
                        "JobPilot is closing first (files unlocked), then the installer opens. Follow its steps — the upgraded app reopens with a success message.", "settings")
            srv = self.server
            def _shutdown():
                time.sleep(1)
                try: AGENT.request_scan_stop()
                except Exception: pass
                try: AGENT.request_stop()
                except Exception: pass
                try: srv.shutdown()
                except Exception: pass
            threading.Thread(target=_shutdown, daemon=True).start()
            return self._ok({"applied": True, "detail": detail, "version": res["latest"], "installer": installer})
        if path == "/api/gmail/auth-url":
            patch = {}
            if (body or {}).get("gmail_client_id"): patch["gmail_client_id"] = body["gmail_client_id"]
            if (body or {}).get("gmail_client_secret"): patch["gmail_client_secret"] = body["gmail_client_secret"]
            if (body or {}).get("smtp_user"): patch["smtp_user"] = body["smtp_user"]
            if (body or {}).get("smtp_from"): patch["smtp_from"] = body["smtp_from"]
            if patch: db.set_settings(patch)
            s = db.get_settings()
            if not s.get("gmail_client_id") or not s.get("gmail_client_secret"):
                _remote = not _is_loopback_host(self.headers.get("Host") or "")
                return self._err("Add your Google OAuth client ID + secret first (Google Cloud Console → APIs & Services → Credentials → OAuth client — type: "
                                  + ("Web application, with this redirect URI registered: " + _gmail_redirect_uri(self.headers, s) if _remote else "Desktop app")
                                  + ")")
            redirect_uri = _gmail_redirect_uri(self.headers, s)
            state = _secrets.token_urlsafe(24)
            db.set_settings({"gmail_oauth_state": state, "gmail_oauth_redirect": redirect_uri})
            _remote_gmail = not _is_loopback_host(self.headers.get("Host") or "")
            return self._ok({"url": mailer.gmail_auth_url(s["gmail_client_id"], redirect_uri, state),
                             "redirect_uri": redirect_uri, "remote": _remote_gmail,
                             "hint": (f"Register this exact redirect URI on a Web application OAuth client in Google Console: {redirect_uri}"
                                      if _remote_gmail else
                                      "Desktop app client: Google redirects to loopback automatically.")})
        if path == "/api/gmail/exchange":
            # Manual fallback: paste the `code` from the redirect URL instead
            # of using the automatic callback.
            code = ((body or {}).get("code") or "").strip()
            if not code: return self._err("paste the authorization code from Google's redirect URL")
            s = db.get_settings()
            if not s.get("gmail_client_id"): return self._err("Gmail client ID/secret not saved yet")
            try:
                tok = mailer.gmail_exchange_code(s, code, s.get("gmail_oauth_redirect") or "")
            except Exception as e:
                return self._err(f"token exchange failed: {type(e).__name__}: {e}")
            if not tok.get("refresh_token"):
                return self._ok({"ok": False, "detail": "no refresh_token returned — revoke prior access at myaccount.google.com/permissions and retry"})
            db.set_settings({"gmail_refresh_token": tok["refresh_token"], "gmail_oauth_state": ""})
            db.log_activity("email", "Gmail connected (OAuth2, manual code)", "Refresh token stored encrypted")
            return self._ok({"ok": True})
        if path == "/api/gmail/disconnect":
            db.set_settings({"gmail_refresh_token": "", "gmail_oauth_state": ""})
            db.log_activity("email", "Gmail disconnected", "OAuth refresh token removed; app-password SMTP still applies if configured")
            return self._ok({"ok": True})
        if path == "/api/ai/model-save":
            # Per-model Save (Settings → AI agents row button): upsert THIS
            # entry into the saved pool only — other rows' unsaved typing is
            # untouched. A blank key keeps the saved key for the same
            # id/(base_url, model) (preserve_pool_keys), and a pasted key
            # propagates to same-host siblings like the global Save does.
            settings = db.get_settings()
            _raw = {"id": (body or {}).get("id", ""), "label": (body or {}).get("label", ""),
                    "base_url": (body or {}).get("base_url", ""), "model": (body or {}).get("model", ""),
                    "api_key": (body or {}).get("api_key", ""), "enabled": (body or {}).get("enabled", True)}
            if not str(_raw["base_url"] or "").strip() or not str(_raw["model"] or "").strip():
                return self._err("Base URL and Model are required to save a model")
            _saved = llm.preserve_pool_keys([_raw], settings)
            _entry = _saved[0] if _saved else _raw
            _local = "localhost" in (_entry.get("base_url") or "") or "127.0.0.1" in (_entry.get("base_url") or "")
            if _entry.get("enabled", True) and not _entry.get("api_key") and not _local:
                return self._err("API key missing for this model — paste the key (or disable the row), then Save")
            _pool = llm.get_pool(settings)
            _idx = next((i for i, e in enumerate(_pool)
                         if e.get("id") == _entry.get("id")
                         or (e.get("base_url") == _entry.get("base_url") and e.get("model") == _entry.get("model"))), None)
            if _idx is None:
                _pool.append(_entry)
            else:
                _pool[_idx] = _entry
            _pool = llm.preserve_pool_keys(_pool, settings)
            db.set_settings({"ai_models_pool": json.dumps(_pool)})
            db.log_activity("ai", f"AI model saved: {_entry.get('label') or _entry.get('model')}",
                            f"{_entry.get('base_url')} · {_entry.get('model')} · {'enabled' if _entry.get('enabled', True) else 'disabled'}")
            _pub = _pub_settings(db.get_settings())
            return self._ok({"ok": True, "ai_models_pool": _pub.get("ai_models_pool", []),
                             "ai_configured": _pub.get("ai_configured", False), "ai_model": _pub.get("ai_model", "")})
        if path == "/api/ai/test":
            settings = db.get_settings()
            _entry = None
            if isinstance(body, dict) and (body.get("base_url") or "").strip() and (body.get("model") or "").strip():
                # Test THIS entry (setup wizard): its key may be blank in the
                # form when it is already saved — test_connection preserves
                # the stored key server-side by (base_url, model).
                _entry = {"base_url": body.get("base_url"), "model": body.get("model"),
                          "api_key": body.get("api_key") or ""}
            if _entry is None and not llm.configured(settings):
                return self._err("AI not configured — add API key, base URL and model in Settings")
            try:
                _res = llm.test_connection(settings, _entry)
            except Exception as e:
                return self._err(f"AI connection failed: {e}")
            if _res.get("model_listed") is False:
                _res["detail"] = (f"model '{_res.get('model')}' connected but is not in the provider's "
                                  "model list — check the model spelling")
            return self._ok(_res)
        if path == "/api/profession-templates/from-cv":
            # Tailor a custom template from the user's own CV: configured AI
            # models first (extensive reasoning, pool fallthrough), built-in
            # parser template as fallback. The result is saved as a custom
            # template and returned for the picker to apply immediately.
            _doc = None
            _did = (body or {}).get("document_id")
            if _did:
                _cand = db.row("SELECT * FROM documents WHERE id=?", (_did,))
                _doc = _cand if (_cand and db.document_visible(_cand)) else None
            if not _doc:
                _doc = db.latest_cv_document(min_text=201)
            _text = (_doc or {}).get("extracted_text") or ""
            if not _text.strip():
                return self._err("Upload a CV first (Career Vault or the wizard CV step), then create your custom template from it.")
            _settings = db.get_settings()
            _local = docs_mod.suggest_profile_fields(_text)
            _tpl, _source = None, ""
            if llm.configured_for(_settings, "document"):
                _gen = llm.generate_custom_template(_settings, _text, _local)
                if _gen:
                    _tpl, _model = _gen
                    _source = f"AI ({_model})" if _model else "AI"
            if _tpl is None:
                _match = professions_mod.match_template(_text)
                if not _match:
                    return self._err("Could not tailor a template from this CV — no matching profession found. Connect an AI model in Settings and retry, or pick a standard template.")
                _tpl = {"label": f"{_match['label']} — tailored from your CV",
                        "description": _match.get("description", ""),
                        "target_titles": list(_match["target_titles"]),
                        "skills": [s.strip() for s in str(_local.get("skills") or "").split(",") if s.strip()],
                        "industries": [s.strip() for s in str(_local.get("industries") or "").split(",") if s.strip()]
                                      or list(_match.get("industries", []))}
                _source = "built-in parser"
            try: _custom = json.loads(_settings.get("custom_profession_templates") or "[]")
            except Exception: _custom = []
            if not isinstance(_custom, list): _custom = []
            try:
                _clean = professions_mod.validate_custom_template(
                    _tpl, [c.get("id") for c in _custom if isinstance(c, dict)])
            except ValueError as e:
                return self._err(str(e))
            _custom.append(_clean)
            db.set_settings({"custom_profession_templates": json.dumps(_custom)})
            db.log_activity("document", f"Custom template created from CV: {_clean['label']}",
                            f"{_source} · {len(_clean['target_titles'])} target titles · {_doc.get('filename','')}")
            return self._ok({**_clean, "custom": True, "source": _source})
        if path == "/api/profession-templates/custom":
            _raw = (body or {}).get("template") or {}
            try: _custom = json.loads(db.get_settings().get("custom_profession_templates") or "[]")
            except Exception: _custom = []
            if not isinstance(_custom, list): _custom = []
            try:
                _clean = professions_mod.validate_custom_template(
                    _raw, [c.get("id") for c in _custom if isinstance(c, dict)])
            except ValueError as e:
                return self._err(str(e))
            _custom.append(_clean)
            db.set_settings({"custom_profession_templates": json.dumps(_custom)})
            return self._ok({**_clean, "custom": True})
        if path == "/api/profession-templates/custom-delete":
            _tid = str((body or {}).get("id") or "")
            try: _custom = json.loads(db.get_settings().get("custom_profession_templates") or "[]")
            except Exception: _custom = []
            if not isinstance(_custom, list): _custom = []
            _kept = [c for c in _custom if not (isinstance(c, dict) and c.get("id") == _tid)]
            if len(_kept) == len(_custom):
                return self._err("custom template not found")
            db.set_settings({"custom_profession_templates": json.dumps(_kept)})
            return self._ok({"ok": True, "deleted": _tid})
        if path == "/api/sources/discover-ai":
            # Seeded sources stay the baseline; AI (or the curated catalogue
            # when no model is configured) proposes NEW candidates and every
            # one is live-validated before the user can add it.
            _settings = db.get_settings(); _profile = db.get_profile()
            _existing_urls = discovery_mod._existing_source_urls(_settings)
            _existing_list = list(discovery_mod.FETCHERS.keys()) + sorted(_existing_urls)
            _cands, _model = llm.suggest_sources(_settings, _profile, _existing_list)
            if _cands:
                _source = f"AI ({_model}) + catalogue" if _model else "AI + catalogue"
                _seen = {str(c.get("url") or "").rstrip("/") for c in _cands}
                _cands = list(_cands) + discovery_mod.builtin_source_suggestions(
                    _profile, set(_existing_urls) | _seen, limit=6)
            else:
                _cands = discovery_mod.builtin_source_suggestions(_profile, _existing_urls)
                _source = "built-in catalogue"
            _validated = discovery_mod.validate_source_candidates(_cands, _existing_urls)
            db.log_activity("agent", "Source discovery run",
                            f"{_source} · {len(_validated)} candidate(s) checked live")
            return self._ok({"candidates": _validated, "source": _source})
        if path == "/api/sources/add-custom":
            _want = (body or {}).get("sources") or []
            if not isinstance(_want, list) or not _want:
                return self._err("select at least one source to add")
            _settings = db.get_settings()
            _existing_urls = discovery_mod._existing_source_urls(_settings)
            # Re-validate server-side — never trust the client's verdicts.
            _checked = discovery_mod.validate_source_candidates(_want[:10], _existing_urls)
            _pages = [u.strip() for u in re.split(r"[\s,;]+", _settings.get("career_pages") or "") if u.strip()]
            _page_keys = {u.rstrip("/").lower() for u in _pages}
            try: _custom = json.loads(_settings.get("custom_sources") or "[]")
            except Exception: _custom = []
            if not isinstance(_custom, list): _custom = []
            _src_ids = [s.strip() for s in (_settings.get("sources") or "").split(",") if s.strip()]
            _added, _skipped = [], []
            for _c in _checked:
                if not _c.get("valid"):
                    _skipped.append({"url": _c.get("url"), "reason": _c.get("detail") or "not live"})
                    continue
                _url = _c["url"]
                if _c.get("kind") in ("career_page", "job_board"):
                    if _url.rstrip("/").lower() in _page_keys:
                        _skipped.append({"url": _url, "reason": "already in your career watchlist"}); continue
                    _pages.append(_url); _page_keys.add(_url.rstrip("/").lower())
                    _added.append({"name": _c.get("name") or _url, "url": _url, "kind": "career_page"})
                    if "careers" not in [s.lower() for s in _src_ids]:
                        _src_ids.append("careers")
                else:
                    if any(isinstance(e, dict) and e.get("url") == _url for e in _custom):
                        _skipped.append({"url": _url, "reason": "feed already added"}); continue
                    import hashlib as _hl
                    _sid = "custom-rss-" + _hl.md5(_url.encode()).hexdigest()[:6]
                    _custom.append({"id": _sid, "name": _c.get("name") or _sid, "url": _url, "kind": "rss_feed"})
                    if _sid not in _src_ids: _src_ids.append(_sid)
                    _added.append({"name": _c.get("name") or _sid, "url": _url, "kind": "rss_feed", "id": _sid})
            if _added:
                db.set_settings({"career_pages": "\n".join(_pages),
                                 "custom_sources": json.dumps(_custom),
                                 "sources": ",".join(_src_ids)})
                db.log_activity("agent", f"Added {len(_added)} discovered source(s)",
                                ", ".join(str(a.get("name") or a.get("url")) for a in _added)[:300])
            return self._ok({"added": _added, "skipped": _skipped})
        m = re.match(r"^/api/jobs/([\w-]+)/ai-summary$", path)
        if m:
            settings = db.get_settings()
            if not llm.configured_for(settings, "matching"):
                return self._err("Matching Agent is on local rules — enable its AI in Settings (AI provider + agent toggle) for an AI summary")
            job = db.row("SELECT * FROM jobs WHERE id=?", (m.group(1),))
            _mf5, _ma5 = db.profile_scope("profile_id", "")
            match = db.row(f"SELECT * FROM matches WHERE job_id=? AND ({_mf5})", [m.group(1)] + list(_ma5))
            if not job or not db.job_visible(job) or not match: return self._err("job/match not found", 404)
            summary = llm.summarize_match(settings, db.get_profile(), job, match)
            if not summary: return self._err("AI summary failed — check provider settings/connection")
            db.log_activity("ai", "Matching Agent (AI) explained a match", f"{job.get('title','')} · score {match.get('score')}")
            return self._ok({"summary": summary, "model": llm.agent_cfg(settings, "matching")[1]})
        if path == "/api/unlock":
            if not account_mod.locked(): return self._ok({"unlocked": True})
            _ip = self.client_address[0] if self.client_address else ""
            if _unlock_rate_limited(_ip):
                return self._err("too many failed sign-in attempts — wait a few minutes and try again", 429)
            _pw = (body or {}).get("password","")
            _pid = str((body or {}).get("profile_id") or "").strip()
            # Standalone profile accounts: signing in AS a profile that has its
            # own password requires THAT password; the main profile (and legacy
            # profiles without one) use the account password.
            _ok = (db.verify_profile_password(_pid, _pw)
                   if _pid and _pid != "main" and db.profile_has_password(_pid)
                   else account_mod.verify(_pw))
            if not _ok:
                _unlock_failed(_ip)
                return self._err("wrong password" + (f" for this profile" if _pid and _pid != "main" else ""), 401)
            _unlock_clear(_ip)
            # Signing in AS a profile activates that profile atomically: the
            # password check above already proved its own password (or the
            # account password for main/legacy), so no second unauthenticated
            # switch is needed — and the old profile's background work stops.
            _target = _pid or db.active_profile_id()
            _switched = False
            _rescoring = False
            if _target and _target != db.active_profile_id():
                if AGENT.scanning:
                    return self._err("a scan/rescore is running — wait for it to finish, then sign in to that profile (only one profile runs at a time)", 409)
                _pause_for_signout()
                try:
                    _prof = db.switch_profile(_target)
                    _switched = True
                    _rescoring = _rescore_background()
                    _refresh_active_profile_async()
                    db.log_activity("account", f"Signed in as {(_prof or {}).get('label') or _target}",
                                    "Only this profile runs; jobs are rescoring against it." if _rescoring
                                    else "Only this profile runs.")
                except ValueError as _e:
                    return self._err(str(_e)[:300], 404)
            _SESSIONS.discard(_session_token(self.headers))
            tok = _secrets.token_hex(24); _SESSIONS.add(tok)
            payload = _json({"unlocked": True, "profile_id": _target,
                             "active_id": db.active_profile_id(),
                             "switched": _switched, "rescoring": _rescoring})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", f"jp_session={tok}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{_cookie_suffix(self.headers)}")
            self.send_header("Content-Length", str(len(payload))); self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(payload)
            return
        if path == "/api/logout":
            # Pause the outgoing profile's background work and release its
            # local executor lease before signing out, so switching to another
            # account can never leave two profiles (or local + cloud) running.
            _pause_for_signout()
            _SESSIONS.discard(_session_token(self.headers))
            payload = _json({"ok": True})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Set-Cookie", "jp_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0")
            self.send_header("Content-Length", str(len(payload))); self.send_header("Cache-Control", "no-store")
            self.end_headers(); self.wfile.write(payload)
            return
        if path == "/api/account":
            if db.active_profile_id() != "main":
                # Other profiles' consoles manage only their own identity;
                # account security (password, lock, setup) belongs to main.
                _prof = db.get_profile()
                db.update_profile({"full_name": (body or {}).get("name") or _prof.get("full_name", ""),
                                   "email": (body or {}).get("email") or _prof.get("email", "")})
                db.log_activity("account", "Profile identity updated", db.get_profile().get("email", ""))
                return self._ok_session(_account_view())
            pw = (body or {}).get("password") or None
            if pw and len(pw.strip()) < 8: return self._err("password must be at least 8 characters")
            out = account_mod.update(name=(body or {}).get("name"), email=(body or {}).get("email"),
                                     password=pw, require_lock=(body or {}).get("require_lock"),
                                     setup_complete=(body or {}).get("setup_complete"))
            db.log_activity("account", "Account updated", out.get("email",""))
            return self._ok_session(out)
        if path == "/api/account/password":
            if db.active_profile_id() != "main":
                return self._err("The account password is managed from the main profile — switch to main (with the account password) to change it. Use 'Its sign-in password' to change this profile's own password.", 403)
            new_pw = (body or {}).get("new_password") or ""
            if len(new_pw.strip()) < 8: return self._err("new password must be at least 8 characters")
            cur = account_mod.public()
            if cur["has_password"] and not account_mod.verify((body or {}).get("current_password","")):
                return self._err("current password is wrong", 401)
            return self._ok_session(account_mod.update(password=new_pw))
        if path == "/api/account/avatar":
            if db.active_profile_id() != "main":
                return self._err("The account avatar is managed from the main profile", 403)
            try: data = account_mod.decode_b64((body or {}).get("content_b64",""))
            except Exception as e: return self._err(str(e))
            if not data: return self._err("empty image")
            account_mod.set_avatar((body or {}).get("filename","avatar.png"), data)
            return self._ok(account_mod.public())
        if path in ("/api/cloud/sync-up", "/api/cloud/sync-down", "/api/cloud/gh/dispatch",
                    "/api/cloud/gh/schedule", "/api/cloud/gh/cron"):
            try:
                if path == "/api/cloud/sync-up":
                    _r = cloudsync_mod.sync_up()
                    db.log_activity("cloud", "Cloud bundle synced ↑ (seed)", f"{_r.get('files')} files pushed to the cloud-data branch")
                elif path == "/api/cloud/sync-down":
                    _r = cloudsync_mod.sync_down()
                    db.log_activity("cloud", "Cloud bundle synced ↓ (pull)", f"Latest cloud state downloaded (backup: {_r.get('backup')})")
                elif path == "/api/cloud/gh/dispatch":
                    _r = cloudsync_mod.dispatch_run()
                    db.log_activity("cloud", "Cloud scan dispatched (GitHub Actions)", "One headless cloud run triggered from Cloud Hub")
                    if _r.get("local_paused"):
                        _r["local_agent_paused"] = True
                elif path == "/api/cloud/gh/schedule":
                    _want = bool((body or {}).get("enabled"))
                    _r = cloudsync_mod.set_schedule_enabled(_want)
                    db.log_activity("cloud", f"Cloud schedule {'resumed' if _r.get('enabled') else 'paused'} (GitHub Actions)", "")
                    if _r.get("local_paused"):
                        _r["local_agent_paused"] = True
                else:
                    _r = cloudsync_mod.set_cron((body or {}).get("cron", ""))
                    db.log_activity("cloud", f"Cloud scan schedule -> {_r.get('cron')}", "Workflow cron updated on GitHub")
                return self._ok(_r)
            except Exception as e:
                return self._err(str(e)[:600])
        if path == "/api/cloud/report-now":
            _out = send_report()
            try:
                from datetime import datetime as _dtc3
                db.set_settings({"last_report_date": _dtc3.now().date().isoformat()})
            except Exception:
                pass
            return self._ok({k: _out.get(k) for k in ("sent", "detail", "path")})
        if path == "/api/cloud/login/start":
            try: cf_mod.ensure_cloudflared()  # one-time download on first tunnel use
            except Exception as e: return self._err(str(e)[:500])
            return self._ok(cf_mod.start_login())
        if path == "/api/cloud/named/setup":
            try: return self._ok(cf_mod.setup_named((body or {}).get("name"), (body or {}).get("hostname"), self.server.server_address[1]))
            except Exception as e: return self._err(str(e)[:500])
        if path == "/api/cloud/named/run":
            try: return self._ok(cf_mod.run_named(self.server.server_address[1]))
            except Exception as e: return self._err(str(e)[:500])
        if path == "/api/cloud/quick/start":
            try: return self._ok(cf_mod.start_quick(self.server.server_address[1]))
            except Exception as e: return self._err(str(e)[:500])
        if path == "/api/cloud/stop":
            if cf_mod.server_managed():
                return self._err(cf_mod.SERVER_TUNNEL_HINT)
            return self._ok(cf_mod.stop())
        if path == "/api/app/quit":
            if account_mod.server_exposed():
                return self._err("This is the remote server — don't quit it from the browser. Stop it on the host instead (docker compose stop / systemctl stop), or just leave it running; quitting here would only kill the container.")
            def _quit(srv):
                time.sleep(0.4)
                try: cf_mod.stop()
                except Exception: pass
                try: AGENT.request_stop()
                except Exception: pass
                try: srv.shutdown()
                except Exception: pass
            threading.Thread(target=_quit, args=(self.server,), daemon=True).start()
            return self._ok({"ok": True, "quitting": True})
        if path == "/api/notify/test":
            notify.push("test", "JobPilot test notification",
                        "Push notifications are working. New applications and replies will alert you here.", "overview")
            return self._ok({"ok": True, "note": ("In-app notification recorded (server mode: browser notifications fire while a JobPilot tab is open; Windows toasts are desktop-only)."
                                                  if account_mod.server_exposed() else
                                                  "In-app notification recorded; Windows toast + browser notification fire when enabled.")})
        m = re.match(r"^/api/blockers/([\w-]+)/ai-fix$", path)
        if m:
            prop = blockers_mod.propose_fix(m.group(1))
            if not prop: return self._err("blocker not found (it may already be resolved)", 404)
            return self._ok(prop)
        m = re.match(r"^/api/blockers/([\w-]+)/apply-fix$", path)
        if m:
            ok, detail = blockers_mod.apply_fix(m.group(1), (body or {}).get("proposal") or {})
            return self._ok({"ok": ok, "detail": detail, "blockers": blockers_mod.compute()})
        if path == "/api/data/reset":
            db.reset_all(); AGENT.set_enabled(False)
            db.log_activity("data", "Data reset", "All local JobPilot data cleared")
            return self._ok({"ok": True})
        return self._err("not found", 404)

    def _upload(self, body):
        fname = body.get("filename","") or "document"
        b64 = body.get("content_b64","")
        if not b64 or len(b64) > MAX_B64: return self._err("file missing or too large (max ~16 MB)")
        try: data = base64.b64decode(b64, validate=False)
        except Exception: return self._err("invalid file data")
        if len(data) > 16 * 1024 * 1024: return self._err("file too large (max 16 MB)")
        text, status = docs_mod.extract(fname, data)
        cat = body.get("category") or docs_mod.classify(fname, text)
        if cat not in docs_mod.CATEGORIES:  # user-chosen category (validated) wins; anything else falls back to auto-classify
            cat = docs_mod.classify(fname, text)
        did = db.new_id()
        dest = db.VAULT_DIR / f"{did}_{re.sub(r'[^A-Za-z0-9._-]+','_',fname)[:80]}"
        dest.write_bytes(data)
        db.execute("""INSERT INTO documents(id,filename,category,mime,size,storage_path,extracted_text,
          extraction_status,created_at,profile_ref) VALUES(?,?,?,?,?,?,?,?,?,?)""",
          (did, fname, cat, body.get("mime",""), len(data), str(dest), text, status, db.now_iso(), db.active_profile_id()))
        suggestion = docs_mod.suggest_profile_fields(text)
        ai_used = False
        settings = db.get_settings()
        if llm.configured_for(settings, "document"):
            ai_sug = llm.extract_profile(settings, text)
            if ai_sug:
                suggestion = llm.merge_suggestions(suggestion, ai_sug, text); ai_used = True
        db.log_activity("document", f"Document added: {fname}",
                        f"{cat} · {status}" + (" · Document Agent (AI) extracted profile facts" if ai_used else ""))
        return self._ok({"id": did, "category": cat, "extraction_status": status, "ai_used": ai_used,
                         "excerpt": text[:500], "suggested_profile": suggestion,
                         "message": "Review the suggestion in My Profile — nothing was saved to your profile automatically."}, 201)

    # PUT ----------------------------------------------------------------------
    def _put(self, path, body):
        m = re.match(r"^/api/documents/([\w-]+)$", path)
        if m:
            d = db.row("SELECT * FROM documents WHERE id=?", (m.group(1),))
            if not d or not db.document_visible(d): return self._err("not found (belongs to another profile — switch to it first)", 404)
            patch = {k: body[k] for k in ("category","verified","issuer","issue_date","expiry_date") if k in (body or {})}
            if patch:
                cols = ", ".join(f"{k}=?" for k in patch)
                db.execute(f"UPDATE documents SET {cols} WHERE id=?", (*patch.values(), m.group(1)))
            return self._ok(db.row("SELECT * FROM documents WHERE id=?", (m.group(1),)))
        return self._err("not found", 404)

    # DELETE ---------------------------------------------------------------------
    def _delete(self, path):
        m = re.match(r"^/api/profiles/([\w-]+)$", path)
        if m:
            if db.active_profile_id() not in ("main", m.group(1)):
                return self._err("only the main account can delete another profile", 403)
            if m.group(1) == db.active_profile_id() and AGENT.scanning:
                return self._err("a scan/rescore is running on this profile — wait for it to finish, then delete it", 409)
            try:
                db.delete_profile(m.group(1))
            except Exception as e:
                return self._err(str(e)[:300], 409)
            db.log_activity("profile", f"Profile account deleted: {m.group(1)}", "The standalone account was deleted entirely with all its data (own password, fields, email setup, Vault documents/CV files, jobs/applications/activity history) — nothing merged into main.")
            return self._ok({"profiles": _profiles_for_view(self._authed()), "active_id": db.active_profile_id()})
        m = re.match(r"^/api/linked/([\w-]+)$", path)
        if m:
            if db.active_profile_id() != "main": return self._err("Linked-machine admin actions are main-account only — switch to the main profile first", 403)
            linked_mod.remove_account(m.group(1))
            return self._ok({"accounts": linked_mod.list_accounts()})
        m = re.match(r"^/api/documents/([\w-]+)$", path)
        if m:
            d = db.row("SELECT * FROM documents WHERE id=?", (m.group(1),))
            if d and not db.document_visible(d):
                return self._err("not found (belongs to another profile — switch to it first)", 404)
            if d:
                try:
                    _dp = db.resolve_document_path(d)
                    if _dp: _dp.unlink(missing_ok=True)
                except Exception: pass
                db.execute("DELETE FROM documents WHERE id=?", (m.group(1),))
            return self._ok({"ok": True})
        m = re.match(r"^/api/messages/([\w-]+)$", path)
        if m:
            _msg = db.row("SELECT * FROM messages WHERE id=?", (m.group(1),))
            if _msg and _msg.get("application_id"):
                _ma = db.row("SELECT * FROM applications WHERE id=?", (_msg["application_id"],))
                if _ma is not None and not db.row_visible(_ma): return self._err("not found", 404)
            db.execute("DELETE FROM messages WHERE id=?", (m.group(1),)); return self._ok({"ok": True})
        m = re.match(r"^/api/applications/([\w-]+)$", path)
        if m:
            # Discard a pending application: remove the draft (and its handoff/
            # events/artifact), unlink any employer replies, keep the job itself
            # so it can be prepared again later from Jobs.
            app = db.row("SELECT * FROM applications WHERE id=?", (m.group(1),))
            if not app or not db.row_visible(app): return self._err("not found", 404)
            _discard_application(app)
            db.log_activity("apply", "Application discarded",
                            f"{app.get('subject','')} — draft removed by user (job kept in Jobs for re-preparing).")
            return self._ok({"ok": True})
        return self._err("not found", 404)

def serve(host="127.0.0.1", port=8765):
    db.connect()
    try: updater.note_version_change()  # "Upgrade successful ✓" run after an in-app/manual upgrade
    except Exception: pass
    def _warm_status_caches():
        # Pay lazy-import/detection costs (Playwright, pytesseract) now, in the
        # background, so the first save/dashboard load isn't punished with them.
        try: formfill.browser_status()
        except Exception: pass
        try: docs_mod.ocr_available()
        except Exception: pass
    threading.Thread(target=_warm_status_caches, daemon=True, name="jobpilot-warmup").start()
    # Mutual exclusion at startup (desktop runs): check the cloud FRESHLY
    # (schedule + queued/running workflow runs). If the cloud executor is
    # active, keep the local agent paused so the two can never send duplicates
    # from diverged copies. Otherwise publish this PC's lease/heartbeat.
    # Fresh installs (setup not finished yet) run this in the background:
    # the GitHub checks can take up to ~30s offline/slow, and a brand-new
    # user's first page must not wait on them before the port even binds.
    # Scanning is setup-gated anyway, so nothing races the auto-pause.
    def _cloud_startup():
        try:
            if not account_mod.server_exposed() and cloudsync_mod.guard_enabled() and cloudsync_mod.cloud_startup_applies():
                _local_on = db.get_settings().get("agent_enabled") == "true"
                _wf = cloudsync_mod.workflow_run_state(timeout=15)
                if _wf.get("reachable"):
                    if _wf.get("active") and _local_on:
                        db.set_settings({"agent_enabled": "false"})
                        db.log_activity("cloud", "Local agent auto-paused (cloud executor active)",
                                        _wf.get("reason") or "GitHub Actions is queueing/running - pause the cloud schedule in Cloud Hub to run locally instead.")
                        _local_on = False
                cloudsync_mod.publish_local_executor_state(_local_on, False, force=True, timeout=10)
                cloudsync_mod.start_local_lock_heartbeat()
            cloudsync_mod.start_auto_sync()
        except Exception:
            pass
    try:
        _setup_done = _setup_ready()
    except Exception:
        _setup_done = True
    if _setup_done:
        _cloud_startup()
    else:
        threading.Thread(target=_cloud_startup, daemon=True, name="jobpilot-cloud-startup").start()
    AGENT.start_thread()
    cf_mod.ensure_persisted(port)
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    def _auto_shutdown():
        try: cloudsync_mod.stop_auto_sync()
        except Exception: pass
        try: cloudsync_mod.stop_local_lock_heartbeat(publish_inactive=True)
        except Exception: pass
        try: AGENT.request_stop()
        except Exception: pass
        try: srv.shutdown()
        except Exception: pass
    try: updater.start_auto_checks(_auto_shutdown)
    except Exception: pass
    return srv
