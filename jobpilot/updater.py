"""In-app upgrades: check for a newer installer, download it when needed,
launch it, and confirm success on the next launch.

Sources (checked in order):
  1. A local installer — Settings override path, else the newest
     ``*Setup.exe`` next to the app (frozen) or in the project's
     ``release\\`` folder (source runs).
  2. An online manifest URL from Settings — either a GitHub
     ``releases/latest`` API response or a simple JSON document
     ``{"version": "1.2.0", "installer_url": "https://…/Setup.exe", "notes": "…"}``.

The installer replaces only program files (the data folder is untouched),
relaunches the app afterwards (Inno [Run] postinstall), and on startup
``note_version_change`` records/logs/notifies the successful upgrade
(old → new version) the first time the new version runs.
"""
import json, os, re, shutil, subprocess, sys, threading, time, urllib.parse, urllib.request
from pathlib import Path

from . import __version__ as _VERSION


def current_version():
    return _VERSION


def _is_windows():
    return sys.platform == "win32"


def installer_supported():
    """The in-app installer flow (download Setup.exe → launch → relaunch) is
    a DESKTOP feature. On a server deployment (Linux container/VPS/PaaS, or
    any non-loopback bind) updates arrive by redeploying code —
    `git pull && docker compose up -d --build` — never by downloading and
    launching a Windows installer on the server."""
    if not _is_windows():
        return False
    try:
        from . import account as _acct
        return not _acct.server_exposed()
    except Exception:
        return True


SERVER_UPDATE_HINT = ("This is a server deployment — update it by redeploying "
                      "(git pull && docker compose up -d --build on the VPS/VPS host), "
                      "not with the Windows installer.")


def parse_version(v):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(v or ""))
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


def _ver_str(t):
    return ".".join(str(x) for x in t)


def is_newer(candidate, current):
    return parse_version(candidate) > parse_version(current)


def _version_from_name(name):
    m = re.search(r"[vV](\d+\.\d+\.\d+)", name or "")
    return _ver_str(parse_version(m.group(1))) if m else ""


def _local_candidates(settings):
    out = []
    override = ((settings or {}).get("update_local_installer") or "").strip()
    if override:
        out.append(Path(override))
    roots = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)
    roots.append(Path(__file__).resolve().parent.parent / "release")
    for r in roots:
        try:
            out.extend(r.glob("*Setup.exe"))
        except Exception:
            continue
    seen, uniq = set(), []
    for p in out:
        try:
            if p.is_file() and str(p) not in seen:
                seen.add(str(p)); uniq.append(p)
        except Exception:
            continue
    return uniq


def _best_local(settings):
    """(path, version_str) of the newest local installer, or (None, '')."""
    best, best_key = None, None
    for p in _local_candidates(settings):
        ver = _version_from_name(p.name)
        key = (parse_version(ver), p.stat().st_mtime if p.exists() else 0)
        if best_key is None or key > best_key:
            best, best_key = p, key
    return best, (_version_from_name(best.name) if best else "")


