"""Application content generator. Uses ONLY confirmed profile facts —
if a field is blank it is omitted, never invented.

Structure (emails and cover letters): greeting, a short applying-for
paragraph, 1-2 summary sentences, metric-backed highlight bullets, a skills
line and one education line — never a dumped CV. Long facts are clipped at
sentence/word boundaries, never mid-word. Email bodies carry NO sign-off
block (the sender's own signature is appended at send time); cover letters
keep theirs as printed documents."""
import hashlib, re


def _lines(*parts):
    return [p.strip() for p in parts if p and str(p).strip()]


def _sentences(text):
    # split on sentence ends and on "; " before a capitalised duty label
    # (AI-flattened experience joins duties with "; ")
    return [p.strip() for p in re.split(r"(?<=[.!?])\s+|;\s+(?=[A-Z])", (text or "").strip()) if p.strip()]


def _clip_words(text, limit):
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    idx = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if idx >= max(80, limit // 3):
        return cut[:idx + 1].strip()
    # Prefer a clause boundary and finish with a full stop so clipped facts
    # read like complete sentences (no dangling "…" in applications).
    ci = max(cut.rfind(", "), cut.rfind("; "))
    if ci >= max(50, int(limit * 0.55)):
        cut = cut[:ci]
    else:
        sp = cut.rfind(" ")
        if sp > 0:
            cut = cut[:sp]
    cut = cut.rstrip(" ,;:-–—")
    if cut and not cut.endswith((".", "!", "?", "…")):
        cut += "."
    return cut


def _clip_sentences(text, max_sentences=2, max_chars=320):
    joined = " ".join(_sentences(text)[:max_sentences])
    return _clip_words(joined, max_chars)


_DUTY_STARTS = ("managed", "processed", "prepared", "reconciled", "strengthened", "handled",
                "maintained", "supported", "assisted", "tracked", "led", "built", "developed",
                "conducted", "verified", "recorded", "executed", "filed", "collaborated",
                "reduced", "improved", "monitored", "analyzed", "analysed", "coordinated",
                "supervised", "reviewed", "generated", "updated", "ensured")
_DATE_PREFIX_RE = re.compile(
    r"^[^;]{0,120}?\b(?:19|20)\d{2}\b(?:\s*(?:to|-|–|—)\s*"
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+)?(?:19|20)\d{2}\b)?,\s*([A-Z].*)$")

def _strip_role_prefix(s):
    """Drop a leading 'Role, Employer, dates:' / ', ' header before a duty."""
    if ": " in s and len(s.split(": ", 1)[0]) <= 100:
        s = s.split(": ", 1)[1].strip()
    m = _DATE_PREFIX_RE.match(s)
    if m:
        tail = m.group(1).strip()
        if tail.split(" ", 1)[0].rstrip(",").lower() in _DUTY_STARTS:
            s = tail
    return s

def _job_words(job):
    text = " ".join(str((job or {}).get(k) or "") for k in
                    ("title", "company", "location", "description", "requirements")).lower()
    _stop = {"the", "and", "for", "with", "you", "your", "our", "will", "are", "have",
             "experience", "required", "requirements", "company", "team", "role", "job"}
    return {w for w in re.findall(r"[a-z][a-z-]{3,}", text) if w not in _stop}

def _ranked_skills(skills, job_text, limit_words=None):
    """Profile skills ranked by relevance to THIS posting (phrase hits beat
    word hits; original order breaks ties). Falls back to profile order
    when nothing overlaps, exactly as before."""
    low = (job_text or "").lower()
    jw = set(re.findall(r"[a-z][a-z-]{3,}", low))
    def _sc(item):
        idx, s = item
        sl = s.lower()
        sc = 0
        if sl in low: sc += 3
        sc += sum(1 for w in re.findall(r"[a-z][a-z-]{3,}", sl) if w in jw)
        return (-sc, idx)
    return [s for _i, s in sorted(enumerate(skills), key=_sc)]

def _job_seed(job):
    key = "|".join(str((job or {}).get(k) or "") for k in ("id", "title", "company", "url", "location"))
    return int(hashlib.md5(key.encode("utf-8", "ignore")).hexdigest()[:8], 16)

def _usable_company(job):
    c = str((job or {}).get("company") or "").strip()
    if not c or c.casefold() in ("your company", "anonymous employer", "unknown", "n/a"):
        return ""
    return c

def _sent_overlap(sentence, job_words):
    sl = sentence.lower()
    return sum(1 for w in (job_words or ()) if w in sl)

