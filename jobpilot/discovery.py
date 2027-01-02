"""Online job discovery from permitted public feeds/APIs (no keys needed).

Sources: Remotive, RemoteOK, Arbeitnow, MyJobMag Kenya, BrighterMonday Kenya,
JobWebKenya, Career Point Kenya, Jobs in Kenya (.co.ke) and the user's direct
company career-page watchlist (including Greenhouse/Lever boards). Emails are
only taken when an employer explicitly lists one in the posting — never guessed.
"""
import datetime, html, json, re, time, urllib.parse, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser

UA = {"User-Agent": "JobPilotAI/1.0 (local app; +https://example.invalid)"}
_HTML_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/131.0 Safari/537.36", "Accept": "text/html"}


class _Strip(HTMLParser):
    _SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if (tag or "").lower() in self._SKIP:
            self._skip += 1

    def handle_endtag(self, tag):
        if (tag or "").lower() in self._SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, d):
        if not self._skip:
            self.out.append(d)


def strip_html(s):
    if not s:
        return ""
    p = _Strip()
    try:
        p.feed(html.unescape(str(s)))
    except Exception:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(s))).strip()
    return re.sub(r"\s+", " ", " ".join(p.out)).strip()


# --- Employer application email extraction --------------------------------
# Known job-board / portal domains: a board's own service address is never
# the employer's application email.
BOARD_EMAIL_DOMAINS = ("myjobmag.co.ke", "myjobmag.com", "brightermonday.co.ke",
                       "jobwebkenya.com", "careerpointkenya.co.ke", "jobsinkenya.co.ke",
                       "kenyanjobs.blogspot.com", "fuzu.com", "corporatestaffing.co.ke",
                       "ajiraplex.com", "jobopenings.co.ke", "cazini.co.ke",
                       "onlinejobs.christech.co.ke", "christech.co.ke", "linkedin.com",
                       "vacancy.co.ke", "work.ke", "jobooro.com", "careerjet.co.ke",
                       "careerjet.com", "indeed.com")
_BAD_EMAIL_LOCAL = ("noreply", "no-reply", "no_reply", "donotreply", "do-not-reply",
                    "do_not_reply", "mailer-daemon", "postmaster", "privacy", "dpo",
                    "dataprotection", "data-protection", "abuse", "example",
                    "application-assistance", "applicationassistance", "application_assistance")
_BAD_EMAIL_DOMAINS = ("example.com", "example.org", "example.net", "sentry.io")
# TLDs accepted for longer-than-2-letter endings. Two-letter endings are all
# country codes (ke, uk, co, ...) and accepted as-is. This rejects sentence
# fragments that look like addresses ("Accountant@Synnefa.This").
_GTLD = {
    "com", "org", "net", "edu", "gov", "mil", "int", "info", "biz", "name", "pro",
    "africa", "agency", "app", "art", "asia", "bank", "care", "career", "careers",
    "charity", "church", "cloud", "club", "coffee", "college", "community", "company",
    "consulting", "coop", "data", "design", "dev", "digital", "email", "energy",
    "engineering", "events", "farm", "finance", "financial", "foundation", "global",
    "group", "health", "holdings", "hospital", "host", "hotel", "institute",
    "insurance", "international", "investments", "irish", "jobs", "law", "legal",
    "life", "limited", "llc", "llp", "ltd", "management", "market", "media", "money",
    "news", "ngo", "one", "online", "partners", "plus", "press", "properties",
    "property", "realestate", "rehab", "rentals", "report", "restaurant", "run",
    "school", "services", "shop", "site", "solutions", "space", "store", "studio",
    "support", "systems", "tax", "team", "tech", "technology", "tel", "tips", "today",
    "tools", "travel", "trust", "university", "ventures", "villas", "vision", "world",
    "zone",
}
_BAD_EMAIL_CONTEXT = re.compile(
    r"(technical\s+difficult|for\s+assistance|for\s+help|for\s+enquir|for\s+inquir|"
    r"any\s+questions?|data\s+protection|privacy\s+(?:policy|notice|statement)|"
    r"unsubscribe|do\s+not\s+reply|not\s+monitored|for\s+clarification|technical\s+support|"
    r"application\s+assistance|application-assistance|reasonable\s+accommodation|"
    r"accessible\s+format|report\s+(?:a\s+)?(?:fraud|scam|suspicious)|recruitment\s+fraud)",
    re.I)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_OBF_AT = re.compile(r"\s*(?:\[\s*at\s*\]|\(\s*at\s*\)|\{\s*at\s*\}|&#64;|&commat;)\s*", re.I)
_OBF_DOT = re.compile(r"\s*(?:\[\s*dot\s*\]|\(\s*dot\s*\)|\{\s*dot\s*\})\s*", re.I)
# Bare obfuscation only with the literal word "dot" (never sentence periods,
# which turned "Accountant at Synnefa. This…" into a fake address).
_TEXT_OBF = re.compile(
    r"\b([A-Za-z0-9._%+-]+)\s+(?:at|@)\s+([A-Za-z0-9-]+(?:\s+dot\s+[A-Za-z0-9-]+)+)\b",
    re.I)
_APPLY_MARKERS = (
    "method of application", "mode of application", "how to apply",
    "application instructions", "application procedure", "to apply",
    "apply now", "interested candidates", "qualified applicants",
    "qualified candidates", "send your application", "applications should be sent",
    "applications should be submitted", "applications to", "submit your application",
    "submit your cv", "submit your resume", "send your cv", "send your resume",
    "apply by email", "apply via email", "email your application", "email your cv",
)
_APPLY_MARKER_RE = re.compile("|".join(re.escape(x) for x in _APPLY_MARKERS), re.I)
_ACTION_NEAR = re.compile(
    r"\b(?:send|e-?mail|forward|submit|apply|application|applicants?|cv|resume|"
    r"cover\s+letter|recruit(?:ment|ing)?|vacanc(?:y|ies)|careers?|jobs?)\b", re.I)
_PAGE_HAS_APPLY = re.compile(
    r"\b(?:apply|application|applicants?|vacanc(?:y|ies)|recruit(?:ment|ing)?|submit|"
    r"send\s+(?:your\s+)?(?:cv|resume|application)|how\s+to\s+apply)\b", re.I)


# Kept as public aliases used elsewhere/tests.
EMAIL_RE = _EMAIL_RE


def _deobfuscate(text):
    t = html.unescape(text or "")
    t = _OBF_AT.sub("@", t)
    t = _OBF_DOT.sub(".", t)

    def _rep(m):
        dom = re.sub(r"\s+dot\s+", ".", m.group(2), flags=re.I)
        return f"{m.group(1)}@{dom}"

    return _TEXT_OBF.sub(_rep, t)


def _valid_tld(tld):
    tld = (tld or "").lower()
    if len(tld) == 2 and tld.isalpha():
        return True
    return tld in _GTLD


def _clean_email(email):
    e = html.unescape(email or "").strip().strip(".,;:<>()[]{}\"'“”‘’")
    if not e or "@" not in e:
        return ""
    e = urllib.parse.unquote(e)
    if e.lower().startswith("mailto:"):
        e = e[7:]
    e = e.strip().strip(".,;:<>()[]{}\"'“”‘’")
    if e.count("@") != 1:
        return ""
    local, dom = e.rsplit("@", 1)
    local_l = local.lower()
    dom_l = dom.lower().rstrip(".")
    if (not local_l or "." not in dom_l or not re.fullmatch(r"[a-z0-9.-]+", dom_l)
            or not re.fullmatch(r"[a-z0-9._%+-]+", local_l)
            or ".." in dom_l or dom_l.startswith(".")):
        return ""
    labels = dom_l.split(".")
    if any(not x or len(x) > 63 or x.startswith("-") or x.endswith("-") for x in labels):
        return ""
    if not _valid_tld(labels[-1]):
        return ""
    if any(x in local_l for x in _BAD_EMAIL_LOCAL):
        return ""
    if any(dom_l == d or dom_l.endswith("." + d) for d in BOARD_EMAIL_DOMAINS):
        return ""
    if any(x in dom_l for x in _BAD_EMAIL_DOMAINS):
        return ""
    if re.search(r"\.(?:png|jpe?g|gif|webp|svg|css|js)$", dom_l):
        return ""
    return e


def _bad_email_context(t, start, end):
    around = t[max(0, start - 110):min(len(t), end + 70)]
    return bool(_BAD_EMAIL_CONTEXT.search(around))


def _email_occs(t):
    out = []
    for m in _EMAIL_RE.finditer(t or ""):
        e = _clean_email(m.group(0))
        if e:
            out.append((e, m.start(), m.end()))
    return out


def find_apply_email(text):
    """Explicit employer application address only (never guessed)."""
    t = _deobfuscate(text)
    if not t:
        return ""
    occs = _email_occs(t)
    if not occs:
        return ""
    # 1) email inside an explicit apply / method-of-application section
    for m in _APPLY_MARKER_RE.finditer(t):
        end = min(len(t), m.end() + 1000)
        for e, s, en in occs:
            if m.start() <= s < end and not _bad_email_context(t, s, en):
                return e
    # 2) email directly after action wording ("send your CV to x@y", "apply: x@y")
    for e, s, en in occs:
        if _bad_email_context(t, s, en):
            continue
        before = t[max(0, s - 220):s]
        after = t[en:min(len(t), en + 100)]
        if _ACTION_NEAR.search(before) and re.search(
                r"(?:to|at|via|email|e-?mail|:|\bcontact)\s*$", before, re.I):
            return e
        if re.search(r"^\s*(?:to\s+apply|for\s+applications?|for\s+consideration)", after, re.I):
            return e
    # 3) any plausible non-generic email in a posting that actually talks about applying
    if _PAGE_HAS_APPLY.search(t):
        for e, s, en in occs:
            if not _bad_email_context(t, s, en):
                return e
    return ""


def expand_mailto_html(raw_html):
    """Turn <a href="mailto:x@y">Apply</a> into visible text + address so
    hidden mailto links are not lost when HTML is stripped to text."""
    def repl(m):
        em = _clean_email(urllib.parse.unquote(m.group(1) or ""))
        label = strip_html(m.group(2) or "")
        if not em:
            return label
        if em.lower() in label.lower():
            return label
        return (label + " " + em).strip()
    return re.sub(
        r"<a\b[^>]*?\bhref\s*=\s*[\"']\s*mailto:([^\"'?>]+)(?:\?[^\"']*)?[\"'][^>]*>(.*?)</a>",
        repl, raw_html or "", flags=re.I | re.S)


def decode_cf_emails(raw_html):
    """Decode Cloudflare email-protection payloads (data-cfemail="hex") back
    into plain addresses that are already visible on the public page."""
    out = []
    for h in re.findall(r'data-cfemail=["\']([0-9a-fA-F]+)["\']', raw_html or ""):
        try:
            b = bytes.fromhex(h)
            if len(b) < 2:
                continue
            k = b[0]
            dec = "".join(chr(x ^ k) for x in b[1:])
            em = _clean_email(dec)
            if em and em not in out:
                out.append(em)
        except Exception:
            continue
    return out


def extract_apply_email_from_html(raw_html):
    if not raw_html:
        return ""
    em = find_apply_email(strip_html(expand_mailto_html(raw_html)))
    if em:
        return em
    cfs = decode_cf_emails(raw_html)
    return cfs[0] if cfs else ""


# --- Clean posting body extraction from detail pages ----------------------
# Board detail pages wrap the posting in site navigation/header/footer chrome
# ("Jobs by Field…", related-jobs lists, app banners). Stripping the whole
# page pollutes the description (and matching/gates see unrelated skills),
# and can surface footer addresses. Extract just the posting container.
_DETAIL_REGIONS = {
    "myjobmag": [("li", "id", "printable"), ("li", "class", "job-description"),
                 ("div", "class", "job-description")],
    "brightermonday": [("article", "class", "job__details")],
    "jobs in kenya": [("div", "class", "wpjb-job-content"),
                      ("div", "class", "wpjb-job-text")],
    "jobwebkenya": [("div", "class", "section single"),
                    ("div", "class", "job-details")],
    "careerpoint kenya": [("div", "class", "entry-content"),
                          ("article", None, "")],
    "corporate staffing": [("div", "class", "entry-content"),
                           ("article", None, "")],
    "ajiraplex": [("main", None, ""), ("article", None, "")],
}
_GENERIC_REGIONS = [
    ("main", None, ""), ("article", None, ""),
    ("div", "class", "entry-content"), ("div", "class", "job-description"),
    ("div", "class", "job-details"), ("div", "class", "job__details"),
    ("div", "class", "job-content"), ("div", "class", "wpjb-job-content"),
    ("div", "class", "post-content"), ("div", "class", "content-area"),
]


class _RegionText(HTMLParser):
    """Collect visible text (and mailto addresses) inside the first matching
    element; nested tags are tracked so the whole container is captured."""

    def __init__(self, selectors):
        super().__init__(convert_charrefs=True)
        self.selectors = selectors or []
        self.parts = []
        self._target = None
        self._depth = 0
        self._skip = 0
        self._done = False

    def _matches(self, tag, attrs):
        ad = {str(k).lower(): (v or "") for k, v in (attrs or [])}
        ident = ad.get("id", "").lower()
        classes = ad.get("class", "").lower().split()
        for stag, kind, val in self.selectors:
            if stag and tag != stag:
                continue
            if kind == "id" and ident == val:
                return True
            if kind == "class" and all(w in classes for w in val.split()):
                return True
        return False

    def _mailto(self, attrs):
        for k, v in attrs or []:
            if (k or "").lower() == "href" and (v or "").strip().lower().startswith("mailto:"):
                em = _clean_email(urllib.parse.unquote((v or "").strip()[7:]))
                if em:
                    self.parts.append(" " + em + " ")

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        if self._done:
            return
        if not self._target:
            if tag in _Strip._SKIP:
                return
            if self._matches(tag, attrs):
                self._target = tag
                self._depth = 1
            return
        if tag in _Strip._SKIP:
            self._skip += 1
            return
        if tag == self._target:
            self._depth += 1
        if tag == "a":
            self._mailto(attrs)

    def handle_startendtag(self, tag, attrs):
        if self._target and not self._skip and (tag or "").lower() == "a":
            self._mailto(attrs)

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if not self._target:
            return
        if tag in _Strip._SKIP:
            if self._skip:
                self._skip -= 1
            return
        if tag == self._target:
            self._depth -= 1
            if self._depth <= 0:
                self._target = None
                self._done = True

    def handle_data(self, data):
        if self._target and not self._skip and not self._done:
            self.parts.append(data)


def _region_text(raw_html, selectors):
    try:
        p = _RegionText(selectors)
        p.feed(raw_html or "")
        p.close()
        return re.sub(r"\s+", " ", " ".join(p.parts)).strip()
    except Exception:
        return ""


def _source_region_key(source, url=""):
    src = (source or "").strip().lower()
    if src in _DETAIL_REGIONS:
        return src
    host = ""
    try:
        host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    except Exception:
        pass
    h = host
    if "myjobmag." in h: return "myjobmag"
    if "brightermonday." in h: return "brightermonday"
    if "jobwebkenya." in h: return "jobwebkenya"
    if "jobsinkenya." in h: return "jobs in kenya"
    if "careerpointkenya." in h: return "careerpoint kenya"
    if "corporatestaffing." in h: return "corporate staffing"
    if "ajiraplex." in h: return "ajiraplex"
    return ""


_BOILERPLATE_PHRASE_RE = re.compile(r"when\s+in\s+doubt,?\s*contact\s+us\.?\s*", re.I)

def _clean_detail_body(txt):
    """Drop board boilerplate sentences (scam warnings, CV-tool promos) that
    live inside the posting container but are not part of the job ad — they
    otherwise inject noise terms like "recruitment" into matching/gates."""
    t = re.sub(r"\s+", " ", txt or "").strip()
    if not t:
        return t
    t = _BOILERPLATE_PHRASE_RE.sub("", t).strip()
    parts = re.split(r"(?<=[.!?])\s+", t)
    keep = [p for p in parts if not any(m in p.lower() for m in _BOILERPLATE_MARKERS)]
    return re.sub(r"\s+", " ", " ".join(keep)).strip()

_BOILERPLATE_MARKERS = (
    "never pay for any notarisation",
    "never pay any application, training or certification fee",
    "build your cv for free",
    "download in different templates",
)

def extract_detail_text(raw_html, source="", url=""):
    """Return just the posting's readable content from a detail page, or a
    best-effort fallback when the page has no recognisable container."""
    raw = raw_html or ""
    if not raw:
        return ""
    key = _source_region_key(source, url)
    if key:
        raw_txt = _region_text(raw, _DETAIL_REGIONS[key])
        if len(raw_txt) >= 80:
            return _clean_detail_body(raw_txt)
    raw_txt = _region_text(raw, _GENERIC_REGIONS)
    if len(raw_txt) >= 180:
        return _clean_detail_body(raw_txt)
    # Schema.org JobPosting pages (ATS/career sites) carry the clean body.
    try:
        for jp in _jsonld_job_postings(raw):
            desc_raw = jp.get("description") or ""
            if isinstance(desc_raw, str) and desc_raw.strip():
                d = strip_html(expand_mailto_html(desc_raw))
                if len(d) >= 80:
                    return _clean_detail_body(d)
    except Exception:
        pass
    return _clean_detail_body(strip_html(raw))


