"""Linked machines — admin inspection of ANOTHER JobPilot install.

This machine's admin registers a remote machine (its tunnel/LAN URL + the
remote admin's inspector token) and JobPilot fetches a READ-ONLY diagnostic
summary from GET /api/admin/summary on that machine: agent/scan health,
performance counts, blockers, readiness (email/AI/tunnel) and recent
activity — enough to see how the other machine is performing and what to
fix, without its account password. The same token also runs the remote
admin actions (POST /api/admin/action: scan/rescore, agent pause/start,
tunnel start/stop, update check, silent upgrade install) so the inspector
can fix and upgrade that machine without physical access — but it can
never send mail, change settings, or read documents/credentials.

Token model (admin-only both ways):
  - Each machine generates its own inspector token locally (plaintext shown
    once; only its SHA-256 hash is stored in settings.admin_token_hash).
  - The inspector stores the remote plaintext token in settings
    .linked_accounts, which credstore encrypts at rest and _pub_settings
    never exposes.
The summary endpoint itself is GET-only and read-only by construction
(see api._admin_summary); mutations exist only as the explicit admin
actions above, each logged on the target machine.
"""
import hashlib, hmac, json, secrets, urllib.error, urllib.request
from urllib.parse import urlparse

from . import db

TOKEN_HEADER = "X-JobPilot-Admin-Token"
SUMMARY_PATH = "/api/admin/summary"
_TIMEOUT = 12


# -- this machine's inspector (admin) token ------------------------------------
def hash_token(token):
    return hashlib.sha256((token or "").encode()).hexdigest()

def generate_admin_token():
    """Mint a fresh inspector token for THIS machine; returns the plaintext
    (shown once). Any previous token stops working immediately."""
    tok = secrets.token_urlsafe(32)
    db.set_settings({"admin_token_hash": hash_token(tok)})
    return tok

def revoke_admin_token():
    db.set_settings({"admin_token_hash": ""})

def has_admin_token():
    return bool(db.get_settings().get("admin_token_hash"))

def verify_admin_token(token):
    stored = (db.get_settings().get("admin_token_hash") or "").strip()
    if not stored or not token:
        return False
    return hmac.compare_digest(hash_token(token), stored)


# -- linked account registry -----------------------------------------------------
def _load_accounts():
    try:
        raw = json.loads(db.get_settings().get("linked_accounts") or "[]")
    except Exception:
        raw = []
    out = []
    if isinstance(raw, list):
        for e in raw:
            if isinstance(e, dict) and e.get("url"):
                out.append({"id": str(e.get("id") or ""), "name": str(e.get("name") or ""),
                            "url": str(e.get("url") or "").rstrip("/"),
                            "token": str(e.get("token") or "")})
    return out

def _save_accounts(accounts):
    db.set_settings({"linked_accounts": json.dumps(accounts)})

def public_from_raw(raw):
    """Token-free view of a linked_accounts setting value (for _pub_settings)."""
    try:
        items = json.loads(raw or "[]")
    except Exception:
        items = []
    out = []
    if isinstance(items, list):
        for e in items:
            if isinstance(e, dict) and e.get("url"):
                out.append({"id": str(e.get("id") or ""), "name": str(e.get("name") or ""),
                            "url": str(e.get("url") or "").rstrip("/"),
                            "has_token": bool(e.get("token"))})
    return out

def _cache():
    try:
        c = json.loads(db.get_settings().get("linked_cache") or "{}")
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}

def _save_cache(cache):
    db.set_settings({"linked_cache": json.dumps(cache)})

def _public(entry, cache):
    c = cache.get(entry["id"]) or {}
    return {"id": entry["id"], "name": entry["name"] or entry["url"],
            "url": entry["url"], "has_token": bool(entry.get("token")),
            "cached": c or None}

def list_accounts():
    """Public accounts (no tokens) merged with their last-fetch cache."""
    cache = _cache()
    return [_public(e, cache) for e in _load_accounts()]

def _validate_url(url):
    u = (url or "").strip().rstrip("/")
    p = urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ValueError("enter a full address like https://name.circles.co.ke or http://192.168.1.20:8765")
    return u

