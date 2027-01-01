"""Document text extraction: PDF (PyMuPDF if present), DOCX (python-docx if
present), plain text, and OCR for scanned PDFs / image files — locally via
Tesseract when installed, or via the online OCR.space API when the user
adds a free API key in Settings (no large downloads either way).
Everything degrades gracefully — originals always kept. Profile-field
suggestions come from the built-in section-aware parser below, enhanced by
an AI model when one is configured (Settings → AI agents)."""
import base64, io, json, math, os, re, shutil, time, urllib.parse, urllib.request

CATEGORIES = ["CV / Resume","Certificate","Transcript","Professional licence","Testimonial",
              "Recommendation letter","Employment letter","Portfolio","Cover letter","Other"]

def classify(filename, text=""):
    n = (filename + " " + (text or "")[:600]).lower()
    if any(k in n for k in ["cv.", "cv_", "resume", "curriculum vitae"]): return "CV / Resume"
    if "transcript" in n: return "Transcript"
    if any(k in n for k in ["recommendation", "reference letter"]): return "Recommendation letter"
    if any(k in n for k in ["testimonial"]): return "Testimonial"
    if any(k in n for k in ["employment letter", "appointment letter", "offer letter"]): return "Employment letter"
    if any(k in n for k in ["certificate", "certification"]): return "Certificate"
    if any(k in n for k in ["licen"]): return "Professional licence"
    if any(k in n for k in ["portfolio"]): return "Portfolio"
    if "cover letter" in n: return "Cover letter"
    return "Other"

OCR_INSTALL_HINT = ("add a free OCR.space API key under Settings → Optional tools "
                    "(online OCR — nothing to install), or install Tesseract OCR + pytesseract")

def _tesseract_cmd():
    """Tesseract executable: Settings (Optional tools) → TESSERACT_CMD env →
    PATH lookup. Consults settings only when the DB is already connected
    (no side-effect connects from document handling)."""
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is not None:
            v = (_db.get_settings().get("tesseract_cmd") or "").strip()
            if v: return v
    except Exception:
        pass
    return os.environ.get("TESSERACT_CMD") or shutil.which("tesseract") or "tesseract"

def _settings():
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is not None:
            return _db.get_settings()
    except Exception:
        pass
    return {}

def ocr_online_available():
    """True when the user configured an OCR.space API key (online OCR)."""
    return bool((_settings().get("ocr_space_key") or "").strip())

_OCR_CACHE = {"at": 0.0, "cmd": None, "val": False}


def _local_ocr_available():
    """True when pytesseract + a tesseract binary are usable locally (cached
    60s per tesseract command: status payloads ask on every load)."""
    cmd = _tesseract_cmd()
    now = time.time()
    if _OCR_CACHE["cmd"] == cmd and now - _OCR_CACHE["at"] < 60:
        return _OCR_CACHE["val"]
    try:
        import pytesseract  # noqa: F401
        val = bool(os.path.isfile(cmd) or shutil.which(cmd))
    except Exception:
        val = False
    _OCR_CACHE.update(at=now, cmd=cmd, val=val)
    return val

def ocr_available():
    """OCR via local Tesseract or the online OCR API (either is enough)."""
    return _local_ocr_available() or ocr_online_available()

