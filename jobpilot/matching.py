"""Transparent local matching engine (design doc weights: skills 25, experience 20,
education 15, role 15, location 10, salary 10, other 5). No invented facts."""
import datetime, re

KNOWN_SKILLS = ["python","javascript","typescript","react","node","sql","postgresql","excel",
    "accounting","bookkeeping","quickbooks","sage","tally","pastel","xero","erpnext","odoo",
    "zoho books","accounts payable","accounts receivable",
    "reconciliation","payroll","tax","taxation","treasury","financial reporting","budgeting",
    "invoicing","statutory compliance","auditing","audit","sap","ifrs","data entry","google sheets",
    "marketing","sales","customer support","project management",
    "data analysis","power bi","tableau","aws","docker","kubernetes","java","c#","php","laravel",
    "wordpress","seo","content writing","graphic design","figma","photoshop","video editing",
    "communication","leadership","nursing","teaching","logistics","supply chain","hr","recruitment",
    "finance","photography","typing","microsoft office","google workspace",
    # Common finance-cluster skills (full list in FINANCE_SKILLS below): these
    # are now DETECTED in postings (coverage denominator / scoring) AND, for a
    # finance-focused profile, treated as covered even when not verbatim on
    # the CV — see profile_covers_skill.
    "financial modelling","financial modeling","valuation","portfolio management",
    "investment analysis","investment management","financial analysis","financial planning",
    "forecasting","management accounting","financial statements","cash flow management",
    "cash flow forecasting","liquidity management","treasury management","credit analysis",
    "risk management","internal controls","internal audit","vat","paye","withholding tax",
    "corporate finance","trade finance","microfinance","loan management","equity research",
    "market analysis","variance analysis","cost accounting","working capital management",
    "general ledger","trial balance","month end closing","year end closing","ms excel",
    "microsoft excel","erp","gaap","debt management","receivables management","credit control",
    "financial instruments","fund accounting","commercial lending","financial services",
    "banking operations","payroll processing","invoice processing","supplier payments",
    "cash management","petty cash","financial data analysis","credit scoring",
    # Human-services / social-work universe (previously finance/tech only —
    # a social-work profile's actual skills were invisible to scoring):
    "social work","counseling","counselling","case management","case support",
    "community development","community mobilization","community outreach",
    "child care","child protection","rehabilitation","needs assessment",
    "advocacy","capacity building","client engagement","youth work"]

# Every finance-cluster skill recognised above (new + pre-existing finance
# ones). User policy (2026-12-27, Investment Analyst case): for a
# finance-focused profile these count as COVERED even when absent verbatim
# from the CV — an otherwise eligible finance application must not fail the
# 60% coverage gate (or score as missing them) simply because the posting
# names, say, "financial modelling" or "valuation" and the CV says Excel /
# treasury / reconciliations. Credentials/licences (CPA, CFA, degrees) are
# NOT skills here and still gate normally; the email generator still only
# claims confirmed profile facts.
FINANCE_SKILLS = frozenset([
    "accounting","bookkeeping","quickbooks","sage","tally","pastel","xero","erpnext",
    "odoo","zoho books","accounts payable","accounts receivable","reconciliation",
    "payroll","payroll processing","tax","taxation","treasury","treasury management",
    "financial reporting","financial statements","management accounting","budgeting",
    "invoicing","invoice processing","statutory compliance","auditing","audit",
    "internal audit","internal controls","sap","ifrs","gaap","erp","finance",
    "financial modelling","financial modeling","valuation","portfolio management",
    "investment analysis","investment management","financial analysis","financial planning",
    "financial data analysis","forecasting","variance analysis","cash flow management",
    "cash flow forecasting","liquidity management","cash management","petty cash",
    "credit analysis","credit scoring","credit control","risk management",
    "vat","paye","withholding tax","corporate finance","trade finance","microfinance",
    "loan management","commercial lending","equity research","market analysis",
    "cost accounting","working capital management","general ledger","trial balance",
    "month end closing","year end closing","ms excel","microsoft excel","excel",
    "debt management","receivables management","financial instruments","fund accounting",
    "financial services","banking operations","supplier payments"])

_FINANCE_FOCUS_RE = re.compile(
    r"\b(accountant|accounting|accounts|finance|financial|treasury|audit|banking|"
    r"payments?|payables?|receivables?|reconciliations?|credit|loans?|bookkeep\w*|"
    r"taxation|cpa|acca)\b")

def _profile_is_finance(profile):
    """True when the profile's targets/skills/summary/experience are finance-
    focused (the FINANCE_SKILLS coverage policy applies to this candidate)."""
    p = profile or {}
    text = " ".join(str(p.get(k) or "") for k in
                    ("target_titles", "skills", "summary", "experience", "education")).lower()
    return bool(_FINANCE_FOCUS_RE.search(text))

_FINANCE_TITLE_WORDS = {"investment", "investments", "finance", "financial",
                        "accountant", "accountants", "accounting", "accounts",
                        "treasury", "audit", "auditing", "banking", "bank",
                        "credit", "tax", "taxation", "payroll", "lending",
                        "loan", "loans", "insurance", "actuarial", "actuary"}

def finance_track_job(profile, job):
    """True when a finance-focused candidate faces a finance-track title.
    "Analyst" alone is not finance ("Data Analyst"); a strong finance word
    in the title (investment, treasury, accounting, banking, credit, tax…)
    is required. Used to scope the AI judge's finance-track policy."""
    if not _profile_is_finance(profile):
        return False
    words = set(re.findall(r"[a-z]+", ((job or {}).get("title") or "").lower()))
    return bool(words & _FINANCE_TITLE_WORDS)

def _deterministic_years(profile, job):
    """Years check mirroring _cloud_requirements_met: required vs candidate
    years and the allowance (candidate + 2 stretch, or stated limit + 1)."""
    p = profile or {}
    text = " ".join(str((job or {}).get(k) or "") for k in ("title", "description", "requirements"))
    need = _required_years(text)
    have = _years((p.get("experience", "") or "") + " " + (p.get("summary", "") or "")
                  + " " + (p.get("cv_text") or "")) or 0
    try:
        _maxy = int(re.sub(r"[^0-9]", "", str(p.get("max_years_exp", "") or "")) or 0) or None
    except Exception:
        _maxy = None
    allowed = max(have + 2, (_maxy or 0) + 1)
    return {"required": need, "candidate_years": have, "allowed_maximum": allowed,
            "within_allowance": bool(need is None or need <= allowed)}

