"""Linked machines (admin inspection/actions) + multi-profile checks.
Run: python tests/test_linked_profiles.py
Covers: person profiles under one login (create/switch/delete, per-profile
CV/documents, snapshot restore), the one-profile-run-at-a-time guard, the
admin inspector token (hash-only storage, gate access, redacted summary),
and the linked-account registry (encrypted tokens, fetch cache, actions)."""
import json, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ["JOBPILOT_NO_CLOUD_GUARD"] = "1"  # deterministic: this machine's real GitHub state must not govern tests
from jobpilot import db
tmp = Path(tempfile.mkdtemp())
db.DATA_DIR = tmp; db.DB_PATH = tmp / "t.db"; db.VAULT_DIR = tmp / "vault"; db.GENERATED_DIR = tmp / "gen"
db._conn = None
db.connect()

from jobpilot import account, linked
import jobpilot.api as api
from jobpilot.agent import AGENT

_orig_host = os.environ.pop("JOBPILOT_HOST", None)

def add_doc(name, cat, text, ref):
    did = db.new_id()
    db.execute("""INSERT INTO documents(id,filename,category,mime,size,storage_path,extracted_text,
      extraction_status,created_at,profile_ref) VALUES(?,?,?,?,?,?,?,?,?,?)""",
      (did, name, cat, "text/plain", len(text), "", text, "extracted", db.now_iso(), ref))
    return did

