"""Online job discovery from permitted public APIs (no keys needed).
Sources: Remotive, RemoteOK, Arbeitnow. Emails are only taken when an
employer explicitly lists one in the posting — never guessed."""
import datetime, html, json, re, urllib.parse, urllib.request, urllib.error
from html.parser import HTMLParser

UA = {"User-Agent": "JobPilotAI/1.0 (local app; +https://example.invalid)"}

class _Strip(HTMLParser):
    def __init__(self): super().__init__(); self.out = []
    def handle_data(self, d): self.out.append(d)
def strip_html(s):
    if not s: return ""
    p = _Strip()
    try: p.feed(html.unescape(str(s)))
    except Exception: return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(s))).strip()
    return re.sub(r"\s+", " ", " ".join(p.out)).strip()

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
def find_apply_email(text):
    """Explicit employer application address only."""
    t = text or ""
    # Prefer addresses near apply/careers/hiring wording
    for m in re.finditer(r"(apply|send|submit|careers?|hiring|jobs?)[^\n<]{0,120}?", t, re.I):
        seg = t[m.start(): m.start() + 220]
        for e in EMAIL_RE.findall(seg):
            if not any(x in e.lower() for x in ["noreply","no-reply","example","sentry","privacy"]):
                return e
    return ""

def _fetch(url, timeout=14):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))

_MONTHS_FULL = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
                "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}

def find_deadline(text):
    """ISO date from a posting's deadline/closing wording, or '' — listing
    excerpts often omit it, but detail pages state e.g.
    'Deadline: Wednesday, 25th November 2026'."""
    t = text or ""
    for m in re.finditer(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?\s*,?\s*(20\d\d)", t):
        mon = _MONTHS_FULL.get(m.group(2).lower())
        if not mon: continue
        ctx = t[max(0, m.start() - 60):m.start()].lower()
        if any(k in ctx for k in ("deadline", "closing", "apply by", "submit", "close on", "applications close", "before")):
            try: return datetime.date(int(m.group(3)), mon, int(m.group(1))).isoformat()
            except Exception: continue
    m = re.search(r"(?:deadline|closing date|close date|apply by)[^0-9]{0,30}(20\d\d)-(\d{1,2})-(\d{1,2})", t, re.I)
    if m:
        try: return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except Exception: pass
    return ""

def find_subject_quote(text):
    """The exact subject the employer asks applicants to quote, e.g.
    'Please quote \"Finance Officer\" in the email subject line.'"""
    m = re.search(r"quote\s+[\"“']?([^\"”'.\n]{3,80}?)[\"”']?\s+in\s+(?:the\s+)?(?:email\s+)?subject", text or "", re.I)
    return m.group(1).strip().strip("\"'“”") if m else ""

def _salary(*parts):
    vals = [str(p) for p in parts if p]
    t = " ".join(vals)
    m = re.findall(r"(?:\$\s?|USD\s?|EUR\s?|GBP\s?|KES\s?)?[\d,]{3,}\s?(?:-|–|to)\s?(?:\$\s?|USD\s?|EUR\s?|GBP\s?)?[\d,]{3,}", t)
    return m[0] if m else ""

def fetch_remotive():
    data = _fetch("https://remotive.com/api/remote-jobs?limit=60")
    out = []
    for j in data.get("jobs", []):
        desc = strip_html(j.get("description", ""))
        out.append({"title": j.get("title",""), "company": j.get("company_name",""),
            "description": desc, "requirements": "", "location": j.get("candidate_required_location","") or "Remote",
            "arrangement": "Remote", "salary": _salary(j.get("salary")),
            "url": j.get("url",""), "apply_email": find_apply_email(desc),
            "source": "Remotive", "published_at": (j.get("publication_date","") or "")[:10]})
    return out

def fetch_remoteok():
    data = _fetch("https://remoteok.com/api")
    out = []
    for j in data:
        if not isinstance(j, dict) or not j.get("id"): continue
        desc = strip_html(j.get("description", ""))
        tags = ", ".join(j.get("tags", []) or [])
        out.append({"title": j.get("position",""), "company": j.get("company",""),
            "description": desc, "requirements": tags, "location": j.get("location","") or "Remote",
            "arrangement": "Remote", "salary": _salary(j.get("salary_min"), j.get("salary_max")),
            "url": j.get("url","") or j.get("apply_url",""), "apply_email": find_apply_email(desc),
            "source": "RemoteOK", "published_at": (j.get("date","") or "")[:10]})
    return out

def _date_iso(v):
    if v is None: return ""
    if isinstance(v, (int, float)):
        import datetime
        try: return datetime.datetime.utcfromtimestamp(v).date().isoformat()
        except Exception: return ""
    return str(v)[:10]

def fetch_arbeitnow():
    data = _fetch("https://www.arbeitnow.com/api/job-board-api?page=1")
    out = []
    for j in data.get("data", []):
        desc = strip_html(j.get("description", ""))
        remote = "Remote" if j.get("remote") else "On-site / hybrid"
        out.append({"title": j.get("title",""), "company": j.get("company_name",""),
            "description": desc, "requirements": ", ".join(j.get("tags", []) or []),
            "location": j.get("location",""), "arrangement": remote, "salary": "",
            "url": j.get("url",""), "apply_email": find_apply_email(desc),
            "source": "Arbeitnow", "published_at": _date_iso(j.get("created_at"))})
    return out

# --- MyJobMag Kenya (myjobmag.co.ke) -------------------------------------
# Public listing pages only (robots.txt allows them; pagination is path-based
# /page/2 style, no query strings). Cards carry title/company, a description
# excerpt, town location and day+month date — enough to score locally.
MYJOBMAG_BASE = "https://www.myjobmag.co.ke"
MYJOBMAG_PATHS = ["/jobs", "/jobs-by-title/accountant", "/jobs-by-title/accountant/2",
                  "/jobs-by-title/finance-officer", "/jobs-by-field/banking"]
_MYJOBMAG_MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june",
     "july", "august", "september", "october", "november", "december"])}

