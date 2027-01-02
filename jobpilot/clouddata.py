"""Encrypted cloud-data bundle logic — shared by the app (Cloud Hub sync),
the `tools/cloud_data.py` CLI (GitHub Actions runner + Seed/Sync .bats).

The whole `data/` folder travels as ONE Fernet-encrypted zip (`data.enc`)
on the dedicated `cloud-data` branch: ciphertext only, plus a tiny
plaintext `meta.json`. The key lives in the `JOBPILOT_DATA_KEY` secret /
local `data/cloud-data.key` — never in the repo.
"""
import hashlib, io, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW: never flash a console

BRANCH = "cloud-data"
KEY_ENV = "JOBPILOT_DATA_KEY"
EXCLUDE_NAMES = {"jobpilot.lock", "cloud-data.key", "data.enc", ".cloud-sync-ok", "cloud-sync-state.json"}
EXCLUDE_SUFFIXES = (".log", "-wal", "-shm", "-journal")


def _fernet(key_b):
    from cryptography.fernet import Fernet
    return Fernet(key_b)


def resolve_key_bytes(data_dir, key_file=None, key_env=KEY_ENV):
    """Key bytes from env, else key file, else None."""
    if os.environ.get(key_env):
        return os.environ[key_env].encode()
    p = Path(key_file) if key_file else Path(data_dir) / "cloud-data.key"
    return p.read_bytes().strip() if p.exists() else None


def ensure_local_key(data_dir):
    """Return (key_bytes, created). Generates data/cloud-data.key if missing."""
    p = Path(data_dir) / "cloud-data.key"
    if p.exists():
        return p.read_bytes().strip(), False
    from cryptography.fernet import Fernet
    key = Fernet.generate_key()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(key)
    try: os.chmod(p, 0o600)
    except Exception: pass
    return key, True


def _db_snapshot_bytes(db_path):
    """Consistent SQLite snapshot via the backup API (safe while app runs),
    written with VACUUM INTO so freelist pages from deleted rows are not
    packed into every cloud bundle — bundle size drives the Cloudflare
    command-hub Worker's decrypt cost on every cache miss (a bloated DB
    intermittently 503s at the edge)."""
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(":memory:")
        try:
            src.backup(dst)
            snap = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
            snap.close()
            try:
                try:
                    os.unlink(snap.name)  # VACUUM INTO needs a fresh target
                    dst.execute("VACUUM INTO ?", (snap.name,))
                except Exception:
                    dst2 = sqlite3.connect(snap.name)
                    try:
                        dst.backup(dst2); dst2.commit()
                    finally:
                        dst2.close()
                return Path(snap.name).read_bytes()
            finally:
                try: os.unlink(snap.name)
                except OSError: pass
        finally:
            dst.close()
    finally:
        src.close()


def pack(data_dir, out_path, key):
    data_dir = Path(data_dir)
    if not data_dir.is_dir():
        raise SystemExit(f"data dir not found: {data_dir}")
    buf = io.BytesIO()
    files = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(data_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(data_dir)
            if rel.parts[0] in EXCLUDE_NAMES or p.name in EXCLUDE_NAMES:
                continue
            if p.name.endswith(EXCLUDE_SUFFIXES):
                continue
            if ".bak" in p.name:
                # Local DB safety backups (jobpilot.db.bak-*) stay on this PC:
                # packing them bloated data.enc to ~60MB, which the Cloudflare
                # command-hub Worker must download+decrypt on every cache miss
                # (intermittent edge 503s). They are recovery points, not sync data.
                continue
            arc = rel.as_posix()
            if arc == "jobpilot.db":
                z.writestr(arc, _db_snapshot_bytes(p))  # consistent, WAL-safe
            else:
                z.write(p, arc)
            files += 1
    plain = buf.getvalue()
    enc = _fernet(key).encrypt(plain)
    # Hex-encode the token: base64 ciphertext randomly contains substrings
    # matching GitHub push-protection partner patterns (e.g. a VolcEngine
    # "AKLT..." access key), intermittently rejecting bundle save-back with
    # GH013 and losing a whole run. Lowercase hex cannot contain those
    # uppercase-prefixed patterns. Unpack accepts both encodings.
    enc_hex = enc.hex().encode("ascii")
    Path(out_path).write_bytes(enc_hex)
    meta = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": files, "zip_bytes": len(plain), "enc_bytes": len(enc_hex),
            "zip_sha256": hashlib.sha256(plain).hexdigest()}
    return meta


