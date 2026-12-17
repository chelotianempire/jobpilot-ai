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
import base64, json, os, re, shutil, subprocess, tempfile, threading, time, urllib.request
from datetime import datetime
from pathlib import Path

from . import clouddata, db

WORKFLOW = "jobpilot-agent.yml"
_SYNC_LOCK = threading.Lock()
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
    r = subprocess.run(args, input=inp, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip().replace(token, "***") if token else (r.stderr or r.stdout or "").strip()
        raise RuntimeError(f"GitHub API via gh failed: {err[:300]}")
    raw = (r.stdout or "").strip()
    return json.loads(raw) if raw else {}


def gh_cli_available():
    return bool(shutil.which("gh"))


def dispatch_run():
    _gh_request("POST", f"/repos/{repo_slug()}/actions/workflows/{WORKFLOW}/dispatches", {"ref": "main"})
    return {"dispatched": True, "repo": repo_slug(), "workflow": WORKFLOW}


def set_schedule_enabled(enabled):
    verb = "enable" if enabled else "disable"
    _gh_request("POST", f"/repos/{repo_slug()}/actions/workflows/{WORKFLOW}/{verb}")
    _sched_cache.update(at=time.time(), state="active" if enabled else "disabled")
    return {"enabled": bool(enabled)}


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
            r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
            tok = (r.stdout or "").strip()
        except Exception:
            tok = ""
    return base.replace("https://", f"https://x-access-token:{tok}@", 1) if tok else base


def sync_up():
    if not _SYNC_LOCK.acquire(blocking=False):
        raise RuntimeError("a sync is already in progress")
    tmp = Path(tempfile.mktemp(suffix=".enc"))
    try:
        key, created = clouddata.ensure_local_key(str(db.DATA_DIR))
        meta = clouddata.pack(str(db.DATA_DIR), str(tmp), key)
        meta["source"] = "app-sync-up"
        clouddata.push_bundle(str(tmp), meta, remote=f"https://github.com/{repo_slug()}.git")
        out = {"pushed": True, "files": meta.get("files"), "enc_bytes": meta.get("enc_bytes"),
               "updated_at": meta.get("updated_at"), "new_key_created": created}
        if created:
            out["warning"] = ("a NEW cloud-data key was created (none existed) — run Seed Cloud Data.bat "
                              "once so the key is also published to the GitHub secret, or the scheduled "
                              "runs cannot decrypt this bundle")
        return out
    finally:
        try: tmp.unlink(missing_ok=True)
        except Exception: pass
        _SYNC_LOCK.release()


def sync_down():
    from . import cloudflare as cf_mod
    from .agent import AGENT
    if AGENT.scanning:
        raise RuntimeError("a scan is running — wait for it to finish, then sync")
    if not _SYNC_LOCK.acquire(blocking=False):
        raise RuntimeError("a sync is already in progress")
    data_dir = Path(db.DATA_DIR)
    key_file = data_dir / "cloud-data.key"
    backup = data_dir.parent / f"{data_dir.name}-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    restarted = False
    try:
        if not key_file.exists() and not os.environ.get("JOBPILOT_DATA_KEY"):
            raise RuntimeError("no cloud-data.key in the data folder — run Seed Cloud Data.bat once first")
        key_bytes = key_file.read_bytes().strip() if key_file.exists() else os.environ.get("JOBPILOT_DATA_KEY", "").encode()
        old_agent = (db.get_settings().get("agent_enabled") or "false")
        # Stop writers first (agent threads + in-app tunnel), close the DB
        # (last-connection close checkpoints WAL), THEN take the backup copy
        # of the now-static folder.
        AGENT.request_stop()
        for t in (AGENT._thread, AGENT._send_thread):
            if t and t.is_alive():
                t.join(timeout=20)
        try: cf_mod.stop_inapp_only()
        except Exception: pass
        if db._conn is not None:
            try: db._conn.close()
            except Exception: pass
            db._conn = None
        from . import credstore
        credstore.clear_cache()
        shutil.copytree(data_dir, backup, ignore=shutil.ignore_patterns("*.db-wal", "*.db-shm", "jobpilot.lock"))
        if _in_repo():
            status, _info = clouddata.pull_bundle(str(data_dir), key_bytes, repo_cwd=Path.cwd())
        else:
            # Installed-exe runs have no git checkout: clone the branch instead.
            status, _info = clouddata.pull_bundle(str(data_dir), key_bytes, remote_url=_remote_url())
        if status != "restored":
            raise RuntimeError("bundle pull did not restore data (no cloud-data branch found?)")
        data_dir.mkdir(parents=True, exist_ok=True)
        key_file.write_bytes(key_bytes)  # bundle excludes the key by design; put it back
        try: os.chmod(key_file, 0o600)
        except Exception: pass
        db.connect()
        db.set_settings({"agent_enabled": old_agent})
        AGENT._stop = threading.Event()
        AGENT.scanning = False
        AGENT.start_thread()
        restarted = True
        return {"synced": True, "backup": str(backup),
                "jobs": db.row("SELECT COUNT(*) c FROM jobs")["c"],
                "applications": db.row("SELECT COUNT(*) c FROM applications")["c"]}
    except Exception as e:
        # Restore the pre-sync folder so a failed pull never loses local data.
        try:
            if db._conn is not None:
                try: db._conn.close()
                except Exception: pass
                db._conn = None
            if backup.is_dir() and (backup / "jobpilot.db").is_file():
                for child in list(data_dir.iterdir()):
                    shutil.rmtree(child) if child.is_dir() else child.unlink()
                shutil.copytree(backup, data_dir, dirs_exist_ok=True)
            db.connect()
        except Exception:
            pass
        try:
            AGENT._stop = threading.Event(); AGENT.scanning = False; AGENT.start_thread(); restarted = True
        except Exception:
            pass
        raise RuntimeError(f"sync-down failed ({type(e).__name__}: {e}) — previous data restored from {backup}")
    finally:
        _SYNC_LOCK.release()