def _ocr_online_bytes(data):
    """OCR one image via the OCR.space API (user's own free key from
    Settings). The image leaves this PC only because the user configured
    the key — with no key this is never called."""
    key = (_settings().get("ocr_space_key") or "").strip()
    if not key:
        return ""
    mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    body = urllib.parse.urlencode({
        "apikey": key, "OCREngine": "2", "scale": "true", "language": "eng",
        "base64Image": f"data:{mime};base64," + base64.b64encode(data).decode(),
    }).encode()
    req = urllib.request.Request("https://api.ocr.space/parse/image", data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        out = json.loads(r.read().decode("utf-8", "ignore"))
    if out.get("IsErroredOnProcessing"):
        raise RuntimeError(str(out.get("ErrorMessage") or "OCR API error")[:200])
    results = out.get("ParsedResults") or []
    return (results[0].get("ParsedText") or "").strip() if results else ""

def _ocr_image_bytes(data):
    """OCR one image (PNG/JPG bytes) -> text. Local Tesseract first, then
    the online API when configured; '' when neither is available."""
    if _local_ocr_available():
        try:
            import pytesseract
            from PIL import Image
            pytesseract.pytesseract.tesseract_cmd = _tesseract_cmd()
            return pytesseract.image_to_string(Image.open(io.BytesIO(data))).strip()
        except Exception:
            pass  # fall through to online OCR when configured
    if ocr_online_available():
        try:
            return _ocr_online_bytes(data)
        except Exception:
            return ""
    return ""

def _ocr_pdf(doc, max_pages=12):
    """Render PDF pages to images and OCR them (scanned PDFs)."""
    if not ocr_available():
        return ""
    try:
        import pymupdf
        zoom = pymupdf.Matrix(2, 2)
    except Exception:
        return ""
    parts = []
    for page in list(doc)[:max_pages]:
        try:
            png = page.get_pixmap(matrix=zoom).tobytes("png")
            parts.append(_ocr_image_bytes(png))
        except Exception:
            continue
    return "\n".join(p for p in parts if p).strip()

def extract(filename, data):
    """Returns (text, status)."""
    low = filename.lower()
    try:
        if low.endswith(".pdf"):
            try:
                import pymupdf
                doc = pymupdf.open(stream=data, filetype="pdf")
                text = "\n".join(p.get_text() for p in doc)
            except ImportError:
                import fitz
                doc = fitz.open(stream=data, filetype="pdf")
                text = "\n".join(p.get_text() for p in doc)
            if len(text.strip()) >= 40:
                return text.strip()[:60000], "extracted"
            # Scanned / image-only PDF: fall through to OCR when available.
            ocr = _ocr_pdf(doc)
            if ocr:
                return ocr[:60000], "extracted (OCR)"
            if text.strip():
                return text.strip()[:60000], "extracted (partial text layer)"
            if ocr_available():
                return "", "needs OCR (scanned PDF — OCR read no text)"
            return "", "needs OCR (scanned PDF)"
        if low.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")):
            ocr = _ocr_image_bytes(data)
            if ocr:
                return ocr[:60000], "extracted (OCR)"
            if ocr_available():
                return "", "needs OCR (image — OCR read no text)"
            return "", "stored — needs OCR (image file)"
        if low.endswith(".docx"):
            import docx
            d = docx.Document(io.BytesIO(data))
            parts = [p.text for p in d.paragraphs if p.text.strip()]
            for t in d.tables:
                for r in t.rows:
                    parts.append(" | ".join(c.text for c in r.cells))
            text = "\n".join(parts)
            return text.strip()[:60000], ("extracted" if text.strip() else "no-text-found")
        if low.endswith((".txt", ".md", ".csv")):
            return data.decode("utf-8", "ignore").strip()[:60000], "extracted"
    except Exception as e:
        return "", f"extraction-failed: {type(e).__name__}"
    return "", "stored (no text extraction for this file type in local MVP)"

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(\+?\d[\d\s\-()]{7,}\d)")

_HEADERS = {
    "summary": r"professional summary|summary|profile|about me|objective|career objective",
    "experience": r"work experience|professional experience|employment history|work history|experience",
    "education": r"education|academic background|educational background|qualifications",
    "skills": r"skills|technical skills|core competencies|competencies|expertise|key skills",
    "certifications": r"certifications?|certificates|professional certifications|licenses?|licences?",
    "languages": r"languages?|spoken languages?",
}
_HEADER_RE = re.compile(r"^(" + "|".join(_HEADERS.values()) + r")\s*:?$", re.I)
_INLINE_RE = re.compile(r"^(skills?|languages?|location|certifications?)\s*:\s*(.+)$", re.I)

def _clean_line(s):
    return re.sub(r"^[\s\-•·*#>]+", "", (s or "").strip()).strip()

# --- Extensive CV analysis helpers (v1.1.30) --------------------------------
# Keyword universes scanned (word-boundary, presence-only — nothing is ever
# suggested that the CV does not actually mention) on top of the section
# tokens and matching.KNOWN_SKILLS. Covers the professions whose CVs the
# finance-heavy KNOWN_SKILLS list used to return almost empty for.
_EXTENDED_SKILLS = [
    # healthcare
    "patient care", "nursing", "wound care", "iv therapy", "intravenous therapy",
    "triage", "phlebotomy", "midwifery", "clinical documentation", "infection control",
    "pharmacy", "dispensing", "medical records", "vital signs", "emergency care",
    "catheterization", "home-based care",
    # education
    "teaching", "lesson planning", "classroom management", "curriculum development",
    "student assessment", "special needs education", "e-learning", "tutoring",
    "educational leadership",
    # logistics / supply chain
    "inventory management", "warehouse management", "procurement", "logistics",
    "dispatch", "freight", "customs clearing", "stock control", "fleet management",
    # sales / marketing
    "digital marketing", "social media marketing", "content marketing",
    "customer acquisition", "business development", "market research", "branding",
    "advertising", "sales strategy", "key account management",
    # admin / HR
    "office administration", "records management", "onboarding",
    "performance management", "human resource management", "staff supervision",
    # construction / engineering / trades
    "construction", "site supervision", "carpentry", "plumbing",
    "electrical installation", "welding", "quantity surveying", "building surveying",
    "auto mechanics", "motor vehicle mechanics", "machinery maintenance",
    # IT beyond the basics already in KNOWN_SKILLS
    "it support", "technical support", "network administration", "cybersecurity",
    "cloud computing", "machine learning", "web development", "software testing",
    "data entry", "database management", "systems administration",
    # finance adjacent phrasing CVs actually use
    "debt collection", "loan processing", "credit risk", "insurance underwriting",
    "mortgage lending", "cash handling", "petty cash", "bank reconciliations",
    # general professional
    "report writing", "attention to detail", "time management", "problem solving",
    "presentation skills", "negotiation", "customer service", "client relations",
]

_CERT_SCAN = [
    "CPA", "ACCA", "CFA", "PMP", "PRINCE2", "CISSP", "CISA", "CIA", "FRM",
    "AWS Certified", "Google Certified", "Microsoft Certified", "Oracle Certified",
    "Tableau Certified", "CCNA", "CompTIA", "SHRM", "CIPD", "NEBOSH",
    "Six Sigma", "Lean Six Sigma", "Scrum Master", "Certified Scrum",
]

_INDUSTRY_KEYWORDS = [
    ("Banking & Finance", ["accountant", "treasury", "banking", "loan", "credit",
                            "payments", "reconcil", "audit", "finance", "payables",
                            "receivables", "bookkeep"]),
    ("Healthcare", ["nurse", "nursing", "patient", "clinical", "hospital",
                    "pharmacy", "doctor", "medical", "midwifery", "phlebotomy"]),
    ("Education", ["teacher", "teaching", "lecturer", "curriculum", "school",
                   "student assessment", "tutor"]),
    ("Logistics & Supply Chain", ["logistics", "warehouse", "procurement",
                                  "inventory", "freight", "supply chain", "dispatch"]),
    ("Information Technology", ["software", "developer", "it support", "network",
                                "programmer", "data analyst", "systems"]),
    ("Sales & Marketing", ["sales", "marketing", "business development", "branding",
                           "advertising", "customer acquisition"]),
    ("Government & NGO", ["county government", "ministry", "non-governmental",
                          "donor", "programme officer", "humanitarian"]),
    ("Construction & Engineering", ["construction", "site supervision", "engineering",
                                    "carpentry", "plumbing", "welding", "surveying"]),
]

_DATE_ANY_RE = re.compile(
    r"(\d{4}\s*(?:to|-|–|—)\s*(?:\d{4}|present|current|date)|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*\d{4}|"
    r"\d{1,2}/\d{4})", re.I)

def _experience_months(text):
    """Total months across every employment date range in `text`, intervals
    merged so overlapping roles never double-count. Handles 'Jul 2025-Jul
    2026', 'Feb-Jun 2025', 'Jan 2023 - Present', '03/2021 - 06/2023' and
    year-only '2019-2022' / '2020 - Present' ranges. Caller scopes this to
    experience text, so education spans do not inflate the total."""
    import datetime as _dt
    t = (text or "").lower()
    _today = _dt.date.today()
    now_idx = _today.year * 12 + _today.month
    _MON = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
            "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
    _MP = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
    iv = []
    def _add(s, e):
        if e > s: iv.append((s, e))
    for a, ya, b, yb in re.findall(_MP + r"\s+(\d{4})\s*(?:to|-|–|—)\s*" + _MP + r"\s+(\d{4})", t):
        _add(int(ya) * 12 + _MON[a[:3]], int(yb) * 12 + _MON[b[:3]])
    for a, b, y in re.findall(_MP + r"\s*[-–—]\s*" + _MP + r"\s+(\d{4})", t):
        _add(int(y) * 12 + _MON[a[:3]], int(y) * 12 + _MON[b[:3]])
    for a, ya in re.findall(_MP + r"\s+(\d{4})\s*(?:to|-|–|—)\s*(?:present|current|date|now)\b", t):
        _add(int(ya) * 12 + _MON[a[:3]], now_idx)
    for ma, ya, mb, yb in re.findall(r"(\d{1,2})/(\d{4})\s*(?:to|-|–|—)\s*(\d{1,2})/(\d{4})", t):
        if 1 <= int(ma) <= 12 and 1 <= int(mb) <= 12:
            _add(int(ya) * 12 + int(ma), int(yb) * 12 + int(mb))
    for ma, ya in re.findall(r"(\d{1,2})/(\d{4})\s*(?:to|-|–|—)\s*(?:present|current|date|now)\b", t):
        if 1 <= int(ma) <= 12:
            _add(int(ya) * 12 + int(ma), now_idx)
    for ya in re.findall(r"(?<!\d)(\d{4})\s*(?:to|-|–|—)\s*(?:present|current|date|now)\b", t):
        _add(int(ya) * 12 + 1, now_idx)
    for ya, yb in re.findall(r"(?<!\d)(\d{4})\s*(?:to|-|–|—)\s*(\d{4})(?!\d)", t):
        _add(int(ya) * 12 + 1, int(yb) * 12 + 1)
    if not iv: return 0
    iv.sort()
    total, cs, ce = 0, iv[0][0], iv[0][1]
    for s, e in iv[1:]:
        if s <= ce:
            ce = max(ce, e)
        else:
            total += ce - cs; cs, ce = s, e
    total += ce - cs
    return min(total, 50 * 12)

def suggest_profile_fields(text):
    """Built-in offline Document Engine (open-source heuristics, no AI needed):
    section-aware CV parsing. Suggestions ONLY — the user reviews/edits them
    before anything is saved. When an AI model is configured, its extraction
    is merged over these; when not, this engine still does the job locally."""
    out = {}
    if not text: return out
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    low = text.lower()

    # --- contact facts -------------------------------------------------------
    m = EMAIL_RE.search(text)
    if m: out["email"] = m.group(0)
    # Phone: prefer the labelled Tel/Phone line — a bare scan otherwise grabs
    # the P.O. BOX postcode ("57186-00200") that sits right above it.
    _cands = []
    _lm = re.search(r"(?:tel(?:ephone)?|phone|mobile|cell)\s*(?:no\.?)?\s*[:.)-]?\s*(\+?\d[\d\s\-()]{7,}\d)", text, re.I)
    if _lm: _cands.append(_lm.group(1))
    _cands += [mm.group(1) for mm in PHONE_RE.finditer(text)]
    for _cand0 in _cands:
        cand = _cand0.strip()
        if len(re.sub(r"\D", "", cand)) < 9: continue
        if re.match(r"(?:19|20)\d\d[-/]\d\d[-/]\d\d", cand): continue
        if re.fullmatch(r"\d{5}[- ]\d{5}", cand): continue  # postal-code shaped, not a phone
        out["phone"] = cand; break
    # Portfolio link from the header block ("Portfolio: https://…" on CVs
    # that carry one) — suggested like every other field, never auto-saved.
    _pm = re.search(r"portfolio\s*[:\-]?\s*((?:https?://|www\.)[^\s|\"'<>]+)", text, re.I)
    if _pm:
        _pf = _pm.group(1).strip().rstrip(".,;")
        if _pf.lower().startswith("www."):
            _pf = "https://" + _pf
        out["portfolio_url"] = _pf[:300]

    # --- section-aware parse ---------------------------------------------------
    sections = {k: [] for k in _HEADERS}
    current = None
    for raw in lines:
        # Section headings in real CVs are phrases ("CAREER PROFILE SUMMARY",
        # "EDUCATION BACKGROUND", "KEY SKILLS AND COMPETENCIES ACQUIRED") —
        # match a header keyword inside a short heading line, not fullmatch.
        head_low = raw.lower().rstrip(":").strip()
        _hk = None
        if len(head_low.split()) <= 7:
            for key, pat in _HEADERS.items():
                if re.search(r"\b(?:" + pat + r")\b", head_low): _hk = key; break
        if _hk:
            current = _hk; continue
        if re.match(r"(training|awards?|projects?|references?|hobbies|interests|declaration|referees)\b", head_low):
            current = None  # known non-profile section: stop appending to the previous one
            continue
        im = _INLINE_RE.match(raw)
        if im and im.group(1).lower() in ("skill", "skills", "language", "languages", "certification", "certifications"):
            key = "skills" if "skill" in im.group(1).lower() else ("languages" if "language" in im.group(1).lower() else "certifications")
            sections[key].append(_clean_line(im.group(2)))
            continue
        if current:
            sections[current].append(_clean_line(raw))
    def sec_text(key, limit=500, max_lines=8):
        parts = [p for p in sections.get(key, []) if p][:max_lines]
        return " ".join(parts)[:limit].strip()
    if sec_text("summary"): out["summary"] = sec_text("summary", 900, 10)
    if sec_text("experience", 1800, 24): out["experience"] = sec_text("experience", 1800, 24)
    if sec_text("education", 600, 8): out["education"] = sec_text("education", 600, 8)
    if sec_text("certifications", 600, 8): out["certifications"] = sec_text("certifications", 600, 8)
    if sec_text("languages", 150, 3): out["languages"] = sec_text("languages", 150, 3).strip(",")[:150]

    # --- skills: section tokens first, then known/extended keyword scan --------
    from .matching import KNOWN_SKILLS, _skill_present
    pretty = {"Javascript":"JavaScript","Typescript":"TypeScript","Postgresql":"PostgreSQL",
              "Power Bi":"Power BI","C#":"C#","Aws":"AWS","Hr":"HR","Sap":"SAP","Sql":"SQL"}
    skill_tokens = []
    for line in sections.get("skills", []):
        _dm = re.split(r"\s+[–—-]\s+", line, maxsplit=1)  # "Accounts Payable – Processing, recording…"
        if len(_dm) == 2 and 2 <= len(_dm[0].strip()) <= 40:
            _t0 = _dm[0].strip().strip("•·- ")
            if _t0.lower() not in _HEADERS: skill_tokens.append(_t0)
        for tok in re.split(r"[,;|•·/]", line):
            tok = tok.strip().strip("•·- ")
            # drop proficiency tails: "Excel (advanced)", "SQL - intermediate"
            tok = re.sub(r"\s*(?:[-–—(/]\s*)?(advanced|intermediate|beginner|expert|proficient|fluent|basic)\b.*$", "", tok, flags=re.I).strip(" •·-()")
            if 2 <= len(tok) <= 40 and tok.lower() not in _HEADERS: skill_tokens.append(tok)
    _have = {t.lower() for t in skill_tokens}
    # Word-boundary scan (substring matching used to hallucinate e.g. "HR"
    # from "through") over the KNOWN_SKILLS + extended universes; a keyword
    # is suggested only when the CV actually mentions it.
    for s in list(KNOWN_SKILLS) + _EXTENDED_SKILLS:
        if _skill_present(s, text):
            label = pretty.get(s.title() if s.islower() else s, s.title() if s.islower() else s)
            if label.lower() not in _have:
                skill_tokens.append(label); _have.add(label.lower())
    # dedupe preserving order
    seen, uniq = set(), []
    for t in skill_tokens:
        if t.lower() not in seen: seen.add(t.lower()); uniq.append(t)
    if uniq: out["skills"] = ", ".join(uniq[:40])

    # --- certifications: known credentials anywhere in the CV --------------------
    _cert_text = out.get("certifications", "")
    _found_certs = []
    for _cert in _CERT_SCAN:
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(_cert) + r"(?![A-Za-z0-9])", text, re.I) \
                and _cert.lower() not in _cert_text.lower():
            _found_certs.append(_cert)
    if _found_certs:
        out["certifications"] = ((_cert_text + ", ") if _cert_text else "") + ", ".join(_found_certs)

    # --- availability + industries (from what the CV actually says) ---------------
    _av = re.search(r"(immediately available|available immediately|available now|"
                    r"notice period\s*[:\-]?\s*[^\n.;]{0,30}|"
                    r"\d+\s*(?:month|week)s?\s+notice)", text, re.I)
    if _av: out["availability"] = _av.group(0).strip().strip(" .")[:80]
    _corpus = (" ".join(sections.get("skills", [])) + " " + out.get("summary", "") + " "
               + out.get("experience", "")).lower()
    _ind_hits = []
    for _label, _kws in _INDUSTRY_KEYWORDS:
        _hits = sum(1 for _k in _kws if _k in _corpus)
        if _hits: _ind_hits.append((_hits, _label))
    _ind_hits.sort(key=lambda x: -x[0])
    _inds = [_l for _h, _l in _ind_hits if _h >= 2] or ([_ind_hits[0][1]] if _ind_hits else [])
    if _inds: out["industries"] = ", ".join(_inds[:3])

    # --- fallbacks when sections are absent --------------------------------------
    if "education" not in out:
        for i, l in enumerate(lines):
            if any(k in l.lower() for k in ["bachelor", "master", "phd", "diploma", "degree"]):
                cand = l
                # institution on a following short line ("University of …")
                _inst = ""
                for _nxt in lines[i+1:i+3]:
                    if len(_nxt) < 90 and re.search(r"universit|college|institute|school|academy", _nxt, re.I):
                        _inst = _nxt; break
                if _inst:
                    cand += " " + _inst
                elif i + 1 < len(lines) and len(lines[i+1]) < 90:
                    cand += " " + lines[i+1]
                out["education"] = cand.strip()[:300]; break
    if "experience" not in out:
        # Role blocks around date ranges ("Analyst at Acme" / "Jan 2021 - Present")
        _blocks = []
        for i, l in enumerate(lines):
            if _DATE_ANY_RE.search(l):
                _head = ""
                if i > 0 and not _DATE_ANY_RE.search(lines[i-1]) and len(lines[i-1]) < 100:
                    _head = lines[i-1] + " "
                _tail = " ".join(lines[i+1:i+3])
                _blocks.append((_head + l + " " + _tail).strip())
        if _blocks:
            out["experience"] = " ".join(_blocks[:4])[:1800]
        else:
            m = re.search(r"(\d+)\+?\s*(?:years|yrs)[^\n]{0,60}", low)
            if m: out["experience"] = text[max(0, m.start()-40): m.end()+120].replace("\n", " ").strip()[:300]
    if "languages" not in out:
        m = re.search(r"(?:languages?|spoken)\s*[:\-]\s*([A-Za-z ,/&+]+)", text, re.I)
        if m: out["languages"] = m.group(1).strip().strip(",")[:120]
    # Suggested experience ceiling (max_years_exp): total years approximated
    # from merged employment date ranges (experience section, so education
    # spans don't inflate it) and explicit statements — then +1 stretch.
    # e.g. roles totalling 1.5y -> cap 3 (matcher hard-fails only above
    # cap+2, and flags the cap..cap+2 band as stretch).
    try:
        from .matching import _years as _yrs_fn
        _months = _experience_months(" ".join(sections.get("experience", [])) + " " + out.get("summary", ""))
        _y = _yrs_fn(out.get("experience", "") + " " + out.get("summary", ""))
        _total = max(_months / 12 if _months else 0, _y or 0)
        if _total: out["max_years_exp"] = str(max(1, min(15, math.ceil(_total) + 1)))
    except Exception:
        pass

    # --- name (first plausible person-name line in the header block) -------------
    _title_words = {"curriculum","vitae","resume","cv","summary","experience","education","skills",
                    "phone","email","address","location","linkedin","portfolio","profile"}
    for l in lines[:6]:
        words = l.split()
        if EMAIL_RE.search(l) or any(w.lower().strip(":") in _title_words for w in words): continue
        if 2 <= len(words) <= 5 and all(re.fullmatch(r"[A-Za-zÀ-ÿ.'-]+", w) for w in words):
            out["full_name"] = l[:80]; break
    if "full_name" not in out and lines and 2 <= len(lines[0].split()) <= 5 and not EMAIL_RE.search(lines[0]):
        out["full_name"] = lines[0][:80]

    # --- location: explicit label, else a known country in the header block ------
    m = re.search(r"(?:location|based in|address)\s*[:\-]\s*([A-Za-z][A-Za-z ,]{2,40})", text, re.I)
    if m: out["location"] = m.group(1).strip()[:80]
    else:
        try:
            from .matching import COUNTRIES
            for l in lines[:12]:
                ll = l.lower()
                for country in COUNTRIES:
                    if re.search(r"(?<![a-z])" + re.escape(country) + r"(?![a-z])", ll):
                        out["location"] = l.strip(" |·-")[:80]; break
                if "location" in out: break
        except Exception:
            pass

    # --- target titles: the profession template this CV demonstrably fits ----
    # (exact template titles found in the CV text; suggestion only, the user
    # reviews/edits before saving — see professions.match_template)
    if "target_titles" not in out:
        try:
            from .professions import match_template
            _tpl = match_template(text)
            if _tpl: out["target_titles"] = ", ".join(_tpl["target_titles"])
        except Exception:
            pass
    return {k: v for k, v in out.items() if v and str(v).strip()}
