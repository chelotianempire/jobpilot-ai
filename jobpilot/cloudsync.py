"""Cloud Hub ↔ GitHub Actions controls for the fully-remote setup.

Two families, both used by the Cloud Hub page:

1. **Bundle sync** (same encrypted `cloud-data` branch the scheduled runs
   use, via `jobpilot/clouddata.py`):
   - `sync_up()`   — pack this PC's data (consistent SQLite snapshot) and
     force-push the encrypted bundle. Safe while the app runs.
   - `sync_down()` — pull the latest bundle back. This replaces data files,
     so it stops the agent threads + in-app tunnel, closes the DB, backs up
     the current folder first, unpacks, then reconnects and restarts —
     restoring the backup automatically on any failure. Requires a git
     checkout as the working directory (the .bat sync tools remain the
     fallback for installed-exe runs).

2. **Schedule controls** (GitHub REST API): dispatch a run now,
   enable/disable the workflow schedule, read/edit its cron, list recent
   runs, read the bundle timestamp. Auth: the encrypted `github_token`
   setting when set, otherwise the signed-in `gh` CLI on this PC.
"""
import base64, json, os, re, shutil, subprocess, sys, tempfile, threading, time, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import clouddata, db

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: never flash a console

WORKFLOW = "jobpilot-agent.yml"
_SYNC_LOCK = threading.Lock()
_SYNC_STATE_FILE = "cloud-sync-state.json"
# Notification read-state toggles are local UI convenience only. Treating
# them as data edits used to leave auto-sync "dirty" and create false
# conflicts whenever a scheduled cloud run updated the bundle.
_NON_SUBSTANTIVE_DIRTY = (
    "POST /api/activity/read",
)
_AUTO_STOP = threading.Event()
_AUTO_THREAD = None
# The local desktop app publishes a tiny plaintext lease on its own branch so
# the GitHub workflow can refuse to run while this PC is the active executor.
# It contains no personal data or credentials - only booleans/timestamps.
LOCAL_LOCK_BRANCH = "jobpilot-state"
LOCAL_LOCK_PATH = "local.json"
LOCAL_LOCK_TTL = 240  # seconds; a crashed PC's lease expires safely
_LOCAL_LOCK_WRITE_LOCK = threading.Lock()
_LOCAL_LOCK_BRANCH_READY = False
_LOCAL_STATE = {"active": False, "agent_enabled": False, "scanning": False,
                "last_write_at": 0.0, "last_error": "", "payload": {}}
_HEARTBEAT_STOP = threading.Event()
_HEARTBEAT_THREAD = None


def _cloud_mode():
    return os.environ.get("JOBPILOT_CLOUD", "").strip().lower() in ("1", "true", "yes")


_CRON_RE = re.compile(r"^[\d\*\/,\-]{1,6} [\d\*\/,\-]{1,6} [\d\*\/,\-]{1,6} [\d\*\/,\-]{1,6} [\d\*\/,\-]{1,6}$")
_SLUG_RE = re.compile(r"^[\w.-]+/[\w.-]+$")


def repo_slug(settings=None):
    s = (settings or db.get_settings()).get("github_repo") or "chelotianempire/jobpilot-ai"
    s = str(s).strip()
    if not _SLUG_RE.match(s):
        raise RuntimeError(f"invalid GitHub repo '{s}' — use owner/name")
    return s


def validate_cron(cron):
    c = (cron or "").strip()
    if not _CRON_RE.match(c):
        raise RuntimeError(f"invalid cron expression: {cron!r} (expected 5 fields, e.g. '*/30 * * * *')")
    return c


# --------------------------------------------------------------------------
# GitHub API (token setting, else gh CLI)
# --------------------------------------------------------------------------

