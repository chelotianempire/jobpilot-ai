"""Fully-remote (server deployment) checks — run: python tests/test_remote.py
Covers the desktop→remote migration guards: password enforcement on a
public bind, installer/tunnel/form-assist desktop-only gating, the
Cloudflare-Tunnel Gmail redirect URI, blockers, and JOBPILOT_DATA_DIR."""
import os, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# isolate DB/account in a temp dir (same pattern as test_core.py)
from jobpilot import db
tmp = Path(tempfile.mkdtemp())
db.DATA_DIR = tmp; db.DB_PATH = tmp / "t.db"; db.VAULT_DIR = tmp / "vault"; db.GENERATED_DIR = tmp / "gen"
db._conn = None
db.connect()

from jobpilot import account, blockers, cloudflare, formfill, updater
import jobpilot.api as api

_orig_host = os.environ.get("JOBPILOT_HOST")
def _set_host(v):
    if v is None: os.environ.pop("JOBPILOT_HOST", None)
    else: os.environ["JOBPILOT_HOST"] = v

try:
    # --- server_exposed + forced password lock on public binds -----------------
    _set_host("127.0.0.1"); assert account.server_exposed() is False
    _set_host("0.0.0.0");   assert account.server_exposed() is True
    _set_host("::");        assert account.server_exposed() is True
    _set_host(None);        assert account.server_exposed() is False

    account.update(name="Remote User", email="r@example.com", password="longenoughpassword", require_lock=False)
    _set_host("127.0.0.1"); assert account.locked() is False, "local run stays unlocked when require_lock off"
    _set_host("0.0.0.0");   assert account.locked() is True, "public bind must enforce the password"
    assert account.public()["server_exposed"] is True and account.public()["lock_enforced"] is True

    # --- blockers flag a password-less public deployment -----------------------
    Path(tmp / "account.json").unlink()
    ids = [b["id"] for b in blockers.compute(settings={}, profile={})]
    assert "remote-no-password" in ids, ids
    assert "remote-single-executor" in ids, ids
    _set_host("127.0.0.1")
    ids = [b["id"] for b in blockers.compute(settings={}, profile={})]
    assert "remote-no-password" not in ids and "remote-single-executor" not in ids, ids

    # --- updater: installer flow is desktop-only -------------------------------
    _orig_iswin = updater._is_windows
    try:
        updater._is_windows = lambda: True
        _set_host("127.0.0.1"); assert updater.installer_supported() is True
        _set_host("0.0.0.0");   assert updater.installer_supported() is False, "server bind: no installer"
        updater._is_windows = lambda: False
        _set_host("127.0.0.1"); assert updater.installer_supported() is False, "non-Windows: no installer"
        res = updater.check({})
        assert res["installer_supported"] is False and res["update_available"] is False, res
        assert "redeploy" in (res.get("detail") or "")
        ok, detail = updater.launch_installer("/nonexistent/Setup.exe")
        assert ok is False and "redeploy" in detail, detail
        assert updater.auto_check_once({"auto_update_mode": "install"}) is None
    finally:
        updater._is_windows = _orig_iswin

    # --- cloudflare: server-managed tunnel + platform binary name -------------
    _set_host("0.0.0.0"); assert cloudflare.server_managed() is True
    for fn, args in ((cloudflare.start_quick, (8765,)), (cloudflare.start_login, ()),
                     (cloudflare.ensure_cloudflared, ())):
        try:
            fn(*args); raise AssertionError(f"{fn.__name__} should refuse on a server deployment")
        except RuntimeError as e:
            assert "managed by this server's deployment" in str(e), e
    _set_host("127.0.0.1"); assert cloudflare.server_managed() is False

    import unittest.mock as _mock
    fake_tools = Path(tempfile.mkdtemp()); (fake_tools / "cloudflared.exe").write_bytes(b"MZ")
    with _mock.patch.object(cloudflare, "_tools_dir", lambda: fake_tools), \
         _mock.patch.object(cloudflare.sys, "platform", "linux"):
        p = cloudflare.cloudflared_path()
        assert not p.endswith("cloudflared.exe"), f"linux must never pick the windows binary: {p}"
    with _mock.patch.object(cloudflare, "_tools_dir", lambda: fake_tools), \
         _mock.patch.object(cloudflare.sys, "platform", "win32"):
        assert cloudflare.cloudflared_path().endswith("cloudflared.exe")

    # --- form assist: desktop-only when remote/headless ------------------------
    _set_host("0.0.0.0"); assert formfill.remote_headless() is True
    started, detail = formfill.start_assist({"url": "https://example.com/apply", "title": "Job"}, {}, {})
    assert started is False and "desktop app" in detail, detail
    st = formfill.browser_status({})
    assert st["remote_headless"] is True and st["ready"] is False
    _set_host("127.0.0.1")

    # --- Gmail redirect URI: loopback http vs tunnel https ---------------------
    assert api._gmail_redirect_uri({"Host": "127.0.0.1:8765"}) == "http://127.0.0.1:8765/api/gmail/callback"
    assert api._gmail_redirect_uri({"Host": "jobs.example.com", "X-Forwarded-Proto": "https"}) == \
        "https://jobs.example.com/api/gmail/callback"
    assert api._gmail_redirect_uri({"Host": "jobs.example.com"}) == "https://jobs.example.com/api/gmail/callback", \
        "public hostname implies TLS termination (Tunnel/proxy)"
    assert api._cookie_suffix({"X-Forwarded-Proto": "https"}) == "; Secure"
    assert api._cookie_suffix({"Host": "127.0.0.1:8765"}) == ""

    # --- JOBPILOT_DATA_DIR override (fresh interpreter) -------------------------
    probe_dir = str(Path(tempfile.mkdtemp()) / "probe-data")
    env = dict(os.environ, JOBPILOT_DATA_DIR=probe_dir)
    code = "import sys; sys.path.insert(0, r'%s'); from jobpilot import db; print(db.DATA_DIR)" % str(Path(__file__).resolve().parent.parent)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("probe-data"), out.stdout

    # --- Cloud Hub GitHub controls (cloudsync) ----------------------------------
    from jobpilot import cloudsync, credstore
    assert cloudsync.validate_cron("*/30 * * * *") == "*/30 * * * *"
    for bad in ('"; rm -rf /', "every day", "*/5 * * *", "a b c d e"):
        try:
            cloudsync.validate_cron(bad); raise AssertionError(f"cron should reject: {bad!r}")
        except RuntimeError: pass
    db.set_settings({"github_repo": "bad slug!"})
    try:
        cloudsync.repo_slug(); raise AssertionError("slug should reject")
    except RuntimeError: pass
    db.set_settings({"github_repo": "chelotianempire/jobpilot-ai", "github_token": "test-token-value"})
    assert credstore.needs_encryption("github_token", "test-token-value")
    _enc = credstore.encrypt_value(tmp, "github_token", "test-token-value")
    assert _enc.startswith("enc:v1:") and credstore.decrypt_value(tmp, "github_token", _enc) == "test-token-value"
    assert db.get_settings().get("github_token") == "test-token-value"  # decrypts on read
    from jobpilot.agent import AGENT as _AG
    _AG.scanning = True
    try:
        cloudsync.sync_down(); raise AssertionError("sync-down must refuse while scanning")
    except RuntimeError as e:
        assert "scan is running" in str(e), e
    finally:
        _AG.scanning = False
    _orig_gh = cloudsync._gh_request
    cloudsync._gh_request = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline"))
    try:
        st = cloudsync.cloud_run_status()
        assert st["schedule_state"] == "unknown" and st["last_runs"] == [] and st["bundle"] is None and st["cron"] == "", st
    finally:
        cloudsync._gh_request = _orig_gh

    # --- clouddata pack/unpack round-trip (shared bundle logic) -----------------
    from jobpilot import clouddata
    import sqlite3 as _sq
    _src = Path(tempfile.mkdtemp()) / "data"; _src.mkdir(parents=True)
    (_src / "note.txt").write_text("hello cloud", encoding="utf-8")
    _c = _sq.connect(str(_src / "jobpilot.db")); _c.execute("CREATE TABLE t(x)"); _c.commit(); _c.close()
    (_src / "jobpilot.db.bak-payments-skills").write_bytes(b"x" * 512)  # local backup: must NOT sync
    assert "-journal" in clouddata.EXCLUDE_SUFFIXES  # sqlite journals excluded by suffix (a live one breaks RO snapshots)
    _key = clouddata.ensure_local_key(str(_src))[0]
    _enc = Path(tempfile.mktemp(suffix=".enc"))
    _meta = clouddata.pack(str(_src), str(_enc), _key)
    assert _meta["files"] >= 2 and _enc.is_file(), _meta
    _dst = Path(tempfile.mkdtemp()) / "data"
    _info = clouddata.unpack(str(_enc), str(_dst), _key)
    assert (_dst / "note.txt").read_text(encoding="utf-8") == "hello cloud" and (_dst / "jobpilot.db").is_file(), _info
    assert not (_dst / "cloud-data.key").exists(), "key must never travel inside the bundle"
    assert not (_dst / "jobpilot.db.bak-payments-skills").exists(), "DB backups must not bloat the cloud bundle (hub 503)"
    # sync_up must refuse to push with a freshly-created key over an existing
    # cloud bundle (key mismatch -> cloud InvalidToken restore failures).
    from jobpilot import cloudsync as _cloudsync_t
    _o_ensure, _o_meta, _o_pack = clouddata.ensure_local_key, _cloudsync_t.bundle_meta, clouddata.pack
    _pack_calls = []
    try:
        clouddata.ensure_local_key = lambda d: (b"test-key-32-bytes-long-enough!", True)
        _cloudsync_t.bundle_meta = lambda: {"updated_at": "2026-12-28T00:00:00+00:00", "files": 10}
        clouddata.pack = lambda *a, **k: _pack_calls.append(a) or {}
        try:
            _cloudsync_t.sync_up()
            raise AssertionError("sync_up should refuse a new-key push over an existing bundle")
        except RuntimeError as _e:
            assert "NEW cloud-data key" in str(_e), _e
        assert _pack_calls == [], _pack_calls
    finally:
        clouddata.ensure_local_key, _cloudsync_t.bundle_meta, clouddata.pack = _o_ensure, _o_meta, _o_pack
    # A failed swap (e.g. locked file on Windows) restores the previous data
    # folder intact and cleans up the staging copy.
    _dst2 = Path(tempfile.mkdtemp()) / "data"; _dst2.mkdir()
    (_dst2 / "keep.txt").write_text("old-local", encoding="utf-8")
    _orig_replace = clouddata.os.replace; _rep = {"n": 0}
    def _fail_second(src, dst):
        _rep["n"] += 1
        if _rep["n"] == 2: raise PermissionError("locked file")
        return _orig_replace(src, dst)
    try:
        clouddata.os.replace = _fail_second
        try:
            clouddata.unpack(str(_enc), str(_dst2), _key); raise AssertionError("expected swap failure")
        except RuntimeError as _e:
            assert "previous data left intact" in str(_e), _e
    finally:
        clouddata.os.replace = _orig_replace
    assert (_dst2 / "keep.txt").read_text(encoding="utf-8") == "old-local"
    assert not list(_dst2.parent.glob("data.unpack-*")), "staging folder cleaned up"
    # Fetching is split from unpacking so network work can happen before the
    # DB lock; a fetched repo bundle still restores through the same path.
    import json as _json
    class _GR:
        def __init__(self, rc=0, out=""):
            self.returncode, self.stdout, self.stderr = rc, out, ""
    _orig_cd_run = clouddata._run
    def _fake_git(cmd, binary=False, **kw):
        if cmd[:2] == ["git", "fetch"]: return _GR(0)
        if cmd[:2] == ["git", "show"]:
            if cmd[2] == "FETCH_HEAD:data.enc": return _GR(0, _enc.read_bytes())
            if cmd[2] == "FETCH_HEAD:meta.json": return _GR(0, _json.dumps(_meta))
        return _GR(1)
    try:
        clouddata._run = _fake_git
        _fs, _fm, _fenc, _fclean = clouddata.fetch_bundle(repo_cwd=".")
        assert _fs == "restored" and _fm.get("files") == _meta["files"], (_fs, _fm)
        assert _fenc.read_bytes() == _enc.read_bytes(), _fenc
        clouddata.discard_fetched(_fclean)
        assert not Path(_fclean).exists(), "fetch temp cleaned up"
    finally:
        clouddata._run = _orig_cd_run
    # A failed pull restore must not delete state or trip over a locked log.
    _rbr = Path(tempfile.mkdtemp()); _rbl = _rbr / "data"; _rbb = _rbr / "backup"
    _rbl.mkdir(); _rbb.mkdir()
    (_rbb / "jobpilot.db").write_bytes(b"old-db")
    (_rbb / "keep.txt").write_text("old", encoding="utf-8")
    (_rbb / "cloudflared-named.log").write_text("old-log", encoding="utf-8")
    (_rbl / "jobpilot.db").write_bytes(b"new-db")
    (_rbl / "extra.txt").write_text("new-extra", encoding="utf-8")
    (_rbl / "cloudflared-named.log").write_text("live-locked", encoding="utf-8")
    _orig_copy2 = cloudsync.shutil.copy2
    def _copy_locked(src, dst):
        if Path(dst).name == "cloudflared-named.log": raise PermissionError("locked log")
        return _orig_copy2(src, dst)
    _state_raw = b'{"last_cloud_updated_at":"2026-12-18T11:00:40+00:00","dirty":false}'
    try:
        cloudsync.shutil.copy2 = _copy_locked
        assert cloudsync._restore_backup_resilient(_rbl, _rbb, state_raw=_state_raw) is True
    finally:
        cloudsync.shutil.copy2 = _orig_copy2
    assert (_rbl / "jobpilot.db").read_bytes() == b"old-db"
    assert (_rbl / "keep.txt").read_text(encoding="utf-8") == "old"
    assert not (_rbl / "extra.txt").exists(), "extras from failed pull removed"
    assert (_rbl / "cloudflared-named.log").read_text(encoding="utf-8") == "live-locked"
    assert (_rbl / "cloud-sync-state.json").read_bytes() == _state_raw, "sync marker survives failed pull"
    # Runtime tunnel logs live next to data/, never inside it (so a running
    # cloudflared child cannot lock the folder during cloud-sync swaps).
    _lp = cloudflare._log_path("cloudflared-named.log")
    assert _lp.parent == db.DATA_DIR.parent / "logs" and db.DATA_DIR not in _lp.parents, _lp
    _qp = cloudflare._log_path("cloudflared-quick.log")
    _qp.parent.mkdir(parents=True, exist_ok=True)
    _qp.write_text("https://fresh-example.trycloudflare.com", encoding="utf-8")
    assert cloudflare._parse_quick_url() == "https://fresh-example.trycloudflare.com"
    _qp.unlink(missing_ok=True)
    _lqp = cloudflare._legacy_log_path("cloudflared-quick.log")
    _lqp.write_text("https://legacy-example.trycloudflare.com", encoding="utf-8")
    try:
        assert cloudflare._parse_quick_url() == "https://legacy-example.trycloudflare.com"
    finally:
        _lqp.unlink(missing_ok=True)
    # Background git helpers always have a finite timeout + no interactive prompt
    _orig_sub_run = clouddata.subprocess.run
    _seen_run = {}
    class _FakeRunDone:
        returncode = 0; stdout = ""; stderr = ""
    def _fake_sub_run(cmd, **kw):
        _seen_run.update(kw); return _FakeRunDone()
    try:
        clouddata.subprocess.run = _fake_sub_run
        clouddata._run(["git", "status"])
    finally:
        clouddata.subprocess.run = _orig_sub_run
    assert _seen_run.get("timeout", 0) > 0, _seen_run
    assert _seen_run.get("env", {}).get("GIT_TERMINAL_PROMPT") == "0", _seen_run

    # --- mutual exclusion: local ⇄ cloud (no duplicate sends) ---------------------
    # Exercise the real guard logic with JOBPILOT_NO_CLOUD_GUARD left unset;
    # only GitHub is faked. test_core opts out globally in the same pytest run.
    _set_host("127.0.0.1")
    _orig_guard_enabled = cloudsync.guard_enabled
    cloudsync.guard_enabled = lambda: True
    _orig_gh2 = cloudsync._gh_request
    _gh_state = {"schedule": "active", "runs": []}
    _calls = {"n": 0, "schedule_methods": []}
    def _fake_gh(method, path, body=None, timeout=60):
        _calls["n"] += 1
        if path.endswith("/runs?per_page=10"):
            return {"workflow_runs": list(_gh_state["runs"])}
        if path.endswith("/runs?per_page=1"):
            return {"workflow_runs": list(_gh_state["runs"][:1])}
        if path.endswith("/disable"):
            _calls["schedule_methods"].append((method, "disable"))
            _gh_state["schedule"] = "disabled"; return {}
        if path.endswith("/enable"):
            _calls["schedule_methods"].append((method, "enable"))
            _gh_state["schedule"] = "active"; return {}
        if path.endswith("/dispatches"):
            return {}
        if "/actions/workflows/" in path and method == "GET" and path.endswith(".yml"):
            return {"state": _gh_state["schedule"]}
        return {}
    cloudsync._gh_request = _fake_gh
    cloudsync._sched_cache.update(at=0.0, state="unknown")
    _AG_scan_async_orig = _AG.scan_async
    try:
        assert cloudsync.schedule_state_cached() == "active"
        assert cloudsync.schedule_state_cached() == "active"
        assert _calls["n"] == 1, f"cached state should not re-call GitHub each scan loop: {_calls}"
        cloudsync.note_schedule_state("disabled")
        assert cloudsync.schedule_state_cached() == "disabled" and _calls["n"] == 1
        # dashboard surfaces the (cached) cloud state for the top-bar pill
        import jobpilot.api as _api
        assert _api.dashboard().get("cloud_schedule_state") == "disabled"

        # fresh read: a queued/in-progress run blocks local scans even when
        # the schedule itself is disabled (run already queued on GitHub)
        _gh_state["schedule"] = "disabled"
        _gh_state["runs"] = [{"run_number": 7, "status": "in_progress", "conclusion": None, "html_url": "x"}]
        _wf = cloudsync.workflow_run_state()
        assert _wf["running"] and _wf["active"] and "run #7" in _wf.get("reason", ""), _wf
        cloudsync._wf_state_cache.update(at=0.0, state=None)
        assert "run #7" in cloudsync.local_scan_block_reason()
        # scan_once refuses while cloud is active (fresh read, not stale cache)
        _before = db.row("SELECT COUNT(*) c FROM agent_runs")["c"]
        _res = _AG.scan_once("test-guard")
        assert _res.get("ok") is False and _res.get("blocked_by_cloud") is True, _res
        assert db.row("SELECT COUNT(*) c FROM agent_runs")["c"] == _before
        # active schedule with no running run also blocks
        _gh_state["runs"] = []
        _gh_state["schedule"] = "active"
        assert cloudsync.local_scan_block_reason()

        # starting the local agent refuses while a cloud run is queued/running
        _gh_state["runs"] = [{"run_number": 8, "status": "queued", "conclusion": None, "html_url": "x"}]
        cloudsync._wf_state_cache.update(at=0.0, state=None)
        try:
            _AG.set_enabled(True); raise AssertionError("must refuse while a cloud run is queued")
        except RuntimeError as e:
            assert "run #8" in str(e), e
        assert not _AG.enabled()
        # ...but pauses an idle active schedule, verifies it off, then starts
        _gh_state["runs"] = []
        _gh_state["schedule"] = "active"
        cloudsync._wf_state_cache.update(at=0.0, state=None)
        _AG.scan_async = lambda why="manual": None
        try:
            _AG.set_enabled(True)
            assert _gh_state["schedule"] == "disabled", _gh_state
            assert _AG.enabled()
            assert ("PUT", "disable") in _calls["schedule_methods"], _calls["schedule_methods"]
        finally:
            _AG.scan_async = _AG_scan_async_orig

        # opposite direction: cloud dispatch/start refuses while a local scan
        # is in flight, and pauses the local agent before dispatching otherwise
        _AG.set_enabled(False)
        _AG.scanning = True
        try:
            cloudsync.dispatch_run(); raise AssertionError("dispatch must refuse while local scan runs")
        except RuntimeError as e:
            assert "local scan is currently running" in str(e), e
        finally:
            _AG.scanning = False
        cloudsync._wf_state_cache.update(at=0.0, state=None)
        _AG.scan_async = lambda why="manual": None
        try:
            _AG.set_enabled(True)  # schedule is disabled, no runs -> allowed
            assert _AG.enabled()
            _r = cloudsync.dispatch_run()
            assert _r.get("dispatched") and _r.get("local_paused") is True, _r
            assert not _AG.enabled(), "cloud dispatch must pause the local agent"
            _r2 = cloudsync.set_schedule_enabled(True)
            assert _r2.get("enabled") is True and _gh_state["schedule"] == "active", _r2
            assert ("PUT", "enable") in _calls["schedule_methods"], _calls["schedule_methods"]
        finally:
            _AG.scan_async = _AG_scan_async_orig
            _AG.set_enabled(False)
            cloudsync._sched_cache.update(at=0.0, state="unknown")

        # --- per-profile cloud guards: main's cloud schedule only excludes MAIN
        # locally; another profile runs locally regardless (and never pauses
        # the schedule, publishes the lease, or syncs the bundle).
        _other = db.create_profile("Other Person", {"full_name": "Other Person"})
        db.switch_profile(_other["id"])
        _gh_state["schedule"] = "active"
        _gh_state["runs"] = [{"run_number": 9, "status": "queued", "conclusion": None, "html_url": "x"}]
        cloudsync._wf_state_cache.update(at=0.0, state=None)
        assert cloudsync.local_scan_block_reason() == "", "other profile must not be blocked by main's cloud run"
        assert cloudsync.cloud_startup_applies() is False, "startup cloud auto-pause must not apply to another profile"
        _AG.scan_async = lambda why="manual": None
        try:
            _AG.set_enabled(True)
            assert _AG.enabled()
            assert _gh_state["schedule"] == "active", "local start by another profile must not pause main's schedule"
            assert cloudsync.publish_local_executor_state(True, True, force=True) is False
            assert cloudsync.sync_up().get("ok") is False
            assert cloudsync.sync_down().get("ok") is False
            assert cloudsync.auto_sync_tick({}).get("action") == "non-main-profile"
            try:
                cloudsync.prepare_for_cloud(); raise AssertionError("cloud dispatch must be main-only")
            except RuntimeError as e:
                assert "main profile" in str(e), e
        finally:
            _AG.scan_async = _AG_scan_async_orig
            _AG.set_enabled(False)
        db.switch_profile("main")
        cloudsync._wf_state_cache.update(at=0.0, state=None)
        assert cloudsync.local_scan_block_reason(), "main is still excluded while its cloud run is queued"
        assert cloudsync.cloud_startup_applies() is True
        db.delete_profile(_other["id"])
        _gh_state["runs"] = []; _gh_state["schedule"] = "disabled"
        cloudsync._sched_cache.update(at=0.0, state="unknown")

        # --- automatic cloud sync: dirty marking, debounce, push, conflict ---
        import time as _time
        assert cloudsync.auto_sync_enabled({}) is True
        assert cloudsync.auto_sync_enabled({"auto_cloud_sync": "false"}) is False
        _sync_calls = []
        _orig_meta, _orig_wfrun = cloudsync.remote_bundle_meta, cloudsync._workflow_running
        _orig_sched_cached = cloudsync.schedule_state_cached
        _orig_up, _orig_down = cloudsync.sync_up, cloudsync.sync_down
        _remote = {"updated_at": "2026-06-01T10:00:00+00:00"}
        _AG.scanning = False
        def _fake_up(source="manual"):
            _sync_calls.append("up")
            _st = cloudsync.load_sync_state()
            _st.update({"dirty": False, "conflict": False, "last_cloud_updated_at": _remote["updated_at"]})
            cloudsync._save_sync_state(_st)
            return {"files": 3}
        def _fake_down(source="manual"):
            _sync_calls.append("down")
            _st = cloudsync.load_sync_state()
            _st.update({"dirty": False, "conflict": False, "last_cloud_updated_at": _remote["updated_at"]})
            cloudsync._save_sync_state(_st)
            return {"jobs": 1, "applications": 2, "backup": "b"}
        try:
            cloudsync.remote_bundle_meta = lambda timeout=15: dict(_remote)
            cloudsync._workflow_running = lambda: False
            cloudsync.sync_up, cloudsync.sync_down = _fake_up, _fake_down
            cloudsync.note_schedule_state("active")
            # clean local + newer cloud bundle -> automatic pull
            cloudsync._save_sync_state({"last_cloud_updated_at": "2026-06-01T09:00:00+00:00",
                                        "dirty": False, "conflict": False})
            _tick = cloudsync.auto_sync_tick({})
            assert _tick.get("action") == "pulled" and _sync_calls == ["down"], (_tick, _sync_calls)
            # local edit -> debounced push once settled
            cloudsync.mark_local_dirty("PUT /api/profile")
            assert cloudsync.load_sync_state().get("dirty") is True
            assert cloudsync.auto_sync_tick({}).get("action") == "deferred"
            _st = cloudsync.load_sync_state(); _st["dirty_since"] = "2020-01-01T00:00:00+00:00"
            cloudsync._save_sync_state(_st)
            _tick2 = cloudsync.auto_sync_tick({})
            assert _tick2.get("action") == "pushed" and _sync_calls[-1] == "up", (_tick2, _sync_calls)
            # conflict: dirty local + cloud moved since baseline -> pause, no push
            cloudsync._save_sync_state({"last_cloud_updated_at": "2026-06-01T09:00:00+00:00",
                                        "dirty": True, "conflict": False,
                                        "dirty_since": "2020-01-01T00:00:00+00:00"})
            _tick3 = cloudsync.auto_sync_tick({})
            assert _tick3.get("action") == "conflict", _tick3
            assert cloudsync.load_sync_state().get("conflict") is True
            assert _sync_calls == ["down", "up"], _sync_calls
            assert cloudsync.auto_sync_tick({}).get("action") == "conflict"
            # marking notifications read is local UI state, never a data edit
            cloudsync._save_sync_state({"last_cloud_updated_at": _remote["updated_at"],
                                        "dirty": False, "conflict": False})
            cloudsync.mark_local_dirty("POST /api/activity/read")
            assert cloudsync.load_sync_state().get("dirty") is not True
            # an old false conflict from that benign marker self-heals and pulls
            cloudsync._save_sync_state({"last_cloud_updated_at": "2026-05-01T00:00:00+00:00",
                                        "dirty": True, "conflict": True,
                                        "dirty_reason": "POST /api/activity/read",
                                        "dirty_since": "2026-05-01T00:01:00+00:00",
                                        "last_action": "conflict", "last_error": "stale"})
            _tick4 = cloudsync.auto_sync_tick({})
            assert _tick4.get("action") == "pulled" and _sync_calls[-1] == "down", (_tick4, _sync_calls)
            _st4 = cloudsync.load_sync_state()
            assert not _st4.get("dirty") and not _st4.get("conflict"), _st4
            # schedule state unknown (no GitHub API auth) must NOT starve
            # auto-sync: marker logic alone keeps it safe -> still pulls
            cloudsync.schedule_state_cached = lambda ttl=300: "unknown"
            cloudsync._save_sync_state({"last_cloud_updated_at": "2026-06-01T09:00:00+00:00",
                                        "dirty": False, "conflict": False})
            _tick5 = cloudsync.auto_sync_tick({})
            assert _tick5.get("action") == "pulled", (_tick5, _sync_calls)
            # background row-count growth since last sync counts as a local
            # edit and pushes without any UI dirty marker
            db.upsert_job({"title": "SyncProbe Accountant", "company": "SyncProbeCo",
                           "url": "https://probe.example/sync-probe",
                           "description": "background write probe"})
            _lc = cloudsync._local_counts()
            assert _lc.get("jobs", 0) >= 1, _lc
            cloudsync._save_sync_state({"last_cloud_updated_at": _remote["updated_at"],
                                        "dirty": False, "conflict": False,
                                        "last_counts": {"jobs": max(0, _lc.get("jobs", 0) - 1),
                                                      "applications": _lc.get("applications", 0),
                                                      "messages": _lc.get("messages", 0)}})
            _before_calls = list(_sync_calls)
            _tick6 = cloudsync.auto_sync_tick({})
            assert _tick6.get("action") == "pushed" and _sync_calls == _before_calls + ["up"], (_tick6, _sync_calls)
            # disabled setting is a no-op
            assert cloudsync.auto_sync_tick({"auto_cloud_sync": "false"}) == {"action": "disabled"}
        finally:
            cloudsync.remote_bundle_meta, cloudsync._workflow_running = _orig_meta, _orig_wfrun
            cloudsync.schedule_state_cached = _orig_sched_cached
            cloudsync.sync_up, cloudsync.sync_down = _orig_up, _orig_down
            cloudsync._save_sync_state({})

        # local lease publishing (read back by the cloud workflow guard)
        assert cloudsync.publish_local_executor_state(False, False, force=True) is True
        _ls = cloudsync.local_executor_state()
        assert _ls["active"] is False and _ls["branch"] == "jobpilot-state", _ls
        assert cloudsync.publish_local_executor_state(True, False, force=True) is True
        assert cloudsync.local_executor_state()["active"] is True
        cloudsync.publish_local_executor_state(False, False, force=True)
        # the workflow checks that lease before running
        _wf_txt = (Path(__file__).resolve().parent.parent / ".github" / "workflows" / "jobpilot-agent.yml").read_text(encoding="utf-8")
        assert "jobpilot-state" in _wf_txt and "needs: guard" in _wf_txt and "run_cloud" in _wf_txt

        # Restore env-driven guard for the opt-out assertions below.
        cloudsync.guard_enabled = _orig_guard_enabled
        # cloud-mode headless scans are refused on a local desktop (they
        # bypass the local lease), allowed on the Actions runner / override
        _save_env = {k: os.environ.get(k) for k in ("JOBPILOT_CLOUD", "JOBPILOT_NO_CLOUD_GUARD",
                                                     "GITHUB_ACTIONS", "JOBPILOT_ALLOW_LOCAL_CLOUD")}
        try:
            os.environ["JOBPILOT_CLOUD"] = "1"
            os.environ.pop("JOBPILOT_NO_CLOUD_GUARD", None)
            os.environ.pop("GITHUB_ACTIONS", None)
            os.environ.pop("JOBPILOT_ALLOW_LOCAL_CLOUD", None)
            _reason = cloudsync.cloud_mode_local_block_reason()
            assert "disabled on this desktop" in _reason, _reason
            _before = db.row("SELECT COUNT(*) c FROM agent_runs")["c"]
            _res = _AG.scan_once("test-local-cloud-guard")
            assert _res.get("ok") is False and _res.get("blocked_by_local_cloud_guard") is True, _res
            assert db.row("SELECT COUNT(*) c FROM agent_runs")["c"] == _before
            os.environ["GITHUB_ACTIONS"] = "true"
            assert cloudsync.cloud_mode_local_block_reason() == ""
            os.environ.pop("GITHUB_ACTIONS", None)
            os.environ["JOBPILOT_NO_CLOUD_GUARD"] = "1"
            assert cloudsync.cloud_mode_local_block_reason() == ""
        finally:
            for k, v in _save_env.items():
                if v is None: os.environ.pop(k, None)
                else: os.environ[k] = v
    finally:
        cloudsync._gh_request = _orig_gh2
        cloudsync.guard_enabled = _orig_guard_enabled
        cloudsync._sched_cache.update(at=0.0, state="unknown")
        _AG.scan_async = _AG_scan_async_orig

    # --- cloud review band (55-69) sends at threshold 55; locally only drafts ----
    from jobpilot import agent as agent_mod
    db.update_profile({"full_name": "Test User", "email": "t@example.com", "skills": "Excel, QuickBooks, Accounting",
                       "target_titles": "Accountant", "home_country": "Kenya", "apply_scope": "all"})
    db.set_settings({"match_threshold": "55", "automation_mode": "hybrid"})
    _jid, _ = db.upsert_job({"title": "Accountant", "company": "Acme", "description": "accountant role excel",
                             "url": "https://example.com/review-job", "apply_email": "hr@acme.com", "source": "test"})
    _calls = []
    _orig_score, _orig_prep, _orig_gate = agent_mod.score_job, agent_mod.prepare_application, agent_mod._cloud_requirements_met
    agent_mod.score_job = lambda profile, job: {"score": 60, "band": "Review", "recommendation": "review",
                                                "explanation": [], "missing": []}
    agent_mod.prepare_application = lambda job_id, profile, auto_approve=False: (
        _calls.append(bool(auto_approve)), {"id": "app-test", "method": "email", "status": "Prepared"})[1]
    agent_mod._cloud_requirements_met = lambda job, res, profile: (True, [])
    _AG.enqueue_send = lambda app_id: None
    _orig_cloud_env = os.environ.get("JOBPILOT_CLOUD")
    try:
        os.environ["JOBPILOT_CLOUD"] = "1"
        _res = _AG._score_and_maybe_apply(_jid, db.get_profile(), db.get_settings())
        assert _calls == [True] and ( _res or {}).get("_app"), (_calls, _res)
        _calls.clear()
        os.environ.pop("JOBPILOT_CLOUD", None)
        _res = _AG._score_and_maybe_apply(_jid, db.get_profile(), db.get_settings())
        assert _calls == [False], f"local review band must stay a draft: {_calls}"
    finally:
        agent_mod.score_job, agent_mod.prepare_application, agent_mod._cloud_requirements_met = _orig_score, _orig_prep, _orig_gate
        del _AG.__dict__["enqueue_send"]
        if _orig_cloud_env is None: os.environ.pop("JOBPILOT_CLOUD", None)
        else: os.environ["JOBPILOT_CLOUD"] = _orig_cloud_env

    # --- background helpers never flash a console window (Windows) -------------
    import sys as _sys
    from jobpilot import clouddata, cloudsync
    _nowin = 0x08000000
    if _sys.platform == "win32":
        assert clouddata._NO_WINDOW == _nowin and cloudsync._NO_WINDOW == _nowin and updater._NO_WINDOW == _nowin

    class _CP:
        def __init__(self, rc=0, out="", err=""):
            self.returncode, self.stdout, self.stderr = rc, out, err
    class _FakeSP:
        def __init__(self, cp=None, popen_obj=None):
            self.run_calls, self.popen_calls = [], []
            self._cp = cp or _CP()
            self._popen_obj = popen_obj if popen_obj is not None else object()
        def run(self, *a, **k):
            self.run_calls.append((a, k)); return self._cp
        def Popen(self, *a, **k):
            self.popen_calls.append((a, k)); return self._popen_obj

    _fsp = _FakeSP(_CP(out="{}"))
    with _mock.patch.object(clouddata, "subprocess", _fsp):
        _r = clouddata._run(["git", "status"], cwd=".")
        assert _r.stdout == "{}" and _fsp.run_calls[-1][1].get("creationflags") == clouddata._NO_WINDOW
        assert _fsp.run_calls[-1][1].get("text") is True
        clouddata._run(["git", "status"], binary=True)
        assert "text" not in _fsp.run_calls[-1][1] and _fsp.run_calls[-1][1].get("creationflags") == clouddata._NO_WINDOW

    _tok_orig = db.get_settings().get("github_token") or ""
    try:
        db.set_settings({"github_token": ""})
        _fsp = _FakeSP(_CP(out="{}"))
        with _mock.patch.object(cloudsync, "subprocess", _fsp), \
             _mock.patch.object(cloudsync.shutil, "which", lambda name: "C:\\fake\\gh.exe"):
            assert cloudsync._gh_request("GET", "/user") == {}
            assert _fsp.run_calls[-1][1].get("creationflags") == cloudsync._NO_WINDOW
            assert cloudsync._gh_request("POST", "/x", {"a": 1}) == {}
            assert _fsp.run_calls[-1][1].get("input") == '{"a": 1}'
            assert _fsp.run_calls[-1][1].get("creationflags") == cloudsync._NO_WINDOW
            _fsp2 = _FakeSP(_CP(out="tok123\n"))
            with _mock.patch.object(cloudsync, "subprocess", _fsp2):
                _url = cloudsync._remote_url()
            assert "x-access-token:tok123@" in _url
            assert _fsp2.run_calls[-1][1].get("creationflags") == cloudsync._NO_WINDOW
    finally:
        db.set_settings({"github_token": _tok_orig})

    _fsp = _FakeSP(_CP(out="abc\n"))
    with _mock.patch.object(updater, "subprocess", _fsp):
        _rc, _out, _err = updater._git(["status"], Path(tempfile.mkdtemp()))
    assert (_rc, _out) == (0, "abc") and _fsp.run_calls[-1][1].get("creationflags") == updater._NO_WINDOW
    _srcroot = Path(tempfile.mkdtemp()); (_srcroot / "main.py").write_text("print('ok')", encoding="utf-8")
    _fsp = _FakeSP()
    with _mock.patch.object(updater, "subprocess", _fsp), _mock.patch.object(updater, "_is_windows", lambda: True):
        assert updater.spawn_source_restart(_srcroot) is True
    _call_args, _call_kw = _fsp.popen_calls[-1]
    assert _call_kw.get("creationflags") == _nowin and _call_kw.get("close_fds") is True, _call_kw
    assert _call_args[0] == [_sys.executable, str(_srcroot / "main.py")], _call_args
    _exe = Path(tempfile.mkdtemp()) / "JobPilotAI-v9.9.9-Setup.exe"; _exe.write_bytes(b"MZ")
    _fsp = _FakeSP()
    with _mock.patch.object(updater, "subprocess", _fsp), _mock.patch.object(updater, "installer_supported", lambda: True):
        _ok, _detail = updater.launch_installer(str(_exe), silent=True)
    assert _ok and "/VERYSILENT" in _fsp.popen_calls[-1][0][0]
    assert _fsp.popen_calls[-1][1].get("creationflags") == updater._NO_WINDOW

    # --- auto-sync background thread + api.serve startup/shutdown wiring -------
    cloudsync.stop_auto_sync()
    _t1 = cloudsync.start_auto_sync()
    assert _t1 is not None and _t1.daemon and _t1.is_alive() and _t1.name == "jobpilot-auto-cloud-sync"
    assert cloudsync.start_auto_sync() is _t1
    cloudsync.stop_auto_sync()
    _t1.join(timeout=3)
    assert not _t1.is_alive()

    class _FakeSrv:
        daemon_threads = False
        def __init__(self): self.shutdown_called = 0
        def shutdown(self): self.shutdown_called += 1
    _srv = _FakeSrv()
    _serve_calls, _serve_captured = [], {}
    with _mock.patch.object(api.db, "connect", lambda: None), \
         _mock.patch.object(api.updater, "note_version_change", lambda: None), \
         _mock.patch.object(api.account_mod, "server_exposed", lambda: True), \
         _mock.patch.object(api.cloudsync_mod, "start_auto_sync", lambda: _serve_calls.append("start-sync")), \
         _mock.patch.object(api.cloudsync_mod, "stop_auto_sync", lambda: _serve_calls.append("stop-sync")), \
         _mock.patch.object(api.cloudsync_mod, "stop_local_lock_heartbeat", lambda **k: _serve_calls.append("stop-lease")), \
         _mock.patch.object(api.AGENT, "start_thread", lambda: _serve_calls.append("agent-start")), \
         _mock.patch.object(api.AGENT, "request_stop", lambda: _serve_calls.append("agent-stop")), \
         _mock.patch.object(api.cf_mod, "ensure_persisted", lambda port: None), \
         _mock.patch.object(api, "ThreadingHTTPServer", lambda addr, handler: _srv), \
         _mock.patch.object(api.updater, "start_auto_checks", lambda fn=None: _serve_captured.update(shutdown_fn=fn)):
        _ret = api.serve(host="127.0.0.1", port=0)
        assert _ret is _srv and "start-sync" in _serve_calls and "agent-start" in _serve_calls, _serve_calls
        assert _serve_captured.get("shutdown_fn") is not None
        _serve_captured["shutdown_fn"]()
    assert "stop-sync" in _serve_calls and "stop-lease" in _serve_calls and "agent-stop" in _serve_calls
    assert _srv.shutdown_called == 1, _serve_calls

    print("ALL REMOTE TESTS PASSED")
finally:
    _set_host(_orig_host)