def job_requirement_sentences(job, profile_texts=(), limit=3):
    """Top requirement/duty sentences from the posting, ranked by cue words
    plus overlap with the candidate's own facts — the lines an application
    must visibly address. Used to ground both the local lead sentence and
    the AI prompt's tailoring."""
    desc = str((job or {}).get("description") or "") + " " + str((job or {}).get("requirements") or "")
    prof_words = set(re.findall(r"[a-z][a-z-]{3,}", " ".join(str(t or "") for t in profile_texts).lower()))
    _cues = ("responsib", "duties", "required", "requirement", "qualification", "experience",
             "ability to", "knowledge of", "skills in", "must have", "key responsibilities")
    scored = []
    for _i, s in enumerate(_sentences(desc)):
        sl = s.lower()
        if len(s) < 25:
            continue
        sc = sum(1 for c in _cues if c in sl) * 2
        sc += sum(1 for w in re.findall(r"[a-z][a-z-]{3,}", sl) if w in prof_words)
        if sc:
            scored.append((-sc, _i, s))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [_clip_words(s, 220) for _n, _i, s in scored[:limit]]

def lead_sentence(profile, job):
    """The single most job-relevant sentence from summary or experience —
    leads the application instead of a generic summary dump. Returns
    (sentence, source_text) where source_text lets highlights dedupe it."""
    jw = _job_words(job)
    cands = []
    for src_name, txt in (("summary", profile.get("summary", "")), ("experience", profile.get("experience", ""))):
        for s in _sentences(txt):
            s = _strip_role_prefix(s).strip()
            if len(s) < 25:
                continue
            sc = _sent_overlap(s, jw) * 3
            if re.search(r"\d", s): sc += 2
            if "%" in s: sc += 2
            if src_name == "experience": sc += 1
            cands.append((-sc, s, txt))
    if not cands:
        return "", ""
    cands.sort(key=lambda t: t[0])
    _neg, s, src = cands[0]
    s = s[0].upper() + s[1:] if s else s
    s = _clip_words(s, 320)
    if s and not s.endswith((".", "!", "?", "…")):
        s += "."
    return s, src

def job_requirement_sentences(job, profile_texts=(), limit=3):
    """Top requirement/duty sentences from the posting, ranked by cue words
    plus overlap with the candidate's own facts — the lines an application
    must visibly address. Used to ground the AI prompt's tailoring."""
    desc = str((job or {}).get("description") or "") + " " + str((job or {}).get("requirements") or "")
    prof_words = set(re.findall(r"[a-z][a-z-]{3,}", " ".join(str(t or "") for t in profile_texts).lower()))
    _cues = ("responsib", "duties", "required", "requirement", "qualification", "experience",
             "ability to", "knowledge of", "skills in", "must have", "key responsibilities")
    scored = []
    for _i, s in enumerate(_sentences(desc)):
        sl = s.lower()
        if len(s) < 25:
            continue
        sc = sum(1 for c in _cues if c in sl) * 2
        sc += sum(1 for w in re.findall(r"[a-z][a-z-]{3,}", sl) if w in prof_words)
        if sc:
            scored.append((-sc, _i, s))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [_clip_words(s, 220) for _n, _i, s in scored[:limit]]

def lead_sentence(profile, job):
    """The single most job-relevant sentence from summary or experience —
    leads the application instead of a generic summary dump. Returns
    (sentence, source_name) with source_name 'summary' or 'experience'."""
    jw = _job_words(job)
    cands = []
    for src_name, txt in (("summary", profile.get("summary", "")), ("experience", profile.get("experience", ""))):
        for s in _sentences(txt):
            s = _strip_role_prefix(s).strip()
            if len(s) < 25:
                continue
            sc = _sent_overlap(s, jw) * 3
            if re.search(r"\d", s): sc += 2
            if "%" in s: sc += 2
            if src_name == "experience": sc += 1
            cands.append((-sc, s, src_name))
    if not cands:
        return "", ""
    cands.sort(key=lambda t: t[0])
    _neg, s, src = cands[0]
    s = s[0].upper() + s[1:] if s else s
    s = _clip_words(s, 320)
    if s and not s.endswith((".", "!", "?", "…")):
        s += "."
    return s, src