def _gh_request(method, path, body=None, timeout=60):
    settings = db.get_settings()
    token = (settings.get("github_token") or "").strip()
    if token:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request("https://api.github.com" + path, data=data, method=method,
            headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                     "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "ignore")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as e:
            detail = ""
            try: detail = (json.loads(e.read().decode("utf-8", "ignore")) or {}).get("message", "")
            except Exception: pass
            raise RuntimeError(f"GitHub API {method} {path} failed: HTTP {e.code} {detail}".strip())
    gh = shutil.which("gh")
    if not gh:
        raise RuntimeError("no GitHub auth available — set a token in Cloud Hub (GitHub connection) "
                           "or sign in with the gh CLI on this PC")
    args = [gh, "api", path]
    if method != "GET":
        args += ["-X", method]
        if body is not None:
            args += ["--input", "-"]
    inp = json.dumps(body) if (body is not None and method != "GET") else None
    r = subprocess.run(args, input=inp, capture_output=True, text=True, timeout=timeout,
                       creationflags=_NO_WINDOW)
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip().replace(token, "***") if token else (r.stderr or r.stdout or "").strip()
        raise RuntimeError(f"GitHub API via gh failed: {err[:300]}")
    raw = (r.stdout or "").strip()
    return json.loads(raw) if raw else {}


def gh_cli_available():
    return bool(shutil.which("gh"))


def dispatch_run():
    prep = prepare_for_cloud()
    _gh_request("POST", f"/repos/{repo_slug()}/actions/workflows/{WORKFLOW}/dispatches", {"ref": "main"})
    return {"dispatched": True, "repo": repo_slug(), "workflow": WORKFLOW, **prep}


def set_schedule_enabled(enabled):
    prep = prepare_for_cloud() if enabled else {}
    verb = "enable" if enabled else "disable"
    # GitHub's enable/disable-workflow REST endpoints use PUT. Sending POST
    # matches no route and GitHub answers 404 ("workflow/repository not found"),
    # which made the Cloud Hub pause button look like a bad repo slug.
    # Some tokens/repos also 404 the FILENAME form of the PUT; retry once
    # with the workflow's numeric id resolved via GET.
    try:
        _gh_request("PUT", f"/repos/{repo_slug()}/actions/workflows/{WORKFLOW}/{verb}")
    except RuntimeError as _e:
        if "404" not in str(_e):
            raise
        _wf = (_gh_request("GET", _workflow_path()) or {})
        _wid = _wf.get("id")
        if not _wid:
            raise
        _gh_request("PUT", f"/repos/{repo_slug()}/actions/workflows/{_wid}/{verb}")
    # Confirm GitHub flipped its reported state (can lag the PUT by seconds)
    # before telling the user it worked. Pausing NEVER cancels a run: an
    # in-flight run finishes normally and scheduled work picks up again on
    # resume — this only waits/log reports the workflow state change.
    _want = "active" if enabled else "disabled"
    _state = "unknown"; _confirmed = False
    _deadline = time.time() + 30
    while time.time() < _deadline:
        _state = schedule_state(timeout=10)
        if _state == _want or (not enabled and str(_state).startswith("disabled")):
            _confirmed = True
            break
        if _state == "unknown":
            break  # unreachable/no auth: don't stall the UI for 30s
        time.sleep(2)
    if _state != "unknown":
        _sched_cache.update(at=time.time(), state=_want if _confirmed else _state)
    return {"enabled": bool(enabled), "confirmed": _confirmed, "state": _state, **prep}


def _workflow_path():
    return f"/repos/{repo_slug()}/actions/workflows/{WORKFLOW}"


_sched_cache = {"at": 0.0, "state": "unknown"}


def schedule_state(timeout=20):
    try:
        return (_gh_request("GET", _workflow_path(), timeout=timeout) or {}).get("state") or "unknown"
    except Exception:
        return "unknown"


def guard_enabled():
    """Mutual-exclusion guards on/off. JOBPILOT_NO_CLOUD_GUARD=1 disables
    them (tests and offline dev — a developer machine's real GitHub state
    must not govern test scans)."""
    return os.environ.get("JOBPILOT_NO_CLOUD_GUARD", "").strip().lower() not in ("1", "true", "yes")


def cloud_startup_applies():
    """Startup cloud mutual-exclusion (auto-pause the local agent + publish
    the executor lease) applies to the MAIN workspace only: other profiles
    run locally regardless of main's cloud schedule (workspace-aware
    guards). Without this, every app restart while Faith is active and the
    cloud schedule is on silently flipped agent_enabled off at startup."""
    try:
        return db.active_profile_id() == "main"
    except Exception:
        return True


def note_schedule_state(state):
    _sched_cache.update(at=time.time(), state=state)


def schedule_state_cached(ttl=300):
    """Schedule state with a short cache — safe to call from scan loops and
    the dashboard. Only successful answers are cached; 'unknown' (offline /
    no auth) is always retried next time."""
    now = time.time()
    if _sched_cache["state"] != "unknown" and now - _sched_cache["at"] < ttl:
        return _sched_cache["state"]
    st = schedule_state(timeout=12)
    if st != "unknown":
        _sched_cache.update(at=now, state=st)
    return st


def last_runs(limit=3):
    try:
        data = _gh_request("GET", f"{_workflow_path()}/runs?per_page={int(limit)}") or {}
        return [{"number": r.get("run_number"), "status": r.get("status"), "conclusion": r.get("conclusion"),
                 "event": r.get("event"), "created_at": r.get("created_at"), "html_url": r.get("html_url")}
                for r in (data.get("workflow_runs") or [])]
    except Exception:
        return []


def _run_summary(r):
    return {"number": r.get("run_number"), "status": r.get("status") or "",
            "conclusion": r.get("conclusion") or "", "event": r.get("event") or "",
            "created_at": r.get("created_at") or "", "html_url": r.get("html_url") or ""}


_wf_state_cache = {"at": 0.0, "state": None}


def workflow_state_cached(timeout=15, ttl=20):
    """workflow_run_state memoized for 20s: start/pause/save-rescore pre-checks
    and the runtime cloud-sync tick reuse it instead of fresh GitHub reads
    (seconds each when GitHub/gh is slow) on every action. Direct
    workflow_run_state() calls stay fresh for verify-after-pause paths."""
    now = time.time()
    if _wf_state_cache["state"] is not None and now - _wf_state_cache["at"] < ttl:
        return dict(_wf_state_cache["state"])
    st = workflow_run_state(timeout=timeout)
    _wf_state_cache.update(at=now, state=st)
    return dict(st)


def workflow_run_state(timeout=15):
    """Fresh GitHub view of the cloud executor. Never raises.

    ``active`` means the workflow schedule is enabled OR a run is queued /
    in progress. Local starts/scans must refuse while this is true (when the
    state is reachable); the cloud workflow has the mirror-image local lease
    check before it runs."""
    out = {"reachable": False, "schedule": "unknown", "runs": [], "active_runs": [],
           "running": False, "active": False, "reason": ""}
    try:
        st = schedule_state(timeout=timeout) or "unknown"
    except Exception:
        st = "unknown"
    out["schedule"] = st
    if st != "unknown":
        out["reachable"] = True
        note_schedule_state(st)
    try:
        data = _gh_request("GET", f"{_workflow_path()}/runs?per_page=10", timeout=timeout) or {}
        runs = list(data.get("workflow_runs") or [])
        out["reachable"] = True
        out["runs"] = [_run_summary(r) for r in runs[:10]]
        out["active_runs"] = [_run_summary(r) for r in runs
                              if str(r.get("status") or "").lower() != "completed"]
        out["running"] = bool(out["active_runs"])
    except Exception:
        pass
    out["active"] = bool(out["running"] or out["schedule"] == "active")
    if out["running"]:
        r = out["active_runs"][0]
        out["reason"] = (f"Cloud workflow run #{r.get('number')} is {r.get('status') or 'queued/running'} "
                         "on GitHub - wait for it to finish before running on this PC.")
    elif out["schedule"] == "active":
        out["reason"] = ("The GitHub cloud schedule is ACTIVE - pause it in Cloud Hub before running "
                         "on this PC, so the same jobs cannot be applied to twice.")
    return out


def local_scan_block_reason(timeout=12):
    """Reason a local desktop scan must not start, or '' when it is safe.

    Uses a fresh GitHub read (schedule + recent runs) rather than the short
    cache so a just-dispatched run cannot slip through. Unknown/offline
    GitHub state does not block local work (the local lease still protects
    the cloud side once the app can reach GitHub)."""
    if _cloud_mode() or not guard_enabled():
        return ""
    try:
        from . import account as _acct
        if _acct.server_exposed():
            return ""
    except Exception:
        pass
    try:
        if db.active_profile_id() != "main":
            return ""  # another profile's local run is unrelated to main's cloud schedule
    except Exception:
        pass
    st = workflow_state_cached(timeout=timeout)
    return st.get("reason") or "" if st.get("reachable") and st.get("active") else ""


def cloud_mode_local_block_reason(timeout=12):
    """Cloud-mode (email-only, auto-send) scans are only allowed on the
    GitHub Actions runner or a live exposed server. A local desktop invoking
    --headless-scan with JOBPILOT_CLOUD=1 would bypass the local executor
    lease and could race the scheduled cloud run. An explicit
    JOBPILOT_ALLOW_LOCAL_CLOUD=1 override still refuses while the cloud
    workflow is active."""
    if not _cloud_mode() or not guard_enabled():
        return ""
    if os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true":
        return ""
    try:
        from . import account as _acct
        if _acct.server_exposed():
            return ""
    except Exception:
        pass
    override = os.environ.get("JOBPILOT_ALLOW_LOCAL_CLOUD", "").strip().lower() in ("1", "true", "yes")
    if override:
        try:
            st = workflow_run_state(timeout=timeout)
            if st.get("reachable") and st.get("active"):
                return ("cloud workflow is active on GitHub ("
                        + (st.get("reason") or "run active")
                        + ") - local cloud-mode scan blocked to prevent duplicate applications")
        except Exception:
            pass
        return ""
    return ("cloud-mode headless scan is disabled on this desktop (it bypasses the "
            "local executor lease and could race the scheduled GitHub Actions run). "
            "Use the scheduled cloud workflow, or start the local agent in the app.")


def prepare_local_agent_start(timeout=20):
    """Desktop guard: check the cloud first, pause its schedule when it is
    idle, then let the caller enable the local agent.

    Raises RuntimeError (and leaves the local agent disabled) when a cloud
    run is queued/in progress or when the schedule cannot be verified off."""
    if _cloud_mode() or not guard_enabled():
        return {"ok": True, "guarded": False, "paused_cloud": False}
    try:
        from . import account as _acct
        if _acct.server_exposed():
            return {"ok": True, "guarded": False, "paused_cloud": False}
    except Exception:
        pass
    try:
        if db.active_profile_id() != "main":
            # Local run belonging to another profile: never blocked by, and
            # never pauses, the main profile's cloud schedule.
            return {"ok": True, "guarded": False, "paused_cloud": False}
    except Exception:
        pass
    # Fresh read here (agent start is a one-off user action, not a poll): a
    # run queued seconds ago must block the start, not hide behind the 20s
    # poll cache. The fresh result also reseeds that cache.
    st = workflow_run_state(timeout=timeout)
    _wf_state_cache.update(at=time.time(), state=dict(st))
    if st.get("running"):
        raise RuntimeError(st.get("reason") or
                           "A cloud workflow run is queued/running on GitHub - local agent not started.")
    paused = False
    if st.get("schedule") == "active":
        try:
            set_schedule_enabled(False)
            paused = True
        except Exception as e:
            raise RuntimeError(
                "The GitHub cloud schedule is ACTIVE and could not be paused "
                f"({type(e).__name__}: {e}). Local agent not started to prevent duplicate applications."
            ) from e
        # Verify the pause took effect and that no run raced in while we did it.
        verify = None
        for _ in range(3):
            verify = workflow_run_state(timeout=timeout)
            if verify.get("schedule") != "active":
                break
            time.sleep(1)
        if verify and verify.get("running"):
            raise RuntimeError("A cloud run started while pausing the schedule - local agent not started "
                               "to prevent duplicate applications.")
        if verify and verify.get("schedule") == "active":
            raise RuntimeError("The GitHub cloud schedule is still active after pausing - local agent not started.")
        if verify and verify.get("schedule") == "unknown":
            raise RuntimeError("Could not verify that the GitHub cloud schedule was paused - local agent not started.")
        db.log_activity("cloud", "Cloud schedule auto-paused (local agent started)",
                        "GitHub Actions runs paused so only this PC sends - resume them from Cloud Hub.")
    return {"ok": True, "guarded": True, "paused_cloud": paused,
            "cloud_schedule": st.get("schedule") or "unknown", "reachable": st.get("reachable", False)}


def prepare_for_cloud(timeout=20):
    """Desktop guard for the opposite direction: before dispatching a cloud
    run or re-enabling its schedule, stop the local agent and verify no local
    scan is in flight. Raises RuntimeError instead of racing the cloud."""
    if _cloud_mode() or not guard_enabled():
        return {"local_paused": False}
    try:
        from . import account as _acct
        if _acct.server_exposed():
            return {"local_paused": False}
    except Exception:
        pass
    if db.active_profile_id() != "main":
        raise RuntimeError("Cloud runs are managed from the main profile — switch to main (with the account password) to dispatch or schedule cloud runs.")
    from .agent import AGENT
    if AGENT.scanning:
        raise RuntimeError("A local scan is currently running on this PC - wait for it to finish "
                           "before starting a cloud run.")
    paused = False
    if AGENT.enabled():
        AGENT.set_enabled(False)
        paused = True
    if AGENT.scanning:  # a scheduled local scan may have started during the pause
        raise RuntimeError("A local scan started on this PC - wait for it to finish before starting a cloud run.")
    publish_local_executor_state(False, False, force=True, timeout=timeout)
    return {"local_paused": paused}


def _contents(path, ref=None):
    q = f"?ref={ref}" if ref else ""
    return _gh_request("GET", f"/repos/{repo_slug()}/contents/{path}{q}") or {}


def get_cron():
    c = _contents(f".github/workflows/{WORKFLOW}", ref="main")
    text = base64.b64decode(c.get("content") or "").decode("utf-8", "ignore")
    m = re.search(r'cron:\s*"([^"]+)"', text)
    return {"cron": m.group(1) if m else "", "sha": c.get("sha") or ""}


def set_cron(cron):
    cron = validate_cron(cron)
    c = _contents(f".github/workflows/{WORKFLOW}", ref="main")
    text = base64.b64decode(c.get("content") or "").decode("utf-8", "ignore")
    if not re.search(r'cron:\s*"[^"]+"', text):
        raise RuntimeError("no cron line found in the workflow file — edit it in the repo instead")
    new_text = re.sub(r'cron:\s*"[^"]+"', f'cron: "{cron}"', text, count=1)
    _gh_request("PUT", f"/repos/{repo_slug()}/contents/.github/workflows/{WORKFLOW}", {
        "message": f"Cloud Hub: scan schedule -> {cron}", "content": base64.b64encode(new_text.encode()).decode(),
        "sha": c.get("sha") or "", "branch": "main"})
    return {"cron": cron}


def bundle_meta():
    try:
        c = _contents("meta.json", ref="cloud-data")
        return json.loads(base64.b64decode(c.get("content") or "").decode("utf-8", "ignore") or "{}")
    except Exception:
        return None


def cloud_run_status():
    """Best-effort GitHub-side status for the Cloud Hub. Never raises:
    every field degrades to ''/[]/None when GitHub is unreachable."""
    try: cron = get_cron().get("cron", "")
    except Exception: cron = ""
    try: slug = repo_slug()
    except Exception: slug = ""
    return {"repo": slug, "token_set": bool((db.get_settings().get("github_token") or "").strip()),
            "gh_cli": gh_cli_available(), "schedule_state": schedule_state(),
            "cron": cron, "last_runs": last_runs(3), "bundle": bundle_meta()}


# --------------------------------------------------------------------------
# Bundle sync
# --------------------------------------------------------------------------

def _in_repo():
    return (Path.cwd() / ".github" / "workflows" / WORKFLOW).is_file()


def _remote_url():
    """Ready-to-use clone/push URL for the cloud-data branch remote."""
    slug = repo_slug()
    base = f"https://github.com/{slug}.git"
    tok = (db.get_settings().get("github_token") or "").strip()
    if not tok and gh_cli_available():
        try:
            r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30,
                               creationflags=_NO_WINDOW)
            tok = (r.stdout or "").strip()
        except Exception:
            tok = ""
    return base.replace("https://", f"https://x-access-token:{tok}@", 1) if tok else base