# Word-boundary skill matching avoids substring false positives ("hr" inside
# "through", "aws" inside "laws", "java" inside "javascript").
_SKILL_RE_CACHE = {}
def _skill_present(skill, text):
    s = (skill or "").strip().lower()
    t = (text or "").lower()
    if not s or not t:
        return False
    pat = _SKILL_RE_CACHE.get(s)
    if pat is None:
        pat = re.compile(r"(?<![a-z0-9])" + re.escape(s) + r"(?:s|es)?(?![a-z0-9])")
        _SKILL_RE_CACHE[s] = pat
    return pat.search(t) is not None

# Employer-side synonyms: a profile listing "Accounts Payable, Reconciliations,
# VAT, PAYE" demonstrably covers "accounting", "bookkeeping", "finance" and
# "tax" even if those exact words never appear in the profile.
SKILL_SYNONYMS = {
    "accounting": ("accounts payable", "accounts receivable", "bookkeeping",
                   "reconciliation", "ledger", "general ledger", "trial balance",
                   "treasury", "financial reporting", "statutory compliance",
                   "invoice verification", "invoicing", "vat", "paye", "wht",
                   "sage", "tally", "pastel", "xero", "erpnext", "odoo", "quickbooks"),
    "quickbooks": ("sage", "tally", "xero", "erpnext", "odoo"),
    "sage": ("quickbooks", "tally", "xero", "pastel"),
    "tally": ("quickbooks", "sage", "xero"),
    "xero": ("quickbooks", "sage", "tally"),
    "google sheets": ("google workspace", "microsoft excel", "spreadsheet", "spreadsheets"),
    "bookkeeping": ("accounts payable", "accounts receivable", "ledger",
                    "general ledger", "trial balance", "reconciliation", "invoicing"),
    "finance": ("financial reporting", "accounts payable", "accounts receivable",
                "treasury", "reconciliation", "budgeting", "financial analysis",
                "financial management", "accounting", "liquidity"),
    "financial reporting": ("financial statements", "management accounts", "reporting", "ifrs"),
    "auditing": ("audit", "internal audit", "statutory audit", "audit support"),
    "audit": ("auditing", "internal audit", "statutory audit", "audit support"),
    "tax": ("taxation", "vat", "paye", "wht", "withholding tax", "statutory compliance"),
    "taxation": ("tax", "vat", "paye", "wht", "withholding tax"),
    "accounts payable": ("payables", "accounts payable", "invoice verification", "supplier invoices"),
    "accounts receivable": ("receivables", "accounts receivable", "invoicing", "credit control"),
    "reconciliation": ("reconciliations", "bank reconciliation", "bank reconciliations",
                       "reconciling", "ledger reconciliation"),
    "payroll": ("payroll processing", "paye", "statutory deductions"),
    "invoicing": ("invoice", "invoice verification", "invoices", "billing"),
    "excel": ("microsoft excel", "ms excel", "spreadsheet", "spreadsheets", "advanced excel", "google sheets"),
    "microsoft office": ("ms office", "microsoft word", "microsoft excel", "powerpoint", "outlook"),
    "communication": ("interpersonal", "verbal", "written", "liaison", "vendor relations",
                      "stakeholder", "presentation", "communicate"),
    "customer support": ("customer service", "client service", "client support", "customer care"),
    "project management": ("project coordination", "project planning", "pmp"),
    "data analysis": ("data analytics", "analytics", "data analyst", "reporting"),
    "leadership": ("team leadership", "supervision", "supervisory", "team management",
                   "supervise", "managed a team"),
    "logistics": ("procurement", "inventory management", "warehouse", "dispatch"),
    "supply chain": ("procurement", "supply chain management", "inventory management"),
    "hr": ("human resource", "human resources", "hrm"),
    "recruitment": ("talent acquisition", "recruiting", "staffing"),
    "typing": ("typing skills", "data entry"),
    # Finance-cluster synonyms: a treasury/accounts profile demonstrably
    # covers the wider finance vocabulary postings use for overlapping work.
    "financial modelling": ("excel", "microsoft excel", "ms excel", "spreadsheet", "financial reporting", "forecasting", "financial analysis"),
    "financial modeling": ("excel", "microsoft excel", "ms excel", "spreadsheet", "financial reporting", "forecasting", "financial analysis"),
    "valuation": ("financial analysis", "accounting", "financial reporting", "financial statements"),
    "portfolio management": ("treasury", "liquidity", "investment", "cash management", "financial analysis"),
    "investment analysis": ("financial analysis", "treasury", "accounting", "financial reporting"),
    "investment management": ("treasury", "investment analysis", "liquidity", "financial analysis"),
    "financial analysis": ("financial reporting", "accounting", "treasury", "reconciliation", "budgeting"),
    "financial planning": ("budgeting", "forecasting", "financial reporting", "cash flow"),
    "financial data analysis": ("data analysis", "financial reporting", "excel", "reporting"),
    "forecasting": ("budgeting", "financial planning", "cash flow forecasting", "reporting"),
    "management accounting": ("accounting", "financial reporting", "budgeting", "bookkeeping"),
    "financial statements": ("financial reporting", "management accounts", "accounting"),
    "cash flow management": ("treasury", "liquidity", "cash management", "budgeting"),
    "cash flow forecasting": ("treasury", "liquidity", "forecasting", "budgeting"),
    "liquidity management": ("treasury", "cash flow", "liquidity planning", "cash management"),
    "treasury management": ("treasury", "treasury operations", "liquidity", "cash management"),
    "credit analysis": ("credit control", "accounts receivable", "lending", "financial analysis"),
    "credit scoring": ("credit analysis", "credit control", "accounts receivable"),
    "risk management": ("internal controls", "internal audit", "audit", "statutory compliance"),
    "internal controls": ("internal audit", "audit support", "audit", "statutory compliance"),
    "internal audit": ("audit", "auditing", "internal controls", "audit support"),
    "vat": ("tax", "taxation", "paye", "statutory compliance"),
    "paye": ("tax", "payroll", "statutory deductions", "statutory compliance"),
    "withholding tax": ("tax", "wht", "paye", "statutory compliance"),
    "corporate finance": ("finance", "financial reporting", "accounting", "treasury"),
    "trade finance": ("finance", "banking", "treasury", "payments"),
    "microfinance": ("lending", "credit", "loans", "finance"),
    "loan management": ("lending", "loans", "credit control", "accounts receivable"),
    "commercial lending": ("lending", "credit analysis", "loans", "credit control"),
    "equity research": ("investment analysis", "financial analysis", "market research"),
    "market analysis": ("financial analysis", "investment analysis", "market research"),
    "variance analysis": ("budgeting", "financial reporting", "forecasting", "management accounting"),
    "cost accounting": ("accounting", "budgeting", "bookkeeping", "management accounting"),
    "working capital management": ("treasury", "liquidity", "accounts payable", "accounts receivable", "cash flow"),
    "general ledger": ("ledger", "bookkeeping", "accounting", "trial balance", "reconciliations"),
    "trial balance": ("bookkeeping", "accounting", "general ledger", "reconciliations"),
    "month end closing": ("month-end", "reconciliations", "accounting", "financial reporting"),
    "year end closing": ("year-end", "accounting", "financial reporting", "audit"),
    "ms excel": ("excel", "microsoft excel", "spreadsheet", "google sheets"),
    "microsoft excel": ("excel", "ms excel", "microsoft office", "spreadsheet"),
    "erp": ("sap", "erpnext", "odoo", "sage", "quickbooks"),
    "gaap": ("ifrs", "accounting", "financial reporting"),
    "debt management": ("credit control", "accounts receivable", "lending", "collections"),
    "receivables management": ("accounts receivable", "credit control", "invoicing"),
    "credit control": ("accounts receivable", "credit", "receivables", "invoicing"),
    "financial instruments": ("investment", "treasury", "banking", "financial services"),
    "fund accounting": ("accounting", "financial reporting", "treasury", "reconciliations"),
    "financial services": ("banking", "finance", "treasury", "payments"),
    "banking operations": ("banking", "treasury", "payments", "reconciliations"),
    "payroll processing": ("payroll", "paye", "statutory deductions"),
    "invoice processing": ("invoicing", "accounts payable", "invoice verification"),
    "supplier payments": ("accounts payable", "payables", "invoice verification"),
    "cash management": ("treasury", "petty cash", "cash balances", "liquidity"),
    "petty cash": ("cash management", "treasury", "payments"),
    "case management": ("case support", "case work", "client engagement"),
    "counseling": ("counselling",),
    "counselling": ("counseling",),
    "social work": ("social services", "community development"),
    "community development": ("community mobilization", "community outreach", "community based"),
    "child care": ("childcare",),
    "rehabilitation": ("rehab",),
}

