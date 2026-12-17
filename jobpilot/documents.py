"""Document text extraction: PDF (PyMuPDF if present), DOCX (python-docx if
present), plain text, and OCR for scanned PDFs / image files — locally via
Tesseract when installed, or via the online OCR.space API when the user
adds a free API key in Settings (no large downloads either way).
Everything degrades gracefully — originals always kept. Profile-field
suggestions come from the built-in section-aware parser below, enhanced by
an AI model when one is configured (Settings → AI agents)."""
import base64, io, json, os, re, shutil, urllib.parse, urllib.request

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

def _local_ocr_available():
    """True when pytesseract + a tesseract binary are usable locally."""
    try:
        import pytesseract  # noqa: F401
    except Exception:
        return False
    cmd = _tesseract_cmd()
    return bool(os.path.isfile(cmd) or shutil.which(cmd))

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
                return "", "no-text-found (OCR read no text from this scanned PDF)"
            return "", f"no-text-found (scanned PDF needs OCR — {OCR_INSTALL_HINT})"
        if low.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")):
            ocr = _ocr_image_bytes(data)
            if ocr:
                return ocr[:60000], "extracted (OCR)"
            if ocr_available():
                return "", "no-text-found (OCR read no text from this image)"
            return "", f"stored (image file — OCR unavailable: {OCR_INSTALL_HINT})"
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

    # --- skills: section tokens first, then known-skill scan -------------------
    from .matching import KNOWN_SKILLS
    pretty = {"Javascript":"JavaScript","Typescript":"TypeScript","Postgresql":"PostgreSQL",
              "Power Bi":"Power BI","C#":"C#","Aws":"AWS"}
    skill_tokens = []
    for line in sections.get("skills", []):
        _dm = re.split(r"\s+[–—-]\s+", line, maxsplit=1)  # "Accounts Payable – Processing, recording…"
        if len(_dm) == 2 and 2 <= len(_dm[0].strip()) <= 40:
            _t0 = _dm[0].strip().strip("•·- ")
            if _t0.lower() not in _HEADERS: skill_tokens.append(_t0)
        for tok in re.split(r"[,;|•·]", line):
            tok = tok.strip().strip("•·- ")
            if 2 <= len(tok) <= 40 and tok.lower() not in _HEADERS: skill_tokens.append(tok)
    for s in KNOWN_SKILLS:
        if s in low:
            label = pretty.get(s.title() if s.islower() else s, s.title() if s.islower() else s)
            if label.lower() not in [t.lower() for t in skill_tokens]: skill_tokens.append(label)
    # dedupe preserving order
    seen, uniq = set(), []
    for t in skill_tokens:
        if t.lower() not in seen: seen.add(t.lower()); uniq.append(t)
    if uniq: out["skills"] = ", ".join(uniq[:25])

    # --- fallbacks when sections are absent --------------------------------------
    if "education" not in out:
        for i, l in enumerate(lines):
            if any(k in l.lower() for k in ["bachelor", "master", "phd", "diploma", "degree"]):
                cand = l + ((" " + lines[i+1]) if i + 1 < len(lines) and len(lines[i+1]) < 90 else "")
                out["education"] = cand.strip()[:300]; break
    if "experience" not in out:
        m = re.search(r"(\d+)\+?\s*(?:years|yrs)[^\n]{0,60}", low)
        if m: out["experience"] = text[max(0, m.start()-40): m.end()+120].replace("\n", " ").strip()[:300]
    if "languages" not in out:
        m = re.search(r"(?:languages?|spoken)\s*[:\-]\s*([A-Za-z ,/&+]+)", text, re.I)
        if m: out["languages"] = m.group(1).strip().strip(",")[:120]
    # Suggested experience ceiling: actual years (from dates/statements) + stretch
    try:
        from .matching import _years as _yrs_fn
        _y = _yrs_fn(out.get("experience", "") + " " + out.get("summary", ""))
        if _y: out["max_years_exp"] = str(min(15, int(_y) + 2))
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
    return {k: v for k, v in out.items() if v and str(v).strip()}