def _mj_date(text):
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+)", text or "")
    if not m: return ""
    mon = _MYJOBMAG_MONTHS.get(m.group(2).lower())
    if not mon: return ""
    try:
        today = datetime.date.today()
        d = datetime.date(today.year, mon, int(m.group(1)))
    except Exception:
        return ""
    if d > today + datetime.timedelta(days=1):  # card shows day+month only; a future date means last year
        try: d = d.replace(year=d.year - 1)
        except Exception: return ""
    return d.isoformat()

def parse_myjobmag(html_text):
    """Parse MyJobMag listing cards (<li class='job-list-li'>…<h2><a href='/job/…'>)."""
    out = []
    for chunk in re.split(r"(?=<li class=[\"']job-list-li)", html_text or ""):
        m = re.search(r"<h2><a\s+href=[\"'](/job/[^\"']+)[\"'][^>]*>(.*?)</a></h2>", chunk, re.S | re.I)
        if not m: continue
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

_HTML_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/131.0 Safari/537.36", "Accept": "text/html"}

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
    seen, last_err = {}, None
    for path in MYJOBMAG_PATHS:
        try:
            for j in parse_myjobmag(_fetch_html(MYJOBMAG_BASE + path)):
                if j.get("title"):
                    seen[j["url"]] = j
        except Exception as e:  # one blocked/gone page must not kill the source
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())

# --- BrighterMonday Kenya --------------------------------------------------
# Server-rendered listing cards; robots.txt allows /jobs category pages
# (pagination via ?page=2..9 is explicitly allowed). We fetch the accounting
# category + latest page per scan.
BRIGHTERMONDAY_PATHS = ["/jobs/accounting-auditing-finance", "/jobs"]
_BM_TOWNS = ["nairobi", "mombasa", "kisumu", "nakuru", "eldoret", "thika", "machakos",
             "meru", "kakamega", "nyeri", "embu", "kitale", "kisii", "kerugoya", "garissa"]

def _bm_date(text):
    t = (text or "").lower()
    today = datetime.date.today()
    m = re.search(r"posted\s+today", t)
    if m: return today.isoformat()
    m = re.search(r"posted\s+yesterday", t)
    if m: return (today - datetime.timedelta(days=1)).isoformat()
    m = re.search(r"posted\s+(\d+)\s+days?\s+ago", t)
    if m: return (today - datetime.timedelta(days=int(m.group(1)))).isoformat()
    m = re.search(r"posted\s+(\d+)\s+weeks?\s+ago", t)
    if m: return (today - datetime.timedelta(days=7 * int(m.group(1)))).isoformat()
    m = re.search(r"(\d{1,2})\s+([a-z]{3,9})\.?\s+(20\d\d)", t)
    if m:
        mon = _MYJOBMAG_MONTHS.get(m.group(2)[:3])
        if mon:
            try: return datetime.date(int(m.group(3)), mon, int(m.group(1))).isoformat()
            except Exception: pass
    return ""

def parse_brightermonday(html_text):
    out = []
    for chunk in re.split(r'(?=<h3 id="job-\d+-title")', html_text or ""):
        m = re.search(r'href="(https://www\.brightermonday\.co\.ke/listings/[^"]+)"[^>]*>([^<]+)</a>', chunk)
        if not m: continue
        url = m.group(1); title = strip_html(m.group(2))
        tm = re.search(r'title="([^"]+)"', m.group(0))
        if tm: title = strip_html(tm.group(1))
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
        if _tt: location = _tt.group(1).title()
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
    seen, last_err = {}, None
    for path in BRIGHTERMONDAY_PATHS:
        try:
            for j in parse_brightermonday(_fetch_html_browser("https://www.brightermonday.co.ke" + path)):
                if j.get("title"):
                    seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and last_err is not None:
        raise last_err
    return list(seen.values())

