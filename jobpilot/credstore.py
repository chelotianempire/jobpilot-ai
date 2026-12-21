"""Encryption at rest for stored credentials (SMTP/IMAP passwords, AI keys).

Secrets in the settings table are stored as ``enc:v1:<fernet-token>`` using a
Fernet key kept in ``data/secret.key`` next to the database. This protects the
SQLite file on its own (the realistic leak: copying/sharing jobpilot.db);
the whole ``data/`` folder must still be treated as private, exactly as
before. If ``cryptography`` is unavailable the app degrades to the previous
plaintext storage instead of failing. Existing databases are migrated
automatically on connect (see db.init_schema).
"""
import json, os
from pathlib import Path

PREFIX = "enc:v1:"
SECRET_KEYS = {"smtp_pass", "imap_pass", "ai_api_key",
               "gmail_client_secret", "gmail_refresh_token", "ocr_space_key",
               "github_token", "serpapi_key", "adzuna_app_id", "adzuna_app_key"}
POOL_KEY = "ai_models_pool"

_cache = {}


def available():
    try:
        import cryptography.fernet  # noqa: F401
        return True
    except Exception:
        return False


def _fernet(data_dir):
    """Fernet instance for this data dir (key file created on first use)."""
    key_path = Path(data_dir) / "secret.key"
    cache_key = str(key_path)
    if cache_key in _cache:
        return _cache[cache_key]
    from cryptography.fernet import Fernet
    if key_path.exists():
        f = Fernet(key_path.read_bytes().strip())
    else:
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_bytes(Fernet.generate_key())
        f = Fernet(key_path.read_bytes().strip())
        try: os.chmod(key_path, 0o600)
        except Exception: pass
    _cache[cache_key] = f
    return f


def clear_cache():
    _cache.clear()


def is_encrypted(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def _pool_has_keys(value):
    try:
        pool = json.loads(value or "[]")
    except Exception:
        return False
    return isinstance(pool, list) and any(isinstance(e, dict) and (e.get("api_key") or "")
                                           for e in pool)


def needs_encryption(key, value):
    if not value or is_encrypted(value):
        return False
    if key in SECRET_KEYS:
        return True
    if key == POOL_KEY:
        return _pool_has_keys(value)
    return False


def encrypt_value(data_dir, key, value):
    """Value as it should be stored. Empty/unavailable -> unchanged."""
    if not needs_encryption(key, value) or not available():
        return value
    try:
        token = _fernet(data_dir).encrypt(str(value).encode()).decode()
        return PREFIX + token
    except Exception:
        return value


def decrypt_value(data_dir, key, value):
    """Stored value -> plaintext. Undecryptable (e.g. key file lost) -> ''
    (pool -> '[]') rather than crashing the whole app."""
    if not is_encrypted(value):
        return value
    if not available():
        return "[]" if key == POOL_KEY else ""
    try:
        return _fernet(data_dir).decrypt(value[len(PREFIX):].encode()).decode()
    except Exception:
        return "[]" if key == POOL_KEY else ""