def profile_covers_skill(skill, profile):
    """True when the candidate's profile demonstrably has `skill` — exact
    (word-boundary) or via an employer-side synonym in skills/summary/CV text."""
    text = " ".join(str((profile or {}).get(k) or "") for k in (
        "skills", "summary", "experience", "education", "certifications", "cv_text"))
    if _skill_present(skill, text):
        return True
    for syn in SKILL_SYNONYMS.get((skill or "").strip().lower(), ()):
        if _skill_present(syn, text):
            return True
    # Finance-cluster policy: common finance skills count as covered for a
    # finance-focused profile even when not verbatim on the CV (see
    # FINANCE_SKILLS) — they must not sink an otherwise eligible finance
    # application at the coverage gate / score.
    if (skill or "").strip().lower() in FINANCE_SKILLS and _profile_is_finance(profile):
        return True
    return False

def _words(s): return set(re.findall(r"[a-z0-9][a-z0-9+#.-]*", (s or "").lower()))

def _role_stem(w):
    """Coarse stem so accountant/accounts/accounting and finance/financial
    align as the same role word (exact-word sets missed 'Accounts Assistant'
    against an 'Accountant' target)."""
    w = (w or "").lower()
    for pref, stem in (("account", "account"), ("finan", "finance"), ("treasur", "treasur"),
                       ("bookkeep", "bookkeep"), ("analy", "analy"), ("receiv", "receiv"),
                       ("payab", "payable"), ("reconcil", "reconcil"), ("audit", "audit")):
        if w.startswith(pref):
            return stem
    if len(w) > 4 and w.endswith("s"):
        w = w[:-1]
    return w
def _has(text, needle): return needle.lower() in (text or "").lower()

_MON = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_MON_PAT = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
              "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
              "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
              "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
              "twenty": 20}

def _normalize_year_words(t):
    """'three (3) years' / 'five years' / 'a year' -> digit years, so the
    digit regexes below see them (the OB/GYN posting's 'three (3) years'
    previously read as NO years stated at all)."""
    t = re.sub(r"\(\s*(\d+)\s*\)", r"\1", t or "")
    t = re.sub(r"\b(" + "|".join(_NUM_WORDS) + r")\b(?=\s*\+?\s*(?:years?|yrs)\b)",
               lambda m: str(_NUM_WORDS[m.group(1)]), t)
    t = re.sub(r"\ban?\b(?=\s+years?\b)", "1", t)
    return t

