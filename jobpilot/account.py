"""Local account: name/email/avatar + PBKDF2-hashed password + optional lock.
Stored in data/account.json (next to the SQLite DB). Recovery when locked
out: stop the app and delete data\\account.json — your SQLite profile data
is kept, the setup wizard will run again to create a new account."""
import base64, hashlib, json, os, secrets
from pathlib import Path

from . import db

def _path():
    return Path(db.DATA_DIR) / "account.json"

def _load():
    p = _path()
    if p.exists():
        try: return json.loads(p.read_text(encoding="utf-8"))
        except Exception: return {}
    return {}

def _save(a):
    p = _path(); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(a, ensure_ascii=False, indent=1), encoding="utf-8")

def _hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    # Ignore surrounding whitespace so a pasted trailing space/newline
    # can't cause a spurious "wrong password".
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").strip().encode(), bytes.fromhex(salt), 240_000)
    return salt, dk.hex()

def public():
    a = _load()
    return {"name": a.get("name",""), "email": a.get("email",""),
            "has_password": bool(a.get("password_hash")), "require_lock": bool(a.get("require_lock")),
            "lock_enforced": locked(), "server_exposed": server_exposed(),
            "has_avatar": bool(a.get("avatar")), "setup_complete": bool(a.get("setup_complete")),
            "avatar_name": a.get("avatar","")}

def server_exposed():
    """True when the app binds a non-loopback interface (Docker/PaaS default
    JOBPILOT_HOST=0.0.0.0, reached via LAN/VPS/Cloudflare Tunnel hostname).
    On such a deployment anyone who can reach the URL could otherwise use
    the app — the account password must protect it regardless of the local
    'Require password' checkbox."""
    host = (os.environ.get("JOBPILOT_HOST") or "").strip().lower()
    return host not in ("", "127.0.0.1", "localhost", "::1")

def locked():
    a = _load()
    if not a.get("password_hash"): return False
    return bool(a.get("require_lock") or server_exposed())

def update(name=None, email=None, password=None, require_lock=None, setup_complete=None):
    a = _load()
    if name is not None: a["name"] = (name or "").strip()[:120]
    if email is not None: a["email"] = (email or "").strip()[:200]
    if require_lock is not None: a["require_lock"] = bool(require_lock)
    if setup_complete is not None: a["setup_complete"] = bool(setup_complete)
    if password:
        salt, h = _hash(password)
        a["password_salt"], a["password_hash"] = salt, h
    _save(a)
    return public()

def verify(password):
    a = _load()
    if not a.get("password_hash"): return False
    _salt, h = _hash(password or "", a.get("password_salt",""))
    return secrets.compare_digest(h, a["password_hash"])

def _sniff_ext(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n": return ".png"
    if data[:3] == b"\xff\xd8\xff": return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP": return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"): return ".gif"
    return None

def set_avatar(filename, data):
    # Trust the bytes, not the filename (phones may save .heic/.jpg mismatches)
    ext = _sniff_ext(data) or Path(filename or "").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif"): ext = ".png"
    dest = Path(db.DATA_DIR) / f"avatar{ext}"
    dest.write_bytes(data)
    a = _load(); a["avatar"] = dest.name; _save(a)
    return dest

def avatar_file():
    a = _load()
    name = a.get("avatar") or ""
    if not name: return None
    p = Path(db.DATA_DIR) / name
    return p if p.exists() else None

def decode_b64(s, max_bytes=25*1024*1024):
    data = base64.b64decode(s or "", validate=False)
    if len(data) > max_bytes: raise ValueError("avatar too large (max 25 MB — the app resizes large photos automatically)")
    return data
