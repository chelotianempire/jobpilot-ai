"""In-app upgrades: check for a newer installer, download it when needed,
launch it, and confirm success on the next launch.

Sources (checked in order):
  1. A local installer — Settings override path, else the newest
     ``*Setup.exe`` next to the app (frozen) or in the project's
     ``release\\`` folder (source runs).
  2. Online, by default — the project's GitHub ``releases/latest`` API
     (``DEFAULT_MANIFEST_URL``; a custom manifest URL from Settings
     overrides it, a blank one falls back to the default). If the API is
     unreachable (e.g. its 60 req/hour anonymous quota is exhausted), the
     GitHub releases web page is used as a quota-free fallback. Also
     accepts a simple JSON document
     ``{"version": "1.2.0", "installer_url": "https://…/Setup.exe", "notes": "…"}``.

FORCED updates: when a newer release exists, desktop clients automatically
download and silently install it (then restart) — there is no opt-out mode.
Publishing a release (``.github/workflows/release.yml`` on a ``v*.*.*`` tag)
therefore upgrades every running client on its next background check.

The installer replaces only program files (the data folder is untouched),
relaunches the app afterwards (Inno [Run] postinstall), and on startup
``note_version_change`` records/logs/notifies the successful upgrade
(old → new version) the first time the new version runs.
"""
import http.client, json, os, re, subprocess, sys, threading, time, urllib.parse, urllib.request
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

# Official release feed every desktop client polls by default. Publishing a
# GitHub Release with the Setup.exe attached (release.yml, on a v*.*.* tag)
# is what makes clients detect + forced-upgrade to that version.
DEFAULT_MANIFEST_URL = "https://api.github.com/repos/chelotianempire/jobpilot-ai/releases/latest"


def effective_manifest_url(settings=None):
    """Online release feed to poll: the configured URL, or the official
    GitHub releases feed when blank/unset (blank never disables detection)."""
    url = ((settings or {}).get("update_manifest_url") or "").strip()
    return url or DEFAULT_MANIFEST_URL


def normalize_update_mode(mode=None):
    """Updates are FORCED: legacy off/notify/download settings are coerced to
    silent auto-install so no client can stay behind on an old release."""
    return "install"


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


def _github_web_feed(url):
    """Rate-limit-free fallback to the GitHub releases web page.

    api.github.com allows only 60 anonymous requests/hour per IP, so several
    clients polling every few minutes can hit HTTP 403 and stop seeing new
    releases entirely. github.com/<owner>/<repo>/releases/latest 302-redirects
    to the latest tag with no API quota; we read the tag from the redirect
    and the Setup.exe asset link from the page (GitHub lazy-loads assets via
    the tag's expanded_assets fragment, which we fetch when the main page
    has no download links; the deterministic release.yml asset name is the
    last resort)."""
    m = re.search(r"api\.github\.com/repos/([^/]+)/([^/]+)/releases/latest", url or "") \
        or re.search(r"github\.com/([^/]+)/([^/]+)/releases/latest", url or "")
    if not m:
        return None
    owner, repo = m.groups()
    req = urllib.request.Request(
        f"https://github.com/{owner}/{repo}/releases/latest",
        headers={"User-Agent": "JobPilotAI"})
    with urllib.request.urlopen(req, timeout=20) as r:
        final = getattr(r, "geturl", lambda: url)() or url
        html = r.read().decode("utf-8", "ignore")

    def _pick_asset(page):
        found = ""
        for href in re.findall(r'href="([^"]*?/releases/download/[^"]+?\.exe)"', page, re.I):
            if href.lower().endswith("setup.exe"):
                return href
            found = found or href
        return found

    _parsed = parse_version(final.rstrip("/").rsplit("/", 1)[-1])
    tag = _ver_str(_parsed) if _parsed != (0, 0, 0) else ""
    asset = _pick_asset(html)
    if not asset and tag:
        # GitHub lazy-loads release assets: the main page HTML carries no
        # download links, they live in the tag's expanded_assets fragment.
        try:
            frag = re.search(r'src="([^"]*expanded_assets/[^"]+)"', html)
            frag_url = frag.group(1) if frag else \
                f"https://github.com/{owner}/{repo}/releases/expanded_assets/v{tag}"
            if frag_url.startswith("/"):
                frag_url = "https://github.com" + frag_url
            freq = urllib.request.Request(frag_url, headers={"User-Agent": "JobPilotAI"})
            with urllib.request.urlopen(freq, timeout=20) as fr:
                asset = _pick_asset(fr.read().decode("utf-8", "ignore"))
        except Exception:
            pass
    if asset and asset.startswith("/"):
        asset = "https://github.com" + asset
    if not asset and tag:
        # Last resort: the deterministic release.yml/Inno asset name.
        asset = (f"https://github.com/{owner}/{repo}/releases/download/"
                 f"v{tag}/JobPilotAI-v{tag}-Setup.exe")
    if not tag or not asset:
        return None
    return {"version": tag, "installer_url": asset, "notes": ""}