def _years(text):
    """Years of experience: explicit '5 years' statements (digits or words),
    else summed CV date ranges ('Jul 2025-Jul 2026', 'Feb-Jun 2025',
    'Jan 2023 - Present', '03/2021 - 06/2023') — real CVs rarely say
    'X years' outright, and missing it understates experience in scoring."""
    t = _normalize_year_words((text or "").lower())
    best = max([int(x) for x in re.findall(r"(\d+)\+?\s*(?:years?|yrs)", t)], default=0)
    # Collect every pattern as a month interval and MERGE overlaps — the
    # same span can match two patterns ('Jan 2021 - Present' also matches
    # the year-only present pattern) and must never double-count.
    _iv = []
    def _add(s, e):
        if e > s: _iv.append((s, e))
    for a, ya, b, yb in re.findall(_MON_PAT + r"\s+(\d{4})\s*(?:to|-|–|—)\s*" + _MON_PAT + r"\s+(\d{4})", t):
        _add(int(ya) * 12 + _MON[a[:3]], int(yb) * 12 + _MON[b[:3]])
    for a, b, _y in re.findall(_MON_PAT + r"\s*[-–—]\s*" + _MON_PAT + r"\s+(\d{4})", t):
        _add(int(_y) * 12 + _MON[a[:3]], int(_y) * 12 + _MON[b[:3]])
    # Open-ended roles: 'Jan 2023 - Present', '2023 to date', numeric ranges.
    _today = datetime.date.today()
    _now_idx = _today.year * 12 + _today.month
    for a, ya in re.findall(_MON_PAT + r"\s+(\d{4})\s*(?:to|-|–|—)\s*(?:present|current|date|now)\b", t):
        _add(int(ya) * 12 + _MON[a[:3]], _now_idx)
    for ya in re.findall(r"(?<!\d)(\d{4})\s*(?:to|-|–|—)\s*(?:present|current|date|now)\b", t):
        _add(int(ya) * 12 + 1, _now_idx)
    for ma, ya, mb, yb in re.findall(r"(\d{1,2})/(\d{4})\s*(?:to|-|–|—)\s*(\d{1,2})/(\d{4})", t):
        if 1 <= int(ma) <= 12 and 1 <= int(mb) <= 12:
            _add(int(ya) * 12 + int(ma), int(yb) * 12 + int(mb))
    for ma, ya in re.findall(r"(\d{1,2})/(\d{4})\s*(?:to|-|–|—)\s*(?:present|current|date|now)\b", t):
        if 1 <= int(ma) <= 12:
            _add(int(ya) * 12 + int(ma), _now_idx)
    total_months = 0
    if _iv:
        _iv.sort()
        _cs, _ce = _iv[0]
        for _s, _e in _iv[1:]:
            if _s <= _ce: _ce = max(_ce, _e)
            else: total_months += _ce - _cs; _cs, _ce = _s, _e
        total_months += _ce - _cs
    if total_months:
        best = max(best, round(total_months / 12, 1))
    return best if best else None

def _required_years(text):
    """Minimum years a listing demands: '2-4 years' -> 2, '10+ years' -> 10,
    'at least 5 years' -> 5, 'three (3) years' -> 3. (Plain max() would
    read a range's top end and wrongly exclude stretch roles at the bottom.)"""
    t = _normalize_year_words((text or "").lower())
    m = re.search(r"(\d+)\s*[-–—]\s*\d+\s*(?:years?|yrs)", t)
    if m: return int(m.group(1))
    m = re.search(r"(?:at least|minimum|min\.?|required|requires?)\s*(\d+)\+?\s*(?:years?|yrs)", t)
    if m: return int(m.group(1))
    m = re.search(r"(\d+)\+\s*(?:years?|yrs)", t)
    if m: return int(m.group(1))
    vals = [int(x) for x in re.findall(r"(\d+)\s*(?:years?|yrs)", t)]
    return max(vals) if vals else None

def _money(text):
    vals = []
    for m in re.finditer(r"([\$€£]|USD|EUR|GBP|KES)?\s*(\d{1,3}(?:,\d{3})+|\d{3,7})\b", text or "", re.I):
        cur, num = m.group(1), m.group(2)
        try: v = int(num.replace(",", ""))
        except Exception: continue
        # skip bare years (2024) with no currency/comma — not a salary
        if not cur and "," not in num and 1900 <= v <= 2099: continue
        if v >= 100: vals.append(v)
    return vals

# --- Local / International scope classification ---------------------------
# A job is classified from its location text only (never guessed beyond it):
#   local         -> in your home country (country name, alias or known city)
#   international -> in another known country/city, or a non-home region
#   worldwide     -> explicitly worldwide/global/anywhere (passes BOTH pure scopes)
#   unknown       -> no recognisable place (passes both; nothing to exclude on)
COUNTRIES = {
 "kenya": ["kenya","nairobi","mombasa","kisumu","nakuru","eldoret","thika"],
 "nigeria": ["nigeria","lagos","abuja","port harcourt","ibadan"],
 "ghana": ["ghana","accra","kumasi"], "south africa": ["south africa","cape town","johannesburg","durban","pretoria"],
 "uganda": ["uganda","kampala"], "tanzania": ["tanzania","dar es salaam","zanzibar","arusha"],
 "ethiopia": ["ethiopia","addis ababa"], "egypt": ["egypt","cairo","alexandria"],
 "morocco": ["morocco","casablanca","rabat"], "rwanda": ["rwanda","kigali"],
 "united kingdom": ["united kingdom","uk","britain","england","scotland","wales","london","manchester","edinburgh","birmingham"],
 "united states": ["united states","usa","u.s.a","u.s.","us","america","new york","san francisco","seattle","austin","chicago","boston","denver","atlanta","arizona"],
 "canada": ["canada","toronto","vancouver","montreal","calgary"],
 "germany": ["germany","berlin","munich","hamburg","frankfurt"], "france": ["france","paris","lyon"],
 "netherlands": ["netherlands","amsterdam","the hague","utrecht"], "spain": ["spain","madrid","barcelona"],
 "italy": ["italy","rome","milan"], "ireland": ["ireland","dublin"], "poland": ["poland","warsaw","krakow"],
 "portugal": ["portugal","lisbon","porto"], "sweden": ["sweden","stockholm"], "norway": ["norway","oslo"],
 "denmark": ["denmark","copenhagen"], "finland": ["finland","helsinki"], "romania": ["romania","bucharest"],
 "austria": ["austria","wien","vienna","graz"], "switzerland": ["switzerland","schweiz","zurich","zürich","geneva","bern"],
 "czech republic": ["czech","prague"], "hungary": ["hungary","budapest"], "greece": ["greece","athens"],
 "turkey": ["turkey","turkiye","istanbul","ankara"], "russia": ["russia","moscow"], "ukraine": ["ukraine","kyiv","kiev"],
 "india": ["india","bangalore","bengaluru","mumbai","delhi","new delhi","hyderabad","pune","chennai"],
 "pakistan": ["pakistan","karachi","lahore","islamabad"], "bangladesh": ["bangladesh","dhaka"],
 "philippines": ["philippines","manila","cebu"], "indonesia": ["indonesia","jakarta","bali"],
 "vietnam": ["vietnam","hanoi","ho chi minh"], "thailand": ["thailand","bangkok"],
 "singapore": ["singapore"], "malaysia": ["malaysia","kuala lumpur"], "japan": ["japan","tokyo","osaka"],
 "south korea": ["south korea","korea","seoul"], "china": ["china","beijing","shanghai","shenzhen"],
 "australia": ["australia","sydney","melbourne","brisbane","perth"], "new zealand": ["new zealand","auckland","wellington"],
 "uae": ["uae","united arab emirates","dubai","abu dhabi","sharjah"], "saudi arabia": ["saudi arabia","saudi","riyadh","jeddah"],
 "qatar": ["qatar","doha"], "israel": ["israel","tel aviv","jerusalem"], "kuwait": ["kuwait"], "oman": ["oman","muscat"],
 "brazil": ["brazil","sao paulo","rio de janeiro"], "mexico": ["mexico","mexico city","guadalajara"],
 "argentina": ["argentina","buenos aires"], "colombia": ["colombia","bogota","medellin"], "chile": ["chile","santiago"],
}
REGIONS = {  # token -> region key
 "europe": "europe", "eu": "europe", "africa": "africa", "middle east": "middle-east", "north america": "north-america",
 "latin america": "latin-america", "latam": "latin-america", "americas": "americas",
 "apac": "apac", "asia-pacific": "apac", "asia pacific": "apac", "asia": "apac", "emea": "emea",
}
HOME_REGION = {}
for _c in ["kenya","nigeria","ghana","south africa","uganda","tanzania","ethiopia","egypt","morocco","rwanda"]: HOME_REGION[_c] = "africa"
for _c in ["united kingdom","germany","france","netherlands","spain","italy","ireland","poland","portugal","sweden","norway","denmark","finland","romania","czech republic","hungary","greece","turkey","russia","ukraine","austria","switzerland"]: HOME_REGION[_c] = "europe"
for _c in ["india","pakistan","bangladesh","philippines","indonesia","vietnam","thailand","singapore","malaysia","japan","south korea","china","australia","new zealand"]: HOME_REGION[_c] = "apac"
for _c in ["uae","saudi arabia","qatar","israel","kuwait","oman"]: HOME_REGION[_c] = "middle-east"
HOME_REGION["united states"] = "north-america"; HOME_REGION["canada"] = "north-america"
for _c in ["brazil","mexico","argentina","colombia","chile"]: HOME_REGION[_c] = "latin-america"

