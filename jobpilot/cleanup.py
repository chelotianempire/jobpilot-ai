"""Artifact auto-cleaner: build caches, old installers, partial downloads,
orphan generated drafts and oversized logs — never user data (database,
account, vault originals, settings, applied jobs' records stay untouched).

Runs automatically at most once a day from the agent's scan cycle, and on
demand via Settings → App updates → "Clean up old files".
"""
import shutil, sys
from pathlib import Path

from . import db


def default_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _size(p):
    try:
        if p.is_dir():
            return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        return p.stat().st_size
    except Exception:
        return 0


def _remove(p, dry_run, stats):
    stats["items"] += 1
    stats["bytes"] += _size(p)
    if dry_run:
        return
    try:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
    except Exception:
        pass


def cleanup_artifacts(root=None, data_dir=None, keep_releases=1, dry_run=False, include_build=True):
    """Remove build/update artefacts. Returns {items, bytes, details[]}."""
    root = Path(root) if root else default_root()
    data_dir = Path(data_dir) if data_dir else Path(db.DATA_DIR)
    stats = {"items": 0, "bytes": 0, "details": []}

    # --- dev/build artefacts in the project (or install) root ---
    for name in (("build", "__pycache__") if include_build else ("__pycache__",)):
        p = root / name
        if p.exists():
            _remove(p, dry_run, stats); stats["details"].append(str(p))
    pkg_cache = root / "jobpilot" / "__pycache__"
    if pkg_cache.exists():
        _remove(pkg_cache, dry_run, stats); stats["details"].append(str(pkg_cache))

    # --- old release installers: keep only the newest few Setup.exe ---
    rel = root / "release"
    if rel.is_dir():
        try:
            exes = sorted(rel.glob("JobPilotAI-*-Setup.exe"),
                          key=lambda x: x.stat().st_mtime, reverse=True)
        except Exception:
            exes = []
        for old in exes[max(0, keep_releases):]:
            _remove(old, dry_run, stats); stats["details"].append(str(old))
        for old in rel.glob("*.exe.download"):
            _remove(old, dry_run, stats); stats["details"].append(str(old))

    # --- downloaded-update artefacts in the data dir ---
    upd = data_dir / "updates"
    if upd.is_dir():
        exes = []
        try:
            exes = sorted(upd.glob("*.exe"), key=lambda x: x.stat().st_mtime, reverse=True)
        except Exception:
            pass
        for old in exes[max(0, keep_releases):]:
            _remove(old, dry_run, stats); stats["details"].append(str(old))
        for old in upd.glob("*.download"):
            _remove(old, dry_run, stats); stats["details"].append(str(old))

    # --- orphan generated drafts (application deleted/no longer exists) ---
    gen = data_dir / "generated"
    if gen.is_dir():
        try:
            live_ids = {r["id"] for r in db.rows("SELECT id FROM applications")}
        except Exception:
            live_ids = None
        if live_ids is not None:
            for f in gen.glob("*.txt"):
                if f.stem not in live_ids:
                    _remove(f, dry_run, stats); stats["details"].append(str(f))

    # --- oversized logs: keep only the tail ---
    for log in list(data_dir.glob("*.log")):
        try:
            if log.stat().st_size > 2 * 1024 * 1024:
                stats["items"] += 1
                data = log.read_bytes()[-512 * 1024:]
                stats["bytes"] += log.stat().st_size - len(data)
                if not dry_run:
                    log.write_bytes(data)
                stats["details"].append(str(log) + " (trimmed)")
        except Exception:
            pass
    return stats


def maybe_cleanup():
    """Daily-throttled cleanup used by the agent loop. Returns stats or None."""
    try:
        from datetime import datetime, timedelta, timezone
        s = db.get_settings()
        raw = (s.get("last_cleanup_at") or "").strip()
        if raw:
            try:
                last = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if datetime.now(timezone.utc) - last < timedelta(hours=20):
                    return None
            except Exception:
                pass
        # Never delete a project build/ mid-build in dev runs; installed apps have no build dir anyway
        stats = cleanup_artifacts(include_build=getattr(sys, "frozen", False))
        db.set_settings({"last_cleanup_at": datetime.now(timezone.utc).isoformat()})
        if stats["items"]:
            db.log_activity("agent", "Auto-cleanup",
                            f"Removed {stats['items']} artefact(s), freed ~{stats['bytes'] / 1048576:.1f} MB.")
        return stats
    except Exception:
        return None