def _highlights(experience, limit=3, job_words=None):
    """Up to `limit` complete, metric-bearing sentences from the experience
    text — the achievements a hiring manager actually scans for. Ranked by
    THIS job's wording first (overlap dominates), then metrics, so the
    same CV surfaces different highlights for different postings."""
    def score(s):
        sl = s.lower(); sc = 0
        if re.search(r"\d", s): sc += 2
        if "%" in s: sc += 2
        if any(k in sl for k in ("kes", "million", "billion",
                                 "branches", "reduced", "increased", "managed",
                                 "delivered", "processed", "reconciled", "led")): sc += 1
        if job_words:
            sc += _sent_overlap(s, job_words) * 3
        return sc
    sents = _sentences(experience)
    ranked = sorted(enumerate(sents), key=lambda p: (-score(p[1]), p[0]))[:limit]
    out = []
    for _, s in sorted(ranked):
        s = _strip_role_prefix(s)
        s = s[0].upper() + s[1:] if s else s
        # Keep real duty sentences whole whenever they fit; only genuinely
        # huge sentences are shortened, and then at a full clause boundary.
        s = _clip_words(s, 320)
        if s and not s.endswith((".", "!", "?", "…")):
            s += "."
        out.append(s)
    return out

_PLACEHOLDER_ONLY = re.compile(r"^[\s.…\-–—_*'\"`]+$")

