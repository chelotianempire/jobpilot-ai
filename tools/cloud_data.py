#!/usr/bin/env python3
"""Encrypted cloud-data sync CLI for the scheduled GitHub Actions runs.

Thin CLI wrapper around `jobpilot/clouddata.py` (the shared bundle logic
also used in-app by Cloud Hub sync). Behaviour is unchanged:

- The branch on GitHub only ever holds ciphertext (`data.enc`) + a tiny
  plaintext `meta.json` (timestamps/sizes — no profile, no credentials).
- The Fernet key lives ONLY in the `JOBPILOT_DATA_KEY` GitHub secret and,
  locally, in `data/cloud-data.key` (git-ignored).

Usage:
    python tools/cloud_data.py seed [--dispatch]
    python tools/cloud_data.py pull --data data
    python tools/cloud_data.py push --data data [--remote URL] [--require-marker PATH]
    python tools/cloud_data.py pack  --data data --out data.enc [--key-file F]
    python tools/cloud_data.py unpack --in data.enc --data data [--key-file F]
"""
import argparse, json, os, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jobpilot import clouddata as _cd

BRANCH = _cd.BRANCH
KEY_ENV = _cd.KEY_ENV
EXCLUDE_NAMES = _cd.EXCLUDE_NAMES
EXCLUDE_SUFFIXES = _cd.EXCLUDE_SUFFIXES


def resolve_key(args):
    return _cd.resolve_key_bytes(args.data, getattr(args, "key_file", None), getattr(args, "key_env", KEY_ENV))


def ensure_local_key(data_dir):
    return _cd.ensure_local_key(data_dir)


def pack(data_dir, out_path, key):
    return _cd.pack(data_dir, out_path, key)


def unpack(enc_path, data_dir, key):
    return _cd.unpack(enc_path, data_dir, key)


def _run(cmd, binary=False, **kw):
    return _cd._run(cmd, binary=binary, **kw)


def _sanitize(text, token=""):
    return _cd._sanitize(text, token)


def push_bundle(enc_path, meta, remote=None, branch=BRANCH, token=None):
    return _cd.push_bundle(enc_path, meta, remote=remote, branch=branch, token=token)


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
    marker = Path(getattr(args, "marker", ".cloud-sync-ok"))
    try:
        status, info = _cd.pull_bundle(args.data, key, repo_cwd=Path.cwd())
    except RuntimeError as e:
        print(f"::error::restoring cloud data failed ({e}) - refusing to sync", file=sys.stderr)
        return 3
    if status == "fresh":
        print(f"::warning::no '{BRANCH}' branch yet (or fetch failed) — starting fresh. "
              "Seed from your PC with 'Seed Cloud Data.bat'.", file=sys.stderr)
        marker.write_text("fresh\n", encoding="utf-8")
        return 0
    marker.write_text(f"restored {datetime.now(timezone.utc).isoformat()}\n", encoding="utf-8")
    print(json.dumps({"restored": info}))
    return 0


def cmd_push(args):
    # A skipped save must be LOUD: exit 0 here made whole scheduled runs
    # look green while their results silently vanished (no bundle save
    # since the last good run, discovered only from meta timestamps).
    # The marker/key still guard against overwriting the good bundle
    # with an empty database — they just fail the step visibly now.
    marker = getattr(args, "require_marker", None)
    if marker and not Path(marker).exists():
        print(f"::error::marker {marker} missing (restore did not succeed) — refusing to save "
              "so a fresh/empty database never overwrites the cloud bundle; "
              "this run's work was NOT saved.", file=sys.stderr)
        return 4
    key = resolve_key(args)
    if not key:
        print(f"::error::{KEY_ENV} not set — cannot save cloud data; this run's work was NOT saved. "
              "Seed it first: double-click 'Seed Cloud Data.bat' on your PC.", file=sys.stderr)
        return 4
    import tempfile
    tmp = Path(tempfile.mktemp(suffix=".enc"))
    try:
        meta = pack(args.data, tmp, key)
        meta["source"] = os.environ.get("JOBPILOT_CLOUD_SOURCE", "scheduled-run")
        push_bundle(tmp, meta, remote=getattr(args, "remote", None))
    finally:
        tmp.unlink(missing_ok=True)
    print(json.dumps({"pushed": True, "branch": BRANCH, **meta}))
    return 0


def _bundle_active_profile(data_dir):
    """active_profile_id recorded in a data dir's DB ('' when unset/absent)."""
    import sqlite3
    p = Path(data_dir) / "jobpilot.db"
    if not p.exists():
        return ""
    try:
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        r = c.execute("SELECT v FROM settings WHERE k='active_profile_id'").fetchone()
        c.close()
        return str(r[0]).strip() if r and r[0] else ""
    except Exception:
        return ""


def cmd_seed(args):
    """Local one-time (or after-settings-change) seed: key + secret + pack + push."""
    _active = _bundle_active_profile(args.data)
    if _active and _active != "main":
        # The bundle's profile id=1 mirror + active_profile_id decide WHO the
        # scheduled cloud runs draft/send as. Seeding another person's active
        # DB would make the cloud executor that person — refuse; switch to
        # main in the app first (in-app sync_up enforces the same rule).
        print(f"::error::active profile is '{_active}', not 'main' — switch to the main "
              "profile in the app before seeding, so the cloud bundle is main's profile, "
              "never another person's.", file=sys.stderr)
        return 2
    key, created = ensure_local_key(args.data)
    print(f"cloud-data key: {'created' if created else 'reusing'} {Path(args.data) / 'cloud-data.key'} (source data: {args.data})")
    t = _run(["gh", "secret", "set", KEY_ENV, "--body", key.decode()])
    if t.returncode == 0:
        print(f"GitHub secret {KEY_ENV} set ✓")
    else:
        print(f"WARNING: could not set the GitHub secret via gh ({_sanitize(t.stderr.strip(), key.decode())}). "
              f"Set it manually:  gh secret set {KEY_ENV} --body \"$(Get-Content {args.data}/cloud-data.key)\"")
    import tempfile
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