def _apply_online_manifest(res, man, cur):
    if man and man.get("version") and (not res["latest"] or is_newer(man["version"], res["latest"])):
        res["latest"] = man["version"]
        res["installer_url"] = man.get("installer_url") or ""
        res["notes"] = man.get("notes") or ""
        res["update_available"] = is_newer(man["version"], cur)
        if res["update_available"]:
            res["update_source"] = "online"


def _fetch_manifest(url, token=""):
    headers = {"User-Agent": "JobPilotAI", "Accept": "application/json"}
    token = (token or "").strip()
    if token and "api.github.com" in url:
        # Authenticated GitHub API calls avoid the 60 req/hr anonymous limit
        # (background checks poll every few minutes).
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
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
           "forced": False, "manifest_url": effective_manifest_url(settings),
           "update_source": "",
           "installer_supported": installer_supported(), "server_mode": not installer_supported()}
    if not res["installer_supported"]:
        res["detail"] = SERVER_UPDATE_HINT
        return res
    # Desktop clients always run the newest release: an available update is
    # mandatory and applied automatically by auto_check_once.
    res["forced"] = True
    try:
        path, ver = _best_local(settings)
        if path:
            res["local_installer"] = str(path)
            if ver:
                res["latest"] = ver
                res["update_available"] = is_newer(ver, cur)
                if res["update_available"]:
                    res["update_source"] = "local"
    except Exception:
        pass
    url = res["manifest_url"]
    _online_failed = False
    try:
        _tok = ((settings or {}).get("github_token") or "") if "api.github.com" in url else ""
        man = _fetch_manifest(url, token=_tok)
        _apply_online_manifest(res, man, cur)
        if not man or not man.get("version"):
            _online_failed = True
    except Exception as e:
        _online_failed = True
        res["error"] = f"online update check failed: {type(e).__name__}: {e}"[:300]
    if _online_failed and "github.com" in url:
        # api.github.com anonymous quota (60/hour/IP) -> HTTP 403 would
        # otherwise blind every client on that IP to new releases forever.
        # The releases web page has no such quota; use it as the fallback.
        try:
            man = _github_web_feed(url)
            if man and man.get("version"):
                _apply_online_manifest(res, man, cur)
                res["error"] = ""
        except Exception:
            pass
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
                res["update_source"] = "git"
                if not res.get("notes"):
                    res["notes"] = f"Source checkout update ({res['git_sha']}) available on main."
    except Exception:
        pass
    return res


_DOWNLOAD_CHUNK = 1024 * 256
_DOWNLOAD_READ_TIMEOUT = 30  # per-read stall timeout: a dead socket (network switch/drop) fails fast and resumes instead of hanging for minutes
_DOWNLOAD_MAX_ATTEMPTS = 12  # in-call resume retries; the preserved .download partial also resumes on later auto-check passes


