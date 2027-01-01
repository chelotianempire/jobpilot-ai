"""AI-agent integration — automatic delegation to available models.

The user only *adds models* (a pool of OpenAI-compatible endpoints).
JobPilot then delegates each specialist task to the best available model
by ability, automatically:
  - Generation (application writing) -> strongest writing model
  - Document / Matching / Inbox      -> fastest model (extraction, summaries, classification)
Failures fall through to the next-best available model, then to the
built-in local agents. Prompts contain ONLY confirmed profile facts /
the user's own document text; outputs are shape-validated.
"""
import json, math, re, threading, time, urllib.error, urllib.request

AGENTS = ["generation", "document", "matching", "inbox"]
AGENT_LABELS = {"generation": "Generation Agent", "document": "Document Agent",
                "matching": "Matching Agent", "inbox": "Inbox Agent"}
TASK_REASON = {"generation": "strongest writing model", "document": "fastest extraction model",
               "matching": "fastest summary model", "inbox": "fastest classifier model"}

_STRONG = ["gpt-5", "gpt-4.1", "gpt-4o", "claude-sonnet", "claude-opus", "gemini-2.5-pro",
           "gemini-2.0-pro", "gemini-1.5-pro", "llama-3.3-70b", "llama-3.1-405b",
           "deepseek-chat", "deepseek-r1", "qwen2.5-72b", "qwen3", "mistral-large", "command-r"]
_FAST = ["mini", "flash", "haiku", "lite", "nano", "instant", "turbo", "small",
         "8b", "7b", "3b", "2b", "1b"]


def _is_fast(model):
    m = (model or "").lower()
    return any(w in m for w in _FAST)


def _is_strong(model):
    m = (model or "").lower()
    if _is_fast(m): return False  # gpt-4o-mini contains gpt-4o but is the fast variant
    return any(w in m for w in _STRONG)


def model_score(model, task):
    s = 10
    if task == "generation":
        if _is_strong(model): s += 60
        elif _is_fast(model): s -= 15
        if any(w in (model or "").lower() for w in ["o1", "o3", "reasoner", "thinking"]): s += 20
    else:
        if _is_fast(model): s += 60
        elif _is_strong(model): s -= 5
    return s


def _norm_base_url(base):
    """Normalize a user-pasted provider base URL so key setup doesn't fail
    on formatting: strip a pasted trailing /chat/completions, whitespace,
    and append /v1 when only a bare host was pasted (except DeepSeek, whose
    documented root accepts /chat/completions directly)."""
    b = (base or "").strip()
    if b.lower().endswith("/chat/completions"):
        b = b[: -len("/chat/completions")]
    b = b.rstrip("/")
    try:
        from urllib.parse import urlparse, urlunparse
        u = urlparse(b)
        if u.scheme and u.netloc and u.path in ("", "/") and not (u.hostname or "").endswith("deepseek.com"):
            b = urlunparse((u.scheme, u.netloc, "/v1", "", "", ""))
    except Exception:
        pass
    return b.rstrip("/")


def _norm_entry(e, idx=0):
    return {"id": str(e.get("id") or f"m{idx+1}"),
            "label": str(e.get("label") or e.get("model") or ""),
            "base_url": _norm_base_url(e.get("base_url") or ""),
            "api_key": str(e.get("api_key") or "").strip(),
            "model": str(e.get("model") or "").strip(),
            "enabled": e.get("enabled", True) is not False}