def _fetch_manifest(url):
    req = urllib.request.Request(url, headers={"User-Agent": "JobPilotAI", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    if isinstance(data, dict) and ("tag_name" in data or "assets" in data):
        # GitHub releases API shape
        assets = data.get("assets") or []
        pick = None
        for a in assets:
            n = (a.get("name") or "").lower()
            if n.endswith("setup.exe"):
                pick = a; break
        if not pick:
            for a in assets:
                if (a.get("name") or "").lower().endswith(".exe"):
                    pick = a; break
        return {"version": _ver_str(parse_version(data.get("tag_name", ""))),
                "installer_url": (pick or {}).get("browser_download_url", "") if pick else "",
                "notes": (data.get("body") or "")[:600]}
    data = data if isinstance(data, dict) else {}
    return {"version": _ver_str(parse_version(data.get("version", ""))),
            "installer_url": data.get("installer_url") or data.get("url") or "",
            "notes": str(data.get("notes") or "")[:600]}


_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: never flash a console


def _git(args, cwd, timeout=45):
    """Best-effort git helper for the source-checkout self-updater."""
    try:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                           text=True, timeout=timeout, creationflags=_NO_WINDOW)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", f"{type(e).__name__}: {e}"


def source_checkout_root():
    """Project checkout root when running from source (not a frozen exe)."""
    if getattr(sys, "frozen", False):
        return None
    root = Path(__file__).resolve().parent.parent
    return root if (root / ".git").exists() and (root / "main.py").is_file() else None


def _remote_source_version(timeout=45):
    """Info about a newer commit on origin/main for source-checkout runs.
    Never raises. Empty dict when not a source checkout / no git."""
    root = source_checkout_root()
    if not root or os.environ.get("JOBPILOT_NO_GIT_UPDATE", "").strip() in ("1", "true", "yes"):
        return {}
    info = {"root": str(root), "git_update": False, "git_sha": "", "git_dirty": False}
    try:
        rc, head, _ = _git(["rev-parse", "HEAD"], root, 20)
        if rc != 0 or not head:
            return info
        rc, status, _ = _git(["status", "--porcelain"], root, 20)
        info["git_dirty"] = rc == 0 and bool(status)
        # Read-only check of the published main branch; doesn't touch the worktree.
        rc, remote_line, _ = _git(["ls-remote", "origin", "refs/heads/main"], root, timeout)
        if rc != 0 or not remote_line:
            return info
        remote_sha = remote_line.split()[0]
        if not remote_sha or remote_sha == head:
            return info
        rc, raw, _ = _git(["fetch", "-q", "--no-tags", "origin", "main"], root, timeout)
        if rc != 0:
            return info
        rc, src, _ = _git(["show", "FETCH_HEAD:jobpilot/__init__.py"], root, 20)
        ver = ""
        if rc == 0:
            m = re.search(r'__version__\s*=\s*["\']([\d.]+)["\']', src or "")
            if m:
                ver = _ver_str(parse_version(m.group(1)))
        if not ver:
            ver = current_version()
        if parse_version(ver) < parse_version(current_version()):
            return info
        info.update({"git_update": True, "latest": ver, "git_sha": remote_sha[:12]})
    except Exception:
        pass
    return info


def apply_git_update():
    """Fast-forward a clean source checkout to origin/main. Returns (ok, detail)."""
    root = source_checkout_root()
    if not root:
        return False, "not a source checkout"
    rc, status, _ = _git(["status", "--porcelain"], root, 20)
    if rc != 0 or status:
        return False, "source checkout has uncommitted changes - commit or stash them first"
    rc, out, err = _git(["pull", "--ff-only", "origin", "main"], root, 120)
    if rc != 0:
        return False, f"git pull failed: {(err or out or 'unknown error')[:300]}"
    tail = (out.splitlines()[-1] if out else "latest").strip()
    return True, f"source checkout updated ({tail}) - restarting JobPilot"


def spawn_source_restart(root=None):
    """Launch a fresh JobPilot process after a source self-update."""
    root = Path(root) if root else source_checkout_root()
    if not root:
        return False
    main_py = root / "main.py"
    if not main_py.is_file():
        return False
    try:
        kwargs = {"cwd": str(root), "close_fds": True}
        if _is_windows():
            kwargs["creationflags"] = _NO_WINDOW
        subprocess.Popen([sys.executable, str(main_py)], **kwargs)
        return True
    except Exception:
        return False


def check(settings=None):
    """Latest-version check. Returns a JSON-safe dict; never raises."""
    from . import db
    settings = settings if settings is not None else db.get_settings()
    cur = current_version()
    res = {"current": cur, "latest": "", "notes": "", "installer_url": "",
           "local_installer": "", "update_available": False, "error": "",
           "git_update": False, "git_sha": "", "git_dirty": False,
           "installer_supported": installer_supported(), "server_mode": not installer_supported()}
    if not res["installer_supported"]:
        res["detail"] = SERVER_UPDATE_HINT
        return res
    try:
        path, ver = _best_local(settings)
        if path:
            res["local_installer"] = str(path)
            if ver:
                res["latest"] = ver
                res["update_available"] = is_newer(ver, cur)
    except Exception:
        pass
    url = ((settings or {}).get("update_manifest_url") or "").strip()
    if url:
        try:
            man = _fetch_manifest(url)
            if man["version"] and (not res["latest"] or is_newer(man["version"], res["latest"])):
                res["latest"] = man["version"]
                res["installer_url"] = man["installer_url"]
                res["notes"] = man["notes"]
                res["update_available"] = is_newer(man["version"], cur)
            elif man["version"] and not res["latest"]:
                res["latest"] = man["version"]
        except Exception as e:
            res["error"] = f"online update check failed: {type(e).__name__}: {e}"[:300]
    # Source-checkout self-update: detect a newer commit/version on origin/main
    # so the recommended python launcher gets real self-updates (not a
    # repeated installer prompt).
    try:
        src = _remote_source_version()
        if src:
            res["git_dirty"] = bool(src.get("git_dirty"))
            if src.get("git_update"):
                res["git_update"] = True
                res["git_sha"] = src.get("git_sha") or ""
                if not res["latest"] or parse_version(src.get("latest")) >= parse_version(res["latest"]):
                    res["latest"] = src.get("latest") or res["latest"]
                res["update_available"] = True
                if not res.get("notes"):
                    res["notes"] = f"Source checkout update ({res['git_sha']}) available on main."
    except Exception:
        pass
    return res


def download_installer(url, version):
    """Download an installer into data/updates/ and return its path."""
    if not installer_supported():
        raise RuntimeError(SERVER_UPDATE_HINT)
    from . import db
    dest_dir = db.DATA_DIR / "updates"
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = Path(urllib.parse.urlparse(url).path).name or f"JobPilotAI-v{version}-Setup.exe"
    if not name.lower().endswith(".exe"):
        name = f"JobPilotAI-v{version}-Setup.exe"
    dest = dest_dir / name
    if dest.exists() and dest.stat().st_size > 0:
        return str(dest)
    db.log_activity("update", f"Downloading upgrade v{version}",
                    f"From {url} — the app will confirm when the download finishes.")
    req = urllib.request.Request(url, headers={"User-Agent": "JobPilotAI"})
    tmp = dest.with_suffix(".exe.download")
    with urllib.request.urlopen(req, timeout=600) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, length=1024 * 256)
    tmp.replace(dest)
    db.log_activity("update", f"Upgrade v{version} downloaded", f"Saved to {dest} — launching installer next.")
    return str(dest)