_PLACE_MAP = None
_TOKEN_INDEX = None  # single-word token -> country (fast classify over 245 countries)
_MULTI_TOKENS = []   # (token, country) for multi-word / dotted tokens, substring-checked
def _place_map():
    """Built-in places merged with the cached mledoze/countries open places dataset."""
    global _PLACE_MAP
    if _PLACE_MAP is None:
        m = {c: {"tokens": list(toks), "region": HOME_REGION.get(c, "")} for c, toks in COUNTRIES.items()}
        try:
            from . import places as _places
            for k, v in _places.load_token_map().items():
                if k in m:
                    m[k]["tokens"] = sorted(set(m[k]["tokens"]) | set(v["tokens"]))
                    m[k]["region"] = v["region"] or m[k]["region"]
                else:
                    m[k] = v
            # Curated hiring towns/cities (e.g. Kericho, Naivasha, Thika) let
            # a local-city listing be recognised as home-country, not abroad.
            for _ck, _cities in (getattr(_places, "MAJOR_CITIES", {}) or {}).items():
                if _ck in m and _cities:
                    m[_ck]["tokens"] = sorted(set(m[_ck]["tokens"]) |
                                              {str(c).strip().lower() for c in _cities if str(c).strip()})
        except Exception:
            pass
        _PLACE_MAP = m
        global _TOKEN_INDEX, _MULTI_TOKENS
        _TOKEN_INDEX, _MULTI_TOKENS = {}, []
        for _c, _info in m.items():
            for _t in _info["tokens"]:
                if " " in _t or "." in _t or "," in _t:
                    _MULTI_TOKENS.append((_t, _c))
                else:
                    _TOKEN_INDEX.setdefault(_t, _c)
    return _PLACE_MAP

def _contains_token(text, token):
    if len(token) <= 3:
        return re.search(r"(?<![a-z])" + re.escape(token) + r"(?![a-z])", text) is not None
    return token in text

def _home_country_key(profile):
    raw = (profile.get("home_country") or "").strip().lower()
    candidates = [raw]
    rc = (profile.get("restrict_country") or "").strip().lower()
    if rc:
        candidates.append(rc)
    loc = (profile.get("location") or "").strip().lower()
    if loc:
        candidates.append(loc.rsplit(",", 1)[-1].strip())  # "Nairobi, Kenya" -> "kenya"
        candidates.append(loc)
    for cand in candidates:
        if not cand: continue
        for country, info in _place_map().items():
            toks = info["tokens"]
            if cand == country or cand in toks or _contains_token(cand, country) or any(_contains_token(cand, t) for t in toks if len(t) > 3):
                return country
    return raw or ""

def _classify_text(text, home):
    text = (text or "").lower()
    if not text.strip(): return "unknown"
    if any(w in text for w in ["worldwide", "work from anywhere", "anywhere in the world", "global remote", "remote - global", "fully remote (global"]):
        return "worldwide"
    if "global" == text.strip() or text.strip() == "remote (global)": return "worldwide"
    pmap = _place_map()
    if home:
        home_toks = pmap.get(home, {}).get("tokens", [home])
        if any(_contains_token(text, t) for t in home_toks) or _contains_token(text, home):
            return "local"
    # fast other-country check via token index (word set + multiword substrings)
    _place_map()
    words = set(re.findall(r"[a-zà-ÿ]+", text))
    for w in words:
        ctry = (_TOKEN_INDEX or {}).get(w)
        if ctry and ctry != home: return "international"
    for tok, ctry in _MULTI_TOKENS:
        if ctry != home and tok in text:
            return "international"
    job_regions = {v for tok, v in REGIONS.items() if _contains_token(text, tok)}
    if job_regions:
        hr = pmap.get(home, {}).get("region") or HOME_REGION.get(home, "")
        if hr and (hr in job_regions or "emea" in job_regions and hr in ("africa", "middle-east", "europe")
                   or "americas" in job_regions and hr in ("north-america", "latin-america")):
            return "local"
        if "emea" in job_regions and not hr: return "unknown"
        return "international"
    if "worldwide" in text or "global" in text: return "worldwide"
    return "unknown"

GENERIC_PLACE = {"remote","homeoffice","home","office","hybrid","onsite","on","site"," worldwide","global","anywhere",
                 "contract","fulltime","parttime","full","time","part","job","only","headquarter","headquarters","hq","based"}

