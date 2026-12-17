#!/usr/bin/env python3
"""Encrypted cloud-data sync for the scheduled GitHub Actions runs.

The scheduled cloud run (``.github/workflows/jobpilot-agent.yml``) cannot use
the local ``data/`` folder, so the data travels as ONE encrypted bundle:

    data/  --(zip, SQLite snapshot)-->  Fernet(data.enc)  --push-->  `cloud-data` branch

- The branch on GitHub only ever holds ciphertext (``data.enc``) + a tiny
  plaintext ``meta.json`` (timestamps/sizes — no profile, no credentials).
- The Fernet key lives ONLY in the ``JOBPILOT_DATA_KEY`` GitHub secret and,
  locally, in ``data/cloud-data.key`` (git-ignored). Losing both means
  re-seeding with a fresh key (inner per-secret encryption in ``data/`` is
  unaffected — ``secret.key`` travels inside the bundle).
- ``seed``  (local, one-time / after settings changes): pack + push, and set
  the GitHub secret from the local key file when ``gh`` is available.
- ``pull``  (cloud runner): fetch the branch, decrypt into ``data/``.
- ``push``  (cloud runner): pack the post-scan ``data/`` and force-push.

Usage:
    python tools/cloud_data.py seed [--dispatch]
    python tools/cloud_data.py pull --data data
    python tools/cloud_data.py push --data data [--remote URL] [--require-marker PATH]
    python tools/cloud_data.py pack  --data data --out data.enc [--key-file F]
    python tools/cloud_data.py unpack --in data.enc --data data [--key-file F]
"""
import argparse, hashlib, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, zipfile
from datetime import datetime, timezone
from pathlib import Path

BRANCH = "cloud-data"
KEY_ENV = "JOBPILOT_DATA_KEY"
EXCLUDE_NAMES = {"jobpilot.lock", "cloud-data.key", "data.enc", ".cloud-sync-ok"}
EXCLUDE_SUFFIXES = (".log", "-wal", "-shm")


def _fernet(key_b):
    from cryptography.fernet import Fernet
    return Fernet(key_b)


def resolve_key(args):
    """Key from --key-env value, else --key-file, else local data/cloud-data.key."""
    env_name = getattr(args, "key_env", KEY_ENV)
    if os.environ.get(env_name):
        return os.environ[env_name].encode()
    kf = getattr(args, "key_file", None) or str(Path(args.data) / "cloud-data.key")
    p = Path(kf)
    if p.exists():
        return p.read_bytes().strip()
    return None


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
    """Consistent SQLite snapshot via the backup API (safe while app runs)."""
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        buf = io.BytesIO()
        dst = sqlite3.connect(":memory:")
        try:
            src.backup(dst)
            snap = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
            snap.close()
            dst2 = sqlite3.connect(snap.name)
            try:
                dst.backup(dst2); dst2.commit()
            finally:
                dst2.close()
            data = Path(snap.name).read_bytes()
            os.unlink(snap.name)
            return data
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
            arc = rel.as_posix()
            if arc == "jobpilot.db":
                z.writestr(arc, _db_snapshot_bytes(p))  # consistent, WAL-safe
            else:
                z.write(p, arc)
            files += 1
    plain = buf.getvalue()
    enc = _fernet(key).encrypt(plain)
    Path(out_path).write_bytes(enc)
    meta = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": files, "zip_bytes": len(plain), "enc_bytes": len(enc),
            "zip_sha256": hashlib.sha256(plain).hexdigest()}
    return meta


def unpack(enc_path, data_dir, key):
    data_dir = Path(data_dir)
    plain = _fernet(key).decrypt(Path(enc_path).read_bytes())
    if data_dir.exists():
        for child in data_dir.iterdir():  # dispose of restored/fresh state first
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    data_dir.mkdir(parents=True, exist_ok=True)
    files = 0
    with zipfile.ZipFile(io.BytesIO(plain)) as z:
        for name in z.namelist():
            target = (data_dir / name).resolve()
            base = data_dir.resolve()
            if not str(target).startswith(str(base) + os.sep) and target != base:
                raise SystemExit(f"unsafe path in bundle: {name}")
            if name.endswith("/"):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
            files += 1
    return {"files": files, "zip_bytes": len(plain)}