# --------------------------------------------------------------------------
# Local executor lease (read by the GitHub workflow before every cloud run)
# --------------------------------------------------------------------------

def _ensure_local_lock_branch(timeout=15):
    global _LOCAL_LOCK_BRANCH_READY
    if _LOCAL_LOCK_BRANCH_READY:
        return
    slug = repo_slug()
    try:
        _gh_request("GET", f"/repos/{slug}/git/ref/heads/{LOCAL_LOCK_BRANCH}", timeout=timeout)
        _LOCAL_LOCK_BRANCH_READY = True
        return
    except Exception:
        pass
    main = _gh_request("GET", f"/repos/{slug}/git/ref/heads/main", timeout=timeout) or {}
    sha = (main.get("object") or {}).get("sha") or ""
    if not sha:
        raise RuntimeError("main branch ref not found - cannot create the local-executor lease branch")
    try:
        _gh_request("POST", f"/repos/{slug}/git/refs",
                    {"ref": f"refs/heads/{LOCAL_LOCK_BRANCH}", "sha": sha}, timeout=timeout)
    except Exception:
        # Another writer may have created it between our GET and POST.
        _gh_request("GET", f"/repos/{slug}/git/ref/heads/{LOCAL_LOCK_BRANCH}", timeout=timeout)
    _LOCAL_LOCK_BRANCH_READY = True