def classify_scope(job, profile):
    home = _home_country_key(profile)
    primary = " ".join([job.get("location","") or "", job.get("arrangement","") or ""])
    # Titles often carry the place ("… - Berlin", "(Germany)") — scan them too
    # for known countries/regions, but NOT for the specific-place heuristic below.
    got = _classify_text(primary + " " + (job.get("title","") or ""), home)
    if got != "unknown": return got
    # Fallback: many boards hide the real restriction in the posting —
    # an explicit "Location: …" line or a "UK Only / US Only / EU Only" tag.
    desc = (job.get("description","") or "")[:900]
    snippets = []
    m = re.search(r"location\s*[:\-]\s*([A-Za-z][A-Za-z ,/&()\-]{1,44})", desc, re.I)
    if m: snippets.append(m.group(1))
    for m in re.finditer(r"\b(uk|us|usa|eu|europe|asia|africa|india|canada|germany|france|australia)\s+only\b", desc, re.I):
        snippets.append(m.group(1) + " only")
    for snip in snippets:
        got = _classify_text(snip, home)
        if got != "unknown": return got
    # German-language posting with no stated place (common on Arbeitnow,
    # location just "Homeoffice"): the language itself places it in DACH.
    if home:
        de_words = {"und","für","mit","der","die","das","wir","dein","deine","als","von","ein","eine","im","gesucht"}
        sample = desc.lower()
        hits = sum(1 for w in de_words if re.search(r"(?<![a-zäöüß])" + re.escape(w) + r"(?![a-zäöüß])", sample))
        if hits >= 3:
            return "local" if home in ("germany","austria","switzerland") else "international"
    # Specific-place heuristic: the stated location names a real place that
    # isn't your home country/city/region (and isn't a generic word like
    # "Remote"/"Homeoffice") — that place is by definition international.
    toks = [t for t in re.findall(r"[a-zà-ÿ']+", primary.lower())
            if len(t) > 2 and t.strip() not in GENERIC_PLACE]
    if toks: return "international"
    return "unknown"

def _place_tokens(raw):
    return [s.strip().lower() for s in re.split(r"[,;/]", raw or "") if s.strip()]


def _city_matches_job(job, city_tokens):
    primary = " ".join([job.get("location", "") or "", job.get("arrangement", "") or "",
                        job.get("title", "") or ""]).lower()
    if any(_contains_token(primary, t) for t in city_tokens):
        return True
    # Some boards only put the town in a "Location: ..." line in the body.
    desc = (job.get("description") or "")[:2500]
    for m in re.finditer(r"(?:job\s+)?(?:location|based\s+in|town|duty\s+station)\s*[:\-]\s*([^\n;|]{1,80})",
                         desc, re.I):
        if any(_contains_token(m.group(1).lower(), t) for t in city_tokens):
            return True
    return False


def _wanted_places(profile):
    """Location preference tokens for score_job, aligned with the active
    mode: Local -> selected city (or country/location); International ->
    selected international city if any (never home-country City); Restricted
    -> Preferred locations; All -> Preferred locations."""
    mode = (profile.get("apply_scope") or "all").strip().lower()
    if mode == "local":
        city = _place_tokens(profile.get("restrict_city", "") or "")
        if city:
            return city
        out = []
        for key in ("restrict_country", "home_country", "location", "locations_pref"):
            for t in _place_tokens(profile.get(key, "") or ""):
                if t not in out:
                    out.append(t)
        return out
    if mode == "international":
        return _place_tokens(profile.get("restrict_city", "") or "")
    if mode == "restricted":
        return _restrict_tokens(profile)
    raw = profile.get("locations_pref") or profile.get("restrict_city") or ""
    return _place_tokens(raw)


def _restrict_tokens(profile):
    """Places a Restricted/City-local listing must mention: explicit
    restrict_city (narrowest), else restrict_country, else Preferred
    locations, else the home country."""
    city = _place_tokens(profile.get("restrict_city", "") or "")
    if city:
        return city
    country = _place_tokens(profile.get("restrict_country", "") or "")
    if country:
        return country
    toks = _place_tokens(profile.get("locations_pref", "") or "")
    if not toks and (profile.get("home_country") or "").strip():
        toks = [(profile.get("home_country") or "").strip().lower()]
    return toks

def _restrict_verdict(job, profile):
    """Restricted mode: keep only listings whose stated place mentions one of
    the user's country/city tokens. Worldwide-remote and unplaced listings do
    NOT pass — that is the point of restricting (they go to All/Local modes)."""
    toks = _restrict_tokens(profile)
    if not toks:
        return False, True, "Restricted mode is on but no country/city is set — add Preferred locations (e.g. Nairobi, Kenya) in My Profile"
    primary = " ".join([job.get("location", "") or "", job.get("arrangement", "") or "",
                        job.get("title", "") or ""]).lower()
    for t in toks:
        if _contains_token(primary, t):
            return True, False, f"Restricted mode: listing location includes {t.title()} — passes"
    # A restrict token naming a COUNTRY (e.g. "Kenya" in "Nairobi, Kenya")
    # also passes listings in any known town/city of that country — boards
    # usually print only the town ("Mombasa", "Thika"), never "Kenya".
    # A city-only restriction ("Nairobi") does NOT widen this way.
    _pmap = _place_map()
    _allowed = {t.lower() for t in toks if t.lower() in _pmap}
    if _allowed:
        _words_primary = set(re.findall(r"[a-zà-ÿ]+", primary))
        for _w in _words_primary:
            _ctry = (_TOKEN_INDEX or {}).get(_w)
            if _ctry in _allowed:
                return True, False, f"Restricted mode: listing is in {_ctry.title()} — passes"
        for _tok, _ctry in _MULTI_TOKENS:
            if _ctry in _allowed and _tok in primary:
                return True, False, f"Restricted mode: listing is in {_ctry.title()} — passes"
    label = ", ".join(t.title() for t in toks)
    return False, True, f"Restricted mode: listing location does not include {label} — excluded"