def _run(cmd, binary=False, **kw):
    if binary:
        return subprocess.run(cmd, capture_output=True, **kw)
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def _sanitize(text, token=""):
    return text.replace(token, "***") if token else text


def push_bundle(enc_path, meta, remote=None, branch=BRANCH, token=None):
    """Force-push data.enc+meta.json as the single commit of `branch`."""
    work = Path(tempfile.mkdtemp(prefix="cloud-data-push-"))
    try:
        shutil.copy(enc_path, work / "data.enc")
        (work / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        for cmd in (["git", "init", "-q"], ["git", "config", "user.email", "cloud-run@jobpilot.local"],
                    ["git", "config", "user.name", "JobPilot cloud data"],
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
        r = _run(["git", "push", "-q", "--force", push_url, f"HEAD:{branch}"], cwd=work)
        if r.returncode != 0 and not tok and "github.com" in url:
            # Local fallback: one-time token from the gh CLI (never printed).
            t = _run(["gh", "auth", "token"])
            if t.returncode == 0 and t.stdout.strip():
                tok = t.stdout.strip()
                push_url = url.replace("https://", f"https://x-access-token:{tok}@", 1) \
                    if url.startswith("https://") else url
                r = _run(["git", "push", "-q", "--force", push_url, f"HEAD:{branch}"], cwd=work)
        if r.returncode != 0:
            raise SystemExit(f"git push to {branch} failed: {_sanitize((r.stderr or r.stdout).strip(), tok)}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_pack(args):
    key = resolve_key(args) or ensure_local_key(args.data)[0]
    meta = pack(args.data, args.out, key)
    print(json.dumps({"packed": str(args.out), **meta}))
    return 0


def cmd_unpack(args):
    key = resolve_key(args)
    if not key:
        print(f"::error::{KEY_ENV} is not set and no key file found — cannot decrypt", file=sys.stderr)
        return 3
    print(json.dumps({"unpacked": unpack(args.infile, args.data, key)}))
    return 0


def cmd_pull(args):
    """Cloud runner: fetch `cloud-data` branch and unpack. Exit 0 + marker on
    success or on a confirmed missing branch (fresh start); exit 3 on a
    decrypt failure (marker withheld so `push` refuses to overwrite)."""
    key = resolve_key(args)
    if not key:
        print(f"::warning::{KEY_ENV} secret is not set — run with empty/fresh data. "
              "Seed it first: double-click 'Seed Cloud Data.bat' on your PC.", file=sys.stderr)
        return 0
    r = _run(["git", "fetch", "-q", "--no-tags", "--depth=1", "origin", BRANCH])
    marker = Path(getattr(args, "marker", ".cloud-sync-ok"))
    if r.returncode != 0:
        print(f"::warning::no '{BRANCH}' branch yet (or fetch failed) — starting fresh. "
              "Seed from your PC with 'Seed Cloud Data.bat'.", file=sys.stderr)
        marker.write_text("fresh\n", encoding="utf-8")
        return 0
    show = _run(["git", "show", "FETCH_HEAD:data.enc"], binary=True)
    if show.returncode != 0 or not show.stdout:
        print("::warning::cloud-data branch has no data.enc — starting fresh.", file=sys.stderr)
        marker.write_text("fresh\n", encoding="utf-8")
        return 0
    tmp = Path(tempfile.mktemp(suffix=".enc"))
    tmp.write_bytes(show.stdout)
    try:
        info = unpack(tmp, args.data, key)
    except Exception as e:  # wrong key etc. — never overwrite the good bundle
        print(f"::error::decrypting cloud data failed ({type(e).__name__}) — refusing to sync", file=sys.stderr)
        return 3
    finally:
        tmp.unlink(missing_ok=True)
    marker.write_text(f"restored {datetime.now(timezone.utc).isoformat()}\n", encoding="utf-8")
    print(json.dumps({"restored": info}))
    return 0


def cmd_push(args):
    marker = getattr(args, "require_marker", None)
    if marker and not Path(marker).exists():
        print(f"::warning::marker {marker} missing (restore did not succeed) — skipping save "
              "so a fresh/empty database never overwrites the cloud bundle.", file=sys.stderr)
        return 0
    key = resolve_key(args)
    if not key:
        print(f"::warning::{KEY_ENV} not set — cannot save cloud data.", file=sys.stderr)
        return 0
    tmp = Path(tempfile.mktemp(suffix=".enc"))
    try:
        meta = pack(args.data, tmp, key)
        meta["source"] = os.environ.get("JOBPILOT_CLOUD_SOURCE", "scheduled-run")
        push_bundle(tmp, meta, remote=getattr(args, "remote", None))
    finally:
        tmp.unlink(missing_ok=True)
    print(json.dumps({"pushed": True, "branch": BRANCH, **meta}))
    return 0


def cmd_seed(args):
    """Local one-time (or after-settings-change) seed: key + secret + pack + push."""
    key, created = ensure_local_key(args.data)
    print(f"cloud-data key: {'created' if created else 'reusing'} {Path(args.data) / 'cloud-data.key'} (source data: {args.data})")
    # Publish the key to GitHub Actions secrets (value never printed).
    t = _run(["gh", "secret", "set", KEY_ENV, "--body", key.decode()])
    if t.returncode == 0:
        print(f"GitHub secret {KEY_ENV} set ✓")
    else:
        print(f"WARNING: could not set the GitHub secret via gh ({_sanitize(t.stderr.strip(), key.decode())}). "
              f"Set it manually:  gh secret set {KEY_ENV} --body \"$(Get-Content {args.data}/cloud-data.key)\"")
    tmp = Path(tempfile.mktemp(suffix=".enc"))
    try:
        meta = pack(args.data, tmp, key)
        meta["source"] = "local-seed"
        push_bundle(tmp, meta)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"Encrypted bundle pushed to '{BRANCH}' branch ✓ ({meta['files']} files, {meta['enc_bytes']} bytes)")
    if getattr(args, "dispatch", False):
        d = _run(["gh", "workflow", "run", "jobpilot-agent.yml"])
        print("Scheduled cloud run dispatched ✓ — watch it with: gh run watch" if d.returncode == 0
              else f"WARNING: dispatch failed ({_sanitize(d.stderr.strip(), key.decode())}) — run it from the Actions tab.")
    return 0


def main(argv=None):
    try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
    ap = argparse.ArgumentParser(description="Encrypted cloud-data sync for scheduled runs")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--data", default="data")
        p.add_argument("--key-env", default=KEY_ENV)
        p.add_argument("--key-file", default=None)

    p = sub.add_parser("pack"); common(p); p.add_argument("--out", required=True); p.set_defaults(fn=cmd_pack)
    p = sub.add_parser("unpack"); common(p); p.add_argument("--in", dest="infile", required=True); p.set_defaults(fn=cmd_unpack)
    p = sub.add_parser("pull"); common(p); p.add_argument("--marker", default=".cloud-sync-ok"); p.set_defaults(fn=cmd_pull)
    p = sub.add_parser("push"); common(p); p.add_argument("--remote", default=None)
    p.add_argument("--require-marker", default=None); p.set_defaults(fn=cmd_push)
    p = sub.add_parser("seed"); common(p); p.add_argument("--dispatch", action="store_true"); p.set_defaults(fn=cmd_seed)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