def launch_installer(installer_path, silent=False):
    """Launch the Inno installer detached. The app shuts itself down right
    after (see API/auto-install) so files are unlocked; the installer's
    postinstall step relaunches the upgraded app. Silent mode is used only
    by the explicit auto-install update mode in Settings."""
    if not installer_supported():
        return False, SERVER_UPDATE_HINT
    p = Path(installer_path)
    if not p.is_file():
        return False, f"installer not found: {p}"
    args = [str(p)]
    if silent:
        args += ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    subprocess.Popen(args, close_fds=True, creationflags=_NO_WINDOW)
    if silent:
        return True, (f"Automatic upgrade to v{_version_from_name(p.name) or 'new version'} started "
                      "(silent install) — JobPilot will close, your data is kept, and the "
                      "upgraded app reopens with a success message.")
    return True, (f"Installer launched (v{_version_from_name(p.name) or 'new version'}): "
                  "follow its steps — JobPilot will close now, your data is kept, "
                  "and the upgraded app reopens automatically with a success message.")


# -- automatic checks ---------------------------------------------------------
# Modes (Settings → App updates → auto_update_mode):
#   off      never check automatically (manual Check button still works)
#   notify   check on startup + daily; tell the user an update is available
#   download also download the installer in the background, ready to run
#   install  also silently install + restart (the app closes itself)
_auto_thread = None
_auto_stop = threading.Event()