def scope_verdict(job_scope, profile, job=None):
    """(passes, is_hard_fail, note). Worldwide/unknown pass both pure scopes.
    Restricted mode needs the job text (country/city tokens), so score_job
    passes the job in; without it, fall back to the coarse classification."""
    mode = (profile.get("apply_scope") or "all").lower()
    home = _home_country_key(profile)
    if mode == "all": return True, False, ""
    if mode == "restricted":
        if job is not None: return _restrict_verdict(job, profile)
        toks = _restrict_tokens(profile)
        if not toks:
            return False, True, "Restricted mode is on but no country/city is set — add Preferred locations (e.g. Nairobi, Kenya) in My Profile"
        if job_scope == "local":
            return True, False, f"Restricted mode ({', '.join(t.title() for t in toks)}): local listing — passes"
        return False, True, f"Restricted mode ({', '.join(t.title() for t in toks)}): not a local listing — excluded"
    if mode == "local":
        if not home: return False, True, "Local scope is on but your home country isn't set - add it in My Profile"
        city_toks = _place_tokens(profile.get("restrict_city", "") or "")
        if city_toks and job is not None:
            # The selected city is the local search target: a match passes even
            # if the board omitted the country (or used a town outside the
            # built-in country aliases); any other town/abroad is excluded.
            if not _city_matches_job(job, city_toks):
                label = ", ".join(t.title() for t in city_toks)
                return False, True, f"Local mode ({label}): listing location does not include your selected city - excluded"
            label = ", ".join(t.title() for t in city_toks)
            return True, False, f"Local mode ({label}): city matches - passes"
        if job_scope == "international": return False, True, f"Outside Local scope - this job is international (outside {home.title()})"
        return True, False, f"Local scope: job is {job_scope} - passes"
    if mode == "international":
        if job_scope == "local": return False, True, f"Outside International scope - this job is in your home country ({home.title()})"
        city_toks = _place_tokens(profile.get("restrict_city", "") or "")
        if city_toks and job is not None:
            if not _city_matches_job(job, city_toks):
                label = ", ".join(t.title() for t in city_toks)
                return False, True, f"International mode ({label}): listing location does not include your selected city - excluded"
            label = ", ".join(t.title() for t in city_toks)
            return True, False, f"International mode ({label}): city matches - passes"
        return True, False, f"International scope: job is {job_scope} - passes"
    return True, False, ""

def band_for(score):
    if score >= 85: return "Strong match"
    if score >= 70: return "Good match"
    if score >= 55: return "Review"
    return "Below threshold"