try:
    # --- main profile seeded from the singleton, active by default ----------
    profs = db.list_profiles()
    assert [p["id"] for p in profs] == ["main"] and profs[0]["active"] is True, profs
    assert profs[0]["documents"] == 0
    db.update_profile({"full_name": "Main Person", "email": "main@example.com",
                       "skills": "Excel, Accounting", "target_titles": "Accountant"})
    d_main = add_doc("main-cv.txt", "CV / Resume", "Main Person accountant CV unique-main-text", "main")
    assert "unique-main-text" in db.get_cv_text()
    assert db.list_profiles()[0]["documents"] == 1

    # --- second person profile: own fields + own CV/documents ----------------
    second = db.create_profile("Second Person", {"full_name": "Second Person", "email": "two@example.com",
                                                  "skills": "Nursing, Triage", "target_titles": "Nurse"})
    assert second and second["id"] != "main" and not second["active"], second
    d_two = add_doc("second-cv.txt", "CV / Resume", "Second Person nursing CV unique-second-text", second["id"])
    # inactive profile's CV must not leak into matching while main is active
    assert "unique-second-text" not in db.get_cv_text()
    assert db.document_visible(db.row("SELECT * FROM documents WHERE id=?", (d_main,))) is True
    assert db.document_visible(db.row("SELECT * FROM documents WHERE id=?", (d_two,))) is False

    # --- switch: fields + CV follow the active profile, main snapshot kept ---
    db.switch_profile(second["id"])
    assert db.active_profile_id() == second["id"]
    assert db.get_profile()["full_name"] == "Second Person"
    assert db.get_profile()["target_titles"] == "Nurse"
    assert "unique-second-text" in db.get_cv_text() and "unique-main-text" not in db.get_cv_text()
    assert db.has_cv_document() is True
    act = {p["id"]: p for p in db.list_profiles()}
    assert act[second["id"]]["active"] is True and act[second["id"]]["documents"] == 1
    assert act["main"]["documents"] == 1 and act["main"]["full_name"] == "Main Person", act
    db.update_profile({"skills": "Nursing, ICU"})
    db.switch_profile("main")
    assert db.get_profile()["full_name"] == "Main Person"
    assert db.get_profile()["skills"] == "Excel, Accounting", "main snapshot must survive the round trip"
    db.switch_profile(second["id"])
    assert db.get_profile()["skills"] == "Nursing, ICU", "second profile edits must persist in its snapshot"

    # --- delete: main undeletable; a profile account is deleted ENTIRELY -----
    try:
        db.delete_profile("main"); raise AssertionError("main must not be deletable")
    except ValueError:
        pass
    db.switch_profile("main")
    db.delete_profile(second["id"])
    assert db.row("SELECT id FROM documents WHERE id=?", (d_two,)) is None, "deleted account's documents must be deleted, not merged into main"
    assert all(p["id"] != second["id"] for p in db.list_profiles())
    # deleting the ACTIVE profile switches back to main first, then deletes all
    temp = db.create_profile("Temp Person", {"full_name": "Temp Person"})
    d_temp = add_doc("temp-cv.txt", "CV / Resume", "Temp Person CV unique-temp-text", temp["id"])
    db.switch_profile(temp["id"])
    assert db.active_profile_id() == temp["id"]
    db.delete_profile(temp["id"])
    assert db.active_profile_id() == "main", "deleting the active profile must fall back to main"
    assert db.row("SELECT id FROM documents WHERE id=?", (d_temp,)) is None
    assert all(p["id"] != temp["id"] for p in db.list_profiles())

    # --- one profile run at a time: switch refused while scanning ------------
    h = object.__new__(api.Handler)
    h.headers = {}
    seen = {}
    h._ok = lambda obj, code=200: seen.update(code=code, obj=obj)
    h._err = lambda msg, code=400: seen.update(code=code, err=msg)
    AGENT.scanning = True
    try:
        h._post("/api/profiles/whatever/switch", {})
        assert seen.get("code") == 409 and "one profile runs at a time" in seen.get("err", ""), seen
    finally:
        AGENT.scanning = False
    # rescore serialization: busy scan lock -> background rescore refuses
    assert AGENT._scan_lock.acquire(blocking=False)
    try:
        assert api._rescore_background() is False
    finally:
        AGENT._scan_lock.release()
    assert api._rescore_background() is True
    for _ in range(50):
        if AGENT._scan_lock.acquire(blocking=False):
            AGENT._scan_lock.release(); break
        time.sleep(0.1)

    # --- per-person email/Gmail settings: never shared across profiles -------
    db.set_settings({"smtp_from": "main@example.com", "smtp_pass": "main-secret",
                     "gmail_refresh_token": "main-gmail", "email_signature": "Main signature"})
    assert db.get_settings()["smtp_pass"] == "main-secret"
    third = db.create_profile("Third Person", {"full_name": "Third Person"})
    db.switch_profile(third["id"])
    s3 = db.get_settings()
    assert s3["smtp_from"] == "" and s3["smtp_pass"] == "" and s3["gmail_refresh_token"] == "" \
        and s3["email_signature"] == "", "a new profile must not inherit another person's sending identity"
    db.set_settings({"smtp_from": "third@example.com", "smtp_pass": "third-secret",
                     "gmail_refresh_token": "third-gmail", "email_signature": "Third signature"})
    db.switch_profile("main")
    sm = db.get_settings()
    assert sm["smtp_from"] == "main@example.com" and sm["smtp_pass"] == "main-secret" \
        and sm["gmail_refresh_token"] == "main-gmail" and sm["email_signature"] == "Main signature", sm
    db.switch_profile(third["id"])
    st = db.get_settings()
    assert st["smtp_from"] == "third@example.com" and st["smtp_pass"] == "third-secret" \
        and st["gmail_refresh_token"] == "third-gmail"
    db.switch_profile("main")
    db.delete_profile(third["id"])

    # --- per-profile console: jobs/applications/activity partitioned --------
    # (rows stamp the active profile at creation; legacy '' stamps count as
    # main; each profile's console lists/counts see only its own rows)
    _pj1, _new1 = db.upsert_job({"title": "Main Job", "company": "Co", "url": "https://probe.example/pp-main",
                                 "description": "d", "source": "ProbePP"})
    assert _new1 and db.row("SELECT profile_id FROM jobs WHERE id=?", (_pj1,))["profile_id"] == "main"
    db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,
      cover_letter,attachments,prepared_at,origin,created_at,updated_at,profile_id)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
      ("pp-app-main", _pj1, "Prepared", "email", "a@b.c", "s", "b", "", "[]",
       db.now_iso(), "local", db.now_iso(), db.now_iso(), "main"))
    db.log_activity("test", "PP main activity")
    assert db.row("SELECT profile_id FROM activity WHERE title='PP main activity'")["profile_id"] == "main"
    _pp = db.create_profile("Partition Person", {"full_name": "Partition Person"})
    db.switch_profile(_pp["id"])
    _fr, _fa = db.profile_scope("profile_id", "")
    assert db.rows(f"SELECT id FROM jobs WHERE id=? AND {_fr}", [_pj1] + _fa) == []
    assert db.rows(f"SELECT id FROM applications WHERE id=? AND {_fr}", ["pp-app-main"] + _fa) == []
    _pj2, _new2 = db.upsert_job({"title": "Second Job", "company": "Co", "url": "https://probe.example/pp-second",
                                 "description": "d", "source": "ProbePP"})
    assert _new2 and db.row("SELECT profile_id FROM jobs WHERE id=?", (_pj2,))["profile_id"] == _pp["id"]
    db.log_activity("test", "PP second activity")
    assert db.row("SELECT profile_id FROM activity WHERE title='PP second activity'")["profile_id"] == _pp["id"]
    assert db.row_visible(db.row("SELECT * FROM jobs WHERE id=?", (_pj2,))) is True
    assert db.row_visible(db.row("SELECT * FROM jobs WHERE id=?", (_pj1,))) is False
    db.switch_profile("main")
    _fr, _fa = db.profile_scope("profile_id", "")
    assert [r["id"] for r in db.rows(f"SELECT id FROM jobs WHERE id=? AND {_fr}", [_pj1] + _fa)] == [_pj1]
    assert db.rows(f"SELECT id FROM jobs WHERE id=? AND {_fr}", [_pj2] + _fa) == []
    db.execute("UPDATE jobs SET profile_id='' WHERE id=?", (_pj1,))  # legacy stamp counts as main
    assert db.row_visible(db.row("SELECT * FROM jobs WHERE id=?", (_pj1,))) is True
    db.delete_profile(_pp["id"])
    assert db.row("SELECT id FROM jobs WHERE id=?", (_pj2,)) is None, "deleted profile's jobs must go with it"
    assert db.row("SELECT * FROM jobs WHERE id=?", (_pj1,)) is not None

    # --- cloud tunnel: per-profile config, main decides sharing -------------
    db.set_settings({"cloud_tunnel_name": "main-tunnel", "cloud_tunnel_id": "main-tid",
                     "cloud_tunnel_mode": "named", "cloud_url": "https://main.example.com",
                     "cloud_tunnel_share_profiles": "false",
                     "github_token": "main-gh-token", "github_repo": "main/repo"})
    _tp = db.create_profile("Tunnel Person", {"full_name": "Tunnel Person"})
    _tp2 = db.create_profile("Tunnel Two", {"full_name": "Tunnel Two"})
    db.switch_profile(_tp["id"])
    _ts = db.get_settings()
    assert _ts["cloud_tunnel_name"] == "" and _ts["cloud_url"] == "", "a new profile must not auto-share the main tunnel"
    assert _ts["github_token"] == "" and _ts["github_repo"] == "", "GitHub identity is per-profile too"
    _cfst = api.cf_mod.status()
    assert _cfst["running"] is False and _cfst["mode"] == "none", _cfst  # her console reports no tunnel
    db.set_settings({"cloud_tunnel_name": "her-tunnel", "cloud_tunnel_id": "her-tid", "cloud_url": "https://her.example.com"})
    _ts = db.get_settings()
    assert _ts["cloud_tunnel_name"] == "her-tunnel" and _ts["cloud_url"] == "https://her.example.com"
    db.switch_profile("main")
    _ts = db.get_settings()
    assert _ts["cloud_tunnel_name"] == "main-tunnel" and _ts["cloud_tunnel_share_profiles"] == "false", _ts
    # main enables sharing: a profile with no tunnel of its own inherits main's
    db.set_settings({"cloud_tunnel_share_profiles": "true"})
    db.switch_profile(_tp2["id"])
    _ts = db.get_settings()
    assert _ts["cloud_tunnel_name"] == "main-tunnel" and _ts["cloud_url"] == "https://main.example.com", _ts
    assert _ts["github_token"] == "", "tunnel sharing never shares GitHub identity"
    # ...but only main can flip that decision
    db.set_settings({"cloud_tunnel_share_profiles": "false"})
    db.switch_profile("main")
    assert db.get_settings()["cloud_tunnel_share_profiles"] == "true", "a non-main profile must not change tunnel sharing"
    db.set_settings({"cloud_tunnel_share_profiles": "false"})
    db.delete_profile(_tp["id"]); db.delete_profile(_tp2["id"])
    db.set_settings({"cloud_tunnel_name": "", "cloud_tunnel_id": "", "cloud_tunnel_mode": "", "cloud_url": "",
                     "github_token": "", "github_repo": "chelotianempire/jobpilot-ai"})

    # --- protected console: profile switch requires the target password -----
    _gate = db.create_profile("Gate Person", {"full_name": "Gate Person"})
    db.set_profile_password(_gate["id"], "gatepass123")
    account.update(password="accountpass123")
    db.switch_profile("main")
    assert AGENT.scanning is False
    seen.clear()
    h._post("/api/profiles/" + _gate["id"] + "/switch", {})
    assert seen.get("code") == 401, seen
    seen.clear()
    h._post("/api/profiles/" + _gate["id"] + "/switch", {"password": "wrong-pass"})
    assert seen.get("code") == 401, seen
    seen.clear()
    h._post("/api/profiles/" + _gate["id"] + "/switch", {"password": "gatepass123", "rescore": False})
    assert seen.get("code") == 200 and db.active_profile_id() == _gate["id"], seen
    seen.clear()
    h._post("/api/profiles/main/switch", {"password": "gatepass123", "rescore": False})
    assert seen.get("code") == 401, seen
    seen.clear()
    h._post("/api/profiles/main/switch", {"password": "accountpass123", "rescore": False})
    assert seen.get("code") == 200 and db.active_profile_id() == "main", seen
    # account surface is per-workspace: main's password/avatar/security are
    # main-only; another profile's console shows its OWN identity, and nobody
    # can reset another profile's password from a foreign console.
    h._ok_session = lambda obj, code=200: seen.update(code=code, obj=obj)
    h.command = "POST"
    db.switch_profile(_gate["id"])
    seen.clear(); h._get("/api/account", {})
    assert seen.get("obj", {}).get("is_main_profile") is False and seen["obj"]["name"] == "Gate Person" \
        and seen["obj"]["avatar_name"] == "", seen
    seen.clear(); h._get("/api/profiles", {})
    assert [p["id"] for p in seen["obj"]["profiles"]] == [_gate["id"]], seen  # her console lists only herself
    seen.clear()
    h._post("/api/account/password", {"new_password": "hackpass123", "current_password": "accountpass123"})
    assert seen.get("code") == 403, seen
    seen.clear()
    h._post("/api/account", {"name": "Gate Renamed", "email": "gate2@example.com"})
    assert seen.get("code") == 200 and db.get_profile()["full_name"] == "Gate Renamed" \
        and account.public()["name"] != "Gate Renamed", seen
    seen.clear()
    h._post("/api/profiles/main", {"password": "hackpass123"})
    assert seen.get("code") == 403, seen
    seen.clear()
    h._post("/api/profiles/" + _gate["id"], {"password": "gatepass999", "current_password": "wrong"})
    assert seen.get("code") == 401, seen
    seen.clear()
    h._post("/api/profiles/" + _gate["id"], {"password": "gatepass999", "current_password": "gatepass123"})
    assert seen.get("code") == 200 and db.verify_profile_password(_gate["id"], "gatepass999"), seen
    seen.clear()
    h._post("/api/linked/refresh-all", {})
    assert seen.get("code") == 403, seen
    seen.clear()
    h._post("/api/profiles/main/switch", {"password": "accountpass123", "rescore": False})
    assert seen.get("code") == 200 and db.active_profile_id() == "main", seen
    seen.clear(); h._get("/api/account", {})
    assert seen.get("obj", {}).get("is_main_profile") is True, seen
    assert len(seen["obj"]["profiles"]) > 1, seen  # main (owner) still sees the whole directory
    db.delete_profile(_gate["id"])
    try: account._path().unlink(missing_ok=True)
    except Exception: pass

    # --- settings ownership: personal prefs per profile, shared infra main-only
    _src_before = db.get_settings()["sources"]
    db.set_settings({"beginner_mode": "true", "agent_interval": "777", "sources": "remotive",
                     "ai_model": "main-model-x"})
    _own = db.create_profile("Owner Person", {"full_name": "Owner Person"})
    db.switch_profile(_own["id"])
    _os = db.get_settings()
    assert _os["beginner_mode"] == "false" and _os["agent_interval"] == "300" \
        and _os["sources"] == "remotive", _os  # sources are account-global: main's list applies to every profile
    assert _os["ai_model"] == "main-model-x"  # shared infra remains visible/used
    db.set_settings({"beginner_mode": "true", "agent_interval": "999",
                     "ai_model": "hacked-model", "ai_models_pool": "[]"})
    _os = db.get_settings()
    assert _os["beginner_mode"] == "true" and _os["agent_interval"] == "999" \
        and _os["ai_model"] == "main-model-x", _os  # own prefs stick; shared keys ignored
    db.set_settings({"sources": "myjobmag,linkedin"})  # sources edits are global too, from any profile
    assert db.get_settings()["sources"] == "myjobmag,linkedin", db.get_settings()["sources"]
    db.switch_profile("main")
    _os = db.get_settings()
    assert _os["beginner_mode"] == "true" and _os["agent_interval"] == "777" \
        and _os["ai_model"] == "main-model-x" and _os["sources"] == "myjobmag,linkedin", _os  # main's prefs untouched by hers; sources shared
    db.set_settings({"beginner_mode": "false", "agent_interval": "300", "ai_model": "",
                     "sources": _src_before})
    db.delete_profile(_own["id"])

    # --- admin inspector token: hash-only storage + verification -------------
    tok = linked.generate_admin_token()
    assert tok and linked.has_admin_token() and linked.verify_admin_token(tok)
    assert not linked.verify_admin_token("wrong-token") and not linked.verify_admin_token("")
    assert db.get_settings()["admin_token_hash"] != tok and tok not in db.get_settings()["admin_token_hash"]

    # --- gate: token opens summary + actions only, session lock otherwise ----
    account.update(name="Admin", email="a@example.com", password="longenoughpassword", require_lock=True)
    assert account.locked() is True
    h2 = object.__new__(api.Handler); h2.headers = {}
    assert h2._gate("/api/admin/summary") is False
    assert h2._gate("/api/admin/action", "POST") is False
    h2.headers = {linked.TOKEN_HEADER: tok}
    assert h2._gate("/api/admin/summary") is True
    assert h2._gate("/api/admin/action", "POST") is True
    assert h2._gate("/api/dashboard") is False, "admin token must not open the normal app API"
    h2.headers = {linked.TOKEN_HEADER: "nope"}
    assert h2._gate("/api/admin/summary") is False

    # --- admin summary shape: diagnostics without any secret values ----------
    account.update(require_lock=False)
    s = api._admin_summary()
    blob = json.dumps(s)
    assert s["kind"] == "jobpilot-admin-summary" and s["app_version"]
    for secret_key in ("smtp_pass", "ai_api_key", "github_token", "admin_token_hash"):
        assert secret_key not in blob, secret_key
    assert set(s["counts"]) >= {"jobs_live", "apps_submitted", "responses", "documents"}
    assert "tunnel" in s["readiness"] and "email_missing" in s["readiness"]
    assert any(p["id"] == "main" for p in s["profiles"])
    pub = api._pub_settings(db.get_settings())
    assert pub.get("admin_token_set") is True and "admin_token_hash" not in pub

    # --- linked registry: tokens encrypted at rest, never public -------------
    entry = linked.add_account("Remote PC", "https://remote.example.com/", tok)
    raw = db.row("SELECT v FROM settings WHERE k='linked_accounts'")["v"]
    assert raw.startswith("enc:v1:"), "linked tokens must be credstore-encrypted"
    assert tok not in json.dumps(linked.list_accounts())
    assert linked.list_accounts()[0]["has_token"] is True

    # fetch success -> cached summary; failure -> cached plain-language error
    _orig_get, _orig_post = linked._http_get, linked._http_post
    try:
        linked._http_get = lambda url, token, timeout=None: {"kind": "jobpilot-admin-summary", "counts": {"jobs_live": 3}}
        pub_entry = linked.refresh_account(entry["id"])
        assert pub_entry["cached"]["ok"] is True and pub_entry["cached"]["summary"]["counts"]["jobs_live"] == 3
        def _offline(url, token, timeout=None):
            raise RuntimeError("offline/unreachable: Name or service not known")
        linked._http_get = _offline
        pub_entry = linked.refresh_account(entry["id"])
        assert pub_entry["cached"]["ok"] is False and "offline" in pub_entry["cached"]["error"]
        # remote action payload carries the action verbatim (scan_now etc.)
        seen_payload = {}
        def _fake_post(url, token, payload, timeout=None):
            seen_payload.update(payload); assert token == tok
            return {"ok": True, "action": payload["action"]}
        linked._http_post = _fake_post
        out = linked.post_action(entry, "scan_now")
        assert out["ok"] is True and seen_payload["action"] == "scan_now"
    finally:
        linked._http_get, linked._http_post = _orig_get, _orig_post

    # --- per-model AI save: upsert + key preservation + validation -----------
    from jobpilot import llm as _llm
    _seen = {}
    h3 = object.__new__(api.Handler); h3.headers = {}
    h3._ok = lambda obj, code=200: _seen.update(code=code, obj=obj)
    h3._err = lambda msg, code=400: _seen.update(code=code, err=msg)
    h3._post("/api/ai/model-save", {"id": "t1", "label": "TestProv", "base_url": "https://prov.example/v1",
                                    "model": "prov-model", "api_key": "prov-key-1", "enabled": True})
    assert _seen.get("code") == 200, _seen
    _pool = _llm.get_pool(db.get_settings())
    _mine = [e for e in _pool if e.get("model") == "prov-model"]
    assert _mine and _mine[0]["api_key"] == "prov-key-1" and _mine[0]["label"] == "TestProv", _mine
    # blank key on re-save keeps the saved key for the same id/base+model
    _seen.clear()
    h3._post("/api/ai/model-save", {"id": "t1", "label": "TestProv", "base_url": "https://prov.example/v1",
                                    "model": "prov-model", "api_key": "", "enabled": True})
    assert _seen.get("code") == 200, _seen
    _mine = [e for e in _llm.get_pool(db.get_settings()) if e.get("model") == "prov-model"]
    assert _mine[0]["api_key"] == "prov-key-1", _mine
    # incomplete / keyless remote model is rejected; local no-key model saves
    _seen.clear()
    h3._post("/api/ai/model-save", {"base_url": "https://x.example/v1", "model": "", "api_key": "k", "enabled": True})
    assert _seen.get("code") == 400, _seen
    _seen.clear()
    h3._post("/api/ai/model-save", {"base_url": "https://x.example/v1", "model": "m1", "api_key": "", "enabled": True})
    assert _seen.get("code") == 400 and "API key missing" in _seen.get("err", ""), _seen
    _seen.clear()
    h3._post("/api/ai/model-save", {"id": "local1", "label": "Ollama", "base_url": "http://localhost:11434/v1",
                                    "model": "llama3", "api_key": "", "enabled": True})
    assert _seen.get("code") == 200, _seen

    # --- sign-in screen: picker always visible + create-a-profile option ----
    _root = Path(__file__).resolve().parent.parent
    _html = (_root / "static" / "index.html").read_text(encoding="utf-8")
    _js = (_root / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="lockCreateToggle"' in _html and 'id="lockNewLabel"' in _html, "lock screen must offer creating a profile"
    assert 'id="lockProfileWrap" style="display:none"' not in _html, "lock profile picker must not start hidden"
    assert "(acct.profiles||[]).length > 1" not in _js, "lock picker must not wait for a 2nd profile to exist"
    assert 'api("/api/profiles",{method:"POST"' in _js.split("lockCreateMode", 1)[-1][:4000] or \
        '"/api/profiles"' in _js, "lock-screen create must POST /api/profiles after unlock"
    account.update(require_lock=True)
    h4 = object.__new__(api.Handler); h4.headers = {}
    assert h4._gate("/api/account") is True, "pre-auth account lookup feeds the lock picker"
    assert h4._gate("/api/profiles", "POST") is False, "creating a profile must stay password-gated"

    # --- standalone profile accounts: own password per profile (v1.1.38) -----
    solo = db.create_profile("Solo Person", {"full_name": "Solo Person", "email": "solo@example.com"})
    assert solo["has_password"] is False, solo
    assert db.verify_profile_password(solo["id"], "anything123") is False, "no own password set -> never verifies"
    try:
        db.set_profile_password(solo["id"], "short"); assert False, "short password must be rejected"
    except ValueError: pass
    out = db.set_profile_password(solo["id"], "solopass123")
    assert out["has_password"] is True and "password_hash" not in json.dumps(out), out
    assert db.profile_has_password(solo["id"]) is True
    assert db.verify_profile_password(solo["id"], "solopass123") is True
    assert db.verify_profile_password(solo["id"], "wrongpass") is False
    assert db.verify_profile_password(solo["id"], "longenoughpassword") is False, "main account password must not unlock a standalone profile"
    # lock screen + wizard: own-password creation fields and profile-mode wizard
    assert 'id="lockNewPass"' in _html and "lockNewPass2" in _js, "lock-screen create must collect the new profile's OWN password"
    assert "Signed in as ${acct.name}" not in _js, "lock screen must not claim the main account's identity with multiple profiles"
    assert "Signing in to the" in _js and "updLockSub" in _js, "lock subtitle must follow the picked profile account"
    # profile wizard keeps the essentials step WITH profession templates:
    # standard pick/apply + AI-tailored custom template from that profile's CV
    assert "[3,4,5,6]" in _js and "[1,3,4,5,6]" in _js, "profile wizard must include the essentials step (4)"
    assert 'id="wTemplateCustom"' in _html and 'id="wTemplateApply"' in _html
    _api_src = (_root / "jobpilot" / "api.py").read_text(encoding="utf-8")
    assert "latest_cv_document(min_text=201)" in _api_src, "custom template from CV must use the ACTIVE profile's CV"
    assert "wizProfileMode" in _js and "wizStepList" in _js, "new profiles must run the setup wizard in profile mode"
    assert "profile_id: chosenPre" in _js, "sign-in must verify against the picked profile"
    assert "Home country is required" in _js, "onboarding must require home country (search scope depends on it)"
    # Verify the wizard actually ENFORCES home country (static text alone can rot):
    # run wizValidate() step 4 in Node with minimal DOM stubs.
    import re as _re, subprocess as _sp, shutil as _sh
    _wiz_fn = _re.search(r"function wizHomeCountry\(\)\{.*?\n\}\nfunction wizValidate\(\)\{.*?\n\}", _js, _re.S)
    assert _wiz_fn, "wizard must expose wizHomeCountry + wizValidate"
    if _sh.which("node"):
        _wiz_js = """
const fields = { '#wLocation': {value: 'Nairobi'}, '#wSkills': {value: 'Excel'},
  '#wTargets': {value: 'Accountant'}, '#wCountry': {value: '', focus(){}} };
const $ = id => fields[id] || {value: ''};
let msg = ''; const toast = t => { msg = t; };
let wizStep = 4, acctHasPass = true;
""" + _wiz_fn.group(0) + """
if (wizValidate() !== false || !msg.includes('Home country is required')) throw new Error('must reject missing country: ' + msg);
fields['#wLocation'].value = 'Nairobi, Kenya'; msg = '';
if (wizValidate() !== true) throw new Error('must accept country from location');
fields['#wLocation'].value = 'Nairobi'; fields['#wCountry'].value = 'Kenya'; msg = '';
if (wizValidate() !== true) throw new Error('must accept country from picker');
"""
        _wiz_path = Path(tempfile.mkdtemp()) / "wiz_check.js"
        _wiz_path.write_text(_wiz_js, encoding="utf-8")
        _wiz_run = _sp.run(["node", str(_wiz_path)], capture_output=True, text=True, timeout=30)
        assert _wiz_run.returncode == 0, _wiz_run.stderr
    # Beginner Mode is a real instant-save switch (not a plain checkbox):
    # styled toggle + ON/OFF label + immediate POST on flip, revert on failure.
    assert 'id="beginnerModeToggle"' in _html and 'id="beginnerModeState"' in _html
    assert "syncBeginnerModeLabel" in _js and "onBeginnerModeChange" in _js
    assert 'addEventListener("change", onBeginnerModeChange)' in _js
    _css = (_root / "static" / "app.css").read_text(encoding="utf-8")
    assert ".switchrow" in _css and ".switch:checked" in _css, "Beginner switch needs its toggle styling"
    _bm_sync = _re.search(r"function syncBeginnerModeLabel\(\)\{.*?\n\}", _js, _re.S)
    _bm_chg = _re.search(r"async function onBeginnerModeChange\(\)\{.*?\n\}", _js, _re.S)
    assert _bm_sync and _bm_chg, "Beginner switch must expose sync + change handlers"
    if _sh.which("node"):
        _bm_js = """
const bmEl = {checked: false, disabled: false, dataset: {}};
const stEl = {textContent: ''};
const fields = { '#beginnerModeToggle': bmEl, '#beginnerModeState': stEl };
const $ = id => fields[id] || null;
let posted = null, failNext = false;
const api = async (url, opts) => { if (failNext) throw new Error('boom'); posted = JSON.parse(opts.body); return {}; };
let toastMsg = ''; const toast = t => { toastMsg = t; };
const state = {settings: {}};
""" + _bm_sync.group(0) + "\n" + _bm_chg.group(0) + """
(async () => {
  bmEl.checked = true; syncBeginnerModeLabel();
  if (!stEl.textContent.includes('ON')) throw new Error('label must show ON: ' + stEl.textContent);
  await onBeginnerModeChange();
  if (!posted || posted.beginner_mode !== 'true') throw new Error('must POST immediately: ' + JSON.stringify(posted));
  if (bmEl.disabled) throw new Error('toggle must re-enable after save');
  if (state.settings.beginner_mode !== 'true') throw new Error('cached settings must follow the toggle');
  failNext = true; bmEl.checked = false;
  await onBeginnerModeChange();
  if (bmEl.checked !== true) throw new Error('failed save must revert the toggle');
  if (!stEl.textContent.includes('ON')) throw new Error('label must revert with the toggle: ' + stEl.textContent);
})();
"""
        _bm_path = Path(tempfile.mkdtemp()) / "bm_check.js"
        _bm_path.write_text(_bm_js, encoding="utf-8")
        _bm_run = _sp.run(["node", str(_bm_path)], capture_output=True, text=True, timeout=30)
        assert _bm_run.returncode == 0, _bm_run.stderr
    db.delete_profile(solo["id"])

    # --- v1.1.41: switching accounts pauses + signs out, then unlock --------
    from jobpilot import cloudsync
    account.update(require_lock=True)
    switcher = db.create_profile("Switch Person", {"full_name": "Switch Person"})
    db.set_profile_password(switcher["id"], "switchpass123")
    db.switch_profile("main")
    db.set_settings({"agent_enabled": "true"})
    AGENT.enqueue_send("queued-old-profile-app")
    assert AGENT._send_q.qsize() == 1
    _pub = []
    _orig_pub = cloudsync.publish_local_executor_state
    _orig_guard = cloudsync.guard_enabled
    _orig_exposed = account.server_exposed
    cloudsync.publish_local_executor_state = lambda a=False, s=False, force=False, timeout=12: _pub.append((bool(a), bool(s))) or True
    cloudsync.guard_enabled = lambda: True
    account.server_exposed = lambda: False
    try:
        class _RawHandler(api.Handler):
            def __init__(self):
                self.headers = {}; self.sent = []; self.buf = b""; self.status = 0
                self.client_address = ("127.0.0.1", 0)
                self.wfile = self
            def send_response(self, code, message=None): self.status = code
            def send_header(self, k, v): self.sent.append((k, v))
            def end_headers(self): pass
            def write(self, data): self.buf += data
            def body(self): return json.loads(self.buf.decode("utf-8"))

        h5 = _RawHandler()
        h5._post("/api/logout", {})
        assert h5.status == 200 and db.get_settings().get("agent_enabled") == "false", h5.status
        assert AGENT._send_q.qsize() == 0, "sign-out must drop queued sends of the outgoing profile"
        assert _pub and _pub[-1] == (False, False), "sign-out must release the local executor lease"

        # unlock as the other profile activates it atomically (own password)
        h5 = _RawHandler()
        h5._post("/api/unlock", {"password": "switchpass123", "profile_id": switcher["id"]})
        assert h5.status == 200 and h5.body().get("active_id") == switcher["id"], (h5.status, h5.buf)
        assert h5.body().get("switched") is True and db.active_profile_id() == switcher["id"]
        # wrong password never switches
        db.switch_profile("main")
        h5 = _RawHandler()
        h5._post("/api/unlock", {"password": "wrongpass123", "profile_id": switcher["id"]})
        assert h5.status == 401 and db.active_profile_id() == "main", h5.status

        # runtime cloud supervisor: cloud active -> local agent auto-paused + lease cleared
        _orig_wfr = cloudsync.workflow_run_state
        cloudsync.workflow_run_state = lambda timeout=15: {
            "reachable": True, "active": True, "schedule": "active", "running": False,
            "reason": "The GitHub cloud schedule is ACTIVE"}
        try:
            assert api._rescore_background() is False, "no local rescore while cloud is the executor"
            db.set_settings({"agent_enabled": "true"})
            _pub.clear()
            AGENT._sync_with_cloud_executor()
            assert AGENT.enabled() is False, "cloud becoming active must auto-pause the local agent"
            assert (False, False) in _pub, "cloud becoming active must clear the stale local lease"
        finally:
            cloudsync.workflow_run_state = _orig_wfr
            db.set_settings({"agent_enabled": "false"})
    finally:
        AGENT.clear_pending_sends()
        cloudsync.publish_local_executor_state = _orig_pub
        cloudsync.guard_enabled = _orig_guard
        account.server_exposed = _orig_exposed

    # UI wording + pause-before-signout flow
    _html = (_root / "static" / "index.html").read_text(encoding="utf-8")
    _js = (_root / "static" / "app.js").read_text(encoding="utf-8")
    assert "same account login" not in _html and "● active" not in _js, "profile labels must not conflate profile/account and executor"
    assert 'location.hash = "signin="' in _js and 'api("/api/logout"' in _js, "selecting another account must pause+sign out before unlock"
    assert 'id="signOutBtn"' in _html and '$("#signOutBtn")' in _js, "sidebar must offer a visible sign-out (password) path"
    assert "profile_id: chosenPre" in _js, "sign-in must verify the picked profile's password"

    # --- v1.1.42: new releases are detected online and FORCED-upgraded -----
    from jobpilot import updater
    _u_orig = (updater.check, updater.download_installer, updater._spawn_upgrade_runner,
               updater._is_windows, updater._remote_source_version, updater._best_local,
               account.server_exposed)
    _ucalls = {"download": 0, "launch": []}
    updater._is_windows = lambda: True
    account.server_exposed = lambda: False
    updater.check = lambda s=None: {"current": "1.0.0", "latest": "9.9.9", "notes": "",
                                    "installer_url": "https://example.com/s.exe",
                                    "local_installer": "", "update_available": True, "error": "",
                                    "git_update": False, "forced": True,
                                    "manifest_url": updater.DEFAULT_MANIFEST_URL,
                                    "update_source": "online"}
    updater.download_installer = lambda url, version: _ucalls.__setitem__("download", _ucalls["download"] + 1) or "C:/tmp/JobPilotAI-v9.9.9-Setup.exe"
    updater._spawn_upgrade_runner = lambda path, silent=True: _ucalls["launch"].append(silent) or True
    try:
        # Legacy opt-out modes can no longer stay behind: every mode forces
        # download + silent install of the newest release.
        for _mode in ("off", "notify", "download", "install"):
            updater._forced_launched.clear(); updater._forced_warned.clear()
            _r = updater.auto_check_once({"auto_update_mode": _mode})
            assert _r["update_available"] and _ucalls["launch"] and _ucalls["launch"][-1] is True, (_mode, _r, _ucalls)
            assert updater.normalize_update_mode(_mode) == "install"
        # Same version already launched in this process -> never relaunched.
        updater._forced_launched.clear(); updater._forced_warned.clear()
        _n = len(_ucalls["launch"])
        updater.auto_check_once({}); updater.auto_check_once({})
        assert len(_ucalls["launch"]) == _n + 1, _ucalls
        # A running scan is never interrupted: defer, then upgrade after it.
        updater._forced_launched.clear(); updater._forced_warned.clear()
        _n = len(_ucalls["launch"])
        AGENT.scanning = True
        try:
            _r = updater.auto_check_once({})
            assert _r["update_available"] and len(_ucalls["launch"]) == _n, _ucalls
        finally:
            AGENT.scanning = False
        updater.auto_check_once({})
        assert len(_ucalls["launch"]) == _n + 1, _ucalls

        # Automatic upgrades happen from ANY profile's console, not just main:
        # forced download+install launches under a second profile too, and the
        # activity/notification is stamped to that profile's workspace.
        _upg = db.create_profile("Upgrade Person", {"full_name": "Upgrade Person"})
        db.switch_profile(_upg["id"])
        updater._forced_launched.clear(); updater._forced_warned.clear()
        _n = len(_ucalls["launch"])
        _r = updater.auto_check_once({})
        assert _r["update_available"] and len(_ucalls["launch"]) == _n + 1, (_r, _ucalls)
        _ua = db.row("SELECT profile_id FROM activity WHERE kind='update' AND title LIKE 'Forced upgrade to v9.9.9%' ORDER BY created_at DESC, rowid DESC LIMIT 1")
        assert _ua and _ua["profile_id"] == _upg["id"], _ua
        db.switch_profile("main")
        db.delete_profile(_upg["id"])

        # Blank manifest URL falls back to the official GitHub releases feed,
        # and check() reports the update as forced from that source.
        assert updater.effective_manifest_url({}) == updater.DEFAULT_MANIFEST_URL
        assert updater.effective_manifest_url({"update_manifest_url": ""}) == updater.DEFAULT_MANIFEST_URL
        assert updater.effective_manifest_url({"update_manifest_url": "https://x.example/m.json"}) == "https://x.example/m.json"
        updater._forced_launched.clear(); updater._forced_warned.clear()
        updater.check = _u_orig[0]
        updater._remote_source_version = lambda timeout=45: {}
        updater._best_local = lambda s: (None, "")
        _seen_url = {}
        def _fake_open(req, timeout=0):
            _seen_url["url"] = req.full_url
            class _R:
                def __enter__(self): return self
                def __exit__(self, *a): return False
                def read(self):
                    return json.dumps({"tag_name": "v8.8.8", "body": "notes",
                                       "assets": [{"name": "JobPilotAI-v8.8.8-Setup.exe",
                                                   "browser_download_url": "https://example.com/s.exe"}]}).encode()
            return _R()
        _orig_open = updater.urllib.request.urlopen
        updater.urllib.request.urlopen = _fake_open
        try:
            _res = updater.check({"update_manifest_url": "", "update_local_installer": "", "github_token": ""})
            assert _seen_url["url"] == updater.DEFAULT_MANIFEST_URL, _seen_url
            assert _res["latest"] == "8.8.8" and _res["update_available"] and _res["forced"] is True \
                and _res["update_source"] == "online", _res
        finally:
            updater.urllib.request.urlopen = _orig_open

        # Stored legacy values coerce on read/write: no client can opt out.
        db.set_settings({"auto_update_mode": "off", "update_manifest_url": ""})
        _s = db.get_settings()
        assert _s["auto_update_mode"] == "install" and _s["update_manifest_url"] == updater.DEFAULT_MANIFEST_URL, _s
    finally:
        updater.check, updater.download_installer, updater._spawn_upgrade_runner, \
            updater._is_windows, updater._remote_source_version, updater._best_local, \
            account.server_exposed = _u_orig
        updater._forced_launched.clear(); updater._forced_warned.clear()
        AGENT.scanning = False

    # --- pause really stops in-flight work; ONE local start/pause control ---
    # rescore_all stops at the next job once a pause bumps the generation
    if db.row("SELECT COUNT(*) c FROM jobs")["c"] < 3:
        for _t, _c in [("Accountant", "AlphaOne Ltd"), ("Nurse", "BetaTwo Ltd"),
                       ("Teacher", "GammaThree Ltd"), ("Driver", "DeltaFour Ltd"),
                       ("Designer", "EpsilonFive Ltd")]:
            db.upsert_job({"title": _t, "company": _c,
                           "url": f"https://probe.example/pause-{_c.split()[0].lower()}",
                           "description": f"{_t} role at {_c} with a distinct posting body for probe {id(_t)}"})
    _total_jobs = db.row("SELECT COUNT(*) c FROM jobs")["c"]
    _scored = {"n": 0}
    def _stub_score(job_id, profile, settings):
        _scored["n"] += 1
        if _scored["n"] >= 2:
            AGENT.request_scan_stop()
        return None
    AGENT._score_and_maybe_apply = _stub_score
    try:
        AGENT.rescore_all()
        assert 0 < _scored["n"] < _total_jobs, (_scored, _total_jobs)
    finally:
        del AGENT.__dict__["_score_and_maybe_apply"]

    # scan_once cancelled mid-scan: run marked cancelled, no sweeps/sends, lock freed
    _orig_sources = db.get_settings().get("sources")
    db.set_settings({"sources": ""})
    AGENT._publish_local_executor = lambda scanning=None: AGENT.request_scan_stop()
    try:
        _res = AGENT.scan_once("pause-probe")
        assert _res.get("cancelled") is True and _res.get("ok") is False, _res
        _run = db.row("SELECT status FROM agent_runs ORDER BY rowid DESC LIMIT 1")
        assert _run and _run["status"] == "cancelled", _run
        assert AGENT.scanning is False
        assert AGENT._scan_lock.acquire(blocking=False); AGENT._scan_lock.release()
    finally:
        del AGENT.__dict__["_publish_local_executor"]
        db.set_settings({"sources": _orig_sources})

    # exactly one local toggle (top bar); no duplicate start buttons anywhere
    _html = (_root / "static" / "index.html").read_text(encoding="utf-8")
    _js = (_root / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="ovStart"' not in _js and "cloudPauseBtn" not in _html and "cloudPauseBtn" not in _js
    assert 'onclick="toggleAgent()"' not in _js, "duplicate agent toggles must not remain in panels/cards"
    assert _js.count("att.onclick = toggleAgent") == 1, "top bar is the one local start/pause control"
    assert "_agentToggleBusy" in _js and 'await api("/api/agent")' in _js.split("async function toggleAgent", 1)[1][:1500], \
        "toggle must decide from a fresh /api/agent read, not cached dashboard state"
    # relaunch (upgrade/restart) returns to the last view; sign-in page is the fallback
    assert 'localStorage.setItem("jp_last_view", view)' in _js, "every navigation must persist the current view"
    assert 'localStorage.getItem("jp_last_view")' in _js and "NAV.some" in _js, "boot must restore the saved view (Overview fallback)"

    # close-first upgrade runner: waits for this PID to exit, then launches installer
    _pop = {}
    _orig_popen = updater.subprocess.Popen
    _orig_iswin = updater._is_windows
    _orig_supp = account.server_exposed
    updater._is_windows = lambda: True
    account.server_exposed = lambda: False
    _fake_exe = tmp / "JobPilotAI-v9.9.9-Setup.exe"; _fake_exe.write_bytes(b"MZ")
    def _fake_popen(args, **kw):
        _pop["args"] = args; _pop["kw"] = kw
        return object()
    updater.subprocess.Popen = _fake_popen
    try:
        assert updater._spawn_upgrade_runner(str(_fake_exe), silent=True) is True
        _cmd = " ".join(str(x) for x in _pop["args"])
        assert "Wait-Process" in _cmd and str(os.getpid()) in _cmd and "VERYSILENT" in _cmd and str(_fake_exe) in _cmd, _cmd
        assert "Get-Process" in _cmd and "exit 1" in _cmd, "runner must abort if app PID is still alive"
        # PyInstaller worker-env inheritance fix: clean env on the runner + reset flag in PS
        _runenv = _pop["kw"].get("env") or {}
        assert not any(k.startswith(("_PYI_", "PYINSTALLER_", "_MEIPASS")) and k != "PYINSTALLER_RESET_ENVIRONMENT"
                       for k in _runenv), "runner env must be stripped of PyInstaller vars"
        assert _runenv.get("PYINSTALLER_RESET_ENVIRONMENT") == "1"
        assert "_PYI_*" in _cmd and "PYINSTALLER_RESET_ENVIRONMENT='1'" in _cmd, _cmd
        assert updater._spawn_upgrade_runner(str(_fake_exe), silent=False) is True
        assert "VERYSILENT" not in " ".join(str(x) for x in _pop["args"])
        assert updater._spawn_upgrade_runner(str(tmp / "nope.exe")) is False
    finally:
        updater.subprocess.Popen = _orig_popen
        updater._is_windows = _orig_iswin
        account.server_exposed = _orig_supp

    linked.revoke_admin_token()
    assert not linked.has_admin_token() and not linked.verify_admin_token(tok)
    linked.remove_account(entry["id"])
    assert linked.list_accounts() == []

    print("ALL LINKED/PROFILE TESTS PASSED")
finally:
    if _orig_host is not None:
        os.environ["JOBPILOT_HOST"] = _orig_host
    AGENT.scanning = False