# Preconfigured providers — the user just pastes an API key into a row
# (Ollama needs none). Model IDs are editable in the UI; add more anytime.
PRESETS = [
    {"id": "preset-openrouter", "label": "OpenRouter (free models)", "base_url": "https://openrouter.ai/api/v1", "model": "openrouter/free"},
    {"id": "preset-groq", "label": "Groq (free tier)", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-20b"},
    {"id": "preset-gemini", "label": "Google Gemini (free AI Studio)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-3.5-flash-lite"},
    {"id": "preset-mistral", "label": "Mistral", "base_url": "https://api.mistral.ai/v1", "model": "mistral-small-latest"},
    {"id": "preset-deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
    {"id": "preset-ollama", "label": "Ollama (local, no key)", "base_url": "http://localhost:11434/v1", "model": "llama3.1"},
    {"id": "preset-openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    # Extra free/open models verified against each provider's live /models
    # list + a real generation call (v1.1.31). Same provider key as their
    # siblings — paste once in any row and it propagates to the others.
    {"id": "preset-groq-120b", "label": "Groq — GPT-OSS 120B (free tier)", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b"},
    {"id": "preset-groq-qwen", "label": "Groq — Qwen 3.8 27B (free tier)", "base_url": "https://api.groq.com/openai/v1", "model": "qwen/qwen3.8-27b"},
    {"id": "preset-or-glm", "label": "OpenRouter — GLM 5.3 Free", "base_url": "https://openrouter.ai/api/v1", "model": "z-ai/glm-5.3:free"},
    {"id": "preset-or-gemma", "label": "OpenRouter — Gemma 4 31B Free", "base_url": "https://openrouter.ai/api/v1", "model": "google/gemma-4-31b-it:free"},
    {"id": "preset-or-nemotron", "label": "OpenRouter — Nemotron Lightning Free", "base_url": "https://openrouter.ai/api/v1", "model": "nvidia/nemotron-3.5-lightning:free"},
]

def get_pool(settings):
    """User-added models; synthesised from legacy single-model settings, or
    the preconfigured presets (paste-key rows) when nothing is saved yet."""
    raw = settings.get("ai_models_pool") or "[]"
    try: parsed = json.loads(raw)
    except Exception: parsed = []
    pool = [_norm_entry(e, i) for i, e in enumerate(parsed) if isinstance(e, dict)] if isinstance(parsed, list) else []
    if pool:
        # Append any preconfigured presets not already represented (by id or
        # base+model) so existing installs SEE new free models in Settings
        # without hand-entering URLs. Keyless presets stay unconfigured
        # (rank_pool filters them) until a provider key is pasted once —
        # preserve_pool_keys then propagates it to same-host siblings.
        _have_bm = {(e["base_url"], e["model"]) for e in pool}
        _have_ids = {e["id"] for e in pool}
        for p in PRESETS:
            _pe = _norm_entry({**p, "api_key": "", "enabled": True})
            if (_pe["base_url"], _pe["model"]) not in _have_bm and _pe["id"] not in _have_ids:
                pool.append(_pe)
        return pool
    if (settings.get("ai_api_key") or "").strip() and (settings.get("ai_model") or "").strip():
        return [_norm_entry({"id": "legacy", "label": "Default model",
                             "base_url": settings.get("ai_base_url", ""),
                             "api_key": settings.get("ai_api_key", ""),
                             "model": settings.get("ai_model", "")})]
    return [_norm_entry({**p, "api_key": "", "enabled": True}) for p in PRESETS]


_LOCAL_PROBE_CACHE = {}
def _local_alive(base_url):
    """True if a no-key local server (e.g. Ollama) actually answers."""
    hit = _LOCAL_PROBE_CACHE.get(base_url)
    now = time.time()
    if hit and now - hit[0] < 30: return hit[1]
    ok = False
    root = base_url.rsplit("/v1", 1)[0]
    for url in (base_url.rstrip("/") + "/models", root + "/api/tags"):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200: ok = True; break
        except Exception:
            continue
    _LOCAL_PROBE_CACHE[base_url] = (now, ok)
    return ok

def entry_configured(e):
    if not e.get("enabled"): return False
    if not e.get("base_url") or not e.get("model"): return False
    if e.get("api_key"): return True
    if "localhost" in e["base_url"] or "127.0.0.1" in e["base_url"]:
        return _local_alive(e["base_url"])  # local Ollama etc. — only if actually running
    return False


# Measured per-entry health (latency + consecutive failures), updated by
# chat_auto on every call. Slow/flaky entries are demoted so the pool tries
# whoever actually ANSWERS fast first, ability second.
_ENTRY_HEALTH = {}

def _entry_key(e):
    return f"{e.get('id')}|{e.get('base_url') or ''}|{e.get('model') or ''}"

def _speed_penalty(e):
    """Demotion for slow/unpredictable entries: free router pseudo-models
    (backend unknown, reasoning burn, frequent 429/timeout) and explicit
    reasoning models. Measured failures/slowness add on top."""
    m = (e.get("model") or "").lower(); b = (e.get("base_url") or "").lower()
    pen = 0
    if "openrouter" in b or "/free" in m or m == "openrouter/free":
        pen += 50
    if any(w in m for w in ("o1", "o3", "reasoner", "reasoning", "thinking", "r1")) and "localhost" not in b and "127.0.0.1" not in b:
        pen += 25
    h = _ENTRY_HEALTH.get(_entry_key(e)) or {}
    if h.get("fails"):
        pen += min(40, h["fails"] * 10)
    if (h.get("latency") or 0) > 12:
        pen += 15
    return pen

def rank_pool(settings, task):
    scored = []
    for idx, e in enumerate(get_pool(settings)):
        if entry_configured(e):
            _eff = model_score(e["model"], task) - _speed_penalty(e)
            scored.append((-_eff, _LATENCY_PRIOR(e), idx, e))
    scored.sort(key=lambda t: (t[0], t[1], t[2]))
    return [e for _s, _p, _i, e in scored]

def _LATENCY_PRIOR(e):
    """Coarse speed prior used only as tie-break: measured latency when
    fresh, else provider/model heuristics (Groq/flash/local fast)."""
    h = _ENTRY_HEALTH.get(_entry_key(e)) or {}
    if h.get("latency"):
        return h["latency"]
    m = (e.get("model") or "").lower(); b = (e.get("base_url") or "").lower()
    if "localhost" in b or "127.0.0.1" in b: return 0.5
    if "groq" in b: return 1.0
    if "flash" in m or "haiku" in m: return 1.5
    if "mini" in m or "lite" in m or "nano" in m: return 2.0
    if "deepseek" in b or "mistral" in b: return 3.0
    return 4.0


def pick_model(settings, task):
    ranked = rank_pool(settings, task)
    return ranked[0] if ranked else None


def configured(settings):
    return pick_model(settings, "generation") is not None


def configured_for(settings, agent):
    """Automatic delegation: a specialist uses AI iff any usable model
    exists in the pool — no per-agent configuration needed from the user."""
    return pick_model(settings, agent) is not None


def agent_cfg(settings, agent):
    """(use_ai, model) for compatibility with older callers/logs."""
    entry = pick_model(settings, agent)
    return (entry is not None, entry["model"] if entry else "")


def _strip_think(text):
    """Remove <think>...</think> reasoning blocks (closed or trailing-open)
    so JSON parsers and draft validators only see the answer."""
    if not text: return text or ""
    t = re.sub(r"<think>.*?</think>", "", text, flags=re.I | re.S)
    t = re.sub(r"<think>.*$", "", t, flags=re.I | re.S)
    return t.strip()


def _provider_msg(detail, fallback=""):
    msg = (detail or "").strip()
    try:
        j = json.loads(detail)
        err = j.get("error") if isinstance(j, dict) else None
        if err: msg = err.get("message") if isinstance(err, dict) else str(err)
    except Exception:
        pass
    return msg or fallback


def _is_reasoning_model(model):
    m = (model or "").lower()
    if re.match(r"^o[134](-|$)", m):
        return True
    return any(w in m for w in ("gpt-oss", "reasoner", "reasoning", "thinking", "qwq", "deepseek-r1"))


def chat(settings, system, user, max_tokens=900, timeout=45, model=None, base_url=None, api_key=None, temperature=0.4):
    """POST {base}/chat/completions for one specific endpoint. Raises on error.

    Reasoning models (Groq gpt-oss, o-series, R1…) are sent with low
    reasoning effort where the provider supports it — otherwise they burn
    the whole token budget thinking and return ZERO content with
    finish_reason=length (measured: 1398/1400 reasoning tokens on Groq,
    fixed by reasoning_effort=low -> 27). A length-truncated empty reply
    retries once with doubled budget. Retry policy otherwise: ONLY
    rate-limit signals (429, and transient 503 capacity) retry the same
    model after Retry-After; every other failure fails FAST so chat_auto
    immediately tries the next model."""
    base = _norm_base_url(base_url if base_url is not None else settings.get("ai_base_url"))
    _key = (api_key if api_key is not None else settings.get("ai_api_key", "") or "").strip()
    _model = (model or settings.get("ai_model", "gpt-4o-mini") or "").strip()
    _body = {
        "model": _model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens, "temperature": temperature,
    }
    _reasoning = _is_reasoning_model(_model)
    _effort_applied = False
    if "openrouter.ai" in base:
        # Free/router reasoning models otherwise spend the whole token budget
        # thinking out loud and never emit the answer; low effort keeps them
        # on-task (extraction/small drafts do not need deep reasoning).
        _body["reasoning"] = {"effort": "low"}
        _effort_applied = True
    elif _reasoning and ("groq.com" in base or "openai.com" in base):
        _body["reasoning_effort"] = "low"
        _effort_applied = True
    if _reasoning and not _effort_applied:
        _body["max_tokens"] = max(max_tokens, 2600)
    _headers = {
        "Content-Type": "application/json",
        # Python-urllib's default UA is bot-flagged (e.g. Groq/Cloudflare 403
        # error 1010 before auth is even checked) — always identify the app.
        "User-Agent": "JobPilotAI/1.1 (local job-search agent)",
    }
    if _key:
        _headers["Authorization"] = f"Bearer {_key}"

    def _request_once(_b):
        _data_body = json.dumps(_b).encode()
        for _attempt in range(2):
            req = urllib.request.Request(base + "/chat/completions", data=_data_body, method="POST", headers=_headers)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.loads(r.read().decode("utf-8", "ignore"))
            except urllib.error.HTTPError as e:
                detail = ""
                try: detail = e.read().decode("utf-8", "ignore")
                except Exception: pass
                if e.code in (429, 503) and _attempt == 0:
                    _wait = 4.0 if e.code == 429 else 2.5
                    try:
                        _ra = float(((e.headers or {}).get("Retry-After") or ""))
                        if _ra > 0: _wait = min(20.0, _ra)
                    except Exception:
                        pass
                    time.sleep(_wait); continue
                raise RuntimeError(f"provider HTTP {e.code}: {_provider_msg(detail, e.reason)}"[:300]) from None
            except urllib.error.URLError as e:
                # No same-model retry: chat_auto falls through to the next model.
                raise RuntimeError(f"connection failed: {e.reason}") from None

    def _extract(_data):
        # Provider error payloads (OpenRouter etc.) arrive as a top-level
        # "error" even with HTTP 200 — surface instead of a KeyError.
        if isinstance(_data, dict) and _data.get("error"):
            err = _data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(f"provider error: {msg}"[:300])
        _choices = (_data or {}).get("choices") or []
        if not _choices:
            raise RuntimeError("provider returned no choices: " + json.dumps(_data)[:200])
        _choice = _choices[0] or {}
        _msg = _choice.get("message") or {}
        _content = _msg.get("content")
        if isinstance(_content, list):
            _content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in _content)
        return (_content or ""), _choice.get("finish_reason"), _msg

    data = _request_once(_body)
    content, _finish, message = _extract(data)
    if _finish == "length" and not content:
        # Reasoning burned the whole budget (or output truncated to nothing):
        # retry THIS model once with doubled budget (+low effort if the
        # provider now accepts it) instead of falling back.
        _b2 = dict(_body)
        _b2["max_tokens"] = min(6000, int(_body.get("max_tokens") or max_tokens) * 2)
        if _reasoning and not _effort_applied and ("groq.com" in base or "openai.com" in base):
            _b2["reasoning_effort"] = "low"
        try:
            _c2, _f2, _m2 = _extract(_request_once(_b2))
            if _c2:
                content, _finish, message = _c2, _f2, _m2
        except Exception:
            pass
    if not content:
        content = message.get("reasoning_content") or message.get("reasoning") or ""
    return _strip_think(content or "")


def _models_listed(entry):
    """True/False when {base}/models answers and lists the model, else None
    (endpoint unsupported/unreachable — advisory only, chat decides)."""
    base = entry.get("base_url") or ""
    if not base: return None
    _headers = {"User-Agent": "JobPilotAI/1.1 (local job-search agent)"}
    if (entry.get("api_key") or "").strip():
        _headers["Authorization"] = f"Bearer {entry['api_key'].strip()}"
    try:
        req = urllib.request.Request(base + "/models", headers=_headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        # Some providers prefix ids ("models/gemini-…") — compare normalized.
        ids = [str(m.get("id") or "").removeprefix("models/") for m in (data or {}).get("data") or [] if isinstance(m, dict)]
        _want = str(entry.get("model") or "").removeprefix("models/")
        return _want in ids if ids else None
    except Exception:
        return None


def test_connection(settings, entry=None):
    """Setup/test validation for one entry (or the best ranked pool entry):
    a reasoning-aware chat ping plus an advisory /models listing check.
    Returns {ok, model, reply, model_listed}; raises the provider's own
    error message so key/base/model problems are fixable from the toast."""
    if entry:
        e = _norm_entry(entry)
        if not e["base_url"] or not e["model"]:
            raise RuntimeError("add API key, base URL and model first")
        if not e["api_key"]:
            for _old in get_pool(settings):
                if _old["base_url"] == e["base_url"] and _old["model"] == e["model"] and _old.get("api_key"):
                    e["api_key"] = _old["api_key"]; break
        if not e["api_key"] and "localhost" not in e["base_url"] and "127.0.0.1" not in e["base_url"]:
            raise RuntimeError("API key missing for this model — paste the key, then test again")
        _listed = _models_listed(e)
        _out = chat(settings, "Reply with exactly: OK", "ping", max_tokens=512, timeout=30,
                    model=e["model"], base_url=e["base_url"], api_key=e["api_key"])
        return {"ok": True, "model": e["model"], "reply": _out[:120], "model_listed": _listed}
    _out, _e = chat_auto(settings, "generation", "Reply with exactly: OK", "ping",
                         max_tokens=512, timeout=30)
    return {"ok": True, "model": _e["model"], "reply": _out[:120], "model_listed": _models_listed(_e)}


def preserve_pool_keys(new_pool, settings):
    """Fill blank api_keys in an incoming pool from the saved pool — matched
    by id first, then by (base_url, model) so client flows that mint a fresh
    entry id (setup wizard) cannot silently wipe a working key. Also
    normalizes base URLs and adopts the matched entry's id for stability."""
    try:
        old_pool = get_pool(settings)
    except Exception:
        old_pool = []
    old_by_id = {e.get("id"): e for e in old_pool}
    old_by_bm = {(e.get("base_url") or "", e.get("model") or ""): e for e in old_pool}
    out = []
    for e in new_pool or []:
        if not isinstance(e, dict):
            continue
        e = dict(e)
        e["base_url"] = _norm_base_url(e.get("base_url") or "")
        e["model"] = str(e.get("model") or "").strip()
        if e.get("api_key"):
            e["api_key"] = str(e["api_key"]).strip()
        else:
            _old = old_by_id.get(e.get("id")) or old_by_bm.get((e["base_url"], e["model"]))
            if _old:
                e["api_key"] = _old.get("api_key", "")
                e["id"] = _old.get("id", e.get("id"))
        out.append(e)
    # One paste per provider: a key saved on any entry fills blank siblings
    # on the same host (presets of one provider share one account key).
    # Seed from the SAVED pool first, then let incoming keys override.
    _host_keys = {}
    def _host_of(_u):
        return _u.split("/")[2] if "://" in (_u or "") else (_u or "")
    for e in old_pool:
        if e.get("api_key"):
            _host_keys[_host_of(e.get("base_url") or "")] = e["api_key"]
    for e in out:
        if e.get("api_key"):
            _host_keys[_host_of(e["base_url"])] = e["api_key"]
    for e in out:
        if not e.get("api_key"):
            _host = e["base_url"].split("/")[2] if "://" in e["base_url"] else e["base_url"]
            if _host in _host_keys:
                e["api_key"] = _host_keys[_host]
    return out


def chat_auto(settings, task, system, user, max_tokens=900, timeout=45, temperature=0.4, exclude_ids=()):
    """Try available models in ranked (fast-first) order until one answers;
    ANY failure (transport, timeout, provider error, empty reply) moves
    straight to the next model. Entries in exclude_ids (keys from
    _entry_key) are skipped — callers use this when a model answered with
    unusable content so the retry asks a DIFFERENT model, not the same one.
    Returns (text, entry). Raises the last error when all fail."""
    _exclude = set(exclude_ids or ())
    ranked = [e for e in rank_pool(settings, task) if _entry_key(e) not in _exclude]
    if not ranked: raise RuntimeError("no AI models configured")
    last = None
    for e in ranked[:4]:
        _t0 = time.monotonic()
        try:
            text = chat(settings, system, user, max_tokens=max_tokens, timeout=timeout,
                        model=e["model"], base_url=e["base_url"], api_key=e["api_key"],
                        temperature=temperature)
            _dt = time.monotonic() - _t0
            _h = _ENTRY_HEALTH.setdefault(_entry_key(e), {"fails": 0, "latency": 0})
            _h["fails"] = 0
            _h["latency"] = _dt if not _h.get("latency") else (_h["latency"] * 0.7 + _dt * 0.3)
            if text:
                return text, e
            last = RuntimeError(f"model {e['model']} returned an empty reply")
            _h["fails"] = _h.get("fails", 0) + 1
        except Exception as ex:
            _h = _ENTRY_HEALTH.setdefault(_entry_key(e), {"fails": 0, "latency": 0})
            _h["fails"] = _h.get("fails", 0) + 1
            _h["latency"] = time.monotonic() - _t0
            last = ex
    raise last


def _parse_json_obj(text):
    if not text: return None
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.lower().startswith("json"): t = t[4:]
    try:
        v = json.loads(t)
        return v if isinstance(v, dict) else None
    except Exception:
        pass
    # Reasoning/free models often write prose (with stray braces) before the
    # JSON. Scan each '{' for its brace-balanced span (string-aware), collect
    # every span that parses, and return the LAST one (the final answer, not
    # an example fragment quoted inside the reasoning).
    candidates, i = [], 0
    while i < len(t):
        if t[i] != "{": i += 1; continue
        depth, in_str, esc, j = 0, False, False, i
        while j < len(t):
            c = t[j]
            if in_str:
                if esc: esc = False
                elif c == "\\": esc = True
                elif c == '"': in_str = False
            elif c == '"': in_str = True
            elif c == "{": depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0: break
            j += 1
        if j < len(t) and depth == 0:
            try:
                v = json.loads(t[i:j + 1])
                if isinstance(v, dict): candidates.append(v)
                i = j + 1; continue
            except Exception:
                pass
        i += 1
    return candidates[-1] if candidates else None


def _facts(profile):
    keys = ["full_name","email","phone","portfolio_url","location","summary","skills","education",
            "experience","certifications","languages","availability"]
    return {k: (profile.get(k) or "") for k in keys if (profile.get(k) or "").strip()}


GEN_SYSTEM = ("You are JobPilot's Generation Agent. Write a job application tailored to THIS "
  "posting, using ONLY the confirmed facts supplied. Never invent skills, years, "
  "qualifications, employers or achievements. If a fact is absent, omit it.\n"
  "Tailoring is essential — a generic letter that could be sent to any employer is a failure:\n"
  "- Reference 1-2 specific duties or requirements from the posting BY NAME and map each to a "
  "confirmed fact (a duty actually performed, a named skill, a metric) in your own words.\n"
  "- NEVER present a posting requirement as your own experience: if the posting asks for a "
  "tool or duty absent from the confirmed facts, connect it only through a confirmed "
  "analogous fact (e.g. 'this transfers directly to…') — never claim hands-on use of it. "
  "Every number, percentage and metric must appear in the confirmed facts; a fact with "
  "no metric is written without one.\n"
  "- Vary the opening line, structure, paragraph order and closing to suit this job "
  "(bank, hospital, NGO, agency, tech — each reads differently). Do NOT default to stock "
  "openings like 'I am writing to apply for the...' or stock closings, and do not reuse "
  "phrasing from any previous-application samples supplied.\n"
  "- Choose the 2-4 highlights and max 8 skills that best match THIS posting's wording; "
  "drop strong-but-irrelevant facts. Mirror the posting's phrasing for a skill only where "
  "a confirmed fact or close synonym covers it.\n"
  "- Mention company, department, team or location specifics when the posting states them.\n"
  "Structure: greeting; short applying paragraph; a fit paragraph tying facts to the stated "
  "requirements; a highlights block (bullets are fine, vary the heading); one 'Relevant "
  "skills:' line; one 'Education:' line; a brief closing offering an interview. "
  "If the confirmed facts include portfolio_url, weave that exact URL CREATIVELY "
  "into the body and the cover letter — never a tacked-on identical stock sentence "
  "('My portfolio is available at...' in every application reads automated). Present "
  "the portfolio as evidence for THIS posting: point the employer to relevant work "
  "where they can see proof of the duties/skills the job asks for, tying the sentence "
  "to a confirmed fact or requirement already addressed in your letter (e.g. 'Examples "
  "of my <relevant work> are collected at <url>', 'Samples of my <relevant work> are "
  "at <url> should the team wish to review them', 'More of my <relevant work> can be "
  "seen at <url>'). Invent your own wording in that shape, varied for this employer; "
  "never claim specific portfolio items, projects or results that are not in the "
  "confirmed facts. Copy the URL character-for-character exactly as supplied (keep "
  "https://, never shorten, reformat, anchor-text or alter it), place it where it "
  "strengthens the fit paragraph or just before the closing, and include the same "
  "exact URL naturally in the cover letter too. Body "
  "150-230 words, real paragraphs, never a dumped CV. Do NOT add any sign-off/contact "
  'block (no name/email/phone signature — one is appended separately). Write the '
  'cover_letter similarly structured as a letter (it may end with Kind regards and the name). '
  'Reply with ONLY a JSON object: {"subject": "...", "body": "...", "cover_letter": "..."} '
  "with complete sentences and no placeholders anywhere.")

def _strip_signoff(body, profile=None):
    """Remove a trailing sign-off/contact block from an AI-drafted email body
    (the sender's own email signature follows the message — never duplicate
    it). Cuts from a salutation line (Kind regards, …) near the end, else
    drops trailing lines that are just the profile name/email/phone/location."""
    if not body: return body
    lines = body.rstrip().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    def _salute(l):
        return bool(re.match(r"^(kind regards|best regards|warm regards|regards|sincerely|yours sincerely|yours faithfully|thank you|thanks|cheers),?$", l.strip().lower()))
    for i in range(len(lines) - 1, max(-1, len(lines) - 7), -1):
        if _salute(lines[i]):
            lines = lines[:i]; break
    else:
        bits = {(profile or {}).get(k, "").strip().lower() for k in ("full_name", "email", "phone", "location")}
        bits.discard("")
        while lines:
            t = lines[-1].strip().lower()
            if t in bits or any(b and ("@" in b or len(re.sub(r"\D", "", b)) >= 9) and b in t for b in bits):
                lines.pop()
            else:
                break
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines).strip() + "\n"


def _portfolio_url(profile):
    _pf = str((profile or {}).get("portfolio_url") or "").strip().rstrip(".,;")
    if _pf.lower().startswith("www."):
        _pf = "https://" + _pf
    return _pf


def _pf_present(text, pf_url):
    return not pf_url or pf_url in (text or "") or pf_url.rstrip("/") in (text or "")


_PF_SENTENCES = (
    "Examples of my work relevant to this role are collected at {pf}.",
    "I have put together samples of my work at {pf} for teams that wish to see more.",
    "More examples of my work can be seen at {pf}.",
)


def _ensure_portfolio(text, pf_url):
    """Safety net only (the prompts ask the model to weave the link in itself):
    if a drafted body/cover still lacks the exact URL, insert one natural
    sentence before the closing so an AI draft never ships without it."""
    if not pf_url or _pf_present(text, pf_url):
        return text or ""
    sentence = _PF_SENTENCES[len(text or "") % len(_PF_SENTENCES)].format(pf=pf_url)
    body = (text or "").strip()
    m = re.search(r"(?im)^(?:I would welcome|I would be glad|I would be pleased|"
                  r"Thank you for your|I look forward|I am available|Kind regards|"
                  r"Best regards|Warm regards|Yours sincerely|Sincerely)\b", body)
    if m:
        return (body[:m.start()].rstrip() + "\n\n" + sentence + "\n\n"
                + body[m.start():].lstrip()).strip()
    return (body + ("\n\n" if body else "") + sentence).strip()


_STYLE_GUIDANCE = {
    "short": "STYLE SHORT: body 100-140 words, one-sentence intro, max 2 highlight bullets, no certifications block.",
    "detailed": "STYLE DETAILED: body 240-300 words, up to 3 intro sentences, up to 4 highlight bullets, include a certifications line when facts are given.",
}

from . import generator as _generator

# Reject AI placeholders like {"subject":"...","body":"...","cover_letter":"..."}
# (some free router models echo the schema literally) so they fall back to the
# local template instead of being stored/sent as a signature-only email.
_meaningful = _generator._meaningful


LAST_GEN_ERROR = ""
_GEN_LOCK = threading.Lock()

def generate_application(settings, profile, job, attachments=(), style="standard", avoid_bodies=(),
                         extra_guidance=""):
    """Returns validated dict or None (caller falls back to local template).
    Fast-first, next-model-on-any-failure: each attempt asks a DIFFERENT
    model (tried entries are excluded), transport errors fall through
    inside chat_auto, and the local template is only reached after every
    configured model has been tried. Calls are serialized so parallel
    pipeline workers cannot burst free-tier rate limits into 429s.
    On failure, LAST_GEN_ERROR records why (provider message / unusable
    reply from model X / all rate-limited) for the activity log."""
    global LAST_GEN_ERROR
    if not configured_for(settings, "generation"):
        LAST_GEN_ERROR = "no AI models configured"
        return None
    _payload = {"confirmed_facts": _facts(profile),
                "job": {k: job.get(k, "") for k in ("title", "company", "location", "description")},
                "attachments": list(attachments)}
    try:
        _jw = _generator._job_words(job)
        _rel = _generator._highlights(profile.get("experience", ""), 5, _jw)
        _reqs = _generator.job_requirement_sentences(
            job, [profile.get("summary", ""), profile.get("skills", ""), profile.get("experience", "")])
        _lead, _lsrc = _generator.lead_sentence(profile, job)
        if _rel: _payload["most_relevant_experience_for_this_job"] = _rel
        if _reqs: _payload["job_requirements_to_address"] = _reqs
        if _lead: _payload["strongest_opening_fact"] = _lead
    except Exception:
        pass
    _avoid = [str(b)[:350] for b in (avoid_bodies or []) if str(b or "").strip()][:3]
    if _avoid:
        _payload["previous_applications_do_not_copy"] = _avoid
    user = json.dumps(_payload, ensure_ascii=False)[:10000]
    system = GEN_SYSTEM + ((" " + _STYLE_GUIDANCE[style]) if style in _STYLE_GUIDANCE else "")
    system += (" TAILORING DATA: lead with the most relevant experience for THIS job "
               "(payload most_relevant_experience_for_this_job / strongest_opening_fact) — "
               "rewrite those facts toward the duties in job_requirements_to_address, naming "
               "them. Never open by dumping the generic summary; never use stock phrases "
               "('I would welcome the opportunity to discuss how my background fits this "
               "role', 'Recent highlights:' as a default heading, 'Please find my CV "
               "attached for your consideration' as the only CV reference) — vary openings, "
               "headings, structure and closings so no two applications read alike.")
    if _avoid:
        system += (" Previous applications were already sent for OTHER jobs (samples in the "
                   "payload): deliberately differ from them in opening line, structure, "
                   "headings and closing — repeated wording across applications looks "
                   "automated to employers.")
    if extra_guidance:
        system += " " + str(extra_guidance)
    _pf_url = _portfolio_url(profile)
    if _pf_url:
        # Per-request reinforcement with the exact URL in the instruction itself
        # (not only buried in the facts payload), so the model weaves THAT link
        # into the fit for this posting instead of dropping or mangling it.
        system += (f" PORTFOLIO LINK — MANDATORY: the confirmed portfolio_url is {_pf_url}. "
                   "The email body MUST contain that exact URL woven creatively into the fit "
                   "for THIS posting (the portfolio as evidence of the relevant work), and the "
                   "cover letter must contain it too. Copy it character-for-character — never "
                   "shorten, reformat or omit it, and never reuse an identical portfolio "
                   "sentence across applications.")
    _tried, _errors = [], []
    _pf_note, _last_good = "", None
    with _GEN_LOCK:
        for _attempt in range(4):
            _temp = 0.55 if _attempt == 0 else 0.7
            _sys = system if _attempt == 0 else system + (
                " NOTE: a previous reply was unusable (not valid JSON, placeholder or empty). "
                "Reply with ONLY the complete JSON object now — full sentences, no placeholders, "
                "no prose before or after it.")
            if _pf_note:
                _sys += _pf_note
            try:
                text, _entry = chat_auto(settings, "generation", _sys, user,
                                         max_tokens=1400, timeout=20, temperature=_temp,
                                         exclude_ids=tuple(_tried))
            except Exception as ex:
                _errors.append(str(ex))
                break  # chat_auto already tried every remaining model
            _tried.append(_entry_key(_entry) if isinstance(_entry, dict) else str(_entry))
            obj = _parse_json_obj(_strip_think(text))
            if not isinstance(obj, dict):
                _errors.append(f"unusable reply from {(_entry or {}).get('model')}")
                continue
            # Substantive-body bar: free models love returning a 2-sentence
            # stub that technically "answers" — that is unusable, fall
            # through to the NEXT model instead of accepting it.
            if not _meaningful(obj.get("body"), 300, 40):
                _errors.append(f"placeholder/short body from {(_entry or {}).get('model')}")
                continue
            body = _strip_signoff(str(obj["body"]).strip()[:8000], profile)
            if not _meaningful(body, 260, 35):
                _errors.append(f"placeholder/short body from {(_entry or {}).get('model')}")
                continue
            subject = str(obj.get("subject") or "").strip() or f"Application for {job.get('title','the role')}"
            if not _meaningful(subject, 5, 2):
                subject = f"Application for {job.get('title','the role')}"
            cover = str(obj.get("cover_letter") or "").strip()
            if not _meaningful(cover, 80, 15):
                # Focused retry for a distinct, complete cover letter from the
                # NEXT model (model-written, incl. its own sign-off per
                # GEN_SYSTEM) — code never appends a signature block and never
                # duplicates contact details: the email's sign-off/contact
                # remains the sender's configured signature added at send
                # time, exactly as before.
                try:
                    _ctext, _centry = chat_auto(
                        settings, "generation",
                        _sys + (" NOTE: the previous reply's cover_letter was missing/unusable. "
                                "Reply with ONLY a JSON object {\"cover_letter\": \"...\"} holding a "
                                "complete printed letter: candidate name/contact header, greeting, "
                                "the tailored paragraphs for this posting, and a Kind regards "
                                "sign-off with the candidate's name."),
                        user, max_tokens=900, timeout=20, temperature=0.7,
                        exclude_ids=tuple(_tried))
                    _cobj = _parse_json_obj(_strip_think(_ctext))
                    if isinstance(_cobj, dict):
                        _ccand = str(_cobj.get("cover_letter") or _cobj.get("body") or "").strip()
                        if _meaningful(_ccand, 150, 25):
                            cover = _ccand
                except Exception:
                    pass
            if not _meaningful(cover, 80, 15):
                cover = body
            if not _pf_present(body, _pf_url):
                # Usable draft but the mandatory link was dropped/mangled: keep
                # it as the last-good candidate and re-ask the NEXT model with
                # an explicit note (the prompt block alone was not enough).
                _errors.append(f"draft omitted the portfolio link ({(_entry or {}).get('model')})")
                _last_good = {"subject": subject[:200], "body": body, "cover_letter": cover[:8000]}
                _pf_note = (f" NOTE: a previous reply omitted the mandatory portfolio link. "
                            f"Include the exact URL {_pf_url} woven naturally into the body "
                            f"and the cover letter this time.")
                continue
            cover = _ensure_portfolio(cover, _pf_url)
            LAST_GEN_ERROR = ""
            return {"subject": subject[:200], "body": body, "cover_letter": cover[:8000]}
    if _last_good:
        # Every model wrote a usable draft but omitted the link: keep the best
        # AI draft and insert the exact URL before the closing rather than
        # discarding tailored work for the stock template.
        _last_good["body"] = _ensure_portfolio(_last_good["body"], _pf_url)
        _last_good["cover_letter"] = _ensure_portfolio(_last_good["cover_letter"], _pf_url)
        LAST_GEN_ERROR = ""
        return _last_good
    if _errors and all(("429" in _e or "rate" in _e.lower()) for _e in _errors):
        LAST_GEN_ERROR = "all configured AI models rate-limited: " + "; ".join(_errors)[:240]
    else:
        LAST_GEN_ERROR = "; ".join(_errors)[:300] or "unusable reply"
    return None


MATCH_SYSTEM = ("You are JobPilot's Matching Agent. In 2-3 plain sentences explain this match score "
  "using only the evidence given. Do not invent requirements. Be direct about gaps.")

def summarize_match(settings, profile, job, match):
    if not configured_for(settings, "matching"): return None
    try: expl = json.loads(match.get("explanation") or "[]"); miss = json.loads(match.get("missing") or "[]")
    except Exception: expl, miss = [], []
    user = json.dumps({"score": match.get("score"), "band": match.get("band"),
                       "evidence": expl, "missing_or_uncertain": miss,
                       "job_title": job.get("title"), "company": job.get("company")}, ensure_ascii=False)
    try:
        text, _e = chat_auto(settings, "matching", MATCH_SYSTEM, user, max_tokens=220, timeout=25)
        return text or None
    except Exception: return None


DOC_SYSTEM = ("You are JobPilot's Document Agent: an expert CV analyst. Extract a jobseeker's "
  "profile from their own CV text with care. First reason silently section by section "
  "(contact lines, summary, EVERY role with its exact dates, skills, education, "
  "certifications, languages): resolve each date range exactly as written, compute the "
  "total years of experience from those ranges (overlapping roles count once), and only "
  "then write the JSON. Reply with ONLY a JSON object with any of these keys you can "
  "find in the text: full_name, email, phone, portfolio_url (the exact Portfolio: "
  "link from the CV header, if stated), location, summary (rewrite the CV "
  "summary/objective in 2-3 sentences from its own facts), languages, skills "
  "(comma-separated ONLY tools/competencies actually named in the CV — be exhaustive: "
  "every named tool, method and duty-skill, no generic filler), education (short, with "
  "institution and years), experience (a list of role objects "
  "{job_title, employer, dates exactly as written e.g. 'Jan 2023 - Present', duties} "
  "or a string carrying the same facts — preserve EVERY date range and role), "
  "certifications, availability, industries (1-3 sectors the CV demonstrably worked in), "
  "target_titles (1-5 roles this CV demonstrably fits — from its own titles/skills, "
  "never aspirational guesses), years_experience (your computed total, one decimal). "
  'Rules: phone = the number on the Tel/Phone line copied exactly (keep any + country '
  'code; never use a P.O. Box code); numbers/metrics only if present in the CV; '
  'do not explain your reasoning or write any prose before or after the JSON — start '
  'with { and end with }. Omit anything not stated.')

def extract_profile(settings, text):
    if not configured_for(settings, "document") or not (text or "").strip(): return None
    obj = None
    _tried = []
    for _budget in (1200, 2500, 4500):  # reasoning models can burn early budgets thinking instead of answering
        try:
            raw, _e = chat_auto(settings, "document", DOC_SYSTEM, text[:16000], max_tokens=_budget,
                                timeout=30, exclude_ids=tuple(_tried))
            if isinstance(_e, dict):
                _tried.append(_entry_key(_e))  # unusable reply -> next retry asks a DIFFERENT model
            obj = _parse_json_obj(_strip_think(raw))
        except Exception:
            obj = None
            break  # chat_auto already tried every remaining model
        if isinstance(obj, dict) and obj: break
    if not isinstance(obj, dict) or not obj: return None
    allowed = {"full_name","email","phone","portfolio_url","location","languages","skills","education","experience",
               "summary","certifications","availability","industries","target_titles"}
    # long fields (summary/experience) were previously truncated at 400 chars,
    # which lopped off later roles and most of the summary - cap generously
    caps = {"summary": 1600, "experience": 1800, "skills": 800, "education": 800,
            "certifications": 800, "target_titles": 400, "industries": 160}
    def _flat(v):
        """Models may return experience/skills as lists of objects — flatten to
        readable profile text instead of storing a Python repr."""
        if isinstance(v, str): return v.strip()
        if isinstance(v, dict):
            bits = []
            for kk in ("job_title", "title", "employer", "company", "dates", "date", "duration",
                       "duties", "responsibilities", "description"):
                if v.get(kk):
                    val = v[kk]
                    bits.append("; ".join(str(x) for x in val) if isinstance(val, list) else str(val))
            return ", ".join(bits) if bits else str(v)
        if isinstance(v, (list, tuple)):
            if any(isinstance(x, dict) for x in v):
                return " ".join(_flat(x) for x in v if _flat(x)).strip()
            return ", ".join(str(x).strip() for x in v if str(x).strip())
        return str(v)
    out = {k: _flat(v)[:caps.get(k, 300)] for k, v in obj.items() if k in allowed and _flat(v)}
    if not out: return None
    # --- deterministic validation: AI output is a suggestion, CV text is truth ---
    try:
        from .matching import _skill_present
        if out.get("email") and out["email"].lower() not in text.lower():
            out.pop("email", None)
        if out.get("portfolio_url") and out["portfolio_url"].lower().rstrip(".,;") not in text.lower():
            out.pop("portfolio_url", None)  # a portfolio link the CV never states is invented
        if out.get("phone"):
            _pd = re.sub(r"\D", "", out["phone"])
            if not _pd or _pd not in re.sub(r"\D", "", text):
                out.pop("phone", None)
        if out.get("skills"):
            _kept = [t.strip() for t in out["skills"].split(",")
                     if t.strip() and _skill_present(t.strip(), text)]
            if _kept: out["skills"] = ", ".join(_kept)[:800]
            else: out.pop("skills", None)
        if out.get("summary"):
            _txt = text.replace(",", "")
            _bad = False
            for _num in re.findall(r"\d[\d,.]*%?", out["summary"]):
                _core = _num.rstrip("%").replace(",", "")
                if _core and _core not in _txt and _num not in text:
                    _bad = True; break
            if _bad: out.pop("summary", None)  # invented metrics — keep local summary
    except Exception:
        pass
    # Experience ceiling from the AI's own extracted roles (deterministic
    # cross-check in merge_suggestions recomputes it from the merged text).
    try:
        from .documents import _experience_months
        from .matching import _years as _yrs_fn
        _months = _experience_months(out.get("experience", "") + " " + out.get("summary", ""))
        _y = _yrs_fn(out.get("experience", "") + " " + out.get("summary", ""))
        _ai_years = obj.get("years_experience")
        try: _ai_years = float(_ai_years) if _ai_years is not None else 0
        except Exception: _ai_years = 0
        _total = max(_months / 12 if _months else 0, _y or 0)
        if _ai_years and (not _total or abs(_ai_years - _total) <= 2):
            _total = max(_total, _ai_years)
        if _total: out["max_years_exp"] = str(max(1, min(15, math.ceil(_total) + 1)))
    except Exception:
        pass
    return out or None


CUSTOM_TEMPLATE_SYSTEM = (
    "You are JobPilot's Document Agent. From this one person's CV, design a CUSTOM profession "
    "template: the extensive, tailored list of job titles they should hunt for next. "
    "Reason silently: their held roles and employers, demonstrated skills/tools, seniority "
    "actually evidenced by years and scope, sector/industries, and the adjacent roles those "
    "facts demonstrably fit (one step up is fine; several steps or a different profession is not). "
    'Reply with ONLY a JSON object: {"label":"short label e.g. \'Treasury & Payments Specialist\'",'
    '"description":"one sentence",'
    '"target_titles":["25-60 specific titles a Kenyan/global board would actually post, '
    'phrased as employers phrase them, including the exact titles from this CV and close variants"],'
    '"skills":["10-25 core skills named in or directly evidenced by this CV"],'
    '"industries":["1-3 industries from this CV"]}. '
    "Rules: never invent qualifications, licences or years the CV does not show; do not pad with "
    "unrelated professions; every title must be a role this person could credibly be shortlisted "
    "for given only this CV. Omit prose outside the JSON.")


def generate_custom_template(settings, text, local=None):
    """Tailor a custom profession template from CV text with the configured
    AI models (pool fallthrough + budget escalation like extract_profile).
    `local` is the built-in parser's suggestion, passed as grounding facts.
    Returns (template_dict, model_label) or None when no AI is configured
    or every model fails — callers fall back to the built-in parser template.
    Skills are filtered to those the CV actually mentions."""
    if not configured_for(settings, "document") or not (text or "").strip():
        return None
    _ground = {}
    if local:
        for _k in ("full_name", "summary", "skills", "industries", "max_years_exp"):
            if str(local.get(_k) or "").strip():
                _ground[_k] = str(local[_k])[:600]
    _user = (("Built-in parser facts (grounding, may be imperfect): " + json.dumps(_ground, ensure_ascii=False) + "\n\nCV:\n")
             if _ground else "CV:\n") + text[:16000]
    obj, _entry = None, None
    _tried = []
    for _budget in (1500, 3000, 4500):
        try:
            raw, _entry = chat_auto(settings, "document", CUSTOM_TEMPLATE_SYSTEM, _user,
                                    max_tokens=_budget, timeout=30, exclude_ids=tuple(_tried))
            if isinstance(_entry, dict):
                _tried.append(_entry_key(_entry))
            obj = _parse_json_obj(_strip_think(raw))
        except Exception:
            obj = None
            break  # every remaining model already tried inside chat_auto
        if isinstance(obj, dict) and obj.get("target_titles"):
            break
    if not isinstance(obj, dict) or not obj.get("target_titles"):
        return None
    def _str_list(vals, cap, each=80):
        _out, _seen = [], set()
        for _v in vals or []:
            _v = str(_v or "").strip()[:each]
            if _v and _v.casefold() not in _seen:
                _seen.add(_v.casefold()); _out.append(_v)
            if len(_out) >= cap: break
        return _out
    _skills = _str_list(obj.get("skills"), 40, 60)
    try:
        from .matching import _skill_present
        _skills = [s for s in _skills if _skill_present(s, text)] or _skills[:0]
    except Exception:
        pass
    tpl = {
        "label": str(obj.get("label") or "").strip()[:80],
        "description": str(obj.get("description") or "").strip()[:220],
        "target_titles": _str_list(obj.get("target_titles"), 120),
        "skills": _skills,
        "industries": _str_list(obj.get("industries"), 5, 60),
    }
    if len(tpl["target_titles"]) < 5:
        return None
    return tpl, (_entry or {}).get("model", "")


SOURCE_DISCOVERY_SYSTEM = (
    "You are JobPilot's source-discovery agent. Given one jobseeker's profile and the job "
    "sources they ALREADY use, propose NEW public sources worth adding. Reply with ONLY a "
    'JSON object: {"candidates":[{"name":"...","url":"https://...","kind":"rss_feed|career_page|job_board",'
    '"reason":"one short sentence why this fits this profile"}]} with 8-15 candidates. '
    "Kinds: rss_feed = a direct RSS/Atom feed URL of job listings; career_page = one employer's "
    "careers/listing page; job_board = a job board's main listings page. "
    "Rules: only URLs you are confident really exist (well-known boards, employer career pages, "
    "official feeds — homepage or listing-root URLs, never invented deep paths, tokens or search "
    "URLs); never repeat anything already in the existing list; prioritise sources in the user's "
    "home country/location for their target titles, then global/remote boards for their skills; "
    "prefer feeds and structured boards over generic homepages. No prose outside the JSON.")


def suggest_sources(settings, profile, existing=()):
    """AI-proposed new job sources for this profile (raw candidates; the caller
    live-validates every URL before anything is added). Returns
    (candidates, model_label) — ([], "") when no AI is configured or all fail."""
    if not configured_for(settings, "matching"):
        return [], ""
    _facts = {}
    for _k in ("full_name", "location", "home_country", "target_titles", "skills",
               "industries", "locations_pref", "apply_scope"):
        if str((profile or {}).get(_k) or "").strip():
            _facts[_k] = str(profile[_k])[:500]
    _payload = {"profile": _facts,
                "already_using_do_not_repeat": [str(e)[:120] for e in (existing or [])][:80]}
    _user = json.dumps(_payload, ensure_ascii=False)[:6000]
    _obj, _entry = None, None
    for _budget in (1200, 2500):
        try:
            raw, _entry = chat_auto(settings, "matching", SOURCE_DISCOVERY_SYSTEM, _user,
                                    max_tokens=_budget, timeout=45)
            _obj = _parse_json_obj(_strip_think(raw))
        except Exception:
            _obj = None
        if isinstance(_obj, dict) and _obj.get("candidates"):
            break
    if not isinstance(_obj, dict):
        return [], ""
    _out, _seen = [], set()
    for _c in _obj.get("candidates") or []:
        if not isinstance(_c, dict):
            continue
        _url = str(_c.get("url") or "").strip()
        _kind = str(_c.get("kind") or "career_page").strip().lower()
        if _kind not in ("rss_feed", "career_page", "job_board"):
            _kind = "job_board" if "feed" in _url.lower() or _url.lower().endswith((".rss", ".xml", ".atom")) else "career_page"
        _key = _url.rstrip("/").lower()
        if not _url.startswith(("http://", "https://")) or _key in _seen:
            continue
        _seen.add(_key)
        _out.append({"name": str(_c.get("name") or "").strip()[:80],
                     "url": _url[:300], "kind": _kind,
                     "reason": str(_c.get("reason") or "").strip()[:220]})
        if len(_out) >= 15:
            break
    return _out, (_entry or {}).get("model", "")


def merge_suggestions(local, ai, text=""):
    """Merge AI extraction over the built-in parser's suggestion safely:
    skills/certifications are UNIONED (local section tokens first — AI must
    never erase them), deterministic contact facts from the local parse
    (labelled phone line, regex email) win over the model's, and the
    experience ceiling is recomputed from the merged text."""
    if not ai:
        return dict(local or {})
    out = dict(local or {})
    for k, v in (ai or {}).items():
        if k in ("skills", "certifications") and out.get(k) and v:
            _parts = [p.strip() for p in str(out[k]).split(",") if p.strip()]
            _seen = {p.lower() for p in _parts}
            for _p in str(v).split(","):
                _p = _p.strip()
                if _p and _p.lower() not in _seen:
                    _parts.append(_p); _seen.add(_p.lower())
            out[k] = ", ".join(_parts)
        else:
            out[k] = v
    for _cf in ("email", "phone", "portfolio_url"):
        if (local or {}).get(_cf):
            out[_cf] = local[_cf]
    try:
        from .documents import _experience_months
        from .matching import _years as _yrs_fn
        _months = _experience_months(out.get("experience", "") + " " + out.get("summary", ""))
        _y = _yrs_fn(out.get("experience", "") + " " + out.get("summary", ""))
        _total = max(_months / 12 if _months else 0, _y or 0)
        if _total: out["max_years_exp"] = str(max(1, min(15, math.ceil(_total) + 1)))
    except Exception:
        pass
    return out


MATCH_VERDICTS = ("eligible", "review", "exclude")
REVIEW_SYSTEM = (
    "You are JobPilot's Matching Agent. Decide whether a borderline job is a genuinely "
    "good fit using ONLY the confirmed profile facts and the job facts supplied. Never "
    "infer skills, years, qualifications or permission to work. Reply with ONLY a JSON "
    'object: {"verdict":"eligible|review|exclude","reason":"one short sentence",'
    '"confidence":0.0}. Choose eligible only when the stated requirements are demonstrably '
    "covered by the supplied facts; choose exclude when a stated hard requirement is unmet.")


def review_match(settings, profile, job, result=None):
    """AI-assisted verdict for a borderline (Review) match. Purely advisory:
    the caller still applies the strict deterministic unattended gate, duplicate
    guard and send checklist. Returns None when no usable model is configured."""
    if not configured_for(settings, "matching"):
        return None
    facts = _facts(profile)
    job_facts = {k: str((job or {}).get(k) or "")[:3500] for k in
                 ("title", "company", "location", "description", "requirements", "closing_at")
                 if str((job or {}).get(k) or "").strip()}
    payload = json.dumps({"confirmed_profile_facts": facts, "job_facts": job_facts,
                          "local_match": {"score": (result or {}).get("score"),
                                          "band": (result or {}).get("band"),
                                          "explanation": (result or {}).get("explanation", [])[:8],
                                          "missing": (result or {}).get("missing", [])[:8]}},
                         ensure_ascii=False)[:8000]
    try:
        text, _entry = chat_auto(settings, "matching", REVIEW_SYSTEM, payload,
                                 max_tokens=180, timeout=30)
    except Exception:
        return None
    obj = _parse_json_obj(text)
    if not obj:
        return None
    verdict = str(obj.get("verdict") or "").strip().lower()
    if verdict not in MATCH_VERDICTS:
        return None
    try: confidence = float(obj.get("confidence", 0.5))
    except Exception: confidence = 0.5
    reason = str(obj.get("reason") or "").strip()[:300]
    if not reason:
        return None
    return {"verdict": verdict, "reason": reason,
            "confidence": max(0.0, min(1.0, confidence))}


GATE_JUDGE_SYSTEM = (
    "You are JobPilot's cloud gate judge. An unattended application is about to be "
    "approved and sent with no human review. Decide from the CONFIRMED profile "
    "facts and the FULL posting text whether this candidate can credibly do the "
    "duties of the track relevant to their profile. The deterministic gate "
    "reasons supplied (if any) are soft keyword signals only (skills-coverage "
    "percentage and/or title wording) — do not rubber-stamp them; judge the real "
    "duties. Rules you must apply: (1) Multi-track adverts: judge ONLY "
    "the track matching the candidate's target titles/skills (e.g. Accounts/"
    "Finance); other departments' skills are irrelevant — never count them "
    "against the candidate. (2) Generic or vague titles: judge the actual duties "
    "and requirements in the description, not the title words. (3) Seniority is "
    "evidenced scope (managing a team/department, direct reports, strategy "
    "ownership), not title adjectives like Senior or Lead. (4) Never invent "
    "skills, years or qualifications: if the relevant track's duties demonstrably "
    "require a skill or credential absent from the confirmed facts, exclude — "
    "EXCEPT finance-cluster skills listed in finance_skills_treated_as_covered "
    "(when supplied): for a finance-focused candidate those common finance "
    "skills (financial modelling, valuation, portfolio/investment analysis, "
    "forecasting, risk/internal controls, treasury/cash-flow management, "
    "VAT/PAYE, general ledger, ...) count as within the candidate's finance "
    "competence even when absent verbatim from the CV — do NOT exclude solely "
    "because such a skill is not named there. A hard required credential or "
    "licence (mandatory CPA/CFA/degree/registration) still counts under (4). "
    "(5) If the relevant duties are a different profession from the candidate's "
    "targets, exclude. (6) Minor gaps a junior/graduate hire would routinely be "
    "trained on do not block approval. (7) Finance-track roles: when "
    "finance_track_role is true, sector-specific finance experience (e.g. "
    "real-estate investment analysis, property valuation, one banking sector) "
    "within deterministic_years.allowed_maximum is a trainable gap — do not "
    "exclude solely for lacking that specific sector experience or a "
    "finance-cluster skill absent verbatim from the CV. Still exclude when "
    "the duties are a different profession, a mandatory credential/licence/"
    "degree is absent, senior scope is evidenced, or years exceed the "
    "deterministic allowance. Reply with ONLY a JSON object: "
    '{"verdict":"approve|exclude","reason":"one short sentence naming the relevant '
    'track and the decisive fact","confidence":0.0}. Approve only when the '
    "relevant-track duties credibly match the confirmed facts; when genuinely "
    "uncertain, exclude with low confidence.")


def judge_gate_override(settings, profile, job, result=None, gate_reasons=()):
    """AI judgment for soft-gate failures (skills coverage / title wording)
    in cloud mode. Returns {verdict: approve|exclude, reason, confidence} or
    None when no usable model is configured or the reply is unusable. The
    caller still applies every hard check (senior scope, years, education),
    duplicate guards and the send checklist."""
    if not configured_for(settings, "matching"):
        return None
    facts = _facts(profile)
    facts["target_titles"] = str(profile.get("target_titles") or "")[:600]
    facts["max_years_experience_limit"] = str(profile.get("max_years_exp") or "")
    facts["home_country"] = str(profile.get("home_country") or "")
    _fin_track = False
    _det_years = {}
    try:
        from .matching import FINANCE_SKILLS, _deterministic_years, _profile_is_finance, finance_track_job
        if _profile_is_finance(profile):
            facts["finance_skills_treated_as_covered"] = ", ".join(sorted(FINANCE_SKILLS))
        _fin_track = bool(finance_track_job(profile, job))
        if _fin_track:
            _det_years = _deterministic_years(profile, job)
    except Exception:
        pass
    try:
        # Learned outcome traction (interview replies): context only — the
        # judge still decides duties/credentials from confirmed facts.
        from . import discovery as _disc_t
        _t_emp = _disc_t._hunt_state_get("reply_employers", []) or []
        _t_words = _disc_t._hunt_state_get("reply_title_words", {}) or {}
        _t_bits = []
        if _t_emp:
            _t_bits.append("employers: " + ", ".join(str(x) for x in list(_t_emp)[-10:]))
        if isinstance(_t_words, dict) and _t_words:
            _t_bits.append("title words: " + ", ".join(
                sorted(_t_words, key=lambda w: -int(_t_words.get(w) or 0))[:15]))
        if _t_bits:
            facts["interview_traction"] = "; ".join(_t_bits)[:600]
    except Exception:
        pass
    facts = {k: v for k, v in facts.items() if str(v or "").strip()}
    job_facts = {k: str((job or {}).get(k) or "")[:3500] for k in
                 ("title", "company", "location", "description", "requirements", "closing_at")
                 if str((job or {}).get(k) or "").strip()}
    _payload_obj = {"confirmed_profile_facts": facts, "job_facts": job_facts,
                    "finance_track_role": _fin_track,
                    "deterministic_gate_reasons": [str(r)[:200] for r in (gate_reasons or [])[:3]],
                    "local_match": {"score": (result or {}).get("score"),
                                    "band": (result or {}).get("band"),
                                    "explanation": (result or {}).get("explanation", [])[:8],
                                    "missing": (result or {}).get("missing", [])[:8]}}
    if _fin_track:
        _payload_obj["deterministic_years"] = _det_years
    payload = json.dumps(_payload_obj, ensure_ascii=False)[:8000]
    try:
        text, _entry = chat_auto(settings, "matching", GATE_JUDGE_SYSTEM, payload,
                                 max_tokens=180, timeout=30)
    except Exception:
        return None
    obj = _parse_json_obj(text)
    if not obj:
        return None
    verdict = str(obj.get("verdict") or "").strip().lower()
    if verdict == "eligible":
        verdict = "approve"
    if verdict not in ("approve", "exclude"):
        return None
    try: confidence = float(obj.get("confidence", 0.5))
    except Exception: confidence = 0.5
    reason = str(obj.get("reason") or "").strip()[:300]
    if not reason:
        return None
    return {"verdict": verdict, "reason": reason,
            "confidence": max(0.0, min(1.0, confidence))}


CATEGORIES = ("Acknowledgement","Interview","Assessment","Document request","Offer","Rejected","Other")
INBOX_SYSTEM = 'Classify this employer email into exactly one of: ' + ", ".join(CATEGORIES) + ". Reply with only the category name."

def classify(settings, subject, excerpt):
    if not configured_for(settings, "inbox"): return None
    try:
        out, _e = chat_auto(settings, "inbox", INBOX_SYSTEM, f"Subject: {subject}\n{excerpt or ''}"[:1500], max_tokens=20, timeout=20)
        out = out.strip()
    except Exception: return None
    for c in CATEGORIES:
        if out.lower().startswith(c.lower()): return c
    return None