def score_job(profile, job):
    profile = profile or {}; job = job or {}
    job_text = " ".join([job.get("title",""), job.get("description",""), job.get("requirements","")])
    desc_l = job_text.lower()
    evidence, missing = [], []
    hard_fail = []

    # Skills (25)
    # Expand CV-dump segments into matchable skill phrases: a segment like
    # "Social work practice: Counseling" or "case support and community
    # development" must contribute its short phrases too, or verbatim
    # whole-phrase matching finds almost nothing for non-finance profiles.
    prof_skills = []
    _seen_skills = set()
    for _seg in re.split(r"[,;]", profile.get("skills", "")):
        _seg = _seg.strip()
        if not _seg:
            continue
        _parts = [_seg]
        if ":" in _seg:
            _parts.append(_seg.split(":", 1)[1].strip())
        _parts += [p.strip() for p in _seg.split(" and ") if p.strip()]
        for _p in _parts:
            _k = _p.lower()
            if _p and _k not in _seen_skills:
                _seen_skills.add(_k); prof_skills.append(_p)
    skill_hits = [s for s in prof_skills if _skill_present(s, desc_l)]
    job_skills = [s for s in KNOWN_SKILLS if _skill_present(s, desc_l)]
    missing_skills = [s for s in job_skills if not profile_covers_skill(s, profile)]
    if prof_skills:
        # Blend profile-list coverage with coverage of the job's own known
        # skills — a long profile list alone shouldn't dilute a role whose
        # every required skill the candidate demonstrably has.
        _ratio = len(skill_hits) / max(1, len(prof_skills))
        _job_hits = []
        if job_skills:
            _job_hits = [s for s in job_skills if profile_covers_skill(s, profile)]
            skills_pts = 25 * (0.35 * _ratio + 0.65 * (len(_job_hits) / max(1, len(job_skills))))
        else:
            skills_pts = 25 * _ratio
        # If the job mentions none of your skills, that's a signal, not neutral-perfect:
        if not skill_hits and job_skills and not _job_hits: skills_pts = 4
        elif skill_hits: evidence.append(f"Skills overlap: {', '.join(skill_hits[:6])}")
    else:
        skills_pts = 8; missing.append("Add skills to your profile to score skills properly")
    if missing_skills: missing.append(f"Job asks for skills not in your profile: {', '.join(missing_skills[:5])}")
    skills_pts = min(25, skills_pts)

    # Experience (20)
    need_y = _required_years(job_text); have_y = _years(profile.get("experience","") + " " + profile.get("summary","") + " " + (profile.get("cv_text") or ""))
    try: _maxy = int(re.sub(r"[^0-9]", "", profile.get("max_years_exp", "") or "") or 0) or None
    except Exception: _maxy = None
    if _maxy and need_y is not None and need_y > _maxy + 2:
        hard_fail.append(f"Role asks for about {need_y}+ years — above your {_maxy}-year experience limit")
    elif _maxy and need_y is not None and need_y > _maxy:
        # Stretch band (maxy+1 .. maxy+2): common "3-5 years" idealised ads for
        # a 1-3y candidate — penalise via experience points, never hard-cap.
        missing.append(f"Listing asks ~{need_y}+ years, above your {_maxy}-year experience limit (stretch role)")
    _closing = (job.get("closing_at") or "")[:10]
    if _closing and re.fullmatch(r"20\d\d-\d\d-\d\d", _closing or "") and _closing < datetime.date.today().isoformat():
        hard_fail.append(f"Application deadline {_closing} has passed")
    if need_y is None:
        exp_pts = 12
    elif have_y is None:
        exp_pts = 8; missing.append(f"Listing mentions {need_y}+ years — add your experience years to verify")
    elif have_y >= need_y:
        exp_pts = 20; evidence.append(f"Experience ({have_y}y) meets the {need_y}y mentioned")
    else:
        exp_pts = 20 * have_y / max(1, need_y); missing.append(f"Listing mentions {need_y}+ years; profile shows {have_y}y")
    seniority = any(w in (job.get("title","").lower()) for w in ["senior","lead","manager","principal"])
    if seniority and _has((profile.get("experience","")+" "+profile.get("summary","")).lower(), ""):
        pass

    # Education (15)
    edu_words = ["degree","bachelor","master","phd","diploma","certificate"]
    need_edu = [w for w in edu_words if _has(desc_l, w)]
    if not need_edu:
        edu_pts = 9
    elif _has(profile.get("education","").lower(), "") and any(_has(profile.get("education","").lower(), w) or _has(profile.get("education","").lower(), "university") or _has(profile.get("education","").lower(), "college") for w in need_edu):
        edu_pts = 15; evidence.append("Education on file matches a qualification mentioned in the listing")
    elif profile.get("education"):
        edu_pts = 10; evidence.append("Education listed on your profile — review exact requirement")
    else:
        edu_pts = 3; missing.append("Listing mentions a qualification — add your education to verify")

    # Role alignment (15) — phrase/significant-word based. Generic seniority
    # words (junior/senior/officer/assistant...) alone must NOT score full
    # marks, or "Junior & Senior School Music Teacher" would match a
    # "Junior Accountant" target. Full marks need a target phrase in the
    # title; significant-word overlap (accountant, finance, treasury...) in
    # the title scores partial; text-only overlap scores less.
    _GENERIC_ROLE = {"junior","senior","assistant","associate","officer","manager","lead","principal",
                     "executive","clerk","trainee","head","chief","staff","team","global","international",
                     "general","deputy","the","and","of","control","sales","customer","client",
                     "support","service","services","operations","processing","specialist",
                     "administrator","administration","merchant","digital","back","office",
                     "branch","corporate","analyst","reporting","monitoring"}
    _phrases = [re.sub(r"\s+", " ", s.strip().lower().replace("-", " "))
                for s in re.split(r"[,;]", profile.get("target_titles", "")) if s.strip()]
    # Hunting expands the profile titles into a cluster (Accounts Clerk,
    # Audit Assistant, ...); scoring must credit the same cluster or hunted
    # jobs can never pass the role gate.
    try:
        from .discovery import hunt_terms as _hunt_terms
        for _ht in _hunt_terms(profile):
            _hp = re.sub(r"\s+", " ", (_ht or "").strip().lower().replace("-", " "))
            if _hp and _hp not in _phrases:
                _phrases.append(_hp)
    except Exception:
        pass
    _title_l = re.sub(r"\s+", " ", (job.get("title", "") or "").lower().replace("-", " "))
    _title_words = {_role_stem(w) for w in _words(job.get("title", ""))}
    _sig_targets = set()
    for _ph in _phrases:
        _sig_targets |= {_role_stem(w) for w in _words(_ph) if len(w) > 2 and w not in _GENERIC_ROLE}
    if not _phrases:
        role_pts = 7; missing.append("Add target job titles to score role alignment")
    elif any(re.search(r"(?<![a-z])" + re.escape(_ph) + r"(?![a-z])", _title_l) for _ph in _phrases):
        role_pts = 15; evidence.append("Role title aligns with your target titles")
    elif any(len(_ph.split()) >= 2 and re.match(re.escape(" ".join(_ph.split()[:2])) + r"(?![a-z])", _title_l) for _ph in _phrases):
        role_pts = 12; evidence.append("Role title aligns with your target titles")
    elif _sig_targets & _title_words:
        role_pts = 9; evidence.append("Role title shares your target keywords")
    elif _sig_targets & {_role_stem(w) for w in _words(job_text)}:
        role_pts = 6; missing.append("Target keywords appear in the text but not the job title")
    else:
        role_pts = 3; missing.append("Role text does not overlap your target titles")

    # Location / eligibility (10) — hard constraint for remote-only
    remote_pref = (profile.get("remote_pref") or "").lower()
    loc_text = ((job.get("location","") + " " + job.get("arrangement","")).lower())
    loc_pts = 6 if loc_text else 5
    if "remote only" in remote_pref:
        if "remote" in loc_text: loc_pts = 10; evidence.append("Remote arrangement matches your preference")
        elif loc_text.strip(): loc_pts = 0; hard_fail.append("You set Remote only, but this listing looks on-site/location-bound")
    elif _has(loc_text, "remote"): loc_pts = 10
    wanted_loc = _wanted_places(profile)
    if wanted_loc and any(_has(loc_text, w) for w in wanted_loc):
        loc_pts = 10; evidence.append("Location matches your preferred locations")
    elif wanted_loc and loc_text and "remote" not in loc_text:
        missing.append("Location is not in your preferred locations")

    # Salary (10) — hard fail if disclosed max < minimum
    sal_pts = 5
    min_sal = None
    try: min_sal = int(re.sub(r"[^0-9]", "", profile.get("min_salary","")) or 0) or None
    except Exception: pass
    vals = _money(job.get("salary","") + " " + job_text)
    if min_sal and vals:
        if max(vals) >= min_sal: sal_pts = 10; evidence.append("Disclosed salary can meet your minimum")
        else: sal_pts = 0; hard_fail.append("Disclosed salary appears below your minimum")
    elif not profile.get("min_salary"):
        sal_pts = 5

    # Other (5) + exclusions hard fail
    other_pts = 3
    excl = [s.strip().lower() for s in re.split(r"[,;\n]", profile.get("exclusions","")) if s.strip()]
    hits = [e for e in excl if _has((job.get("title","")+" "+job.get("company","")).lower(), e)]
    if hits:
        hard_fail.append(f"Matches your exclusion: {', '.join(hits)}"); other_pts = 0

    # Local / International / All scope (hard constraint when a pure scope is on)
    job_scope = classify_scope(job, profile)
    _passes, _hard, _note = scope_verdict(job_scope, profile, job)
    if _note: evidence.append(_note) if _passes else hard_fail.append(_note)
    if _hard: loc_pts = 0

    total = round(skills_pts + exp_pts + edu_pts + role_pts + loc_pts + sal_pts + other_pts)
    if hard_fail: total = min(total, 54)
    band = band_for(total)
    rec = "exclude" if hard_fail or total < 55 else ("eligible" if total >= 70 else "review")
    if hard_fail: evidence.append("Hard constraint: " + "; ".join(hard_fail))
    if not evidence: evidence.append("Limited overlap detected — review the listing details")
    return {"score": total, "band": band, "recommendation": rec, "scope": job_scope,
            "explanation": evidence, "missing": missing,
            "components": {"skills": round(skills_pts), "experience": round(exp_pts),
                           "education": round(edu_pts), "role": round(role_pts),
                           "location": round(loc_pts), "salary": round(sal_pts), "other": round(other_pts)}}