def _meaningful(text, min_chars=60, min_words=10):
    t = (text or "").strip()
    if len(t) < min_chars or _PLACEHOLDER_ONLY.match(t):
        return False
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'’\-]*", t)
    letters = len(re.sub(r"[^A-Za-z]", "", t))
    return len(words) >= min_words and letters >= max(4, min(24, min_chars // 2))

def draft_is_complete(gen):
    """Guard against placeholder/blank AI drafts ("..." subject/body) ever
    being stored or sent as an application."""
    return (isinstance(gen, dict)
            and _meaningful(gen.get("subject"), 5, 2)
            and _meaningful(gen.get("body"), 80, 15)
            and _meaningful(gen.get("cover_letter"), 80, 15))


def generate(profile, job, attachments=(), style="standard"):
    name = (profile.get("full_name") or "").strip()
    title = job.get("title") or "the position"
    company = job.get("company") or "your company"
    skills = [s.strip() for s in (profile.get("skills") or "").split(",") if s.strip()]
    contact = " ".join(_lines(profile.get("email", ""), profile.get("phone", ""), profile.get("location", "")))
    # style: standard (balanced) | short (tight) | detailed (fuller) — the
    # Regenerate button cycles these so a draft can be re-cut before approval
    if style == "short":
        _intro_n, _intro_len, _hl_n, _skill_n, _cert_n = 1, 200, 2, 5, 0
    elif style == "detailed":
        _intro_n, _intro_len, _hl_n, _skill_n, _cert_n = 3, 500, 4, 10, 4
    else:
        _intro_n, _intro_len, _hl_n, _skill_n, _cert_n = 2, 320, 3, 8, 3

    # Per-job tailoring (v1.1.30): deterministic seed from the job picks the
    # opening/structure/closing variant, and highlights+skills are ranked by
    # overlap with THIS posting — the same CV reads differently for
    # different jobs instead of one stock template repeated verbatim.
    _seed = _job_seed(job)
    _variant = _seed % 4
    _job_text = " ".join(str(job.get(k) or "") for k in
                         ("title", "company", "location", "description", "requirements"))
    intro = _clip_sentences(profile.get("summary", ""), _intro_n, _intro_len)
    highlights = _highlights(profile.get("experience", ""), _hl_n, _job_words(job))
    # Lead with the most job-relevant experience when it clearly beats the
    # generic summary (e.g. loan/delinquency work for a collections role
    # instead of opening with a treasury summary). Deduped from highlights.
    _lead, _lead_src = lead_sentence(profile, job)
    if _lead and _sent_overlap(_lead, _job_words(job)) >= 3:
        intro = _lead
        if _lead_src == "experience":
            highlights = [h for h in highlights if h.lower()[:60] != _lead.lower()[:60]][:_hl_n]
    edu_first = ""
    for sep in (";", "\n"):
        if sep in (profile.get("education") or ""):
            edu_first = (profile.get("education") or "").split(sep)[0].strip()
            break
    if not edu_first:
        edu_first = _clip_sentences(profile.get("education", ""), 1, 160)

    _company = _usable_company(job)
    _openings = [
        f"I am writing to apply for the {title} position{_addr(job)}.",
        f"Please consider my application for the {title} position{_addr(job)}.",
        f"I would like to apply for the {title} role{_addr(job)}.",
        f"My application is for the {title} position{_addr(job)}.",
    ]
    _apply = _openings[(_seed // 4) % 4]
    _intro_blk = ""
    if intro:
        _intro_blk = intro if intro.endswith((".", "!", "?")) else intro + "."
    _hl_blk = ""
    if highlights:
        _hl_blk = "Recent highlights:\n" + "\n".join(f"• {h}" for h in highlights)
    _skills_blk = ""
    if skills:
        _sel = _ranked_skills(skills, _job_text)[:_skill_n]
        _skills_blk = "Relevant skills: " + ", ".join(_sel) + "."
    _edu_blk = ""
    if edu_first:
        _edu_blk = "Education: " + (edu_first if edu_first.endswith((".", "!", "?")) else edu_first + ".")
    # Portfolio link (confirmed profile fact): always rides just before the
    # closing in email bodies AND cover letters (the cover reuses the core
    # blocks minus the closing), so employers can open it without hunting
    # through the attached CV. Blank = omitted, never invented.
    _pf_url = str(profile.get("portfolio_url") or "").strip().rstrip(".,;")
    if _pf_url.lower().startswith("www."):
        _pf_url = "https://" + _pf_url
    _portfolio_blk = f"My portfolio is available at {_pf_url}." if _pf_url else ""
    _cert_blk = ""
    if profile.get("certifications") and _cert_n:
        _cert_items = [s.strip() for s in re.split(r"[;\n]+", profile["certifications"]) if s.strip()][:_cert_n]
        if _cert_items:
            _cert_blk = "Certifications: " + _clip_words(", ".join(_cert_items), 220).rstrip(".") + "."
    _avail_str = _avail(profile)
    _team = _company if _company else "your team"
    _closings = [
        (f"I would welcome the opportunity to discuss how my background fits this role."
         f"{_avail_str} I am available for an interview at your convenience."),
        (f"I would be pleased to discuss how my experience aligns with your needs."
         f"{_avail_str} I can make myself available for an interview at your convenience."),
        (f"Thank you for considering my application — I would welcome a conversation about "
         f"how I can contribute to {_team}.{_avail_str} I am available for an interview at your convenience."),
        (f"I look forward to the chance to discuss my suitability for this position."
         f"{_avail_str} Please let me know a convenient time to talk."),
    ]
    _closing = _closings[_variant]
    if attachments:
        _closing += " Please find my CV attached for your consideration."
    if not (_intro_blk or _hl_blk or _skills_blk or _edu_blk or _cert_blk):
        _core = [_apply, "Please refer to my attached CV for details of my background.", _portfolio_blk, _closing]
    elif _variant == 1:
        _core = [_apply, _intro_blk, _skills_blk, _hl_blk, _edu_blk, _cert_blk, _portfolio_blk, _closing]
    elif _variant == 2:
        _core = [(_apply + (" " + _intro_blk if _intro_blk else "")), _hl_blk, _edu_blk, _skills_blk, _cert_blk, _portfolio_blk, _closing]
    elif _variant == 3:
        _core = [_apply, _hl_blk, _intro_blk, _skills_blk, _cert_blk, _edu_blk, _portfolio_blk, _closing]
    else:
        _core = [_apply, _intro_blk, _hl_blk, _skills_blk, _edu_blk, _cert_blk, _portfolio_blk, _closing]
    blocks = [b for b in _core if b]
    if _company:
        _greetings = [f"Dear Hiring Team at {_company},", f"Dear {_company} Hiring Team,", f"Dear {_company} team,"]
    else:
        _greetings = ["Dear Hiring Manager,", "Dear Hiring Team,", "Hello,"]
    _greeting = _greetings[(_seed // 16) % 3]
    body = f"{_greeting}\n\n" + "\n\n".join(blocks) + "\n\nThank you for your consideration.\n"

    cover_blocks = [f"Application for: {title}{_addr(job)}"] + blocks[:-1] + [
        "I would be glad to provide certificates, transcripts or references on request, and I can attend an interview at a time that suits you."]
    cover = (f"{name}\n{contact}\n\n{_greeting}\n\n"
             + "\n\n".join(cover_blocks)
             + f"\n\nKind regards,\n{name or 'Applicant'}\n{contact}\n")
    # Subject variants all keep the 'Application for {title}' prefix
    # (employers/checklists parse it) and vary only the suffix.
    _subjects = [
        f"Application for {title} - {name}" if name else f"Application for {title}",
        f"Application for {title} — {name}" if name else f"Application for {title}",
        f"Application for {title} | {name}" if name else f"Application for {title}",
        (f"Application for {title} ({_company}) - {name}" if name else f"Application for {title} ({_company})")
        if _company else (f"Application for {title} - {name}" if name else f"Application for {title}"),
    ]
    subject = _subjects[(_seed // 64) % 4]
    return {"subject": subject, "body": body, "cover_letter": cover}


def _addr(job):
    loc = job.get("location") or ""
    return f" ({loc})" if loc and loc.lower() != "remote" else ""


def _avail(profile):
    a = (profile.get("availability") or "").strip()
    return f" Availability: {a}." if a else ""


def fchr(name):
    return f"{name}\n" if name else ""