def auto_check_once(settings=None, shutdown_fn=None):
    """One automatic pass. Returns the check result (or None when off).
    Network failures are quiet here — the manual Check button shows errors."""
    from . import db, notify
    settings = settings if settings is not None else db.get_settings()
    mode = ((settings or {}).get("auto_update_mode") or "off").strip().lower()
    if mode not in ("notify", "download", "install"):
        return None
    if not installer_supported():
        return None  # servers update by redeploy — never download/launch installers
    res = check(settings)
    if not res.get("update_available"):
        return res
    latest = res.get("latest") or ""
    db.log_activity("update", f"Update available: v{latest}",
                    "Found by automatic check. Open Settings → App updates to install it now.")
    try:
        notify.push("update", f"Update available: v{latest}",
                    "A newer JobPilot AI is ready — open Settings → App updates to upgrade (your data is kept).",
                    "settings")
    except Exception:
        pass
    if mode in ("download", "install"):
        # Source checkout: self-update by fast-forwarding main and restarting
        # the python process (never the Windows installer - that would leave
        # the source launcher stale and prompt again next start).
        if res.get("git_update") and source_checkout_root():
            if res.get("git_dirty"):
                db.log_activity("update", f"Update v{latest} waiting (uncommitted local changes)",
                                "Commit or stash local changes so JobPilot can fast-forward main automatically.")
                try:
                    notify.push("update", f"Update v{latest} waiting on local changes",
                                "Commit/stash your local changes to let the source checkout self-update.",
                                "settings")
                except Exception:
                    pass
                return res
            if mode == "install":
                ok, detail = apply_git_update()
                db.log_activity("update", f"Automatic upgrade to v{latest}", detail)
                if ok and shutdown_fn:
                    def _restart_source():
                        time.sleep(4)
                        try: shutdown_fn()
                        except Exception: pass
                        time.sleep(2)
                        spawn_source_restart()
                    threading.Thread(target=_restart_source, daemon=True,
                                     name="jobpilot-source-update-restart").start()
            return res
        installer = res.get("local_installer") or ""
        try:
            if not installer and res.get("installer_url"):
                installer = download_installer(res["installer_url"], latest)
        except Exception as e:
            db.log_activity("update", f"Update v{latest} download failed", f"{type(e).__name__}: {e}")
            return res
        if mode == "install" and installer:
            started, detail = launch_installer(installer, silent=True)
            db.log_activity("update", f"Automatic upgrade to v{latest}", detail)
            if started and shutdown_fn:
                def _later():
                    time.sleep(4)
                    try: shutdown_fn()
                    except Exception: pass
                threading.Thread(target=_later, daemon=True, name="jobpilot-auto-update-shutdown").start()
    return res


AUTO_CHECK_INTERVAL = 30 * 60  # seconds between background update checks


def start_auto_checks(shutdown_fn=None):
    """Background thread: check shortly after startup, then every 30 minutes."""
    global _auto_thread
    if _auto_thread and _auto_thread.is_alive():
        return _auto_thread
    def _loop():
        # Small delay so startup (first scan etc.) isn't competing with the fetch.
        if _auto_stop.wait(20):
            return
        while not _auto_stop.is_set():
            try:
                auto_check_once(shutdown_fn=shutdown_fn)
            except Exception:
                pass
            if _auto_stop.wait(AUTO_CHECK_INTERVAL):
                break
    _auto_thread = threading.Thread(target=_loop, daemon=True, name="jobpilot-auto-updates")
    _auto_thread.start()
    return _auto_thread


def note_version_change():
    """Startup hook: if the running version differs from the last seen one,
    record + notify the successful upgrade. Returns info dict or None."""
    from . import db, notify
    cur = current_version()
    seen = ((db.get_settings().get("app_version_seen") or "").strip())
    db.set_settings({"app_version_seen": cur})
    if not seen:
        # No tracking row yet: either a fresh install (empty DB -> silent) or
        # a manual upgrade from a pre-updater version (existing data -> tell
        # the user the upgrade landed and their data was kept).
        try:
            prior = (db.row("SELECT COUNT(*) AS c FROM activity") or {}).get("c", 0) or \
                    (db.row("SELECT COUNT(*) AS c FROM jobs") or {}).get("c", 0)
        except Exception:
            prior = 0
        if prior and parse_version(cur) >= (1, 1, 1):
            title = "Upgrade successful ✓"
            detail = (f"JobPilot AI v{cur} is running and your data was kept. "
                      "Future upgrades can be done from Settings → App updates.")
            db.log_activity("update", title, detail)
            try: notify.push("update", title, detail, "settings")
            except Exception: pass
            return {"old": "", "new": cur, "upgraded": True}
        return None
    if seen != cur:
        upgraded = is_newer(cur, seen)
        title = "Upgrade successful ✓" if upgraded else f"JobPilot AI updated to v{cur}"
        detail = f"JobPilot AI is now v{cur} (was v{seen}). Your data was kept."
        db.log_activity("update", title, detail)
        try:
            notify.push("update", title, detail, "settings")
        except Exception:
            pass
        return {"old": seen, "new": cur, "upgraded": upgraded}
    return None
