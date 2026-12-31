"""Cloudflare Tunnel provisioning, driven from inside JobPilot.

Modes:
 - Quick Tunnel (no Cloudflare account): temporary trycloudflare.com URL.
 - Named Tunnel (free Cloudflare account): stable custom-domain URL.
   The user signs in once via `cloudflared tunnel login` (browser opens,
   they pick/confirm their own Cloudflare account); the resulting
   origin certificate in ~/.cloudflared/cert.pem binds this machine to
   that account. JobPilot then creates the tunnel + DNS route and runs it.
The tunnel process is managed here (spawned/monitored/stopped) and its
log is kept in ../logs/cloudflared*.log (sibling of data/ so a running
tunnel never locks the synced data folder) for diagnostics.
"""
import re, shutil, subprocess, sys, threading, time, urllib.request
from pathlib import Path

from . import db

CLOUDFLARED_URLS = {
    "win32": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe",
    "linux": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64",
    "darwin": "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-amd64",
}

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: never flash a console

_proc = None
_login_proc = None
_mode = None          # "quick" | "named" | None
_quick_url = ""
_lock = threading.Lock()
_last_port = 8765
_LEGACY_TUNNEL_LOGS = ("cloudflared-named.log", "cloudflared-quick.log", "cloudflared-login.log")