def _put_local_lock(payload, timeout=12):
    global _LOCAL_LOCK_BRANCH_READY
    slug = repo_slug()
    _ensure_local_lock_branch(timeout=timeout)
    sha = ""
    try:
        cur = _gh_request("GET", f"/repos/{slug}/contents/{LOCAL_LOCK_PATH}?ref={LOCAL_LOCK_BRANCH}",
                          timeout=timeout) or {}
        sha = str(cur.get("sha") or "")
    except Exception:
        sha = ""
    body = {"message": "JobPilot: local executor lease",
            "content": base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii"),
            "branch": LOCAL_LOCK_BRANCH}
    if sha:
        body["sha"] = sha
    try:
        return _gh_request("PUT", f"/repos/{slug}/contents/{LOCAL_LOCK_PATH}", body, timeout=timeout)
    except Exception:
        # The branch may have been deleted or our cached "ready" flag stale.
        _LOCAL_LOCK_BRANCH_READY = False
        _ensure_local_lock_branch(timeout=timeout)
        try:
            cur = _gh_request("GET", f"/repos/{slug}/contents/{LOCAL_LOCK_PATH}?ref={LOCAL_LOCK_BRANCH}",
                              timeout=timeout) or {}
            if cur.get("sha"):
                body["sha"] = str(cur.get("sha"))
            else:
                body.pop("sha", None)
        except Exception:
            body.pop("sha", None)
        return _gh_request("PUT", f"/repos/{slug}/contents/{LOCAL_LOCK_PATH}", body, timeout=timeout)


def publish_local_executor_state(agent_enabled=False, scanning=False, force=False, timeout=12):
    """Publish/refresh the local desktop lease. Best-effort; never raises.
    Only the MAIN profile's local runs claim the lease: another profile
    running locally must neither block nor be blocked by main's cloud runs."""
    try:
        if db.active_profile_id() != "main":
            return False
    except Exception:
        pass
    active = bool(agent_enabled or scanning)
    now = datetime.now(timezone.utc)
    payload = {"active": active, "agent_enabled": bool(agent_enabled), "scanning": bool(scanning),
               "updated_at": now.isoformat(timespec="seconds"),
               "expires_at": (now + timedelta(seconds=LOCAL_LOCK_TTL)).isoformat(timespec="seconds"),
               "source": "jobpilot-desktop", "profile_id": "main"}
    with _LOCAL_LOCK_WRITE_LOCK:
        last = _LOCAL_STATE.get("payload") or {}
        same = (bool(last.get("active")) == active
                and bool(last.get("agent_enabled")) == bool(agent_enabled)
                and bool(last.get("scanning")) == bool(scanning))
        if not force and same and (time.time() - float(_LOCAL_STATE.get("last_write_at") or 0)) < 45:
            return True
        try:
            _put_local_lock(payload, timeout=timeout)
            _LOCAL_STATE.update({"active": active, "agent_enabled": bool(agent_enabled),
                                 "scanning": bool(scanning), "last_write_at": time.time(),
                                 "last_error": "", "payload": payload})
            return True
        except Exception as e:
            _LOCAL_STATE["last_error"] = f"{type(e).__name__}: {e}"[:300]
            return False


def local_executor_state():
    return {"active": bool(_LOCAL_STATE.get("active")),
            "agent_enabled": bool(_LOCAL_STATE.get("agent_enabled")),
            "scanning": bool(_LOCAL_STATE.get("scanning")),
            "last_write_at": (datetime.fromtimestamp(float(_LOCAL_STATE.get("last_write_at") or 0),
                                                     timezone.utc).isoformat(timespec="seconds")
                              if _LOCAL_STATE.get("last_write_at") else ""),
            "last_error": _LOCAL_STATE.get("last_error") or "",
            "branch": LOCAL_LOCK_BRANCH, "path": LOCAL_LOCK_PATH, "ttl_sec": LOCAL_LOCK_TTL}