def _fetch(url, timeout=14):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def _fetch_json(url, timeout=20, headers=None):
    req = urllib.request.Request(url, headers=headers or _HTML_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def _fetch_json_post(url, payload, timeout=25):
    req = urllib.request.Request(
        url, data=json.dumps(payload or {}).encode("utf-8"), method="POST",
        headers={**_HTML_UA, "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


_MONTHS_FULL = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}


def find_deadline(text):
    """ISO date from a posting's deadline/closing wording, or '' — listing
    excerpts often omit it, but detail pages state e.g.
    'Deadline: Wednesday, 25th November 2026'."""
    t = text or ""
    for m in re.finditer(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?\s*,?\s*(20\d\d)", t):
        mon = _MONTHS_FULL.get(m.group(2).lower())
        if not mon:
            continue
        ctx = t[max(0, m.start() - 70):m.start()].lower()
        if any(k in ctx for k in ("deadline", "closing", "apply by", "closing date", "close on",
                                  "applications close", "before", "submit", " by ")):
            if "posted" in ctx or "published" in ctx:
                continue
            try:
                return datetime.date(int(m.group(3)), mon, int(m.group(1))).isoformat()
            except Exception:
                continue
    # Kenyan postings commonly use dd-mm-yyyy / dd/mm/yyyy ("on or before
    # 30-12-2026") — require deadline wording nearby so dates of birth etc.
    # are never mistaken for closing dates.
    m = re.search(r"(?:deadline|closing date|close date|apply by|submit by|send by|"
                  r"on or before|closing|closes)"
                  r"\b[^0-9]{0,24}?(\d{1,2})[-/](\d{1,2})[-/](20\d\d)", t, re.I)
    if m:
        try:
            return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
        except Exception:
            pass
    m = re.search(r"(?:deadline|closing date|close date|apply by)[^0-9]{0,30}(20\d\d)-(\d{1,2})-(\d{1,2})", t, re.I)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except Exception:
            pass
    return ""


def find_subject_quote(text):
    """The exact subject the employer asks applicants to quote, e.g.
    'Please quote "Finance Officer" in the email subject line.'"""
    m = re.search(r"quote\s+[\"“']?([^\"”'.\n]{3,80}?)[\"”']?\s+in\s+(?:the\s+)?(?:email\s+)?subject", text or "", re.I)
    return m.group(1).strip().strip("\"'“”") if m else ""


def _salary(*parts):
    vals = [str(p) for p in parts if p]
    t = " ".join(vals)
    m = re.findall(r"(?:\$\s?|USD\s?|EUR\s?|GBP\s?|KES\s?)?[\d,]{3,}\s?(?:-|–|to)\s?(?:\$\s?|USD\s?|EUR\s?|GBP\s?)?[\d,]{3,}", t)
    return m[0] if m else ""


# --- Generic feed helpers ---------------------------------------------------
def _xml_text(chunk, *tags):
    for tag in tags:
        m = re.search(rf"<{re.escape(tag)}\b[^>]*>(.*?)</{re.escape(tag)}>", chunk or "", re.S | re.I)
        if not m:
            continue
        v = m.group(1).strip()
        if v.startswith("<![CDATA[") and v.endswith("]]>"):
            v = v[9:-3]
        return html.unescape(v).strip()
    return ""


def _pub_iso(v):
    v = (v or "").strip()
    if not v:
        return ""
    try:
        import email.utils as _eu
        d = _eu.parsedate_to_datetime(v)
        if d:
            return d.date().isoformat()
    except Exception:
        pass
    m = re.search(r"(20\d\d-\d{2}-\d{2})", v)
    return m.group(1) if m else ""


_KENYA_TOWNS = ["nairobi", "mombasa", "kisumu", "nakuru", "eldoret", "thika", "machakos",
                "meru", "kakamega", "nyeri", "embu", "kitale", "kisii", "kerugoya", "garissa",
                "naivasha", "malindi", "kitui", "lodwar", "bomet", "baringo", "laikipia"]


def _guess_location(text, default=""):
    t = text or ""
    m = re.search(r"(?:Location|Duty Station|Job Location|Based in|Town)\s*[:\-]\s*"
                  r"([A-Za-z][A-Za-z ,/&'\-]{1,55})", t, re.I)
    if m:
        loc = re.sub(r"\s+", " ", m.group(1)).strip(" ,-–—")
        loc = re.split(r"\s{2,}|(?:Deadline|Closing|Salary|Job Type|Experience|Reports? to)\b", loc, 1)[0].strip(" ,-–—")
        if 2 <= len(loc) <= 60:
            return loc
    low = t.lower()
    for town in _KENYA_TOWNS:
        if re.search(r"\b" + re.escape(town) + r"\b", low):
            return town.title()
    if "kenya" in low:
        return "Kenya"
    return default


def _split_title_company(raw, prefer_job_word=False):
    """Split board headline formats into (title, company)."""
    raw = re.sub(r"\s+", " ", strip_html(raw)).strip()
    title, company = raw, ""
    if prefer_job_word:
        ms = list(re.finditer(r"\s+Job\s+", raw))
        if ms:
            i = ms[-1]
            left, right = raw[:i.start()].strip(), raw[i.end():].strip()
            if left and right:
                title = left
                company = re.sub(r"\s*\((?:internal|external|re-?advert|readvertis|advert)[^)]*\)\s*",
                                 "", right, flags=re.I).strip()
                return title, company
    for sep_re in (r"\s+at\s+", r"\s+[–—-]\s+"):
        ms = list(re.finditer(sep_re, raw, re.I))
        if ms:
            i = ms[-1]
            left, right = raw[:i.start()].strip(), raw[i.end():].strip()
            if left and right and len(right.split()) <= 8:
                return left, right
    return title, company


# --- Intelligent hunting: profile-driven rotation, relevance, health -------
_HUNT_GENERIC_WORDS = {"junior", "senior", "assistant", "associate", "officer", "manager",
                       "lead", "principal", "executive", "clerk", "trainee", "head", "chief",
                       "staff", "team", "global", "international", "general", "deputy",
                       "the", "and", "of", "internal", "job", "role", "control",
                       # Industry-generic words from the expanded master list:
                       # exact phrases still match, but their loose roots must
                       # not title-match unrelated jobs (e.g. "Soap Sales Rep"
                       # via the "sales" root of Sales Ledger Clerk).
                       "sales", "customer", "client", "support", "service", "services",
                       "operations", "processing", "specialist", "administrator",
                       "administration", "merchant", "digital", "back", "office",
                       "branch", "corporate", "analyst", "reporting", "monitoring"}
_HUNT_FINANCE_HINTS = ("account", "financ", "treasur", "audi", "tax", "credit", "payab",
                       "receiv", "bookkeep", "cashier", "payment", "reconcil", "loan", "bank")
# Core hunt cluster first (rotation priority), then the expanded master
# title list (user-supplied 2026-12-27): adjacent accounting/treasury/
# banking/payments/credit/loans/fintech/risk titles with similar duties.
_HUNT_CLUSTER_TITLES = [
    "accountant", "accounts-assistant", "accounts-payable-officer",
    "accounts-receivable-officer", "assistant-accountant", "junior-accountant",
    "finance-officer", "finance-assistant", "financial-analyst",
    "treasury-analyst", "credit-officer", "credit-control-officer",
    "payments-officer", "reconciliation-officer", "internal-auditor",
    "audit-assistant", "bookkeeper", "tax-officer",
    "cashier", "loans-officer", "accounts-clerk",
    "finance-associate", "credit-analyst", "payroll-officer",
    "collections-officer", "banking-officer", "finance-intern",
    "trainee-accountant", "accountant-intern", "finance-trainee",
    "accounts-officer", "finance-clerk", "senior-accountant",
    "accounting-assistant", "accounting-officer", "junior-finance-officer",
    "finance-administrator", "finance-executive", "finance-specialist",
    "finance-coordinator", "accounting-clerk", "general-accountant",
    "general-ledger-accountant", "gl-accountant", "financial-accountant",
    "management-accountant", "cost-accountant", "project-accountant",
    "corporate-accountant", "staff-accountant", "accounting-analyst",
    "accounting-associate", "accounting-technician", "junior-bookkeeper",
    "finance-operations-associate", "financial-operations-officer", "financial-administrator",
    "financial-controller-assistant", "assistant-financial-controller", "revenue-accountant",
    "expense-accountant", "fixed-asset-accountant", "tax-assistant",
    "tax-accountant", "payroll-accountant", "fund-accountant",
    "billing-accountant", "property-accountant", "commercial-accountant",
    "reconciliation-accountant", "accounts-payable-assistant", "accounts-payable-specialist",
    "accounts-payable-analyst", "accounts-payable-clerk", "accounts-payable-administrator",
    "accounts-payable-associate", "accounts-receivable-assistant", "accounts-receivable-specialist",
    "accounts-receivable-analyst", "accounts-receivable-clerk", "accounts-receivable-administrator",
    "accounts-receivable-associate", "ap-accountant", "ar-accountant",
    "ap-specialist", "ar-specialist", "billing-officer",
    "billing-specialist", "billing-analyst", "billing-assistant",
    "billing-administrator", "invoicing-officer", "invoice-processing-specialist",
    "invoice-processing-clerk", "invoice-administrator", "payment-processing-clerk",
    "creditors-clerk", "debtors-clerk", "debtors-controller",
    "creditors-controller", "revenue-officer", "collections-accountant",
    "collections-administrator", "cash-application-specialist", "cash-allocation-officer",
    "remittance-officer", "supplier-payments-officer", "vendor-payments-specialist",
    "purchase-ledger-clerk", "sales-ledger-clerk", "treasury-accountant",
    "junior-treasury-analyst", "treasury-officer", "treasury-assistant",
    "treasury-associate", "treasury-administrator", "treasury-specialist",
    "treasury-operations-officer", "treasury-operations-analyst", "treasury-operations-associate",
    "treasury-executive", "cash-management-officer", "cash-management-analyst",
    "cash-management-assistant", "cash-management-specialist", "cash-management-associate",
    "cash-officer", "chief-cashier", "cash-operations-officer",
    "cash-operations-analyst", "cash-operations-associate", "cash-control-officer",
    "cash-reconciliation-officer", "liquidity-analyst", "liquidity-management-officer",
    "liquidity-assistant", "working-capital-analyst", "working-capital-officer",
    "bank-reconciliation-officer", "bank-reconciliation-analyst", "bank-reconciliation-specialist",
    "bank-reconciliation-clerk", "banking-reconciliation-officer", "settlement-accountant",
    "treasury-reporting-analyst", "treasury-support-analyst", "treasury-services-associate",
    "payments-analyst", "payments-associate", "payments-specialist",
    "payments-administrator", "payments-assistant", "payments-coordinator",
    "payments-operations-officer", "payments-operations-analyst", "payments-operations-associate",
    "payment-processing-officer", "payment-processing-specialist", "payment-processing-analyst",
    "payment-processing-associate", "payment-operations-specialist", "payment-operations-executive",
    "payment-support-specialist", "payment-services-officer", "payment-services-associate",
    "payment-services-analyst", "transaction-processing-officer", "transaction-processing-analyst",
    "transaction-processing-associate", "transaction-operations-specialist", "transaction-operations-analyst",
    "transaction-operations-officer", "transaction-monitoring-officer", "transaction-monitoring-analyst",
    "transaction-control-officer", "settlement-officer", "settlement-analyst",
    "settlement-specialist", "settlement-operations-associate", "clearing-operations-officer",
    "clearing-analyst", "funds-transfer-officer", "funds-transfer-specialist",
    "electronic-payments-officer", "digital-payments-specialist", "merchant-payments-analyst",
    "merchant-operations-associate", "disbursement-officer", "disbursement-analyst",
    "payroll-payments-officer", "payment-reconciliation-analyst", "payment-reconciliation-officer",
    "payment-investigations-officer", "payment-exceptions-analyst", "payment-support-analyst",
    "junior-credit-analyst", "credit-controller", "credit-control-assistant",
    "credit-administrator", "credit-specialist", "credit-associate",
    "credit-operations-officer", "credit-operations-analyst", "credit-operations-associate",
    "credit-risk-analyst", "credit-risk-officer", "credit-risk-associate",
    "credit-assessment-officer", "credit-evaluation-analyst", "credit-review-officer",
    "credit-monitoring-officer", "credit-portfolio-analyst", "credit-portfolio-officer",
    "credit-portfolio-administrator", "loan-officer", "loan-administrator",
    "loan-assistant", "loan-processing-officer", "loan-processing-associate",
    "loan-operations-officer", "loan-operations-analyst", "loan-operations-associate",
    "loan-servicing-officer", "loan-servicing-specialist", "loan-servicing-analyst",
    "loan-management-officer", "loan-portfolio-officer", "loan-portfolio-analyst",
    "lending-officer", "lending-operations-associate", "lending-analyst",
    "lending-support-officer", "lending-administrator", "mortgage-administrator",
    "mortgage-processing-officer", "collections-analyst", "collections-specialist",
    "debt-collection-officer", "debt-recovery-officer", "recoveries-officer",
    "recoveries-analyst", "receivables-officer", "receivables-analyst",
    "debt-management-officer", "debt-management-analyst", "delinquency-management-officer",
    "portfolio-monitoring-analyst", "portfolio-management-associate", "loan-reconciliation-officer",
    "junior-financial-analyst", "finance-analyst", "financial-planning-analyst",
    "financial-planning-assistant", "financial-planning-and-analysis-analyst", "fp-and-a-analyst",
    "junior-fp-and-a-analyst", "fp-and-a-associate", "financial-reporting-analyst",
    "financial-reporting-officer", "financial-reporting-assistant", "reporting-analyst",
    "finance-reporting-officer", "management-reporting-analyst", "budget-analyst",
    "budget-officer", "budget-assistant", "cost-analyst",
    "revenue-analyst", "expense-analyst", "profitability-analyst",
    "cash-flow-analyst", "financial-data-analyst", "finance-data-analyst",
    "financial-operations-analyst", "business-finance-analyst", "commercial-finance-analyst",
    "investment-analyst", "investment-operations-analyst", "financial-research-analyst", "financial-control-analyst", "accounts-analyst",
    "financial-planning-associate", "performance-reporting-analyst", "financial-modelling-analyst",
    "variance-analysis-officer", "accounts-reporting-analyst", "banking-operations-officer",
    "banking-operations-analyst", "banking-operations-associate", "banking-operations-assistant",
    "banking-operations-administrator", "banking-services-officer", "banking-services-associate",
    "banking-support-officer", "banking-support-analyst", "bank-operations-specialist",
    "bank-operations-associate", "branch-operations-officer", "branch-operations-assistant",
    "branch-accountant", "banking-reconciliation-analyst", "back-office-banking-officer",
    "banking-back-office-associate", "financial-services-associate", "financial-services-officer",
    "financial-services-administrator", "financial-services-analyst", "banking-transaction-officer",
    "banking-transaction-analyst", "funds-operations-officer", "funds-operations-analyst",
    "funds-administration-officer", "account-services-officer", "account-operations-specialist",
    "account-operations-associate", "client-account-officer", "customer-account-specialist",
    "banking-relationship-assistant", "corporate-banking-assistant", "corporate-banking-operations-associate",
    "trade-finance-assistant", "trade-finance-officer", "trade-operations-analyst",
    "remittance-operations-officer", "bank-teller", "teller-operations-officer",
    "cash-services-officer", "fintech-operations-associate", "fintech-operations-analyst",
    "fintech-operations-officer", "fintech-support-specialist", "digital-banking-operations-associate",
    "digital-finance-associate", "digital-payments-analyst", "digital-payments-officer",
    "mobile-money-operations-officer", "mobile-money-reconciliation-officer", "mobile-money-analyst",
    "e-wallet-operations-specialist", "wallet-operations-analyst", "wallet-reconciliation-officer",
    "payment-gateway-operations-analyst", "payment-gateway-specialist", "payment-platform-support-analyst",
    "merchant-support-specialist", "merchant-operations-analyst", "merchant-reconciliation-officer",
    "acquiring-operations-analyst", "card-operations-officer", "card-payments-analyst",
    "card-reconciliation-officer", "electronic-funds-transfer-officer", "eft-operations-analyst",
    "ach-operations-specialist", "ach-processing-analyst", "remittance-analyst",
    "financial-technology-support-analyst", "digital-transaction-analyst", "financial-operations-specialist",
    "financial-operations-associate", "fraud-analyst", "fraud-operations-analyst",
    "fraud-operations-associate", "fraud-prevention-officer", "fraud-monitoring-analyst",
    "financial-crime-analyst", "financial-crime-operations-associate", "transaction-monitoring-associate",
    "aml-analyst", "aml-operations-associate", "kyc-analyst",
    "kyc-operations-officer", "compliance-analyst", "compliance-officer",
    "financial-compliance-associate", "risk-analyst", "junior-risk-analyst",
    "operational-risk-analyst", "operational-risk-officer", "financial-risk-analyst",
    "payment-risk-analyst", "fraud-investigation-officer", "payment-investigation-analyst",
    "disputes-analyst", "chargeback-analyst", "chargeback-specialist",
    "dispute-resolution-officer", "internal-controls-analyst", "internal-control-officer",
    "financial-controls-officer", "reconciliation-control-analyst", "loss-prevention-analyst",
    "payroll-assistant", "payroll-administrator", "payroll-analyst",
    "payroll-specialist", "payroll-associate", "payroll-operations-officer",
    "payroll-operations-analyst", "payroll-coordinator", "payroll-processing-officer",
    "payroll-processing-specialist", "payroll-clerk", "payroll-reconciliation-officer",
    "payroll-payments-specialist", "compensation-analyst", "employee-benefits-administrator",
    "salary-administration-officer", "staff-payments-officer", "payroll-support-specialist",
    "payroll-compliance-officer", "procurement-finance-assistant", "procurement-accountant",
    "procurement-officer", "procurement-administrator", "purchasing-officer",
    "purchasing-assistant", "purchasing-administrator", "purchase-ledger-administrator",
    "vendor-account-officer", "vendor-reconciliation-analyst", "supplier-account-administrator",
    "supplier-reconciliation-officer", "expense-management-analyst", "expense-management-officer",
    "expense-processing-specialist", "expense-reconciliation-officer", "accounts-and-administration-officer",
    "finance-and-administration-officer", "administrative-finance-assistant", "operations-finance-assistant",
    "financial-administration-officer", "contract-finance-administrator", "cost-control-officer",
    "cost-control-analyst", "inventory-accountant", "stock-accountant",
    "junior-internal-auditor", "audit-associate", "audit-officer",
    "audit-analyst", "financial-audit-assistant", "external-audit-associate",
    "accounts-audit-officer", "compliance-auditor", "finance-control-officer",
    "internal-controls-officer", "tax-analyst", "tax-administrator",
    "revenue-compliance-officer", "financial-compliance-analyst", "accounting-controls-analyst",
    "financial-customer-support-specialist", "banking-customer-service-officer", "banking-customer-support-associate",
    "payments-customer-support-specialist", "payment-support-officer", "payment-resolution-specialist",
    "financial-services-customer-advisor", "customer-account-officer", "customer-accounts-specialist",
    "loan-customer-service-officer", "loan-support-specialist", "credit-support-officer",
    "account-resolution-specialist", "billing-support-specialist", "transaction-support-specialist",
    "financial-operations-support-specialist", "disputes-resolution-specialist", "collections-support-officer",
    "remittance-support-specialist", "merchant-support-associate",
]


def _hunt_state_get(key, default=None):
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None:
            return default
        r = _db.row("SELECT v FROM hunt_state WHERE k=?", (key,))
        if not r:
            return default
        return json.loads(r["v"])
    except Exception:
        return default


def _hunt_state_set(key, value):
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None:
            return
        _db.execute("INSERT INTO hunt_state(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                    (key, json.dumps(value)))
    except Exception:
        pass


def _hunt_run_no(source):
    try:
        n = int(_hunt_state_get("runs:" + source, 0) or 0) + 1
        _hunt_state_set("runs:" + source, n)
        return n
    except Exception:
        return 1


def record_source_health(name, fetched=0, emails=0, new=0, error=""):
    """Persist lightweight per-source yield history (inside the encrypted DB,
    so it travels with cloud bundles) and rotate cleanly run to run."""
    try:
        health = _hunt_state_get("health", {}) or {}
        if not isinstance(health, dict):
            health = {}
        row = health.get(name) or {}
        row["runs"] = int(row.get("runs") or 0) + 1
        row["last_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        row["last_fetched"] = int(fetched or 0)
        row["last_with_email"] = int(emails or 0)
        row["last_new"] = int(new or 0)
        _now = row["last_at"]
        if error:
            row["last_error"] = str(error)[:200]
            if not int(row.get("failures") or 0):
                row["fail_since"] = _now
            row["failures"] = int(row.get("failures") or 0) + 1
        else:
            row["last_error"] = ""
            row["failures"] = 0
            row["fail_since"] = ""
            # Zero-yield streak (fetched OK but the parser found nothing —
            # a redesigned/blocked board looks exactly like this). The
            # daily source maintenance uses it, with fail_since, to tell
            # a source that died from one that is merely quiet today.
            if int(fetched or 0) > 0:
                row["zero_runs"] = 0
                row["zero_since"] = ""
            else:
                if not int(row.get("zero_runs") or 0):
                    row["zero_since"] = _now
                row["zero_runs"] = int(row.get("zero_runs") or 0) + 1
        health[name] = row
        if len(health) > 30:
            keep = sorted(health, key=lambda k: health[k].get("last_at", ""))[-30:]
            health = {k: health[k] for k in keep}
        _hunt_state_set("health", health)
    except Exception:
        pass


# HTTP codes that mean "source unavailable this run" (bot-blocked,
# rate-limited, gone, or server trouble) rather than a fetcher bug.
TRANSIENT_HTTP_CODES = (401, 403, 404, 407, 408, 409, 410, 425, 429,
                        500, 502, 503, 504)


def is_transient_source_error(exc):
    """True for network/rate-limit failures of a single source (DNS
    lookup, timeouts, connection resets, HTTP 403/429/5xx...). The scan
    records these in source health instead of the run's error channel,
    and _source_due backs the source off after repeated failures —
    a dead DNS name or a LinkedIn 429 must not fail every scan's
    blocker centre. Genuine fetcher bugs raise other types."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in TRANSIENT_HTTP_CODES
    if isinstance(exc, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return True
    return False


def _slug_term(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower().replace("&", " and ")).strip("-")


def _profile_hunt_raw():
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None:
            return ""
        p = _db.get_profile() or {}
        return p.get("target_titles") or ""
    except Exception:
        return ""


def current_profile():
    """Live saved profile when the DB is connected (fetchers run with no args)."""
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is not None:
            return _db.get_profile() or {}
    except Exception:
        pass
    return {}


def search_target(profile=None):
    """Mode + city/country driving Local / International searches."""
    p = profile if isinstance(profile, dict) else current_profile()
    mode = str(p.get("apply_scope") or "all").strip().lower()
    if mode not in ("local", "international", "restricted", "all"):
        mode = "all"
    city = str(p.get("restrict_city") or "").strip()
    country = str(p.get("restrict_country") or p.get("home_country") or "").strip()
    try:
        from .matching import _home_country_key
        hc = _home_country_key(p) or ""
        if hc and (not country or mode == "local"):
            country = hc
    except Exception:
        pass
    return {"mode": mode, "city": city, "city_slug": _slug_term(city), "country": country}


# Kenyan monitors: listings positively based outside Kenya (another country/
# city, or worldwide-remote wording with no Kenyan place evidence) are
# excluded even in All scope — Kenyan boards/searches with l=Kenya readily
# surface international-remote jobs that merely accept Kenyan applicants.
KENYAN_SOURCE_KEYS = {"myjobmag", "brightermonday", "jobwebkenya", "careerpoint",
                      "jobsinkenya", "corporate_staffing", "ajiraplex", "fuzu",
                      "vacancyco", "workke", "jobooro", "careerjet", "indeedke",
                      "pigiame", "jobinkenya", "atomcareer", "joballer",
                      "internshipske", "campusbiz", "cazini",
                      "employd", "sslrecruitment", "earlyhr",
                      "careers"}


def _kenya_evidence(job):
    """True when the listing's own place text names Kenya or a Kenyan town
    (location/arrangement/title, or an explicit Location line in the body)."""
    primary = " ".join([(job.get("location") or ""), (job.get("arrangement") or ""),
                        (job.get("title") or "")]).lower()
    if re.search(r"\bkenya\b", primary):
        return True
    for town in _KENYA_TOWNS:
        if re.search(r"\b" + re.escape(town) + r"\b", primary):
            return True
    desc = (job.get("description") or "")[:2500].lower()
    for m in re.finditer(r"(?:job\s+)?(?:location|duty\s+station)\s*[:\-]\s*([^\n;|]{1,80})", desc):
        loc = m.group(1)
        if re.search(r"\bkenya\b", loc) or any(
                re.search(r"\b" + re.escape(t) + r"\b", loc) for t in _KENYA_TOWNS):
            return True
    return False


def based_outside_kenya(job, profile=None):
    """Positive evidence the job is based outside Kenya (home country =
    Kenya only): classified international/worldwide with no Kenyan place
    evidence. Unknown/unplaced listings are kept — nothing to exclude on."""
    if not isinstance(job, dict):
        return False
    p = profile if isinstance(profile, dict) else current_profile()
    try:
        from .matching import classify_scope, _home_country_key
        if (_home_country_key(p) or "") != "kenya":
            return False
    except Exception:
        return False
    if _kenya_evidence(job):
        return False
    try:
        return classify_scope(job, p) in ("international", "worldwide")
    except Exception:
        return False


def job_matches_search(profile, job, source=""):
    """Batch-stage search targeting for Local / International mode + city.

    Local + city: keep only listings that mention the selected city (title,
    location, arrangement or an explicit Location line in the description).
    Local without city: drop clearly international listings.
    International + city: keep non-home listings mentioning that city.
    International without city: drop home-country listings.
    Other scopes (all/restricted) keep everything for normal scoring, except
    Kenyan sources (source in KENYAN_SOURCE_KEYS): positively outside-Kenya
    listings are dropped there too."""
    if not isinstance(job, dict):
        return False
    p = profile if isinstance(profile, dict) else current_profile()
    t = search_target(p)
    mode = t["mode"]
    if mode not in ("local", "international"):
        if (source or "").strip().lower() in KENYAN_SOURCE_KEYS:
            return not based_outside_kenya(job, p)
        return True
    try:
        from .matching import classify_scope, _city_matches_job, _place_tokens
    except Exception:
        return True
    city_toks = _place_tokens(t["city"])
    if mode == "local":
        if based_outside_kenya(job, p):
            return False
        if city_toks:
            return _city_matches_job(job, city_toks)
        try:
            return classify_scope(job, p) != "international"
        except Exception:
            return True
    # international
    try:
        if classify_scope(job, p) == "local":
            return False
    except Exception:
        pass
    if city_toks:
        return _city_matches_job(job, city_toks)
    return True


def classify_experience(job):
    """Coarse seniority classification for Beginner mode: 'beginner'
    (internship/entry-level/junior/graduate/trainee/assistant roles or 0-2yr
    requirements), 'experienced' (senior-titled or 4+yr requirements), or
    'unknown' (no clear signal). Title signals outweigh description mentions."""
    if not isinstance(job, dict):
        return "unknown"
    title = (job.get("title") or "").lower()
    desc = " ".join([(job.get("description") or "").lower(),
                     (job.get("requirements") or "").lower(),
                     (job.get("category") or "").lower()])
    # Internship/apprenticeship titles are beginner by definition.
    if re.search(r"\b(intern|internship|internships|apprentice|apprenticeship|attachee|attache|volunteer|industrial attachment)\b", title):
        return "beginner"
    if re.search(r"\b(senior|sr\.?|lead|principal|chief|director|executive|manager|supervisor|architect)\b", title) \
            or re.search(r"\bhead of\b", title) or re.search(r"\b(vp|vice president)\b", title):
        return "experienced"
    ranges = [(int(a), int(b)) for a, b in
              re.findall(r"(\d+)\s*(?:-|–|—|to)\s*(\d+)\s*years?", desc)]
    if any(lo >= 4 for lo, _hi in ranges) \
            or any(int(n) >= 4 for n in re.findall(r"(\d+)\s*(?:\+\s*years?|years?\s+(?:of\s+)?experience)", desc)):
        return "experienced"
    if re.search(r"\b(entry[-\s]level|junior|graduate|trainee|student|early career|new grad)\b", title) \
            or re.search(r"\b(assistant|associate)\b", title):
        return "beginner"
    if any(hi <= 2 for _lo, hi in ranges) \
            or re.search(r"entry[-\s]level|fresh graduate|recent graduate|new grad|"
                         r"no (?:prior |previous )?experience (?:required|necessary|needed)|"
                         r"out of college|early[- ]career|trainee(ship)?|apprenticeship", desc):
        return "beginner"
    return "unknown"


def is_beginner_job(job):
    """Beginner-mode keep test: only clear internship/entry-level signals pass."""
    return classify_experience(job) == "beginner"


def local_search_paths(profile=None):
    """Location-specific listing paths for local boards from the selected
    city (MyJobMag serves public /jobs-location/<town> pages)."""
    t = search_target(profile)
    if t["mode"] not in ("local", "restricted") or not t["city_slug"]:
        return []
    return [f"/jobs-location/{t['city_slug']}"]


def hunt_terms(profile=None):
    """Profile-driven query terms: the candidate's own target titles first;
    when targets are blank, keywords derived from their own skills (a new
    profile must never hunt blind finance defaults); expanded with the
    accounting/finance title cluster only when finance-focused. A
    completely blank legacy profile keeps the historical finance defaults;
    an identified profile with neither targets nor usable skills yields no
    search terms (searched feeds skip instead of querying "accountant")."""
    prof = profile if isinstance(profile, dict) else current_profile()
    raw = (prof.get("target_titles", "") or "") if isinstance(prof, dict) else ""
    terms = []
    for s in re.split(r"[,;\n]", raw):
        sl = _slug_term(s)
        if sl and sl not in terms:
            terms.append(sl)
    if not terms and isinstance(prof, dict):
        for s in re.split(r"[,;\n]", prof.get("skills", "") or ""):
            s = s.strip()
            if not s:
                continue
            _cands = ([s.split(":", 1)[1].strip()] if ":" in s else []) + [p.strip() for p in s.split(" and ")]
            for _c in _cands:
                sl = _slug_term(_c)
                if sl and sl not in terms and len(sl.split("-")) <= 4 and not any(ch.isdigit() for ch in sl):
                    terms.append(sl)
            if len(terms) >= 12:
                break
        terms = terms[:12]
    low = " ".join(terms)
    finance_focus = any(h in low for h in _HUNT_FINANCE_HINTS)
    if finance_focus:
        for extra in _HUNT_CLUSTER_TITLES:
            if extra not in terms:
                terms.append(extra)
    if not terms:
        _identified = isinstance(prof, dict) and bool((prof.get("full_name") or "").strip() or (prof.get("skills") or "").strip())
        if not _identified:
            terms = ["accountant", "finance-officer"]
    return terms


def hunt_roots(profile=None):
    roots = []
    for term in hunt_terms(profile):
        for w in term.split("-"):
            # Roots under 4 chars (ach/eft/aml/kyc/tax) substring-match inside
            # unrelated words ("ach" in "teacher"); those titles still match
            # by exact phrase in hunt_title_match.
            if len(w) < 4 or w in _HUNT_GENERIC_WORDS:
                continue
            root = w[:5] if len(w) >= 5 else w
            if root not in roots:
                roots.append(root)
    return roots


def hunt_title_match(profile, job):
    if not isinstance(job, dict):
        return False
    title = (job.get("title") or "").lower()
    for term in hunt_terms(profile):
        phrase = term.replace("-", " ")
        if phrase in title:
            return True
    for root in hunt_roots(profile):
        if root in title:
            return True
    return False


def hunt_target(profile, job):
    """Whether a listing deserves a detail-page fetch (target title match, a
    target phrase in the visible excerpt/category, or two distinct target
    keyword stems there). Keeps cloud enrichment focused on real candidates."""
    if hunt_title_match(profile, job):
        return True
    if not isinstance(job, dict):
        return False
    text = " ".join([(job.get("description") or "").lower(),
                     (job.get("category") or "").lower()])
    if not text.strip():
        return False
    for term in hunt_terms(profile):
        if term.replace("-", " ") in text:
            return True
    hits = sum(1 for root in hunt_roots(profile) if root in text)
    return hits >= 2


def profession_relevant(profile, job):
    """Profession-first relevance of a listing to the ACTIVE profile: an
    exact target-role phrase in the title/text, or a significant target word
    (whole token, not a 5-char stem — 'socia' must not match 'Associate')
    in the title. Deliberately stricter than hunt_target's loose two-stem
    text rule, which let finance postings mentioning 'support/community/
    work' rank as a social-work graduate's top matches on additive
    location/education defaults alone. No target titles saved -> relevant
    (nothing to judge against)."""
    if not isinstance(job, dict):
        return False
    raw = (profile or {}).get("target_titles", "") if isinstance(profile, dict) else ""
    if not (raw or "").strip() and not ((profile or {}).get("skills") or "").strip():
        return True
    def _norm(s):
        return re.sub(r"\s+", " ", (s or "").strip().lower().replace("-", " ").replace("&", " and "))
    phrases = []
    for s in re.split(r"[,;\n]", raw):
        _p = _norm(s)
        if _p and _p not in phrases:
            phrases.append(_p)
    for ht in hunt_terms(profile):
        _hp = _norm(ht)
        if _hp and _hp not in phrases:
            phrases.append(_hp)
    title_l = _norm(job.get("title"))
    text_l = _norm(" ".join([job.get("title") or "", job.get("description") or job.get("excerpt") or "",
                             job.get("requirements") or "", job.get("category") or ""]))
    for ph in phrases:
        if ph and (ph in title_l or ph in text_l):
            return True
    for ph in phrases:
        _pw = ph.split()
        if len(_pw) >= 2 and re.match(re.escape(" ".join(_pw[:2])) + r"(?![a-z])", title_l):
            return True
    _LEVEL_WORDS = {"intern", "internship", "internships", "attache", "attachee", "trainee",
                    "volunteer", "graduate", "student", "apprentice", "apprenticeship"}
    _prof_words = set()
    for ph in phrases:
        for w in ph.split():
            if len(w) >= 3 and w not in _HUNT_GENERIC_WORDS and w not in _LEVEL_WORDS and w not in ("and", "of", "the", "for"):
                _prof_words.add(w)
    _hits = _prof_words & set(re.findall(r"[a-z]+", title_l))
    if len(phrases) > 60:  # finance-cluster-expanded profile: variant titles carry one profession word
        return bool(_hits)
    return len(_hits) >= 2


def hunt_relevance(profile, job):
    """Cheap pre-score relevance for prioritizing detail-page fetches: target
    title phrase matches weigh most, then profile keyword-stem overlap."""
    if not isinstance(job, dict):
        return 0
    title = (job.get("title") or "").lower()
    text = " ".join([title, (job.get("description") or "").lower(),
                     (job.get("category") or "").lower()])
    score = 0
    for term in hunt_terms(profile):
        phrase = term.replace("-", " ")
        if phrase in title:
            score += 10
        elif phrase in text:
            score += 3
    for root in hunt_roots(profile):
        if root in title:
            score += 3
        elif root in text:
            score += 1
    # Level prioritisation (fetch ordering only, never an exclusion):
    # entry/junior/assistant/associate titles are hunted first; senior/
    # management-titled listings are deprioritised — evidenced scope and
    # requirements still decide at the scoring/gate stage.
    if re.search(r"\b(junior|entry level|entry-level|trainee|intern|assistant|associate)\b", title):
        score += 4
    if re.search(r"\b(senior|sr\.?|lead|principal|chief|director|executive|head of|vp|vice president|manager)\b", title):
        score -= 4
    # Reply-driven learning: employers who replied/interviewed get a boost —
    # hunt where this candidate demonstrably gets traction. Title words from
    # interview-track roles boost similar titles (+2 each, cap +6), and
    # learned employer listing styles boost fetch priority: employers whose
    # listings needed detail pages for a usable email (+3), generic-title
    # aggregator style (+3, detail evidences the real role), quoted-subject
    # style (+1). Fetch ordering only — never gates or scoring.
    try:
        _re = _hunt_state_get("reply_employers", []) or []
        _comp = (job.get("company") or "").strip().lower()
        if _comp and any(str(x).strip().lower() == _comp for x in _re if str(x).strip()):
            score += 5
        _tw = _hunt_state_get("reply_title_words", {}) or {}
        if isinstance(_tw, dict) and _tw:
            _twords = set(re.findall(r"[a-z]+", title))
            _hits = sum(1 for w in _twords if int(_tw.get(w) or 0) > 0)
            score += min(6, 2 * _hits)
        _styles = _hunt_state_get("employer_styles", {}) or {}
        if isinstance(_styles, dict) and _comp:
            _ck = " ".join(w for w in re.findall(r"[a-z0-9]+", _comp)
                           if w not in ("ltd", "limited", "company", "co"))
            _st = _styles.get(_ck) or {}
            if int(_st.get("email_in_detail") or 0) >= 1:
                score += 3
            if int(_st.get("generic_title") or 0) >= 1:
                score += 3
            if int(_st.get("quoted_subject") or 0) >= 1:
                score += 1
    except Exception:
        pass
    return score


def _rotate(seq, run_no, limit):
    if not seq:
        return []
    n = min(int(limit or 0), len(seq)) if limit else len(seq)
    if n <= 0:
        return []
    start = ((max(1, int(run_no)) - 1) * n) % len(seq)
    return [seq[(start + i) % len(seq)] for i in range(n)]


def _rotate_persistent(seq, source, limit):
    """Persistent per-source page/term cursor, stored in the encrypted DB's
    hunt_state so the desktop and cloud runner continue from the same place."""
    if not seq:
        return []
    n = min(int(limit or 0), len(seq)) if limit else len(seq)
    if n <= 0:
        return []
    st = _hunt_state_get("cursor:" + source, {}) or {}
    try: start = int(st.get("i", 0) or 0) % len(seq)
    except Exception: start = 0
    out = [seq[(start + i) % len(seq)] for i in range(n)]
    _hunt_state_set("cursor:" + source, {"i": (start + n) % len(seq)})
    return out


def _uniq_keep(seq):
    out, seen = [], set()
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _job_is_fresh(job, max_age_days=14):
    """Recency filter: keep recent postings (or ones with a still-open stated
    deadline). Listings with no date at all are kept — we can't date them."""
    today = datetime.date.today()
    closing = (job.get("closing_at") or "")[:10]
    if re.fullmatch(r"20\d\d-\d\d-\d\d", closing or ""):
        try:
            # A stated deadline wins: a still-open deadline keeps an older
            # posting; a passed deadline drops it even if it was posted today.
            return datetime.date.fromisoformat(closing) >= today
        except Exception:
            pass
    pub = (job.get("published_at") or "")[:10]
    if not re.fullmatch(r"20\d\d-\d\d-\d\d", pub or ""):
        return True
    try:
        return datetime.date.fromisoformat(pub) >= today - datetime.timedelta(days=int(max_age_days))
    except Exception:
        return True


def parse_feed_jobs(xml_text, source, prefer_job_word=False, default_location="Kenya"):
    items = re.findall(r"<item\b[^>]*>(.*?)</item>", xml_text or "", re.S | re.I)
    if not items:
        items = re.findall(r"<entry\b[^>]*>(.*?)</entry>", xml_text or "", re.S | re.I)
    out = []
    for it in items:
        title_raw = _xml_text(it, "title")
        title, company = _split_title_company(title_raw, prefer_job_word=prefer_job_word)
        if not title:
            continue
        link = _xml_text(it, "link")
        if not link:
            lm = re.search(r"<link\b[^>]*\bhref=[\"']([^\"']+)[\"']", it, re.I)
            link = html.unescape(lm.group(1)) if lm else ""
        desc_raw = (_xml_text(it, "content:encoded") or _xml_text(it, "description") or
                    _xml_text(it, "summary") or _xml_text(it, "content"))
        desc = strip_html(desc_raw)
        pub = _pub_iso(_xml_text(it, "pubDate", "published", "updated", "date"))
        email = find_apply_email(desc)
        loc = _guess_location(desc, default_location)
        out.append({"title": title, "company": company, "description": desc[:12000],
                    "requirements": "", "location": loc, "arrangement": "", "salary": "",
                    "url": link, "apply_email": email, "source": source,
                    "published_at": pub, "closing_at": find_deadline(desc)})
    return out


# --- Global public APIs -----------------------------------------------------
def fetch_remotive():
    """Latest 60 plus two rotated profile-search slices (the API's search
    parameter) — page-1-only missed every targeted finance/data posting."""
    seen, last_err = {}, None
    queries = [""] + (_rotate_persistent(hunt_terms(current_profile()), "remotive", 2) or [])
    for q in queries:
        url = "https://remotive.com/api/remote-jobs?limit=60"
        if q:
            url += "&search=" + urllib.parse.quote(q.replace("-", " "))
        try:
            data = _fetch(url)
        except Exception as e:
            last_err = e
            continue
        for j in data.get("jobs", []):
            u = j.get("url", "")
            if not u or u in seen:
                continue
            desc = strip_html(j.get("description", ""))
            seen[u] = {"title": j.get("title", ""), "company": j.get("company_name", ""),
                       "description": desc, "requirements": "", "location": j.get("candidate_required_location", "") or "Remote",
                       "arrangement": "Remote", "salary": _salary(j.get("salary")),
                       "url": u, "apply_email": find_apply_email(desc),
                       "source": "Remotive", "published_at": (j.get("publication_date", "") or "")[:10]}
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


def fetch_remoteok():
    data = _fetch("https://remoteok.com/api")
    out = []
    for j in data:
        if not isinstance(j, dict) or not j.get("id"):
            continue
        desc = strip_html(j.get("description", ""))
        tags = ", ".join(j.get("tags", []) or [])
        out.append({"title": j.get("position", ""), "company": j.get("company", ""),
                    "description": desc, "requirements": tags, "location": j.get("location", "") or "Remote",
                    "arrangement": "Remote", "salary": _salary(j.get("salary_min"), j.get("salary_max")),
                    "url": j.get("url", "") or j.get("apply_url", ""), "apply_email": find_apply_email(desc),
                    "source": "RemoteOK", "published_at": (j.get("date", "") or "")[:10]})
    return out


def _date_iso(v):
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        try:
            return datetime.datetime.utcfromtimestamp(v).date().isoformat()
        except Exception:
            return ""
    return str(v)[:10]


def fetch_arbeitnow():
    """First three board pages merged (page 1 alone re-scanned the same
    ~100 listings every run)."""
    seen, last_err = {}, None
    _profile = current_profile()
    for page in (1, 2, 3):
        try:
            data = _fetch(f"https://www.arbeitnow.com/api/job-board-api?page={page}")
        except Exception as e:
            last_err = e
            continue
        for j in data.get("data", []):
            u = j.get("url", "")
            if not u or u in seen:
                continue
            desc = strip_html(j.get("description", ""))
            remote = "Remote" if j.get("remote") else "On-site / hybrid"
            job = {"title": j.get("title", ""), "company": j.get("company_name", ""),
                   "description": desc, "requirements": ", ".join(j.get("tags", []) or []),
                   "location": j.get("location", ""), "arrangement": remote, "salary": "",
                   "url": u, "apply_email": find_apply_email(desc),
                   "source": "Arbeitnow", "published_at": _date_iso(j.get("created_at"))}
            # Pages 2-3 are ~300 listings each; keep only profile-target hits
            # from deeper pages so the agent's per-source cap can't slice
            # them away unseen.
            if page > 1 and not hunt_target(_profile, job):
                continue
            seen[u] = job
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


# --- MyJobMag Kenya (myjobmag.co.ke) -------------------------------------
# Public listing pages only (robots.txt allows them; pagination is path-based
# /page/2 style, no query strings). Cards carry title/company, a description
# excerpt, town location and day+month date — enough to score locally.
MYJOBMAG_BASE = "https://www.myjobmag.co.ke"
MYJOBMAG_FEED = MYJOBMAG_BASE + "/jobsxml.xml"
MYJOBMAG_FIELDS = ["/jobs-by-field/accounting-audit", "/jobs-by-field/banking"]
MYJOBMAG_PATHS = [
    "/jobs",
    "/jobs-by-title/accountant", "/jobs-by-title/accountant/2", "/jobs-by-title/accountant/3",
    "/jobs-by-title/finance-officer", "/jobs-by-title/finance-manager",
    "/jobs-by-title/finance-assistant", "/jobs-by-title/internal-auditor",
    "/jobs-by-title/accounts-assistant", "/jobs-by-title/auditor",
    "/jobs-by-title/credit-officer",
    "/jobs-by-field/accounting-audit", "/jobs-by-field/banking",
    "/jobs-by-field/administration", "/jobs-by-field/sales-marketing",
]
_MYJOBMAG_MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june",
     "july", "august", "september", "october", "november", "december"])}


def _mj_date(text):
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+)", text or "")
    if not m:
        return ""
    mon = _MYJOBMAG_MONTHS.get(m.group(2).lower())
    if not mon:
        return ""
    try:
        today = datetime.date.today()
        d = datetime.date(today.year, mon, int(m.group(1)))
    except Exception:
        return ""
    if d > today + datetime.timedelta(days=1):  # card shows day+month only; a future date means last year
        try:
            d = d.replace(year=d.year - 1)
        except Exception:
            return ""
    return d.isoformat()


def parse_myjobmag(html_text):
    """Parse MyJobMag listing cards (<li class='job-list-li'>…<h2><a href='/job/…'>)."""
    out = []
    for chunk in re.split(r"(?=<li class=[\"']job-list-li)", html_text or ""):
        m = re.search(r"<h2><a\s+href=[\"'](/job/[^\"']+)[\"'][^>]*>(.*?)</a></h2>", chunk, re.S | re.I)
        if not m:
            continue
        url = MYJOBMAG_BASE + m.group(1)
        title_raw = strip_html(m.group(2))
        title, company = title_raw, ""
        hits = [mm.start() for mm in re.finditer(r"\s+at\s+", title_raw, re.I)]
        if hits:
            i = hits[-1]
            title, company = title_raw[:i].strip(), title_raw[i + 4:].strip()
        dm = re.search(r"<li class=[\"']job-desc[\"']>(.*?)</li>", chunk, re.S | re.I)
        desc = strip_html(dm.group(1))[:1500] if dm else ""
        lm = re.search(r"href=['\"]/jobs-location/[^'\"]+['\"][^>]*>([^<]+)</a>", chunk, re.I)
        location = strip_html(lm.group(1)) if lm else ""
        tm = re.search(r"id=[\"']job-date[\"']>\s*([^<]+)", chunk, re.I)
        out.append({"title": title, "company": company, "description": desc, "requirements": "",
                    "location": location, "arrangement": "", "salary": "",
                    "url": url, "apply_email": find_apply_email(desc),
                    "source": "MyJobMag", "published_at": _mj_date(tm.group(1) if tm else "")})
    return out


def _fetch_html(url, timeout=20):
    req = urllib.request.Request(url, headers={**UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def _fetch_html_browser(url, timeout=25):
    """HTML listing boards (BrighterMonday/JobWebKenya/company pages) sit
    behind bot checks that refuse non-browser agents; use a browser UA here.
    The JSON APIs above keep the identifying JobPilot UA."""
    req = urllib.request.Request(url, headers=_HTML_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def fetch_myjobmag():
    """Fresh hunt per run: the public XML feed (latest 100 postings, all
    fields) plus a profile-rotated batch of title and page-2 listing paths.
    Never repeats the same hand-picked page list every scan."""
    seen, last_err = {}, None
    try:
        feed_xml = _fetch_html(MYJOBMAG_FEED)
        for j in parse_feed_jobs(feed_xml, "MyJobMag", default_location="Kenya"):
            if j.get("title") and j.get("url"):
                seen[j["url"]] = j
    except Exception as e:
        last_err = e
    run_no = _hunt_run_no("myjobmag")
    terms = hunt_terms()
    bases = [f"/jobs-by-title/{t}" for t in terms]
    pages2 = [b + "/2" for b in bases]
    pages3 = [b + "/3" for b in bases]
    paths = _uniq_keep(local_search_paths() +
                       _rotate_persistent(bases, "myjobmag", 6) +
                       _rotate_persistent(pages2, "myjobmag-pages", 3) +
                       _rotate_persistent(pages3, "myjobmag-pages3", 2) +
                       _rotate_persistent(MYJOBMAG_FIELDS, "myjobmag-fields", 2))
    _consec_fail = 0
    for path in paths:
        try:
            for j in parse_myjobmag(_fetch_html(MYJOBMAG_BASE + path)):
                if j.get("title"):
                    seen[j["url"]] = j
            _consec_fail = 0
        except Exception as e:  # one blocked/gone page must not kill the source
            last_err = e
            _consec_fail += 1
            if _consec_fail >= 3:
                break  # network/source down: stop dragging the scan; retry next run
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


# --- BrighterMonday Kenya --------------------------------------------------
# Server-rendered listing cards; robots.txt allows /jobs category pages and
# pagination via ?page=2..10. Fetch relevant categories, not just finance.
BRIGHTERMONDAY_BASE = "https://www.brightermonday.co.ke"
BRIGHTERMONDAY_PATHS = [
    "/jobs/accounting-auditing-finance", "/jobs/accounting-auditing-finance?page=2",
    "/jobs/banking-finance-insurance", "/jobs/banking-finance-insurance?page=2",
    "/jobs/admin-office", "/jobs/customer-service-support", "/jobs/sales",
    "/jobs/supply-chain-procurement", "/jobs/management-business-development",
    "/jobs/ngo-npo-charity", "/jobs/human-resources", "/jobs",
]
_BM_SECONDARY_PATHS = [
    "/jobs/banking-finance-insurance", "/jobs/admin-office", "/jobs/customer-service-support",
    "/jobs/sales", "/jobs/supply-chain-procurement", "/jobs/management-business-development",
    "/jobs/ngo-npo-charity", "/jobs/human-resources",
]
_BM_TOWNS = _KENYA_TOWNS


def _bm_date(text):
    t = (text or "").lower()
    today = datetime.date.today()
    m = re.search(r"posted\s+today", t)
    if m:
        return today.isoformat()
    m = re.search(r"posted\s+yesterday", t)
    if m:
        return (today - datetime.timedelta(days=1)).isoformat()
    m = re.search(r"posted\s+(\d+)\s+days?\s+ago", t)
    if m:
        return (today - datetime.timedelta(days=int(m.group(1)))).isoformat()
    m = re.search(r"posted\s+(\d+)\s+weeks?\s+ago", t)
    if m:
        return (today - datetime.timedelta(days=7 * int(m.group(1)))).isoformat()
    m = re.search(r"(\d{1,2})\s+([a-z]{3,9})\.?\s+(20\d\d)", t)
    if m:
        mon = _MYJOBMAG_MONTHS.get(m.group(2)[:3]) or _MONTHS_FULL.get(m.group(2))
        if mon:
            try:
                return datetime.date(int(m.group(3)), mon, int(m.group(1))).isoformat()
            except Exception:
                pass
    return ""


def parse_brightermonday(html_text):
    out = []
    for chunk in re.split(r'(?=<h3 id="job-\d+-title")', html_text or ""):
        m = re.search(r'href="(https://www\.brightermonday\.co\.ke/listings/[^"]+)"[^>]*>([^<]+)</a>', chunk)
        if not m:
            continue
        url = m.group(1)
        title = strip_html(m.group(2))
        tm = re.search(r'title="([^"]+)"', m.group(0))
        if tm:
            title = strip_html(tm.group(1))
        cm = re.search(r'<span class="truncate[^"]*">([^<]+)</span>', chunk)
        company = strip_html(cm.group(1)) if cm else ""
        text = strip_html(chunk)
        desc = text
        if company:
            ci = text.lower().find(company.lower())
            if ci >= 0:
                rest = text[ci + len(company):].strip(" -–—")
                rest = re.sub(r"^(New\s*)?\(?posted[^)]*\)?\s*", "", rest, flags=re.I).strip(" -–—")
                if " - " in rest[:100]:
                    rest = rest.split(" - ", 1)[1].strip()
                desc = rest[:1200]
        towns = [mm for mm in re.finditer(r"\b(" + "|".join(_BM_TOWNS) + r")\b", text, re.I)]
        location = towns[-1].group(1).title() if towns else ""
        _tt = re.search(r"\b(" + "|".join(_BM_TOWNS) + r")\b", title, re.I)  # title town beats card-body mentions
        if _tt:
            location = _tt.group(1).title()
        sm = re.search(r"(?:KSh|KES)\s*[\d,]+(?:\s*[-–]\s*[\d,]+)?", text)
        am = re.search(r"\b(Full[-\s]time|Part[-\s]time|Contract|Internship)\b", text, re.I)
        dm = re.search(r"posted\s+[^)]+\)", text, re.I)
        out.append({"title": title, "company": company, "description": desc, "requirements": "",
                    "location": location, "arrangement": am.group(1).title() if am else "",
                    "salary": sm.group(0) if sm else "", "url": url,
                    "apply_email": find_apply_email(desc), "source": "BrighterMonday",
                    "published_at": _bm_date(dm.group(0) if dm else text)})
    return out


def fetch_brightermonday():
    """Finance pages sequentially with a published-date watermark: keep
    paging while the newest items are at/after the watermark (fresh ads
    may still be deeper), stop once a page is entirely older. Watermark
    advances to the oldest date actually fetched on a full sweep, or the
    newest date on an early stop — never past unseen ads. Rotated deeper
    pages and secondary categories ride along as before."""
    run_no = _hunt_run_no("brightermonday")
    _wm_key = "wm:brightermonday:finance"
    _wm = _hunt_state_get(_wm_key, "") or ""
    if not re.fullmatch(r"20\d\d-\d\d-\d\d", _wm or ""):
        _wm = ""
    seen, last_err = {}, None
    _all_dates, _stopped_early = [], False
    for _p in range(1, 6):
        _path = ("/jobs/accounting-auditing-finance" if _p == 1
                 else f"/jobs/accounting-auditing-finance?page={_p}")
        try:
            _jobs = parse_brightermonday(_fetch_html_browser(BRIGHTERMONDAY_BASE + _path))
        except Exception as e:
            last_err = e
            break
        for j in _jobs:
            if j.get("title"):
                seen[j["url"]] = j
        _dates = sorted(j.get("published_at") or "" for j in _jobs if j.get("published_at"))
        _all_dates.extend(_dates)
        if _wm and _p >= 2 and _dates and _dates[-1] < _wm:
            _stopped_early = True
            break
    if _all_dates:
        # Bounded loop: we may have missed ads older than the oldest fetched
        # on the last page — advance only to that oldest date (they will be
        # re-found while >= watermark); an early watermark stop advances to
        # the newest date seen.
        _hunt_state_set(_wm_key, max(_all_dates) if _stopped_early else min(_all_dates))
    deep = [f"/jobs/accounting-auditing-finance?page={p}" for p in range(6, 13)]
    paths = _uniq_keep(_rotate_persistent(deep, "brightermonday-deep", 2) +
                       _rotate_persistent(_BM_SECONDARY_PATHS, "brightermonday-secondary", 3) +
                       _rotate_persistent(BRIGHTERMONDAY_PATHS, "brightermonday", 1))
    for path in paths:
        try:
            for j in parse_brightermonday(_fetch_html_browser(BRIGHTERMONDAY_BASE + path)):
                if j.get("title"):
                    seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


# --- Career Point Kenya (WordPress REST API + RSS fallback) ----------------
# One REST request returns full post content (including the "How to Apply"
# section + employer email), far richer than the listing excerpt.
CAREERPOINT_API = ("https://www.careerpointkenya.co.ke/wp-json/wp/v2/posts"
                   "?per_page=60&_fields=id,link,title,date,content,excerpt")
CAREERPOINT_FEED = "https://www.careerpointkenya.co.ke/feed/"


def parse_careerpoint_json(posts):
    out = []
    for p in posts or []:
        if not isinstance(p, dict):
            continue
        raw_title = (p.get("title") or {}).get("rendered", "") if isinstance(p.get("title"), dict) else (p.get("title") or "")
        title, company = _split_title_company(raw_title, prefer_job_word=True)
        if not title:
            continue
        content_html = (p.get("content") or {}).get("rendered", "") if isinstance(p.get("content"), dict) else (p.get("content") or "")
        desc = strip_html(content_html or ((p.get("excerpt") or {}).get("rendered", "")))
        email = extract_apply_email_from_html(content_html) or find_apply_email(desc)
        out.append({"title": title, "company": company, "description": desc[:12000],
                    "requirements": "", "location": _guess_location(desc, "Kenya"),
                    "arrangement": "", "salary": _salary(desc),
                    "url": p.get("link", "") or "", "apply_email": email,
                    "source": "CareerPoint Kenya",
                    "published_at": (p.get("date", "") or "")[:10]})
    return out


def fetch_careerpoint():
    """Latest 60 (full content incl. employer email) plus two rotated
    WordPress REST search slices per run — searching reaches targeted ads
    that have already rolled off the latest-60 window between slow runs."""
    seen, last_err = {}, None
    # Per-term published-date watermark (WP REST `after=`): search slices
    # only re-download postings newer than the last slice saw, instead of
    # re-fetching the same 30 every run. A full page advances the watermark
    # only to its OLDEST item so truncated slices never skip unseen ads.
    requests = [(CAREERPOINT_API, None)]
    for term in (_rotate_persistent(hunt_terms(current_profile()), "careerpoint", 2) or []):
        _wm_key = "wm:careerpoint:" + term
        _wm = _hunt_state_get(_wm_key, "") or ""
        _u = ("https://www.careerpointkenya.co.ke/wp-json/wp/v2/posts?per_page=30"
              "&_fields=id,link,title,date,content,excerpt&search="
              + urllib.parse.quote(term.replace("-", " ")))
        if re.fullmatch(r"20\d\d-\d\d-\d\d", _wm or ""):
            _u += "&after=" + urllib.parse.quote(_wm + "T00:00:00")
        requests.append((_u, _wm_key))
    for u, _wm_key in requests:
        try:
            got = parse_careerpoint_json(_fetch_json(u, timeout=25))
        except Exception as e:
            last_err = e
            continue
        if _wm_key and got:
            _dates = sorted(j.get("published_at") or "" for j in got if j.get("published_at"))
            if _dates:
                _hunt_state_set(_wm_key, _dates[0] if len(got) >= 30 else _dates[-1])
        for j in got:
            if j.get("url"):
                seen[j["url"]] = j
    if seen:
        return list(seen.values())
    try:
        return parse_feed_jobs(_fetch_html_browser(CAREERPOINT_FEED, timeout=20),
                               "CareerPoint Kenya", prefer_job_word=True, default_location="Kenya")
    except Exception:
        if last_err is not None:
            raise last_err
        raise


# --- Jobs in Kenya (.co.ke) RSS feed ---------------------------------------
JOBSINKENYA_FEED = "https://www.jobsinkenya.co.ke/feed/"


def parse_jobsinkenya_feed(xml_text):
    return parse_feed_jobs(xml_text, "Jobs in Kenya", prefer_job_word=False, default_location="Kenya")


def fetch_jobsinkenya():
    """Latest feed (page 2 only while the watermark says fresh ads may
    still be deeper) plus one rotated WordPress search feed slice
    (targeted ads that rolled off the latest-N window between runs)."""
    seen, last_err = {}, None
    _wm_key = "wm:jobsinkenya:feed"
    _wm = _hunt_state_get(_wm_key, "") or ""
    if not re.fullmatch(r"20\d\d-\d\d-\d\d", _wm or ""):
        _wm = ""
    _all_dates = []
    try:
        _p1 = parse_jobsinkenya_feed(_fetch_html_browser(JOBSINKENYA_FEED, timeout=20))
    except Exception as e:
        _p1, last_err = [], e
    for j in _p1:
        if j.get("url"):
            seen[j["url"]] = j
    _d1 = sorted(j.get("published_at") or "" for j in _p1 if j.get("published_at"))
    _all_dates.extend(_d1)
    _quiet = bool(_wm and _d1 and _d1[-1] < _wm)
    if not _quiet:
        try:
            for j in parse_jobsinkenya_feed(_fetch_html_browser(JOBSINKENYA_FEED + "?paged=2", timeout=20)):
                if j.get("url"):
                    seen[j["url"]] = j
                if j.get("published_at"):
                    _all_dates.append(j["published_at"])
        except Exception as e:
            last_err = e
    if _all_dates:
        _hunt_state_set(_wm_key, max(_all_dates) if _quiet else min(_all_dates))
    for term in (_rotate_persistent(hunt_terms(current_profile()), "jobsinkenya-search", 1) or []):
        _u = ("https://www.jobsinkenya.co.ke/?s="
              + urllib.parse.quote(term.replace("-", " ")) + "&feed=rss2")
        try:
            for j in parse_jobsinkenya_feed(_fetch_html_browser(_u, timeout=20)):
                if j.get("url"):
                    seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


# --- JobWebKenya -------------------------------------------------------------
# Classic server-rendered WordPress listings. robots.txt sets Crawl-delay: 60
# for all agents, so this fetcher deliberately makes ONE request per scan:
# the latest RSS feed (full post content across all categories), falling back
# to the accounting category page only if the feed fails.
JOBWEBKENYA_CATEGORY_URL = "https://jobwebkenya.com/job-category/accounting-accounting-jobs-in-kenya-2013/"
JOBWEBKENYA_FEED = "https://jobwebkenya.com/feed/"


def parse_jobwebkenya(html_text):
    out = []
    for chunk in re.split(r'(?=<li class="job[\s"])', html_text or ""):
        m = re.search(r'<div id="titlo">\s*<strong><a href="([^"]+)">(.*?)</a>', chunk, re.S | re.I)
        if not m:
            continue
        raw = strip_html(m.group(2))
        title, company = raw, ""
        hits = [mm.start() for mm in re.finditer(r"\s+[–—-]\s+", raw)]
        if hits:
            i = hits[-1]  # separator " – " / " - " is 3 chars in the raw title
            cand_title, cand_co = raw[:i].strip(), raw[i + 3:].strip()
            if cand_co and len(cand_co.split()) <= 6:
                title, company = cand_title, cand_co
        if not company:
            ahits = [mm.start() for mm in re.finditer(r"\s+at\s+", raw, re.I)]
            if ahits:
                i = ahits[-1]
                cand_title, cand_co = raw[:i].strip(), raw[i + 4:].strip()
                if cand_co and len(cand_co.split()) <= 6:
                    title, company = cand_title, cand_co
        em = re.search(r'<div id="exc">(.*?)</div>', chunk, re.S | re.I)
        desc = strip_html(em.group(1))[:1500] if em else ""
        lm = re.search(r">Location:</strong>\s*([^<]+)", chunk) or re.search(r'id="location">\s*(?:<strong>[^<]*</strong>)?\s*([^<]+)', chunk)
        location = strip_html(lm.group(1)) if lm else ""
        dm = re.search(r'<span class="year">\s*([^<]+)', chunk)
        published = ""
        if dm:
            for fmt in ("%d/%b/%Y", "%d/%B/%Y"):
                try:
                    published = datetime.datetime.strptime(dm.group(1).strip(), fmt).date().isoformat()
                    break
                except Exception:
                    continue
        am = re.search(r'class="jtype[^"]*">([^<]+)<', chunk)
        out.append({"title": title, "company": company, "description": desc, "requirements": "",
                    "location": location, "arrangement": strip_html(am.group(1)) if am else "",
                    "salary": "", "url": m.group(1), "apply_email": find_apply_email(desc),
                    "source": "JobWebKenya", "published_at": published})
    return out


def fetch_jobwebkenya():
    # ONE request per scan (robots Crawl-delay: 60): every third scan spends
    # that single request on a rotated profile search feed instead of the
    # latest feed, reaching targeted ads outside the latest-N window.
    _run_no = _hunt_run_no("jobwebkenya")
    _url = JOBWEBKENYA_FEED
    if _run_no % 3 == 0:
        _terms = _rotate_persistent(hunt_terms(current_profile()), "jobwebkenya-search", 1) or []
        if _terms:
            _url = ("https://jobwebkenya.com/?s="
                    + urllib.parse.quote(_terms[0].replace("-", " ")) + "&feed=rss2")
    try:
        jobs = parse_feed_jobs(_fetch_html_browser(_url, timeout=20),
                               "JobWebKenya", default_location="Kenya")
        if jobs:
            return jobs
    except Exception:
        pass
    return parse_jobwebkenya(_fetch_html_browser(JOBWEBKENYA_CATEGORY_URL, timeout=20))


# --- Corporate Staffing Services (WordPress tag feed) --------------------
# Public tag feed for finance/accounting jobs carries full post content and
# often the employer's listed application email. The board's own service
# address is filtered by BOARD_EMAIL_DOMAINS.
CORPORATE_STAFFING_FEED = ("https://www.corporatestaffing.co.ke/"
                           "tag/finance-and-accounting-jobs-in-kenya/feed/")


def parse_corporate_staffing_feed(xml_text):
    return [j for j in parse_feed_jobs(xml_text, "Corporate Staffing",
                                       prefer_job_word=True, default_location="Kenya")
            if j.get("title")]


def fetch_corporate_staffing():
    return parse_corporate_staffing_feed(_fetch_html_browser(CORPORATE_STAFFING_FEED, timeout=20))


# --- Ajiraplex (public partner JSON feed, Kenya) ---------------------------
# Public JSON feed listing Kenyan vacancies (including accounting/finance
# roles with listed employer emails on their detail pages). The feed summary
# is usually empty, so profile-relevant jobs are detail-enriched here (bounded
# concurrency + reuse of already-stored job rows) before scoring.
AJIRAPLEX_FEED = "https://www.ajiraplex.com/partners/jobs/feed.json?country=KE&limit=50&page=1"


def parse_ajiraplex_json(items):
    out = []
    for j in items or []:
        if not isinstance(j, dict):
            continue
        title = strip_html(j.get("title") or "")
        url = j.get("canonicalUrl") or j.get("url") or ""
        if not title or not url:
            continue
        summary = strip_html(j.get("summary") or "")
        out.append({
            "title": title,
            "company": strip_html(j.get("company") or ""),
            "description": summary,
            "requirements": "", "category": j.get("category") or "",
            "location": j.get("locationLabel") or j.get("location") or "",
            "arrangement": strip_html(j.get("employmentType") or "") or
                           ("Remote" if str(j.get("remote")).lower() == "true" else ""),
            "salary": "", "url": url,
            "apply_email": find_apply_email(summary), "source": "Ajiraplex",
            "published_at": (j.get("publishedAt") or "")[:10],
            "closing_at": ((j.get("deadline") or "")[:10] or find_deadline(summary)),
        })
    return out


def _ajiraplex_enrich(job, timeout=15):
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is not None:
            _pid = _db._active_pid_fast()
            row = _db.row("SELECT apply_email, description, closing_at FROM jobs WHERE dedupe_key=? ORDER BY (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main')) DESC LIMIT 1",
                          (_db.dedupe_key(job), _pid, _pid))
            em = (row or {}).get("apply_email") or ""
            if em and _clean_email(em) == em and len((row or {}).get("description") or "") >= 250:
                job["apply_email"] = em
                job["description"] = row["description"][:12000]
                if row.get("closing_at"):
                    job["closing_at"] = row["closing_at"][:10]
                return job
    except Exception:
        pass
    try:
        html_text = _fetch_html_browser(job.get("url", ""), timeout=timeout)
        text = extract_detail_text(html_text, "Ajiraplex", job.get("url", ""))
        if len(text) >= 80:
            job["description"] = text[:12000]
        em = find_apply_email(text) or extract_apply_email_from_html(html_text)
        if em:
            job["apply_email"] = em
        closing = find_deadline(text) or find_deadline(strip_html(html_text))
        if closing:
            job["closing_at"] = closing
    except Exception:
        pass
    return job


def fetch_ajiraplex():
    data = _fetch_json(AJIRAPLEX_FEED, timeout=20)
    raw = data.get("jobs", []) if isinstance(data, dict) else (data or [])
    items = parse_ajiraplex_json(raw)
    try:
        from . import db as _db
        profile = _db.get_profile() if getattr(_db, "_conn", None) is not None else {}
    except Exception:
        profile = {}
    ranked = [(hunt_relevance(profile, j), j) for j in items]
    ranked = [pair for pair in ranked if pair[0] > 0]
    ranked.sort(key=lambda pair: pair[1].get("published_at") or "", reverse=True)
    ranked.sort(key=lambda pair: -pair[0])
    selected = [j for _rel, j in ranked[:14]]
    if not selected:
        return items[:10]
    results = {}
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ajiraplex")
    try:
        futs = {pool.submit(_ajiraplex_enrich, dict(j)): j for j in selected}
        try:
            for fut in as_completed(futs, timeout=45):
                try:
                    got = fut.result()
                    if got.get("url"):
                        results[got["url"]] = got
                except Exception:
                    continue
        except Exception:
            pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return [results.get(j["url"]) or j for j in selected]


# --- Direct company career pages (user watchlist) -----------------------------
# Settings → Automation → "Company career pages to watch": paste direct
# company career-search URLs (e.g. found via Google). Each page is fetched
# once per scan and job links / JSON-LD JobPostings are harvested from it.
# Greenhouse and Lever boards are read through their public JSON APIs.
_GENERIC_LINK_WORDS = ("login", "sign in", "sign up", "register", "view all", "see all",
                       "learn more", "apply now", "home", "contact", "about us", "privacy", "terms")


def _company_from_host(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    parts = [p for p in host.split(".") if p and p not in
             ("www", "careers", "career", "jobs", "job", "hk", "co", "com", "org", "net", "ke", "io", "ai", "gh", "za", "ng")]
    return parts[0].replace("-", " ").title() if parts else ""


def _jsonld_job_postings(html_text):
    found = []
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
                         html_text or "", re.S | re.I):
        raw = m.group(1).strip()
        if raw.startswith("<![CDATA[") and raw.endswith("]]>"):
            raw = raw[9:-3]
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        stack = [obj]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
                continue
            if not isinstance(cur, dict):
                continue
            typ = cur.get("@type", "")
            if typ == "JobPosting" or (isinstance(typ, list) and "JobPosting" in typ):
                found.append(cur)
            if "@graph" in cur:
                stack.append(cur["@graph"])
    return found


def _jsonld_location(jp):
    loc = jp.get("jobLocation")
    if isinstance(loc, list) and loc:
        loc = loc[0]
    if isinstance(loc, dict):
        addr = loc.get("address")
        if isinstance(addr, dict):
            parts = [addr.get(k) for k in ("addressLocality", "addressRegion", "addressCountry")]
            return ", ".join(str(x) for x in parts if isinstance(x, str) and x.strip())
        if isinstance(addr, str):
            return addr
        if isinstance(loc.get("name"), str):
            return loc["name"]
    return ""


def parse_career_page(html_text, page_url):
    company = _company_from_host(page_url)
    out, seen = [], set()
    # 1) schema.org JobPosting structured data when present
    for jp in _jsonld_job_postings(html_text):
        title = strip_html(jp.get("title") or jp.get("name") or "")
        if not title:
            continue
        url = jp.get("url") or ""
        if not url and isinstance(jp.get("identifier"), dict):
            url = jp["identifier"].get("value") or ""
        if not url:
            url = page_url
        url = urllib.parse.urljoin(page_url, str(url))
        if url in seen:
            continue
        seen.add(url)
        org = jp.get("hiringOrganization")
        if isinstance(org, dict):
            org = org.get("name") or ""
        desc = strip_html(jp.get("description", ""))[:4000]
        out.append({"title": title, "company": str(org or company),
                    "description": desc, "requirements": "",
                    "location": _jsonld_location(jp), "arrangement": "", "salary": "",
                    "url": url, "apply_email": find_apply_email(desc),
                    "source": "Company careers",
                    "published_at": (jp.get("datePosted") or "")[:10]})
    # 2) ordinary listing links
    anchor_re = re.compile(
        r"<a\s+([^>]*?\bhref\s*=\s*[\"']([^\"']+)[\"'][^>]*)>(.*?)</a>", re.S | re.I)
    for m in anchor_re.finditer(html_text or ""):
        href = m.group(2).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        title = strip_html(m.group(3))
        if len(title) < 4:
            tm = re.search(r'\btitle\s*=\s*["\']([^"\']+)["\']', m.group(1), re.I)
            if tm:
                title = strip_html(tm.group(1))
        if not (8 <= len(title) <= 110):
            continue
        low = title.lower()
        # Word-boundary generic check: substring matching dropped real
        # titles like "Registered Nurse" (contains the generic "register").
        if any(re.search(r"\b" + re.escape(w) + r"\b", low) for w in _GENERIC_LINK_WORDS):
            continue
        if not re.search(r"job|career|vacanc|opening|position|listing|opportunit|apply", href + " " + low, re.I):
            continue
        url = urllib.parse.urljoin(page_url, href)
        if url in seen or url.rstrip("/") == (page_url or "").rstrip("/"):
            continue
        if any(x in url.lower() for x in ("/login", "/signin", "/signup", "/register", "privacy", "terms")):
            continue
        seen.add(url)
        ctx = strip_html(html_text[max(0, m.start() - 500):m.start() + 900])
        lm = re.search(r"[Ll]ocation\s*[:\-]\s*([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2}(?:\s*,\s*[A-Z][A-Za-z]+){0,2})", ctx)
        _host = (urllib.parse.urlparse(page_url).hostname or "").lower()
        _loc = lm.group(1).strip() if lm else ("Kenya" if _host.endswith(".ke") else "")
        out.append({"title": title, "company": company, "description": ctx[:1200], "requirements": "",
                    "location": _loc, "arrangement": "", "salary": "",
                    "url": url, "apply_email": find_apply_email(ctx), "source": "Company careers",
                    "published_at": ""})
        if len(out) >= 60:
            break
    return out


def _ats_target(url):
    """Identify public ATS JSON endpoints from a watchlist URL.
    Returns (kind, token, extra): greenhouse/lever/ashby/recruitee/
    smartrecruiters use token=board/company; workday token=tenant and
    extra=(site, host). Falls back to ("", "", "") for generic pages."""
    try:
        p = urllib.parse.urlparse(url)
    except Exception:
        return "", "", ""
    host = (p.hostname or "").lower()
    segs = [s for s in p.path.split("/") if s]
    if "greenhouse.io" in host:
        qs = urllib.parse.parse_qs(p.query)
        tok = (qs.get("for") or qs.get("board") or qs.get("token") or [""])[0]
        if not tok:
            cand = [s for s in segs if s not in
                    ("embed", "job_board", "jobs", "v1", "boards", "board")]
            tok = cand[0] if cand else ""
        if tok:
            return "greenhouse", tok, ""
    if host == "jobs.lever.co" or host.endswith(".lever.co"):
        cand = [s for s in segs if s != "jobs"]
        if cand:
            return "lever", cand[0], ""
    if "ashbyhq.com" in host:
        cand = [s for s in segs if s not in ("jobs",)]
        if cand:
            return "ashby", cand[0], ""
    if host.endswith(".recruitee.com"):
        tenant = host.split(".")[0]
        if tenant and tenant not in ("www", "boards"):
            return "recruitee", tenant, ""
    if "smartrecruiters.com" in host:
        cand = [s for s in segs if s not in ("jobs", "postings", "careers")]
        if cand:
            return "smartrecruiters", cand[0], ""
    if host.endswith(".myworkdayjobs.com"):
        tenant = host.split(".")[0]
        site = ""
        # /en-US/<Site>/jobs, /<locale>/<Site>/jobs, /<Site>/jobs patterns
        if "jobs" in segs:
            _ji = segs.index("jobs")
            if _ji >= 1:
                site = segs[_ji - 1]
        if tenant:
            return "workday", tenant, (site, host)
    return "", "", ""


def parse_greenhouse_json(data, company_fallback=""):
    out = []
    for j in (data or {}).get("jobs", []) or []:
        if not isinstance(j, dict):
            continue
        title = strip_html(j.get("title") or "")
        if not title:
            continue
        content = j.get("content") or ""
        desc = strip_html(content)
        loc = j.get("location")
        loc = loc.get("name", "") if isinstance(loc, dict) else (loc or "")
        out.append({"title": title, "company": j.get("company_name") or company_fallback,
                    "description": desc[:12000], "requirements": "", "location": loc,
                    "arrangement": "", "salary": "", "url": j.get("absolute_url") or "",
                    "apply_email": find_apply_email(desc), "source": "Company careers",
                    "published_at": (j.get("updated_at") or "")[:10]})
    return out


def parse_lever_json(data, company_fallback=""):
    out = []
    for j in data or []:
        if not isinstance(j, dict):
            continue
        title = strip_html(j.get("text") or "")
        if not title:
            continue
        cats = j.get("categories") if isinstance(j.get("categories"), dict) else {}
        desc = strip_html(j.get("descriptionPlain") or j.get("description") or "")
        lists = j.get("lists") or []
        if isinstance(lists, list):
            for sec in lists:
                if isinstance(sec, dict):
                    desc = (desc + " " + strip_html(sec.get("text", "")) + " " +
                            strip_html(sec.get("content", ""))).strip()
        created = j.get("createdAt")
        pub = ""
        if isinstance(created, (int, float)):
            try:
                pub = datetime.datetime.utcfromtimestamp(created / 1000.0).date().isoformat()
            except Exception:
                pub = ""
        out.append({"title": title, "company": company_fallback,
                    "description": desc[:12000], "requirements": "",
                    "location": cats.get("location", "") or "", "arrangement": "",
                    "salary": "", "url": j.get("hostedUrl") or "",
                    "apply_email": find_apply_email(desc), "source": "Company careers",
                    "published_at": pub})
    return out


def _mk_job(title, company, desc, location, arrangement, url, source="Company careers", published=""):
    desc = strip_html(desc or "")
    return {"title": strip_html(title or ""), "company": strip_html(company or ""),
            "description": desc[:12000], "requirements": "", "location": location or "",
            "arrangement": arrangement or "", "salary": "", "url": url or "",
            "apply_email": find_apply_email(desc), "source": source,
            "published_at": str(published or "")[:10]}


def parse_ashby_json(data, company_fallback=""):
    """Ashby public posting API: GET /posting-api/job-board/<board> -> {jobs:[...]}."""
    out = []
    for j in ((data or {}).get("jobs") or []):
        if not isinstance(j, dict) or not (j.get("title") or ""):
            continue
        out.append(_mk_job(j.get("title"), j.get("companyName") or company_fallback,
                           j.get("descriptionHtml") or j.get("description") or "",
                           j.get("locationName") or j.get("location") or "",
                           j.get("employmentType") or "",
                           j.get("applyUrl") or j.get("jobUrl") or "",
                           published=j.get("publishedAt") or ""))
    return out


def parse_recruitee_json(data, company_fallback=""):
    """Recruitee public offers API: GET https://<company>.recruitee.com/api/offers/."""
    out = []
    for j in ((data or {}).get("offers") or []):
        if not isinstance(j, dict) or not (j.get("title") or ""):
            continue
        loc = j.get("location") or ""
        if isinstance(loc, dict):
            loc = ", ".join(str(loc.get(k) or "") for k in ("city", "country") if loc.get(k))
        out.append(_mk_job(j.get("title"), j.get("company") or company_fallback,
                           j.get("description") or "",
                           loc, j.get("employment_type") or j.get("type") or "",
                           j.get("careers_url") or j.get("apply_url") or j.get("url") or "",
                           published=j.get("created_at") or ""))
    return out


def _sr_description(item):
    """SmartRecruiters description text wherever the API nests it."""
    texts = []
    def _walk(node, depth=0):
        if depth > 4 or len(texts) >= 6:
            return
        if isinstance(node, str):
            if len(node) > 20:
                texts.append(node)
        elif isinstance(node, dict):
            for k in ("content", "text", "description"):
                if isinstance(node.get(k), str):
                    _walk(node[k], depth + 1)
            for v in node.values():
                _walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                _walk(v, depth + 1)
    _walk((item.get("jobAd") or {}).get("sections") if isinstance(item.get("jobAd"), dict) else None)
    if not texts:
        _walk(item.get("jobAd"))
    return " ".join(texts)


def parse_smartrecruiters_json(data, company_fallback=""):
    """SmartRecruiters postings API: GET /v1/companies/<id>/postings."""
    out = []
    for j in ((data or {}).get("content") or []):
        if not isinstance(j, dict):
            continue
        title = j.get("name") or j.get("title") or ""
        if not title:
            continue
        comp = j.get("company") if isinstance(j.get("company"), dict) else {}
        loc = j.get("location") if isinstance(j.get("location"), dict) else {}
        loc_txt = loc.get("fullLocation") or ", ".join(
            str(x) for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
        desc = _sr_description(j)
        out.append(_mk_job(title, comp.get("name") or company_fallback, desc,
                           loc_txt, j.get("typeOfEmployment") or j.get("employmentType") or "",
                           j.get("applyUrl") or j.get("ref") or "",
                           published=j.get("releasedDate") or j.get("createdOn") or ""))
    return out


def parse_workday_list_json(data, company_fallback="", base_url=""):
    """Workday CXS job-list response: {jobPostings:[{title, externalPath, bulletFields}]}."""
    out = []
    for j in ((data or {}).get("jobPostings") or []):
        if not isinstance(j, dict) or not (j.get("title") or ""):
            continue
        ext = str(j.get("externalPath") or "")
        url = (base_url.rstrip("/") + ext) if ext and base_url else ext
        bullets = j.get("bulletFields") or []
        loc = ""
        for b in (bullets if isinstance(bullets, list) else []):
            if isinstance(b, str) and any(c.isalpha() for c in b):
                loc = b
                break
        out.append(_mk_job(j.get("title"), company_fallback, "", loc, "", url))
    return out


def _workday_detail(base_url, tenant, site, job, timeout=20):
    """Enrich one Workday posting from its CXS detail payload (description,
    location, posted date) — list responses carry none of them."""
    ext = ""
    try:
        ext = urllib.parse.urlparse(job.get("url") or "").path or ""
    except Exception:
        pass
    if not ext or not site:
        return job
    try:
        data = _fetch_json(f"{base_url.rstrip('/')}/wday/cxs/{urllib.parse.quote(tenant)}/"
                           f"{urllib.parse.quote(site)}{ext}", timeout=timeout)
    except Exception:
        return job
    info = (data or {}).get("jobPostingInfo") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        return job
    desc = strip_html(info.get("jobDescription") or "")
    if desc and len(desc) > len(job.get("description") or ""):
        job = {**job, "description": desc[:12000],
               "apply_email": find_apply_email(desc) or job.get("apply_email", "")}
    loc = info.get("location") if isinstance(info.get("location"), dict) else None
    if loc:
        loc_txt = loc.get("text") or ", ".join(
            str(x) for x in (loc.get("country", {}).get("descriptor") if isinstance(loc.get("country"), dict) else "",
                             loc.get("subregion") or loc.get("region") or "") if x)
        if loc_txt:
            job = {**job, "location": loc_txt}
    if info.get("postedOn"):
        try:
            _po = datetime.datetime.strptime(str(info["postedOn"])[:10], "%Y-%m-%d").date()
            job = {**job, "published_at": _po.isoformat()}
        except Exception:
            pass
    if info.get("jobFamily") or info.get("jobReqId"):
        pass
    return job


def fetch_career_pages():
    """Watchlist fetcher: Settings career_pages (one URL per line/comma)."""
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None:
            return []
        raw = _db.get_settings().get("career_pages", "") or ""
    except Exception:
        return []
    urls = [u.strip() for u in re.split(r"[\s,;]+", raw) if u.strip().lower().startswith("http")]
    if len(urls) > 1:
        # Rotate the watchlist order each run so a slow/blocked page can
        # never permanently starve the pages behind it (expanded list ~50).
        _off = (_hunt_run_no("career-pages") * 7) % len(urls)
        urls = urls[_off:] + urls[:_off]
    seen, last_err = {}, None
    _page_failures = {}
    # Per-page consecutive counters (same streak model as source health)
    # so the daily maintenance can tell a dead watchlist page from one
    # having a bad day. Pages not attempted this scan keep their row.
    _page_health = _hunt_state_get("career_page_health", {}) or {}
    if not isinstance(_page_health, dict):
        _page_health = {}
    started = time.time()
    for u in urls[:60]:  # bound requests per scan
        if time.time() - started > 240:
            break
        _ph = _page_health.get(u) or {}
        _ph_now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        try:
            ats, tok, extra = _ats_target(u)
            jobs = []
            _company = _company_from_host(u)
            if ats == "greenhouse":
                try:
                    data = _fetch_json("https://boards-api.greenhouse.io/v1/boards/" +
                                       urllib.parse.quote(tok) + "/jobs?content=true", timeout=20)
                    jobs = parse_greenhouse_json(data, _company)
                except Exception as e:
                    last_err = e
            elif ats == "lever":
                try:
                    data = _fetch_json("https://api.lever.co/v0/postings/" +
                                       urllib.parse.quote(tok) + "?mode=json", timeout=20)
                    jobs = parse_lever_json(data, _company)
                except Exception as e:
                    last_err = e
            elif ats == "ashby":
                try:
                    data = _fetch_json("https://api.ashbyhq.com/posting-api/job-board/" +
                                       urllib.parse.quote(tok), timeout=20)
                    jobs = parse_ashby_json(data, _company)
                except Exception as e:
                    last_err = e
            elif ats == "recruitee":
                try:
                    data = _fetch_json(f"https://{urllib.parse.quote(tok)}.recruitee.com/api/offers/", timeout=20)
                    jobs = parse_recruitee_json(data, _company)
                except Exception as e:
                    last_err = e
            elif ats == "smartrecruiters":
                try:
                    data = _fetch_json("https://api.smartrecruiters.com/v1/companies/" +
                                       urllib.parse.quote(tok) + "/postings?limit=100", timeout=20)
                    jobs = parse_smartrecruiters_json(data, _company)
                except Exception as e:
                    last_err = e
            elif ats == "workday":
                try:
                    _site, _host = extra if isinstance(extra, tuple) else ("", "")
                    _base = f"https://{_host or (urllib.parse.urlparse(u).hostname or '')}"
                    if _site:
                        _data = _fetch_json_post(
                            f"{_base}/wday/cxs/{urllib.parse.quote(tok)}/{urllib.parse.quote(_site)}/jobs",
                            {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}, timeout=25)
                        jobs = parse_workday_list_json(_data, _company, _base)
                        if jobs:
                            _prof = current_profile()
                            _ranked = sorted(jobs, key=lambda j: -hunt_relevance(_prof, j))[:10]
                            _done = {}
                            for _j in _ranked:
                                _done[_j["url"]] = _workday_detail(_base, tok, _site, dict(_j))
                            jobs = [_done.get(j["url"]) or j for j in jobs]
                except Exception as e:
                    last_err = e
            if not jobs:
                jobs = parse_career_page(_fetch_html_browser(u, timeout=20), u)
            for j in jobs:
                if j.get("title"):
                    seen[j["url"]] = j
            _ph["last_at"] = _ph_now
            if jobs:
                _ph["failures"] = 0; _ph["fail_since"] = ""
                _ph["zero_runs"] = 0; _ph["zero_since"] = ""; _ph["last_error"] = ""
            else:
                if not int(_ph.get("zero_runs") or 0):
                    _ph["zero_since"] = _ph_now
                _ph["zero_runs"] = int(_ph.get("zero_runs") or 0) + 1
            _page_health[u] = _ph
        except Exception as e:
            last_err = e
            try:
                _host = (urllib.parse.urlparse(u).hostname or u)
            except Exception:
                _host = u
            _page_failures[_host] = f"{type(e).__name__}: {e}"[:160]
            _ph["last_at"] = _ph_now
            _ph["last_error"] = f"{type(e).__name__}: {e}"[:200]
            if not int(_ph.get("failures") or 0):
                _ph["fail_since"] = _ph_now
            _ph["failures"] = int(_ph.get("failures") or 0) + 1
            _page_health[u] = _ph
    # Per-page failures are tracked (not just swallowed) so a scan can
    # report which watchlist pages failed; the whole source only fails
    # when nothing at all could be read.
    try:
        _hunt_state_set("career_page_failures", _page_failures)
        _keep = {u.rstrip("/").lower() for u in urls}
        _page_health = {k: v for k, v in _page_health.items()
                        if str(k).rstrip("/").lower() in _keep}
        _hunt_state_set("career_page_health", _page_health)
    except Exception:
        pass
    if not seen and urls and last_err is not None:
        raise last_err
    return list(seen.values())


# --- Fuzu Kenya (public JSON-LD listings, no login) ------------------------
FUZU_JOBS_URL = "https://www.fuzu.com/jobs"


def _jsonld_item_lists(html_text):
    out = []
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
                         html_text or "", re.S | re.I):
        raw = m.group(1).strip()
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        stack = [obj]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                stack.extend(cur)
            elif isinstance(cur, dict):
                typ = cur.get("@type", "")
                if typ == "ItemList" or (isinstance(typ, list) and "ItemList" in typ):
                    out.append(cur)
                if "@graph" in cur:
                    stack.append(cur["@graph"])
    return out


def parse_fuzu_listings(html_text):
    """Fuzu publishes a fresh ItemList of public job cards in JSON-LD."""
    out, seen = [], set()
    for lst in _jsonld_item_lists(html_text):
        for item in (lst.get("itemListElement") or []):
            if not isinstance(item, dict):
                continue
            raw_title = strip_html(item.get("name") or "")
            url = str(item.get("url") or "").strip()
            if not raw_title or not url or url in seen:
                continue
            seen.add(url)
            title, company = _split_title_company(raw_title, prefer_job_word=True)
            out.append({"title": title or raw_title, "company": company,
                        "description": "", "requirements": "",
                        "location": _guess_location(raw_title, "Kenya"),
                        "arrangement": "", "salary": "", "url": url, "apply_email": "",
                        "source": "Fuzu", "published_at": ""})
    return out


def fuzu_detail(job, timeout=15):
    """Enrich a Fuzu card from its own JSON-LD JobPosting (description,
    employer, deadline, and any employer-listed email only)."""
    url = (job.get("url") or "").strip()
    if not url:
        return job
    try:
        raw = _fetch_html_browser(url, timeout=timeout)
    except Exception:
        return job
    jp = None
    for candidate in _jsonld_job_postings(raw):
        if str(candidate.get("url") or "").rstrip("/") == url.rstrip("/") or len(_jsonld_job_postings(raw)) == 1:
            jp = candidate
            break
    if jp is None:
        return job
    desc = strip_html(jp.get("description") or "")[:12000]
    email = find_apply_email(desc) or find_apply_email(strip_html(raw)) or extract_apply_email_from_html(raw)
    org = jp.get("hiringOrganization")
    if isinstance(org, dict): org = org.get("name") or ""
    valid = str(jp.get("validThrough") or "")[:10]
    if desc: job["description"] = desc
    if org: job["company"] = str(org)  # JSON-LD employer beats the card suffix
    if email: job["apply_email"] = email
    if valid: job["closing_at"] = valid
    loc = _jsonld_location(jp)
    if loc and not (job.get("location") or "").strip(): job["location"] = loc
    if jp.get("datePosted"): job["published_at"] = str(jp["datePosted"])[:10]
    _au = find_apply_url(raw, url)
    if _au: job["apply_url"] = _au
    return job


def fetch_fuzu():
    """Persistent cursor over profile terms; the public listing is re-read
    every scan (fresh cards always win) and rotated terms vary the query."""
    terms = hunt_terms(current_profile())
    queries = _rotate_persistent(terms, "fuzu", 2) or []
    seen, last_err = {}, None
    for term in queries:
        url = FUZU_JOBS_URL + "?" + urllib.parse.urlencode({"keywords": term.replace("-", " ")})
        try:
            for j in parse_fuzu_listings(_fetch_html_browser(url, timeout=20)):
                seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


# --- LinkedIn public guest jobs feed (no login/cookies) --------------------
LINKEDIN_GUEST_JOBS = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"


def parse_linkedin_jobs(html_text):
    out, seen = [], set()
    for chunk in re.split(r"<li[ >]", html_text or ""):
        href = re.search(r'href="(https://www\.linkedin\.com/jobs/(?:view|view/)[\w\-]+[^"]*)"', chunk)
        if not href:
            continue
        url = html.unescape(href.group(1)).split("?")[0]
        if url in seen:
            continue
        def _pick(pattern):
            m = re.search(pattern, chunk, re.S | re.I)
            return strip_html(m.group(1)) if m else ""
        title = _pick(r'<h3[^>]*base-search-card__title[^>]*>(.*?)</h3>')
        if not title:
            continue
        company = _pick(r'<h4[^>]*base-search-card__subtitle[^>]*>(.*?)</h4>')
        location = _pick(r'<span[^>]*job-search-card__location[^>]*>(.*?)</span>')
        posted = ""
        tm = re.search(r"<time[^>]+datetime=\"([^\"]+)\"", chunk, re.I)
        if tm: posted = str(tm.group(1))[:10]
        seen.add(url)
        out.append({"title": title, "company": company, "description": "",
                    "requirements": "", "location": location or "Kenya",
                    "arrangement": "", "salary": "", "url": url, "apply_email": "",
                    "source": "LinkedIn", "published_at": posted})
    return out


def fetch_linkedin():
    """Logged-out guest endpoint, deliberately paced: ONE rotated term, ONE
    page (past week) per run. LinkedIn rate-limits bursts (HTTP 429) from
    shared/cloud egress IPs, so this fetcher asks for little each run and
    stops at the first 403/429 instead of hammering — the agent's
    source-health backoff then defers LinkedIn for later runs. Terms rotate
    via the persistent cursor, so coverage accumulates across runs."""
    p = current_profile()
    target = search_target(p)
    location = target.get("city") or target.get("country") or "Kenya"
    terms = _rotate_persistent(hunt_terms(p), "linkedin", 1) or []
    seen, last_err = {}, None
    for term in terms:
        url = LINKEDIN_GUEST_JOBS + "?" + urllib.parse.urlencode(
            {"keywords": term.replace("-", " "), "location": location,
             "start": 0, "f_TPR": "r604800"})
        try:
            for j in parse_linkedin_jobs(_fetch_html_browser(url, timeout=20)):
                seen[j["url"]] = j
        except Exception as e:
            last_err = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (403, 429):
                break  # rate-limited/blocked: stop now, back off next runs
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


# --- ReliefWeb (UN/NGO jobs — a major Kenya hiring channel) -------------------
RELIEFWEB_API = "https://api.reliefweb.int/v2/jobs"


def parse_reliefweb_json(data):
    out, seen = [], set()
    for item in ((data or {}).get("data") or []):
        if not isinstance(item, dict):
            continue
        f = item.get("fields") if isinstance(item.get("fields"), dict) else item
        title = strip_html(f.get("title") or "")
        url = str(f.get("url") or "").strip()
        if not title or not url or url in seen:
            continue
        seen.add(url)
        company = ""
        src = f.get("source") or f.get("company") or ""
        if isinstance(src, list) and src and isinstance(src[0], dict):
            company = str(src[0].get("shortname") or src[0].get("name") or "")
        elif isinstance(src, dict):
            company = str(src.get("shortname") or src.get("name") or "")
        elif isinstance(src, str):
            company = src
        countries = f.get("country") or []
        loc_parts = []
        if isinstance(countries, list):
            loc_parts = [str(c.get("name")) for c in countries if isinstance(c, dict) and c.get("name")]
        elif isinstance(countries, dict) and countries.get("name"):
            loc_parts = [str(countries["name"])]
        _date = f.get("date") or {}
        pub = (_date.get("first-posted") or _date.get("created") or "") if isinstance(_date, dict) else str(_date or "")
        desc = strip_html(f.get("body") or f.get("description") or f.get("summary") or "")
        out.append({"title": title, "company": strip_html(company),
                    "description": desc[:12000], "requirements": "",
                    "location": ", ".join(loc_parts), "arrangement": "", "salary": "",
                    "url": url, "apply_email": find_apply_email(desc),
                    "source": "ReliefWeb", "published_at": str(pub)[:10],
                    "closing_at": find_deadline(desc)})
    return out


def _reliefweb_appname():
    """ReliefWeb requires a PRE-APPROVED appname on every API request
    (AccessDenied 403 otherwise). Set reliefweb_appname in Settings once
    ReliefWeb approves one (request form: docs.google.com/forms — see
    apidoc.reliefweb.int). The unapproved default keeps the source quietly
    off via _reliefweb_blocked instead of erroring on every run."""
    try:
        from . import db as _db
        v = str((_db.get_settings() or {}).get("reliefweb_appname") or "").strip()
        if v:
            return v
    except Exception:
        pass
    return "jobpilot-ai"


def _reliefweb_blocked(appname):
    """True when this appname was rejected as unapproved within the last
    7 days — retrying sooner only earns more 403s. Saving a different
    appname in Settings retries immediately."""
    try:
        st = _hunt_state_get("reliefweb_blocked", {}) or {}
        if not isinstance(st, dict) or st.get("appname") != appname:
            return False
        at = datetime.datetime.fromisoformat(str(st.get("at") or "").replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=datetime.timezone.utc)
        return (datetime.datetime.now(datetime.timezone.utc) - at).days < 7
    except Exception:
        return False


def fetch_reliefweb():
    """Rotated profile searches against ReliefWeb's public API. Kenya hits
    win; if a slice has none, its jobs are still returned (the agent's
    scope/scoring decides) rather than discarded blind. An unapproved
    appname (403) marks the source blocked for 7 days and returns quietly
    — no error spam on every scheduled run."""
    appname = _reliefweb_appname()
    if _reliefweb_blocked(appname):
        return []
    terms = _rotate_persistent(hunt_terms(current_profile()), "reliefweb", 2) or []
    seen, last_err = {}, None
    for term in terms:
        qs = urllib.parse.urlencode({
            "appname": appname, "profile": "list", "limit": 50,
            "query[value]": term.replace("-", " "), "query[operator]": "OR"})
        try:
            got = parse_reliefweb_json(_fetch_json(RELIEFWEB_API + "?" + qs, timeout=25))
        except urllib.error.HTTPError as e:
            _body = ""
            try:
                _body = e.read().decode("utf-8", "ignore")
            except Exception:
                pass
            if e.code == 403 and "approved appname" in _body:
                try:
                    _hunt_state_set("reliefweb_blocked", {
                        "appname": appname,
                        "at": datetime.datetime.now(datetime.timezone.utc).isoformat()})
                except Exception:
                    pass
                return []
            last_err = e
            continue
        except Exception as e:
            last_err = e
            continue
        for j in got:
            seen[j["url"]] = j
    if not seen and last_err is not None:
        raise last_err
    jobs = list(seen.values())
    ke = [j for j in jobs if "kenya" in " ".join(
        [(j.get("location") or ""), (j.get("title") or ""), (j.get("description") or "")[:300]]).lower()]
    return ke or jobs


# --- Keyless free job APIs: Jobicy, Himalayas, We Work Remotely --------------
# No account, no card, no phone verification for any of these. Terms:
#  - Jobicy (jobicy.com/api/jobs): credit Jobicy + keep apply links pointing
#    at the Jobicy listing URL (both satisfied: source="Jobicy", url=listing).
#    Pace ask: a new automated pass at most once per hour — the slow lane
#    cadence in the agent keeps cloud runs at ~hourly for this source.
#  - Himalayas (himalayas.app/jobs/api/search): use the supplied
#    applicationLink as the apply URL and credit Himalayas as source.
def parse_jobicy_json(data):
    out, seen = [], set()
    for j in ((data or {}).get("jobs") or []):
        if not isinstance(j, dict) or not (j.get("jobTitle") or ""):
            continue
        url = str(j.get("url") or "")
        if url in seen:
            continue
        seen.add(url)
        desc = strip_html(j.get("jobDescription") or j.get("jobExcerpt") or "")
        sal = ""
        if j.get("salaryMin"):
            sal = f"{j.get('salaryCurrency') or ''} {j.get('salaryMin')} - {j.get('salaryMax') or ''}".strip()
        out.append({"title": strip_html(j.get("jobTitle") or ""),
                    "company": strip_html(j.get("companyName") or ""),
                    "description": desc[:12000],
                    "requirements": ", ".join(j.get("jobTypeSlugs") or []),
                    "location": j.get("jobGeo") or "Remote", "arrangement": "Remote",
                    "salary": sal, "url": url, "apply_email": find_apply_email(desc),
                    "source": "Jobicy", "published_at": str(j.get("pubDate") or "")[:10],
                    "closing_at": str(j.get("expiryDate") or "")[:10] or find_deadline(desc)})
    return out


def fetch_jobicy():
    """General latest 100 (last-7-days window) + two rotated finance tags."""
    seen, last_err = {}, None
    tags = _rotate_persistent(["accounting", "finance", "bookkeeping", "treasury", "audit"],
                              "jobicy", 2) or []
    urls = ["https://jobicy.com/api/jobs?count=100"]
    for t in tags:
        urls.append("https://jobicy.com/api/jobs?count=100&tag=" + urllib.parse.quote(t))
    for u in urls:
        try:
            for j in parse_jobicy_json(_fetch(u, timeout=25)):
                seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


def parse_himalayas_json(data):
    out, seen = [], set()
    for j in ((data or {}).get("jobs") or []):
        if not isinstance(j, dict) or not (j.get("title") or ""):
            continue
        url = str(j.get("applicationLink") or j.get("guid") or "")
        if url in seen:
            continue
        seen.add(url)
        locs = []
        for _l in (j.get("locationRestrictions") or []):
            if isinstance(_l, dict):
                if _l.get("name"):
                    locs.append(str(_l["name"]))
            elif _l:
                locs.append(str(_l))
        desc = strip_html(j.get("description") or j.get("excerpt") or "")
        def _iso(v):
            if isinstance(v, (int, float)) and v > 1e9:
                try:
                    return datetime.datetime.utcfromtimestamp(v).date().isoformat()
                except Exception:
                    return ""
            return str(v or "")[:10] if re.match(r"20\d\d-\d\d-\d\d", str(v or "")) else ""
        out.append({"title": strip_html(j.get("title") or ""),
                    "company": strip_html(j.get("companyName") or ""),
                    "description": desc[:12000],
                    "requirements": ", ".join(j.get("categories") or []),
                    "location": ", ".join(locs) or "Remote",
                    "arrangement": "Remote",
                    "salary": str(int(j["minSalary"])) if isinstance(j.get("minSalary"), (int, float)) and j.get("minSalary") else "",
                    "url": url, "apply_email": find_apply_email(desc),
                    "source": "Himalayas", "published_at": _iso(j.get("pubDate")),
                    "closing_at": _iso(j.get("expiryDate")) or find_deadline(desc)})
    return out


def fetch_himalayas():
    """Two rotated profile searches. Country-restricted searches only in
    Local/Restricted modes; otherwise worldwide results stay eligible."""
    _prof = current_profile()
    _tgt = search_target(_prof)
    seen, last_err = {}, None
    for term in (_rotate_persistent(hunt_terms(_prof), "himalayas", 2) or []):
        qs = {"q": term.replace("-", " "), "limit": 20}
        if _tgt.get("mode") in ("local", "restricted") and _tgt.get("country"):
            qs["country"] = _tgt["country"]
        try:
            for j in parse_himalayas_json(_fetch_json(
                    "https://himalayas.app/jobs/api/search?" + urllib.parse.urlencode(qs), timeout=25)):
                seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


def fetch_wwr():
    """We Work Remotely main RSS (100 latest across categories; scoring and
    hunt filters narrow it downstream)."""
    return parse_feed_jobs(_fetch_html_browser("https://weworkremotely.com/remote-jobs.rss", timeout=25),
                           "WeWorkRemotely", default_location="Remote")


# --- Expanded Kenyan boards (2026-12-27) ----------------------------------
# vacancy.co.ke and work.ke are server-rendered listing pages. Jobooro,
# CareerJet KE and Indeed KE are fetched as plain public pages with the
# generic parser below — no CAPTCHA/login bypass of any kind; where a site
# blocks the fetch it fails cleanly and the agent health-tracks/backoffs it.

def _anchors(html_text):
    out = []
    for m in re.finditer(r'<a\s[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
                         html_text or "", re.S | re.I):
        href = (m.group(1) or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        txt = re.sub(r"\s+", " ", strip_html(m.group(2) or "")).strip()
        out.append((href, txt))
    return out


def _board_location(raw_loc, default="Kenya"):
    loc = re.sub(r"\s+", " ", (raw_loc or "")).strip(" ,")
    if re.search(r"\bremote\b|worldwide|global|anywhere", loc, re.I):
        return "Worldwide"
    return loc or default


def _split_board_title(text):
    """'Title – Company, Location' / 'Title | Company' / 'Title at Company'
    -> (title, company, location)."""
    parts = [p.strip() for p in re.split(r"\s[\u2013\u2014]\s|\s\|\s", text or "") if p.strip()]
    title, rest = "", ""
    if len(parts) >= 2:
        title, rest = parts[0], " ".join(parts[1:])
    elif " at " in (text or ""):
        title, rest = (text or "").rsplit(" at ", 1)
    else:
        title = (text or "").strip()
    company, loc = "", ""
    if rest.strip():
        segs = [s.strip() for s in rest.split(",") if s.strip()]
        if len(segs) >= 2:
            company, loc = segs[0], ", ".join(segs[1:])
        elif segs:
            company = segs[0]
    return title.strip(" .-"), company.strip(), _board_location(loc)


def parse_vacancyco_page(html_text, base_url="https://vacancy.co.ke/"):
    """vacancy.co.ke homepage cards: /jobs/<slug>-<hash> anchors whose text
    is 'Title – Company, Location'."""
    jobs, seen = [], set()
    for href, txt in _anchors(html_text):
        if "/jobs/" not in href or len(txt) < 8:
            continue
        url = urllib.parse.urljoin(base_url, href)
        if url in seen:
            continue
        seen.add(url)
        title, company, location = _split_board_title(txt)
        if len(title) < 4:
            continue
        jobs.append({"title": title, "company": company, "description": "",
                     "requirements": "", "location": location, "arrangement": "",
                     "salary": "", "url": url, "apply_email": "", "apply_url": "",
                     "source": "Vacancy.co.ke", "published_at": ""})
        if len(jobs) >= 60:
            break
    return jobs


def fetch_vacancyco():
    return parse_vacancyco_page(_fetch_html_browser("https://vacancy.co.ke/", timeout=20))


_WORKKE_PLACES = ["nairobi", "mombasa", "kisumu", "nakuru", "eldoret", "thika",
                  "machakos", "kakamega", "meru", "nyeri", "kericho", "narok",
                  "trans nzoia", "tatu city", "kenya", "various locations"]


def parse_workke_page(html_text, base_url="https://work.ke/"):
    """work.ke category pages: /jobs/<slug>-<company-slug>-<hash6> anchors
    with text 'Company · Location Title Closes ...'."""
    jobs, seen = [], set()
    places = sorted(set(_WORKKE_PLACES + list(_KENYA_TOWNS)), key=len, reverse=True)
    for href, txt in _anchors(html_text):
        m = re.match(r"^/jobs/([a-z0-9-]+)$", urllib.parse.urlparse(href).path)
        if not m or not re.search(r"-[0-9a-f]{6}$", m.group(1)):
            continue
        url = urllib.parse.urljoin(base_url, href)
        if url in seen:
            continue
        seen.add(url)
        company, sep, after = txt.partition("\u00b7")
        after = (after if sep else txt).strip()
        closing = find_deadline(txt)
        after = re.sub(r"\s*(Closes|Closing|Deadline not (provided|stated)|Deadline:?)\b.*$",
                       "", after, flags=re.I).strip()
        location, title = "Kenya", after
        after_l = after.lower()
        for pl in places:
            if after_l == pl or after_l.startswith(pl + " "):
                location = pl.title()
                title = after[len(pl):].strip(" -\u2013\u2014")
                break
        if after_l.startswith("home based"):
            location = "Worldwide"
        location = _board_location(location)
        if len(title) < 4:
            continue
        jobs.append({"title": title[:140], "company": company.strip() or "Work.ke",
                     "description": "", "requirements": "", "location": location,
                     "arrangement": "", "salary": "", "url": url, "apply_email": "",
                     "apply_url": "", "source": "Work.ke", "published_at": "",
                     "closing_at": closing})
        if len(jobs) >= 80:
            break
    return jobs


def fetch_workke():
    """work.ke category index -> entry-level/government/internships/
    graduate-trainees plus any finance-titled category, parsed per page."""
    seen, last_err = {}, None
    cats = {"entry-level", "government", "internships", "graduate-trainees"}
    try:
        idx = _fetch_html_browser("https://work.ke/jobs", timeout=20)
        for href, _t in _anchors(idx):
            m = re.match(r"^/jobs/([a-z0-9-]+)$", urllib.parse.urlparse(href).path)
            if m and not re.search(r"-[0-9a-f]{6}$", m.group(1)):
                slug = m.group(1)
                if any(k in slug for k in ("account", "financ", "bank", "treasur",
                                           "payment", "credit", "audit", "tax",
                                           "payroll", "loan", "lend")):
                    cats.add(slug)
    except Exception as e:
        last_err = e
    for slug in sorted(cats)[:6]:
        try:
            for j in parse_workke_page(
                    _fetch_html_browser(f"https://work.ke/jobs/{slug}", timeout=20)):
                if j.get("url"):
                    seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


_GENERIC_BOARD_SKIP = {"find jobs", "post a job", "search jobs", "jobs", "job",
                       "view all jobs", "sign in", "login", "register", "home"}


def parse_generic_board_page(html_text, base_url, source_name, default_location="Kenya"):
    """Plain-public-page listings (CareerJet KE / Indeed KE / Jobooro):
    job-ish anchor hrefs with the posting title as link text."""
    jobs, seen = [], set()
    for href, txt in _anchors(html_text):
        low_h, low_t = href.lower(), txt.lower()
        if low_t in _GENERIC_BOARD_SKIP or len(txt) < 8:
            continue
        if any(x in low_h for x in ("post-a-job", "post-job", "login", "signin",
                                    "signup", "register", "upload")):
            continue
        if not re.search(r"job|vacanc|opening|jk=|jobid|job_id",
                         low_h + "?" + urllib.parse.urlparse(href).query.lower()):
            continue
        if re.search(r"/jobs/?$", urllib.parse.urlparse(href).path.lower()):
            continue
        url = urllib.parse.urljoin(base_url, href)
        if url in seen:
            continue
        seen.add(url)
        title, company = txt[:140], source_name
        if " at " in txt:
            t2, c2 = txt.rsplit(" at ", 1)
            if len(t2.strip()) >= 4 and 0 < len(c2.strip()) <= 60:
                title, company = t2.strip()[:140], c2.strip()
        if re.search(r"\bremote\b|worldwide|global|anywhere", txt, re.I):
            location = "Worldwide"
        else:
            location = default_location
            for town in _KENYA_TOWNS:
                if re.search(r"\b" + re.escape(town) + r"\b", low_t):
                    location = town.title()
                    break
        jobs.append({"title": title, "company": company, "description": "",
                     "requirements": "", "location": location, "arrangement": "",
                     "salary": "", "url": url, "apply_email": "", "apply_url": "",
                     "source": source_name, "published_at": ""})
        if len(jobs) >= 60:
            break
    return jobs


def fetch_jobooro():
    return parse_generic_board_page(
        _fetch_html_browser("https://www.jobooro.com/", timeout=20),
        "https://www.jobooro.com/", "Jobooro")


def fetch_careerjet():
    _terms = _rotate_persistent(hunt_terms(current_profile()), "careerjet", 1)
    if not _terms:
        return []
    term = _terms[0]
    u = ("https://www.careerjet.co.ke/jobs?q="
         + urllib.parse.quote(term.replace("-", " ")) + "&l=Kenya")
    return parse_generic_board_page(_fetch_html_browser(u, timeout=20),
                                    "https://www.careerjet.co.ke/", "CareerJet KE")


def fetch_indeedke():
    # Retired by default (sources migration v9): ke.indeed.com no longer
    # resolves at all (authoritative DNS returns SOA only, no A/CNAME)
    # and www.indeed.com bot-blocks urllib clients (403 / JS challenge),
    # so this fetcher stays registered only for a manual re-add if the
    # regional host ever returns. Failures are transient-classified.
    _terms = _rotate_persistent(hunt_terms(current_profile()), "indeedke", 1)
    if not _terms:
        return []
    term = _terms[0]
    u = ("https://ke.indeed.com/jobs?q="
         + urllib.parse.quote(term.replace("-", " ")) + "&l=Kenya")
    return parse_generic_board_page(_fetch_html_browser(u, timeout=20),
                                    "https://ke.indeed.com/", "Indeed KE")


def parse_pigiame_jobs(html_text, base_url="https://www.pigiame.co.ke/"):
    """PigiaMe listings: /listings/<slug>-<id> anchors whose link text is
    the posting title (the generic page parser misses these because the
    href carries no 'job' keyword)."""
    jobs, seen = [], set()
    for href, txt in _anchors(html_text):
        url = urllib.parse.urljoin(base_url, href)
        if not re.search(r"/listings/[a-z0-9-]+-\d+/?$",
                         urllib.parse.urlparse(url).path):
            continue
        title = txt.strip(" .-")[:140]
        if len(title) < 8 or url in seen:
            continue
        seen.add(url)
        jobs.append({"title": title, "company": "PigiaMe", "description": "",
                     "requirements": "", "location": "Kenya", "arrangement": "",
                     "salary": "", "url": url, "apply_email": "", "apply_url": "",
                     "source": "PigiaMe", "published_at": ""})
        if len(jobs) >= 60:
            break
    return jobs


def fetch_pigiame():
    return parse_pigiame_jobs(_fetch_html_browser("https://www.pigiame.co.ke/jobs",
                                                  timeout=20))


def fetch_jobinkenya():
    """JobInKenya (WordPress): per-location RSS feeds carry clean titles,
    links and dates for the newest postings — the main /feed/ is blog
    posts, so fetch the top location feeds instead."""
    seen, last_err = {}, None
    for town in ("nairobi", "mombasa", "kisumu"):
        try:
            feed = _fetch_html_browser(
                f"https://jobinkenya.co.ke/jobs/location/{town}/feed/", timeout=20)
            for j in parse_feed_jobs(feed, "JobInKenya", default_location="Kenya"):
                if j.get("url"):
                    seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


def fetch_atomcareer():
    """AtomCareer homepage cards link to /jobs/<category>/<slug>; the
    generic parser also returns category/company nav anchors, so keep
    only true posting links and strip the trailing external-link arrow."""
    jobs = parse_generic_board_page(
        _fetch_html_browser("https://www.atomcareer.co.ke/", timeout=20),
        "https://www.atomcareer.co.ke/", "AtomCareer")
    out, seen = [], set()
    for j in jobs:
        if not re.search(r"/jobs/[^/]+/[^/]+",
                         urllib.parse.urlparse(j.get("url") or "").path):
            continue
        t = (j.get("title") or "").strip(" \u2197").strip()[:140]
        if len(t) < 8 or j["url"] in seen:
            continue
        seen.add(j["url"])
        out.append({**j, "title": t})
    return out


def fetch_joballer():
    """Joballer groups the newest Kenyan postings by employer under
    /<employer>-vacancies/<slug>; keep only posting links (the bare
    employer index pages are nav) and de-duplicate repeated cards."""
    jobs = parse_generic_board_page(
        _fetch_html_browser("https://joballer.com/jobs", timeout=25),
        "https://joballer.com/", "Joballer")
    out, seen_titles = [], set()
    for j in jobs:
        if not re.search(r"/[a-z0-9-]+-vacancies/[^/]+$",
                         urllib.parse.urlparse(j.get("url") or "").path):
            continue
        t = (j.get("title") or "").strip()[:140]
        if len(t) < 8 or t.casefold() in seen_titles:
            continue
        seen_titles.add(t.casefold())
        out.append({**j, "title": t})
    return out


def fetch_internshipske():
    """Internships.co.ke homepage cards: /job/<slug>-at-<employer>/
    anchors with clean titles (the /job-type/ and /job-location-type/
    taxonomy links are nav). Employer recovered from the slug."""
    jobs = parse_generic_board_page(
        _fetch_html_browser("https://internships.co.ke/", timeout=20),
        "https://internships.co.ke/", "Internships Kenya")
    out, seen = [], set()
    for j in jobs:
        path = urllib.parse.urlparse(j.get("url") or "").path
        if not re.search(r"/job/[^/]+/?$", path):
            continue
        if j["url"] in seen:
            continue
        seen.add(j["url"])
        slug = path.strip("/").rsplit("/", 1)[-1]
        company = j.get("company") or ""
        if "-at-" in slug:
            _c = slug.rsplit("-at-", 1)[1].replace("-", " ").strip()
            if _c:
                company = _c.title()
        out.append({**j, "company": company or "Internships Kenya"})
    return out


def parse_campusbiz_jobs(html_text, base_url="https://campusbiz.co.ke/"):
    """CampusBiz vacancy cards: /careers/vacancy/<id>-<slug>/ anchors
    whose text is '<type> <title> at <company> <company blurb...>'."""
    _types = ("Industrial Attachment", "Graduate Trainee", "Trainee Program",
              "Entry-Level Job", "Entry Level Job", "Internship", "Attachment",
              "Fellowship", "Apprenticeship", "Studentship", "Volunteer")
    jobs, seen = [], set()
    for href, txt in _anchors(html_text):
        url = urllib.parse.urljoin(base_url, href)
        if not re.search(r"/careers/vacancy/\d+[^/]*/?$",
                         urllib.parse.urlparse(url).path):
            continue
        t = re.sub(r"\s+", " ", txt or "").strip()
        for _pre in _types:
            if t.lower().startswith(_pre.lower() + " "):
                t = t[len(_pre):].strip()
                break
        if " at " in t:
            t = t.split(" at ", 1)[0].strip()
        t = t.strip(" .-")[:140]
        if len(t) < 8 or url in seen:
            continue
        seen.add(url)
        jobs.append({"title": t, "company": "CampusBiz", "description": "",
                     "requirements": "", "location": "Kenya", "arrangement": "",
                     "salary": "", "url": url, "apply_email": "", "apply_url": "",
                     "source": "CampusBiz", "published_at": ""})
        if len(jobs) >= 60:
            break
    return jobs


def fetch_campusbiz():
    """CampusBiz entry-level categories (internships / graduate
    trainee / attachments) — merged, one bad category never kills it."""
    seen, last_err = {}, None
    for _cat in ("internships", "graduate-trainee", "attachment-opportunities"):
        try:
            page = _fetch_html_browser(
                f"https://campusbiz.co.ke/careers/jobs-in-kenya/{_cat}/", timeout=25)
            for j in parse_campusbiz_jobs(page):
                seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())


def parse_cazini_jobs(html_text, base_url="https://jobs.cazini.co.ke/"):
    """Cazini internship cards: /jobs/<slug> anchors whose text is
    '<initial> <title> at <company> · <location> · internship Posted ...'.
    The avatar initial, company/location segments and relative posted
    age are unwound here; nav slugs (/jobs/latest etc.) are skipped."""
    _skip = {"latest", "internships", "graduate-trainee", "attachments",
             "attachment", "entry-level", "fellowships", "jobs"}
    jobs, seen = [], set()
    _today = datetime.date.today()
    for href, txt in _anchors(html_text):
        url = urllib.parse.urljoin(base_url, href)
        _m = re.search(r"/jobs/([^/]+)$", urllib.parse.urlparse(url).path)
        if not _m:
            continue
        slug = _m.group(1).lower()
        if slug in _skip or "-" not in slug:
            continue
        raw = re.sub(r"\s+", " ", txt or "").strip()
        _parts = raw.split(" ", 1)
        if len(_parts) == 2 and len(_parts[0]) == 1 and _parts[0].isupper():
            raw = _parts[1]  # avatar initial glued to the card text
        title, _, rest = raw.partition(" at ")
        title = title.strip(" .-")[:140]
        if len(title) < 8 or url in seen:
            continue
        segs = [s.strip() for s in rest.split("\u00b7") if s.strip()]
        company = segs[0][:80] if segs else ""
        location = "Kenya"
        for _seg in segs[1:]:
            _low = _seg.lower()
            if _low.startswith(("internship", "posted", "full", "part", "graduate")):
                continue
            for _town in _KENYA_TOWNS:
                if _town in _low:
                    location = _town.title()
                    break
            break
        pub = ""
        _pm = re.search(r"Posted\s+(\d+)\s+(minute|hour|day|week)s?\s+ago", raw, re.I)
        if _pm:
            _n, _u = int(_pm.group(1)), _pm.group(2).lower()
            _days = (_n if _u == "day" else _n // 24 if _u == "hour"
                     else _n * 7 if _u == "week" else 0)
            pub = (_today - datetime.timedelta(days=_days)).isoformat()
        elif re.search(r"posted\s+yesterday", raw, re.I):
            pub = (_today - datetime.timedelta(days=1)).isoformat()
        elif re.search(r"posted\s+today", raw, re.I):
            pub = _today.isoformat()
        seen.add(url)
        jobs.append({"title": title, "company": company or "Cazini",
                     "description": "", "requirements": "", "location": location,
                     "arrangement": "", "salary": "", "url": url,
                     "apply_email": "", "apply_url": "",
                     "source": "Cazini Internships", "published_at": pub})
        if len(jobs) >= 60:
            break
    return jobs


def fetch_cazini_internships():
    return parse_cazini_jobs(
        _fetch_html_browser("https://jobs.cazini.co.ke/jobs/internships", timeout=25))


# --- Email-rich agency boards (apply-by-email on the listing itself) ---
def parse_employd_jobs(html_text, base_url="https://employd.co.ke/job-openings"):
    """Employd Staffing job-openings page: every role is an <h3> heading
    followed by its full advert text and an apply email (jobs@/hro@) on
    the same page — no per-job URLs, so jobs carry ?job=<slug> links
    (distinct dedupe keys; the server serves the same page)."""
    jobs, seen = [], set()
    for seg in re.split(r"<h3[^>]*>", html_text or "", flags=re.S | re.I)[1:]:
        m = re.match(r"(.*?)</h3>", seg, re.S | re.I)
        if not m:
            continue
        title = re.sub(r"\s+", " ", strip_html(m.group(1))).strip(" .-")[:140]
        if len(title) < 8:
            continue
        body = seg[m.end():]
        text = re.sub(r"\s+", " ", strip_html(body)).strip()
        if len(text) < 40:
            continue  # nav/footer stub, not an advert
        emails = []
        for e in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
            if e.lower() not in [x.lower() for x in emails] and "example" not in e.lower():
                emails.append(e)
        for e in re.findall(r"mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+)", body):
            if e.lower() not in [x.lower() for x in emails] and "example" not in e.lower():
                emails.append(e)
        email = next((e for e in emails if e.lower().startswith("jobs@")),
                     emails[0] if emails else "")
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "job"
        url = base_url + "?job=" + slug
        if url in seen:
            continue
        seen.add(url)
        location = "Kenya"
        for town in _KENYA_TOWNS:
            if town in text.lower():
                location = town.title()
                break
        jobs.append({"title": title, "company": "Employd Staffing Solutions",
                     "description": text[:12000], "requirements": "",
                     "location": location, "arrangement": "", "salary": "",
                     "url": url, "apply_email": email, "apply_url": "",
                     "source": "Employd", "published_at": ""})
        if len(jobs) >= 60:
            break
    return jobs


def fetch_employd():
    return parse_employd_jobs(
        _fetch_html_browser("https://employd.co.ke/job-openings", timeout=20))


def fetch_sslrecruitment():
    """SSL Recruitment (Nairobi agency): /jobs/<slug>/ adverts whose
    detail pages all carry the apply-by-email address (info@) —
    detail enrichment attaches it during the scan."""
    jobs = parse_generic_board_page(
        _fetch_html_browser("https://sslrecruitment.com/jobs/", timeout=20),
        "https://sslrecruitment.com/", "SSL Recruitment")
    out, seen = [], set()
    for j in jobs:
        if not re.search(r"/jobs/[^/]+/?$",
                         urllib.parse.urlparse(j.get("url") or "").path):
            continue
        if j["url"] in seen:
            continue
        seen.add(j["url"])
        out.append(j)
    return out


def fetch_earlyhr():
    """Early HR Consultants (Nairobi agency): /jobs/<slug> adverts;
    most detail pages carry an apply-by-email address (hr@earlyhr...),
    attached by detail enrichment during the scan."""
    jobs = parse_generic_board_page(
        _fetch_html_browser("https://earlyhrconsultants.com/", timeout=20),
        "https://earlyhrconsultants.com/", "Early HR Consultants")
    out, seen = [], set()
    for j in jobs:
        if not urllib.parse.urlparse(j.get("url") or "").path.startswith("/jobs/"):
            continue
        if j["url"] in seen:
            continue
        seen.add(j["url"])
        out.append(j)
    return out


def find_apply_url(html_text, base_url=""):
    """Actual application URL from a detail page: an href signalling
    application wins, else an 'Apply now'-style link text. '' when none."""
    best = ""
    for href, txt in _anchors(html_text):
        hl, tl = href.lower(), txt.strip().lower()
        url = urllib.parse.urljoin(base_url, href) if base_url else href
        if not url.startswith("http"):
            continue
        if "apply" in hl or "application" in hl:
            return url
        if not best and ("apply now" in tl or tl in
                         ("apply", "apply here", "apply online", "submit application")):
            best = url
    return best


# --- AI-discovered / curated extra sources (v1.1.30) ------------------------
# The seeded FETCHERS above always stay the baseline. On top of them the
# user can add validated discoveries: career/board pages join the existing
# watchlist (settings career_pages, harvested by fetch_career_pages incl.
# ATS JSON APIs), RSS feeds become custom_sources fetched generically.
_SEEDED_HOSTS = {
    "remotive.com", "remoteok.com", "arbeitnow.com", "myjobmag.co.ke",
    "brightermonday.co.ke", "jobwebkenya.com", "careerpointkenya.co.ke",
    "jobsinkenya.co.ke", "corporatestaffing.co.ke", "ajiraplex.com",
    "fuzu.com", "linkedin.com", "reliefweb.int", "jobicy.com",
    "himalayas.app", "weworkremotely.com", "vacancy.co.ke", "work.ke",
    "jobooro.com", "careerjet.co.ke", "careerjet.com", "indeed.com",
    "ke.indeed.com", "pigiame.co.ke", "jobinkenya.co.ke",
    "atomcareer.co.ke", "joballer.com",
    "internships.co.ke", "campusbiz.co.ke", "cazini.co.ke",
    "employd.co.ke", "sslrecruitment.com", "earlyhrconsultants.com",
}

EXTRA_SOURCE_CATALOG = [
    {"name": "Wellfound", "url": "https://wellfound.com/jobs", "kind": "job_board",
     "countries": [], "keywords": ["startup", "developer", "software", "remote", "engineer", "product"]},
    {"name": "Arc.dev", "url": "https://arc.dev/jobs", "kind": "job_board",
     "countries": [], "keywords": ["developer", "software", "remote", "engineer"]},
    {"name": "Work at a Startup (YC)", "url": "https://www.workatastartup.com/jobs", "kind": "job_board",
     "countries": [], "keywords": ["startup", "developer", "engineer", "software"]},
    {"name": "Dice", "url": "https://www.dice.com/jobs", "kind": "job_board",
     "countries": ["united states"], "keywords": ["developer", "engineer", "data", "devops", "software"]},
    {"name": "Jobberman Nigeria", "url": "https://www.jobberman.com/jobs", "kind": "job_board",
     "countries": ["nigeria"], "keywords": ["nigeria", "lagos", "abuja"]},
    {"name": "NG Careers", "url": "https://www.ngcareers.com/jobs", "kind": "job_board",
     "countries": ["nigeria"], "keywords": ["nigeria"]},
    {"name": "Hot Nigerian Jobs", "url": "https://www.hotnigerianjobs.com", "kind": "job_board",
     "countries": ["nigeria"], "keywords": ["nigeria"]},
    {"name": "Zoom Tanzania Jobs", "url": "https://www.zoomtanzania.co.tz/jobs", "kind": "job_board",
     "countries": ["tanzania"], "keywords": ["tanzania", "dar es salaam"]},
    {"name": "Tanzania Jobs", "url": "https://www.tanzaniajobs.com/jobs", "kind": "job_board",
     "countries": ["tanzania"], "keywords": ["tanzania"]},
    {"name": "JobWeb Uganda", "url": "https://www.jobwebuganda.com/jobs", "kind": "job_board",
     "countries": ["uganda"], "keywords": ["uganda", "kampala"]},
    {"name": "Careers24 South Africa", "url": "https://www.careers24.com/jobs", "kind": "job_board",
     "countries": ["south africa"], "keywords": ["south africa", "cape town", "johannesburg"]},
    {"name": "PNet South Africa", "url": "https://www.pnet.co.za/jobs", "kind": "job_board",
     "countries": ["south africa"], "keywords": ["south africa"]},
    {"name": "BizCommunity Jobs", "url": "https://www.bizcommunity.com/Jobs", "kind": "job_board",
     "countries": ["south africa"], "keywords": ["south africa", "marketing", "media"]},
    {"name": "Ghana Jobs (Jobberman Ghana)", "url": "https://www.jobberman.com.gh/jobs", "kind": "job_board",
     "countries": ["ghana"], "keywords": ["ghana", "accra"]},
]

def _norm_url(u):
    return str(u or "").strip().rstrip("/")

def _existing_source_urls(settings):
    urls = set()
    for u in re.split(r"[\s,;]+", (settings or {}).get("career_pages", "") or ""):
        if u.strip().lower().startswith("http"):
            urls.add(_norm_url(u.strip()))
    try:
        for e in json.loads((settings or {}).get("custom_sources") or "[]"):
            if isinstance(e, dict) and e.get("url"):
                urls.add(_norm_url(e["url"]))
    except Exception:
        pass
    return urls

def builtin_source_suggestions(profile, existing_urls=(), limit=12):
    """Curated candidates ranked for this profile (home country + target /
    skill keyword overlap). Deterministic fallback when no AI is configured;
    every candidate still passes live validation before it can be added."""
    profile = profile or {}
    _corpus = " ".join(str(profile.get(k) or "") for k in
                       ("target_titles", "skills", "industries", "location",
                        "home_country", "restrict_country", "locations_pref")).lower()
    _home = ((profile.get("home_country") or profile.get("restrict_country") or "").strip().lower())
    _have = {_norm_url(u) for u in (existing_urls or ())}
    scored = []
    for idx, e in enumerate(EXTRA_SOURCE_CATALOG):
        if _norm_url(e["url"]) in _have:
            continue
        _host = (urllib.parse.urlparse(e["url"]).hostname or "").lower()
        if _host in _SEEDED_HOSTS:
            continue
        _score = 0
        if _home and e["countries"] and any(c in _corpus for c in e["countries"]):
            _score += 10
        elif not e["countries"]:
            _score += 2  # global/remote board: always plausible, lower priority
        _score += sum(1 for k in e["keywords"] if k in _corpus)
        scored.append((-_score, idx, e))
    scored.sort(key=lambda t: (t[0], t[1]))
    out = []
    for _neg, _i, e in scored[:limit]:
        _why = (f"Curated for {_home or 'your'} roles" if e["countries"] else "Global/remote board matching your profile")
        out.append({"name": e["name"], "url": e["url"], "kind": e["kind"], "reason": _why})
    return out

def _fetch_capped(url, timeout=12, cap=300000):
    req = urllib.request.Request(url, headers=_HTML_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(cap).decode("utf-8", "ignore")

def validate_source_candidate(cand, existing_urls=()):
    """Live-check one candidate source. Returns the candidate enriched with
    valid/detail/count/sample_titles. Never raises."""
    cand = cand or {}
    name = str(cand.get("name") or "").strip()[:80]
    url = str(cand.get("url") or "").strip()
    kind = str(cand.get("kind") or "career_page").strip().lower()
    if kind not in ("rss_feed", "career_page", "job_board"):
        kind = "career_page"
    base = {"name": name, "url": url, "kind": kind,
            "reason": str(cand.get("reason") or "")[:220],
            "valid": False, "detail": "", "count": 0, "sample_titles": []}
    try:
        p = urllib.parse.urlparse(url)
        host = (p.hostname or "").lower()
        if p.scheme not in ("http", "https") or not host:
            base["detail"] = "not a valid http(s) URL"; return base
        if not name:
            base["name"] = name = host
        if _norm_url(url) in {_norm_url(u) for u in (existing_urls or ())}:
            base["detail"] = "already in your sources/watchlist"; return base
        if host in _SEEDED_HOSTS or any(host.endswith("." + h) for h in _SEEDED_HOSTS):
            base["detail"] = "already a seeded JobPilot source"; return base
        text = _fetch_capped(url)
    except Exception as e:
        base["detail"] = f"unreachable ({type(e).__name__}: {e})"[:160]; return base
    try:
        if kind == "rss_feed":
            jobs = parse_feed_jobs(text, name or host, default_location="")
            base["count"] = len(jobs)
            base["sample_titles"] = [j["title"] for j in jobs[:5] if j.get("title")]
            if jobs:
                base["valid"] = True; base["detail"] = f"{len(jobs)} listings in feed"
            else:
                base["detail"] = "reachable, but no RSS/Atom items found — not a working feed"
        else:
            jobs = parse_career_page(text, url)
            low = text.lower()
            signals = sum(1 for w in ("vacancies", "careers", "jobs", "apply now", "hiring", "openings") if w in low)
            base["count"] = len(jobs)
            base["sample_titles"] = [j["title"] for j in jobs[:5] if j.get("title")]
            if jobs:
                base["valid"] = True; base["detail"] = f"{len(jobs)} job listings detected on the page"
            elif signals >= 3:
                base["valid"] = True; base["detail"] = "live jobs page (listings render dynamically; the scan fetcher will harvest them)"
            else:
                base["detail"] = "reachable, but no job listings detected on the page"
    except Exception as e:
        base["detail"] = f"could not parse source ({type(e).__name__})"[:160]
    return base

def validate_source_candidates(cands, existing_urls=()):
    """Validate candidates concurrently (bounded), order preserved."""
    cands = list(cands or [])[:20]
    if not cands: return []
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(lambda c: validate_source_candidate(c, existing_urls), cands))

def _custom_sources_list():
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None: return []
        parsed = json.loads(_db.get_settings().get("custom_sources") or "[]")
        return [e for e in parsed if isinstance(e, dict) and e.get("id") and e.get("url")] \
            if isinstance(parsed, list) else []
    except Exception:
        return []

def _custom_fetcher(name):
    want = str(name or "").strip().lower()
    for e in _custom_sources_list():
        if str(e.get("id") or "").lower() == want:
            _u = str(e["url"]); _l = str(e.get("name") or want)
            _kind = str(e.get("kind") or "rss_feed").strip().lower()
            def _fetch(u=_u, l=_l, kind=_kind):
                html_text = _fetch_html_browser(u, timeout=25)
                if kind == "rss_feed":
                    return parse_feed_jobs(html_text, l, default_location="")
                jobs = parse_generic_board_page(html_text, u, l)
                if len(jobs) < 3:
                    seen = {j.get("url") for j in jobs}
                    for j in parse_career_page(html_text, u):
                        if j.get("url") not in seen:
                            jobs.append(j); seen.add(j.get("url"))
                return jobs
            return _fetch
    return None


def _today_iso():
    try:
        from . import db as _db
        return _db.now_iso()[:10]
    except Exception:
        return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def auto_discover_due(settings, today=None):
    """Daily auto-discovery gate: enabled (default on) and not yet run
    today. The date lives in hunt_state, which travels in the cloud
    bundle, so synced executors share one discovery run per day."""
    try:
        _on = str((settings or {}).get("auto_discover_sources") or "true").strip().lower()
        if _on in ("false", "0", "no", "off"):
            return False
        return (_hunt_state_get("auto_discover_date", "") or "") != (today or _today_iso())
    except Exception:
        return False


def _record_auto_discover(day, result):
    try:
        hist = _hunt_state_get("auto_discover_history", []) or []
        if not isinstance(hist, list):
            hist = []
        hist.append({"date": day, "checked": int(result.get("checked") or 0),
                     "eligible": int(result.get("eligible") or 0),
                     "added": [{"name": a.get("name"), "url": a.get("url"), "kind": a.get("kind")}
                               for a in (result.get("added") or [])],
                     "model": result.get("model") or ""})
        _hunt_state_set("auto_discover_history", hist[-30:])
    except Exception:
        pass


def auto_discover_sources(settings, profile, max_add=2, dry_run=False, candidates=None):
    """Autonomous daily source discovery: AI (matching model) + curated
    catalogue candidates are live-validated and only validated sources
    with real job listings (count>=3) are auto-added, capped per day.
    Mirrors the manual add-custom rules (job_board/career_page join the
    career watchlist, RSS feeds become custom_sources) and writes the
    GLOBAL settings, so additions reflect on every profile and in the
    cloud bundle. dry_run writes nothing (no settings, no hunt state)."""
    settings = settings or {}
    profile = profile or {}
    _today = _today_iso()
    if not dry_run:
        try:
            _hunt_state_set("auto_discover_date", _today)
        except Exception:
            pass
    _existing_urls = _existing_source_urls(settings)
    _existing_hosts = {(urllib.parse.urlparse(u).hostname or "").lower() for u in _existing_urls}
    _model = ""
    if candidates is None:
        candidates = []
        try:
            from . import llm as _llm
            _ai, _model = _llm.suggest_sources(
                settings, profile, list(FETCHERS.keys()) + sorted(_existing_urls))
            candidates = list(_ai or [])
        except Exception:
            candidates = []
        _seen = {str(c.get("url") or "").rstrip("/").lower() for c in candidates if isinstance(c, dict)}
        candidates += builtin_source_suggestions(profile, set(_existing_urls) | _seen, limit=8)
    _cands = []
    for _c in candidates:
        if not isinstance(_c, dict):
            continue
        _h = (urllib.parse.urlparse(str(_c.get("url") or "")).hostname or "").lower()
        if _h and _h in _existing_hosts:
            continue
        _cands.append(_c)
    _validated = validate_source_candidates(_cands[:20], _existing_urls)
    _eligible = [c for c in _validated
                 if c.get("valid") and int(c.get("count") or 0) >= 3][:max_add]
    _plan = []
    for _c in _eligible:
        if _c.get("kind") in ("career_page", "job_board"):
            _plan.append({"name": _c.get("name") or _c["url"], "url": _c["url"], "kind": "career_page"})
        else:
            import hashlib as _hl
            _sid = "custom-rss-" + _hl.md5(str(_c["url"]).encode()).hexdigest()[:6]
            _plan.append({"name": _c.get("name") or _sid, "url": _c["url"], "kind": "rss_feed", "id": _sid})
    _result = {"added": [], "would_add": _plan, "checked": len(_validated),
               "eligible": len(_eligible), "model": _model}
    if dry_run:
        return _result
    if not _plan:
        _record_auto_discover(_today, _result)
        return _result
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None:
            _record_auto_discover(_today, _result)
            return _result
        _cur = _db.get_settings()
        _pages = [u.strip() for u in re.split(r"[\s,;]+", _cur.get("career_pages") or "") if u.strip()]
        _page_keys = {u.rstrip("/").lower() for u in _pages}
        try: _custom = json.loads(_cur.get("custom_sources") or "[]")
        except Exception: _custom = []
        if not isinstance(_custom, list): _custom = []
        _src_ids = [s.strip() for s in (_cur.get("sources") or "").split(",") if s.strip()]
        _added = []
        for _p in _plan:
            if _p["kind"] == "career_page":
                if _p["url"].rstrip("/").lower() in _page_keys:
                    continue
                _pages.append(_p["url"]); _page_keys.add(_p["url"].rstrip("/").lower())
                _added.append(_p)
                if "careers" not in [s.lower() for s in _src_ids]:
                    _src_ids.append("careers")
            else:
                if any(isinstance(e, dict) and e.get("url") == _p["url"] for e in _custom):
                    continue
                _custom.append(_p); _added.append(_p)
                if _p["id"] not in _src_ids:
                    _src_ids.append(_p["id"])
        if _added:
            _db.set_settings({"career_pages": "\n".join(_pages),
                              "custom_sources": json.dumps(_custom),
                              "sources": ",".join(_src_ids)})
            _db.log_activity("agent", f"Auto-discovered {len(_added)} new job source(s)",
                             ", ".join(f"{a.get('name')} ({a.get('url')})" for a in _added)[:300])
        _result["added"] = _added
    except Exception:
        pass
    _record_auto_discover(_today, _result)
    return _result


# --- Daily source maintenance: heal or retire broken sources -------------
# Sources (seeded boards, AI-added feeds, career watchlist pages) break
# silently: a domain dies, a board bot-blocks us, a redesign zeroes the
# parser. Scans already back a failing source off (agent._source_due),
# but nothing ever *fixed* one — the daily pass below probes the
# suspects, heals the ones that recovered, and disables/removes the
# confirmed-dead ones (reversible: built-in fetchers stay registered,
# custom entries stay listed, watchlist URLs can be re-added). Every
# action lands in source_maintenance_history -> the daily report.

def _iso_age_hours(iso):
    try:
        t = datetime.datetime.fromisoformat(str(iso or "").replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=datetime.timezone.utc)
        return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() / 3600.0
    except Exception:
        return 0.0


def _permanent_error_text(text):
    """Error wording that means 'this endpoint is gone', not 'try again
    later' (dead DNS name, HTTP 404/410, TLS certificate failure)."""
    t = str(text or "").lower()
    return ("getaddrinfo" in t or "name or service not known" in t
            or "nodename nor servname" in t
            or "temporary failure in name resolution" in t
            or "name resolution" in t and "failed" in t
            or "http error 404" in t or "http error 410" in t
            or "status code 404" in t or "status code 410" in t
            or "certificate verify failed" in t)


def maintain_due(settings, today=None):
    """Daily maintenance gate: same on/off toggle as auto-discovery
    (Settings -> Automation -> 'Daily source discovery & repair'), its
    own date in hunt_state so the two passes gate independently."""
    try:
        _on = str((settings or {}).get("auto_discover_sources") or "true").strip().lower()
        if _on in ("false", "0", "no", "off"):
            return False
        return (_hunt_state_get("source_maintenance_date", "") or "") != (today or _today_iso())
    except Exception:
        return False


def _record_maintain(day, result):
    try:
        hist = _hunt_state_get("source_maintenance_history", []) or []
        if not isinstance(hist, list):
            hist = []
        hist.append({"date": day, "probed": int(result.get("probed") or 0),
                     "probed_pages": int(result.get("probed_pages") or 0),
                     "healed": list(result.get("healed") or []),
                     "disabled": [{"name": d.get("name"), "url": d.get("url"),
                                   "reason": d.get("reason")}
                                  for d in (result.get("disabled") or [])],
                     "watching": list(result.get("watching") or [])})
        _hunt_state_set("source_maintenance_history", hist[-30:])
    except Exception:
        pass


def _default_source_probe(name):
    try:
        fn = FETCHERS.get(str(name).strip().lower()) or _custom_fetcher(name)
        if not fn:
            return (False, 0, "unknown source")
        jobs = fn() or []
        return (len(jobs) > 0, len(jobs), "")
    except Exception as e:
        return (False, 0, f"{type(e).__name__}: {e}"[:200])


def _default_page_probe(url):
    try:
        jobs = parse_career_page(_fetch_capped(url, timeout=15), url)
        return (len(jobs) > 0, len(jobs), "")
    except Exception as e:
        return (False, 0, f"{type(e).__name__}: {e}"[:200])


def _probe_call(probe, key, default):
    try:
        if isinstance(probe, dict):
            r = probe.get(key)
        elif callable(probe):
            r = probe(key)
        else:
            r = None
    except Exception as e:
        return (False, 0, f"{type(e).__name__}: {e}"[:200])
    if r is None:
        return default(key)
    try:
        return (bool(r[0]), int(r[1] or 0), str(r[2] if len(r) > 2 else ""))
    except Exception:
        return (False, 0, "bad probe result")


def maintain_sources(settings, dry_run=False, probe=None, page_probe=None, max_probes=8):
    """Daily repair pass over current sources. Suspects come from scan
    health (consecutive failures / zero-yield streaks, incl. individual
    career-watchlist pages); each suspect is probed live once. A probe
    that yields listings heals the source (streaks reset). A probe that
    still fails disables the source only when the failure looks
    permanent (dead DNS, HTTP 404/410, TLS) or the streak is long
    (errors >=12h old, zero-yield >=48h) — transient blips stay enabled
    under the scan backoff and are reported as 'watching'. Never
    disables the last enabled source or the 'careers' aggregate.
    dry_run writes nothing (no settings, no hunt state)."""
    settings = settings or {}
    _today = _today_iso()
    if not dry_run:
        try:
            _hunt_state_set("source_maintenance_date", _today)
        except Exception:
            pass
    _result = {"probed": 0, "healed": [], "disabled": [], "watching": [],
               "probed_pages": 0, "pages_removed": [], "unprobed": 0}
    _health = _hunt_state_get("health", {}) or {}
    if not isinstance(_health, dict):
        _health = {}
    _by_lower = {str(k).lower(): v for k, v in _health.items() if isinstance(v, dict)}
    _src_ids = [s.strip() for s in (settings.get("sources") or "").split(",") if s.strip()]
    _suspects = []
    for _sid in _src_ids:
        _key = _sid.strip().lower()
        if _key == "careers":
            continue
        _h = _by_lower.get(_key) or {}
        _fails = int(_h.get("failures") or 0)
        _zero = int(_h.get("zero_runs") or 0)
        if _fails >= 2 or _zero >= 4:
            _suspects.append((-( _fails + _zero), _key, _h))
    _suspects.sort(key=lambda t: t[0])
    _probes = _suspects[:max_probes]
    _result["unprobed"] = len(_suspects) - len(_probes)
    _probe_fn = probe if probe is not None else _default_source_probe
    if _probes:
        with ThreadPoolExecutor(max_workers=3) as _ex:
            _outs = list(_ex.map(lambda t: _probe_call(_probe_fn, t[1], _default_source_probe),
                                 _probes))
    else:
        _outs = []
    _disable_ids = []
    for (_neg, _key, _h), (_ok, _count, _err) in zip(_probes, _outs):
        _result["probed"] += 1
        if _ok and _count > 0:
            _result["healed"].append(_key)
            if not dry_run:
                try:
                    record_source_health(_key, fetched=_count)
                except Exception:
                    pass
            continue
        _fails = int(_h.get("failures") or 0)
        _zero = int(_h.get("zero_runs") or 0)
        _why_err = _err or str(_h.get("last_error") or "")
        _perm = _permanent_error_text(_why_err) or _permanent_error_text(_h.get("last_error"))
        _fail_old = _iso_age_hours(_h.get("fail_since")) >= 12.0
        _zero_old = _iso_age_hours(_h.get("zero_since")) >= 48.0
        if _perm or _fails >= 8 or _fail_old or (_zero >= 12 and _zero_old):
            _disable_ids.append(_key)
            _result["disabled"].append({
                "name": _key, "url": "",
                "reason": (_why_err or "still failing")[:160]})
        else:
            _result["watching"].append(_key)
    # Individual career-watchlist pages (their own streak counters).
    _page_health = _hunt_state_get("career_page_health", {}) or {}
    if not isinstance(_page_health, dict):
        _page_health = {}
    _pages_now = [u.strip() for u in re.split(r"[\s,;]+", settings.get("career_pages") or "") if u.strip()]
    _page_suspects = []
    for _u in _pages_now:
        _h = _page_health.get(_u) or {}
        if not isinstance(_h, dict):
            continue
        _fails = int(_h.get("failures") or 0)
        _zero = int(_h.get("zero_runs") or 0)
        if _fails >= 3 or _zero >= 10:
            _page_suspects.append((-( _fails + _zero), _u, _h))
    _page_suspects.sort(key=lambda t: t[0])
    _page_probes = _page_suspects[:6]
    _ppage_fn = page_probe if page_probe is not None else _default_page_probe
    if _page_probes:
        with ThreadPoolExecutor(max_workers=3) as _ex:
            _pouts = list(_ex.map(lambda t: _probe_call(_ppage_fn, t[1], _default_page_probe),
                                  _page_probes))
    else:
        _pouts = []
    _remove_pages = []
    _ph_changed = False
    for (_neg, _u, _h), (_ok, _count, _err) in zip(_page_probes, _pouts):
        _result["probed_pages"] += 1
        if _ok and _count > 0:
            if not dry_run:
                _page_health[_u] = {**_h, "failures": 0, "fail_since": "",
                                    "zero_runs": 0, "zero_since": "", "last_error": ""}
                _ph_changed = True
            continue
        _fails = int(_h.get("failures") or 0)
        _zero = int(_h.get("zero_runs") or 0)
        _why_err = _err or str(_h.get("last_error") or "")
        _perm = _permanent_error_text(_why_err) or _permanent_error_text(_h.get("last_error"))
        _fail_old = _iso_age_hours(_h.get("fail_since")) >= 24.0
        _zero_old = _iso_age_hours(_h.get("zero_since")) >= 48.0
        if _perm or (_fails >= 6 and _fail_old) or (_zero >= 15 and _zero_old):
            _remove_pages.append(_u)
            _result["pages_removed"].append(_u)
            _result["disabled"].append({
                "name": (urllib.parse.urlparse(_u).hostname or _u),
                "url": _u, "reason": (_why_err or "still failing")[:160]})
        else:
            _result["watching"].append(_u)
    if dry_run:
        return _result
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None:
            _record_maintain(_today, _result)
            return _result
        _cur = _db.get_settings()
        _cur_ids = [s.strip() for s in (_cur.get("sources") or "").split(",") if s.strip()]
        _remaining = [s for s in _cur_ids if s.lower() not in set(_disable_ids)]
        if not _disable_ids or len(_remaining) == len(_cur_ids):
            _disable_ids = []
            _result["disabled"] = [d for d in _result["disabled"] if d.get("url")]
        elif not _remaining:
            # Never disable the last enabled source.
            _drop = set(_disable_ids)
            _result["disabled"] = [d for d in _result["disabled"] if d.get("url")]
            _disable_ids = []
        patch = {}
        if _disable_ids:
            patch["sources"] = ",".join(_remaining)
        if _remove_pages:
            _rm = {u.rstrip("/").lower() for u in _remove_pages}
            _cur_pages = [u.strip() for u in re.split(r"[\s,;]+", _cur.get("career_pages") or "") if u.strip()]
            _kept_pages = [u for u in _cur_pages if u.rstrip("/").lower() not in _rm]
            if len(_kept_pages) != len(_cur_pages):
                patch["career_pages"] = "\n".join(_kept_pages)
        if patch:
            _db.set_settings(patch)
            _db.log_activity(
                "agent",
                "Daily source maintenance: "
                f"healed {len(_result['healed'])}, retired {len(_result['disabled'])} broken source(s)",
                "; ".join(f"{d.get('name')} ({d.get('reason')})" for d in _result["disabled"])[:300])
        elif _result["healed"]:
            _db.log_activity("agent", "Daily source maintenance: healed "
                             + ", ".join(_result["healed"]),
                             "streaks reset after a successful probe")
        if _ph_changed:
            _keep = {u.rstrip("/").lower() for u in _pages_now}
            _hunt_state_set("career_page_health",
                            {k: v for k, v in _page_health.items()
                             if str(k).rstrip("/").lower() in _keep})
    except Exception:
        pass
    _record_maintain(_today, _result)
    return _result


FETCHERS = {
    "remotive": fetch_remotive, "remoteok": fetch_remoteok, "arbeitnow": fetch_arbeitnow,
    "myjobmag": fetch_myjobmag, "brightermonday": fetch_brightermonday,
    "jobwebkenya": fetch_jobwebkenya, "careerpoint": fetch_careerpoint,
    "jobsinkenya": fetch_jobsinkenya, "careers": fetch_career_pages,
    "corporate_staffing": fetch_corporate_staffing, "ajiraplex": fetch_ajiraplex,
    "fuzu": fetch_fuzu, "linkedin": fetch_linkedin, "reliefweb": fetch_reliefweb,
    "jobicy": fetch_jobicy, "himalayas": fetch_himalayas, "wwr": fetch_wwr,
    "vacancyco": fetch_vacancyco, "workke": fetch_workke, "jobooro": fetch_jobooro,
    "careerjet": fetch_careerjet, "indeedke": fetch_indeedke,
    "pigiame": fetch_pigiame, "jobinkenya": fetch_jobinkenya,
    "atomcareer": fetch_atomcareer, "joballer": fetch_joballer,
    "internshipske": fetch_internshipske, "campusbiz": fetch_campusbiz,
    "cazini": fetch_cazini_internships,
    "employd": fetch_employd, "sslrecruitment": fetch_sslrecruitment,
    "earlyhr": fetch_earlyhr,
}


def iter_sources(names):
    """Yield (source_name, jobs, error) per source as each finishes —
    lets the agent pipeline convert jobs while later sources still fetch."""
    for name in names:
        fn = FETCHERS.get(name.strip().lower()) or _custom_fetcher(name)
        if not fn:
            continue
        try:
            got = [j for j in fn()[:180] if (j.get("title") or "").strip()]
            yield name.strip(), got, ""
        except Exception as e:
            yield name.strip(), [], f"{name}: {type(e).__name__}: {e}"


def scan_sources(names):
    """Returns (jobs, errors[]) — one bad source never kills the scan."""
    jobs, errors = [], []
    for name in names:
        fn = FETCHERS.get(name.strip().lower()) or _custom_fetcher(name)
        if not fn:
            continue
        try:
            got = fn()[:180]
            jobs.extend(got)
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}: {e}")
    # drop empty titles
    return [j for j in jobs if (j.get("title") or "").strip()], errors