def download_installer(url, version):
    """Download an installer into data/updates/ and return its path.

    Resumable: an interrupted transfer (network switch/drop or a stalled
    read) keeps its ``.exe.download`` partial and the next attempt continues
    with an HTTP Range request from the saved byte count instead of starting
    over — within this call (retry/backoff) and across calls, so a download
    still completes when the network fails and later returns. A server that
    ignores Range (200 full body) simply rewrites the file from scratch.
    """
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
    tmp = dest.with_suffix(".exe.download")
    have = tmp.stat().st_size if tmp.exists() else 0
    db.log_activity("update", f"Downloading upgrade v{version}",
                    f"From {url} — the app will confirm when the download finishes."
                    + (f" Resuming from {have} bytes already downloaded." if have else ""))
    expected = None  # total installer size, once the server advertises it
    last_exc = None
    for attempt in range(_DOWNLOAD_MAX_ATTEMPTS):
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"User-Agent": "JobPilotAI"}
        if have:
            headers["Range"] = f"bytes={have}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=_DOWNLOAD_READ_TIMEOUT) as r:
                status = getattr(r, "status", 200) or 200
                hdrs = getattr(r, "headers", None) or {}
                if have and status == 206:
                    mode = "ab"
                    cr = hdrs.get("Content-Range") or ""
                    m = re.search(r"bytes (\d+)-(\d+)/(\d+|\*)", cr)
                    if m and int(m.group(1)) != have:
                        tmp.unlink(missing_ok=True)  # resume point mismatch: restart clean
                        continue
                    if m and m.group(3) != "*":
                        expected = int(m.group(3))
                else:
                    # Full-body response (200, or nothing to resume from): rewrite from scratch.
                    mode = "wb"
                    cl = hdrs.get("Content-Length") or ""
                    expected = int(cl) if str(cl).isdigit() else None
                with open(tmp, mode) as f:
                    while True:
                        try:
                            chunk = r.read(_DOWNLOAD_CHUNK)
                        except http.client.IncompleteRead as e:
                            if e.partial:
                                f.write(e.partial)
                            raise
                        if not chunk:
                            break
                        f.write(chunk)
            total = tmp.stat().st_size if tmp.exists() else 0
            if expected is not None and total != expected:
                if total > expected:
                    tmp.unlink(missing_ok=True)  # stale partial: restart clean next attempt
                raise ConnectionError(f"incomplete download: {total} of {expected} bytes")
            tmp.replace(dest)
            db.log_activity("update", f"Upgrade v{version} downloaded",
                            f"Saved to {dest} — closing the app first, then running the installer.")
            return str(dest)
        except urllib.error.HTTPError as e:
            if e.code == 416 and tmp.exists():
                # Range at/past EOF: the saved partial is the complete file when it matches the advertised total.
                cr = ""
                try:
                    cr = (e.headers.get("Content-Range") or "") if e.headers else ""
                except Exception:
                    cr = ""
                m = re.search(r"/(\d+)\s*$", cr or "")
                total_416 = int(m.group(1)) if m else expected
                if total_416 is not None and tmp.stat().st_size == total_416:
                    tmp.replace(dest)
                    db.log_activity("update", f"Upgrade v{version} downloaded",
                                    f"Saved to {dest} — closing the app first, then running the installer.")
                    return str(dest)
                tmp.unlink(missing_ok=True)
                expected = None
                continue
            last_exc = e
            if e.code in (404, 410):
                raise
        except (http.client.HTTPException, OSError) as e:
            last_exc = e
        # Interrupted: the .download partial stays on disk; back off, then resume from it.
        saved = tmp.stat().st_size if tmp.exists() else 0
        db.log_activity("update", f"Upgrade v{version} download interrupted — will resume",
                        f"{saved} of {expected if expected is not None else '?'} bytes saved "
                        f"({type(last_exc).__name__}: {last_exc}); resuming automatically.")
        if attempt + 1 < _DOWNLOAD_MAX_ATTEMPTS:
            time.sleep(min(2 ** attempt, 60))
    raise last_exc or RuntimeError(f"download of v{version} failed")