def _tools_dir():
    """Where the bundled/downloaded cloudflared lives: next to the .exe when
    frozen (per-user install dir is writable), else the project tools/."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "tools"
    return Path(__file__).resolve().parent.parent / "tools"

def _exe_name():
    return "cloudflared.exe" if sys.platform == "win32" else "cloudflared"

def server_managed():
    """True on a server deployment (non-loopback bind): the tunnel is owned
    by the deployment (docker-compose `cloudflared` service with a
    remotely-managed token, a credentials-file tunnel moved from the PC, or
    the user's own reverse proxy) — the app must never spawn a second
    in-app tunnel competing with it."""
    try:
        from . import account as _acct
        return _acct.server_exposed()
    except Exception:
        return False

SERVER_TUNNEL_HINT = ("Tunnels are managed by this server's deployment "
                      "(Cloudflare Tunnel → your subdomain, configured in "
                      "docker-compose / the Cloudflare dashboard), not from "
                      "inside the app. Stop/start it there.")

def _guard_not_server_managed():
    if server_managed():
        raise RuntimeError(SERVER_TUNNEL_HINT)

def cloudflared_path():
    # Platform-correct name only: a stray windows cloudflared.exe in tools/
    # must never be picked (and fail to exec) on Linux/macOS.
    local = _tools_dir() / _exe_name()
    if local.exists(): return str(local)
    return shutil.which("cloudflared") or ""

def ensure_cloudflared():
    """cloudflared path, downloading it on first use when missing (one-time
    ~50 MB from GitHub releases — not bundled into the installer). Raises
    RuntimeError with a manual-download URL when the fetch fails."""
    _guard_not_server_managed()
    existing = cloudflared_path()
    if existing: return existing
    url = CLOUDFLARED_URLS.get(sys.platform) or CLOUDFLARED_URLS["linux"]
    dest_dir = _tools_dir(); dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / _exe_name()
    tmp = dest.with_suffix(dest.suffix + ".download")
    db.log_activity("cloud", "Cloudflare: downloading cloudflared (one-time)",
                    f"Fetching {url} — only needed for tunnels, skipped until first use.")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "JobPilotAI"})
        with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, length=1024 * 256)
        tmp.replace(dest)
        if sys.platform != "win32":
            dest.chmod(0o755)
    except Exception as e:
        try: tmp.unlink(missing_ok=True)
        except Exception: pass
        raise RuntimeError(f"could not download cloudflared ({type(e).__name__}: {e}) — download manually from {url} into {dest_dir}")
    db.log_activity("cloud", "Cloudflare: cloudflared ready", f"Saved to {dest}")
    return str(dest)

def _cert_path():
    return Path.home() / ".cloudflared" / "cert.pem"

def logged_in():
    return _cert_path().exists()

def _logs_dir():
    # Runtime logs live NEXT TO data/, never inside it: a cloudflared child
    # holding its stdout log open would otherwise lock the data folder on
    # Windows and break atomic cloud-sync swaps.
    return Path(db.DATA_DIR).parent / "logs"

def _log_path(name):
    return _logs_dir() / name

def _legacy_log_path(name):
    return Path(db.DATA_DIR) / name

def _log_file(name):
    p = _log_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p.open("ab")

def _spawn(args, log_name):
    cf = ensure_cloudflared()
    log = _log_file(log_name)
    kwargs = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen([cf] + args, stdout=log, stderr=subprocess.STDOUT, **kwargs)

def _run_cli(args, timeout=90):
    cf = ensure_cloudflared()
    r = subprocess.run([cf] + args, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
    return r.returncode, (r.stdout or "") + (r.stderr or "")

def _saved_pid():
    try: return int(db.get_settings().get("cloud_tunnel_pid") or 0)
    except Exception: return 0

def _pid_alive_cloudflared(pid):
    if not pid: return False
    try:
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                               capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW)
            return "cloudflared" in (r.stdout or "").lower()
        import os, signal
        os.kill(pid, 0); return True
    except Exception:
        return False

def _all_cloudflared_pids():
    """All cloudflared processes on this machine (managed or started by hand
    via start-cloudflare-tunnel.bat) — JobPilot allows exactly ONE tunnel."""
    pids = []
    try:
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq cloudflared.exe", "/FO", "CSV", "/NH"],
                               capture_output=True, text=True, timeout=15, creationflags=_NO_WINDOW)
            for line in (r.stdout or "").splitlines():
                parts = [p.strip().strip('"') for p in line.split(",")]
                if len(parts) >= 2 and parts[0].lower() == "cloudflared.exe":
                    try: pids.append(int(parts[1]))
                    except Exception: pass
        elif shutil.which("pgrep"):
            r = subprocess.run(["pgrep", "-x", "cloudflared"], capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW)
            pids = [int(x) for x in (r.stdout or "").split() if x.strip().isdigit()]
        else:
            # Slim containers have no procps: scan /proc directly.
            for _comm in Path("/proc").glob("[0-9]*/comm"):
                try:
                    if _comm.read_text(encoding="utf-8").strip() == "cloudflared":
                        pids.append(int(_comm.parent.name))
                except Exception:
                    continue
    except Exception:
        pass
    return pids

def _any_running():
    if _proc and _proc.poll() is None: return True
    if _pid_alive_cloudflared(_saved_pid()): return True
    return bool(_all_cloudflared_pids())

def _kill_pid(pid):
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15, creationflags=_NO_WINDOW)
        else:
            import os, signal
            os.kill(pid, signal.SIGTERM)
    except Exception:
        pass

def _spawn_remember(args, log_name, mode):
    proc = _spawn(args, log_name)
    try: db.set_settings({"cloud_tunnel_mode": mode, "cloud_tunnel_pid": str(proc.pid)})
    except Exception: pass
    return proc

def _tunnel_visible(settings):
    """Whether the ACTIVE profile may use/report a tunnel: main always; other
    profiles only with their own tunnel config or when main shares its tunnel
    (get_settings already blanks/inherits values accordingly)."""
    if db.active_profile_id() == "main":
        return True
    if str(settings.get("cloud_tunnel_share_profiles") or "false").strip().lower() in ("true", "1", "yes", "on"):
        return True
    return any(str(settings.get(k) or "").strip() for k in ("cloud_tunnel_name", "cloud_tunnel_id", "cloud_tunnel_mode"))


def status():
    global _quick_url
    settings = db.get_settings()
    if not _tunnel_visible(settings):
        # This profile has no tunnel of its own and main isn't sharing: its
        # console reports no tunnel even if another profile's process runs.
        return {"installed": bool(cloudflared_path()), "cloudflared_path": cloudflared_path(),
                "logged_in": logged_in(), "login_running": bool(_login_proc and _login_proc.poll() is None),
                "running": False, "mode": "none", "public_url": "", "server_managed": server_managed(),
                "disabled_reason": SERVER_TUNNEL_HINT if server_managed() else "",
                "tunnel_name": "", "tunnel_id": "", "cloud_url": ""}
    proc_alive = bool(_proc and _proc.poll() is None)
    # Adopt an orphaned tunnel process from a previous server run (pid persisted)
    pid_alive = False if proc_alive else _pid_alive_cloudflared(_saved_pid())
    any_alive = pid_alive or bool(_all_cloudflared_pids())
    running = proc_alive or any_alive
    mode = (_mode if proc_alive else (settings.get("cloud_tunnel_mode") or None)) if running else None
    if running and not mode: mode = "quick"  # externally started tunnel (bat script) is a quick tunnel
    public_url = ""
    if mode == "named":
        public_url = settings.get("cloud_url") or ""
    elif mode == "quick":
        public_url = _quick_url or _parse_quick_url()
    return {"installed": bool(cloudflared_path()), "cloudflared_path": cloudflared_path(),
            "logged_in": logged_in(), "login_running": bool(_login_proc and _login_proc.poll() is None),
            "running": running, "mode": mode or "none", "public_url": public_url,
            "server_managed": server_managed(),
            "disabled_reason": SERVER_TUNNEL_HINT if server_managed() else "",
            "tunnel_name": settings.get("cloud_tunnel_name") or "",
            "tunnel_id": settings.get("cloud_tunnel_id") or "",
            "cloud_url": settings.get("cloud_url") or ""}

def _parse_quick_url():
    for p in (_log_path("cloudflared-quick.log"), _legacy_log_path("cloudflared-quick.log")):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
            m = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com", text)
            if m: return m[-1]
        except Exception:
            continue
    return ""

# -- login -------------------------------------------------------------------
def start_login():
    _guard_not_server_managed()
    global _login_proc
    if logged_in(): return status()
    if _login_proc and _login_proc.poll() is None: return status()
    _login_proc = _spawn(["tunnel", "login"], "cloudflared-login.log")
    return status()

# -- named tunnel ---------------------------------------------------------
_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

def _write_ingress_config(hostname, tunnel_id, port=8765, directory=None):
    """Write ~/.cloudflared/config.yml routing hostname -> the local app.
    Without ingress rules a locally-managed tunnel serves 503 to everything —
    `tunnel create` + `route dns` alone do NOT create this file."""
    cfg_dir = Path(directory) if directory else Path.home() / ".cloudflared"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    if tunnel_id:
        # forward slashes only: a Windows backslash path in double-quoted YAML
        # is parsed for escapes (\Users -> invalid \U hex escape) and rejected
        cred = (cfg_dir / f"{tunnel_id}.json").as_posix()
        lines += [f"tunnel: {tunnel_id}", f'credentials-file: "{cred}"', ""]
    lines += ["ingress:",
              f"  - hostname: {hostname}",
              f"    service: http://127.0.0.1:{int(port)}",
              "  - service: http_status:404", ""]
    path = cfg_dir / "config.yml"
    tmp = cfg_dir / "config.yml.tmp"
    tmp.write_text("\n".join(lines), encoding="utf-8")
    tmp.replace(path)
    return str(path)

def setup_named(name, hostname, port=8765):
    _guard_not_server_managed()
    name = (name or "jobpilot").strip(); hostname = (hostname or "").strip().lower()
    if not _NAME_RE.match(name): raise ValueError("tunnel name may only contain letters, numbers, - and _")
    if not _HOST_RE.match(hostname): raise ValueError("enter a valid hostname like jobpilot.example.com")
    if not logged_in():
        raise RuntimeError("not signed in to Cloudflare yet — use “Sign in to Cloudflare” first (your browser account is the one that gets connected)")
    # create (or look up existing tunnel of this name)
    code, out = _run_cli(["tunnel", "create", name])
    tid = ""
    m = re.search(r"\b[0-9a-f]{8}-[0-9a-f-]{27,}\b", out)
    if m: tid = m.group(0)
    if not tid:
        _c2, out2 = _run_cli(["tunnel", "list"])
        for line in out2.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1] == name:
                tid = parts[0]; break
    if not tid:
        raise RuntimeError(f"could not create/find tunnel '{name}': {out.strip()[-300:]}")
    db.set_settings({"cloud_tunnel_name": name, "cloud_tunnel_id": tid, "cloud_url": f"https://{hostname}"})
    _write_ingress_config(hostname, tid, port)
    code2, out2 = _run_cli(["tunnel", "route", "dns", name, hostname])
    st = status()
    if code2 != 0:
        # External DNS (e.g. a free DuckDNS/dpDNS subdomain, no paid domain):
        # Cloudflare can't create the record, but the user can add a CNAME
        # at their provider pointing at <tunnel-id>.cfargotunnel.com.
        st["manual_cname"] = f"{tid}.cfargotunnel.com"
        st["warning"] = (f"Tunnel created, but {hostname} is not a zone in this Cloudflare account, so DNS couldn't be routed automatically. "
                         f"Add a CNAME record at your DNS provider (DuckDNS etc.) for {hostname} pointing to {tid}.cfargotunnel.com, then Start tunnel.")
    return st

def run_named(port=None):
    _guard_not_server_managed()
    global _proc, _mode, _last_port
    s = db.get_settings()
    if not _tunnel_visible(s):
        raise RuntimeError("No cloud tunnel is configured for this profile — set up your own named tunnel in Cloud Hub, or ask the main account to share its tunnel.")
    name = s.get("cloud_tunnel_name") or "jobpilot"
    _last_port = int(port or 8765)
    # Refresh ingress config so a tunnel created before this fix (or on a new
    # port) still routes hostname -> local app instead of serving 503.
    _host = ""
    try:
        from urllib.parse import urlparse as _up
        _host = _up(s.get("cloud_url") or "").hostname or ""
    except Exception:
        pass
    if _host:
        try: _write_ingress_config(_host, s.get("cloud_tunnel_id") or "", _last_port)
        except Exception: pass
    with _lock:
        if _any_running():
            return {**status(), "already_running": True}
        stop_locked()
        _proc = _spawn_remember(["tunnel", "run", name], "cloudflared-named.log", "named")
        _mode = "named"
    time.sleep(2)
    return status()

# -- quick tunnel -----------------------------------------------------------
def start_quick(port):
    _guard_not_server_managed()
    global _proc, _mode, _quick_url, _last_port
    _last_port = int(port or 8765)
    with _lock:
        if _any_running():
            return {**status(), "already_running": True}
        stop_locked()
        _quick_url = ""
        try: _log_path("cloudflared-quick.log").parent.mkdir(parents=True, exist_ok=True)
        except Exception: pass
        try: _log_path("cloudflared-quick.log").write_bytes(b"")  # no stale URLs
        except Exception: pass
        _proc = _spawn_remember(["tunnel", "--url", f"http://127.0.0.1:{_last_port}", "--no-autoupdate"],
                                "cloudflared-quick.log", "quick")
        _mode = "quick"
    for _ in range(25):
        if _proc.poll() is not None: break
        _quick_url = _parse_quick_url()
        if _quick_url: break
        time.sleep(1)
    if _quick_url: time.sleep(20)  # let public DNS propagate BEFORE first query (avoids negative-cache poisoning)
    return status()

def _remove_legacy_logs():
    for name in _LEGACY_TUNNEL_LOGS:
        try: _legacy_log_path(name).unlink(missing_ok=True)
        except Exception: pass

def prepare_for_data_replace():
    """Release a legacy cloudflared stdout log inside data/ before a sync
    swap. New tunnels log to ../logs and stay connected untouched. Returns
    restart info when an app-managed tunnel had to be stopped."""
    global _proc, _mode, _quick_url
    s = db.get_settings()
    mode = s.get("cloud_tunnel_mode") or ""
    if mode not in ("quick", "named"):
        return {}
    legacy = any(_legacy_log_path(n).exists() for n in _LEGACY_TUNNEL_LOGS)
    if not legacy:
        return {}
    running = bool(_proc and _proc.poll() is None) or _any_running()
    if not running:
        _remove_legacy_logs()
        return {}
    with _lock:
        stop_locked()
    _remove_legacy_logs()
    return {"mode": mode, "port": _last_port or 8765}

def finish_data_replace(info):
    if not info:
        return
    mode = info.get("mode")
    port = int(info.get("port") or 8765)
    def _restart():
        try:
            if mode == "quick": start_quick(port)
            elif mode == "named": run_named(port)
        except Exception:
            pass
    threading.Thread(target=_restart, daemon=True, name="tunnel-resume").start()

def stop_inapp_only():
    """Terminate only the tunnel process this app instance spawned (used
    before a data sync replaces files)."""
    global _proc, _mode, _quick_url
    if _proc and _proc.poll() is None:
        try: _proc.terminate()
        except Exception: pass
        try: _proc.wait(timeout=6)
        except Exception:
            try: _proc.kill()
            except Exception: pass
    _proc = None; _mode = None; _quick_url = ""

def stop_locked():
    global _proc, _mode, _quick_url
    if _proc and _proc.poll() is None:
        try: _proc.terminate()
        except Exception: pass
        try: _proc.wait(timeout=6)
        except Exception:
            try: _proc.kill()
            except Exception: pass
    else:
        pid = _saved_pid()
        if pid and _pid_alive_cloudflared(pid): _kill_pid(pid)
    # Exactly one tunnel may run: Stop also ends tunnels started by hand
    # (start-cloudflare-tunnel.bat) so Stop really stops everything.
    for pid in _all_cloudflared_pids():
        _kill_pid(pid)
    _proc = None; _mode = None; _quick_url = ""
    try: db.set_settings({"cloud_tunnel_mode": "", "cloud_tunnel_pid": ""})
    except Exception: pass

def ensure_persisted(port):
    """A tunnel the user started keeps running until they press Stop:
    signing out or closing the browser never stops it, and after an app
    restart it is adopted (same process/URL) or restarted automatically."""
    global _last_port
    _last_port = int(port or 8765)
    if server_managed():
        return  # deployment owns the tunnel on a server - never spawn one in-app
    try:
        s = db.get_settings()
        mode = s.get("cloud_tunnel_mode") or ""
        if mode not in ("quick", "named"): return
        legacy = any(_legacy_log_path(n).exists() for n in _LEGACY_TUNNEL_LOGS)
        if _any_running():
            if not legacy:
                return  # a new-style tunnel is already serving (adopted) - never start a second one
            # A pre-v1.1.17 tunnel may hold data/cloudflared*.log open. Restart
            # it once so its stdout moves to ../logs and data sync can swap.
            with _lock:
                stop_locked()
            _remove_legacy_logs()
            try: db.set_settings({"cloud_tunnel_mode": mode, "cloud_tunnel_pid": ""})
            except Exception: pass
        elif legacy:
            _remove_legacy_logs()
        db.set_settings({"cloud_tunnel_pid": ""})
        def _restart():
            try:
                if mode == "quick": start_quick(_last_port)
                else: run_named(_last_port)
            except Exception:
                pass
        threading.Thread(target=_restart, daemon=True, name="tunnel-resume").start()
    except Exception:
        pass

def stop():
    with _lock:
        stop_locked()
        # verify every cloudflared process is really gone (retry once)
        for _ in range(10):
            remain = _all_cloudflared_pids()
            if not remain: break
            for pid in remain: _kill_pid(pid)
            time.sleep(0.5)
    return status()
