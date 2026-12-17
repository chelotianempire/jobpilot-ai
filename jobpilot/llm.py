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
import json, time, urllib.error, urllib.request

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


def _norm_entry(e, idx=0):
    return {"id": str(e.get("id") or f"m{idx+1}"),
            "label": str(e.get("label") or e.get("model") or ""),
            "base_url": str(e.get("base_url") or "").rstrip("/"),
            "api_key": str(e.get("api_key") or ""),
            "model": str(e.get("model") or ""),
            "enabled": e.get("enabled", True) is not False}


# Preconfigured providers — the user just pastes an API key into a row
# (Ollama needs none). Model IDs are editable in the UI; add more anytime.
PRESETS = [
    {"id": "preset-openrouter", "label": "OpenRouter (free models)", "base_url": "https://openrouter.ai/api/v1", "model": "openrouter/free"},
    {"id": "preset-groq", "label": "Groq (free tier)", "base_url": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile"},
    {"id": "preset-gemini", "label": "Google Gemini (free AI Studio)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.0-flash"},
    {"id": "preset-mistral", "label": "Mistral", "base_url": "https://api.mistral.ai/v1", "model": "mistral-small-latest"},
    {"id": "preset-deepseek", "label": "DeepSeek", "base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
    {"id": "preset-ollama", "label": "Ollama (local, no key)", "base_url": "http://localhost:11434/v1", "model": "llama3.1"},
    {"id": "preset-openai", "label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
]

def get_pool(settings):
    """User-added models; synthesised from legacy single-model settings, or
    the preconfigured presets (paste-key rows) when nothing is saved yet."""
    raw = settings.get("ai_models_pool") or "[]"
    try: parsed = json.loads(raw)
    except Exception: parsed = []
    pool = [_norm_entry(e, i) for i, e in enumerate(parsed) if isinstance(e, dict)] if isinstance(parsed, list) else []
    if pool: return pool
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


def rank_pool(settings, task):
    scored = []
    for idx, e in enumerate(get_pool(settings)):
        if entry_configured(e):
            scored.append((-model_score(e["model"], task), idx, e))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [e for _s, _i, e in scored]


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


def chat(settings, system, user, max_tokens=900, timeout=45, model=None, base_url=None, api_key=None):
    """POST {base}/chat/completions for one specific endpoint. Raises on error."""
    base = (base_url or settings.get("ai_base_url") or "").rstrip("/")
    body = json.dumps({
        "model": model or settings.get("ai_model", "gpt-4o-mini"),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens, "temperature": 0.4,
    }).encode()
    req = urllib.request.Request(base + "/chat/completions", data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key if api_key is not None else settings.get('ai_api_key','')}",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        # Real provider failures (401 bad key, 404 unknown model, 429 rate
        # limit) arrive as HTTPError with the explanation in the body —
        # surface it so "Test AI connection" tells the user what to fix.
        detail = ""
        try: detail = e.read().decode("utf-8", "ignore")
        except Exception: pass
        msg = (detail or "").strip()
        try:
            j = json.loads(detail)
            err = j.get("error") if isinstance(j, dict) else None
            if err: msg = err.get("message") if isinstance(err, dict) else str(err)
        except Exception:
            pass
        raise RuntimeError(f"provider HTTP {e.code}: {msg or e.reason}"[:300]) from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"connection failed: {e.reason}") from None
    data = json.loads(raw.decode("utf-8", "ignore"))
    # Provider error payloads (OpenRouter etc.) arrive as a top-level "error"
    # even with HTTP 200 — surface the message instead of a KeyError.
    if isinstance(data, dict) and data.get("error"):
        err = data["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise RuntimeError(f"provider error: {msg}"[:300])
    choices = (data or {}).get("choices") or []
    if not choices:
        raise RuntimeError("provider returned no choices: " + json.dumps(data)[:200])
    message = choices[0].get("message") or {}
    content = message.get("content")
    # Some providers return content as a list of parts; reasoning/free models
    # may return content=None with the text only in reasoning_content.
    if isinstance(content, list):
        content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    if not content:
        content = message.get("reasoning_content") or message.get("reasoning") or ""
    return (content or "").strip()


def chat_auto(settings, task, system, user, max_tokens=900, timeout=45):
    """Try available models in ability order until one answers.
    Returns (text, entry). Raises the last error when all fail."""
    ranked = rank_pool(settings, task)
    if not ranked: raise RuntimeError("no AI models configured")
    last = None
    for e in ranked[:4]:
        try:
            text = chat(settings, system, user, max_tokens=max_tokens, timeout=timeout,
                        model=e["model"], base_url=e["base_url"], api_key=e["api_key"])
            if text:
                return text, e
            last = RuntimeError(f"model {e['model']} returned an empty reply")
        except Exception as ex:
            last = ex
    raise last


def _parse_json_obj(text):
    if not text: return None
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.lower().startswith("json"): t = t[4:]
    try: return json.loads(t)
    except Exception:
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            try: return json.loads(t[a:b+1])
            except Exception: return None
    return None


def _facts(profile):
    keys = ["full_name","email","phone","location","summary","skills","education",
            "experience","certifications","languages","availability"]
    return {k: (profile.get(k) or "") for k in keys if (profile.get(k) or "").strip()}


GEN_SYSTEM = ("You are JobPilot's Generation Agent. Write a job application using ONLY the "
  "confirmed facts supplied. Never invent skills, years, qualifications, employers or achievements. "
  "If a fact is absent, omit it. Reply with ONLY a JSON object: "
  '{"subject": "...", "body": "...", "cover_letter": "..."}')

def generate_application(settings, profile, job, attachments=()):
    """Returns validated dict or None (caller falls back to local template)."""
    if not configured_for(settings, "generation"): return None
    user = json.dumps({"confirmed_facts": _facts(profile),
                       "job": {k: job.get(k, "") for k in ("title","company","location","description")},
                       "attachments": list(attachments)}, ensure_ascii=False)[:9000]
    try:
        text, _entry = chat_auto(settings, "generation", GEN_SYSTEM, user, max_tokens=1400)
        obj = _parse_json_obj(text)
    except Exception:
        return None
    if not obj or not str(obj.get("body") or "").strip(): return None
    return {"subject": str(obj.get("subject") or f"Application for {job.get('title','the role')}").strip()[:200],
            "body": str(obj["body"]).strip()[:8000] + "\n",
            "cover_letter": str(obj.get("cover_letter") or obj["body"]).strip()[:8000]}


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
        text, _e = chat_auto(settings, "matching", MATCH_SYSTEM, user, max_tokens=220)
        return text or None
    except Exception: return None


DOC_SYSTEM = ("You extract a jobseeker's profile from their own CV text. Reply with ONLY a JSON "
  'object with any of these keys you can find in the text: full_name, email, phone, location, languages, skills '
  '(comma separated), education (short), experience (short, include years). Omit anything not stated.')

def extract_profile(settings, text):
    if not configured_for(settings, "document") or not (text or "").strip(): return None
    try:
        raw, _e = chat_auto(settings, "document", DOC_SYSTEM, text[:8000], max_tokens=500)
        obj = _parse_json_obj(raw)
    except Exception: return None
    if not isinstance(obj, dict): return None
    allowed = {"full_name","email","phone","location","languages","skills","education","experience"}
    return {k: str(v).strip()[:400] for k, v in obj.items() if k in allowed and str(v or "").strip()}


CATEGORIES = ("Acknowledgement","Interview","Assessment","Document request","Offer","Rejected","Other")
INBOX_SYSTEM = 'Classify this employer email into exactly one of: ' + ", ".join(CATEGORIES) + ". Reply with only the category name."

def classify(settings, subject, excerpt):
    if not configured_for(settings, "inbox"): return None
    try:
        out, _e = chat_auto(settings, "inbox", INBOX_SYSTEM, f"Subject: {subject}\n{excerpt or ''}"[:1500], max_tokens=20)
        out = out.strip()
    except Exception: return None
    for c in CATEGORIES:
        if out.lower().startswith(c.lower()): return c
    return None