def cleanup_old_installers(keep_version=None):
    """Delete superseded installer files from data/updates/ so only the
    current version's installer is kept. Versions newer than the running app
    are also kept (an in-flight, resumable upgrade download), as are
    unrecognised filenames. Runs at startup (note_version_change) and on
    every background auto-check pass. Returns the deleted filenames; never
    raises — locked files (e.g. an installer running from one) are skipped
    and retried on the next pass."""
    try:
        if not installer_supported():
            return []
        from . import db
        keep = parse_version(keep_version or current_version())
        if keep == (0, 0, 0):
            return []
        upd_dir = db.DATA_DIR / "updates"
        if not upd_dir.is_dir():
            return []
        deleted = []
        for p in sorted(upd_dir.glob("JobPilotAI-*-Setup.exe*")):
            ver = parse_version(_version_from_name(p.name))
            if ver == (0, 0, 0) or ver >= keep:
                continue
            try:
                p.unlink()
                deleted.append(p.name)
            except OSError:
                pass
        if deleted:
            try:
                db.log_activity("update", "Cleaned up old installers",
                                f"Removed {len(deleted)} superseded installer file(s) from updates, "
                                f"keeping v{_ver_str(keep)} and newer: {', '.join(deleted)[:300]}")
            except Exception:
                pass
        return deleted
    except Exception:
        return []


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


