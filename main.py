#!/usr/bin/env python3
"""JobPilot AI launcher — fast, standalone, local.

Double-click Start JobPilot.bat (or run: python main.py).
- Binds 127.0.0.1:8765, opens your browser.
- The background agent keeps running even if you close/minimize the browser.
- Running it again while already open just re-opens the UI (single instance).
"""
import subprocess, sys, threading, time, urllib.request, webbrowser
from pathlib import Path

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import json, os
# Cloud deployment sets JOBPILOT_HOST=0.0.0.0 and JOBPILOT_PORT (see Dockerfile).
# Render/Railway/Fly inject PORT instead — honour that too.
HOST = os.environ.get("JOBPILOT_HOST", "127.0.0.1")
PORT = int(os.environ.get("JOBPILOT_PORT") or os.environ.get("PORT") or "8765")
URL = f"http://{HOST}:{PORT}/"
# Live cloud server (Docker/PaaS, binds 0.0.0.0): there is no local browser
# to open — and attempting it in a slim container is pointless noise.
_OPEN_BROWSER = HOST in ("127.0.0.1", "localhost", "::1") and \
    os.environ.get("JOBPILOT_CLOUD", "").strip().lower() not in ("1", "true", "yes")

def _browser_url():
    h = "127.0.0.1" if HOST in ("0.0.0.0", "::") else HOST
    return f"http://{h}:{PORT}/"

def already_running():
    try:
        with urllib.request.urlopen(f"http://{HOST}:{PORT}/api/health", timeout=1.2) as r:
            return r.status == 200
    except Exception:
        return False

def _pid_alive(pid):
    if not pid: return False
    try:
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                               capture_output=True, text=True, timeout=10, creationflags=_NO_WINDOW)
            return str(pid) in (r.stdout or "")
        os.kill(pid, 0); return True
    except Exception:
        return False

def acquire_instance_lock():
    """Single-instance guard: a second launch (same data dir) must not spawn
    another server/agent — it just reopens the UI of the running one."""
    try:
        from jobpilot.db import DATA_DIR
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        lock = DATA_DIR / "jobpilot.lock"
        if lock.exists():
            try:
                old = int((lock.read_text(encoding="utf-8").strip() or "0"))
            except Exception:
                old = 0
            if old and old != os.getpid() and _pid_alive(old):
                return False
        lock.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except Exception:
        return True  # never block startup on lock errors

def _log_crash(exc):
    """Append a traceback to data\\app-error.log (best-effort). The windowed
    .exe otherwise dies silently and the UI just shows 'Failed to fetch'."""
    try:
        import traceback
        from jobpilot.db import DATA_DIR
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(DATA_DIR / "app-error.log", "a", encoding="utf-8") as f:
            f.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
            traceback.print_exception(exc, file=f)
        return True
    except Exception:
        return False

def _release_instance_lock():
    try:
        from jobpilot.db import DATA_DIR
        lock = DATA_DIR / "jobpilot.lock"
        if lock.exists() and (lock.read_text(encoding="utf-8").strip() or "") == str(os.getpid()):
            lock.unlink()
    except Exception:
        pass

