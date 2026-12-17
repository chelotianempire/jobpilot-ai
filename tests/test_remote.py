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
    _key = clouddata.ensure_local_key(str(_src))[0]
    _enc = Path(tempfile.mktemp(suffix=".enc"))
    _meta = clouddata.pack(str(_src), str(_enc), _key)
    assert _meta["files"] >= 2 and _enc.is_file(), _meta
    _dst = Path(tempfile.mkdtemp()) / "data"
    _info = clouddata.unpack(str(_enc), str(_dst), _key)
    assert (_dst / "note.txt").read_text(encoding="utf-8") == "hello cloud" and (_dst / "jobpilot.db").is_file(), _info
    assert not (_dst / "cloud-data.key").exists(), "key must never travel inside the bundle"

    # --- mutual exclusion: local ⇄ cloud (no duplicate sends) ---------------------
    _set_host("127.0.0.1")
    _orig_gh2 = cloudsync._gh_request
    _calls = {"n": 0}
    def _fake_gh(method, path, body=None, timeout=60):
        _calls["n"] += 1
        return {"state": "active"}
    cloudsync._gh_request = _fake_gh
    cloudsync._sched_cache.update(at=0.0, state="unknown")
    try:
        assert cloudsync.schedule_state_cached() == "active"
        assert cloudsync.schedule_state_cached() == "active"
        assert _calls["n"] == 1, f"cached state should not re-call GitHub each scan loop: {_calls}"
        cloudsync.note_schedule_state("disabled")
        assert cloudsync.schedule_state_cached() == "disabled" and _calls["n"] == 1
        # dashboard surfaces the (cached) cloud state for the top-bar pill
        import jobpilot.api as _api
        assert _api.dashboard().get("cloud_schedule_state") == "disabled"
        # scan_once refuses while cloud is active (and creates no run row)
        _orig_cached = cloudsync.schedule_state_cached
        cloudsync.schedule_state_cached = lambda ttl=300: "active"
        try:
            _before = db.row("SELECT COUNT(*) c FROM agent_runs")["c"]
            _res = _AG.scan_once("test-guard")
            assert _res.get("ok") is False and _res.get("blocked_by_cloud") is True, _res
            assert db.row("SELECT COUNT(*) c FROM agent_runs")["c"] == _before
        finally:
            cloudsync.schedule_state_cached = _orig_cached
        # starting the local agent pauses the GitHub schedule
        _paused = []
        _orig_pause = cloudsync.set_schedule_enabled
        cloudsync.set_schedule_enabled = lambda enabled: _paused.append(bool(enabled)) or {"enabled": bool(enabled)}
        _AG.scan_async = lambda why="manual": None
        try:
            _AG.set_enabled(True)
            assert _paused == [False], _paused
        finally:
            cloudsync.set_schedule_enabled = _orig_pause
            del _AG.__dict__["scan_async"]
            _AG.set_enabled(False)
    finally:
        cloudsync._gh_request = _orig_gh2
        cloudsync._sched_cache.update(at=0.0, state="unknown")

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

    print("ALL REMOTE TESTS PASSED")
finally:
    _set_host(_orig_host)