def _clean_pyi_env():
    """Environment for the detached upgrade runner with PyInstaller's private
    worker variables removed. PyInstaller 6.10+ treats an inherited
    _PYI_ARCHIVE_FILE that matches the exe path as "this process is the old
    app's worker child" and skips extraction, loading python3xx.dll from the
    OLD _MEI folder that is deleted when the app closes ->
    "Failed to load Python DLL". PYINSTALLER_RESET_ENVIRONMENT is PyInstaller's
    official switch to force a fresh top-level extraction on relaunch."""
    env = {k: v for k, v in os.environ.items()
           if not (k.startswith("_PYI_") or k.startswith("PYINSTALLER_")
                   or k.startswith("_MEIPASS"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _spawn_upgrade_runner(installer_path, silent=True):
    """Detach a waiter that launches the installer only AFTER this app
    process has fully exited — files are never replaced under a running exe.
    The waiter (hidden PowerShell) outlives the app, waits for this PID to
    exit, then starts the installer; Inno's postinstall [Run] step relaunches
    the upgraded app. Its environment is stripped of PyInstaller worker vars
    so the relaunched exe extracts cleanly (see _clean_pyi_env).
    Returns True when spawned — the caller should then shut the app down
    promptly. Returns False without side effects when the runner cannot be
    detached (caller leaves the app running and retries)."""
    if not _is_windows() or not installer_supported():
        return False
    p = Path(installer_path)
    if not p.is_file():
        return False
    arg_list = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART") if silent else ()
    exe = str(p).replace("'", "''")
    ps = ("$ErrorActionPreference='SilentlyContinue'; "
          "Get-ChildItem Env: | Where-Object { $_.Name -like '_PYI_*' -or "
          "$_.Name -like 'PYINSTALLER_*' -or $_.Name -like '_MEIPASS*' } | "
          "ForEach-Object { Remove-Item \"Env:$($_.Name)\" -ErrorAction SilentlyContinue }; "
          "$env:PYINSTALLER_RESET_ENVIRONMENT='1'; "
          f"Wait-Process -Id {os.getpid()} -Timeout 90; "
          "Start-Sleep -Seconds 2; "
          f"if (Get-Process -Id {os.getpid()} -ErrorAction SilentlyContinue) {{ exit 1 }}; "
          f"Start-Process -FilePath '{exe}'" +
          (" -ArgumentList " + ",".join("'" + a + "'" for a in arg_list) if arg_list else ""))
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-Command", ps],
            close_fds=True,
            creationflags=_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            env=_clean_pyi_env())
        return True
    except Exception:
        return False


# -- automatic checks ---------------------------------------------------------
# FORCED updates: every background pass checks the release feed and, when a
# newer version exists, downloads + silently installs it and restarts (data
# kept). The legacy auto_update_mode setting (off/notify/download) no longer
# opts a client out — see normalize_update_mode. Server deployments are the
# only exception (they update by redeploying, never via the Windows installer).
_auto_thread = None
_auto_stop = threading.Event()
_forced_launched = set()   # versions already launched by this process
_forced_warned = set()     # (version, reason) already logged/notified once


def auto_check_once(settings=None, shutdown_fn=None):
    """One forced-update pass. Returns the check result (or None on servers).
    Network failures are quiet here — the manual Check button shows errors,
    and the next background pass retries automatically."""
    from . import db, notify
    settings = settings if settings is not None else db.get_settings()
    if not installer_supported():
        return None  # servers update by redeploy — never download/launch installers
    cleanup_old_installers()  # keep only the current version's installer in data/updates
    res = check(settings)
    if not res.get("update_available"):
        return res
    latest = res.get("latest") or ""
    if latest and latest in _forced_launched:
        return res  # already installing this version; don't relaunch/loop

    # Never interrupt a scan/rescore + send cycle mid-flight: defer to the
    # next pass (the upgrade still happens automatically once it finishes).
    try:
        from .agent import AGENT as _AG
        if _AG.scanning:
            _key = (latest, "scanning")
            if _key not in _forced_warned:
                _forced_warned.add(_key)
                db.log_activity("update", f"Forced upgrade to v{latest} deferred",
                                "A local scan/rescore is running — the forced upgrade runs automatically as soon as it finishes.")
            return res
    except Exception:
        pass

    def _warn_once(reason, title, detail):
        _key = (latest, reason)
        if _key in _forced_warned:
            return
        _forced_warned.add(_key)
        db.log_activity("update", title, detail)
        try:
            notify.push("update", title, detail, "settings")
        except Exception:
            pass

    db.log_activity("update", f"New release v{latest} — forced upgrade starting",
                    "JobPilot updates automatically to new releases (no action needed); your data is kept.")
    try:
        notify.push("update", f"Upgrading to v{latest} automatically",
                    "A newer JobPilot AI release was found — downloading and installing now (your data is kept).",
                    "settings")
    except Exception:
        pass

    # Source checkout: self-update by fast-forwarding main and restarting
    # the python process (never the Windows installer - that would leave
    # the source launcher stale and prompt again next start).
    if res.get("git_update") and source_checkout_root():
        if res.get("git_dirty"):
            _warn_once("dirty", f"Forced upgrade to v{latest} waiting (uncommitted local changes)",
                       "Commit or stash local changes so JobPilot can fast-forward main automatically.")
            return res
        ok, detail = apply_git_update()
        db.log_activity("update", f"Forced upgrade to v{latest}", detail)
        if ok:
            _forced_launched.add(latest)
            if shutdown_fn:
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
        db.log_activity("update", f"Forced upgrade to v{latest} download failed (will retry)",
                        f"{type(e).__name__}: {e}")
        return res
    if installer:
        # Close FIRST, install SECOND: the detached runner waits for this
        # process to exit before launching the installer (files unlocked),
        # and Inno's postinstall step relaunches the upgraded app.
        if _spawn_upgrade_runner(installer, silent=True):
            _forced_launched.add(latest)
            db.log_activity("update", f"Forced upgrade to v{latest}",
                            "App is closing first so files are unlocked; the installer then runs silently "
                            "and relaunches the upgraded app (your data is kept).")
            if shutdown_fn:
                def _close_now():
                    time.sleep(1)
                    try: shutdown_fn()
                    except Exception: pass
                threading.Thread(target=_close_now, daemon=True, name="jobpilot-auto-update-close").start()
        else:
            db.log_activity("update", f"Forced upgrade to v{latest} could not start",
                            "The close-first upgrade runner could not be detached — nothing was closed; the next background check retries.")
    else:
        _warn_once("no-installer", f"Forced upgrade to v{latest} has no installer",
                   "The release feed named no Setup.exe asset — publish the installer with the GitHub Release.")
    return res


AUTO_CHECK_INTERVAL = 5 * 60  # seconds between background forced-update checks


def start_auto_checks(shutdown_fn=None):
    """Background thread: forced-update check shortly after startup, then every 5 minutes."""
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
    cleanup_old_installers(cur)  # startup purge of superseded installer downloads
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