def add_account(name, url, token):
    url = _validate_url(url)
    token = (token or "").strip()
    if not token:
        raise ValueError("the remote machine's inspector token is required (generate it there under Settings → Linked machines)")
    accounts = _load_accounts()
    entry = next((e for e in accounts if e["url"] == url), None)
    if entry:
        entry["name"] = (name or "").strip() or entry["name"]
        entry["token"] = token
    else:
        entry = {"id": db.new_id(), "name": (name or "").strip() or urlparse(url).netloc,
                 "url": url, "token": token}
        accounts.append(entry)
    _save_accounts(accounts)
    return entry

def remove_account(aid):
    accounts = [e for e in _load_accounts() if e["id"] != aid]
    _save_accounts(accounts)
    cache = _cache(); cache.pop(aid, None); _save_cache(cache)

def get_account(aid):
    return next((e for e in _load_accounts() if e["id"] == aid), None)


# -- remote fetch ------------------------------------------------------------------
def _http_get(url, token, timeout=_TIMEOUT):
    req = urllib.request.Request(url, headers={TOKEN_HEADER: token,
                                               "User-Agent": "JobPilotAI-AdminInspect/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))

def fetch_summary(entry, timeout=_TIMEOUT):
    """Fetch + validate one remote machine's admin summary. Raises RuntimeError
    with a plain-language reason (offline / wrong token / not JobPilot)."""
    url = entry["url"].rstrip("/") + SUMMARY_PATH
    try:
        data = _http_get(url, entry.get("token") or "", timeout)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise RuntimeError(f"HTTP {e.code} — inspector token rejected (regenerate it on that machine under Settings → Linked machines)")
        raise RuntimeError(f"HTTP {e.code} — the linked machine/tunnel is unreachable right now (its PC or tunnel may be off)")
    except urllib.error.URLError as e:
        raise RuntimeError(f"offline/unreachable: {e.reason}")
    except Exception as e:
        raise RuntimeError(f"{type(e).__name__}: {e}")
    if not isinstance(data, dict) or data.get("kind") != "jobpilot-admin-summary":
        raise RuntimeError("that address answered, but it is not a JobPilot admin summary (wrong URL?)")
    return data

def _http_post(url, token, payload, timeout=_TIMEOUT):
    body = json.dumps(payload or {}).encode()
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={TOKEN_HEADER: token, "X-JobPilot": "1",
                                          "Content-Type": "application/json",
                                          "User-Agent": "JobPilotAI-AdminInspect/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))

def post_action(entry, action, extra=None, timeout=_TIMEOUT):
    """Run one remote admin action on a linked machine (scan/rescore/agent/
    tunnel/update) using its inspector token — fixing or upgrading that
    machine without anyone physically going to it. Raises RuntimeError with
    the remote machine's own error message when it refuses/fails."""
    url = entry["url"].rstrip("/") + "/api/admin/action"
    payload = {"action": action}
    payload.update(extra or {})
    try:
        data = _http_post(url, entry.get("token") or "", payload, timeout)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8", errors="replace")).get("error", "")
        except Exception:
            detail = ""
        if e.code in (401, 403):
            raise RuntimeError("inspector token rejected by that machine (regenerate it there under Settings → Linked machines)")
        raise RuntimeError(f"HTTP {e.code}: {detail or 'action failed on the linked machine'}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"offline/unreachable: {e.reason}")
    except Exception as e:
        raise RuntimeError(f"{type(e).__name__}: {e}")
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(str(data["error"])[:400])
    return data if isinstance(data, dict) else {"result": data}

def refresh_account(aid, timeout=_TIMEOUT):
    entry = get_account(aid)
    if not entry:
        raise ValueError("linked account not found")
    cache = _cache()
    try:
        summary = fetch_summary(entry, timeout)
        cache[aid] = {"at": db.now_iso(), "ok": True, "summary": summary}
    except Exception as e:
        cache[aid] = {"at": db.now_iso(), "ok": False, "error": str(e)[:400]}
    _save_cache(cache)
    return _public(entry, cache)

def refresh_all(timeout=_TIMEOUT):
    return [refresh_account(e["id"], timeout) for e in _load_accounts()]
