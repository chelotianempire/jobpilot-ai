"""Application content generator. Uses ONLY confirmed profile facts —
if a field is blank it is omitted, never invented.

Structure (emails and cover letters): greeting, a short applying-for
paragraph, 1-2 summary sentences, metric-backed highlight bullets, a skills
line and one education line — never a dumped CV. Long facts are clipped at
sentence/word boundaries, never mid-word. Email bodies carry NO sign-off
block (the sender's own signature is appended at send time); cover letters
keep theirs as printed documents."""
import re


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

def _highlights(experience, limit=3):
    """Up to `limit` complete, metric-bearing sentences from the experience
    text — the achievements a hiring manager actually scans for."""
    def score(s):
        sl = s.lower(); sc = 0
        if re.search(r"\d", s): sc += 2
        if "%" in s: sc += 2
        if any(k in sl for k in ("kes", "million", "billion",
                                 "branches", "reduced", "increased", "managed",
                                 "delivered", "processed", "reconciled", "led")): sc += 1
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

    intro = _clip_sentences(profile.get("summary", ""), _intro_n, _intro_len)
    highlights = _highlights(profile.get("experience", ""), _hl_n)
    edu_first = ""
    for sep in (";", "\n"):
        if sep in (profile.get("education") or ""):
            edu_first = (profile.get("education") or "").split(sep)[0].strip()
            break
    if not edu_first:
        edu_first = _clip_sentences(profile.get("education", ""), 1, 160)

    blocks = [f"I am writing to apply for the {title} position{_addr(job)}."]
    if intro:
        if not intro.endswith((".", "!", "?")):
            intro += "."
        blocks.append(intro)
    if highlights:
        blocks.append("Recent highlights:\n" + "\n".join(f"• {h}" for h in highlights))
    if skills:
        blocks.append("Relevant skills: " + ", ".join(skills[:_skill_n]) + ".")
    if edu_first:
        blocks.append("Education: " + (edu_first if edu_first.endswith((".", "!", "?")) else edu_first + "."))
    if profile.get("certifications") and _cert_n:
        _cert_items = [s.strip() for s in re.split(r"[;\n]+", profile["certifications"]) if s.strip()][:_cert_n]
        if _cert_items:
            blocks.append("Certifications: " + _clip_words(", ".join(_cert_items), 220).rstrip(".") + ".")
    if not (intro or highlights or skills or edu_first or profile.get("certifications")):
        blocks.append("Please refer to my attached CV for details of my background.")
    avail = _avail(profile)
    closing = (f"I would welcome the opportunity to discuss how my background fits this role."
               f"{avail} I am available for an interview at your convenience.")
    if attachments:
        closing += " Please find my CV attached for your consideration."
    blocks.append(closing)
    body = f"Dear Hiring Team at {company},\n\n" + "\n\n".join(blocks) + "\n\nThank you for your consideration.\n"

    cover_blocks = [f"Application for: {title}{_addr(job)}"] + blocks[:-1] + [
        "I would be glad to provide certificates, transcripts or references on request, and I can attend an interview at a time that suits you."]
    cover = (f"{name}\n{contact}\n\nDear Hiring Team at {company},\n\n"
             + "\n\n".join(cover_blocks)
             + f"\n\nKind regards,\n{name or 'Applicant'}\n{contact}\n")
    subject = f"Application for {title} - {name}" if name else f"Application for {title}"
    return {"subject": subject, "body": body, "cover_letter": cover}


def _addr(job):
    loc = job.get("location") or ""
    return f" ({loc})" if loc and loc.lower() != "remote" else ""


def _avail(profile):
    a = (profile.get("availability") or "").strip()
    return f" Availability: {a}." if a else ""


def fchr(name):
    return f"{name}\n" if name else ""