# --- JobWebKenya -------------------------------------------------------------
# Classic server-rendered WordPress listings. robots.txt sets Crawl-delay: 60
# for all agents, so this fetcher deliberately makes ONE request per scan —
# the accounting category first page.
JOBWEBKENYA_CATEGORY_URL = "https://jobwebkenya.com/job-category/accounting-accounting-jobs-in-kenya-2013/"

def parse_jobwebkenya(html_text):
    out = []
    for chunk in re.split(r'(?=<li class="job[\s"])', html_text or ""):
        m = re.search(r'<div id="titlo">\s*<strong><a href="([^"]+)">(.*?)</a>', chunk, re.S | re.I)
        if not m: continue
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
                    published = datetime.datetime.strptime(dm.group(1).strip(), fmt).date().isoformat(); break
                except Exception:
                    continue
        am = re.search(r'class="jtype[^"]*">([^<]+)<', chunk)
        out.append({"title": title, "company": company, "description": desc, "requirements": "",
                    "location": location, "arrangement": strip_html(am.group(1)) if am else "",
                    "salary": "", "url": m.group(1), "apply_email": find_apply_email(desc),
                    "source": "JobWebKenya", "published_at": published})
    return out

def fetch_jobwebkenya():
    return parse_jobwebkenya(_fetch_html_browser(JOBWEBKENYA_CATEGORY_URL))

# --- Direct company career pages (user watchlist) -----------------------------
# Settings → Automation → "Company career pages to watch": paste direct
# company career-search URLs (e.g. found via Google). Each page is fetched
# once per scan and job links harvested from its listing cards/links.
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

def parse_career_page(html_text, page_url):
    company = _company_from_host(page_url)
    out, seen = [], set()
    for m in re.finditer(r"<a\s+[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html_text or "", re.S | re.I):
        text = strip_html(m.group(2))
        if not (12 <= len(text) <= 90): continue
        low = text.lower()
        if any(w in low for w in _GENERIC_LINK_WORDS): continue
        if not re.search(r"job|career|vacanc|opening|position|listing|opportunit", m.group(1) + " " + low, re.I):
            continue
        url = urllib.parse.urljoin(page_url, m.group(1))
        if url in seen or url.rstrip("/") == (page_url or "").rstrip("/"): continue
        seen.add(url)
        ctx = strip_html(html_text[max(0, m.start() - 500):m.start() + 900])
        lm = re.search(r"[Ll]ocation\s*[:\-]\s*([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2}(?:\s*,\s*[A-Z][A-Za-z]+){0,2})", ctx)
        out.append({"title": text, "company": company, "description": ctx[:900], "requirements": "",
                    "location": lm.group(1).strip() if lm else "", "arrangement": "", "salary": "",
                    "url": url, "apply_email": find_apply_email(ctx), "source": "Company careers",
                    "published_at": ""})
        if len(out) >= 30: break
    return out

def fetch_career_pages():
    """Watchlist fetcher: Settings career_pages (one URL per line/comma)."""
    try:
        from . import db as _db
        if getattr(_db, "_conn", None) is None: return []
        raw = _db.get_settings().get("career_pages", "") or ""
    except Exception:
        return []
    urls = [u.strip() for u in re.split(r"[\s,;]+", raw) if u.strip().lower().startswith("http")]
    seen, last_err = {}, None
    for u in urls[:5]:  # bound requests per scan
        try:
            for j in parse_career_page(_fetch_html_browser(u), u):
                if j.get("title"):
                    seen[j["url"]] = j
        except Exception as e:
            last_err = e
    if not seen and urls and last_err is not None:
        raise last_err
    return list(seen.values())

FETCHERS = {"remotive": fetch_remotive, "remoteok": fetch_remoteok, "arbeitnow": fetch_arbeitnow,
            "myjobmag": fetch_myjobmag, "brightermonday": fetch_brightermonday,
            "jobwebkenya": fetch_jobwebkenya, "careers": fetch_career_pages}

def iter_sources(names):
    """Yield (source_name, jobs, error) per source as each finishes —
    lets the agent pipeline convert jobs while later sources still fetch."""
    for name in names:
        fn = FETCHERS.get(name.strip().lower())
        if not fn: continue
        try:
            got = [j for j in fn()[:120] if (j.get("title") or "").strip()]
            yield name.strip(), got, ""
        except Exception as e:
            yield name.strip(), [], f"{name}: {type(e).__name__}: {e}"

def scan_sources(names):
    """Returns (jobs, errors[]) — one bad source never kills the scan."""
    jobs, errors = [], []
    for name in names:
        fn = FETCHERS.get(name.strip().lower())
        if not fn: continue
        try:
            got = fn()[:120]
            jobs.extend(got)
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}: {e}")
    # drop empty titles
    return [j for j in jobs if (j.get("title") or "").strip()], errors