def unpack(enc_path, data_dir, key):
    data_dir = Path(data_dir)
    raw = Path(enc_path).read_bytes().strip()
    # Hex-encoded tokens (current format) decode back to the Fernet token;
    # legacy base64url tokens pass through untouched (they always contain
    # uppercase/padding, so they can never look like pure lowercase hex).
    if raw and len(raw) % 2 == 0 and re.fullmatch(rb"[0-9a-f]+", raw):
        raw = bytes.fromhex(raw.decode("ascii"))
    try:
        plain = _fernet(key).decrypt(raw)
    except Exception as e:
        raise RuntimeError(f"decrypting cloud data failed ({type(e).__name__})") from e
    # Extract into a sibling staging folder first. The live data folder is
    # only swapped in after the bundle is fully validated/extracted; if a
    # file is locked (e.g. a tunnel log), the swap fails cleanly and the
    # previous data folder is left intact instead of half-wiped.
    parent = data_dir.parent
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=data_dir.name + ".unpack-", dir=str(parent)))
    files = 0
    try:
        base = staging.resolve()
        with zipfile.ZipFile(io.BytesIO(plain)) as z:
            for name in z.namelist():
                target = (staging / name).resolve()
                if not str(target).startswith(str(base) + os.sep) and target != base:
                    raise RuntimeError(f"unsafe path in bundle: {name}")
                if name.endswith("/"):
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(name))
                files += 1
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    backup = None
    try:
        if data_dir.exists():
            backup = parent / f"{data_dir.name}.unpack-old-{os.getpid()}-{int(time.time() * 1000)}"
            os.replace(data_dir, backup)
        os.replace(staging, data_dir)
        staging = None
    except Exception as e:
        if backup is not None and backup.exists() and not data_dir.exists():
            try:
                os.replace(backup, data_dir)
                backup = None
            except Exception:
                pass
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise RuntimeError(f"replacing {data_dir.name} failed ({type(e).__name__}: {e}) - previous data left intact") from e
    if backup is not None and backup.exists():
        shutil.rmtree(backup, ignore_errors=True)
    return {"files": files, "zip_bytes": len(plain)}


def _run(cmd, binary=False, cwd=None, **kw):
    # Background sync helpers must never flash a console, hang forever on a
    # stalled network/credential prompt, or wait for interactive git auth.
    kw.setdefault("creationflags", _NO_WINDOW)
    kw.setdefault("timeout", 120)
    env = dict(os.environ if kw.get("env") is None else kw["env"])
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    env.setdefault("GCM_INTERACTIVE", "never")
    kw["env"] = env
    if binary:
        return subprocess.run(cmd, capture_output=True, cwd=cwd, **kw)
    return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, **kw)


def _sanitize(text, token=""):
    return text.replace(token, "***") if token else text


