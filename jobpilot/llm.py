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
import json, re, time, urllib.error, urllib.request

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
    {"id": "preset-groq", "label": "Groq (free tier)", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-20b"},
    {"id": "preset-gemini", "label": "Google Gemini (free AI Studio)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-3.5-flash-lite"},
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
    _body = {
        "model": model or settings.get("ai_model", "gpt-4o-mini"),
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "max_tokens": max_tokens, "temperature": 0.4,
    }
    if "openrouter.ai" in base:
        # Free/router reasoning models otherwise spend the whole token budget
        # thinking out loud and never emit the answer; low effort keeps them
        # on-task (extraction/small drafts do not need deep reasoning).
        _body["reasoning"] = {"effort": "low"}
    body = json.dumps(_body).encode()
    req = urllib.request.Request(base + "/chat/completions", data=body, method="POST", headers={
        "Content-Type": "application/json",
        # Python-urllib's default UA is bot-flagged (e.g. Groq/Cloudflare 403
        # error 1010 before auth is even checked) — always identify the app.
        "User-Agent": "JobPilotAI/1.1 (local job-search agent)",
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
    keys = ["full_name","email","phone","location","summary","skills","education",
            "experience","certifications","languages","availability"]
    return {k: (profile.get(k) or "") for k in keys if (profile.get(k) or "").strip()}


GEN_SYSTEM = ("You are JobPilot's Generation Agent. Write a job application using ONLY the "
  "confirmed facts supplied. Never invent skills, years, qualifications, employers or achievements. "
  "If a fact is absent, omit it. Structure the email body with real paragraphs, never a dumped CV: "
  "greeting; one short paragraph saying you apply for the role and why you fit (1-2 sentences, do not paste the whole summary); "
  "a 'Recent highlights:' block of at most 3 short bullet points using only metrics/facts given; "
  "one 'Relevant skills:' line (max 8); one 'Education:' line; a brief closing offering an interview. "
  "Body total 150-230 words. Do NOT add any sign-off/contact block (no name/email/phone signature — one is appended separately). "
  "Write the cover_letter similarly structured as a letter (it may end with Kind regards and the name). "
  "Reply with ONLY a JSON object: "
  '{"subject": "...", "body": "...", "cover_letter": "..."}')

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

_STYLE_GUIDANCE = {
    "short": "STYLE SHORT: body 100-140 words, one-sentence intro, max 2 highlight bullets, no certifications block.",
    "detailed": "STYLE DETAILED: body 240-300 words, up to 3 intro sentences, up to 4 highlight bullets, include a certifications line when facts are given.",
}

from . import generator as _generator

# Reject AI placeholders like {"subject":"...","body":"...","cover_letter":"..."}
# (some free router models echo the schema literally) so they fall back to the
# local template instead of being stored/sent as a signature-only email.
_meaningful = _generator._meaningful


def generate_application(settings, profile, job, attachments=(), style="standard"):
    """Returns validated dict or None (caller falls back to local template)."""
    if not configured_for(settings, "generation"): return None
    user = json.dumps({"confirmed_facts": _facts(profile),
                       "job": {k: job.get(k, "") for k in ("title","company","location","description")},
                       "attachments": list(attachments)}, ensure_ascii=False)[:9000]
    system = GEN_SYSTEM + ((" " + _STYLE_GUIDANCE[style]) if style in _STYLE_GUIDANCE else "")
    try:
        text, _entry = chat_auto(settings, "generation", system, user, max_tokens=1400)
        obj = _parse_json_obj(text)
    except Exception:
        return None
    if not isinstance(obj, dict): return None
    if not _meaningful(obj.get("body"), 80, 15): return None
    body = _strip_signoff(str(obj["body"]).strip()[:8000], profile)
    if not _meaningful(body, 80, 15): return None
    subject = str(obj.get("subject") or "").strip() or f"Application for {job.get('title','the role')}"
    if not _meaningful(subject, 5, 2):
        subject = f"Application for {job.get('title','the role')}"
    cover = str(obj.get("cover_letter") or "").strip()
    if not _meaningful(cover, 80, 15):
        cover = body
    return {"subject": subject[:200], "body": body, "cover_letter": cover[:8000]}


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
  'object with any of these keys you can find in the text: full_name, email, phone, location, summary, languages, skills '
  '(comma separated, named tools and competencies from the CV), education (short), '
  'experience (role by role: job title, employer, dates written as Month YYYY - Month YYYY exactly as in the CV, '
  'then key duties - preserve every date range), certifications, availability. '
  'Rules: phone = the number on the Tel/Phone line copied exactly (keep any + country code; never use a P.O. Box code); '
  'summary = rewrite the CV summary/objective section in 2-3 sentences without inventing facts. '
  'Do not explain your reasoning or write any prose before or after the JSON — start with { and end with }. '
  'Omit anything not stated.')

def extract_profile(settings, text):
    if not configured_for(settings, "document") or not (text or "").strip(): return None
    obj = None
    for _budget in (1200, 2500, 4000):  # reasoning models can burn early budgets thinking instead of answering
        try:
            raw, _e = chat_auto(settings, "document", DOC_SYSTEM, text[:12000], max_tokens=_budget)
            obj = _parse_json_obj(raw)
        except Exception:
            obj = None
        if isinstance(obj, dict) and obj: break
    if not isinstance(obj, dict) or not obj: return None
    allowed = {"full_name","email","phone","location","languages","skills","education","experience",
               "summary","certifications","availability"}
    # long fields (summary/experience) were previously truncated at 400 chars,
    # which lopped off later roles and most of the summary - cap generously
    caps = {"summary": 1600, "experience": 1800, "skills": 600, "education": 800, "certifications": 800}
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
    return {k: _flat(v)[:caps.get(k, 300)] for k, v in obj.items() if k in allowed and _flat(v)}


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
        out, _e = chat_auto(settings, "inbox", INBOX_SYSTEM, f"Subject: {subject}\n{excerpt or ''}"[:1500], max_tokens=20)
        out = out.strip()
    except Exception: return None
    for c in CATEGORIES:
        if out.lower().startswith(c.lower()): return c
    return None
