#!/usr/bin/env python3
"""Pull the latest encrypted cloud bundle back into a LOCAL data folder.

For the GitHub-Actions-as-executor setup: the scheduled runs keep advancing
the bundle on the `cloud-data` branch while this PC is off. Before editing
settings/profile on this PC (and re-seeding), sync back so local changes
never overwrite newer cloud state (sent applications, inbox replies).

Safety: backs up the current data folder next to it as
`data-backup-<timestamp>` first, preserves `cloud-data.key` across the
unpack (the bundle deliberately excludes it), and refuses to run while a
JobPilot app is answering on the local port (files would be replaced
under a running process).

Usage:  python tools/local_pull.py [--data DIR]
"""
import argparse, os, shutil, sys, tempfile, time, urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud_data


def app_running(port=8765):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def main():
    try: sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
    ap = argparse.ArgumentParser(description="Sync cloud bundle back to this PC's data folder")
    ap.add_argument("--data", default="data")
    args = ap.parse_args()
    data = Path(args.data)
    key_file = data / "cloud-data.key"
    key_bytes = key_file.read_bytes().strip() if key_file.exists() else None
    if not key_bytes and not os.environ.get(cloud_data.KEY_ENV):
        print(f"no cloud-data.key in {data} and {cloud_data.KEY_ENV} unset — run Seed Cloud Data first", file=sys.stderr)
        return 2
    if app_running():
        print("JobPilot is running on this PC — quit it first, then re-run (sync replaces data files).", file=sys.stderr)
        return 2
    if data.is_dir():
        backup = data.parent / f"{data.name}-backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        shutil.copytree(data, backup, ignore=shutil.ignore_patterns("*.db-wal", "*.db-shm", "jobpilot.lock"))
        print(f"backup of previous local data: {backup}")
    if key_bytes:
        os.environ[cloud_data.KEY_ENV] = key_bytes.decode()
    marker = Path(tempfile.mktemp(suffix=".sync-ok"))
    rc = cloud_data.cmd_pull(argparse.Namespace(data=str(data), key_env=cloud_data.KEY_ENV,
                                                key_file=None, marker=str(marker)))
    try: marker.unlink(missing_ok=True)
    except Exception: pass
    if rc != 0:
        print("pull failed (see above) — your backup folder is untouched; restore it if needed.", file=sys.stderr)
        return rc
    if key_bytes:  # unpack wipes the folder; the bundle excludes the key by design
        data.mkdir(parents=True, exist_ok=True)
        key_file.write_bytes(key_bytes)
        try: os.chmod(key_file, 0o600)
        except Exception: pass
    # Local executor is OFF in Actions-as-executor mode: the cloud runs are the
    # only scanner/sender; this PC is for viewing/editing settings + re-seeding.
    os.environ["JOBPILOT_DATA_DIR"] = str(data.resolve())
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from jobpilot import db, mailer
    db.connect()
    db.set_settings({"agent_enabled": "false"})
    s = db.get_settings()
    print(f"synced ✓ SMTP ready: {mailer.smtp_ready(s)} | local agent: paused (cloud runs execute) | "
          f"jobs: {db.row('SELECT COUNT(*) c FROM jobs')['c']} | applications: {db.row('SELECT COUNT(*) c FROM applications')['c']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