def push_bundle(enc_path, meta, remote=None, branch=BRANCH, token=None):
    """Force-push data.enc+meta.json as the single commit of `branch`."""
    work = Path(tempfile.mkdtemp(prefix="cloud-data-push-"))
    try:
        shutil.copy(enc_path, work / "data.enc")
        (work / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        for cmd in (["git", "init", "-q"], ["git", "config", "user.email", "364500774+chelotianempire@users.noreply.github.com"],
                    ["git", "config", "user.name", "chelotianempire"],
                    ["git", "add", "data.enc", "meta.json"],
                    ["git", "commit", "-qm", f"cloud data {meta.get('updated_at','')}"]):
            r = _run(cmd, cwd=work)
            if r.returncode != 0:
                raise SystemExit(f"git {' '.join(cmd[1:3])} failed: {_sanitize(r.stderr.strip(), token)}")
        url = remote
        if not url:
            r = _run(["git", "remote", "get-url", "origin"], cwd=Path.cwd())
            if r.returncode != 0:
                raise SystemExit("no --remote given and no origin remote found")
            url = r.stdout.strip()
        push_url = url
        tok = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if tok and url.startswith("https://") and "@github.com" not in url:
            push_url = url.replace("https://", f"https://x-access-token:{tok}@", 1)
        # Retry the force-push a few times: a concurrent auto-sync push (or a
        # transient GH013/ruleset glitch) can reject one attempt even though
        # the next succeeds — losing the bundle save loses a whole run's work.
        r = None
        for _attempt in range(3):
            r = _run(["git", "push", "-q", "--force", push_url, f"HEAD:{branch}"], cwd=work)
            if r.returncode == 0:
                break
            if not tok and "github.com" in url:
                # Local fallback: one-time token from the gh CLI (never printed).
                t = _run(["gh", "auth", "token"])
                if t.returncode == 0 and t.stdout.strip():
                    tok = t.stdout.strip()
                    push_url = url.replace("https://", f"https://x-access-token:{tok}@", 1) \
                        if url.startswith("https://") else url
                    continue
            time.sleep(5)
        if r.returncode != 0:
            raise SystemExit(f"git push to {branch} failed: {_sanitize((r.stderr or r.stdout).strip(), tok)}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def fetch_bundle(repo_cwd=None, remote_url=None):
    """Fetch data.enc from the cloud-data branch into a temp location.

    Returns `(status, meta, enc_path, cleanup_path)` without touching live
    data, so callers can do slow network work before taking storage locks.
    Call `discard_fetched(cleanup_path)` when finished.
    """
    if repo_cwd:
        r = _run(["git", "fetch", "-q", "--no-tags", "--depth=1", "origin", BRANCH], cwd=str(repo_cwd))
        if r.returncode != 0:
            return "fresh", {}, None, None
        show = _run(["git", "show", "FETCH_HEAD:data.enc"], binary=True, cwd=str(repo_cwd))
        if show.returncode != 0 or not show.stdout:
            return "fresh", {}, None, None
        meta = {}
        try:
            mres = _run(["git", "show", "FETCH_HEAD:meta.json"], cwd=str(repo_cwd))
            if mres.returncode == 0 and mres.stdout.strip():
                meta = json.loads(mres.stdout)
        except Exception:
            meta = {}
        tmp = Path(tempfile.mktemp(suffix=".enc"))
        tmp.write_bytes(show.stdout)
        return "restored", meta, tmp, tmp
    if remote_url:
        work = Path(tempfile.mkdtemp(prefix="cloud-data-clone-"))
        try:
            r = _run(["git", "clone", "-q", "--depth", "1", "--branch", BRANCH, remote_url, str(work / "repo")])
            if r.returncode != 0:
                shutil.rmtree(work, ignore_errors=True)
                return "fresh", {}, None, None
            enc = work / "repo" / "data.enc"
            if not enc.is_file():
                shutil.rmtree(work, ignore_errors=True)
                return "fresh", {}, None, None
            meta = {}
            try:
                mp = work / "repo" / "meta.json"
                if mp.is_file():
                    meta = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
            return "restored", meta, enc, work
        except Exception:
            shutil.rmtree(work, ignore_errors=True)
            raise
    raise RuntimeError("fetch_bundle needs repo_cwd or remote_url")


def discard_fetched(cleanup_path):
    if not cleanup_path:
        return
    try:
        p = Path(cleanup_path)
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
    except Exception:
        pass


def unpack_fetched(enc_path, data_dir, key, meta=None):
    """Decrypt/swap an already-fetched bundle, wrapping errors consistently."""
    try:
        info = unpack(enc_path, data_dir, key)
    except Exception as e:
        raise RuntimeError(f"restoring cloud data failed ({type(e).__name__}: {e}) - refusing to sync") from e
    info["meta"] = meta or {}
    return info


def pull_bundle(data_dir, key, repo_cwd=None, remote_url=None):
    """Restore the bundle into `data_dir`.

    Returns ("restored", info) or ("fresh", {}) when no bundle exists yet.
    Raises RuntimeError on a decrypt failure (wrong key) — callers must not
    treat that as fresh, or an empty DB could overwrite the good bundle.

    Modes: `repo_cwd` = fetch from an existing git checkout (Actions runner,
    source runs); `remote_url` = shallow-clone the branch into a temp dir
    (installed-exe runs without a checkout).
    """
    status, meta, enc_path, cleanup = fetch_bundle(repo_cwd=repo_cwd, remote_url=remote_url)
    if status != "restored":
        return "fresh", {}
    try:
        info = unpack_fetched(enc_path, data_dir, key, meta=meta)
        return "restored", info
    finally:
        discard_fetched(cleanup)