def remote_local_lock_state(timeout=12):
    """Read the desktop lease from GitHub. Used by headless cloud runs too."""
    slug = repo_slug()
    tok = ((db.get_settings().get("github_token") or "").strip()
           or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "")
    url = (f"https://raw.githubusercontent.com/{slug}/{LOCAL_LOCK_BRANCH}/{LOCAL_LOCK_PATH}"
           f"?ts={int(time.time())}")
    headers = {"User-Agent": "JobPilotAI", "Cache-Control": "no-cache"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            st = json.loads(r.read().decode("utf-8", "ignore") or "{}")
        if not isinstance(st, dict):
            return {"active": False, "reachable": True, "expired": False, "state": {}}
        active = bool(st.get("active"))
        expired = False
        exp = str(st.get("expires_at") or "")
        if active and exp:
            try:
                dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                if dt <= datetime.now(timezone.utc):
                    active = False
                    expired = True
            except Exception:
                pass
        return {"active": active, "reachable": True, "expired": expired, "state": st}
    except Exception as e:
        return {"active": False, "reachable": False, "expired": False, "state": {},
                "detail": f"{type(e).__name__}: {e}"[:300]}


def start_local_lock_heartbeat():
    """Keep the local lease fresh while the desktop agent/scan is active."""
    global _HEARTBEAT_THREAD
    if _HEARTBEAT_THREAD and _HEARTBEAT_THREAD.is_alive():
        return _HEARTBEAT_THREAD
    _HEARTBEAT_STOP.clear()

    def _loop():
        if _HEARTBEAT_STOP.wait(5):
            return
        while not _HEARTBEAT_STOP.is_set():
            try:
                if not _cloud_mode() and guard_enabled():
                    from . import account as _acct
                    if not _acct.server_exposed():
                        from .agent import AGENT
                        enabled = bool(AGENT.enabled())
                        scanning = bool(AGENT.scanning)
                        # Only an actual local scan holds the lease; an
                        # idle-enabled agent heartbeats an INACTIVE lease so
                        # scheduled cloud runs are not skipped all day. When
                        # the cloud schedule is ACTIVE it is the sole executor,
                        # so any stale local lease is cleared immediately.
                        if schedule_state_cached(ttl=60) == "active":
                            if _LOCAL_STATE.get("active"):
                                publish_local_executor_state(False, False, force=True)
                        elif enabled or scanning or _LOCAL_STATE.get("active"):
                            publish_local_executor_state(enabled and scanning, scanning, force=False)
            except Exception:
                pass
            if _HEARTBEAT_STOP.wait(30):
                break

    _HEARTBEAT_THREAD = threading.Thread(target=_loop, daemon=True, name="jobpilot-local-lock")
    _HEARTBEAT_THREAD.start()
    return _HEARTBEAT_THREAD


def stop_local_lock_heartbeat(publish_inactive=True):
    _HEARTBEAT_STOP.set()
    if publish_inactive:
        try:
            publish_local_executor_state(False, False, force=True, timeout=6)
        except Exception:
            pass


def sync_up(source="manual"):
    if db.active_profile_id() != "main":
        return {"ok": False, "detail": "Cloud sync runs from the main profile only — switch to main (with the account password) to sync the cloud bundle."}
    if not _SYNC_LOCK.acquire(blocking=False):
        raise RuntimeError("a sync is already in progress")
    tmp = Path(tempfile.mktemp(suffix=".enc"))
    try:
        key, created = clouddata.ensure_local_key(str(db.DATA_DIR))
        if created:
            # A brand-new local key cannot decrypt the EXISTING cloud bundle
            # (and scheduled runs, using the secret key, cannot decrypt a
            # bundle pushed with it) — pushing anyway caused cloud restore
            # InvalidToken failures. Seed first (publishes the key to the
            # GitHub secret), then sync. First-ever seed (no remote bundle)
            # still pushes as before.
            _remote = bundle_meta()
            if _remote and (_remote.get("updated_at") or _remote.get("files")):
                raise RuntimeError(
                    "a NEW cloud-data key was just created locally but a cloud bundle already "
                    "exists — refusing to push a bundle the scheduled runs cannot decrypt. "
                    "Run 'Seed Cloud Data.bat' once so this key is also published to the "
                    "GitHub secret, then sync again.")
        meta = clouddata.pack(str(db.DATA_DIR), str(tmp), key)
        meta["source"] = "app-sync-up" if source == "manual" else "app-auto-sync-up"
        clouddata.push_bundle(str(tmp), meta, remote=_remote_url())
        out = {"pushed": True, "files": meta.get("files"), "enc_bytes": meta.get("enc_bytes"),
               "updated_at": meta.get("updated_at"), "new_key_created": created}
        if created:
            out["warning"] = ("a NEW cloud-data key was created (none existed) — run Seed Cloud Data.bat "
                              "once so the key is also published to the GitHub secret, or the scheduled "
                              "runs cannot decrypt this bundle")
        _st = load_sync_state()
        _now = db.now_iso()
        _st.update({"last_cloud_updated_at": meta.get("updated_at") or _st.get("last_cloud_updated_at", ""),
                    "dirty": False, "conflict": False, "dirty_reason": "",
                    "last_push_at": _now, "last_sync_at": _now,
                    "last_action": "push", "last_error": "", "last_source": source})
        _save_sync_state(_st)
        _record_sync_marker()
        return out
    finally:
        try: tmp.unlink(missing_ok=True)
        except Exception: pass
        _SYNC_LOCK.release()


def _restore_backup_resilient(data_dir, backup, state_raw=None):
    """Copy the pre-sync backup back over data_dir without failing on a
    locked runtime log (e.g. cloudflared stdout on Windows). Existing files
    are overwritten from the backup; extras from a failed pull are removed
    best-effort afterwards."""
    data_dir = Path(data_dir); backup = Path(backup)
    if not (backup.is_dir() and (backup / "jobpilot.db").is_file()):
        return False
    data_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted(backup.rglob("*")):
        rel = src.relative_to(backup)
        dst = data_dir / rel
        try:
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        except Exception:
            continue
    for cur in sorted(data_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        try:
            rel = cur.relative_to(data_dir)
            if (backup / rel).exists():
                continue
            if cur.is_dir():
                try: cur.rmdir()
                except Exception: pass
            else:
                try: cur.unlink()
                except Exception: pass
        except Exception:
            continue
    if state_raw is not None:
        try:
            tmp = data_dir / (_SYNC_STATE_FILE + ".restore")
            tmp.write_bytes(state_raw)
            os.replace(tmp, data_dir / _SYNC_STATE_FILE)
        except Exception:
            pass
    return True


def sync_down(source="manual"):
    if db.active_profile_id() != "main":
        return {"ok": False, "detail": "Cloud sync runs from the main profile only — switch to main (with the account password) to sync the cloud bundle."}
    from . import cloudflare as cf_mod
    from .agent import AGENT
    if AGENT.scanning:
        raise RuntimeError("a scan is running — wait for it to finish, then sync")
    if not _SYNC_LOCK.acquire(blocking=False):
        raise RuntimeError("a sync is already in progress")
    data_dir = Path(db.DATA_DIR)
    state_path = data_dir / _SYNC_STATE_FILE
    backup = None
    fetched_cleanup = None
    tunnel_restart = {}
    stopped_agent = False
    restarted = False
    try:
        key_file = data_dir / "cloud-data.key"
        if not key_file.exists() and not os.environ.get("JOBPILOT_DATA_KEY"):
            raise RuntimeError("no cloud-data.key in the data folder — run Seed Cloud Data.bat once first")
        key_bytes = key_file.read_bytes().strip() if key_file.exists() else os.environ.get("JOBPILOT_DATA_KEY", "").encode()
        old_agent = (db.get_settings().get("agent_enabled") or "false")
        # Stop local writers first. Also release any legacy cloudflared log
        # handle that lives inside data/ so the folder can be swapped.
        AGENT.request_stop()
        stopped_agent = True
        for t in (AGENT._thread, AGENT._send_thread):
            if t and t.is_alive():
                t.join(timeout=20)
        try:
            tunnel_restart = cf_mod.prepare_for_data_replace() or {}
        except Exception:
            tunnel_restart = {}
        # Fetch the bundle before taking the DB lock: slow git/network work
        # must not freeze the local API.
        if _in_repo():
            status, meta, enc_path, fetched_cleanup = clouddata.fetch_bundle(repo_cwd=Path.cwd())
        else:
            status, meta, enc_path, fetched_cleanup = clouddata.fetch_bundle(remote_url=_remote_url())
        if status != "restored" or not enc_path:
            raise RuntimeError("bundle pull did not restore data (no cloud-data branch found?)")
        state_raw = state_path.read_bytes() if state_path.is_file() else None
        backup = data_dir.parent / f"{data_dir.name}-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        counts = {"jobs": 0, "applications": 0}
        with db._lock:
            try:
                if db._conn is not None:
                    try: db._conn.close()
                    except Exception: pass
                    db._conn = None
                from . import credstore
                credstore.clear_cache()
                # Backup the now-static folder, then swap in the fetched bundle.
                shutil.copytree(data_dir, backup, ignore=shutil.ignore_patterns(
                    "*.db-wal", "*.db-shm", "jobpilot.lock"))
                info = clouddata.unpack_fetched(str(enc_path), str(data_dir), key_bytes, meta=meta)
                data_dir.mkdir(parents=True, exist_ok=True)
                key_file.write_bytes(key_bytes)  # bundle excludes the key by design; put it back
                try: os.chmod(key_file, 0o600)
                except Exception: pass
                if state_raw is not None:  # local-only sync state, not part of the bundle
                    try: state_path.write_bytes(state_raw)
                    except Exception: pass
                db.connect()
                db.set_settings({"agent_enabled": old_agent})
                counts = {"jobs": db.row("SELECT COUNT(*) c FROM jobs")["c"],
                          "applications": db.row("SELECT COUNT(*) c FROM applications")["c"]}
                _remote_ts = str(((info or {}).get("meta") or {}).get("updated_at") or "")
                _st = load_sync_state()
                _now = db.now_iso()
                _st.update({"last_cloud_updated_at": _remote_ts or _st.get("last_cloud_updated_at", ""),
                            "dirty": False, "conflict": False, "dirty_reason": "",
                            "last_pull_at": _now, "last_sync_at": _now,
                            "last_action": "pull", "last_error": "", "last_source": source})
                _save_sync_state(_st)
                _record_sync_marker()
            except Exception:
                # Restore the pre-sync folder without deleting/overwriting a
                # locked log file; preserve local sync state even on failure.
                try:
                    if db._conn is not None:
                        try: db._conn.close()
                        except Exception: pass
                        db._conn = None
                except Exception:
                    pass
                try:
                    _restore_backup_resilient(data_dir, backup, state_raw=state_raw)
                except Exception:
                    pass
                try: db.connect()
                except Exception:
                    pass
                raise
        AGENT._stop = threading.Event(); AGENT.scanning = False
        AGENT.start_thread()
        restarted = True
        _prune_sync_backups(data_dir, keep=5)
        return {"synced": True, "backup": str(backup),
                "jobs": counts["jobs"], "applications": counts["applications"]}
    except Exception as e:
        try:
            if db._conn is None: db.connect()
        except Exception:
            pass
        raise RuntimeError(f"sync-down failed ({type(e).__name__}: {e}) — previous data restored from {backup or 'backup'}") from e
    finally:
        if stopped_agent and not restarted:
            try:
                AGENT._stop = threading.Event(); AGENT.scanning = False
                AGENT.start_thread()
            except Exception:
                pass
        try: clouddata.discard_fetched(fetched_cleanup)
        except Exception: pass
        try:
            if tunnel_restart: cf_mod.finish_data_replace(tunnel_restart)
        except Exception: pass
        _SYNC_LOCK.release()


# --------------------------------------------------------------------------
# Automatic cloud sync (cloud schedule active) + local-only sync state
# --------------------------------------------------------------------------

def auto_sync_enabled(settings=None):
    s = settings if settings is not None else db.get_settings()
    return str(s.get("auto_cloud_sync", "true")).strip().lower() not in ("0", "false", "off", "no", "disabled")


def _sync_state_path():
    return Path(db.DATA_DIR) / _SYNC_STATE_FILE


def load_sync_state():
    try:
        p = _sync_state_path()
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_sync_state(st):
    try:
        p = _sync_state_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def _dirty_is_benign(reason):
    r = str(reason or "").strip()
    return any(r == x or r.endswith(x) for x in _NON_SUBSTANTIVE_DIRTY)


# Backward-compatible alias used by auto_sync_tick.
def _is_non_substantive_dirty(reason):
    return _dirty_is_benign(reason)


def sync_state_summary():
    st = load_sync_state()
    return {k: st.get(k) for k in (
        "last_cloud_updated_at", "dirty", "conflict", "dirty_since", "dirty_reason",
        "last_sync_at", "last_pull_at", "last_push_at", "last_action", "last_error",
        "last_schedule_state", "last_schema", "last_counts")}


def _local_counts():
    """Row counts used to detect background (non-UI) data changes."""
    out = {}
    for t in ("jobs", "applications", "messages"):
        try:
            out[t] = int((db.row(f"SELECT COUNT(*) c FROM {t}") or {}).get("c") or 0)
        except Exception:
            out[t] = 0
    return out


def _local_content_ts():
    """Newest DATA timestamp in the local DB (not file mtime — a freshly
    touched old DB must never look newer than the cloud's actual work)."""
    best = ""
    for q in ("SELECT MAX(started_at) m FROM agent_runs",
              "SELECT MAX(discovered_at) m FROM jobs",
              "SELECT MAX(created_at) m FROM applications",
              "SELECT MAX(created_at) m FROM messages"):
        try:
            v = str((db.row(q) or {}).get("m") or "")
            if v > best:
                best = v
        except Exception:
            continue
    return best


def _schema_fingerprint():
    """Comparable schema generation of the local DB. Used to refuse an
    automatic push that would overwrite a newer-schema cloud bundle with
    an older-schema local copy (the Dec 18 bundle regression)."""
    try:
        cols = {str(r.get("name") or "") for r in db.rows("PRAGMA table_info(jobs)")}
    except Exception:
        cols = set()
    def _set_int(k):
        try:
            r = db.row("SELECT v FROM settings WHERE k=?", (k,))
            return int(str((r or {}).get("v") or 0) or 0)
        except Exception:
            return 0
    return {"pipeline": 1 if "pipeline_state" in cols else 0,
            "sources": _set_int("sources_version"),
            "fresh": _set_int("freshness_state_version")}


def _schema_older(a, b):
    try:
        ta = (int(a.get("pipeline") or 0), int(a.get("sources") or 0), int(a.get("fresh") or 0))
        tb = (int(b.get("pipeline") or 0), int(b.get("sources") or 0), int(b.get("fresh") or 0))
        return ta < tb
    except Exception:
        return False


def _record_sync_marker(st=None):
    """Persist schema fingerprint + row counts at a successful sync point."""
    st = st if isinstance(st, dict) else load_sync_state()
    st["last_schema"] = _schema_fingerprint()
    st["last_counts"] = _local_counts()
    _save_sync_state(st)
    return st


def mark_local_dirty(reason=""):
    """Called after local UI data edits so automatic sync can seed them safely.
    Read-only activity markers never count as real data edits."""
    if os.environ.get("JOBPILOT_CLOUD", "").strip().lower() in ("1", "true", "yes"):
        return
    try:
        reason = str(reason or "")[:200]
        if _is_non_substantive_dirty(reason):
            return
        st = load_sync_state()
        if not st.get("dirty"):
            st["dirty_since"] = db.now_iso()
        if reason:
            st["dirty_reason"] = reason
        st["dirty"] = True
        _save_sync_state(st)
    except Exception:
        pass


def _prune_sync_backups(data_dir, keep=5):
    try:
        parent = Path(data_dir).parent
        prefix = f"{Path(data_dir).name}-backup-"
        dirs = sorted([p for p in parent.iterdir() if p.is_dir() and p.name.startswith(prefix)],
                      key=lambda p: p.name, reverse=True)
        for old in dirs[keep:]:
            shutil.rmtree(old, ignore_errors=True)
    except Exception:
        pass


def remote_bundle_meta(timeout=15):
    """Read meta.json from the public cloud-data branch without API rate limits."""
    slug = repo_slug()
    url = f"https://raw.githubusercontent.com/{slug}/{clouddata.BRANCH}/meta.json?ts={int(time.time())}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "JobPilotAI", "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    try:
        return bundle_meta() or {}
    except Exception:
        return {}


def _workflow_running():
    try:
        data = _gh_request("GET", f"{_workflow_path()}/runs?per_page=1", timeout=15) or {}
        runs = data.get("workflow_runs") or []
        if not runs:
            return False
        st = runs[0].get("status") or ""
        return bool(st and st != "completed")
    except Exception:
        return False


def auto_sync_tick(settings=None):
    """One safe auto-sync pass. Never raises in the background loop.

    Runs whenever the desktop app is running and auto-sync is enabled —
    with the GitHub schedule active (cloud executor), disabled (local
    executor; pushes mirror the local DB), or its state unknown (API
    auth missing). Safety comes from the marker logic, not the schedule:
      - clean local copy + newer cloud bundle -> automatic pull (backup first)
      - local edit pending + cloud unchanged since last sync -> debounced push
      - local edit pending + cloud changed first -> conflict (no data loss)
      - push of an older DB schema over a newer synced schema -> refused
      - background row-count growth since last sync -> treated as a local edit
    """
    settings = settings if settings is not None else db.get_settings()
    if not auto_sync_enabled(settings):
        return {"action": "disabled"}
    try:
        if db.active_profile_id() != "main":
            return {"action": "non-main-profile"}  # bundle sync is main-workspace only
    except Exception:
        pass
    if os.environ.get("JOBPILOT_CLOUD", "").strip().lower() in ("1", "true", "yes"):
        return {"action": "cloud-mode"}
    try:
        from . import account as _acct
        if _acct.server_exposed():
            return {"action": "server-mode"}
    except Exception:
        pass
    try:
        from .agent import AGENT
        if AGENT.scanning:
            return {"action": "busy"}
    except Exception:
        pass
    # NOTE: no hard GitHub-schedule gate any more. The schedule state API
    # needs a token / signed-in gh CLI; when that is missing it answers
    # "unknown" forever and auto-sync silently never ran even with the PC
    # online. Safety comes from the marker/conflict logic below instead:
    # push only when the cloud bundle is unchanged since the last sync,
    # pull only a clean local copy, pause on any divergence, and refuse
    # to push an older DB schema over a newer one. Works the same with
    # the schedule active (cloud executor), disabled (local executor —
    # pushes simply mirror the local DB), or unknown/offline-API.
    _sched = schedule_state_cached()
    meta = remote_bundle_meta()
    remote_ts = str((meta or {}).get("updated_at") or "")
    if not remote_ts:
        return {"action": "no-cloud-bundle"}
    state = load_sync_state()
    marker = str(state.get("last_cloud_updated_at") or "")
    # A UI "mark notifications read" call is not a substantive data edit; an
    # old benign dirty/conflict marker from it must not pause automatic sync.
    if _is_non_substantive_dirty(state.get("dirty_reason")) and (state.get("dirty") or state.get("conflict")):
        state.update({"dirty": False, "dirty_reason": "", "dirty_since": "",
                      "conflict": False, "last_error": ""})
        _save_sync_state(state)
    if state.get("conflict"):
        return {"action": "conflict", "detail": state.get("last_error", "")}
    if _sched and _sched != "unknown" and state.get("last_schedule_state") != _sched:
        state["last_schedule_state"] = _sched
        _save_sync_state(state)
    # Background writes (agent scans, inbox import) don't pass through the
    # UI dirty-marker; detect them by row-count growth since the last sync
    # so ANY local data change is pushed automatically, not just UI edits.
    if not state.get("dirty"):
        _pc = state.get("last_counts")
        if isinstance(_pc, dict) and _pc:
            _lc = _local_counts()
            if any(_lc.get(k, 0) > int(_pc.get(k) or 0) for k in _lc):
                state.update({"dirty": True, "dirty_reason": "background changes detected",
                              "dirty_since": (datetime.now(timezone.utc)
                                              - timedelta(seconds=20)).isoformat()})
                _save_sync_state(state)
    if state.get("dirty"):
        try:
            ds = datetime.fromisoformat(str(state.get("dirty_since") or "").replace("Z", "+00:00"))
            if (datetime.now(ds.tzinfo) - ds).total_seconds() < 15:
                return {"action": "deferred"}
        except Exception:
            pass
        if _workflow_running():
            return {"action": "deferred-cloud-run"}
        if marker and remote_ts != marker:
            # raw.githubusercontent can serve a stale meta.json right after
            # our own push (CDN lag), which would latch a false conflict.
            # Re-check authoritatively via the GitHub contents API first.
            try:
                _auth_ts = str((bundle_meta() or {}).get("updated_at") or "")
            except Exception:
                _auth_ts = ""
            if _auth_ts:
                remote_ts = _auth_ts
        if marker and remote_ts != marker:
            msg = ("Cloud bundle changed while local edits were unsynced - automatic sync paused. "
                   "Use Sync PC from cloud or Sync cloud from PC to resolve.")
            state.update({"conflict": True, "last_error": msg, "last_action": "conflict"})
            _save_sync_state(state)
            db.log_activity("cloud", "Auto-sync paused: cloud changed during local edit", msg)
            try:
                from . import notify
                notify.push("cloud", "Cloud sync needs your choice", msg, "cloud")
            except Exception:
                pass
            return {"action": "conflict", "detail": msg}
        _prev_schema = state.get("last_schema")
        if isinstance(_prev_schema, dict) and _prev_schema and _schema_older(_schema_fingerprint(), _prev_schema):
            msg = ("Automatic push blocked: this PC's database schema is OLDER than the "
                   "last synced cloud schema — update/reinstall JobPilot on this PC, then sync. "
                   "Manual sync choices in Cloud Hub remain available.")
            state.update({"conflict": True, "last_error": msg, "last_action": "push-blocked-downgrade"})
            _save_sync_state(state)
            db.log_activity("cloud", "Auto-sync push blocked (schema downgrade)", msg)
            try:
                from . import notify
                notify.push("cloud", "Cloud sync paused: PC app is older than cloud data", msg, "cloud")
            except Exception:
                pass
            return {"action": "conflict", "detail": msg}
        try:
            r = sync_up(source="auto")
            db.log_activity("cloud", "Auto-synced local changes -> cloud",
                            f"{r.get('files')} files pushed")
            return {"action": "pushed", "result": r}
        except Exception as e:
            state = load_sync_state()
            _detail = str(e)[:300]
            if state.get("last_error") != _detail:
                db.log_activity("cloud", "Auto-sync push failed (will retry)",
                                _detail + " — check the GitHub connection in Cloud Hub (token or signed-in gh CLI).")
            state["last_error"] = _detail
            state["last_action"] = "push-error"
            _save_sync_state(state)
            return {"action": "push-error", "detail": _detail}
    if not marker:
        # First run: pull when the cloud bundle's work is newer than the
        # local DB's newest DATA timestamp; only then baseline. (The old
        # file-mtime comparison blessed stale local DBs — a touched file
        # looks "newer" than any bundle — and the next push overwrote the
        # cloud with outdated schema/content.)
        try:
            remote_dt = datetime.fromisoformat(remote_ts.replace("Z", "+00:00"))
            _content_ts = _local_content_ts()
            _content_dt = (datetime.fromisoformat(_content_ts.replace("Z", "+00:00"))
                           if _content_ts else None)
            if _content_dt is None or remote_dt > _content_dt + timedelta(seconds=30):
                if _workflow_running():
                    return {"action": "deferred-cloud-run"}
                r = sync_down(source="auto")
                _record_sync_marker()
                db.log_activity("cloud", "Auto-synced PC <- cloud",
                                f"{r.get('jobs')} jobs, {r.get('applications')} applications (backup: {r.get('backup')})")
                return {"action": "pulled", "result": r}
        except Exception:
            pass
        state = load_sync_state()
        state.update({"last_cloud_updated_at": remote_ts, "last_action": "baseline", "last_error": ""})
        _save_sync_state(state)
        _record_sync_marker()
        return {"action": "baseline", "updated_at": remote_ts}
    if remote_ts > marker:
        if _workflow_running():
            return {"action": "deferred-cloud-run"}
        try:
            r = sync_down(source="auto")
            _record_sync_marker()
            db.log_activity("cloud", "Auto-synced PC <- cloud",
                            f"{r.get('jobs')} jobs, {r.get('applications')} applications (backup: {r.get('backup')})")
            return {"action": "pulled", "result": r}
        except Exception as e:
            state = load_sync_state()
            _detail = str(e)[:300]
            if state.get("last_error") != _detail:
                db.log_activity("cloud", "Auto-sync pull failed (will retry)",
                                _detail + " — check the GitHub connection in Cloud Hub (token or signed-in gh CLI).")
            state["last_error"] = _detail
            state["last_action"] = "pull-error"
            _save_sync_state(state)
            return {"action": "pull-error", "detail": _detail}
    return {"action": "up-to-date"}


def start_auto_sync():
    """Background thread: automatic local<->cloud sync every 2 minutes."""
    global _AUTO_THREAD
    if _AUTO_THREAD and _AUTO_THREAD.is_alive():
        return _AUTO_THREAD
    _AUTO_STOP.clear()
    def _loop():
        if _AUTO_STOP.wait(15):
            return
        while not _AUTO_STOP.is_set():
            try:
                auto_sync_tick()
            except Exception:
                pass
            if _AUTO_STOP.wait(120):
                break
    _AUTO_THREAD = threading.Thread(target=_loop, daemon=True, name="jobpilot-auto-cloud-sync")
    _AUTO_THREAD.start()
    return _AUTO_THREAD


def stop_auto_sync():
    _AUTO_STOP.set()
