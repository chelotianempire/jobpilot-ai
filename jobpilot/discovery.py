"""Online job discovery from permitted public APIs (no keys needed).
Sources: Remotive, RemoteOK, Arbeitnow. Emails are only taken when an
employer explicitly lists one in the posting — never guessed."""
import html, json, re, urllib.request, urllib.error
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

FETCHERS = {"remotive": fetch_remotive, "remoteok": fetch_remoteok, "arbeitnow": fetch_arbeitnow}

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