def main():
    if "--headless-scan" in sys.argv:
        """Cloud/cron mode (GitHub Actions, serverless cron): run one cloud
        action selected by JOBPILOT_RUN_MODE (scan | report | repair | both),
        print a JSON summary and exit. No web server, no browser.
        JOBPILOT_CLOUD=1 semantics: email-only listings, eligible matches
        auto-approved + sent unattended, daily report when due."""
        os.environ.setdefault("JOBPILOT_CLOUD", "1")
        from jobpilot import db as _db
        _db.connect()
        # The scheduled cloud executor is the MAIN profile only. A bundle
        # seeded while another profile was active carries that profile as
        # active (profile id=1 mirrors it) — switch to main first (saves the
        # outgoing snapshot, then mirrors main into id=1) so a cloud run can
        # never draft/send as the wrong person with the wrong CV.
        if _db.active_profile_id() != "main":
            _db.switch_profile("main")
        from jobpilot.agent import (AGENT, maybe_cloud_report, send_report,
                                    write_hub_status)
        _mode = (os.environ.get("JOBPILOT_RUN_MODE") or "scan").strip().lower()
        if _mode not in ("scan", "report", "repair", "both"):
            _mode = "scan"
        # Strict mutual exclusion: never run a cloud-mode headless action on a
        # local desktop (it bypasses the local executor lease). GitHub Actions
        # (GITHUB_ACTIONS=true), an exposed live server, or an explicit
        # JOBPILOT_ALLOW_LOCAL_CLOUD=1 override (still refused while cloud is
        # active) are allowed.
        try:
            from jobpilot import cloudsync as _cs
            _blocked = _cs.cloud_mode_local_block_reason()
            if _blocked:
                print(json.dumps({"ok": False, "mode": _mode, "detail": _blocked,
                                  "blocked_by_local_cloud_guard": True}))
                sys.exit(1)
        except SystemExit:
            raise
        except Exception:
            pass
        _report = None
        if _mode == "report":
            try:
                _out = send_report()
                _report = {k: _out.get(k) for k in ("sent", "detail", "path")}
                res = {"ok": True, "mode": _mode,
                       "detail": f"report generated: emailed={_out.get('sent')} · {_out.get('detail')}"}
            except Exception as e:
                res = {"ok": False, "mode": _mode, "detail": f"report failed: {type(e).__name__}: {e}"}
        elif _mode == "repair":
            try:
                _rs = AGENT.correct_failed_sends()
                res = {"ok": True, "mode": _mode, "repair": _rs,
                       "detail": f"repair: {_rs.get('resent', 0)} corrected resends sent, "
                                 f"{_rs.get('failed', 0)} failed, {_rs.get('blocked', 0)} blocked "
                                 f"(checked {_rs.get('checked', 0)})"}
            except Exception as e:
                res = {"ok": False, "mode": _mode, "detail": f"repair failed: {type(e).__name__}: {e}"}
        else:
            res = AGENT.scan_once("headless cloud run")
            try:
                if _mode == "both":
                    _out = send_report()
                    _report = {k: _out.get(k) for k in ("sent", "detail", "path")}
                else:
                    _rep = maybe_cloud_report()
                    if _rep: _report = {k: _rep.get(k) for k in ("sent", "detail", "path")}
            except Exception:
                pass
        try:
            write_hub_status(_mode, {k: v for k, v in res.items() if k != "report"})
        except Exception:
            pass
        print(json.dumps({**res, "report": _report}, default=str))
        sys.exit(0 if res.get("ok") else 1)
    if "--stop" in sys.argv:
        print("Stop: close the JobPilot window / use Stop JobPilot.bat, or end pythonw running main.py")
        return
    if already_running():
        if _OPEN_BROWSER: webbrowser.open(_browser_url())
        print(f"JobPilot already running — opened {_browser_url()}")
        return
    if not acquire_instance_lock():
        if _OPEN_BROWSER: webbrowser.open(_browser_url())
        print(f"JobPilot already running — opened {_browser_url()}")
        return
    from jobpilot.api import serve
    try:
        srv = serve(HOST, PORT)
    except OSError:
        # Lost a simultaneous-launch race on the port: the other instance won.
        if already_running():
            if _OPEN_BROWSER: webbrowser.open(_browser_url())
            print(f"JobPilot already running — opened {_browser_url()}")
            return
        raise
    except Exception as e:
        _log_crash(e)
        _release_instance_lock()
        raise
    if HOST in ("0.0.0.0", "::"):
        print(f"JobPilot AI listening on {HOST}:{PORT} (server mode — reach it via your tunnel/reverse-proxy URL)")
    else:
        print(f"JobPilot AI running at {_browser_url()}  (agent works in the background — close the browser anytime)")
    if _OPEN_BROWSER: webbrowser.open(_browser_url())
    # Graceful SIGTERM (docker stop / systemd / PaaS redeploy): shut the HTTP
    # server down cleanly instead of dying mid-request; a second signal exits.
    import signal as _signal
    def _on_term(signum, frame):
        def _later():
            try:
                from jobpilot.agent import AGENT as _A; _A.request_stop()
            except Exception: pass
            try: srv.shutdown()
            except Exception: pass
        threading.Thread(target=_later, daemon=True).start()
    try:
        _signal.signal(_signal.SIGTERM, _on_term)
    except Exception:
        pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()
    except Exception as e:
        _log_crash(e)
        raise
    finally:
        _release_instance_lock()

if __name__ == "__main__":
    main()
