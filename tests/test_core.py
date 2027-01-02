"""Core checks — run: python tests/test_core.py  (no pytest needed)"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["JOBPILOT_NO_CLOUD_GUARD"] = "1"  # test scans must not obey this machine's real GitHub schedule state
os.environ["JOBPILOT_NO_GIT_UPDATE"] = "1"   # keep updater tests hermetic (no real git ls-remote/fetch)

# isolate DB in a temp dir by monkeypatching db paths before connect
from jobpilot import db
tmp = Path(tempfile.mkdtemp())
db.DATA_DIR = tmp; db.DB_PATH = tmp / "t.db"; db.VAULT_DIR = tmp / "vault"; db.GENERATED_DIR = tmp / "gen"
db._conn = None
db.connect()

from jobpilot.matching import score_job
from jobpilot.discovery import find_apply_email, strip_html
from jobpilot.generator import generate
from jobpilot.documents import extract, suggest_profile_fields

profile = {"full_name":"Jane Doe","email":"jane@example.com","phone":"+254700000000",
  "location":"Nairobi","summary":"Accountant with 4 years experience","skills":"Excel, QuickBooks, Accounting",
  "education":"BCom degree, University of Nairobi","experience":"4 years accountant",
  "certifications":"CPA Part II","availability":"Immediate","target_titles":"Accountant, Finance Officer",
  "locations_pref":"Nairobi, Remote","remote_pref":"Remote or hybrid","min_salary":"5000","exclusions":""}

job = {"title":"Accountant","company":"Acme Ltd","description":"We need an accountant with Excel and QuickBooks. Bachelor degree required. 3 years experience. Salary $6,000 - $8,000 per month. Remote friendly.",
  "location":"Remote","arrangement":"Remote","salary":"$6,000 - $8,000","requirements":"Excel QuickBooks"}
r = score_job(profile, job)
assert r["score"] >= 70, r
assert r["recommendation"] == "eligible", r

# Local / International / All scope classification
from jobpilot.matching import classify_scope
ke = dict(profile, home_country="Kenya", apply_scope="local")
assert classify_scope({"location":"Nairobi, Kenya","arrangement":"On-site"}, ke) == "local"
assert classify_scope({"location":"London, UK","arrangement":"Hybrid"}, ke) == "international"
assert classify_scope({"location":"Worldwide","arrangement":"Remote"}, ke) == "worldwide"
assert classify_scope({"location":"Europe","arrangement":"Remote"}, ke) == "international"
assert classify_scope({"location":"Africa","arrangement":"Remote"}, ke) == "local"
assert classify_scope({"location":"UK Only","arrangement":"Remote"}, ke) == "international"
assert classify_scope({"location":"US Only","arrangement":"Remote"}, ke) == "international"
assert classify_scope({"location":"Asia","arrangement":"Remote"}, ke) == "international"
assert classify_scope({"location":"Remote job","arrangement":"Remote",
                       "description":"Job Title: Engineer Location: EU (Remote) Who You'll Work For: Acme"}, ke) == "international"
assert classify_scope({"location":"Remote","arrangement":"Remote",
                       "description":"This role is UK Only for tax reasons."}, ke) == "international"
assert classify_scope({"title":"Senior Data Engineer - Berlin","location":"Homeoffice","arrangement":"Remote"}, ke) == "international"
assert classify_scope({"title":"Sales Engineer (Germany)","location":"Remote","arrangement":"Remote"}, ke) == "international"
assert classify_scope({"title":"Engineer","location":"Böblingen Headquarter","arrangement":"Hybrid"}, ke) == "international"
assert classify_scope({"title":"Lead Engineer - Customer Engineering","location":"Remote","arrangement":"Remote"}, ke) == "unknown"
assert classify_scope({"title":"Engineer","location":"U.S.","arrangement":"Remote"}, ke) == "international"
assert classify_scope({"title":"Engineer","location":"Homeoffice","arrangement":"Remote",
                       "description":"Wir suchen für unser Team eine Person mit Erfahrung und Freude an der Arbeit im Homeoffice."}, ke) == "international"
de_home = dict(profile, home_country="Germany", apply_scope="local")
assert classify_scope({"title":"Engineer","location":"Homeoffice","arrangement":"Remote",
                       "description":"Wir suchen für unser Team eine Person mit Erfahrung."}, de_home) == "local"
loc_job = dict(job, location="Nairobi, Kenya", arrangement="On-site")
intl_job = dict(job, location="London, UK", arrangement="Hybrid")
assert score_job(ke, loc_job)["recommendation"] != "exclude"
r_intl_localmode = score_job(ke, intl_job)
assert r_intl_localmode["scope"] == "international" and r_intl_localmode["recommendation"] == "exclude", r_intl_localmode
ke_intl = dict(profile, home_country="Kenya", apply_scope="international")
assert score_job(ke_intl, loc_job)["recommendation"] == "exclude"
assert score_job(ke_intl, intl_job)["recommendation"] != "exclude"
allp = dict(profile, home_country="Kenya", apply_scope="all")
assert score_job(allp, intl_job)["recommendation"] != "exclude"

# Restricted mode: only listings naming the user's country/city survive —
# worldwide-remote and unplaced listings are excluded (unlike Local mode)
restricted = dict(profile, home_country="Kenya", apply_scope="restricted", locations_pref="Nairobi, Kenya")
assert score_job(restricted, loc_job)["recommendation"] != "exclude"          # Nairobi, Kenya listed
assert score_job(restricted, dict(job, location="Kenya (Remote)"))["recommendation"] != "exclude"  # country token
assert score_job(restricted, intl_job)["recommendation"] == "exclude"         # London
assert score_job(restricted, job)["recommendation"] == "exclude"              # plain "Remote" (worldwide) — no place
city_only = dict(profile, home_country="Kenya", apply_scope="restricted", locations_pref="Nairobi")
assert score_job(city_only, loc_job)["recommendation"] != "exclude"           # city listed
assert score_job(city_only, dict(job, location="Mombasa, Kenya"))["recommendation"] == "exclude"  # wrong city, country alone not enough
no_places = dict(profile, home_country="Kenya", apply_scope="restricted", locations_pref="")
assert score_job(no_places, loc_job)["recommendation"] != "exclude"           # falls back to home country
from jobpilot.matching import _years as _yrs
assert _yrs("over 1+ year in accounts payable") == 1
assert _yrs("Treasury Accountant (Jul 2025-Jul 2026), Accounts Assistant (Feb-Jun 2025)") == 1.3  # 12 + 4 months
assert _yrs("no dates or years stated") is None
from jobpilot.matching import _required_years as _reqy
assert _reqy("2-4 years experience") == 2 and _reqy("10+ years in finance") == 10
assert _reqy("at least 5 years required") == 5 and _reqy("no requirement stated") is None
# spelled-out / parenthesised years are real requirements (the OB/GYN posting
# said "three (3) years" and used to read as no years stated at all)
assert _reqy("at least three (3) years of experience") == 3
assert _reqy("five years in a similar role") == 5 and _reqy("a year of experience") == 1
assert (_yrs("Accountant five years experience") or 0) == 5
assert (_yrs("Analyst 03/2021 - 06/2023") or 0) == 2.2  # numeric MM/YYYY range = 27 months
assert (_yrs("Nurse, Jan 2021 - Present") or 0) >= 5.0  # open-ended role counts to today
assert db.DEFAULT_SETTINGS["skills_coverage_pct"] == "60"  # seeded percentage default
_capped_prof = dict(profile, max_years_exp="3")
_r10 = score_job(_capped_prof, dict(job, description=job["description"] + " Requirements: 10+ years of experience."))
assert _r10["recommendation"] == "exclude" and any("experience limit" in e for e in _r10["explanation"]), _r10
_r24 = score_job(_capped_prof, dict(job, description=job["description"] + " Requirements: 2-4 years of experience."))
assert not any("experience limit" in e for e in _r24["explanation"]), _r24

bad = dict(job, title="Accountant", description="Excel role, salary $1,000", salary="$1,000")
r2 = score_job(profile, bad)
assert r2["score"] < 70, r2  # salary hard constraint caps it

assert find_apply_email("Please send your CV to careers@acme.com to apply") == "careers@acme.com"
assert find_apply_email("Contact noreply@acme.com or visit our site") == ""
assert strip_html("<p>Hello <b>World</b></p>") == "Hello World"

# MyJobMag parser: real listing-card structure (title at Company, excerpt,
# town location link, day+month date) + fetcher dedupe/fault tolerance
from jobpilot import discovery as _disc
_mj_html = """
<ul class="job-list">
 <li class="job-list-li"><ul>
  <li class="job-info"><ul>
   <li class="mag-b"><h2><a href="/job/accountant-adept-systems-4">Accountant at Adept Systems</a></h2></li>
   <li class="job-desc">The Accountant will maintain financial records and reconciliations.</li>
   <li class="job-item"><ul><li id="job-date">17 December <span><a href='/jobs-location/thika'>Thika</a></span></li></ul></li>
  </ul></li></ul></li>
 <li class="job-list-li job-featured"><ul>
  <li class="job-info"><ul>
   <li class="mag-b"><h2><a href="/job/senior-accountant-britam">Senior Accountant at Britam</a></h2></li>
   <li class="job-desc">Lead payables and statutory reporting.</li>
   <li class="job-item"><ul><li id="job-date">3 January <span><a href="/jobs-location/nairobi">Nairobi</a></span></li></ul></li>
  </ul></li></ul></li>
</ul>"""
_mj = _disc.parse_myjobmag(_mj_html)
assert len(_mj) == 2, _mj
assert _mj[0]["title"] == "Accountant" and _mj[0]["company"] == "Adept Systems", _mj[0]
assert _mj[0]["url"] == "https://www.myjobmag.co.ke/job/accountant-adept-systems-4" and _mj[0]["source"] == "MyJobMag"
assert _mj[0]["location"] == "Thika" and _mj[0]["published_at"].endswith("-12-17"), _mj[0]
assert _mj[1]["location"] == "Nairobi" and "reconciliations" in _mj[0]["description"]
_orig_mj_fetch = _disc._fetch_html
_disc._fetch_html = lambda url, timeout=20: (_mj_html if "accountant" in url else (_ for _ in ()).throw(OSError("blocked")))
try:
    _mj_all = _disc.fetch_myjobmag()
    assert len(_mj_all) == 2, _mj_all  # deduped across pages; failing pages tolerated
finally:
    _disc._fetch_html = _orig_mj_fetch

# BrighterMonday / JobWebKenya / company-career parsers (observed card markup)
_bm_html = """
<h3 id="job-1206226-title"><a href="https://www.brightermonday.co.ke/listings/rental-property-accountant-9k95jw" title="Rental Property Accountant">Rental Property Accountant</a></h3>
<p><span class="truncate text-text-secondary">Hebatullah Bros LTD</span></p>
<div>New (posted Today) Accounting, auditing &amp; finance - The Rental Property Accountant manages rental accounts and reconciliations. Nairobi KSh 80,000</div>"""
_bm = _disc.parse_brightermonday(_bm_html)
assert len(_bm) == 1 and _bm[0]["title"] == "Rental Property Accountant" and _bm[0]["company"] == "Hebatullah Bros LTD", _bm
assert _bm[0]["location"] == "Nairobi" and _bm[0]["salary"] == "KSh 80,000" and "Rental Property Accountant manages" in _bm[0]["description"], _bm
import datetime as _dtmod
assert _bm[0]["published_at"] == _dtmod.date.today().isoformat(), _bm
_jwk_html = """
<li class="job job-featured"><div id="titlo"><strong><a href="https://jobwebkenya.com/jobs/accountant-acme/">Accountant – Acme Ltd</a></strong></div>
<div id="type-tag"><span class="jtype full-time">Full-Time</span></div>
<div id="exc">Acme needs an accountant for payables and reconciliations.</div>
<div id="location"><strong>Location:</strong> Kenya </div>
<div id="date"><span class="year"> 16/Dec/2026</span></div></li>"""
_jwk = _disc.parse_jobwebkenya(_jwk_html)
assert len(_jwk) == 1 and _jwk[0]["title"] == "Accountant" and _jwk[0]["company"] == "Acme Ltd", _jwk
assert _jwk[0]["location"] == "Kenya" and _jwk[0]["published_at"] == "2026-12-16" and _jwk[0]["arrangement"] == "Full-Time", _jwk
_cp_html = """
<html><head><title>Careers at Example Bank</title></head><body><ul>
<li><a href="/careers/login">Login to portal</a></li>
<li><a href="/jobs/treasury-accountant-123">Treasury Accountant - Nairobi office</a> Location: Nairobi, Kenya</li>
<li><a href="https://example.com/vacancies/payables-officer">Payables Officer vacancy</a></li>
</ul></body></html>"""
_cp = _disc.parse_career_page(_cp_html, "https://example.com/careers")
assert [j["title"] for j in _cp] == ["Treasury Accountant - Nairobi office", "Payables Officer vacancy"], _cp
assert _cp[0]["company"] == "Example" and _cp[0]["location"] == "Nairobi, Kenya", _cp

gen = generate(profile, job, ["Jane_CV.pdf"])
assert "Jane Doe" in gen["subject"] and "Accountant" in gen["body"]
assert "jane@example.com" not in gen["body"] and gen["body"].rstrip().endswith("Thank you for your consideration.")  # no sign-off block in emails
assert "Jane Doe" in gen["cover_letter"]  # cover letters keep their sign-off
assert "Recent highlights:" in gen["body"] and "•" in gen["body"] and gen["body"].count("\n\n") >= 3  # structured paragraphs + bullets
assert "Relevant skills:" in gen["body"] and "Education:" in gen["body"]
_long_exp = ("Managed accounts payable and reconciliations across many branches and offices. " * 12) + "Reduced processing time by 40% through automation of bank statements."
_gen2 = generate(dict(profile, experience=_long_exp), job, [])
assert "Reduced processing time by 40% through automation of bank statements." in _gen2["body"]  # complete metric sentence survives
assert "branches and offices. Managed accounts payable and reconciliations across many branches" not in _gen2["body"]  # no dumped-CV wall / mid-word cuts
assert "…branches and offices. Managed" not in _gen2["body"] and len(_gen2["body"]) < 2500
_rich_prof = dict(profile, experience=_long_exp + " Reduced processing time by 40% through automation.")
assert len(generate(_rich_prof, job, [], style="short")["body"]) < len(generate(_rich_prof, job, [])["body"]) < len(generate(_rich_prof, job, [], style="detailed")["body"])
from jobpilot.llm import _strip_signoff as _llm_strip
assert _llm_strip("Dear team,\nPlease consider me.\n\nKind regards,\nJane Doe\njane@example.com\n+254700000000", profile).endswith("Please consider me.\n")
assert _llm_strip("Dear team,\nPlease consider me.\nJane Doe\njane@example.com", profile).endswith("Please consider me.\n")
assert "QuickBooks" in gen["body"]
# blank fields are omitted, never invented
gen2 = generate({}, {"title":"Clerk","company":"X"}, [])
assert "Please refer to my attached CV" in gen2["body"]
# Placeholder AI drafts ("..." echoed from the JSON schema) are rejected so
# the local template is used instead of sending a signature-only email.
from jobpilot.generator import draft_is_complete as _draft_ok, _clip_words as _clipw
assert _draft_ok(gen) and _draft_ok(gen2)
assert not _draft_ok({"subject": "...", "body": "...\n", "cover_letter": "..."})
assert not _draft_ok({"subject": "Application for Accountant", "body": "Dear Hiring Team,", "cover_letter": "..."})
assert "…" not in _clipw("Reduced processing time by 40% through automation of bank statements " * 4, 120)
# A real duty sentence (the one that used to be cut at "at…") stays whole.
_duty_full = ("Strengthened reporting, internal controls, audit support, and process automation, "
              "reducing bank statement processing time by at least 10% and operational costs by at least 20%.")
assert _duty_full in generate(dict(profile, experience="Financial Controls: " + _duty_full), job, [])["body"]
import jobpilot.llm as _llmmod
_ocfg, _ochat = _llmmod.configured_for, _llmmod.chat_auto
_llmmod.configured_for = lambda s, a: True
_llmmod.chat_auto = lambda *a, **k: ('{"subject": "...", "body": "...", "cover_letter": "..."}', {"model": "free-router"})
try:
    assert _llmmod.generate_application({}, profile, job, []) is None
    # Unparseable AI prose must return None (not AttributeError on None.get)
    _llmmod.chat_auto = lambda *a, **k: ("Sorry, I cannot return JSON today.", {"model": "free-router"})
    assert _llmmod.generate_application({}, profile, job, []) is None
    from jobpilot import agent as _agent_llm
    _fb = _agent_llm._generate_smart({}, profile, job, [])
    assert isinstance(_fb, dict) and _fb.get("subject") and _fb.get("body")
finally:
    _llmmod.configured_for, _llmmod.chat_auto = _ocfg, _ochat

# Per-job tailoring (v1.1.30): local drafts vary by job (seeded structure +
# job-ranked skills/highlights), blank companies never print "your company",
# and the AI generator retries at higher temperature with anti-copy samples.
_ga = generate(profile, {"title": "Accountant", "company": "Acme Ltd",
                         "description": "We need an accountant with Excel and QuickBooks. Bachelor degree required."}, [])
_gb = generate(profile, {"title": "Finance Officer", "company": "Bank of Examples",
                         "description": "Payroll and taxation role requiring payroll processing and statutory reporting."}, [])
assert _ga["body"] != _gb["body"], (_ga["body"][:200], _gb["body"][:200])
assert "your company" not in generate(profile, {"title": "Clerk"}, [])["body"]
assert "Anonymous" not in generate(profile, {"title": "Clerk", "company": "Anonymous employer"}, [])["body"]
# Portfolio link: a confirmed portfolio_url rides in the email body AND the
# cover letter; unset, it is omitted (never invented).
_pf_url = "https://amos-cheloti-portfolio.pages.dev"
_genpf = generate(dict(profile, portfolio_url=_pf_url), job, ["Jane_CV.pdf"])
assert _pf_url in _genpf["body"] and _pf_url in _genpf["cover_letter"], _genpf
assert _pf_url not in gen["body"]
# The built-in CV parser extracts the header "Portfolio:" line.
_sugpf = suggest_profile_fields(
    "CHELOTI AMOS\nP.O BOX 57186-00200, Nairobi\nTel: +254 740791003\n"
    "Email: chelotiamos9@gmail.com\nPortfolio: https://amos-cheloti-portfolio.pages.dev\n"
    "LinkedIn: linkedin.com/in/amos-cheloti-52a9b919a\n\nCAREER PROFILE SUMMARY\n"
    "Accountant with experience in treasury operations and reconciliations.")
assert _sugpf.get("portfolio_url") == _pf_url, _sugpf
_gp = dict(profile, skills="Excel, Payroll, Python")
_gpay = generate(_gp, {"title": "Payroll Officer", "company": "Acme",
                       "description": "Payroll processing, payslips and statutory payroll duties."}, [])
_skills_line = [l for l in _gpay["body"].splitlines() if l.startswith("Relevant skills:")][0]
assert _skills_line.startswith("Relevant skills: Payroll,"), _skills_line
_valid_body = ("Dear Hiring Team, I apply for the Accountant role with experience in accounts payable, "
               "bank reconciliations and financial reporting at Fargo Group Kenya across many branches, "
               "processing supplier payments and month-end reconciliations for over twenty clients. "
               "My background includes statutory compliance, invoice verification and treasury operations "
               "supporting high monthly transaction volumes. "
               "I would welcome an interview to discuss your requirements in more detail.")
_calls = []
def _mock_chat2(*a, **k):
    _calls.append((a, k))
    if len(_calls) == 1:
        return ('{"subject": "...", "body": "...", "cover_letter": "..."}', {"model": "mock"})
    return (json.dumps({"subject": "Application for Accountant", "body": _valid_body,
                        "cover_letter": _valid_body}), {"model": "mock"})
_llmmod.configured_for = lambda s, a: True
_llmmod.chat_auto = _mock_chat2
try:
    _ai_gen = _llmmod.generate_application({}, profile, job, [], avoid_bodies=["PREV BODY SAMPLE"])
    assert _ai_gen and "accounts payable" in _ai_gen["body"], _ai_gen
    assert len(_calls) == 2 and _calls[0][1].get("temperature") == 0.55 \
        and _calls[1][1].get("temperature") == 0.7, _calls
    _payload_sent = json.loads(_calls[0][0][3])
    assert _payload_sent.get("previous_applications_do_not_copy") == ["PREV BODY SAMPLE"], _payload_sent
finally:
    _llmmod.configured_for, _llmmod.chat_auto = _ocfg, _ochat
# Repair regeneration (shared local+cloud path) must use the AI-tailored
# draft, not rebuild from the stock local template.
_llmmod.configured_for = lambda s, a: True
_llmmod.chat_auto = lambda *a, **k: (json.dumps(
    {"subject": "Application for Accountant - Jane Doe", "body": _valid_body,
     "cover_letter": _valid_body}), {"model": "mock"})
try:
    _rep, _repairs, _checks = _agent_llm.repair_application_draft(
        {"subject": "...", "body": "...", "cover_letter": "..."}, profile, job, "", (), ["CV.pdf"], method="email")
    assert "accounts payable" in _rep.get("body", "") and _repairs, (_rep, _repairs)
finally:
    _llmmod.configured_for, _llmmod.chat_auto = _ocfg, _ochat
# Cover-letter retry: an unusable cover_letter is re-asked from the NEXT model
# for a distinct complete letter — no code-appended signature block and no
# duplicated contact details (the email sign-off/contact stays the sender's
# configured signature at send time).
_cov_calls = []
def _mock_chat_cov(*a, **k):
    _cov_calls.append(k)
    if len(_cov_calls) == 1:
        return (json.dumps({"subject": "Application for Accountant - Jane Doe", "body": _valid_body,
                            "cover_letter": "..."}), {"model": "mock1"})
    return (json.dumps({"cover_letter": ("Jane Doe\njane@example.com · +254700000000\n\nDear Hiring Team,\n\n"
            "I apply for the Accountant role with experience in accounts payable, bank reconciliations "
            "and financial reporting across many branches and offices. I would welcome an interview.\n\n"
            "Kind regards,\nJane Doe\n")}), {"model": "mock2"})
_llmmod.configured_for = lambda s, a: True
_llmmod.chat_auto = _mock_chat_cov
try:
    _cov_gen = _llmmod.generate_application({}, profile, job, [])
    assert _cov_gen and "Kind regards" in _cov_gen["cover_letter"] \
        and _cov_gen["cover_letter"] != _cov_gen["body"], _cov_gen
    assert len(_cov_calls) == 2, _cov_calls
finally:
    _llmmod.configured_for, _llmmod.chat_auto = _ocfg, _ochat

# Portfolio link in AI drafts (v1.1.61): the prompt asks the model to weave
# the exact URL in creatively as evidence for the posting; the per-request
# instruction repeats it as mandatory. A draft that drops it is re-asked from
# the next model with an explicit note; if every model omits it, the exact
# URL is inserted before the closing instead of discarding the AI draft.
assert "weave that exact URL CREATIVELY" in _llmmod.GEN_SYSTEM
assert "never claim specific portfolio items" in _llmmod.GEN_SYSTEM
_pf_body2 = _valid_body.replace(
    "I would welcome an interview",
    f"Examples of my reconciliations work are collected at {_pf_url} for teams that wish to review them. I would welcome an interview")
assert _pf_url in _pf_body2 and _pf_body2 != _valid_body
_pf_ai_calls = []
def _mock_chat_pf(*a, **k):
    _pf_ai_calls.append((a, k))
    _b = _valid_body if len(_pf_ai_calls) == 1 else _pf_body2
    return (json.dumps({"subject": "Application for Accountant - Jane Doe", "body": _b,
                        "cover_letter": _b}), {"model": "mock"})
_llmmod.configured_for = lambda s, a: True
_llmmod.chat_auto = _mock_chat_pf
try:
    _pf_ai_gen = _llmmod.generate_application({}, dict(profile, portfolio_url=_pf_url), job, [])
    assert _pf_ai_gen and _pf_url in _pf_ai_gen["body"], _pf_ai_gen
    assert len(_pf_ai_calls) == 2, _pf_ai_calls
    assert _pf_url in _pf_ai_calls[0][0][2] and "MANDATORY" in _pf_ai_calls[0][0][2], _pf_ai_calls[0][0][2][-500:]
    assert "omitted the mandatory portfolio link" in _pf_ai_calls[1][0][2], _pf_ai_calls[1][0][2][-500:]
finally:
    _llmmod.configured_for, _llmmod.chat_auto = _ocfg, _ochat
_llmmod.configured_for = lambda s, a: True
_llmmod.chat_auto = lambda *a, **k: (json.dumps(
    {"subject": "Application for Accountant - Jane Doe", "body": _valid_body,
     "cover_letter": _valid_body}), {"model": "mock"})
try:
    _pf_ai_gen2 = _llmmod.generate_application({}, dict(profile, portfolio_url=_pf_url), job, [])
    assert _pf_ai_gen2 and _pf_url in _pf_ai_gen2["body"] and _pf_url in _pf_ai_gen2["cover_letter"], _pf_ai_gen2
    assert _llmmod._pf_present(_pf_ai_gen2["body"], _pf_url)
finally:
    _llmmod.configured_for, _llmmod.chat_auto = _ocfg, _ochat

# Relevance-led drafting (v1.1.31): a collections posting must lead with the
# loan/delinquency experience, not the treasury summary dump; and a generic
# AI draft that ignores it loses to the tailored local draft (guardrail).
_prof_coll = dict(profile,
    summary="Treasury Accountant with over 1+ year in accounts payable, payments processing, petty cash control, treasury operations, and reconciliations.",
    experience=("Treasury Accountant, Fargo Group Kenya, July 2025 to July 2026, Managed cash balances, payments, reconciliations, and liquidity planning across 21+ branches, supporting KES 20M+ in monthly transactions.; "
                "Junior CRO, Numida Technologies Kenya, September to November 2024, Conducted due diligence interviews and analyzed applicant financials.; "
                "Managed loan repayments and delinquencies for a portfolio of 8+ Million while collaborating with the Product team."))
_job_coll = {"title": "Loan and Collections Officers", "company": "Fortune Credit LTD", "location": "Nairobi",
             "description": "Loan and Collections Officers required. Responsibilities include loan recovery, collections of overdue accounts, negotiating repayment plans with customers in arrears, managing a loan portfolio and reducing delinquencies. Credit experience required."}
_gcoll = generate(_prof_coll, _job_coll, [])
assert "delinquen" in _gcoll["body"].lower(), _gcoll["body"]
assert _gcoll["body"].lower().index("delinquen") < _gcoll["body"].lower().index("cash balances"), _gcoll["body"]
assert "Treasury Accountant with over 1+ year" not in _gcoll["body"].split("\n\n")[1], _gcoll["body"][:400]
_saved_genapp = _llmmod.generate_application
_llmmod.configured_for = lambda s, a: True
_llmmod.generate_application = lambda *a, **k: {
    "subject": "Application for Loan and Collections Officers - Jane Doe",
    "body": ("Dear Hiring Team, I am writing to apply for the Loan and Collections Officers position. "
             "Treasury operations, accounts payable and reconciliations experience across many branches "
             "and offices with payments processing work. I would welcome the opportunity to discuss "
             "this role at interview. Thank you for your consideration."),
    "cover_letter": "Dear Hiring Team, I am writing to apply. Treasury operations experience. Kind regards, Jane Doe"}
try:
    _gs = _agent_llm._generate_smart({}, _prof_coll, _job_coll, [])
    assert "delinquen" in _gs["body"].lower(), _gs["body"][:400]
finally:
    _llmmod.configured_for, _llmmod.generate_application = _ocfg, _saved_genapp
# AI tailoring retry (v1.1.32): a generic AI draft is re-asked once with
# corrective guidance naming this posting's duties + the candidate's most
# relevant facts — and the re-drafted AI letter (not the local template) is
# what gets stored when the retry fits the posting.
_tailored_body = ("Dear Fortune Credit team, I apply for the Loan and Collections Officers role. "
    "Responsibilities include loan recovery and collections of overdue accounts, and I have "
    "managed loan repayments and delinquencies for a portfolio while negotiating repayment plans "
    "with customers in arrears and reducing delinquencies. Managing a loan portfolio, collections "
    "of overdue accounts and negotiating repayment plans are my recent daily work: loan recovery, "
    "credit follow-up with customers in arrears, and reducing delinquencies across the portfolio. "
    "I would welcome an interview to discuss loan recovery and collections at Fortune Credit.")
_tcalls2 = []
def _gen_seq(*a, **k):
    _tcalls2.append(k)
    if len(_tcalls2) == 1:
        return {"subject": "Application for Loan and Collections Officers - Jane Doe",
                "body": ("Dear Hiring Team, I am writing to apply for the Loan and Collections Officers position. "
                         "Treasury operations, accounts payable and reconciliations experience across many branches "
                         "and offices with payments processing work. I would welcome the opportunity to discuss "
                         "this role at interview. Thank you for your consideration."),
                "cover_letter": "Dear Hiring Team, I am writing to apply. Treasury operations experience. Kind regards, Jane Doe"}
    return {"subject": "Application for Loan and Collections Officers - Jane Doe",
            "body": _tailored_body, "cover_letter": _tailored_body}
_saved_gen2 = _llmmod.generate_application
_llmmod.configured_for = lambda s, a: True
_llmmod.generate_application = _gen_seq
try:
    _gs2 = _agent_llm._generate_smart({}, _prof_coll, _job_coll, [])
    assert "delinquen" in _gs2["body"].lower() and "loan recovery" in _gs2["body"].lower(), _gs2["body"][:400]
    assert len(_tcalls2) == 2 and "CORRECTION" in str(_tcalls2[1].get("extra_guidance") or ""), _tcalls2
finally:
    _llmmod.configured_for, _llmmod.generate_application = _ocfg, _saved_gen2
# Grounding guardrail: invented metrics (a % absent from confirmed facts) are
# re-asked with the unsupported tokens named; the grounded rewrite is used.
assert _agent_llm._unsupported_metrics(
    "cut time by 10% and ensured 100% accuracy",
    dict(profile, experience="cut processing by 10%")) == ["100%"]
_dirty_body = _tailored_body + " I reconciled all accounts ensuring 100% accuracy across every branch portfolio recovery."
_g3calls = []
def _gen_grounded(*a, **k):
    _g3calls.append(k)
    if len(_g3calls) == 1:
        return {"subject": "Application for Loan and Collections Officers - Jane Doe",
                "body": _dirty_body, "cover_letter": _tailored_body}
    return {"subject": "Application for Loan and Collections Officers - Jane Doe",
            "body": _tailored_body, "cover_letter": _tailored_body}
_saved_gen3 = _llmmod.generate_application
_llmmod.configured_for = lambda s, a: True
_llmmod.generate_application = _gen_grounded
try:
    _gs3 = _agent_llm._generate_smart({}, _prof_coll, _job_coll, [])
    assert "100%" not in _gs3["body"] and "delinquen" in _gs3["body"].lower(), _gs3["body"][:300]
    assert len(_g3calls) == 2 and "GROUNDING" in str(_g3calls[1].get("extra_guidance") or ""), _g3calls
finally:
    _llmmod.configured_for, _llmmod.generate_application = _ocfg, _saved_gen3
# Clipped highlights drop the role/date header and never end mid-sentence with "…".
_rich = dict(profile, experience=("Treasury Accountant, Fargo Group Kenya, July 2025 to July 2026, Treasury Operations: "
    "Managed cash balances across 21+ branches supporting KES 20M+ monthly transactions.; "
    "Accounts Assistant, Paradigm Ventures Ltd, February 2025 to June 2025, Managed supplier payments, "
    "reconciliations, and invoice verification for third-party travel suppliers for over 20 clients."))
_gen_rich = generate(_rich, job, ["CV.pdf"])
assert "…" not in _gen_rich["body"], _gen_rich["body"]
assert "Accounts Assistant, Paradigm Ventures" not in _gen_rich["body"]
assert "Please find my CV attached" in _gen_rich["body"]
# CV attachment resolution is covered at the end of this file (after all
# existing pipeline tests, since it inserts a vault document row).

text, status = extract("cv.txt", b"Jane Doe\njane@example.com\nSkills: Python, Excel\nBachelor degree")
sug = suggest_profile_fields(text)
assert sug.get("email") == "jane@example.com" and "Python" in sug.get("skills",""), sug

# section-aware built-in parser on a structured CV
cv2 = ("Mary Wanjiru\nNairobi, Kenya\nmary@test.com | +254711122233\n\n"
       "Professional Summary\nData analyst with 5 years of experience turning raw data into reports.\n\n"
       "Work Experience\nSenior Data Analyst at Acme Ltd, Nairobi\nBuilt dashboards and forecasts for finance team.\n\n"
       "Education\nBSc Statistics, University of Nairobi, 2019\n\n"
       "Skills\nPython, SQL, Power BI, Excel\nStream processing with Kafka\n\n"
       "Certifications\nPMP — Project Management Professional, 2023\n\n"
       "Languages\nEnglish, Swahili, French")
s2 = suggest_profile_fields(cv2)
assert s2.get("full_name") == "Mary Wanjiru", s2
assert "Data analyst" in s2.get("summary",""), s2
assert "Senior Data Analyst" in s2.get("experience",""), s2
assert "Statistics" in s2.get("education",""), s2
assert "Kafka" in s2.get("skills","") and "Power BI" in s2.get("skills",""), s2
assert "PMP" in s2.get("certifications",""), s2
assert "Swahili" in s2.get("languages",""), s2
assert s2.get("location") == "Nairobi, Kenya", s2

# real-world CV headers + PO BOX vs labelled phone (the executive-summary bug)
cv3 = ("CHELOTI AMOS\nP.O BOX 57186-00200, Nairobi\nTel: +254740791003\ncheloti@example.com\n\n"
       "CAREER PROFILE SUMMARY\nTreasury Accountant with experience in treasury operations and reconciliations.\n\n"
       "EDUCATION BACKGROUND\nBCom Finance, University, 2022\n\n"
       "KEY SKILLS AND COMPETENCIES ACQUIRED\nAccounts Payable – Processing supplier invoices and reconciling ledgers\nPayments Processing – Executing weekly payments\n\n"
       "WORK HISTORY\nTreasury Accountant\nFargo Group Kenya: July 2025 to July 2026\nManaged cash balances and bank reconciliations.\n\n"
       "TRAINING UNDERTAKEN\nExcel spreadsheet course")
s3 = suggest_profile_fields(cv3)
assert s3.get("phone") == "+254740791003", s3
assert "Treasury Accountant with experience" in s3.get("summary", ""), s3
assert "Accounts Payable" in s3.get("skills", "") and "Payments Processing" in s3.get("skills", ""), s3
assert "Managed cash balances" in s3.get("experience", "") and "Excel spreadsheet course" not in s3.get("experience", ""), s3

# Extensive CV analysis (v1.1.30): non-finance professions, open-ended and
# numeric date ranges, known certs, industries, availability, and a
# max-years cap approximated from the actual CV dates.
cv4 = ("Grace Achieng\nNairobi, Kenya\ngrace@test.com | +254700000001\n\n"
       "Professional Summary\nRegistered nurse with five years of experience in patient care and wound care.\n\n"
       "Work Experience\nSenior Nurse at City Hospital, Nairobi\nJan 2021 - Present\nPatient care, IV therapy, triage and clinical documentation.\n"
       "Staff Nurse at County Hospital\n03/2019 - 12/2020\nEmergency care, wound dressing and vital signs monitoring.\n\n"
       "Education\nBSc Nursing, University of Nairobi, 2018\n\n"
       "Skills\nPatient care (advanced), IV therapy, wound care, vital signs\n\n"
       "Certifications\nACLS certified, 2023\n\n"
       "Languages\nEnglish, Swahili\nAvailable immediately")
s4 = suggest_profile_fields(cv4)
assert "Patient care" in s4.get("skills", "") and "IV therapy" in s4.get("skills", ""), s4
assert "ACLS" in s4.get("certifications", ""), s4
assert "Swahili" in s4.get("languages", "") and "Healthcare" in s4.get("industries", ""), s4
assert "immediately" in s4.get("availability", "").lower(), s4
assert "City Hospital" in s4.get("experience", "") and "County Hospital" in s4.get("experience", ""), s4
# Jan2021-Present (~71mo) + Mar2019-Dec2020 (21mo) = ~7.7y -> ceil + 1 stretch = 9
assert 8 <= int(s4.get("max_years_exp", "0")) <= 11, s4
# word-boundary skill scan: "HR" must NOT be hallucinated from "through"
s4b = suggest_profile_fields("Peter Otieno\nNurse\nThrough triage and patient care, thorough documentation.")
assert "Hr" not in [t.strip() for t in s4b.get("skills", "").split(",")], s4b

# Setup gate (v1.1.30): no scan readiness before wizard/profile exist.
from jobpilot import agent as _agent_gate
_saved_prof = db.get_profile()
try:
    db.update_profile({"full_name": "", "skills": "", "target_titles": ""})
    assert _agent_gate._setup_ready() is False
finally:
    db.update_profile({"full_name": _saved_prof.get("full_name", ""),
                       "skills": _saved_prof.get("skills", ""),
                       "target_titles": _saved_prof.get("target_titles", "")})

# dedupe / duplicate-application safety at DB level
jid, is_new = db.upsert_job({"title":"Accountant","company":"Acme","url":"https://example.com/j/1?utm_source=x","source":"Remotive"})
jid2, is_new2 = db.upsert_job({"title":"Accountant","company":"Acme","url":"https://example.com/j/1","source":"Remotive"})
assert jid == jid2 and is_new and not is_new2

# mandatory email setup gate
from jobpilot.mailer import smtp_ready, smtp_missing
assert not smtp_ready({})
assert not smtp_ready({"smtp_host":"smtp.gmail.com","smtp_port":"587","smtp_user":"u@gmail.com"})
assert smtp_ready({"smtp_host":"smtp.gmail.com","smtp_port":"587","smtp_user":"u@gmail.com",
                     "smtp_pass":"app-pass","smtp_from":"u@gmail.com"})
assert "SMTP host" in smtp_missing({})

# AI layer: off by default, JSON parsing robust
from jobpilot import llm
assert not llm.configured({})
assert llm._parse_json_obj('```json {"body":"hi"} ```') == {"body": "hi"}
assert llm._parse_json_obj('prefix {"a":1} suffix') == {"a": 1}
assert llm._parse_json_obj("not json") is None
assert llm._parse_json_obj('thinking {not json} then {"a": 5}') == {"a": 5}  # reasoning prose before JSON
assert llm._parse_json_obj('draft {"a": 1} final answer {"a": 2}') == {"a": 2}  # last parseable span wins
assert llm._parse_json_obj('{"a": "} not the end"}') == {"a": "} not the end"}  # braces inside strings

# automatic delegation to available models (user only adds models)
from jobpilot import places as places_mod
assert llm.pick_model({}, "generation") is None
_pool = {"ai_models_pool": json.dumps([
    {"id": "a", "base_url": "https://api.openai.com/v1", "api_key": "k", "model": "gpt-4o-mini", "enabled": True},
    {"id": "b", "base_url": "https://api.openai.com/v1", "api_key": "k", "model": "gpt-4o", "enabled": True},
    {"id": "c", "base_url": "http://localhost:11434/v1", "api_key": "", "model": "llama3.1:8b", "enabled": True}])}
assert llm.pick_model(_pool, "generation")["model"] == "gpt-4o"          # strongest writing
assert llm.pick_model(_pool, "inbox")["model"] == "gpt-4o-mini"          # fastest classifier
assert llm.configured_for(_pool, "document")
_off = {"ai_models_pool": json.dumps([{"id": "a", "base_url": "https://x/v1", "api_key": "k", "model": "gpt-4o", "enabled": False}])}
assert not llm.configured_for(_off, "generation")                        # nothing available -> local rules
_legacy = {"ai_api_key": "k", "ai_model": "some-model", "ai_base_url": "https://api.example.com/v1"}
assert llm.get_pool(_legacy)[0]["id"] == "legacy" and llm.pick_model(_legacy, "inbox")["model"] == "some-model"
# Speed-first fallthrough ordering: free-router/slow entries rank LAST even
# when listed first; Groq/Gemini-class fast models answer first.
_speed_pool = {"ai_models_pool": json.dumps([
    {"id": "or", "base_url": "https://openrouter.ai/api/v1", "api_key": "k", "model": "openrouter/free", "enabled": True},
    {"id": "gq", "base_url": "https://api.groq.com/openai/v1", "api_key": "k", "model": "openai/gpt-oss-20b", "enabled": True},
    {"id": "gm", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "api_key": "k", "model": "gemini-3.5-flash-lite", "enabled": True}])}
_ranked_gen = [e["model"] for e in llm.rank_pool(_speed_pool, "generation")]
assert _ranked_gen[0] == "openai/gpt-oss-20b" and _ranked_gen[-1] == "openrouter/free", _ranked_gen
assert llm.rank_pool(_speed_pool, "document")[0]["model"] == "gemini-3.5-flash-lite"
# Seeded free presets (v1.1.31): verified IDs are preconfigured, appended
# for existing pools too (keyless = unconfigured until a key is pasted),
# and one pasted provider key propagates to same-host siblings on save.
_preset_ids = [p["id"] for p in llm.PRESETS]
assert {"preset-groq-120b", "preset-groq-qwen", "preset-or-glm",
        "preset-or-gemma", "preset-or-nemotron"} <= set(_preset_ids), _preset_ids
_gp2 = llm.get_pool({"ai_models_pool": json.dumps([
    {"id": "keep-me", "label": "OpenAI", "base_url": "https://api.openai.com/v1",
     "api_key": "sk-saved", "model": "gpt-4o-mini", "enabled": True}])})
_gp2_ids = [e["id"] for e in _gp2]
assert "preset-groq-120b" in _gp2_ids and not llm.entry_configured(
    [e for e in _gp2 if e["id"] == "preset-groq-120b"][0])
_propagated = llm.preserve_pool_keys(
    [{"id": "preset-groq-120b", "base_url": "https://api.groq.com/openai/v1",
      "model": "openai/gpt-oss-120b", "api_key": ""},
     {"id": "preset-openai", "base_url": "https://api.openai.com/v1",
      "model": "gpt-4o-mini", "api_key": ""}],
    {"ai_models_pool": json.dumps([{"id": "gq", "base_url": "https://api.groq.com/openai/v1",
                                    "api_key": "gsk-shared", "model": "openai/gpt-oss-20b", "enabled": True}])})
assert _propagated[0]["api_key"] == "gsk-shared" and _propagated[1]["api_key"] == "", _propagated
assert llm._is_reasoning_model("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")
# preconfigured presets: paste-key rows, ollama usable without a key
_presets = llm.get_pool({})
assert _presets[0]["id"] == "preset-openrouter" and not llm.entry_configured(_presets[0])
assert any(e["id"] == "preset-ollama" and e["base_url"].startswith("http://localhost") for e in _presets)

# open places dataset -> token map (names, codes, capitals, regions)
tm = places_mod.build_token_map([
    {"name":"Kenya","official":"Republic of Kenya","code2":"KE","code3":"KEN","capital":["Nairobi"],
     "region":"Africa","subregion":"Eastern Africa","alt":["KE","Republic of Kenya"]},
    {"name":"United States","official":"United States of America","code2":"US","code3":"USA","capital":["Washington, D.C."],
     "region":"Americas","subregion":"North America","alt":[]}])
assert "nairobi" in tm["kenya"]["tokens"] and "ke" in tm["kenya"]["tokens"] and tm["kenya"]["region"] == "africa"
assert tm["united states"]["region"] == "north-america"

from jobpilot.agent import prepare_application
app1 = prepare_application(jid, db.get_profile())
app2 = prepare_application(jid, db.get_profile())
assert app1["id"] == app2["id"], "duplicate application created!"
assert app1["status"] in ("Manual action required", "Awaiting approval")

# cross-site duplicate: same listing on another board (different URL) merges
jid3, is_new3 = db.upsert_job({"title":"Accountant","company":"Acme Ltd","url":"https://other-board.example/listing/99",
  "description":"A finance role at Acme.","source":"OtherBoard"})
assert jid3 == jid and not is_new3, (jid3, jid)

# auto-approve vs manual approval gate
from jobpilot.agent import submit_application
gj, _ = db.upsert_job({"title":"Bookkeeper","company":"Gate Co","url":"https://example.com/gate1",
  "apply_email":"hire@gateco.com","description":"Bookkeeper role, Excel."})
gapp = prepare_application(gj, profile, auto_approve=True)
assert gapp["status"] == "Prepared", gapp["status"]
ok, detail = submit_application(gapp["id"], profile=profile)  # SMTP not configured in test DB
assert not ok and detail == "smtp-not-configured", (ok, detail)
gj2, _ = db.upsert_job({"title":"Payroll Clerk","company":"Gate Co","url":"https://example.com/gate2",
  "apply_email":"hire@gateco.com","description":"Payroll role."})
gapp2 = prepare_application(gj2, profile)  # manual approval path
assert gapp2["status"] == "Awaiting approval", gapp2["status"]
ok2, detail2 = submit_application(gapp2["id"], profile=profile)
assert not ok2 and detail2 == "approval-required", (ok2, detail2)

# local account: hashed password, lock state
from jobpilot import account as acct
acct.update(name="Test User", email="t@example.com", password="secret1", require_lock=True, setup_complete=True)
assert acct.public()["has_password"] and acct.public()["setup_complete"]
assert acct.verify("secret1") and not acct.verify("wrong-password")
assert acct.locked()
assert "secret1" not in (Path(db.DATA_DIR) / "account.json").read_text(encoding="utf-8")
acct.set_avatar("phone-photo.heic", b"\x89PNG\r\n\x1a\n" + b"x" * 32)  # sniffed by bytes, not filename
assert acct.avatar_file().suffix == ".png"

# blockers + deterministic email preset fix
from jobpilot import blockers as blockers_mod
assert blockers_mod.email_preset("someone@gmail.com")["smtp_host"] == "smtp.gmail.com"
ids = [b["id"] for b in blockers_mod.compute(db.get_settings(), db.get_profile())]
assert "email-not-configured" in ids, ids
prop = blockers_mod.propose_fix("email-not-configured", {"smtp_from": "me@outlook.com"}, {})
assert prop["action"] == "apply_patch" and prop["patch"]["smtp_host"] == "smtp-mail.outlook.com", prop
ok3, detail3 = blockers_mod.apply_fix("email-not-configured", prop, {"smtp_from": "me@outlook.com"})
assert ok3 and db.get_settings()["smtp_host"] == "smtp-mail.outlook.com", (ok3, detail3)

# --- transient source failures: soft at scan level, silent blocker ---
# Network/rate-limit failures (dead DNS, LinkedIn 429, timeouts) are
# health-tracked + backed off per source; they must not fail every scan
# with a recurring blocker. Genuine fetcher bugs still raise it, and the
# proposed fix disables exactly the named failing source(s).
import urllib.error as _ue_t
from jobpilot import discovery as _disc_t
assert _disc_t.is_transient_source_error(_ue_t.URLError("getaddrinfo failed"))
assert _disc_t.is_transient_source_error(_ue_t.HTTPError("u", 429, "Too Many Requests", {}, None))
assert _disc_t.is_transient_source_error(_ue_t.HTTPError("u", 403, "Forbidden", {}, None))
assert _disc_t.is_transient_source_error(_ue_t.HTTPError("u", 503, "Unavailable", {}, None))
assert _disc_t.is_transient_source_error(TimeoutError("timed out"))
assert not _disc_t.is_transient_source_error(_ue_t.HTTPError("u", 400, "Bad Request", {}, None))
assert not _disc_t.is_transient_source_error(ValueError("bad parse"))
assert blockers_mod._transient_only_errors(
    "agent started: 2 fetched; errors: indeedke: URLError: <urlopen error [Errno 11001] getaddrinfo failed>; "
    "linkedin: HTTPError: HTTP Error 429: Too Many Requests; jobooro: URLError: <urlopen error timed out>; skipped 6 global")
assert not blockers_mod._transient_only_errors("agent started: errors: linkedin: ValueError: bad parse")
assert not blockers_mod._transient_only_errors("agent started: errors: myjobmag: HTTPError: HTTP Error 400: Bad Request")
assert blockers_mod._failing_sources(
    "x; errors: linkedin: ValueError: bad parse; indeedke: URLError: y",
    {"sources": "myjobmag,linkedin"}) == ["linkedin", "indeedke"]
_presrc_b = db.get_settings().get("sources") or ""
try:
    db.execute("INSERT INTO agent_runs(id,started_at,status,mode,profile_id,detail) VALUES(?,?,?,?,?,?)",
               ("testrun-transient", "2999-01-01T00:00:00", "done", "local", db.active_profile_id(),
                "agent started for T: 2 fetched; errors: indeedke: URLError: <urlopen error [Errno 11001] getaddrinfo failed>; "
                "linkedin: HTTPError: HTTP Error 429: Too Many Requests"))
    _bids = [b["id"] for b in blockers_mod.compute(db.get_settings(), db.get_profile())]
    assert "source-errors" not in _bids, _bids
    db.execute("INSERT INTO agent_runs(id,started_at,status,mode,profile_id,detail) VALUES(?,?,?,?,?,?)",
               ("testrun-hard", "2999-01-01T00:01:00", "done", "local", db.active_profile_id(),
                "agent started for T: 0 fetched; errors: linkedin: ValueError: bad parse"))
    _bids = [b["id"] for b in blockers_mod.compute(db.get_settings(), db.get_profile())]
    assert "source-errors" in _bids, _bids
    _sstore = {**db.get_settings(), "sources": "myjobmag,linkedin,indeedke"}
    _prop2 = blockers_mod.propose_fix("source-errors", _sstore, db.get_profile())
    assert _prop2["action"] == "apply_patch" and _prop2["patch"]["sources"] == "myjobmag,indeedke", _prop2
    _okd, _dd = blockers_mod.apply_fix("source-errors", _prop2, _sstore, db.get_profile())
    assert _okd, _dd
    assert db.get_settings()["sources"] == "myjobmag,indeedke", db.get_settings()["sources"]
    _bids = [b["id"] for b in blockers_mod.compute(db.get_settings(), db.get_profile())]
    assert "source-errors" not in _bids, _bids  # stale detail, source now disabled
finally:
    db.execute("DELETE FROM agent_runs WHERE id IN ('testrun-transient','testrun-hard')")
    db.set_settings({"sources": _presrc_b})

# notifications record without needing a desktop
db.set_settings({"notifications": "false"})
from jobpilot import notify as notify_mod
nid = notify_mod.push("test", "Unit test notification", "detail", "overview")
assert nid and db.row("SELECT title FROM activity WHERE id=?", (nid,))["title"] == "Unit test notification"
# cloudflare provisioning (validation + status shape; no account in tests)
from jobpilot import cloudflare as cf_mod
_st = cf_mod.status()
assert {"installed", "logged_in", "running", "mode", "public_url"} <= set(_st), _st
try:
    cf_mod.setup_named("bad name!", "not-a-host"); assert False, "expected ValueError"
except ValueError: pass
if not cf_mod.logged_in():
    try:
        cf_mod.setup_named("jobpilot", "jobpilot.example.com"); assert False, "expected RuntimeError"
    except RuntimeError: pass
# ingress config: a named tunnel without these rules serves 503 to everything
_cfg_path = cf_mod._write_ingress_config("jobpilot.example.com", "tid-123", 8765, directory=tmp / "cfhome")
_cfg_text = Path(_cfg_path).read_text(encoding="utf-8")
assert "hostname: jobpilot.example.com" in _cfg_text and "http://127.0.0.1:8765" in _cfg_text, _cfg_text
assert "http_status:404" in _cfg_text and "tunnel: tid-123" in _cfg_text and "tid-123.json" in _cfg_text, _cfg_text
assert "\\" not in _cfg_text.split("credentials-file:")[1].splitlines()[0], _cfg_text  # no YAML escape traps on Windows paths

# single-instance lock (no second server PID when one is alive)
import importlib.util as _ilu, subprocess as _sp
_spec = _ilu.spec_from_file_location("jp_main", Path(__file__).resolve().parent.parent / "main.py")
_jp = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_jp)
assert _jp.acquire_instance_lock() is True  # our own pid recorded
_sleeper = _sp.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
try:
    (Path(db.DATA_DIR) / "jobpilot.lock").write_text(str(_sleeper.pid))
    assert _jp.acquire_instance_lock() is False, "live other pid must block a second instance"
finally:
    _sleeper.kill()
assert _jp.acquire_instance_lock() is True  # stale pid -> lock taken over

# credentials encrypted at rest (settings table never holds plaintext secrets)
from jobpilot import credstore as _cs
db.set_settings({"smtp_pass": "top-secret-pass", "gmail_client_secret": "gs-secret",
                 "ai_models_pool": json.dumps([{"id": "a", "base_url": "https://x/v1",
                                                 "api_key": "pool-key", "model": "m", "enabled": True}])})
_raw = db.row("SELECT v FROM settings WHERE k='smtp_pass'")["v"]
_rawpool = db.row("SELECT v FROM settings WHERE k='ai_models_pool'")["v"]
assert _raw.startswith("enc:v1:") and "top-secret-pass" not in _raw, _raw
assert _rawpool.startswith("enc:v1:") and "pool-key" not in _rawpool, _rawpool
_s = db.get_settings()
assert _s["smtp_pass"] == "top-secret-pass" and _s["gmail_client_secret"] == "gs-secret"
assert json.loads(_s["ai_models_pool"])[0]["api_key"] == "pool-key"
assert (Path(db.DATA_DIR) / "secret.key").exists()
# legacy plaintext rows migrate on reconnect
db.execute("INSERT INTO settings(k,v) VALUES('smtp_pass','legacy') ON CONFLICT(k) DO UPDATE SET v=excluded.v")
db._conn = None; _cs.clear_cache(); db.connect()
assert db.row("SELECT v FROM settings WHERE k='smtp_pass'")["v"].startswith("enc:v1:")
assert db.get_settings()["smtp_pass"] == "legacy"

# OCR seams: image CVs use OCR when available; clear status when not
import jobpilot.documents as _docs
_orig_ocr_img, _orig_ocr_pdf = _docs._ocr_image_bytes, _docs._ocr_pdf
_t, _st = _docs.extract("scan.png", b"\x89PNG\r\n\x1a\n" + b"x" * 50)
assert _t == "" and "OCR" in _st, (_t, _st)  # no Tesseract on a bare machine -> honest status
_docs._ocr_image_bytes = lambda data: "Jane Doe jane@example.com"
assert _docs.extract("scan.png", b"img")[1] == "extracted (OCR)"
_docs._ocr_image_bytes = _orig_ocr_img

# Gmail OAuth2 helpers (unit level: no real Google account in tests)
from jobpilot import mailer as _mailer
_g = {"gmail_client_id": "cid", "gmail_client_secret": "csec", "gmail_refresh_token": "rtok",
      "smtp_user": "me@gmail.com", "smtp_from": "me@gmail.com"}
assert _mailer.gmail_connected(_g) and not _mailer.gmail_connected({})
assert _mailer.smtp_ready(_g)  # OAuth replaces host/port/password
_u = _mailer.gmail_auth_url("cid", "http://127.0.0.1:8765/api/gmail/callback", "state123")
assert "accounts.google.com" in _u and "state=state123" in _u and "mail.google.com" in _u
import base64 as _b64
assert _b64.b64decode(_mailer.xoauth2_string("me@gmail.com", "tok")).decode() == \
    "user=me@gmail.com\x01auth=Bearer tok\x01\x01"
_orig_post = _mailer._post_form
_mailer._post_form = lambda url, params: {"access_token": "fresh", "refresh_token": "rt2"}
assert _mailer.gmail_access_token(_g) == "fresh"
assert _mailer.gmail_exchange_code(_g, "code1", "http://127.0.0.1:8765/api/gmail/callback")["refresh_token"] == "rt2"
_mailer._post_form = lambda url, params: {"error": "invalid_grant"}
try:
    _mailer.gmail_access_token(_g); assert False, "expected RuntimeError"
except RuntimeError: pass
_mailer._post_form = _orig_post

# form-fill mapping (pure): known facts only, sensitive fields left blank
from jobpilot import formfill as _ff
_prof = {"full_name": "Jane Doe", "email": "jane@example.com", "phone": "0700",
         "location": "Nairobi", "summary": "Accountant", "skills": "Excel",
         "experience": "4 years accountant", "education": "BCom", "languages": "English", "availability": "Now"}
_fv = lambda name, **kw: _ff.field_value({"tag": kw.get("tag", "input"), "type": kw.get("type", "text"),
                                          "name": name, "label": kw.get("label", name)}, _prof, {"cover_letter": "Dear team"})
assert _fv("email") == "jane@example.com" and _fv("first_name") == "Jane" and _fv("last_name") == "Doe"
assert _fv("salary") is None and _fv("work_authorization") is None and _fv("date_of_birth") is None
assert _fv("password", type="password") is None
assert _fv("cover_letter", tag="textarea") == "Dear team"
assert _fv("years_experience") == "4"
assert _ff.detect_blockers("Please solve the CAPTCHA") and not _ff.detect_blockers("Apply now")
_ok, _detail = _ff.start_assist({"url": "javascript:alert(1)"}, {}, _prof)
assert not _ok and "URL" in _detail
# real browser smoke test when Playwright/Chromium are available (guarded)
try:
    from playwright.sync_api import sync_playwright as _spw
    _page_html = tmp / "ff.html"
    _page_html.write_text("<form onsubmit='window.__s=1;return false'><label>Full name<input name=full_name></label>"
                          "<label>Expected salary<input name=salary></label>"
                          "<label>Cover letter<textarea name=cover></textarea></label>"
                          "<button type=submit>Submit</button></form>", encoding="utf-8")
    with _spw() as _pw:
        _b = _pw.chromium.launch(headless=True)
        _pg = _b.new_page(); _pg.goto(_page_html.as_uri())
        _res = _ff.fill_page(_pg, _prof, {"cover_letter": "Dear team"})
        _vals = _pg.evaluate("() => Array.from(document.querySelectorAll('input,textarea')).map(e => e.value)")
        _submitted = _pg.evaluate("() => !!window.__s")
        _b.close()
    assert _vals[0] == "Jane Doe" and _vals[1] == "" and _vals[2] == "Dear team", _vals
    assert not _submitted, "form-filler must NEVER submit"
except Exception as _e:  # no browser in this environment -> mapping tests above still ran
    print("formfill browser smoke skipped:", type(_e).__name__)

# optional-tools settings: tesseract path + browser path come from Settings
assert _ff._launch_kwargs({}, bundled=True) == {"headless": False}
assert _ff._launch_kwargs({"form_browser_path": "C:/Chrome/chrome.exe"}) == \
    {"headless": False, "executable_path": "C:/Chrome/chrome.exe"}  # explicit override wins
_sys_browser = _ff.detect_system_browser()
assert _sys_browser is None or Path(_sys_browser).is_file(), _sys_browser
_kw_sys = _ff._launch_kwargs({}, bundled=False)
if _sys_browser:
    assert _kw_sys == {"headless": False, "executable_path": _sys_browser}, _kw_sys  # auto-detected fallback
_st = _ff.browser_status({})
assert {"playwright", "bundled", "system_browser", "effective", "ready"} <= set(_st), _st
assert _ff.browser_status({"form_browser_path": "C:/x/chrome.exe"})["effective"].startswith("custom path")
db.set_settings({"tesseract_cmd": "C:/Tools/tesseract.exe"})
assert _docs._tesseract_cmd() == "C:/Tools/tesseract.exe"
db.set_settings({"tesseract_cmd": ""})
# launch cascade: bundled missing -> auto-detected system browser is used
class _FakeChromium:
    def __init__(self): self.calls = []
    def launch(self, **kw):
        self.calls.append(kw)
        if kw.get("executable_path") == "C:/Fake/browser.exe": return "BROWSER"
        raise RuntimeError("bundled chromium missing")
class _FakePW:
    def __init__(self): self.chromium = _FakeChromium()
_orig_bundled, _orig_detect = _ff._playwright_browser_present, _ff.detect_system_browser
_ff._playwright_browser_present = lambda: False
_ff.detect_system_browser = lambda: "C:/Fake/browser.exe"
try:
    _fpw = _FakePW()
    assert _ff._launch_browser(_fpw, {}, "Cascade Job") == "BROWSER"
    assert _fpw.chromium.calls[-1].get("executable_path") == "C:/Fake/browser.exe", _fpw.chromium.calls
finally:
    _ff._playwright_browser_present, _ff.detect_system_browser = _orig_bundled, _orig_detect

# online OCR (OCR.space): key from Settings, response parsed, key encrypted
db.set_settings({"ocr_space_key": "ocr-secret-key"})
_raw_ocr = db.row("SELECT v FROM settings WHERE k='ocr_space_key'")["v"]
assert _raw_ocr.startswith("enc:v1:") and "ocr-secret-key" not in _raw_ocr, _raw_ocr
assert _docs.ocr_online_available() and _docs.ocr_available()
class _FakeResp:
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return json.dumps({"IsErroredOnProcessing": False,
        "ParsedResults": [{"ParsedText": "Jane Doe\njane@example.com"}]}).encode()
_orig_urlopen = _docs.urllib.request.urlopen
_docs.urllib.request.urlopen = lambda req, timeout=0: _FakeResp()
try:
    assert _docs._ocr_online_bytes(b"\x89PNG\r\n\x1a\nrest") == "Jane Doe\njane@example.com"
finally:
    _docs.urllib.request.urlopen = _orig_urlopen
db.set_settings({"ocr_space_key": ""})
assert not _docs.ocr_online_available()

# cloudflared: existing binary is reused as-is (no download triggered)
if cf_mod.cloudflared_path():
    assert cf_mod.ensure_cloudflared() == cf_mod.cloudflared_path()

# OpenRouter-style responses: content=None (reasoning models), list content,
# top-level provider errors — none may crash with AttributeError/KeyError
class _FakeHTTP:
    def __init__(self, payload): self._p = payload
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return json.dumps(self._p).encode()
_orig_uopen = llm.urllib.request.urlopen
_or_pool = {"ai_models_pool": json.dumps([{"id": "or", "base_url": "https://openrouter.ai/api/v1",
                                            "api_key": "sk-test", "model": "openrouter/free", "enabled": True}])}
try:
    llm.urllib.request.urlopen = lambda req, timeout=0: _FakeHTTP(
        {"choices": [{"message": {"content": None, "reasoning_content": "OK"}}]})
    _out, _entry = llm.chat_auto(_or_pool, "generation", "Reply OK", "ping", max_tokens=64)
    assert _out == "OK", _out
    llm.urllib.request.urlopen = lambda req, timeout=0: _FakeHTTP(
        {"choices": [{"message": {"content": [{"type": "text", "text": "Hel"}, {"type": "text", "text": "lo"}]}}]})
    assert llm.chat_auto(_or_pool, "generation", "s", "u")[0] == "Hello"
    llm.urllib.request.urlopen = lambda req, timeout=0: _FakeHTTP(
        {"error": {"message": "No endpoints found for model", "code": 404}})
    try:
        llm.chat_auto(_or_pool, "generation", "s", "u"); assert False, "expected RuntimeError"
    except RuntimeError as _e:
        assert "No endpoints found" in str(_e), _e
    llm.urllib.request.urlopen = lambda req, timeout=0: _FakeHTTP({"choices": [{"message": {"content": ""}}]})
    try:
        llm.chat_auto(_or_pool, "generation", "s", "u"); assert False, "expected RuntimeError on empty reply"
    except RuntimeError as _e:
        assert "empty reply" in str(_e), _e
finally:
    llm.urllib.request.urlopen = _orig_uopen

# Document Agent extraction: long fields survive (no 400-char truncation),
# summary/certifications are allowed keys, token budget is generous
_llm_seen = {}
def _cap_urlopen(req, timeout=0):
    _llm_seen.update(json.loads(req.data.decode()))
    _payload = {"summary": "S" * 2000, "experience": "Treasury Accountant, Fargo (July 2025 - July 2026): treasury operations.",
                "phone": "+254740791003", "skills": "SAP ECC, QuickBooks, Excel", "certifications": "CPA"}
    return _FakeHTTP({"choices": [{"message": {"content": json.dumps(_payload)}}]})
llm.urllib.request.urlopen = _cap_urlopen
try:
    _ext = llm.extract_profile(_or_pool, "CHELOTI AMOS Tel: +254740791003 Treasury Accountant July 2025 - July 2026")
    assert _ext and len(_ext["summary"]) == 1600 and "July 2025 - July 2026" in _ext["experience"], _ext
    assert _ext["phone"] == "+254740791003" and _ext["certifications"] == "CPA", _ext
    assert _llm_seen.get("max_tokens") == 1200, _llm_seen
finally:
    llm.urllib.request.urlopen = _orig_uopen  # noqa: F821 (restores the OpenRouter block's original)
# structured-list experience from a model flattens to readable dated text
def _cap2_urlopen(req, timeout=0):
    return _FakeHTTP({"choices": [{"message": {"content": json.dumps(
        {"experience": [{"job_title": "Treasury Accountant", "employer": "Fargo",
                         "dates": "July 2025 - July 2026", "duties": ["treasury operations", "reconciliations"]}],
         "skills": ["SAP ECC", "Excel"]})}}]})
llm.urllib.request.urlopen = _cap2_urlopen
try:
    _ext2 = llm.extract_profile(_or_pool, "Treasury Accountant CV: SAP ECC, Excel, reconciliations July 2025 - July 2026")
    assert "Treasury Accountant" in _ext2["experience"] and "July 2025 - July 2026" in _ext2["experience"], _ext2
    assert "job_title" not in _ext2["experience"] and _ext2["skills"] == "SAP ECC, Excel", _ext2
finally:
    llm.urllib.request.urlopen = _orig_uopen

# AI setup robustness (v1.1.30): base-URL normalization, think stripping,
# saved-key preservation across entry-id changes, validated AI extraction,
# and safe local/AI merge (union skills, deterministic contacts + years cap).
assert llm._norm_base_url("https://api.openai.com") == "https://api.openai.com/v1"
assert llm._norm_base_url("https://api.openai.com/v1/chat/completions") == "https://api.openai.com/v1"
assert llm._norm_base_url("https://api.deepseek.com") == "https://api.deepseek.com"
assert llm._norm_base_url("  https://openrouter.ai/api/v1/  ") == "https://openrouter.ai/api/v1"
assert llm._strip_think("<think>draft plan</think>{\"a\": 1}") == '{"a": 1}'
assert llm._strip_think("answer <think>trailing") == "answer"
_saved_pool_settings = {"ai_models_pool": json.dumps([
    {"id": "keep-me", "label": "OpenAI", "base_url": "https://api.openai.com/v1",
     "api_key": "sk-saved", "model": "gpt-4o-mini", "enabled": True}])}
_pres = llm.preserve_pool_keys(
    [{"id": "wizard-ai", "base_url": "https://api.openai.com", "model": "gpt-4o-mini", "api_key": ""}],
    _saved_pool_settings)
assert _pres[0]["api_key"] == "sk-saved" and _pres[0]["id"] == "keep-me" \
    and _pres[0]["base_url"] == "https://api.openai.com/v1", _pres
def _val_urlopen(req, timeout=0):
    _payload = {"email": "fake@not-in-cv.com", "phone": "+254700000000",
                "skills": "Excel, InventedSkillXYZ", "summary": "Grew revenue 500% at Acme",
                "experience": [{"job_title": "Accountant", "employer": "Acme",
                                "dates": "Jan 2023 - Present", "duties": ["Excel reporting"]}],
                "industries": ["Banking & Finance"], "target_titles": ["Accountant"],
                "years_experience": 99}
    return _FakeHTTP({"choices": [{"message": {"content": json.dumps(_payload)}}]})
llm.urllib.request.urlopen = _val_urlopen
try:
    _extv = llm.extract_profile(_or_pool, "Jane Doe, Accountant at Acme, Jan 2023 - Present, Excel reporting, Tel: +254711122233")
    assert _extv and "email" not in _extv and "summary" not in _extv, _extv  # invented contacts/metrics dropped
    assert _extv.get("phone") == "+254700000000" or "phone" not in _extv, _extv
    assert "Excel" in _extv.get("skills", "") and "InventedSkillXYZ" not in _extv.get("skills", ""), _extv
    assert _extv.get("industries") == "Banking & Finance" and _extv.get("max_years_exp"), _extv
    assert int(_extv["max_years_exp"]) <= 8, _extv  # AI's 99y claim cross-checked away
finally:
    llm.urllib.request.urlopen = _orig_uopen
_merged = llm.merge_suggestions(
    {"skills": "Excel, Kafka", "email": "real@cv.com", "phone": "+254711122233",
     "summary": "Local summary", "experience": "Accountant Jan 2023 - Present"},
    {"skills": "Excel, Python", "email": "fake@x.com", "summary": "AI summary"},
    "real@cv.com +254711122233")
assert _merged["skills"] == "Excel, Kafka, Python" and _merged["email"] == "real@cv.com" \
    and _merged["summary"] == "AI summary" and _merged.get("max_years_exp"), _merged
# test_connection: specific-entry ping + advisory /models check
def _tc_urlopen(req, timeout=0):
    _u = req.full_url if hasattr(req, "full_url") else ""
    if _u.endswith("/models"):
        return _FakeHTTP({"data": [{"id": "gpt-4o-mini"}, {"id": "gpt-4o"}]})
    return _FakeHTTP({"choices": [{"message": {"content": "OK"}}]})
llm.urllib.request.urlopen = _tc_urlopen
try:
    _tc = llm.test_connection(_saved_pool_settings,
                              {"base_url": "https://api.openai.com", "model": "gpt-4o-mini", "api_key": ""})
    assert _tc["ok"] and _tc["model"] == "gpt-4o-mini" and _tc["model_listed"] is True, _tc
finally:
    llm.urllib.request.urlopen = _orig_uopen

# Fast fallthrough (v1.1.31): 429 retries the SAME model once after
# Retry-After; unusable content retries a DIFFERENT model (excluded), never
# the same one — local fallback only after every model has been tried.
import io as _io2, urllib.error as _urlerr2
_sleeps = []
_orig_sleep = llm.time.sleep
llm.time.sleep = lambda s: _sleeps.append(s)
_429calls = {"n": 0}
def _flaky429(req, timeout=0):
    _429calls["n"] += 1
    if _429calls["n"] == 1:
        raise _urlerr2.HTTPError(req.full_url, 429, "Too Many Requests",
                                 {"Retry-After": "7"}, _io2.BytesIO(b'{"error":{"message":"rate limited"}}'))
    return _FakeHTTP({"choices": [{"message": {"content": "OK"}}]})
llm.urllib.request.urlopen = _flaky429
try:
    _out429 = llm.chat(_or_pool, "s", "u", model="openrouter/free",
                       base_url="https://openrouter.ai/api/v1", api_key="k")
    assert _out429 == "OK" and _429calls["n"] == 2 and _sleeps == [7.0], (_out429, _429calls, _sleeps)
finally:
    llm.urllib.request.urlopen = _orig_uopen
    llm.time.sleep = _orig_sleep
_fall_calls = []
def _mock_fall(*a, **k):
    _fall_calls.append(k)
    if len(_fall_calls) == 1:
        return ('{"subject": "...", "body": "...", "cover_letter": "..."}',
                {"id": "a", "model": "model-a", "base_url": "https://a.example/v1"})
    return (json.dumps({"subject": "Application for Accountant", "body": _valid_body,
                        "cover_letter": _valid_body}),
            {"id": "b", "model": "model-b", "base_url": "https://b.example/v1"})
_llmmod.configured_for = lambda s, a: True
_llmmod.chat_auto = _mock_fall
try:
    _fg = _llmmod.generate_application({}, profile, job, [], avoid_bodies=["PREV BODY SAMPLE"])
    assert _fg and "accounts payable" in _fg["body"], _fg
    assert len(_fall_calls) == 2 and _fall_calls[0].get("timeout") == 20, _fall_calls
    assert _fall_calls[1].get("exclude_ids") and "a|" in _fall_calls[1]["exclude_ids"][0], _fall_calls
    assert _llmmod.LAST_GEN_ERROR == ""
finally:
    _llmmod.configured_for, _llmmod.chat_auto = _ocfg, _ochat
# Reasoning-model fixes (v1.1.31): Groq gpt-oss gets reasoning_effort=low
# (without it, 1398/1400 tokens burn on reasoning and content is empty);
# a length-truncated empty reply retries once with doubled budget;
# /models ids with a "models/" prefix still match.
_cap_bodies = []
def _cap_req(req, timeout=0):
    _full = req.full_url or ""
    if _full.endswith("/models"):
        return _FakeHTTP({"data": [{"id": "models/gemini-3.5-flash-lite"}]})
    _cap_bodies.append(json.loads(req.data.decode()) if req.data else {})
    return _FakeHTTP({"choices": [{"message": {"content": "OK"}}]})
llm.urllib.request.urlopen = _cap_req
try:
    _out_g = llm.chat(_or_pool, "s", "u", model="openai/gpt-oss-20b",
                      base_url="https://api.groq.com/openai/v1", api_key="k", max_tokens=1400)
    assert _out_g == "OK" and _cap_bodies[0].get("reasoning_effort") == "low", _cap_bodies
    assert llm._models_listed({"base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                               "model": "gemini-3.5-flash-lite", "api_key": "k"}) is True
finally:
    llm.urllib.request.urlopen = _orig_uopen
_len_calls = {"n": 0, "bodies": []}
def _len_urlopen(req, timeout=0):
    _len_calls["n"] += 1
    _len_calls["bodies"].append(json.loads(req.data.decode()))
    if _len_calls["n"] == 1:
        return _FakeHTTP({"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
    return _FakeHTTP({"choices": [{"message": {"content": "recovered"}, "finish_reason": "stop"}]})
llm.urllib.request.urlopen = _len_urlopen
try:
    _out_len = llm.chat(_or_pool, "s", "u", model="some-model",
                        base_url="https://api.example.com/v1", api_key="k", max_tokens=900)
    assert _out_len == "recovered" and _len_calls["n"] == 2 \
        and _len_calls["bodies"][1].get("max_tokens") == 1800, _len_calls
finally:
    llm.urllib.request.urlopen = _orig_uopen

# updater: version math, local-installer detection, manifest parsing,
# and the startup "Upgrade successful" hook
from jobpilot import updater as _upd
assert _upd.parse_version("v1.2.3") == (1, 2, 3) and _upd.is_newer("1.1.1", "1.1.0")
assert not _upd.is_newer("1.1.1", "1.1.1") and not _upd.is_newer("1.0.9", "1.1.0")
_fake_setup = tmp / "JobPilotAI-v9.9.9-Setup.exe"; _fake_setup.write_bytes(b"MZ")
_res = _upd.check({"update_local_installer": str(_fake_setup), "update_manifest_url": ""})
assert _res["update_available"] and _res["latest"] == "9.9.9" and _res["local_installer"] == str(_fake_setup), _res
_orig_upopen = _upd.urllib.request.urlopen
_upd.urllib.request.urlopen = lambda req, timeout=0: _FakeHTTP(
    {"tag_name": "v8.8.8", "body": "notes here",
     "assets": [{"name": "JobPilotAI-v8.8.8-Setup.exe", "browser_download_url": "https://example.com/s.exe"},
                {"name": "other.txt", "browser_download_url": "https://example.com/o.txt"}]})
try:
    _res2 = _upd.check({"update_local_installer": "", "update_manifest_url": "https://api.github.com/repos/x/y/releases/latest"})
    assert _res2["latest"] == "8.8.8" and _res2["installer_url"].endswith("s.exe") and _res2["update_available"], _res2
finally:
    _upd.urllib.request.urlopen = _orig_upopen
# GitHub API rate-limit (403): check() must fall back to the releases web page
# (no API quota) instead of going blind to new releases.
class _FakeWebHTTP:
    def __init__(self, body=b'<a href="/x/y/releases/download/v9.0.0/JobPilotAI-v9.0.0-Setup.exe">get</a>',
                 url="https://github.com/x/y/releases/tag/v9.0.0"):
        self._body, self._url = body, url
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def geturl(self): return self._url
    def read(self): return self._body
def _rate_limited_opener(req, timeout=0):
    if "api.github.com" in (getattr(req, "full_url", "") or ""):
        raise _upd.urllib.error.HTTPError(req.full_url, 403, "rate limit exceeded", {}, None)
    return _FakeWebHTTP()
_upd.urllib.request.urlopen = _rate_limited_opener
try:
    _res3 = _upd.check({"update_local_installer": "", "update_manifest_url": "https://api.github.com/repos/x/y/releases/latest"})
    assert _res3["update_available"] and _res3["latest"] == "9.0.0" and _res3["installer_url"].endswith("JobPilotAI-v9.0.0-Setup.exe"), _res3
finally:
    _upd.urllib.request.urlopen = _orig_upopen
# Real GitHub shape: the main release page has NO asset links (lazy-loaded via
# the expanded_assets fragment) — the fallback must fetch that fragment.
def _web_no_exe_opener(req, timeout=0):
    _u = getattr(req, "full_url", "") or ""
    if "api.github.com" in _u:
        raise _upd.urllib.error.HTTPError(_u, 403, "rate limit exceeded", {}, None)
    if "expanded_assets" in _u:
        return _FakeWebHTTP(b'<a href="/x/y/releases/download/v9.1.0/Special-Setup.exe">get</a>', _u)
    return _FakeWebHTTP(b'<include-fragment src="https://github.com/x/y/releases/expanded_assets/v9.1.0"></include-fragment>',
                        "https://github.com/x/y/releases/tag/v9.1.0")
_upd.urllib.request.urlopen = _web_no_exe_opener
try:
    _res3b = _upd.check({"update_local_installer": "", "update_manifest_url": "https://api.github.com/repos/x/y/releases/latest"})
    assert _res3b["update_available"] and _res3b["latest"] == "9.1.0" \
        and _res3b["installer_url"] == "https://github.com/x/y/releases/download/v9.1.0/Special-Setup.exe", _res3b
finally:
    _upd.urllib.request.urlopen = _orig_upopen
# Neither page nor fragment names an asset: derive the deterministic
# release.yml asset name from the tag.
def _web_bare_opener(req, timeout=0):
    _u = getattr(req, "full_url", "") or ""
    if "api.github.com" in _u:
        raise _upd.urllib.error.HTTPError(_u, 403, "rate limit exceeded", {}, None)
    if "expanded_assets" in _u:
        return _FakeWebHTTP(b"no assets here", _u)
    return _FakeWebHTTP(b"<html>no links</html>", "https://github.com/x/y/releases/tag/v9.2.0")
_upd.urllib.request.urlopen = _web_bare_opener
try:
    _res3c = _upd.check({"update_local_installer": "", "update_manifest_url": "https://api.github.com/repos/x/y/releases/latest"})
    assert _res3c["update_available"] and _res3c["latest"] == "9.2.0" \
        and _res3c["installer_url"].endswith("JobPilotAI-v9.2.0-Setup.exe"), _res3c
finally:
    _upd.urllib.request.urlopen = _orig_upopen
_before = len(db.rows("SELECT id FROM activity WHERE kind='update'"))
db.set_settings({"app_version_seen": "1.0.0"})
_info = _upd.note_version_change()
assert _info and _info["old"] == "1.0.0" and _info["new"] == _upd.current_version() and _info["upgraded"], _info
_after = db.rows("SELECT id,title FROM activity WHERE kind='update'")
assert _before + 1 <= len(_after) <= _before + 2, (_before, _after)  # activity log + notification
assert any(r["title"].startswith("Upgrade successful") for r in _after), _after
assert _upd.note_version_change() is None  # same version again -> no duplicate message
assert db.get_settings()["app_version_seen"] == _upd.current_version()
# manual upgrade from a pre-updater version: no seen-row but existing data
db.set_settings({"app_version_seen": ""})
_info2 = _upd.note_version_change()
assert _info2 and _info2["old"] == "" and _info2["upgraded"], _info2
assert _upd.note_version_change() is None
# FORCED updates (v1.1.42): legacy off/notify/download modes no longer opt a
# client out — every mode downloads + silently installs the newest release.
_orig_check, _orig_dl, _orig_launch = _upd.check, _upd.download_installer, _upd._spawn_upgrade_runner
_calls = {"download": 0, "launch": [], "shutdown": 0}
def _fake_dl(url, version): _calls["download"] += 1; return "C:/tmp/JobPilotAI-v9.9.9-Setup.exe"
def _fake_launch(path, silent=False): _calls["launch"].append(silent); return True, "launched"
_upd.check = lambda s=None: {"current": "1.0.0", "latest": "9.9.9", "notes": "", "installer_url": "https://example.com/s.exe",
                             "local_installer": "", "update_available": True, "error": "", "git_update": False}
_upd.download_installer, _upd._spawn_upgrade_runner = _fake_dl, lambda path, silent=True: _calls["launch"].append(silent) or True
try:
    for _mode in ("off", "notify", "download"):
        _upd._forced_launched.clear(); _upd._forced_warned.clear()
        _before = len(_calls["launch"])
        assert _upd.auto_check_once({"auto_update_mode": _mode})["update_available"]
        assert len(_calls["launch"]) == _before + 1 and _calls["launch"][-1] is True, (_mode, _calls)  # forced silent install
    _upd._forced_launched.clear()
    _r = _upd.auto_check_once({"auto_update_mode": "install"},
                              shutdown_fn=lambda: _calls.__setitem__("shutdown", _calls["shutdown"] + 1))
    assert _r["update_available"] and _calls["launch"][-1] is True, _calls
    _upd._forced_launched.clear(); _upd._forced_warned.clear()
finally:
    _upd.check, _upd.download_installer, _upd._spawn_upgrade_runner = _orig_check, _orig_dl, _orig_launch
assert db.get_settings()["auto_update_mode"] == "install"  # forced self-update, no opt-out

# source-checkout self-update: detect newer main commit, apply cleanly, refuse dirty,
# 5-minute auto-check interval, and download_installer URL parsing helper.
assert _upd.AUTO_CHECK_INTERVAL == 5 * 60
assert hasattr(_upd.urllib, "parse") and _upd.urllib.parse.urlparse("https://x/y.exe").path == "/y.exe"
# download_installer must RESUME after a network drop/switch instead of
# restarting from zero: the .exe.download partial is kept and continued with
# a Range request (within the call and across calls), with a short stall
# timeout so a dead socket fails fast and retries.
import http.client as _http_client
assert _upd._DOWNLOAD_READ_TIMEOUT <= 60
class _NoSleep:
    def sleep(self, seconds): pass
class _FakeDownloadHTTP:
    def __init__(self, body, start=0, status=200, headers=None, fail_at=None, fail_exc=None, partial_exc=False):
        self._body, self._pos = body, start
        self.status, self.headers = status, headers or {}
        self._fail_at, self._fail_exc, self._partial_exc = fail_at, fail_exc, partial_exc
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self, n=-1):
        if self._fail_at is not None and self._pos >= self._fail_at:
            exc, self._fail_at = self._fail_exc, None
            raise exc
        end = len(self._body) if n is None or n < 0 else min(len(self._body), self._pos + n)
        if self._fail_at is not None:
            end = min(end, self._fail_at)
        chunk = self._body[self._pos:end]
        self._pos = end
        if self._fail_at is not None and self._pos >= self._fail_at and self._partial_exc:
            self._fail_at = None
            raise _http_client.IncompleteRead(chunk)
        return chunk
def _download_server(body, drop_plan=(), ignore_range=False):
    state = {"requests": [], "plan": list(drop_plan)}
    def opener(req, timeout=0):
        rng = req.get_header("Range")
        state["requests"].append(rng)
        start = int(rng.split("=")[1].rstrip("-")) if rng and not ignore_range else 0
        if rng and not ignore_range:
            status = 206
            hdrs = {"Content-Range": f"bytes {start}-{len(body) - 1}/{len(body)}", "Content-Length": str(len(body) - start)}
        else:
            status, start = 200, 0
            hdrs = {"Content-Length": str(len(body))}
        drop = state["plan"].pop(0) if state["plan"] else None
        if drop:
            fail_at, kind = drop
            if kind == "partial":
                return _FakeDownloadHTTP(body, start=start, status=status, headers=hdrs, fail_at=fail_at, partial_exc=True)
            return _FakeDownloadHTTP(body, start=start, status=status, headers=hdrs, fail_at=fail_at, fail_exc=ConnectionResetError("network dropped"))
        return _FakeDownloadHTTP(body, start=start, status=status, headers=hdrs)
    return opener, state
_dl_body = bytes(range(256)) * 8
_dl_orig_time, _dl_orig_attempts = _upd.time, _upd._DOWNLOAD_MAX_ATTEMPTS
_upd.time = _NoSleep()
try:
    # 1) connection reset mid-download: retry resumes at the saved byte count.
    _opener, _state = _download_server(_dl_body, drop_plan=[(700, "reset")])
    _upd.urllib.request.urlopen = _opener
    _dest = _upd.download_installer("https://example.com/JobPilotAI-v9.9.9-Setup.exe", "9.9.9")
    assert _upd.Path(_dest).read_bytes() == _dl_body, _state
    assert _state["requests"][0] is None and _state["requests"][1] == "bytes=700-", _state
    assert not _upd.Path(_dest).with_suffix(".exe.download").exists()
    # 2) attempts exhausted: the partial is preserved on disk (not truncated),
    #    and the NEXT call resumes from it and completes.
    _opener, _state = _download_server(_dl_body, drop_plan=[(300, "reset"), (600, "partial")])
    _upd.urllib.request.urlopen = _opener
    _upd._DOWNLOAD_MAX_ATTEMPTS = 2
    try:
        _upd.download_installer("https://example.com/JobPilotAI-v9.9.8-Setup.exe", "9.9.8")
        raise AssertionError("download should have raised after exhausting attempts")
    except _http_client.IncompleteRead:
        pass
    _dl_tmp = db.DATA_DIR / "updates" / "JobPilotAI-v9.9.8-Setup.exe.download"
    assert _dl_tmp.exists() and _dl_tmp.stat().st_size == 600, _dl_tmp  # reset kept 300, IncompleteRead bytes kept too
    _opener, _state = _download_server(_dl_body)
    _upd.urllib.request.urlopen = _opener
    _dest = _upd.download_installer("https://example.com/JobPilotAI-v9.9.8-Setup.exe", "9.9.8")
    assert _state["requests"][0] == "bytes=600-" and _upd.Path(_dest).read_bytes() == _dl_body, _state
    # 3) server ignores Range (200 full body): file is rewritten, not appended to.
    _dl_tmp = db.DATA_DIR / "updates" / "JobPilotAI-v9.9.7-Setup.exe.download"
    _dl_tmp.write_bytes(_dl_body[:500])
    _opener, _state = _download_server(_dl_body, ignore_range=True)
    _upd.urllib.request.urlopen = _opener
    _dest = _upd.download_installer("https://example.com/JobPilotAI-v9.9.7-Setup.exe", "9.9.7")
    assert _state["requests"][0] == "bytes=500-" and _upd.Path(_dest).read_bytes() == _dl_body, _state
finally:
    _upd.urllib.request.urlopen = _orig_upopen
    _upd.time, _upd._DOWNLOAD_MAX_ATTEMPTS = _dl_orig_time, _dl_orig_attempts
# cleanup_old_installers: only the current version's installer is kept in
# data/updates — superseded Setup.exe/.download files are deleted, a newer
# in-flight (resumable) download and unrelated/unrecognised files are kept.
_cur = _upd.current_version()
_cl_dir = db.DATA_DIR / "updates"
_cl_dir.mkdir(parents=True, exist_ok=True)
for _cl_name in ("JobPilotAI-v0.0.1-Setup.exe", "JobPilotAI-v0.0.1-Setup.exe.download",
                 f"JobPilotAI-v{_cur}-Setup.exe", f"JobPilotAI-v{_cur}-Setup.exe.download",
                 "JobPilotAI-v9.9.9-Setup.exe.download", "keep.txt", "JobPilotAI-Setup.exe"):
    (_cl_dir / _cl_name).write_bytes(b"x")
_deleted = _upd.cleanup_old_installers(_cur)
assert set(_deleted) == {"JobPilotAI-v0.0.1-Setup.exe", "JobPilotAI-v0.0.1-Setup.exe.download"}, _deleted
assert (_cl_dir / f"JobPilotAI-v{_cur}-Setup.exe").exists()  # current version kept
assert (_cl_dir / "JobPilotAI-v9.9.9-Setup.exe.download").exists()  # newer in-flight download kept for resume
assert (_cl_dir / "keep.txt").exists() and (_cl_dir / "JobPilotAI-Setup.exe").exists()
(_cl_dir / "JobPilotAI-v0.0.2-Setup.exe").write_bytes(b"x")
assert _upd.cleanup_old_installers() == ["JobPilotAI-v0.0.2-Setup.exe"]  # default keep = running version
(_cl_dir / "JobPilotAI-v0.0.3-Setup.exe").write_bytes(b"x")
db.set_settings({"app_version_seen": _cur})
assert _upd.note_version_change() is None  # startup hook purges too
assert not (_cl_dir / "JobPilotAI-v0.0.3-Setup.exe").exists()
_orig_git, _orig_srcroot = _upd._git, _upd.source_checkout_root
_git_script = {"dirty": "", "head": "a" * 40, "remote": "b" * 40, "ver": "9.9.9"}
_git_log = []
def _fake_git(args, cwd, timeout=45):
    _git_log.append(list(args))
    if args[:2] == ["rev-parse", "HEAD"]: return 0, _git_script["head"], ""
    if args[:2] == ["status", "--porcelain"]: return 0, _git_script["dirty"], ""
    if args[:3] == ["ls-remote", "origin", "refs/heads/main"]: return 0, _git_script["remote"] + "\trefs/heads/main", ""
    if args[:4] == ["fetch", "-q", "--no-tags", "origin"]: return 0, "", ""
    if args[:2] == ["show", "FETCH_HEAD:jobpilot/__init__.py"]:
        return 0, f'__version__ = "{_git_script["ver"]}"', ""
    if args[:2] == ["pull", "--ff-only"]: return 0, "Fast-forward\n", ""
    return 1, "", f"unexpected git args: {args}"
try:
    _upd._git = _fake_git
    _upd.source_checkout_root = lambda: tmp
    os.environ.pop("JOBPILOT_NO_GIT_UPDATE", None)
    try:
        _si = _upd._remote_source_version()
    finally:
        os.environ["JOBPILOT_NO_GIT_UPDATE"] = "1"
    assert _si.get("git_update") and _si.get("latest") == "9.9.9" and _si.get("git_sha") == "b" * 12, _si
    _ok, _detail = _upd.apply_git_update()
    assert _ok and "updated" in _detail, (_ok, _detail)
    _git_script["dirty"] = " M jobpilot/api.py"
    _ok2, _detail2 = _upd.apply_git_update()
    assert not _ok2 and "uncommitted" in _detail2, (_ok2, _detail2)
finally:
    _upd._git, _upd.source_checkout_root = _orig_git, _orig_srcroot

# settings clearing via the API handler: sending "" must clear the clearable
# host/path/URL fields (what the settings UI sends when an input is emptied),
# but must NOT wipe secret fields (those need their explicit clear_* flags)
from jobpilot.api import Handler as _Handler
_h = _Handler.__new__(_Handler)
_captured = {}
_h._ok = lambda obj, code=200: _captured.update(obj)
_clearable = ["ai_base_url", "cloud_url", "update_manifest_url",
              "update_local_installer", "tesseract_cmd", "form_browser_path", "email_signature"]
db.set_settings({k: "https://example.com/x" for k in _clearable} | {"smtp_pass": "keep-me"})
_h._post("/api/settings", {k: "" for k in _clearable} | {"smtp_pass": ""})
_s = db.get_settings()
assert all(_s[k] == "" for k in _clearable if k != "update_manifest_url"), {k: _s[k] for k in _clearable}
assert _s["update_manifest_url"] == _upd.DEFAULT_MANIFEST_URL, _s["update_manifest_url"]  # blank = official feed (forced detection)
assert _s["smtp_pass"] == "keep-me", _s["smtp_pass"]  # secrets stay put on plain ""

# crash logging: the windowed .exe must leave a traceback in app-error.log
import main as _main_entry
assert _main_entry._log_crash(ValueError("boom-test"))
_log_text = (tmp / "app-error.log").read_text(encoding="utf-8")
assert "ValueError: boom-test" in _log_text, _log_text

# AI integration: multi-model fallthrough + HTTPError detail surfaces, and the
# /api/ai/test + /api/online endpoints behave end-to-end (mocked transport —
# no key/network needed; live checks are done against the real providers)
import io as _io
import urllib.error as _urlerr
class _FakeHTTP2:
    def __init__(self, payload): self._p = payload
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self, n=-1): return json.dumps(self._p).encode()
_orig_uopen2 = llm.urllib.request.urlopen
_fallback_pool = {"ai_models_pool": json.dumps([
    {"id": "a", "base_url": "https://provider.example/v1", "api_key": "k", "model": "model-a", "enabled": True},
    {"id": "b", "base_url": "https://provider.example/v1", "api_key": "k", "model": "model-b", "enabled": True}])}
def _flaky_urlopen(req, timeout=0):
    _model = json.loads(req.data.decode())["model"]
    if _model == "model-a":
        return _FakeHTTP2({"error": {"message": "model-a unavailable"}})
    return _FakeHTTP2({"choices": [{"message": {"content": "OK"}}]})
try:
    llm.urllib.request.urlopen = _flaky_urlopen
    _out, _entry = llm.chat_auto(_fallback_pool, "generation", "s", "u")
    assert _out == "OK" and _entry["model"] == "model-b", (_out, _entry)  # fell through to next model
    def _http401(req, timeout=0):
        raise _urlerr.HTTPError(req.full_url, 401, "Unauthorized", {},
                                 _io.BytesIO(b'{"error":{"message":"Invalid API key"}}'))
    llm.urllib.request.urlopen = _http401
    try:
        llm.chat_auto(_fallback_pool, "generation", "s", "u"); assert False, "expected RuntimeError"
    except RuntimeError as _e:
        assert "401" in str(_e) and "Invalid API key" in str(_e), _e  # provider body, not bare "HTTP Error 401"
finally:
    llm.urllib.request.urlopen = _orig_uopen2

from jobpilot import api as _api_mod
_h2 = _api_mod.Handler.__new__(_api_mod.Handler)
_cap2 = {}
def _capture_ok(obj, code=200): _cap2.clear(); _cap2.update(obj); _cap2["_code"] = code
_h2._ok = _capture_ok
db.set_settings({"ai_models_pool": json.dumps([
    {"id": "or", "base_url": "https://openrouter.ai/api/v1", "api_key": "sk-test",
     "model": "openrouter/free", "enabled": True}])})
try:
    llm.urllib.request.urlopen = lambda req, timeout=0: _FakeHTTP2(
        {"choices": [{"message": {"content": "OK"}}]})
    _h2._post("/api/ai/test", {})
    assert _cap2.get("ok") is True and _cap2.get("reply") == "OK" and _cap2.get("model") == "openrouter/free", _cap2
finally:
    llm.urllib.request.urlopen = _orig_uopen2
db.set_settings({"ai_models_pool": json.dumps([
    {"id": "off", "base_url": "https://x/v1", "api_key": "k", "model": "m", "enabled": False}])})
_h2._post("/api/ai/test", {})
assert "AI not configured" in _cap2.get("error", ""), _cap2  # clean error, no crash/no network

# /api/online: reachable provider -> online True; transport failure -> online False
try:
    _api_mod._urlreq.urlopen = lambda req, timeout=0: _FakeHTTP2({"results": []})
    _h2._get("/api/online", {})
    assert _cap2.get("online") is True and _cap2.get("via", "").startswith("https://remoteok.com"), _cap2
    def _offline(req, timeout=0): raise _urlerr.URLError("no route to host")
    _api_mod._urlreq.urlopen = _offline
    _h2._get("/api/online", {})
    assert _cap2.get("online") is False and "URLError" in _cap2.get("detail", ""), _cap2
finally:
    _api_mod._urlreq.urlopen = _orig_uopen2

# /api/jobs min_score: the Jobs page default ("matches for my CV") must be able
# to hide the below-threshold dump without dropping scored matches
_cap_list = []
def _capture_list(obj, code=200):
    _cap_list.clear()
    if isinstance(obj, list): _cap_list.extend(obj)
_h2._ok = _capture_list
_h2._get("/api/jobs", {})
_all_jobs = list(_cap_list)
_h2._get("/api/jobs", {"min_score": ["200"]})
assert _cap_list == [], _cap_list[:2]  # nothing scores 200 — filter really applied
_h2._get("/api/jobs", {"min_score": ["55"]})
assert len(_cap_list) <= len(_all_jobs) and all((j.get("score") or -1) >= 55 for j in _cap_list), _cap_list[:2]

# Profession templates (v1.1.30): extensive optional role lists, served to
# the wizard/profile pickers; CV text suggests the matching template.
from jobpilot import professions as _prof
_tpls = _prof.templates_public()
assert len(_tpls) >= 10 and len({t["id"] for t in _tpls}) == len(_tpls), _tpls
assert all(len(t["target_titles"]) >= 20 for t in _tpls), [(t["id"], len(t["target_titles"])) for t in _tpls]
_fin = _prof.get_template("accounting-finance")
assert "Treasury Accountant" in _fin["target_titles"] and "Accounts Payable" in _fin["target_titles"]
assert _prof.match_template("Senior Nurse at City Hospital, patient care")["id"] == "healthcare-nursing"
assert _prof.match_template("Treasury Accountant managing payments and reconciliations")["id"] == "accounting-finance"
assert _prof.match_template("xyzzy no roles here") is None
assert "Registered Nurse" in suggest_profile_fields(cv4).get("target_titles", "")
_h2._ok = _capture_ok
_h2._get("/api/profession-templates", {})
assert _cap2.get("templates") and any(t["id"] == "healthcare-nursing" for t in _cap2["templates"]), _cap2
_h2._ok = _capture_list
# Custom templates: validation, AI generation (mocked pool), API round-trip
_cv_tpl = _prof.validate_custom_template(
    {"label": "My Treasury Mix", "target_titles": ["Treasury Accountant", "treasury accountant",
     "Payments Officer", "Cashier", "Finance Officer", "Credit Officer"],
     "skills": ["Excel", "Excel", "Reconciliations"]}, existing_ids=[])
assert _cv_tpl["id"] == "custom-my-treasury-mix" and len(_cv_tpl["target_titles"]) == 5 \
    and _cv_tpl["skills"] == ["Excel", "Reconciliations"], _cv_tpl
try:
    _prof.validate_custom_template({"label": "x", "target_titles": ["Only One"]}); assert False
except ValueError:
    pass
_saved_chat_auto = llm.chat_auto
llm.chat_auto = lambda *a, **k: (json.dumps(
    {"label": "Tailored Treasury", "description": "From this CV",
     "target_titles": ["Treasury Accountant", "Treasury Accountant", "Payments Officer",
                       "Cashier", "Finance Officer", "Credit Officer"],
     "skills": ["Excel", "InventedSkillXYZ"], "industries": ["Banking & Finance"]}),
    {"model": "mock-x"})
try:
    _gen = llm.generate_custom_template(_or_pool, "Treasury Accountant, Excel, payments, Jan 2023 - Present")
    assert _gen and _gen[1] == "mock-x" and _gen[0]["label"] == "Tailored Treasury", _gen
    assert _gen[0]["target_titles"].count("Treasury Accountant") == 1 \
        and _gen[0]["skills"] == ["Excel"], _gen
finally:
    llm.chat_auto = _saved_chat_auto
# API: builtin-parser generation from a vault CV persists a custom template,
# it appears in the picker list, and delete removes it.
_doc_id = db.new_id()
db.execute("INSERT INTO documents(id,filename,category,mime,size,storage_path,extracted_text,extraction_status,created_at)"
           " VALUES(?,?,?,?,?,?,?,?,?)",
           (_doc_id, "nurse-cv.txt", "CV / Resume", "text/plain", len(cv4), "", cv4, "extracted", db.now_iso()))
_saved_pool_json = db.get_settings().get("ai_models_pool")
db.set_settings({"ai_models_pool": json.dumps(
    [{"id": "off", "base_url": "https://x/v1", "api_key": "k", "model": "m", "enabled": False}])})
try:
    _h2._ok = _capture_ok
    _h2._post("/api/profession-templates/from-cv", {})
    assert _cap2.get("custom") is True and _cap2.get("source") == "built-in parser" \
        and "Registered Nurse" in _cap2.get("target_titles", []), _cap2
    _custom_id = _cap2["id"]
    _h2._get("/api/profession-templates", {})
    assert any(t["id"] == _custom_id and t.get("custom") for t in _cap2.get("templates", [])), _cap2
    _h2._post("/api/profession-templates/custom-delete", {"id": _custom_id})
    assert _cap2.get("ok") is True, _cap2
    _h2._get("/api/profession-templates", {})
    assert not any(t["id"] == _custom_id for t in _cap2.get("templates", [])), _cap2
finally:
    db.set_settings({"ai_models_pool": _saved_pool_json})
    db.execute("DELETE FROM documents WHERE id=?", (_doc_id,))
    _h2._ok = _capture_list

# Source discovery (v1.1.30): live validation verdicts, curated ranking for
# the profile's country, AI candidate parsing, custom RSS dispatch.
from jobpilot import discovery as _disc2
_RSS_SAMPLE = ("<rss><channel>"
               "<item><title>Registered Nurse at General Hospital</title><link>https://example.org/j1</link><description>Nurse role in Nairobi, patient care</description><pubDate>Mon, 22 Dec 2025 09:00:00 GMT</pubDate></item>"
               "<item><title>Finance Officer at Acme</title><link>https://example.org/j2</link><description>Finance role</description></item>"
               "</channel></rss>")
def _fake_capped(url, timeout=12, cap=300000):
    if "dead" in url: raise _urlerr.URLError("no route to host")
    if "feed" in url: return _RSS_SAMPLE
    if "careers" in url:
        return "<html><body><a href='/jobs/nurse-1'>Registered Nurse</a> vacancies apply now hiring jobs</body></html>"
    raise _urlerr.URLError("no route to host")
_orig_capped = _disc2._fetch_capped
_disc2._fetch_capped = _fake_capped
try:
    _v = _disc2.validate_source_candidate({"name": "Mock Feed", "url": "https://example.org/feed.xml", "kind": "rss_feed"}, [])
    assert _v["valid"] and _v["count"] >= 2 and "Registered Nurse" in _v["sample_titles"][0], _v
    _v2 = _disc2.validate_source_candidate({"name": "Mock Careers", "url": "https://example.org/careers", "kind": "career_page"}, [])
    assert _v2["valid"] and _v2["count"] >= 1, _v2
    _v3 = _disc2.validate_source_candidate({"name": "Dead", "url": "https://dead.example/feed.xml", "kind": "rss_feed"}, [])
    assert not _v3["valid"] and "unreachable" in _v3["detail"], _v3
    _v4 = _disc2.validate_source_candidate({"name": "Dup", "url": "https://example.org/feed.xml", "kind": "rss_feed"},
                                           ["https://example.org/feed.xml"])
    assert not _v4["valid"] and "already" in _v4["detail"], _v4
    _v5 = _disc2.validate_source_candidate({"name": "Seeded", "url": "https://remoteok.com/jobs", "kind": "job_board"}, [])
    assert not _v5["valid"] and "seeded" in _v5["detail"], _v5
finally:
    _disc2._fetch_capped = _orig_capped
_sug = _disc2.builtin_source_suggestions({"home_country": "Nigeria", "target_titles": "Accountant"}, [])
assert any("jobberman.com" in s["url"] for s in _sug), _sug
assert _sug and _sug[0]["url"].startswith("https://www.jobberman.com"), _sug
db.set_settings({"custom_sources": json.dumps(
    [{"id": "custom-rss-test1", "name": "Mock Feed", "url": "https://example.org/feed.xml", "kind": "rss_feed"}])})
_orig_fhb = _disc2._fetch_html_browser
_disc2._fetch_html_browser = lambda u, timeout=25: _RSS_SAMPLE
try:
    _got = list(_disc2.iter_sources(["custom-rss-test1"]))
    assert _got and _got[0][2] == "" and any("Registered Nurse" in j["title"] for j in _got[0][1]), _got
finally:
    _disc2._fetch_html_browser = _orig_fhb
    db.set_settings({"custom_sources": "[]"})
_saved_ca3 = llm.chat_auto
llm.chat_auto = lambda *a, **k: (json.dumps({"candidates": [
    {"name": "BoardX", "url": "https://boardx.example/jobs", "kind": "job_board", "reason": "fits"},
    {"name": "Dup", "url": "https://boardx.example/jobs", "kind": "job_board"},
    {"bad": 1}]}), {"model": "mock-x"})
try:
    _sc, _sm = llm.suggest_sources(_or_pool, {"target_titles": "Nurse"}, ["myjobmag"])
    assert _sm == "mock-x" and len(_sc) == 1 and _sc[0]["name"] == "BoardX", _sc
finally:
    llm.chat_auto = _saved_ca3

# Review-band (55-69) jobs: Hybrid/Auto prepares an awaiting-approval draft —
# never auto-approved — while Manual mode prepares nothing automatically
from jobpilot import agent as _agent_mod
_orig_score, _orig_prepare = _agent_mod.score_job, _agent_mod.prepare_application
_prep_calls = []
def _fake_prepare(job_id, profile, auto_approve=False):
    _prep_calls.append({"job_id": job_id, "auto_approve": auto_approve})
    return {"id": "fake-app", "status": "Awaiting approval", "method": "email"}
def _review_score(profile, job):
    return {"score": 60, "band": "Review", "recommendation": "review", "scope": "unknown",
            "explanation": [], "missing": []}
_review_job_id, _ = db.upsert_job({"title": "Accountant", "company": "ProbeCo",
    "url": "https://probe.example/review-band-1", "description": "accountant finance treasury",
    "source": "Probe"})
try:
    _agent_mod.score_job, _agent_mod.prepare_application = _review_score, _fake_prepare
    db.set_settings({"automation_mode": "hybrid"})
    _prep_calls.clear()
    _agent_mod.AGENT._score_and_maybe_apply(_review_job_id, db.get_profile(), db.get_settings())
    assert _prep_calls == [{"job_id": _review_job_id, "auto_approve": False}], _prep_calls
    # Profession gate (2026-12-27 OB/GYN case): the same 55+ review score on
    # an unrelated title must NOT auto-prepare a draft.
    _unrel_job_id, _ = db.upsert_job({"title": "Obstetrician / Gynecologist", "company": "Probe Hospital",
        "url": "https://probe.example/review-band-unrelated", "location": "Nairobi, Kenya",
        "description": "Bachelor of Medicine and Surgery (MBChB). Master of Medicine in Gynecology and Obstetrics. "
                       "Registration with the Kenya Medical Practitioners and Dentists Council (KMPDC).",
        "apply_email": "hr@probe-hospital.example", "source": "Probe"})
    # Real scoring of the unrelated posting (no mocks for the gate itself):
    _unrel_res = score_job(db.get_profile(), dict(db.row("SELECT * FROM jobs WHERE id=?", (_unrel_job_id,))))
    assert _unrel_res["components"]["role"] < 15, _unrel_res
    _prep_calls.clear()
    # (_review_score mock still active: score 60 / review — the gate itself
    # below is the real _local_prepare_ok, so this exercises the block.)
    _agent_mod.AGENT._score_and_maybe_apply(_unrel_job_id, db.get_profile(), db.get_settings())
    assert _prep_calls == [], _prep_calls  # gated: scored/listed only, never drafted
    assert _agent_mod._local_prepare_ok(db.row("SELECT * FROM jobs WHERE id=?", (_unrel_job_id,)),
                                        _unrel_res, db.get_profile())[0] is False
    # Automation-only (v1.1.32): the manual/approval-first mode is gone —
    # a legacy "manual" value normalizes to Hybrid and still auto-prepares
    # relevant jobs at the user's 55 threshold.
    db.set_settings({"automation_mode": "manual"})
    _prep_calls.clear()
    _agent_mod.AGENT._score_and_maybe_apply(_review_job_id, db.get_profile(), db.get_settings())
    assert _prep_calls == [{"job_id": _review_job_id, "auto_approve": False}], _prep_calls
    # Student-enrolment postings are never auto-prepared, whatever the title.
    _stu_res = {"score": 82, "band": "Good match", "recommendation": "eligible", "scope": "local",
                "explanation": [], "missing": [], "components": {"role": 15, "education": 15}}
    _stu_job = {"title": "Accountant Intern", "description": "Continuing student pursuing a Degree in Accounting. Valid introduction letter from your institution required."}
    assert _agent_mod._local_prepare_ok(_stu_job, _stu_res, db.get_profile())[0] is False
    # Internship detection (v1.1.32): intern/attachee titles and unambiguous
    # description phrases match; graduate TRAINEE programmes do not.
    assert _agent_mod._is_internship({"title": "Accountant Intern"}) is True
    assert _agent_mod._is_internship({"title": "NHC Attachee - Finance"}) is True
    assert _agent_mod._is_internship({"title": "Graduate Trainee Accountant"}) is False
    assert _agent_mod._is_internship({"title": "Accountant",
                                      "description": "Students may apply for an industrial attachment"}) is True
    assert _agent_mod._is_internship({"title": "Accountant"}) is False
    # Cloud eligibility gate itself excludes internships (v1.1.32) — a hard
    # reason the AI judge can never override; trainee roles still pass.
    _gate_res = {"score": 85, "recommendation": "eligible", "components": {"role": 15, "education": 15}}
    _met_i, _why_i = _agent_mod._cloud_requirements_met(
        {"title": "Accountant Intern", "description": ""}, _gate_res, db.get_profile())
    assert _met_i is False and any(r.startswith("internship/attachment") for r in _why_i), _why_i
    assert _agent_mod._soft_gate_reasons(_why_i) == [], _why_i  # hard: never AI-overridable
    _met_t, _why_t = _agent_mod._cloud_requirements_met(
        {"title": "Graduate Trainee Accountant", "description": ""}, _gate_res, db.get_profile())
    assert _met_t is True, _why_t
finally:
    _agent_mod.score_job, _agent_mod.prepare_application = _orig_score, _orig_prepare
    db.set_settings({"automation_mode": "hybrid"})

# IMAP search criteria must be a real IMAP date — "(SINCE 14d)" is rejected by
# servers ("Could not parse command"); polling must send e.g. (SINCE 03-Dec-2026)
import re as _re
_search_seen = []
class _FakeIMAP:
    def __init__(self, host, port): pass
    def login(self, user, pw): pass
    def authenticate(self, *a): pass
    def select(self, *a, **k): return "OK", []
    def search(self, charset, criteria):
        _search_seen.append(criteria); return "OK", [b""]
    def logout(self): pass
_orig_imap = _mailer.imaplib.IMAP4_SSL
_mailer.imaplib.IMAP4_SSL = _FakeIMAP
try:
    _got = _mailer.poll_imap({"imap_host": "imap.gmail.com", "imap_port": "993",
                              "imap_user": "me@gmail.com", "imap_pass": "app-pass"}, limit=5)
    assert _got == [], _got
finally:
    _mailer.imaplib.IMAP4_SSL = _orig_imap
assert _search_seen and _re.fullmatch(r"\(SINCE \d{2}-[A-Z][a-z]{2}-\d{4}\)", _search_seen[0]), _search_seen

# Scan workers must (re)score already-applied jobs too: after a profile/scope
# change their match must flip to excluded instead of staying stale forever.
_job_row = db.row("SELECT * FROM jobs WHERE id=?", (jid,))
assert _job_row and app1["id"]
def _fake_fetch_applied():
    return [{k: _job_row.get(k, "") for k in ("title", "company", "description", "requirements",
            "location", "arrangement", "salary", "url", "apply_email", "source", "published_at")}]
_orig_fetcher = _agent_mod.discovery.FETCHERS["myjobmag"]
_agent_mod.discovery.FETCHERS["myjobmag"] = _fake_fetch_applied
db.set_settings({"sources": "myjobmag", "automation_mode": "hybrid"})
db.update_profile({"apply_scope": "restricted", "locations_pref": "Nowhereville"})
try:
    _agent_mod.AGENT.scan_once("test-rescore-applied")
finally:
    _agent_mod.discovery.FETCHERS["myjobmag"] = _orig_fetcher
    db.update_profile({"apply_scope": "all", "locations_pref": "Nairobi, Remote"})
_m = db.row("SELECT * FROM matches WHERE job_id=?", (jid,))
assert _m["recommendation"] == "exclude" and _m["band"] == "Below threshold", _m
assert db.row("SELECT COUNT(*) c FROM applications WHERE job_id=?", (jid,))["c"] == 1  # no duplicate draft

# Manual handoffs are never duplicated for the same job (concurrent-scan race)
_dup_job_id, _ = db.upsert_job({"title": "Handoff Dedup Probe", "company": "ProbeCo",
    "url": "https://probe.example/handoff-dedup-1", "description": "accountant role",
    "location": "Nairobi, Kenya", "source": "Probe"})
_agent_mod.prepare_application(_dup_job_id, db.get_profile())
_agent_mod.prepare_application(_dup_job_id, db.get_profile())
assert db.row("SELECT COUNT(*) c FROM handoffs WHERE job_id=?", (_dup_job_id,))["c"] == 1
assert db.row("SELECT COUNT(*) c FROM applications WHERE job_id=?", (_dup_job_id,))["c"] == 1

# IMAP blocker clears once a later scan completes its inbox check
db.log_activity("inbox", "Inbox check failed", "stale failure detail")
_fail_row = db.row("SELECT created_at FROM activity WHERE kind='inbox' AND title LIKE '%failed%' ORDER BY created_at DESC LIMIT 1")
db.execute("INSERT INTO agent_runs(id,started_at,status,detail) VALUES(?,?,?,?)",
           (db.new_id(), "2999-01-01T00:00:00+00:00", "done", "scheduled: 10 fetched; inbox checked"))
assert "imap-failing" not in [b["id"] for b in blockers_mod.compute(db.get_settings(), db.get_profile())]

# Inbox hygiene: employer replies kept, promos/digests/alerts dropped
assert _mailer.is_employer_reply("Cytonn Investments <investment@cytonn.com>", "Cytonn Monthly – November 2026") is False
assert _mailer.is_employer_reply("MyJobMag <no_reply@myjobmag.co.ke>", "IEBC, Safaricom +250 More") is False
assert _mailer.is_employer_reply("Google <no-reply@accounts.google.com>", "Security alert for you") is False
assert _mailer.is_employer_reply("jobs@iebc.or.ke", "IEBC Job Portal - Application Confirmation") is True
assert _mailer.is_employer_reply("recruitment@excelon.co.ke", "JOB APPLICATION ACKNOWLEDGEMENT") is True
assert _mailer.is_employer_reply("hr@somewhere.com", "Update on your candidacy", known=()) is False
assert _mailer.is_employer_reply("someone@somewhere.com", "Hello there", known=("Britam", "Accountant")) is False
assert _mailer.is_employer_reply("someone@britam.com", "Hello there", known=("Britam",)) is False  # sender-only match is not enough
assert _mailer.is_employer_reply("someone@britam.com", "Update from Britam on your application", known=("Britam",)) is True
assert _mailer.is_employer_reply("Adobe Acrobat <mail@mail.adobe.com>", "Get your documents into shape with just a few clicks", known=("Adobe",)) is False
assert _mailer.classify("JOB APPLICATION ACKNOWLEDGEMENT", "") == "Acknowledgement"

# Restricted mode scans skip global boards entirely (no abroad bucket-fill)
_seen_global = []
def _fake_global():
    _seen_global.append(1); return []
_orig_global = _agent_mod.discovery.FETCHERS["remotive"]
_orig_mj = _agent_mod.discovery.FETCHERS["myjobmag"]
_agent_mod.discovery.FETCHERS["remotive"] = _fake_global
_agent_mod.discovery.FETCHERS["myjobmag"] = lambda: []
db.set_settings({"sources": "remotive,myjobmag", "automation_mode": "hybrid"})
db.update_profile({"apply_scope": "restricted", "locations_pref": "Nairobi, Kenya"})
try:
    _res = _agent_mod.AGENT.scan_once("test-restricted-skip")
finally:
    _agent_mod.discovery.FETCHERS["remotive"] = _orig_global
    _agent_mod.discovery.FETCHERS["myjobmag"] = _orig_mj
    db.update_profile({"apply_scope": "all", "locations_pref": "Nairobi, Remote"})
    db.set_settings({"sources": "remotive,remoteok,arbeitnow,myjobmag,brightermonday,jobwebkenya,careers"})
assert _seen_global == [], "global fetcher must not run in Restricted mode"
assert "skipped 1 global source" in (_res.get("detail") or ""), _res

# IMAP watermark: explicit since_date reaches the SEARCH criteria, and the
# Date header is normalised to ISO UTC (old mail sorts by age, not import time)
import datetime as _dt2
_seen_criteria = []
class _FakeIMAP2:
    def __init__(self, host, port): pass
    def login(self, user, pw): pass
    def authenticate(self, *a): pass
    def select(self, *a, **k): return "OK", []
    def search(self, charset, criteria):
        _seen_criteria.append(criteria); return "OK", [b"42"]
    def fetch(self, mid, spec):
        raw = (b"From: HR <hr@acme.com>\r\nSubject: Interview invitation\r\n"
               b"Date: Wed, 17 Dec 2026 10:00:00 +0300\r\nMessage-ID: <m1@acme.com>\r\n\r\nbody")
        return "OK", [(b"(RFC822.HEADER BODY.PEEK[HEADER])", raw)]
    def logout(self): pass
_mailer.imaplib.IMAP4_SSL = _FakeIMAP2
try:
    _msgs = _mailer.poll_imap({"imap_host": "imap.gmail.com", "imap_port": "993", "imap_user": "u@gmail.com", "imap_pass": "p"},
                              since_date=_dt2.date(2026, 12, 20))
finally:
    _mailer.imaplib.IMAP4_SSL = _orig_imap
assert _seen_criteria == ["(SINCE 20-Dec-2026)"], _seen_criteria
assert len(_msgs) == 1 and _msgs[0]["received_at"].startswith("2026-12-17T07:00:00+00:00"), _msgs

# Vault upload: the category the user picked before adding always wins
import base64 as _b64mod
_h3 = _api_mod.Handler.__new__(_api_mod.Handler)
_cap3 = {}
_h3._ok = lambda obj, code=200: _cap3.update(obj)
db.set_settings({"ai_models_pool": "[]", "ai_api_key": "", "ai_model": ""})
_h3._post("/api/documents", {"filename": "my-cv.pdf", "mime": "application/pdf",
                             "content_b64": _b64mod.b64encode(b"fake-pdf-bytes").decode(), "category": "Certificate"})
assert _cap3.get("category") == "Certificate", _cap3
_h3._post("/api/documents", {"filename": "my-cv.pdf", "mime": "application/pdf",
                             "content_b64": _b64mod.b64encode(b"fake-pdf-bytes").decode(), "category": "BogusType"})
assert _cap3.get("category") == "CV / Resume", _cap3  # invalid choice falls back to auto-classify

# Detail-page enrichment: application email + deadline + quoted subject from
# the end of a posting (listing excerpts omit all three -> manual handoff bug)
assert _disc.find_apply_email("Send your application to vacancies@brookshine.ac.ke. Please quote") == "vacancies@brookshine.ac.ke"
assert _disc.find_deadline("Deadline: Wednesday, 25th November 2026.") == "2026-11-25"
assert _disc.find_deadline("Apply by 30 June 2027 please") == "2027-06-30"
assert _disc.find_subject_quote('Please quote "Finance Officer" in the email subject line.') == "Finance Officer"
assert _disc.find_subject_quote("no quote instruction here") == ""
_future = (_dtmod.date.today() + _dtmod.timedelta(days=30)).strftime("%d %B %Y")
_past = (_dtmod.date.today() - _dtmod.timedelta(days=1)).strftime("%d %B %Y")
def _detail_html(deadline_str):
    return ("<html><body><h1>Finance Officer</h1><p>Method of Application</p>"
            "<p>Send your application letter, detailed CV and certificates to vacancies@brookshine.ac.ke. "
            f'Please quote "Finance Officer" in the email subject line. Deadline: {deadline_str}.</p></body></html>')
_orig_detail_fetch = _agent_mod.discovery._fetch_html_browser
_agent_mod.discovery._fetch_html_browser = lambda url, timeout=15: _detail_html(_future if "brookshine-live" in url else _past)
try:
    _ejob_id, _ = db.upsert_job({"title": "Finance Officer", "company": "Brookshine",
        "url": "https://example.com/brookshine-live-1", "description": "Finance officer role in Nairobi.",
        "location": "Nairobi, Kenya", "source": "Probe"})
    _eapp = _agent_mod.prepare_application(_ejob_id, db.get_profile())
    assert _eapp and _eapp["method"] == "email" and _eapp["recipient"] == "vacancies@brookshine.ac.ke", _eapp
    assert _eapp["subject"] == "Finance Officer", _eapp
    assert db.row("SELECT apply_email FROM jobs WHERE id=?", (_ejob_id,))["apply_email"] == "vacancies@brookshine.ac.ke"  # cached on the row
    _xjob_id, _ = db.upsert_job({"title": "Accounts Clerk", "company": "OldCo Ltd",
        "url": "https://example.com/oldco-expired-1", "description": "Accounts clerk role closing soon in Nairobi.",
        "location": "Nairobi, Kenya", "source": "Probe"})
    assert _agent_mod.prepare_application(_xjob_id, db.get_profile()) is None  # deadline passed -> expired, no handoff
    assert db.row("SELECT status FROM jobs WHERE id=?", (_xjob_id,))["status"] == "expired"
    assert db.row("SELECT COUNT(*) c FROM handoffs WHERE job_id=?", (_xjob_id,))["c"] == 0
finally:
    _agent_mod.discovery._fetch_html_browser = _orig_detail_fetch

# Role alignment: generic seniority words alone must not score full marks —
# a Junior/Senior Music Teacher is not a match for a Junior Accountant target
_mt_prof = dict(profile, target_titles="Junior Accountant, Treasury Accountant, Accountant, Finance Officer")
_mt = score_job(_mt_prof, dict(job, title="JUNIOR & SENIOR SCHOOL MUSIC TEACHER",
                               description="Music teacher required to teach music to classes.",
                               requirements="", salary=""))
assert _mt["components"]["role"] == 3 and _mt["score"] < 55, _mt
assert score_job(_mt_prof, job)["components"]["role"] == 15  # Accountant title still aligns fully

# Rediscover: unlinked found jobs/matches wiped, applied jobs kept
_keep_id, _ = db.upsert_job({"title": "Rediscover Keep Probe", "company": "KeepCo",
    "url": "", "description": "accountant role", "location": "Nairobi, Kenya", "source": "Probe"})
_wipe_id, _ = db.upsert_job({"title": "Rediscover Wipe Probe", "company": "WipeCo",
    "url": "", "description": "accountant role", "location": "Nairobi, Kenya", "source": "Probe"})
db.execute("INSERT INTO matches(id,job_id,score,band,recommendation,created_at) VALUES(?,?,?,?,?,?)",
           (db.new_id(), _wipe_id, 60, "Review", "review", db.now_iso()))
_agent_mod.prepare_application(_keep_id, db.get_profile())
_rr = _agent_mod.AGENT.rediscover()
assert _rr["ok"] and _rr["removed_jobs"] >= 1, _rr
assert db.row("SELECT id FROM jobs WHERE id=?", (_wipe_id,)) is None
assert db.row("SELECT id FROM matches WHERE job_id=?", (_wipe_id,)) is None
assert db.row("SELECT id FROM jobs WHERE id=?", (_keep_id,)) is not None
assert db.row("SELECT COUNT(*) c FROM applications WHERE job_id=?", (_keep_id,))["c"] == 1

# Manual-queue recheck: a posting whose detail page publishes an application
# email converts its handoff into an awaiting-approval email draft
_agent_mod.discovery._fetch_html_browser = lambda url, timeout=15: (
    "<html><body><p>Send your application to vacancies@probe.co.ke. "
    'Please quote "Accounts Clerk" in the email subject line.</p></body></html>')
try:
    _rc = _agent_mod.AGENT.recheck_manual_queue()
finally:
    _agent_mod.discovery._fetch_html_browser = _orig_detail_fetch
assert _rc["converted"] >= 1, _rc
_dup_app = db.row("SELECT * FROM applications WHERE job_id=?", (_dup_job_id,))
assert _dup_app["method"] == "email" and _dup_app["recipient"] == "vacancies@probe.co.ke", _dup_app
assert _dup_app["status"] == "Awaiting approval" and _dup_app["subject"] == "Accounts Clerk", _dup_app
assert db.row("SELECT COUNT(*) c FROM handoffs WHERE job_id=?", (_dup_job_id,))["c"] == 0

# Send-pending sweep: approved (Prepared) drafts are attempted now; with SMTP
# unconfigured in the test DB they are reported not-sent, never silently dropped
db.execute("UPDATE applications SET status='Prepared' WHERE id=?", (_dup_app["id"],))
_sp = _agent_mod.AGENT.send_pending()
assert _sp["checked"] >= 1 and _sp["sent"] == 0 and _sp["failed"] >= 1, _sp

# Discard a pending application: draft + events gone, job itself kept for re-preparing
_h._delete(f"/api/applications/{_dup_app['id']}")
assert db.row("SELECT id FROM applications WHERE id=?", (_dup_app["id"],)) is None
assert db.row("SELECT COUNT(*) c FROM app_events WHERE application_id=?", (_dup_app["id"],))["c"] == 0
assert db.row("SELECT id FROM jobs WHERE id=?", (_dup_job_id,)) is not None
# ...but the job is tombstoned: never re-prepared, hidden from lists, and it
# survives a Rediscover wipe until explicitly restored
assert db.row("SELECT status FROM jobs WHERE id=?", (_dup_job_id,))["status"] == "discarded"
assert _agent_mod.prepare_application(_dup_job_id, db.get_profile()) is None
_h2._get("/api/jobs", {})
assert _dup_job_id not in [j["id"] for j in _cap_list]
_h2._get("/api/jobs", {"band": ["discarded"]})
assert _dup_job_id in [j["id"] for j in _cap_list]
_agent_mod.AGENT.rediscover()
assert db.row("SELECT id FROM jobs WHERE id=?", (_dup_job_id,)) is not None

# Board service addresses are not employer application emails; the posting's
# own apply section wins over page-chrome contacts
assert _agent_mod._usable_board_email("services@myjobmag.co.ke") == ""
assert _agent_mod._usable_board_email("vacancies@brookshine.ac.ke") == "vacancies@brookshine.ac.ke"
assert _agent_mod._apply_section_email("Send your application to hr@acme.co.ke today. Footer: services@myjobmag.co.ke") == "hr@acme.co.ke"
assert _agent_mod._apply_section_email("Footer contact services@myjobmag.co.ke for help") == ""

# Auto-cleaner: old builds/installers/partials/orphans go, newest + user data stay
import os as _os
from jobpilot import cleanup as _cleanup_mod
_croot = tmp / "projroot"; (_croot / "build" / "sub").mkdir(parents=True)
(_croot / "build" / "sub" / "x.bin").write_bytes(b"x" * 100)
(_croot / "release").mkdir(parents=True)
_old_setup = _croot / "release" / "JobPilotAI-v1.0.0-Setup.exe"; _old_setup.write_bytes(b"old")
_new_setup = _croot / "release" / "JobPilotAI-v9.9.9-Setup.exe"; _new_setup.write_bytes(b"new")
_os.utime(_old_setup, (1000000000, 1000000000))
_cdata = tmp / "cdata"; (_cdata / "updates").mkdir(parents=True); (_cdata / "generated").mkdir(parents=True)
(_cdata / "updates" / "partial.exe.download").write_bytes(b"partial")
(_cdata / "generated" / "deadbeef305059ba.txt").write_bytes(b"orphan")
(_cdata / "generated" / f"{app1['id']}.txt").write_bytes(b"keep me")
(_cdata / "jobpilot.db").write_bytes(b"USER DATA")
_cst = _cleanup_mod.cleanup_artifacts(root=_croot, data_dir=_cdata, keep_releases=1)
assert not (_croot / "build").exists() and _new_setup.exists() and not _old_setup.exists(), _cst
assert not (_cdata / "updates" / "partial.exe.download").exists()
assert not (_cdata / "generated" / "deadbeef305059ba.txt").exists() and (_cdata / "generated" / f"{app1['id']}.txt").exists()
assert (_cdata / "jobpilot.db").exists() and _cst["items"] >= 4, _cst

# Email signature appended at send time (providers don't add it on SMTP sends)
_msg = _mailer.build_message({"smtp_from": "me@gmail.com", "email_signature": "Kind regards,\nAmos\n+254700000000"},
                             {}, {"recipient": "hr@acme.com", "subject": "Application",
                                  "body": "Dear team,\nPlease consider me.\nThank you for your consideration.\n"}, [])
_txt = _msg.get_content()
assert "Kind regards," in _txt and _txt.rstrip().endswith("+254700000000"), _txt
_msg2 = _mailer.build_message({"smtp_from": "me@gmail.com"}, {},
                              {"recipient": "hr@acme.com", "subject": "Application", "body": "Dear team,\nHi.\n"}, [])
assert "+254700000000" not in _msg2.get_content()

# Regenerate a pending draft in a chosen style; submitted/closed ones refuse
_orig_status = db.row("SELECT status FROM applications WHERE id=?", (app1["id"],))["status"]
_h._post(f"/api/applications/{app1['id']}/regenerate", {"style": "short"})
assert _captured.get("status") == _orig_status and _captured.get("body", "").lstrip().startswith("Dear"), _captured.get("status")
db.execute("UPDATE applications SET status='Submitted' WHERE id=?", (app1["id"],))
_none, _rerr = _agent_mod.regenerate_application(app1["id"])
assert _none is None and "Submitted" in _rerr, _rerr
db.execute("UPDATE applications SET status=? WHERE id=?", (_orig_status, app1["id"]))

# Bulk discard: applications (submitted protected), handoffs, jobs, filtered
def _mkprobe(title, company, url=""):
    _id, _ = db.upsert_job({"title": title, "company": company, "url": url,
                            "description": "accountant role", "location": "Nairobi, Kenya", "source": "ProbeBulk"})
    return _id
_ba1 = _mkprobe("Bulk App One", "BulkCo1"); _ba2 = _mkprobe("Bulk App Two", "BulkCo2")
_app_b1 = _agent_mod.prepare_application(_ba1, db.get_profile())
_app_b2 = _agent_mod.prepare_application(_ba2, db.get_profile())
_h._post("/api/applications/discard-bulk", {"ids": [_app_b1["id"], _app_b2["id"], "missing-id"]})
assert _captured.get("discarded") == 2 and _captured.get("skipped") == 1, _captured
assert db.row("SELECT status FROM jobs WHERE id=?", (_ba1,))["status"] == "discarded"
_ba3 = _mkprobe("Bulk App Three", "BulkCo3")
_app_b3 = _agent_mod.prepare_application(_ba3, db.get_profile())
db.execute("UPDATE applications SET status='Submitted' WHERE id=?", (_app_b3["id"],))
_h._post("/api/applications/discard-bulk", {"ids": [_app_b3["id"]]})
assert _captured.get("discarded") == 0 and _captured.get("skipped") == 1, _captured
_bh1 = _mkprobe("Bulk Handoff One", "BulkCo4")
_app_bh = _agent_mod.prepare_application(_bh1, db.get_profile())
_hid_row = db.row("SELECT id FROM handoffs WHERE job_id=?", (_bh1,))
assert _hid_row
_h._post("/api/handoffs/discard-bulk", {"ids": [_hid_row["id"]]})
assert _captured.get("discarded") == 1, _captured
assert db.row("SELECT id FROM applications WHERE id=?", (_app_bh["id"],)) is None
assert db.row("SELECT status FROM jobs WHERE id=?", (_bh1,))["status"] == "discarded"
_bj1 = _mkprobe("Bulk Job One", "BulkCo5")
_h._post("/api/jobs/discard-bulk", {"ids": [_bj1]})
assert _captured.get("discarded") == 1, _captured
_bj2 = _mkprobe("Bulk Job Two", "BulkCo6")
db.execute("INSERT INTO matches(id,job_id,score,band,recommendation,created_at) VALUES(?,?,?,?,?,?)",
           (db.new_id(), _bj2, 60, "Review", "review", db.now_iso()))
_h._post("/api/jobs/discard-filtered", {"source": "ProbeBulk"})
assert _captured.get("discarded", 0) >= 1, _captured
assert db.row("SELECT status FROM jobs WHERE id=?", (_bj2,))["status"] == "discarded"
# agent status exposes the next auto-scan time for the Jobs banner
_h._get("/api/agent", {})
assert "next_scan_at" in _captured, _captured.keys()

# Upsert refetch never wipes an enriched email / longer cached description
_uid, _ = db.upsert_job({"title": "Upsert Keep Probe", "company": "KeepCo2", "url": "https://probe.example/upsert-keep",
                         "description": "x" * 5000, "apply_email": "hr@keepco.co.ke", "location": "Nairobi", "source": "Probe"})
_uid2, _ = db.upsert_job({"title": "Upsert Keep Probe", "company": "KeepCo2", "url": "https://probe.example/upsert-keep",
                          "description": "short", "apply_email": "", "location": "Nairobi", "source": "Probe"})
assert _uid == _uid2
_urow = db.row("SELECT apply_email, length(description) AS dl FROM jobs WHERE id=?", (_uid,))
assert _urow["apply_email"] == "hr@keepco.co.ke" and _urow["dl"] >= 5000, _urow

# Skills scoring blends profile coverage with job-skill coverage (broad lists don't dilute)
_broad = dict(profile, skills="Excel, QuickBooks, Accounting, " + ", ".join(f"Skill{i}" for i in range(17)))
assert score_job(_broad, job)["components"]["skills"] >= 12

# Dashboard live-feed counts are present and bounded by all-time totals
_dash = _api_mod.dashboard()
assert "jobs_live" in _dash and "matches_live" in _dash and _dash["jobs_live"] <= _dash["jobs_total"], _dash.get("jobs_live")

# Cloud mode: email-only pipeline — eligible email jobs auto-approve+send,
# no-email listings are skipped entirely (never queued as handoffs)
import os as _osmod
_cloud_prev = _osmod.environ.get("JOBPILOT_CLOUD")
_osmod.environ["JOBPILOT_CLOUD"] = "1"
_orig_mj_fetcher = _agent_mod.discovery.FETCHERS["myjobmag"]
_cloud_desc = "Accountant required. Excel, QuickBooks, accounting, bachelor degree, 3 years experience, salary $6,000. Nairobi."
_cloud_jobs = [
    {"title": "Accountant", "company": "CloudNoEmailCo", "url": "https://probe.example/cloud-noemail",
     "description": _cloud_desc, "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeCloud", "published_at": ""},
    {"title": "Accountant", "company": "CloudEmailCo", "url": "https://probe.example/cloud-email",
     "description": _cloud_desc, "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "hr@cloudemail.co.ke", "source": "ProbeCloud", "published_at": ""},
    {"title": "Accountant", "company": "CloudBoardCo", "url": "https://probe.example/cloud-board",
     "description": _cloud_desc, "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "services@myjobmag.co.ke", "source": "ProbeCloud", "published_at": ""},
    {"title": "Accountant", "company": "CloudDetailCo", "url": "https://probe.example/cloud-detail",
     "description": _cloud_desc, "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeCloud", "published_at": ""},
    {"title": "Soap Sales Rep", "company": "CloudSalesCo", "url": "https://probe.example/cloud-sales",
     "description": "Sales role selling soap products across Nairobi shops. Salary KES 40,000.",
     "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "KES 40,000", "apply_email": "", "source": "ProbeCloud", "published_at": ""},
    {"title": "Vacancies", "company": "CloudGenericCo", "url": "https://probe.example/cloud-generic",
     "description": "CloudGenericCo vacancies. View all jobs at CloudGenericCo. Nairobi.",
     "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeCloud", "published_at": ""},
    {"title": "Join Our Team", "company": "CloudDescCo", "url": "https://probe.example/cloud-desc-role",
     "description": "CloudDescCo is hiring. Nairobi.",
     "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeCloud", "published_at": ""}]
_agent_mod.discovery.FETCHERS["myjobmag"] = lambda: list(_cloud_jobs)
_orig_detail2 = _agent_mod.discovery._fetch_html_browser
_agent_mod.discovery._fetch_html_browser = lambda url, timeout=15: (
    "<html><body><p>Method of application: send your application to hr@clouddetail.co.ke.</p></body></html>"
    if "cloud-detail" in (url or "")
    else "<html><body><p>To apply, email sales@cloudsales.co.ke with your CV.</p></body></html>"
    if "cloud-sales" in (url or "")
    else "<html><body><p>Open Jobs Accountant Office Cleaner</p><p>Method of Application Accountant Job Type Full Time Qualification BCom Experience 2 years Location Nairobi</p><p>To apply, send your application to hr@cloudgeneric.co.ke with your CV. Excel, QuickBooks, accounting, bachelor degree, 3 years experience, salary $6,000, Nairobi.</p></body></html>"
    if "cloud-generic" in (url or "")
    else "<html><body><p>Method of Application Accounts Assistant Job Type Full Time Qualification BCom Experience 2 years Location Nairobi</p><p>To apply, send your application to hr@clouddescrole.co.ke with your CV. Excel, QuickBooks, accounting, bachelor degree, 3 years experience, salary $6,000, Nairobi.</p></body></html>"
    if "cloud-desc-role" in (url or "")
    else "<html><body><p>Apply on our careers page online.</p></body></html>")
db.set_settings({"sources": "myjobmag", "automation_mode": "approval"})  # cloud overrides approval-first to auto
db.update_profile({"full_name": "Jane Doe", "email": "jane@example.com", "phone": "+254711122233",
                   "location": "Nairobi", "apply_scope": "all", "locations_pref": "Nairobi, Remote", "target_titles": "Accountant, Finance Officer",
                   "skills": "Excel, QuickBooks, Accounting", "experience": "4 years accountant",
                   "summary": "Accountant with 4 years experience", "education": "BCom degree, University of Nairobi, 2022",
                   "min_salary": "5000"})
try:
    _cres = _agent_mod.AGENT.scan_once("test-cloud")
finally:
    _agent_mod.discovery.FETCHERS["myjobmag"] = _orig_mj_fetcher
    _agent_mod.discovery._fetch_html_browser = _orig_detail2
    if _cloud_prev is None: _osmod.environ.pop("JOBPILOT_CLOUD", None)
    else: _osmod.environ["JOBPILOT_CLOUD"] = _cloud_prev
_pipe = _cres.get("pipeline") or {}
assert _pipe.get("cloud_skipped_no_email", 0) >= 1, _cres
_capp_row = db.row("SELECT a.* FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='CloudEmailCo'")
assert _capp_row and _capp_row["method"] == "email" and _capp_row["status"] == "Prepared", _capp_row  # auto-approved, send attempted (blocked without creds)
assert db.row("SELECT a.id FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='CloudNoEmailCo'") is None
# Fetch-stage filter: no listed email (or only a board service address) is
# skipped before scoring — counted as cloud_skipped_no_email, never prepared
assert _pipe.get("cloud_skipped_no_email", 0) >= 2, _pipe
assert db.row("SELECT a.id FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='CloudBoardCo'") is None
# Email listed only on the posting detail page: that job HAS a listed email,
# so the cloud fetch pulls it (searched, found, continued) and prepares to it
_dapp_row = db.row("SELECT a.* FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='CloudDetailCo'")
assert _dapp_row and _dapp_row["recipient"] == "hr@clouddetail.co.ke" and _dapp_row.get("origin") == "cloud", _dapp_row
# Widened enrichment: even a non-target fresh listing gets its detail page
# hunted for an employer email (persisted on the job row), though it still
# scores below threshold and is never prepared.
_sales_row = db.row("SELECT apply_email FROM jobs WHERE company='CloudSalesCo'")
assert _sales_row and _sales_row["apply_email"] == "sales@cloudsales.co.ke", _sales_row
assert db.row("SELECT a.id FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='CloudSalesCo'") is None
# Generic-title extraction: a "Vacancies" aggregator page whose detail text
# evidences the Accountant role (role-heading context) is retitled to that
# role before persist/scoring, so it passes the title gate like a specific
# posting — every other gate still applies.
assert _agent_mod._is_generic_title("Vacancies") and _agent_mod._is_generic_title("Submit CVs \u2013 New Recruitment")
assert not _agent_mod._is_generic_title("Accountant") and not _agent_mod._is_generic_title("Senior Accountant")
# Category-only titles that reached employers verbatim ("Application for
# Ongoing Recruitment") are generic; specific roles containing a generic word
# ("Recruitment Officer") are not.
for _gt in ("Ongoing Recruitment", "Ongoing Recruitment (Kenya)",
            "Ongoing Recruitment at Rafiki Wa Maendeleo Trust", "Ongoing Vacancies",
            "Call for Applications", "Vacancy Announcement", "We Are Hiring",
            "Now Hiring", "Open Vacancies", "New Vacancies 2026", "Job Opportunities",
            "Recruitment Drive", "Continuous Hiring"):
    assert _agent_mod._is_generic_title(_gt), _gt
for _st in ("Recruitment Officer", "Treasury Accountant", "Accountant - Ongoing Recruitment"):
    assert not _agent_mod._is_generic_title(_st), _st
assert _agent_mod._draft_names_generic_role(
    "Application for Ongoing Recruitment - CHELOTI AMOS",
    "I am writing to apply for the Ongoing Recruitment position (Kenya).") == "Ongoing Recruitment"
assert not _agent_mod._draft_names_generic_role(
    "Application for Treasury Accountant - Jane Doe",
    "I am writing to apply for the Treasury Accountant position.")
_grow = db.row("SELECT j.title AS title, a.recipient AS recipient, a.origin AS origin FROM jobs j LEFT JOIN applications a ON a.job_id=j.id WHERE j.company='CloudGenericCo'")
assert _grow and _grow["title"] == "Accountant", _grow
assert _grow["recipient"] == "hr@cloudgeneric.co.ke" and _grow["origin"] == "cloud", _grow
# Description evidence for a specific (non-generic) title: "Join Our Team"
# matches no target phrase/root, but its detail text evidences the Accounts
# Assistant role in its Method-of-Application section — retitled before scoring.
assert not _agent_mod._is_generic_title("Join Our Team")
_drow = db.row("SELECT j.title AS title, a.recipient AS recipient, a.origin AS origin FROM jobs j LEFT JOIN applications a ON a.job_id=j.id WHERE j.company='CloudDescCo'")
assert _drow and _drow["title"] == "Accounts Assistant", _drow
assert _drow["recipient"] == "hr@clouddescrole.co.ke" and _drow["origin"] == "cloud", _drow

# Cloud daily report: builds, saves, and emails via the configured sender
_sent_cap = {}
_orig_send, _orig_ready = _agent_mod.mailer.send_email, _agent_mod.mailer.smtp_ready
_agent_mod.mailer.smtp_ready = lambda s: True
_agent_mod.mailer.send_email = lambda settings, profile, application, attachments: (_sent_cap.update(application), "smtp:test")[1]
try:
    _osmod.environ["JOBPILOT_CLOUD"] = "1"  # the daily cloud report is generated in cloud mode
    _rep = _agent_mod.send_report({**db.get_settings(), "report_email": "me@probe.co.ke"}, since_iso="2000-01-01T00:00:00+00:00")
finally:
    _agent_mod.mailer.send_email = _orig_send; _agent_mod.mailer.smtp_ready = _orig_ready
    if _cloud_prev is None: _osmod.environ.pop("JOBPILOT_CLOUD", None)
    else: _osmod.environ["JOBPILOT_CLOUD"] = _cloud_prev
assert _rep["sent"] is True and _sent_cap.get("recipient") == "me@probe.co.ke" and "JobPilot AI cloud-run report" in _rep["report"] and "scheduled cloud runs only" in _rep["report"], _rep.get("detail")
assert Path(_rep["path"]).exists()

# Cloud requirements gate: evidenced senior/management scope and
# under-covered skill sets never auto-send — but a senior-sounding title
# alone never excludes: 'Senior Accountant' asking 3 years for
# accountant-level duties is compatible and passes.
_senior_job = {"title": "Senior Accountant", "company": "CloudSeniorCo", "description": _cloud_desc,
               "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
               "apply_email": "hr@cloudsenior.co.ke", "source": "ProbeCloud", "published_at": ""}
_met_s, _reasons_s = _agent_mod._cloud_requirements_met(_senior_job, score_job(db.get_profile(), _senior_job), db.get_profile())
assert _met_s, _reasons_s
_senior_scope_desc = ("Senior Accountant required. Lead a team of accountants, manage the finance "
                      "department, supervise the accounting staff and own strategic planning. "
                      "Excel, QuickBooks, accounting, bachelor degree, 8+ years experience, salary $6,000.")
_senior_scope_job = {**_senior_job, "company": "CloudSeniorScopeCo", "description": _senior_scope_desc}
_met_ss, _reasons_ss = _agent_mod._cloud_requirements_met(
    _senior_scope_job, score_job(db.get_profile(), _senior_scope_job), db.get_profile())
assert not _met_ss and any("senior/management scope" in r for r in _reasons_ss), _reasons_ss
# Coordination/reporting mentions of a senior PERSON are not this role's scope
# (ICEA Lion 'Associate I: Accounts': "Coordinating closely with the head of
# finance" false-positived as 'heads the finance function').
assert _agent_mod._senior_scope_evidence(
    "coordinating closely with the head of finance, the accounts associate is responsible for bank reconciliations") == ""
assert _agent_mod._senior_scope_evidence(
    "reporting to the head of finance and supporting the finance manager") == ""
assert _agent_mod._senior_scope_evidence(
    "head of finance responsible for leading the finance team") != ""  # genuine owned scope still fires
_coord_job = {"title": "Associate I: Accounts", "company": "CoordCo",
              "description": ("Coordinating closely with the head of finance, responsible for bank "
                              "reconciliations, petty cash and supplier invoices. Bachelor degree, "
                              "1 year experience in accounting."),
              "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
              "salary": "$6,000", "apply_email": "hr@coord.co.ke", "source": "ProbeCloud", "published_at": ""}
_met_c, _reasons_c = _agent_mod._cloud_requirements_met(
    _coord_job, score_job(db.get_profile(), _coord_job), db.get_profile())
assert not any("senior/management scope" in r for r in _reasons_c), _reasons_c
# Level prioritisation is fetch ordering only: junior titles hunt before
# senior-titled ones, neither is excluded by the relevance score.
_rel_j = _disc.hunt_relevance(db.get_profile(), {"title": "Junior Accountant", "description": "", "category": ""})
_rel_s = _disc.hunt_relevance(db.get_profile(), {"title": "Senior Accountant", "description": "", "category": ""})
assert _rel_j > _rel_s, (_rel_j, _rel_s)
_lowcov_job = {"title": "Accountant", "company": "CloudGapCo",
               "description": "Accountant required. Python, JavaScript, SQL, AWS, Docker, Kubernetes, bachelor degree, 3 years experience, salary $6,000.",
               "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
               "apply_email": "hr@cloudgap.co.ke", "source": "ProbeCloud", "published_at": ""}
_met_l, _reasons_l = _agent_mod._cloud_requirements_met(_lowcov_job, score_job(db.get_profile(), _lowcov_job), db.get_profile())
assert not _met_l and any("skills coverage" in r for r in _reasons_l), _reasons_l
_okjob_row = db.row("SELECT * FROM jobs WHERE company='CloudEmailCo'")
assert _okjob_row
_met_ok, _reasons_ok = _agent_mod._cloud_requirements_met(_okjob_row, score_job(db.get_profile(), _okjob_row), db.get_profile())
assert _met_ok, _reasons_ok
# A surviving generic title is a HARD gate reason (never AI-judge overridable):
# unattended sends of "Application for Ongoing Recruitment" are impossible.
_generic_gate_job = {"title": "Ongoing Recruitment", "company": "RafikiProbeCo",
                     "description": _cloud_desc, "requirements": "", "location": "Kenya",
                     "apply_email": "hr@rafikiprobe.co.ke", "source": "ProbeCloud", "published_at": ""}
_met_g, _reasons_g = _agent_mod._cloud_requirements_met(_generic_gate_job, score_job(db.get_profile(), _generic_gate_job), db.get_profile())
assert not _met_g and any("generic" in r for r in _reasons_g), _reasons_g
assert not any("generic" in r for r in _agent_mod._soft_gate_reasons(_reasons_g)), _reasons_g
# Finance-cluster skills count as covered for a finance-focused profile even
# when absent verbatim from the CV (Investment Analyst case, 2026-12-27):
# postings naming financial modelling / valuation / portfolio management
# must not sink an otherwise eligible finance application at the coverage
# gate, while senior-scope/years hard gates still apply unchanged.
from jobpilot.matching import profile_covers_skill as _pcs_fin
_fin_prof = {"full_name": "Test Amos", "email": "amos@example.com", "location": "Nairobi, Kenya",
             "summary": "Treasury Accountant with over 1+ year in accounts payable, payments processing, petty cash control, treasury operations, and reconciliations.",
             "skills": "Treasury Operations, Accounts Payable, Payments Processing, Reconciliations, Bank Reconciliations, Petty Cash, Statutory Compliance, PAYE",
             "education": "Bachelor of Commerce in Finance, Kibabii University, 2017 to 2022",
             "experience": "Managed cash balances, payments, reconciliations, and liquidity planning across 21+ branches. Managed supplier payments and invoice verification.",
             "certifications": "Excel spreadsheet and Google sheets (Saylor academy)",
             "target_titles": "Accountant, Junior Accountant, Treasury Accountant, Accounts Payable, Finance Officer, Reconciliation Officer",
             "remote_pref": "Remote or hybrid", "min_salary": "", "exclusions": "", "cv_text": ""}
for _fs in ("financial modelling", "financial modeling", "valuation", "portfolio management",
            "investment analysis", "investment management", "financial analysis", "forecasting",
            "risk management", "internal controls", "internal audit", "treasury management",
            "cash flow forecasting", "credit analysis", "general ledger", "trial balance",
            "vat", "paye", "financial statements", "management accounting", "petty cash"):
    assert _pcs_fin(_fs, _fin_prof), _fs
_nonfin_prof = {"skills": "Photoshop, photography", "target_titles": "Graphic Designer",
                "summary": "Graphic designer", "experience": "brand design and layouts",
                "education": "Diploma in design", "certifications": "", "cv_text": ""}
assert not _pcs_fin("financial modelling", _nonfin_prof)
assert not _pcs_fin("valuation", _nonfin_prof)
assert "investment-analyst" in _disc.hunt_terms(_fin_prof)
_inv_job = {"title": "Investment Analyst", "company": "Probe Investments",
            "description": ("Investment Analyst required. Bachelor degree in Finance. 3 years experience in investment analysis, "
                            "portfolio management, financial modelling and valuation. Strong Excel, financial reporting, "
                            "data analysis, forecasting, risk management and treasury management skills required."),
            "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "",
            "apply_email": "hr@probeinvest.co.ke", "source": "ProbeCloud", "published_at": ""}
_inv_res = score_job(_fin_prof, _inv_job)
assert _inv_res["components"]["role"] == 15, _inv_res
_met_inv, _reasons_inv = _agent_mod._cloud_requirements_met(_inv_job, _inv_res, _fin_prof)
assert _met_inv and not any("skills coverage" in r for r in _reasons_inv), (_inv_res, _reasons_inv)
_senior_inv_job = {**_inv_job, "description": _inv_job["description"] + " Lead a team of analysts and manage the investment department. 5 years experience required."}
_met_sinv, _reasons_sinv = _agent_mod._cloud_requirements_met(_senior_inv_job, score_job(_fin_prof, _senior_inv_job), _fin_prof)
assert not _met_sinv and any("senior/management scope" in r for r in _reasons_sinv), _reasons_sinv
# That scan produced applications, so the per-run safety net must not fire
assert _pipe.get("backlog_tried", 0) == 0 and _pipe.get("fallback_draft", 0) == 0, _pipe

# Cloud safety net: backlog drain sends a stored gate-passing job (skipping
# cooldown jobs), and the fallback prepares a gate-failed-but-eligible job
# as an approval-only draft — never an unattended send.
_osmod.environ["JOBPILOT_CLOUD"] = "1"
try:
    _prof_full = db.get_profile(); _prof_full["cv_text"] = db.get_cv_text()
    _cool_id, _ = db.upsert_job({"title": "Accountant", "company": "CooldownCo",
        "url": "https://probe.example/cooldown", "description": _cloud_desc, "requirements": "",
        "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
        "apply_email": "hr@cooldown.co.ke", "source": "ProbeCloud", "published_at": ""})
    db.execute("INSERT INTO matches(id,job_id,score,band,recommendation,created_at) VALUES(?,?,?,?,?,?)",
               (db.new_id(), _cool_id, 90, "Strong match", "eligible", db.now_iso()))
    db.set_job_state(_cool_id, "reviewed", "test cooldown", 24)
    _drain_id, _ = db.upsert_job({"title": "Accountant", "company": "DrainGateCo",
        "url": "https://probe.example/drain-gate", "description": _cloud_desc, "requirements": "",
        "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
        "apply_email": "hr@drain.co.ke", "source": "ProbeCloud", "published_at": ""})
    db.execute("INSERT INTO matches(id,job_id,score,band,recommendation,created_at) VALUES(?,?,?,?,?,?)",
               (db.new_id(), _drain_id, 95, "Strong match", "eligible", db.now_iso()))
    _bd_stats = _agent_mod.AGENT._backlog_drain(_prof_full, db.get_settings())
    assert _bd_stats.get("queued", 0) >= 1 and _bd_stats.get("created", 0) >= 1, _bd_stats
    _dapp = db.row("SELECT a.* FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='DrainGateCo'")
    assert _dapp and _dapp["method"] == "email" and _dapp["status"] == "Prepared", _dapp
    assert db.row("SELECT a.id FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='CooldownCo'") is None
    _snet_id, _ = db.upsert_job({"title": "Senior Accountant", "company": "SafetyNetCo",
        "url": "https://probe.example/safety-net", "description": _cloud_desc, "requirements": "",
        "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
        "apply_email": "hr@safetynet.co.ke", "source": "ProbeCloud", "published_at": ""})
    db.execute("INSERT INTO matches(id,job_id,score,band,recommendation,created_at) VALUES(?,?,?,?,?,?)",
               (db.new_id(), _snet_id, 99, "Strong match", "eligible", db.now_iso()))
    _snet_stats = _agent_mod.AGENT._fallback_draft(_prof_full)
    assert _snet_stats.get("created") == 1 and _snet_stats.get("job_id") == _snet_id, _snet_stats
    _snet_app = db.row("SELECT a.* FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.company='SafetyNetCo'")
    assert _snet_app and _snet_app["method"] == "email" and _snet_app["status"] == "Awaiting approval" \
        and _snet_app["recipient"] == "hr@safetynet.co.ke", _snet_app  # approval-only: never auto-sent
    # Fallback drafts are target-title roles only: an off-target job with a
    # higher stored score (Pharmacist, 100) is skipped for the title-matched
    # Accountant backlog job instead of drafting junk for approval.
    _ph_id, _ = db.upsert_job({"title": "Pharmacist", "company": "PharmaCo",
        "url": "https://probe.example/pharma", "description": _cloud_desc, "requirements": "",
        "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
        "apply_email": "hr@pharma.co.ke", "source": "ProbeCloud", "published_at": ""})
    db.execute("INSERT INTO matches(id,job_id,score,band,recommendation,created_at) VALUES(?,?,?,?,?,?)",
               (db.new_id(), _ph_id, 100, "Strong match", "eligible", db.now_iso()))
    _fb2 = _agent_mod.AGENT._fallback_draft(_prof_full)
    assert _fb2.get("job_id") == _cool_id, _fb2
    assert db.row("SELECT id FROM applications WHERE job_id=?", (_ph_id,)) is None
finally:
    if _cloud_prev is None: _osmod.environ.pop("JOBPILOT_CLOUD", None)
    else: _osmod.environ["JOBPILOT_CLOUD"] = _cloud_prev

# Sent-duplicate guard: a listing whose employer+position was already
# submitted (another board's copy) is marked applied and gets no 2nd draft —
# from the scan path or from prepare_application directly.
_gja, _ = db.upsert_job({"title": "Accountant", "company": "GuardCo",
    "url": "https://probe.example/guard-a", "description": _cloud_desc, "requirements": "",
    "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "hr@guard.co.ke", "source": "ProbeGuard", "published_at": ""})
_now_g = db.now_iso()
db.execute("INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,origin,created_at,updated_at,submitted_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
           (db.new_id(), _gja, "Submitted", "email", "hr@guard.co.ke", "Application for Accountant",
            "body", "cover", "[]", _now_g, "local", _now_g, _now_g, _now_g))
# Bypasses upsert's cross-board merge on purpose: this simulates the
# diverged-DB copy (same listing, separate row) once the sent record from
# the other side is present in this database.
_gjb = db.new_id()
db.execute("INSERT INTO jobs(id,title,company,description,requirements,location,arrangement,salary,url,apply_email,source,published_at,dedupe_key,fingerprint,pipeline_state) "
           "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
           (_gjb, "Accountant", "GuardCo", _cloud_desc, "", "Nairobi, Kenya", "On-site", "$6,000",
            "https://probe.example/guard-b", "hr@guard.co.ke", "ProbeGuard", "",
            "https://probe.example/guard-b", "accountant|guardco", "active"))
_gres = _agent_mod.AGENT._score_and_maybe_apply(_gjb, _prof_full, db.get_settings())
assert not (_gres or {}).get("_app"), _gres
assert db.row("SELECT pipeline_state FROM jobs WHERE id=?", (_gjb,))["pipeline_state"] == "applied"
assert db.row("SELECT id FROM applications WHERE job_id=?", (_gjb,)) is None
assert _agent_mod.prepare_application(_gjb, db.get_profile(), auto_approve=False) is None

# Cloud awaiting sweep: drafts passing score+gate+checklist auto-approve and
# send; senior-gate failures stay awaiting for the user.
_osmod.environ["JOBPILOT_CLOUD"] = "1"
try:
    _prof_sw = db.get_profile(); _prof_sw["cv_text"] = db.get_cv_text()
    _sw_id, _ = db.upsert_job({"title": "Accountant", "company": "SweepCo",
        "url": "https://probe.example/sweep-ok", "description": _cloud_desc, "requirements": "",
        "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
        "apply_email": "hr@sweep.co.ke", "source": "ProbeCloud", "published_at": ""})
    _sw_app = _agent_mod.prepare_application(_sw_id, db.get_profile(), auto_approve=False)
    assert _sw_app and _sw_app["status"] == "Awaiting approval", _sw_app
    # Deliberately break the draft content: the cloud sweep must correct /
    # regenerate it before approving, not bounce it back unchanged.
    db.execute("UPDATE applications SET subject='...', body='...', cover_letter='...' WHERE id=?",
               (_sw_app["id"],))
    _sen_id, _ = db.upsert_job({"title": "Senior Accountant", "company": "SweepSeniorCo",
        "url": "https://probe.example/sweep-senior", "description": _senior_scope_desc, "requirements": "",
        "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
        "apply_email": "hr@sweepsenior.co.ke", "source": "ProbeCloud", "published_at": ""})
    _sen_app = _agent_mod.prepare_application(_sen_id, db.get_profile(), auto_approve=False)
    assert _sen_app and _sen_app["status"] == "Awaiting approval", _sen_app
    _sw_int_id, _ = db.upsert_job({"title": "Accountant Intern", "company": "SweepInternCo",
        "url": "https://probe.example/sweep-intern", "description": _cloud_desc, "requirements": "",
        "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
        "apply_email": "hr@sweepintern.co.ke", "source": "ProbeCloud", "published_at": ""})
    _sw_int_app = _agent_mod.prepare_application(_sw_int_id, db.get_profile(), auto_approve=False)
    assert _sw_int_app and _sw_int_app["status"] == "Awaiting approval", _sw_int_app
    _sw_sends = []
    _orig_sm3, _orig_se3 = _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email
    _agent_mod.mailer.smtp_missing = lambda s: []
    _agent_mod.mailer.send_email = lambda settings, prof, application, attachments: (
        _sw_sends.append(application["id"]), "smtp:test:sweep")[1]
    try:
        _sw_stats = _agent_mod.AGENT._approve_awaiting_drafts(_prof_sw, db.get_settings(), limit=200)
        assert _sw_stats.get("queued", 0) >= 1, _sw_stats
        import time as _time_sw
        for _ in range(24):
            if (db.row("SELECT status FROM applications WHERE id=?", (_sw_app["id"],)) or {}).get("status") != "Awaiting approval":
                break
            _time_sw.sleep(0.25)
    finally:
        _agent_mod.mailer.smtp_missing = _orig_sm3; _agent_mod.mailer.send_email = _orig_se3
    # Approved + queued by the sweep (send itself may be CV-blocked in this
    # test env's empty vault — that guard is the submit path's, tested elsewhere)
    assert db.row("SELECT status FROM applications WHERE id=?", (_sw_app["id"],))["status"] in ("Prepared", "Submitted")
    assert db.row("SELECT id FROM app_events WHERE application_id=? AND event='Cloud auto-approved' "
                  "AND detail LIKE '%egenerat%'", (_sw_app["id"],)), "sweep should regenerate the broken draft"
    assert db.row("SELECT status FROM applications WHERE id=?", (_sen_app["id"],))["status"] == "Failed / expired"
    assert db.row("SELECT pipeline_state FROM jobs WHERE id=?", (_sen_id,))["pipeline_state"] == "closed"
    assert _sw_stats.get("discarded", 0) >= 1, _sw_stats
    # Internships are never auto-approved by the cloud sweep (v1.1.32): the
    # draft stays Awaiting for the user's own decision — not sent, not discarded.
    assert db.row("SELECT status FROM applications WHERE id=?", (_sw_int_app["id"],))["status"] == "Awaiting approval"
    assert db.row("SELECT id FROM app_events WHERE application_id=? AND event='Cloud auto-approved'",
                  (_sw_int_app["id"],)) is None
finally:
    if _cloud_prev is None: _osmod.environ.pop("JOBPILOT_CLOUD", None)
    else: _osmod.environ["JOBPILOT_CLOUD"] = _cloud_prev

# Source pacing/credentials: LinkedIn asks once per run and stops on 429;
# ReliefWeb's unapproved-appname 403 parks the source quietly for 7 days
# (retrying immediately once an approved appname is configured).
import io as _io_mod, urllib.error as _ue_mod
_li_calls = []
_li_html = ('<li><a href="https://www.linkedin.com/jobs/view/accountant-test-123?refId=x">x</a>'
            '<h3 class="base-search-card__title">Accountant</h3>'
            '<h4 class="base-search-card__subtitle">TestCo</h4>'
            '<span class="job-search-card__location">Nairobi, Kenya</span>'
            '<time datetime="2026-12-20"></time></li>')
_orig_li_fetch = _agent_mod.discovery._fetch_html_browser
_agent_mod.discovery._fetch_html_browser = lambda url, timeout=20: (_li_calls.append(url), _li_html)[1]
try:
    _li_jobs = _agent_mod.discovery.fetch_linkedin()
    assert len(_li_calls) == 1 and len(_li_jobs) == 1 and _li_jobs[0]["company"] == "TestCo", (_li_calls, _li_jobs)
    _li_calls.clear()
    def _li_429(url, timeout=20):
        _li_calls.append(url)
        raise _ue_mod.HTTPError(url, 429, "Too Many Requests", {}, None)
    _agent_mod.discovery._fetch_html_browser = _li_429
    _li_raised = False
    try:
        _agent_mod.discovery.fetch_linkedin()
    except _ue_mod.HTTPError as _e:
        _li_raised = _e.code == 429
    assert _li_raised and len(_li_calls) == 1, (_li_raised, _li_calls)  # stop, don't hammer
finally:
    _agent_mod.discovery._fetch_html_browser = _orig_li_fetch
_rw_calls = []
def _rw_blocked(url, timeout=25):
    _rw_calls.append(url)
    raise _ue_mod.HTTPError(url, 403, "Forbidden", {},
                            _io_mod.BytesIO(b'{"error":{"message":"You are not using an approved appname."}}'))
_orig_rw_fetch = _agent_mod.discovery._fetch_json
_agent_mod.discovery._fetch_json = _rw_blocked
try:
    db.set_settings({"reliefweb_appname": ""})
    _rw_hunt = _agent_mod.discovery._hunt_state_get("reliefweb_blocked", {}) or {}
    if _rw_hunt.get("appname") == "jobpilot-ai":
        _agent_mod.discovery._hunt_state_set("reliefweb_blocked", {})
    assert _agent_mod.discovery.fetch_reliefweb() == [] and len(_rw_calls) == 1, _rw_calls  # quiet, no raise
    assert _agent_mod.discovery.fetch_reliefweb() == [] and len(_rw_calls) == 1, _rw_calls  # 7-day grace: no retry
    db.set_settings({"reliefweb_appname": "approved-test-app"})
    _rw_data = {"data": [{"fields": {"title": "Accountant", "url": "https://reliefweb.int/node/999",
                                     "source": [{"shortname": "UNDP"}], "country": [{"name": "Kenya"}],
                                     "date": {"first-posted": "2026-12-20"},
                                     "body": "Accountant needed in Nairobi."}}]}
    _agent_mod.discovery._fetch_json = lambda url, timeout=25: (_rw_calls.append(url), _rw_data)[1]
    _rw_jobs = _agent_mod.discovery.fetch_reliefweb()
    assert len(_rw_jobs) == 1 and "appname=approved-test-app" in _rw_calls[-1], (_rw_jobs, _rw_calls)
finally:
    _agent_mod.discovery._fetch_json = _orig_rw_fetch
    db.set_settings({"reliefweb_appname": ""})
    _agent_mod.discovery._hunt_state_set("reliefweb_blocked", {})

# Skills matching is word-boundary based + accounting-aware: "hr" inside
# "through" and "aws" inside "laws" are not skills, and an accounts-payable /
# reconciliations profile covers "accounting" without needing that exact word.
from jobpilot.matching import _skill_present as _skp, profile_covers_skill as _pcs
assert not _skp("hr", "through the other share there")
assert not _skp("aws", "labour laws and draws")
assert _skp("reconciliation", "bank reconciliations required")
assert _pcs("accounting", {"skills": "Accounts Payable, Reconciliations, VAT, PAYE"})
assert not _pcs("accounting", {"skills": "Python, JavaScript, AWS"})
# The unattended gate honours the profile's own stated experience limit.
_cap_job = {"title": "Accountant", "company": "CapCo",
            "description": "Accountant required. Excel, QuickBooks, accounting, 3 years experience, salary $6,000. Nairobi.",
            "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
            "apply_email": "hr@capco.co.ke", "source": "ProbeCloud", "published_at": ""}
_cap_prof = dict(db.get_profile(), max_years_exp="3",
                 experience="Accounts Assistant Feb-Jun 2025", summary="")
_met_cap, _r_cap = _agent_mod._cloud_requirements_met(_cap_job, score_job(_cap_prof, _cap_job), _cap_prof)
assert _met_cap, _r_cap
# Seeded skills-coverage percentage (default 60) actually drives the gate:
# 3 of 5 listed skills covered = 60% passes at 60, fails at 61.
_cov_job = dict(_cap_job, description=_cap_job["description"] + " Python, JavaScript required.")
_cov_res = score_job(_cap_prof, _cov_job)
db.set_settings({"skills_coverage_pct": "61"})
try:
    _met61, _r61 = _agent_mod._cloud_requirements_met(_cov_job, _cov_res, _cap_prof)
    assert not _met61 and any("61%" in r for r in _r61), (_met61, _r61)
finally:
    db.set_settings({"skills_coverage_pct": "60"})
_met60, _r60 = _agent_mod._cloud_requirements_met(_cov_job, _cov_res, _cap_prof)
assert _met60, _r60
# Board boilerplate inside the posting container is stripped from detail bodies.
_detail_html = ("<li id='printable' class='job-description'><p>Never pay for any notarisation, certificate or "
                "assessment as part of any recruitment process. When in doubt, contact us</p>"
                "<p>Accountant role with Excel and QuickBooks. Send CV to jobs@acme.co.ke.</p>"
                "<p>Build your CV for free. Download in different templates.</p></li>")
_det_txt = _disc.extract_detail_text(_detail_html, "MyJobMag", "https://www.myjobmag.co.ke/job/x")
assert "notarisation" not in _det_txt.lower() and "build your cv" not in _det_txt.lower(), _det_txt
assert "Accountant role" in _det_txt and "jobs@acme.co.ke" in _det_txt, _det_txt
# Stale/fake extracted addresses are never usable recipients.
assert not _agent_mod._usable_board_email("Auditor@Accor.This")
assert not _agent_mod._usable_board_email("services@myjobmag.co.ke")
assert _agent_mod._usable_board_email("jobs@peoplelink.co.ke") == "jobs@peoplelink.co.ke"

# Cloud report scope + listed-email-only sending
assert _capp_row.get("origin") == "cloud", _capp_row  # prepared during the cloud scan above
_ljid, _lnew = db.upsert_job({"title": "Accountant", "company": "LocalOnlyCo", "url": "https://probe.example/local-only",
                              "description": _cloud_desc, "location": "Nairobi, Kenya", "apply_email": "hr@localonly.co.ke",
                              "source": "ProbeLocal", "published_at": ""})
_now = db.now_iso()
db.execute("INSERT INTO applications(id,job_id,status,method,recipient,prepared_at,submitted_at,origin,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
           ("localprobeapp", _ljid, "Submitted", "email", "hr@localonly.co.ke", _now, _now, "local", _now, _now))
db.execute("INSERT INTO agent_runs(id,started_at,status,mode,detail,jobs_found) VALUES(?,?,?,?,?,?)",
           ("localproberun", _now, "done", "local", "local-probe-run detail", 7))
_rep_cloud = _agent_mod.build_report(since_iso="2000-01-01T00:00:00+00:00", cloud_only=True)
_rep_local = _agent_mod.build_report(since_iso="2000-01-01T00:00:00+00:00", cloud_only=False)
assert "LocalOnlyCo" not in _rep_cloud and "local-probe-run" not in _rep_cloud, _rep_cloud  # local work never in cloud report
_exp_fetched = sum(r["jobs_found"] or 0 for r in db.rows("SELECT jobs_found FROM agent_runs WHERE mode='cloud' AND started_at>='2000-01-01T00:00:00+00:00'"))
assert f"jobs fetched: {_exp_fetched}" in _rep_cloud, _rep_cloud
assert "LocalOnlyCo" in _rep_local and "local-probe-run" in _rep_local, _rep_local
# A board service address in the listing excerpt is NOT the employer's listed
# email: prepare must ignore it and use the address listed on the posting.
_bjid, _bnew = db.upsert_job({"title": "Accountant", "company": "BoardAddrCo", "url": "https://probe.example/board-addr",
                              "description": _cloud_desc, "location": "Nairobi, Kenya", "apply_email": "services@myjobmag.co.ke",
                              "source": "ProbeBoard", "published_at": ""})
_orig_detail3 = _agent_mod.discovery._fetch_html_browser
_agent_mod.discovery._fetch_html_browser = lambda url, timeout=15: "<html><body><p>Method of application: send your application to hr@boardaddr.co.ke quoting Accountant.</p></body></html>"
try:
    _bapp = _agent_mod.prepare_application(_bjid, db.get_profile(), auto_approve=False)
finally:
    _agent_mod.discovery._fetch_html_browser = _orig_detail3
assert _bapp and _bapp["recipient"] == "hr@boardaddr.co.ke", _bapp
# ...and submit refuses to send to a board service address outright
db.execute("UPDATE applications SET recipient='services@myjobmag.co.ke', status='Prepared' WHERE id=?", (_bapp["id"],))
_okb, _detb = _agent_mod.submit_application(_bapp["id"])
assert _okb is False and _detb == "board-service-address", (_okb, _detb)

# --- attachments + incomplete-draft guards --------------------------------
# CV attachments resolve in a restored vault even when storage_path points at
# another machine's absolute path (GitHub cloud runner).
_cv_bytes = b"%PDF-1.4 fake cv bytes"
db.VAULT_DIR.mkdir(parents=True, exist_ok=True)
_cv_id = "0123456789abcdef0123456789abcdef"
(db.VAULT_DIR / f"{_cv_id}_CV_Probe.pdf").write_bytes(_cv_bytes)
db.execute("INSERT OR REPLACE INTO documents(id,filename,category,mime,size,storage_path,created_at) VALUES(?,?,?,?,?,?,?)",
           (_cv_id, "CV_Probe.pdf", "CV / Resume", "application/pdf", len(_cv_bytes),
            r"C:\Users\OtherPC\AppData\Local\JobPilotAI\data\vault\CV_Probe.pdf", db.now_iso()))
_att_b, _att_n = _agent_mod._cv_attachments()
assert _att_n == ["CV_Probe.pdf"] and _att_b[0][1] == _cv_bytes, (_att_n, _att_b)

# Placeholder AI output ("..." from a free router echoing the schema) must
# never be stored or sent: preparation falls back to the local template...
_fjid, _ = db.upsert_job({"title": "Accountant", "company": "FallbackCo", "url": "https://probe.example/fallback",
                          "description": _cloud_desc, "location": "Nairobi, Kenya",
                          "apply_email": "hr@fallback.co.ke", "source": "ProbeFallback", "published_at": ""})
_orig_gen_smart = _agent_mod._generate_smart
_agent_mod._generate_smart = lambda *a, **k: {"subject": "...", "body": "...\n", "cover_letter": "..."}
try:
    _fapp = _agent_mod.prepare_application(_fjid, db.get_profile(), auto_approve=False)
finally:
    _agent_mod._generate_smart = _orig_gen_smart
assert _fapp and _fapp["subject"].startswith("Application for Accountant"), _fapp
assert len((_fapp.get("body") or "").strip()) > 100 and _fapp["body"].lstrip().startswith("Dear"), _fapp
assert json.loads(_fapp["attachments"]) == ["CV_Probe.pdf"], _fapp["attachments"]
assert "Please find my CV attached" in _fapp["body"]
# ...and submit auto-corrects an already-stored empty/placeholder draft
# instead of bouncing it back, then proceeds to the normal SMTP gate.
db.set_settings({"smtp_host": "", "smtp_port": "", "smtp_user": "", "smtp_pass": "", "smtp_from": ""})
_now2 = db.now_iso()
_badjid, _ = db.upsert_job({"title": "Accountant", "company": "BadDraftCo", "url": "https://probe.example/baddraft",
                            "description": _cloud_desc, "location": "Nairobi, Kenya",
                            "apply_email": "hr@emptyset.co.ke", "source": "ProbeBad", "published_at": ""})
db.execute("INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
           ("baddraft01", _badjid, "Prepared", "email", "hr@emptyset.co.ke", "...", "...\n", "...", "[]", _now2, _now2, _now2))
_okbad, _detbad = _agent_mod.submit_application("baddraft01")
assert _okbad is False and _detbad == "smtp-not-configured", (_okbad, _detbad)
_badrow = db.row("SELECT * FROM applications WHERE id='baddraft01'")
assert _badrow["subject"].startswith("Application for Accountant") and len(_badrow["body"]) > 120, _badrow
assert json.loads(_badrow["attachments"]) == ["CV_Probe.pdf"], _badrow["attachments"]
assert db.row("SELECT id FROM app_events WHERE application_id='baddraft01' AND event='Checklist auto-corrected before send'")
# Generic-title drafts are never sent: with no evidenced role the final send
# gate blocks it back to Awaiting approval; when the posting's own
# Method-of-Application section evidences a role, the job is retitled, the
# draft regenerated ("Application for Finance Accountant") and only then sent.
_gjid, _ = db.upsert_job({"title": "Ongoing Recruitment", "company": "RafikiProbeCo",
                          "url": "https://probe.example/generic-title",
                          "description": "RafikiProbeCo is recruiting. Interested candidates should submit their CVs by email. Excel skills required.",
                          "location": "Kenya", "apply_email": "hr@genericprobe.co.ke",
                          "source": "ProbeGeneric", "published_at": ""})
_gjob = db.row("SELECT * FROM jobs WHERE id=?", (_gjid,))
_ggen = generate(db.get_profile(), _gjob, _att_n)
assert _ggen["subject"].startswith("Application for Ongoing Recruitment"), _ggen["subject"]
assert any("generic recruitment category" in f for f in _agent_mod.checklist_failures(
    _agent_mod.application_checklist(_ggen["subject"], _ggen["body"], _ggen["cover_letter"],
                                     db.get_profile(), _gjob, "hr@genericprobe.co.ke",
                                     _att_b, _att_n, duplicate_ok=True)))
_gnow = db.now_iso()
db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
           ("generictitle01", _gjid, "Prepared", "email", "hr@genericprobe.co.ke",
            _ggen["subject"], _ggen["body"], _ggen["cover_letter"],
            json.dumps(_att_n), _gnow, _gnow, _gnow))
_okg, _detg = _agent_mod.submit_application("generictitle01")
assert _okg is False and _detg == "generic-title", (_okg, _detg)
assert db.row("SELECT status FROM applications WHERE id='generictitle01'")["status"] == "Awaiting approval"
assert db.row("SELECT id FROM app_events WHERE application_id='generictitle01' AND event='Send blocked — generic role title'")
_rjid, _ = db.upsert_job({"title": "Ongoing Vacancies", "company": "RetitleSendCo",
                          "url": "https://probe.example/retitle-send",
                          "description": ("RetitleSendCo vacancies. Method of Application Finance Accountant Job Type Full-time "
                                          "Qualification Bachelor degree Experience 3 years Location Nairobi. "
                                          "Responsibilities include accounts payable, payments processing and reconciliations. Excel required."),
                          "location": "Kenya", "apply_email": "hr@retitlesend.co.ke",
                          "source": "ProbeRetitle", "published_at": ""})
_rjob = db.row("SELECT * FROM jobs WHERE id=?", (_rjid,))
_rgen = generate(db.get_profile(), _rjob, _att_n)
db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
           ("retitlesend01", _rjid, "Prepared", "email", "hr@retitlesend.co.ke",
            _rgen["subject"], _rgen["body"], _rgen["cover_letter"],
            json.dumps(_att_n), _gnow, _gnow, _gnow))
_orig_sm, _orig_se = _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email
_sent_g = []
try:
    _agent_mod.mailer.smtp_missing = lambda s: []
    _agent_mod.mailer.send_email = lambda settings, prof, application, atts: (_sent_g.append(application), "smtp:test:generic")[1]
    _okr, _detr = _agent_mod.submit_application("retitlesend01")
finally:
    _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email = _orig_sm, _orig_se
_rrow = db.row("SELECT a.*, j.title AS job_title FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.id='retitlesend01'")
assert _okr and _detr == "sent", (_okr, _detr, dict(_rrow))
assert _rrow["job_title"] == "Finance Accountant" and _rrow["subject"].startswith("Application for Finance Accountant"), dict(_rrow)
assert "Ongoing Vacancies" not in _rrow["subject"] and "Ongoing Vacancies" not in _rrow["body"]
assert any(s["subject"].startswith("Application for Finance Accountant") and s.get("recipient") == "hr@retitlesend.co.ke" for s in _sent_g), _sent_g

# The pre-approval/pre-send checklist rejects signature-only bodies, dangling
# ellipses, CV-less body text and incomplete contact details; a normal
# generated application passes every item.
_jobrow = db.row("SELECT * FROM jobs WHERE id=?", (_fjid,))
_checks_ok = _agent_mod.application_checklist(_fapp["subject"], _fapp["body"], _fapp["cover_letter"],
                                              db.get_profile(), _jobrow, _fapp["recipient"],
                                              _att_b, _att_n)
assert not _agent_mod.checklist_failures(_checks_ok), _agent_mod.checklist_failures(_checks_ok)
_sig_only = _agent_mod.application_checklist(
    "Application for Accountant", "Best Regards,\nCheloti Amos\nEmail: chelotiamos9@gmail.com",
    _fapp["cover_letter"], db.get_profile(), _jobrow, _fapp["recipient"], _att_b, _att_n)
assert len(_agent_mod.checklist_failures(_sig_only)) >= 3, _sig_only
_ell = _agent_mod.application_checklist(
    _fapp["subject"], _fapp["body"].replace("Thank you", "• Managed branches…\n\nThank you"),
    _fapp["cover_letter"], db.get_profile(), _jobrow, _fapp["recipient"], _att_b, _att_n)
assert any("placeholder" in f.lower() or "ellips" in f.lower() for f in _agent_mod.checklist_failures(_ell)), _ell
_no_cv_ref = generate(db.get_profile(), _jobrow, [])
_checks_nocv = _agent_mod.application_checklist(_no_cv_ref["subject"], _no_cv_ref["body"], _no_cv_ref["cover_letter"],
                                               db.get_profile(), _jobrow, _fapp["recipient"], _att_b, _att_n)
assert any("CV/Resume is attached" in f for f in _agent_mod.checklist_failures(_checks_nocv)), _checks_nocv
# Configured email signature prevails: a cover letter without its own
# contact/sign-off text passes item 9 when a signature is configured (it is
# appended at send — never duplicated into the draft), and fails without one.
_orig_sig = db.get_settings().get("email_signature") or ""
_prof_name = (db.get_profile().get("full_name") or "").strip()
_prof_email = (db.get_profile().get("email") or "").strip()
_cover_nocontact = "\n".join(
    _l for _l in _fapp["cover_letter"].splitlines()
    if not (_prof_name and _prof_name.lower() in _l.lower())
    and not (_prof_email and _prof_email.lower() in _l.lower())
    and not _re.search(r"(?i)kind regards|best regards|warm regards|yours sincerely|yours faithfully|sincerely|regards", _l))
try:
    db.set_settings({"email_signature": ""})
    _ck_nosig = _agent_mod.application_checklist(
        _fapp["subject"], _fapp["body"], _cover_nocontact,
        db.get_profile(), _jobrow, _fapp["recipient"], _att_b, _att_n)
    assert any("Cover letter is complete" in f for f in _agent_mod.checklist_failures(_ck_nosig)), _ck_nosig
    db.set_settings({"email_signature": "Best Regards,\nTest User\nEmail: test@example.com"})
    _ck_sig = _agent_mod.application_checklist(
        _fapp["subject"], _fapp["body"], _cover_nocontact,
        db.get_profile(), _jobrow, _fapp["recipient"], _att_b, _att_n)
    assert not any("Cover letter is complete" in f for f in _agent_mod.checklist_failures(_ck_sig)), _ck_sig
finally:
    db.set_settings({"email_signature": _orig_sig})
# Auto-approval is withheld when the draft cannot pass the checklist (here the
# profile lacks the candidate's name/email, so the cover letter has no contact).
_badprof = {"full_name": "", "email": "", "phone": "", "location": "", "summary": "Accountant",
            "skills": "Excel", "experience": "", "education": "", "certifications": ""}
_noid_jid, _ = db.upsert_job({"title": "Accountant", "company": "NoContactCo", "url": "https://probe.example/nocontact",
                              "description": _cloud_desc, "location": "Nairobi, Kenya",
                              "apply_email": "hr@nocontact.co.ke", "source": "ProbeNoContact", "published_at": ""})
_noid_app = _agent_mod.prepare_application(_noid_jid, _badprof, auto_approve=True)
assert _noid_app and _noid_app["status"] == "Awaiting approval", _noid_app
# Regenerating keeps the current vault CV attached and reports the checklist.
_regen, _regen_err = _agent_mod.regenerate_application(_fapp["id"], style="short")
assert _regen and not _regen_err and json.loads(_regen["attachments"]) == ["CV_Probe.pdf"], (_regen, _regen_err)

# Targeted repair adds missing greeting / CV reference / closing in place,
# preserving the existing personalised content.
_fixed, _fixes, _fchecks = _agent_mod.repair_application_draft({
    "subject": "Application for Accountant - Jane Doe",
    "body": ("I am writing to apply for the Accountant position at FallbackCo. "
             "Accountant with 4 years experience in Excel, QuickBooks, accounting, reconciliations, "
             "payroll support, statutory reporting and financial controls across several branches and offices. "
             "I have delivered accurate monthly reports and supported audits with complete documentation."),
    "cover_letter": _fapp["cover_letter"],
}, db.get_profile(), _jobrow, _fapp["recipient"], _att_b, _att_n)
assert not _agent_mod.checklist_failures(_fchecks), (_fixes, _agent_mod.checklist_failures(_fchecks))
assert "added proper greeting" in _fixes and "added CV attachment reference" in _fixes and "added closing paragraph" in _fixes, _fixes
assert "supported audits" in _fixed["body"] and "Please find my CV attached" in _fixed["body"], _fixed
# Portfolio checklist item: a profile with portfolio_url fails a body that
# lacks the link, repair inserts it before the closing, and the mailer
# appends it at send time when neither body nor signature carries it.
_pfprof = dict(db.get_profile(), portfolio_url=_pf_url)
_ck_pf = _agent_mod.application_checklist(_fapp["subject"], _fapp["body"], _fapp["cover_letter"],
                                          _pfprof, _jobrow, _fapp["recipient"], _att_b, _att_n)
assert any("Portfolio link" in f for f in _agent_mod.checklist_failures(_ck_pf)), _ck_pf
_fixed_pf, _fixes_pf, _fchecks_pf = _agent_mod.repair_application_draft(
    {"subject": _fapp["subject"], "body": _fapp["body"], "cover_letter": _fapp["cover_letter"]},
    _pfprof, _jobrow, _fapp["recipient"], _att_b, _att_n)
assert "added portfolio link" in _fixes_pf and _pf_url in _fixed_pf["body"], (_fixes_pf, _fixed_pf)
assert not _agent_mod.checklist_failures(_fchecks_pf), _agent_mod.checklist_failures(_fchecks_pf)
_msg_pf = _agent_mod.mailer.build_message(
    {"smtp_from": "me@example.com", "email_signature": ""}, _pfprof,
    {"recipient": "hr@probe.example", "subject": "Application for Accountant",
     "body": "Dear Hiring Team,\n\nPlease consider me for the Accountant role.\n\nThank you for your consideration.\n"}, [])
assert _pf_url in _msg_pf.get_content(), _msg_pf.get_content()
_msg_pf2 = _agent_mod.mailer.build_message(
    {"smtp_from": "me@example.com", "email_signature": ""}, _pfprof,
    {"recipient": "hr@probe.example", "subject": "Application for Accountant",
     "body": f"Dear Hiring Team,\n\nPlease consider me. My portfolio is available at {_pf_url}.\n"}, [])
assert _msg_pf2.get_content().count(_pf_url) == 1, _msg_pf2.get_content()
# Updating from the current CV: the deterministic Portfolio: line wins over
# an AI suggestion in merge, and the blockers "fill from CV" fix applies it.
_merged_pf = llm.merge_suggestions({"portfolio_url": _pf_url},
                                   {"portfolio_url": "https://invented.example/"}, "")
assert _merged_pf["portfolio_url"] == _pf_url, _merged_pf
_ok_pf, _detail_pf = blockers_mod.apply_fix(
    "profile-incomplete",
    {"action": "apply_patch", "target": "profile", "patch": {"portfolio_url": _pf_url}},
    db.get_settings(), db.get_profile())
assert _ok_pf and db.get_profile().get("portfolio_url") == _pf_url, (_detail_pf, db.get_profile())
db.update_profile({"portfolio_url": ""})
# v1.1.60 isolation: main's portfolio URL belongs to main only. Simulate the
# v1.1.59 leak state (other profile active, its snapshot + profile id=1 both
# carrying main's URL, backfill marker already set) and assert the repair
# clears the copies while main's own snapshot keeps the URL; re-running the
# backfill must not write id=1 while the other profile is active.
_other_pf = db.create_profile("Other Person", {"full_name": "Other Person", "portfolio_url": _pf_url})
_main_snap = json.loads(db.row("SELECT data FROM person_profiles WHERE id='main'")["data"] or "{}")
_main_snap["portfolio_url"] = _pf_url
db.execute("UPDATE person_profiles SET data=? WHERE id='main'", (json.dumps(_main_snap),))
db.execute("DELETE FROM settings WHERE k IN ('portfolio_url_backfilled','portfolio_url_isolation_fixed')")
db.set_settings({"active_profile_id": _other_pf["id"]})
db.execute("UPDATE profile SET portfolio_url=? WHERE id=1", (_pf_url,))
db._migrate_portfolio_url(db.connect())
_other_snap = json.loads(db.row("SELECT data FROM person_profiles WHERE id=?", (_other_pf["id"],))["data"] or "{}")
assert not str(_other_snap.get("portfolio_url") or "").strip(), _other_snap
assert not str(db.row("SELECT portfolio_url FROM profile WHERE id=1")["portfolio_url"] or "").strip()
_main_snap2 = json.loads(db.row("SELECT data FROM person_profiles WHERE id='main'")["data"] or "{}")
assert _main_snap2.get("portfolio_url") == _pf_url, _main_snap2
db.execute("DELETE FROM settings WHERE k IN ('portfolio_url_backfilled','portfolio_url_isolation_fixed')")
db._migrate_portfolio_url(db.connect())
assert not str(db.row("SELECT portfolio_url FROM profile WHERE id=1")["portfolio_url"] or "").strip()
db.switch_profile("main")
assert db.get_profile().get("portfolio_url") == _pf_url  # main keeps its own URL
db.update_profile({"portfolio_url": ""})
db.delete_profile(_other_pf["id"])
# v1.1.61: the backfill marker is stamped only when a URL is actually found —
# a signature/CV that gains its Portfolio line later must still backfill
# (the old behaviour starved the cloud bundle permanently).
_sig_saved_pf = db.get_settings().get("email_signature") or ""
_pf_doc_saved = [(r["id"], r["extracted_text"]) for r in
                  db.rows("SELECT id,extracted_text FROM documents WHERE extracted_text LIKE '%portfolio%'")]
for _did_pf, _tx_pf in _pf_doc_saved:
    db.execute("UPDATE documents SET extracted_text='' WHERE id=?", (_did_pf,))
try:
    db.set_settings({"email_signature": "Best Regards,\nTester\nEmail: t@example.com"})
    db.execute("DELETE FROM settings WHERE k='portfolio_url_backfilled'")
    db._migrate_portfolio_url(db.connect())
    assert str((db.row("SELECT v FROM settings WHERE k='portfolio_url_backfilled'") or {}).get("v") or "") != "1", \
        "marker must not be stamped when no URL was found"
    assert not str(db.get_profile().get("portfolio_url") or "").strip()
    db.set_settings({"email_signature": "Best Regards,\nTester\nPortfolio: " + _pf_url})
    db._migrate_portfolio_url(db.connect())
    assert db.get_profile().get("portfolio_url") == _pf_url, db.get_profile()
finally:
    for _did_pf, _tx_pf in _pf_doc_saved:
        db.execute("UPDATE documents SET extracted_text=? WHERE id=?", (_tx_pf, _did_pf))
    db.update_profile({"portfolio_url": ""})
    db.set_settings({"email_signature": _sig_saved_pf})

# Previously sent cloud applications that failed the checklist are repaired
# and resent once with the current CV; a repeat sweep doesn't resend them.
_rsjid, _ = db.upsert_job({"title": "Accountant", "company": "ResendProbeCo",
                           "url": "https://probe.example/resendprobe", "description": _cloud_desc,
                           "location": "Nairobi, Kenya", "apply_email": "hr@resendprobe.co.ke",
                           "source": "ProbeResend", "published_at": ""})
_now3 = db.now_iso()
db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,
              attachments,prepared_at,submitted_at,origin,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
           ("resendtest01", _rsjid, "Submitted", "email", "hr@resendprobe.co.ke",
            "...", "...\n", "...", "[]", _now3, _now3, "cloud", _now3, _now3))
_orig_smtp_missing, _orig_send_email = _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email
_resend_calls = []
_agent_mod.mailer.smtp_missing = lambda s: []
_agent_mod.mailer.send_email = lambda settings, prof, application, attachments: (
    _resend_calls.append((application, attachments)), "smtp:test:resend")[1]
try:
    _rs1 = _agent_mod.AGENT.correct_failed_sends()
    _rs2 = _agent_mod.AGENT.correct_failed_sends()
finally:
    _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email = _orig_smtp_missing, _orig_send_email
_mine = [(a, f) for a, f in _resend_calls if a.get("recipient") == "hr@resendprobe.co.ke"]
assert len(_mine) == 1, len(_mine)
_rsapp, _rsfiles = _mine[0]
assert _rsfiles and _rsfiles[0][0] == "CV_Probe.pdf" and _rsfiles[0][1] == _cv_bytes, _rsfiles
assert _rsapp["subject"].startswith("Application for Accountant"), _rsapp["subject"]
assert "This replaces my earlier email" in _rsapp["body"] and "Please find my CV attached" in _rsapp["body"], _rsapp["body"]
_rsrow = db.row("SELECT * FROM applications WHERE id='resendtest01'")
assert _rsrow["status"] == "Submitted" and json.loads(_rsrow["attachments"]) == ["CV_Probe.pdf"], _rsrow
assert db.row("SELECT id FROM app_events WHERE application_id='resendtest01' AND event='Corrected resend sent'")
assert _rs2["resent"] == 0, _rs2
# v1.1.62: a portfolio-only checklist miss never triggers a corrected resend
# (retroactive requirement for sends that passed when no portfolio_url was
# configured) — employers must not get duplicate-looking second emails.
_pfo_jid, _ = db.upsert_job({"title": "Accountant", "company": "PfOnlyProbeCo",
                             "url": "https://probe.example/pfonlyprobe", "description": _cloud_desc,
                             "location": "Nairobi, Kenya", "apply_email": "hr@pfonlyprobe.co.ke",
                             "source": "ProbePfOnly", "published_at": ""})
_pfo_job = db.row("SELECT * FROM jobs WHERE id=?", (_pfo_jid,))
_gen_pfo = generate(db.get_profile(), _pfo_job, _att_n)  # profile pf is "" here: complete body, no link
assert _pf_url not in _gen_pfo["body"]
_now_pfo = db.now_iso()
db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,
              attachments,prepared_at,submitted_at,origin,created_at,updated_at)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
           ("pfonlytest01", _pfo_jid, "Submitted", "email", "hr@pfonlyprobe.co.ke",
            _gen_pfo["subject"], _gen_pfo["body"], _gen_pfo["cover_letter"],
            json.dumps(_att_n), _now_pfo, _now_pfo, "cloud", _now_pfo, _now_pfo))
db.update_profile({"portfolio_url": _pf_url})
_pfo_calls = []
_agent_mod.mailer.smtp_missing = lambda s: []
_agent_mod.mailer.send_email = lambda settings, prof, application, attachments: (
    _pfo_calls.append((application, attachments)), "smtp:test:pfonly")[1]
try:
    _rs_pfo = _agent_mod.AGENT.correct_failed_sends()
finally:
    _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email = _orig_smtp_missing, _orig_send_email
    db.update_profile({"portfolio_url": ""})
assert not [a for a, _f in _pfo_calls if a.get("recipient") == "hr@pfonlyprobe.co.ke"], _pfo_calls
assert not db.row("SELECT id FROM app_events WHERE application_id='pfonlytest01' AND event='Corrected resend sent'")
db.execute("DELETE FROM app_events WHERE application_id='pfonlytest01'")
db.execute("DELETE FROM applications WHERE id='pfonlytest01'")
# v1.1.62 employer matching: acronym/subset variants of the same employer match.
assert _agent_mod._company_match("Kenya Accreditation Service (KENAS)", "KENAS")
assert _agent_mod._company_match("KENAS", "Kenya Accreditation Service (KENAS)")
assert _agent_mod._company_match("Acme", "Acme Holdings Limited")
assert _agent_mod._company_match("Kaimosi Friends University College (KAFUCO)", "Kaimosi Friends University College")
assert not _agent_mod._company_match("Acme Holdings", "Beta Holdings")
assert not _agent_mod._company_match("", "Acme")
assert not _agent_mod._company_match("Acme", "")
# v1.1.62: manual form-assist refuses a position already sent (resendtest01 is
# Submitted for ResendProbeCo/Accountant) instead of opening the form again.
from jobpilot import formfill as _ff_mod
_started_dup, _detail_dup = _ff_mod.start_assist(
    db.row("SELECT * FROM jobs WHERE id=?", (_rsjid,)), {"id": "whatever"}, db.get_profile(), None)
assert _started_dup is False and "Already applied" in _detail_dup, (_started_dup, _detail_dup)

# Eligibility recheck: system-discarded failed drafts that qualify under
# today's gates (finance-skill coverage, investment-analyst phrase) are
# restored to Awaiting approval and sent through the normal sweep+submit
# process; hard-failed (senior scope) drafts stay failed, and a second
# recheck under the same profile/policy fingerprint is a no-op. Skipped
# no-application jobs closed for soft reasons are reset to active once.
_inv_desc_rc = ("Junior Investment Analyst wanted. Bachelor degree in finance required. 1-2 years experience. "
                "Duties: supporting portfolio monitoring, reconciliations, financial reporting, financial modelling, "
                "valuation and preparing investment reports in Excel. Treasury and accounting background an advantage.")
def _failed_draft_rc(title, company, desc, recipient, reason, app_id):
    _jid_rc, _ = db.upsert_job({"title": title, "company": company, "url": f"https://probe.example/{app_id}",
                                "description": desc, "location": "Nairobi, Kenya",
                                "apply_email": recipient, "source": "ProbeRecheck", "published_at": ""})
    _job_rc = db.row("SELECT * FROM jobs WHERE id=?", (_jid_rc,))
    _gen_rc = generate(db.get_profile(), _job_rc, _att_n)
    _ts_rc = db.now_iso()
    db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,created_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
               (app_id, _jid_rc, "Failed / expired", "email", recipient,
                _gen_rc["subject"], _gen_rc["body"], _gen_rc["cover_letter"],
                json.dumps(_att_n), _ts_rc, _ts_rc, _ts_rc))
    db.add_event(app_id, "Discarded — not applicable",
                 f"Cloud sweep discarded this draft: {reason}. It was not sent.")
    db.set_job_state(_jid_rc, "closed", reason, cooldown_hours=0)
    return _jid_rc
_rc_jid1 = _failed_draft_rc("Investment Analyst", "RecheckInvestCo", _inv_desc_rc,
                            "hr@recheckinvest.co.ke", "skills coverage 40% < 60%", "recheckinv01")
_rc_jid2 = _failed_draft_rc("Investment Analyst", "RecheckSeniorCo",
                            _inv_desc_rc.replace("Junior Investment Analyst wanted.", "Investment Analyst.") + " Lead a team of analysts and manage the investment department.",
                            "hr@rechecksenior.co.ke", "senior/management scope (manages a team/department)", "rechecksen01")
_rc_jid3, _ = db.upsert_job({"title": "Investment Analyst", "company": "RecheckSkippedCo", "url": "https://probe.example/recheck-skipped",
                             "description": _inv_desc_rc, "location": "Nairobi, Kenya",
                             "apply_email": "hr@recheckskipped.co.ke", "source": "ProbeRecheck", "published_at": ""})
db.set_job_state(_rc_jid3, "closed", "skills coverage 40% < 60%", cooldown_hours=0)
_rc_prev = _osmod.environ.get("JOBPILOT_CLOUD")
_rc_sm, _rc_se = _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email
_rc_sent = []
try:
    _osmod.environ.pop("JOBPILOT_CLOUD", None)
    _st0 = _agent_mod.AGENT.recheck_failed_applications(db.get_profile(), {"match_threshold": "55"})
    assert _st0["resurrected"] == 0 and _st0["jobs_reset"] == 0, _st0  # local: never unattended
    _osmod.environ["JOBPILOT_CLOUD"] = "1"
    _agent_mod.mailer.smtp_missing = lambda s: []
    _agent_mod.mailer.send_email = lambda settings, prof, application, atts: (_rc_sent.append(application), "smtp:test:recheck")[1]
    _st1 = _agent_mod.AGENT.recheck_failed_applications(db.get_profile(), {"match_threshold": "55"})
    assert _st1["resurrected"] == 1 and _st1["not_qualifying"] >= 1 and _st1["jobs_reset"] >= 1, _st1
    assert db.row("SELECT status FROM applications WHERE id='recheckinv01'")["status"] == "Awaiting approval"
    assert db.row("SELECT status FROM applications WHERE id='rechecksen01'")["status"] == "Failed / expired"
    assert db.row("SELECT pipeline_state FROM jobs WHERE id=?", (_rc_jid3,))["pipeline_state"] == "active"
    _st2 = _agent_mod.AGENT.recheck_failed_applications(db.get_profile(), {"match_threshold": "55"})
    assert _st2["resurrected"] == 0 and _st2["jobs_reset"] == 0, _st2  # fp-excluded: no re-evaluation, no loop
    _aw_rc = _agent_mod.AGENT._approve_awaiting_drafts(db.get_profile(), {"match_threshold": "55"})
    assert _aw_rc["queued"] >= 1, _aw_rc
    # The sweep enqueues to the live Email Agent loop (started by earlier
    # scan tests), which may submit before a manual submit here — poll for
    # Submitted first, otherwise submit through the normal guarded path.
    import time as _time_rc
    for _wait_rc in range(50):
        if db.row("SELECT status FROM applications WHERE id='recheckinv01'")["status"] == "Submitted":
            break
        _time_rc.sleep(0.1)
    if db.row("SELECT status FROM applications WHERE id='recheckinv01'")["status"] != "Submitted":
        _ok_rc, _det_rc = _agent_mod.submit_application("recheckinv01")
        assert _ok_rc and _det_rc == "sent", (_ok_rc, _det_rc)
    assert db.row("SELECT status FROM applications WHERE id='recheckinv01'")["status"] == "Submitted"
    assert any(a.get("subject", "").startswith("Application for Investment Analyst") for a in _rc_sent), _rc_sent
    # Policy bump: a draft already rechecked under the v2 fingerprint is
    # rechecked again under v3 (judge policy changed), then sent normally.
    _rc_jid4 = _failed_draft_rc("Investment Analyst", "RecheckV3Co", _inv_desc_rc,
                                "hr@recheckv3.co.ke", "skills coverage 40% < 60%", "recheckv301")
    _old_fp_rc = "eligibility-recheck-v2-finance-skills:" + _agent_mod._profile_fingerprint(db.get_profile())
    db.add_event("recheckv301", "Eligibility recheck", f"[{_old_fp_rc}] old-policy recheck recorded earlier")
    _st3 = _agent_mod.AGENT.recheck_failed_applications(db.get_profile(), {"match_threshold": "55"})
    assert db.row("SELECT status FROM applications WHERE id='recheckv301'")["status"] == "Awaiting approval", _st3
    _aw3 = _agent_mod.AGENT._approve_awaiting_drafts(db.get_profile(), {"match_threshold": "55"})
    for _wait3 in range(50):
        if db.row("SELECT status FROM applications WHERE id='recheckv301'")["status"] == "Submitted":
            break
        _time_rc.sleep(0.1)
    if db.row("SELECT status FROM applications WHERE id='recheckv301'")["status"] != "Submitted":
        _ok3, _det3 = _agent_mod.submit_application("recheckv301")
        assert _ok3 and _det3 == "sent", (_ok3, _det3)
    assert db.row("SELECT status FROM applications WHERE id='recheckv301'")["status"] == "Submitted"
finally:
    _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email = _rc_sm, _rc_se
    if _rc_prev is None: _osmod.environ.pop("JOBPILOT_CLOUD", None)
    else: _osmod.environ["JOBPILOT_CLOUD"] = _rc_prev

# --- duplicate-email guard: same recipient + same position is never emailed twice
# (same vacancy syndicated on two boards = two job rows/URLs, possibly with
# different company spelling/title casing; only a genuinely different position
# may be emailed to the same recipient again).
_dup_rec = "dupguard@kafuprobe.ac.ke"
_dj1, _ = db.upsert_job({"title": "Accounts Assistant I", "company": "DupProbe KAFU",
                         "url": "https://probe.example/dup-kafu-mjm", "description": _cloud_desc,
                         "location": "Nairobi, Kenya", "apply_email": _dup_rec,
                         "source": "ProbeDup", "published_at": ""})
_dj2, _ = db.upsert_job({"title": "accounts assistant i", "company": "KAFU Dup",
                         "url": "https://probe.example/dup-kafu-cs", "description": _cloud_desc,
                         "location": "Nairobi, Kenya", "apply_email": _dup_rec,
                         "source": "ProbeDup", "published_at": ""})
assert _dj1 != _dj2  # distinct listings must be explicitly guarded at send time
_da1 = _agent_mod.prepare_application(_dj1, db.get_profile(), auto_approve=True)
assert _da1 and _da1["status"] == "Prepared", _da1
_orig_smtp_missing2, _orig_send_email2 = _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email
_dup_calls = []
_agent_mod.mailer.smtp_missing = lambda s: []
_agent_mod.mailer.send_email = lambda settings, prof, application, attachments: (
    _dup_calls.append(application["id"]), "smtp:test:dup")[1]
try:
    _ok_da1, _det_da1 = _agent_mod.submit_application(_da1["id"])
    # Second listing of the same role for the same recipient: preparation is
    # suppressed entirely (marked already-applied) instead of drafting a
    # duplicate for approval.
    _da2 = _agent_mod.prepare_application(_dj2, db.get_profile(), auto_approve=True)
    assert _da2 is None, _da2
    assert db.row("SELECT pipeline_state FROM jobs WHERE id=?", (_dj2,))["pipeline_state"] == "applied"
    # A legacy already-approved Prepared draft is still blocked before SMTP:
    _now_dup = db.now_iso()
    db.execute("INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,origin,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (db.new_id(), _dj2, "Prepared", "email", _dup_rec, _da1["subject"], _da1["body"],
                _da1["cover_letter"], "[]", _now_dup, "local", _now_dup, _now_dup))
    _da2 = db.row("SELECT * FROM applications WHERE job_id=? AND status='Prepared'", (_dj2,))
    assert _da2 and _da2["status"] == "Prepared", _da2
    _chk2 = _agent_mod.application_checklist_for(_da2)
    assert any("No duplicate email" in f for f in _agent_mod.checklist_failures(_chk2)), _chk2
    _ok_da2, _det_da2 = _agent_mod.submit_application(_da2["id"])
    # Same recipient + a genuinely different position IS allowed.
    _dj3, _ = db.upsert_job({"title": "Finance Officer", "company": "DupProbe KAFU",
                             "url": "https://probe.example/dup-kafu-fin", "description": _cloud_desc,
                             "location": "Nairobi, Kenya", "apply_email": _dup_rec,
                             "source": "ProbeDup", "published_at": ""})
    _da3 = _agent_mod.prepare_application(_dj3, db.get_profile(), auto_approve=True)
    assert _da3 and _da3["status"] == "Prepared", _da3
    _ok_da3, _det_da3 = _agent_mod.submit_application(_da3["id"])
    # Same position + a different recipient is allowed too.
    _dj4, _ = db.upsert_job({"title": "Accounts Assistant I", "company": "DupProbe Two",
                             "url": "https://probe.example/dup-other-rec", "description": _cloud_desc,
                             "location": "Nairobi, Kenya", "apply_email": "otherrec@kafuprobe.ac.ke",
                             "source": "ProbeDup", "published_at": ""})
    _da4 = _agent_mod.prepare_application(_dj4, db.get_profile(), auto_approve=True)
    assert _da4 and _da4["status"] == "Prepared", _da4
    _ok_da4, _det_da4 = _agent_mod.submit_application(_da4["id"])
    # Cross-channel company guard: Nairobi copy matches, Eldoret does not yet exist.
    assert _agent_mod._find_sent_duplicate_by_company(
        "DupProbe KAFU Ltd", "Accounts Assistant I", location="Nairobi, Kenya") is not None
    assert _agent_mod._find_sent_duplicate_by_company(
        "DupProbe KAFU", "Accounts Assistant I", location="Eldoret, Kenya") is None
    assert _agent_mod._same_place("Nairobi, Kenya", "Upper Hill, Nairobi") is True
    assert _agent_mod._same_place("Nairobi, Kenya", "Eldoret") is False
    assert _agent_mod._same_place("Nairobi, Kenya", "") is True  # unknown place: conservative
    # Same position + same recipient in a DIFFERENT city is a different posting: allowed.
    _dj5, _ = db.upsert_job({"title": "Accounts Assistant I", "company": "DupProbe KAFU",
                             "url": "https://probe.example/dup-kafu-eldoret", "description": _cloud_desc,
                             "location": "Eldoret, Kenya", "apply_email": _dup_rec,
                             "source": "ProbeDup", "published_at": ""})
    _da5 = _agent_mod.prepare_application(_dj5, db.get_profile(), auto_approve=True)
    assert _da5 and _da5["status"] == "Prepared", _da5
    _ok_da5, _det_da5 = _agent_mod.submit_application(_da5["id"])
finally:
    _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email = _orig_smtp_missing2, _orig_send_email2
assert _ok_da1 and _det_da1 == "sent", (_ok_da1, _det_da1)
assert not _ok_da2 and _det_da2 == "duplicate-position-email", (_ok_da2, _det_da2)
assert db.row("SELECT id FROM app_events WHERE application_id=? AND event='Send blocked - duplicate email for same position'",
              (_da2["id"],))
assert _ok_da3 and _det_da3 == "sent", (_ok_da3, _det_da3)
assert _ok_da4 and _det_da4 == "sent", (_ok_da4, _det_da4)
assert _ok_da5 and _det_da5 == "sent", (_ok_da5, _det_da5)  # Eldoret copy is a different posting
assert _dup_calls == [_da1["id"], _da3["id"], _da4["id"], _da5["id"]], _dup_calls

# Corrected resends are limited to ONE per recipient + position across
# applications (two syndicated submissions of the same role can't each resend).
_resend_dup_rec = "dupresend@probe.co.ke"
_rdj1, _ = db.upsert_job({"title": "Treasury Accountant", "company": "ResendDupOne",
                          "url": "https://probe.example/resend-dup-1", "description": _cloud_desc,
                          "location": "Nairobi, Kenya", "apply_email": _resend_dup_rec,
                          "source": "ProbeResendDup", "published_at": ""})
_rdj2, _ = db.upsert_job({"title": "treasury accountant", "company": "ResendDupTwo",
                          "url": "https://probe.example/resend-dup-2", "description": _cloud_desc,
                          "location": "Nairobi, Kenya", "apply_email": _resend_dup_rec,
                          "source": "ProbeResendDup", "published_at": ""})
_now4 = db.now_iso()
for _rid, _rjid in (("resenddup01", _rdj1), ("resenddup02", _rdj2)):
    db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,
                  attachments,prepared_at,submitted_at,origin,created_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (_rid, _rjid, "Submitted", "email", _resend_dup_rec, "...", "...\n", "...", "[]",
                _now4, _now4, "cloud", _now4, _now4))
_resend_dup_calls = []
_orig_smtp_missing3, _orig_send_email3 = _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email
_agent_mod.mailer.smtp_missing = lambda s: []
_agent_mod.mailer.send_email = lambda settings, prof, application, attachments: (
    _resend_dup_calls.append(application["subject"]), "smtp:test:resenddup")[1]
try:
    _rdup_res = _agent_mod.AGENT.correct_failed_sends()
    _rdup_res2 = _agent_mod.AGENT.correct_failed_sends()
finally:
    _agent_mod.mailer.smtp_missing, _agent_mod.mailer.send_email = _orig_smtp_missing3, _orig_send_email3
assert len(_resend_dup_calls) == 1 and _resend_dup_calls[0].startswith("Application for Treasury Accountant"), _resend_dup_calls
assert _rdup_res["resent"] == 1 and _rdup_res["duplicate_blocked"] == 1, _rdup_res
assert db.row("SELECT id FROM app_events WHERE application_id='resenddup01' AND event='Corrected resend sent'")
assert not db.row("SELECT id FROM app_events WHERE application_id='resenddup02' AND event='Corrected resend sent'")
assert db.row("SELECT id FROM app_events WHERE application_id='resenddup02' AND event='Duplicate resend skipped'")
assert _rdup_res2["resent"] == 0 and _rdup_res2["duplicate_blocked"] == 0, _rdup_res2

# Remote command hub snapshot: written safely into the data dir, includes
# stats/applications/reports, and never leaks credentials.
_hub_path = _agent_mod.write_hub_status("scan", {"ok": True, "detail": "probe"})
assert _hub_path and _hub_path.exists()
_hub_txt = _hub_path.read_text(encoding="utf-8")
_hub_data = json.loads(_hub_txt)
assert _hub_data["last_action"]["mode"] == "scan" and _hub_data["stats"]["cloud_sent_total"] >= 1, _hub_data
assert _hub_data["recent_applications"] and _hub_data["profile"]["full_name"] == "Jane Doe", _hub_data
assert "smtp_pass" not in _hub_txt and "ai_api_key" not in _hub_txt
assert "top-secret-pass" not in _hub_txt and "ocr-secret-key" not in _hub_txt and "keep-me" not in _hub_txt

# --- New Kenyan sources, Cloudflare email decoding and hunt rotation ------
def _cf_hex(email, key=0x5a):
    return bytes([key] + [ord(c) ^ key for c in email]).hex()

_cf_addr = "hr@jobwebprobe.co.ke"
_cf_html = ('<html><body><p>Send your CV to the address below.</p>'
            f'<a href="/cdn-cgi/l/email-protection" data-cfemail="{_cf_hex(_cf_addr)}">'
            '[email&#160;protected]</a></body></html>')
assert _disc.decode_cf_emails(_cf_html) == [_cf_addr], _disc.decode_cf_emails(_cf_html)
assert _disc.extract_apply_email_from_html(_cf_html) == _cf_addr
assert _disc.decode_cf_emails("<p>No obfuscated email here.</p>") == []

_cstaff_xml = """<rss><channel>
<item><title>Assistant Accountant I Job KAFU</title>
<link>https://www.corporatestaffing.co.ke/assistant-accountant-kafu/</link>
<pubDate>Thu, 17 Dec 2026 08:00:00 +0000</pubDate>
<content:encoded><![CDATA[<p>KAFU seeks an Assistant Accountant. Send your CV to exterpost3@kafu.ac.ke. Deadline: 5 January 2027.</p>]]></content:encoded></item>
<item><title>Accountant Job Probe Co</title>
<link>https://www.corporatestaffing.co.ke/accountant-probe/</link>
<pubDate>Fri, 18 Dec 2026 08:00:00 +0000</pubDate>
<description><![CDATA[<p>Apply via https://portal.example/apply</p>]]></description></item>
</channel></rss>"""
_cstaff = _disc.parse_corporate_staffing_feed(_cstaff_xml)
assert len(_cstaff) == 2, _cstaff
assert _cstaff[0]["title"] == "Assistant Accountant I" and _cstaff[0]["company"] == "KAFU", _cstaff[0]
assert _cstaff[0]["apply_email"] == "exterpost3@kafu.ac.ke" and _cstaff[0]["closing_at"] == "2027-01-05", _cstaff[0]
assert _cstaff[0]["published_at"] == "2026-12-17" and _cstaff[0]["source"] == "Corporate Staffing", _cstaff[0]
assert _cstaff[1]["apply_email"] == "" and _cstaff[1]["company"] == "Probe Co", _cstaff[1]

_ap_items = [
    {"id": "1", "title": "Treasury Accountant", "company": "Probe Bank",
     "category": "Accounting & finance", "location": "Nairobi", "country": "KE",
     "employmentType": "FULL_TIME", "summary": "",
     "canonicalUrl": "https://www.ajiraplex.com/jobs/treasury-probe",
     "publishedAt": "2026-12-17T07:00:00+00:00", "deadline": "2027-01-10T20:59:59+00:00"},
    {"id": "2", "title": "Sales Executive", "company": "Probe Ltd",
     "category": "Sales", "location": "Nairobi", "country": "KE",
     "canonicalUrl": "https://www.ajiraplex.com/jobs/sales-probe",
     "summary": "Send CV to jobs@salesprobe.co.ke. Deadline: 20 December 2026."},
]
_ap = _disc.parse_ajiraplex_json(_ap_items)
assert len(_ap) == 2 and _ap[0]["title"] == "Treasury Accountant", _ap
assert _ap[0]["location"] == "Nairobi" and _ap[0]["published_at"] == "2026-12-17", _ap[0]
assert _ap[0]["closing_at"] == "2027-01-10" and _ap[0]["source"] == "Ajiraplex", _ap[0]
assert _ap[1]["apply_email"] == "jobs@salesprobe.co.ke" and _ap[1]["closing_at"] == "2026-12-20", _ap[1]

# Ajiraplex fetcher detail-enriches only profile-relevant listings.
_orig_ajira_json, _orig_ajira_enrich = _disc._fetch_json, _disc._ajiraplex_enrich
_disc._fetch_json = lambda url, timeout=20, headers=None: {"jobs": list(_ap_items)}
_disc._ajiraplex_enrich = lambda job, timeout=15: (
    {**job, "apply_email": "hr@treasuryprobe.co.ke"} if "treasury-probe" in job["url"] else job)
try:
    _ap_fetched = _disc.fetch_ajiraplex()
finally:
    _disc._fetch_json, _disc._ajiraplex_enrich = _orig_ajira_json, _orig_ajira_enrich
assert [j["title"] for j in _ap_fetched] == ["Treasury Accountant"], _ap_fetched
assert _ap_fetched[0]["apply_email"] == "hr@treasuryprobe.co.ke", _ap_fetched

# MyJobMag pulls the fresh XML feed in addition to rotated title pages.
_mj_xml = """<rss><channel><item><title>Credit Officer at Probe Microfinance</title>
<link>https://www.myjobmag.co.ke/job/credit-officer-probe</link>
<pubDate>Thu, 17 Dec 2026 08:00:00 +0000</pubDate>
<description><![CDATA[<p>Credit analysis role. Send CV to hr@probemicro.co.ke.</p>]]></description>
</item></channel></rss>"""
_orig_mj_fetch2 = _disc._fetch_html
_disc._fetch_html = lambda url, timeout=20: (
    _mj_xml if url.endswith("jobsxml.xml") else
    (_mj_html if "jobs-by-title/accountant" in url else (_ for _ in ()).throw(OSError("blocked"))))
try:
    _mj_feed_jobs = _disc.fetch_myjobmag()
finally:
    _disc._fetch_html = _orig_mj_fetch2
assert any(j["url"].endswith("credit-officer-probe") and j["apply_email"] == "hr@probemicro.co.ke"
           for j in _mj_feed_jobs), _mj_feed_jobs

# Profile-driven hunting rotates terms/pages and targets finance clusters.
_hunt_prof = {"target_titles": "Treasury Accountant, Accounts Assistant"}
_ht = _disc.hunt_terms(_hunt_prof)
assert _ht[:2] == ["treasury-accountant", "accounts-assistant"] and "credit-officer" in _ht, _ht
assert _disc.hunt_terms({"target_titles": "Music Teacher"}) == ["music-teacher"]
assert _disc.hunt_target(_hunt_prof, {"title": "Credit Officer", "description": "", "category": ""})
assert not _disc.hunt_target(_hunt_prof, {"title": "Music Teacher", "description": "", "category": ""})
assert _disc._rotate(["a", "b", "c", "d"], 1, 2) == ["a", "b"]
assert _disc._rotate(["a", "b", "c", "d"], 2, 2) == ["c", "d"]
assert _disc._rotate(["a", "b", "c", "d"], 3, 2) == ["a", "b"]
_tday = _dtmod.date.today()
assert _disc._job_is_fresh({"published_at": (_tday - _dtmod.timedelta(days=3)).isoformat()})
assert not _disc._job_is_fresh({"published_at": (_tday - _dtmod.timedelta(days=40)).isoformat()})
assert _disc._job_is_fresh({"published_at": (_tday - _dtmod.timedelta(days=40)).isoformat(),
                            "closing_at": (_tday + _dtmod.timedelta(days=5)).isoformat()})
assert not _disc._job_is_fresh({"published_at": _tday.isoformat(),
                                "closing_at": (_tday - _dtmod.timedelta(days=1)).isoformat()})
assert _disc._job_is_fresh({"published_at": ""})  # undated kept; no guessed dates

# Two-lane source cadence: fast email-rich boards always due; slow lane alternates.
_disc._hunt_state_set("due:careerpoint", 7)
assert _agent_mod._source_due("careerpoint") is True
_disc._hunt_state_set("due:remoteok", 1)
assert _agent_mod._source_due("remoteok") is True   # tick 2 -> due
_disc._hunt_state_set("due:remoteok", 2)
assert _agent_mod._source_due("remoteok") is False  # tick 3 -> slow lane rests

# ATS parsers (Ashby / Recruitee / SmartRecruiters / Workday list)
_ash = _disc.parse_ashby_json({"jobs": [{"title": "Accountant", "companyName": "AshCo",
    "descriptionHtml": "<p>Send CV to jobs@ashco.com</p>", "locationName": "Nairobi",
    "applyUrl": "https://jobs.ashbyhq.com/ashco/1", "publishedAt": "2026-12-01T00:00:00Z"}]}, "AshCo")
assert _ash and _ash[0]["title"] == "Accountant" and _ash[0]["apply_email"] == "jobs@ashco.com", _ash
_rec = _disc.parse_recruitee_json({"offers": [{"title": "Finance Officer", "company": "RecCo",
    "description": "<p>Excel role</p>", "location": {"city": "Nairobi", "country": "Kenya"},
    "careers_url": "https://recco.recruitee.com/o/1", "created_at": "2026-12-02"}]}, "RecCo")
assert _rec and _rec[0]["location"] == "Nairobi, Kenya" and _rec[0]["url"].endswith("/o/1"), _rec
_sr = _disc.parse_smartrecruiters_json({"content": [{"name": "Treasury Analyst",
    "company": {"name": "SrCo"}, "location": {"fullLocation": "Nairobi, Kenya"},
    "applyUrl": "https://jobs.smartrecruiters.com/SrCo/1",
    "jobAd": {"sections": {"description": {"content": "<p>Reconciliations and Excel.</p>"}}}}]}, "SrCo")
assert _sr and _sr[0]["company"] == "SrCo" and "Reconciliations" in _sr[0]["description"], _sr
_wd = _disc.parse_workday_list_json({"jobPostings": [{"title": "Accounts Assistant",
    "externalPath": "/job/Nairobi/Accounts-Assistant_R-1",
    "bulletFields": ["Nairobi, Kenya", "Full time"]}]}, "WdCo", "https://wdco.wd1.myworkdayjobs.com")
assert _wd and _wd[0]["location"] == "Nairobi, Kenya" and _wd[0]["url"].endswith("Accounts-Assistant_R-1"), _wd
assert _disc._ats_target("https://jobs.ashbyhq.com/acme")[0] == "ashby"
assert _disc._ats_target("https://acme.recruitee.com/careers")[0] == "recruitee"
assert _disc._ats_target("https://jobs.smartrecruiters.com/Acme")[0] == "smartrecruiters"
_wdt = _disc._ats_target("https://acme.wd1.myworkdayjobs.com/en-US/Careers/jobs")
assert _wdt[0] == "workday" and _wdt[2][0] == "Careers", _wdt

# SerpApi/Adzuna removed entirely (key signups demanded card/phone verification)
assert "serpapi" not in _disc.FETCHERS and "adzuna" not in _disc.FETCHERS

# Keyless free APIs: Jobicy + Himalayas parsers (live-checked shapes)
_jb = _disc.parse_jobicy_json({"jobs": [{"jobTitle": "Finance Officer", "companyName": "JbCo",
    "jobDescription": "<p>Excel and reconciliations. Apply via Jobicy.</p>", "jobGeo": "Worldwide",
    "salaryMin": 40000, "salaryMax": 60000, "salaryCurrency": "USD",
    "url": "https://jobicy.com/jobs/1", "pubDate": "2026-12-20 10:00:00"}]})
assert _jb and _jb[0]["source"] == "Jobicy" and _jb[0]["published_at"] == "2026-12-20" \
    and "USD 40000" in _jb[0]["salary"], _jb
_hm = _disc.parse_himalayas_json({"jobs": [{"title": "Accountant", "companyName": "HmCo",
    "description": "<p>Remote accounting role.</p>", "locationRestrictions": ["Kenya", {"name": "Worldwide"}],
    "applicationLink": "https://himalayas.app/companies/hmco/jobs/accountant",
    "pubDate": "2026-12-19", "minSalary": 50000}]})
assert _hm and _hm[0]["source"] == "Himalayas" and "Kenya" in _hm[0]["location"] \
    and _hm[0]["url"].endswith("/jobs/accountant") and _hm[0]["published_at"] == "2026-12-19", _hm
_hm2 = _disc.parse_himalayas_json({"jobs": [{"title": "Epoch Role", "companyName": "EpCo",
    "description": "x" * 30, "applicationLink": "https://himalayas.app/j/1", "pubDate": 1796179200}]})
assert _hm2 and _hm2[0]["published_at"][:4] == "2026" and _hm2[0]["published_at"][4] == "-", _hm2
assert "jobicy" in _disc.FETCHERS and "himalayas" in _disc.FETCHERS and "wwr" in _disc.FETCHERS

# Reply-driven learning boosts hunt relevance for employers who replied
_agent_mod._note_reply_employer("ReplyBoostCo")
assert _disc.hunt_relevance({}, {"title": "Zzzzz Role", "company": "ReplyBoostCo",
                                 "description": "", "category": ""}) >= 5

# Guarded form-submit helpers: required-field safety (pure, no browser)
from jobpilot import formsubmit as _fs
assert _fs.enabled({"form_autosubmit_enabled": "true"}) is True
assert _fs.enabled({}) is False and _fs.daily_cap({}) == 3
_prof_fs = {"full_name": "Jane Doe", "email": "jane@example.com", "phone": "0700000000"}
_fields_fs = [
    {"required": True, "type": "email", "name": "email", "label": "Email", "value": "", "tag": "input"},
    {"required": True, "type": "select", "name": "country", "label": "Country", "value": "", "tag": "select"},
    {"required": True, "type": "text", "name": "salary", "label": "Expected salary", "value": "", "tag": "input"},
    {"required": False, "type": "text", "name": "notes", "label": "Notes", "value": "", "tag": "input"},
]
_bad_fs = _fs.required_unmapped(_fields_fs, _prof_fs, {})
assert "Country" in _bad_fs and "Expected salary" in _bad_fs and "Email" not in _bad_fs, _bad_fs
_ok_fs, _why_fs, _shot_fs = _fs.attempt({}, _prof_fs, {}, {"form_autosubmit_enabled": "false"})
assert not _ok_fs and "disabled" in _why_fs, (_ok_fs, _why_fs)

# Source migration adds the new email-rich local boards to existing installs.
import sqlite3 as _sqlite3
_mc = _sqlite3.connect(":memory:")
_mc.execute("CREATE TABLE settings(k TEXT PRIMARY KEY, v TEXT)")
_mc.execute("INSERT INTO settings(k,v) VALUES('sources','myjobmag,brightermonday,jobwebkenya,careers')")
db._migrate_sources(_mc)
_msrc = _mc.execute("SELECT v FROM settings WHERE k='sources'").fetchone()[0]
assert all(x in _msrc.split(",") for x in ("careerpoint", "jobsinkenya", "corporate_staffing",
                                             "ajiraplex", "fuzu", "linkedin", "reliefweb",
                                             "jobicy", "himalayas", "wwr",
                                             "vacancyco", "workke", "jobooro",
                                             "careerjet", "pigiame", "jobinkenya",
                                             "atomcareer", "joballer", "internshipske",
                                             "campusbiz", "cazini", "employd",
                                             "sslrecruitment", "earlyhr")), _msrc
assert "serpapi" not in _msrc.split(",") and "adzuna" not in _msrc.split(","), _msrc
assert "indeedke" not in _msrc.split(","), _msrc  # v9 strips the dead-DNS source
assert _mc.execute("SELECT v FROM settings WHERE k='sources_version'").fetchone()[0] == "12"
# Seeded employer watchlist: fills an empty career_pages once, never overwrites user edits
_mc.execute("CREATE TABLE IF NOT EXISTS settings2(k TEXT PRIMARY KEY, v TEXT)")
_cp = _mc.execute("SELECT v FROM settings WHERE k='career_pages'").fetchone()
db._migrate_career_pages(_mc)
_cp2 = _mc.execute("SELECT v FROM settings WHERE k='career_pages'").fetchone()[0]
assert "safaricom.co.ke/careers" in _cp2 and "kcbgroup.com/careers" in _cp2, _cp2
assert all(x in _cp2 for x in ("summitrecruitment.com/careers", "peoplelink.co.ke/jobs",
                                "psckjobs.go.ke", "centralbank.go.ke/careers",
                                "kpa.co.ke/careers", "nssf.or.ke/careers",
                                "strathmore.edu/vacancies", "carrefourkenya.com/careers",
                                "bidcoafrica.com/careers")), _cp2
_mc.execute("UPDATE settings SET v='https://custom.example/careers' WHERE k='career_pages'")
db._migrate_career_pages(_mc)
assert _mc.execute("SELECT v FROM settings WHERE k='career_pages'").fetchone()[0] == "https://custom.example/careers"
# v2 -> v3: defaults appended after (not instead of) the user's pages.
_mc.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('career_pages_version','2')")
_mc.execute("UPDATE settings SET v='https://custom.example/careers\nhttps://www.safaricom.co.ke/careers' WHERE k='career_pages'")
db._migrate_career_pages(_mc)
_cp3 = _mc.execute("SELECT v FROM settings WHERE k='career_pages'").fetchone()[0]
assert _cp3.startswith("https://custom.example/careers") and "kpa.co.ke/careers" in _cp3 \
    and "nssf.or.ke/careers" in _cp3, _cp3[:200]
assert _mc.execute("SELECT v FROM settings WHERE k='career_pages_version'").fetchone()[0] == "3"
_mc.close()

# Stored employer emails survive detail pages that omit/fail the email, and
# Cloudflare-obfuscated detail emails (JobWebKenya) are decoded.
_sjid, _ = db.upsert_job({"title": "Treasury Accountant", "company": "StoredEmailProbeCo",
    "url": "https://probe.example/stored-email-probe", "description": "Treasury accountant role in Nairobi. " * 4,
    "location": "Nairobi, Kenya", "apply_email": "jobs@storedprobe.co.ke",
    "source": "ProbeStored", "published_at": ""})
_orig_browser_se = _disc._fetch_html_browser
_disc._fetch_html_browser = lambda url, timeout=15: "<html><body><p>Apply via our online portal.</p></body></html>"
try:
    _em_s, _cl_s, _q_s = _agent_mod._enrich_job_listing(
        db.row("SELECT * FROM jobs WHERE id=?", (_sjid,)), force=True)
finally:
    _disc._fetch_html_browser = _orig_browser_se
assert _em_s == "jobs@storedprobe.co.ke", _em_s
assert db.row("SELECT apply_email FROM jobs WHERE id=?", (_sjid,))["apply_email"] == "jobs@storedprobe.co.ke"

def _browser_down(url, timeout=15):
    raise OSError("network down")
_disc._fetch_html_browser = _browser_down
try:
    _em_f, _cl_f, _q_f = _agent_mod._enrich_job_listing(
        db.row("SELECT * FROM jobs WHERE id=?", (_sjid,)), force=True)
finally:
    _disc._fetch_html_browser = _orig_browser_se
assert _em_f == "jobs@storedprobe.co.ke", _em_f

_wjid, _ = db.upsert_job({"title": "Accountant", "company": "CFProbeCo",
    "url": "https://probe.example/cf-probe", "description": "Accountant role in Nairobi.",
    "location": "Nairobi, Kenya", "source": "JobWebKenya", "published_at": ""})
_cf_email = "hr@cfprobe.co.ke"
_cf_detail = (f'<html><body><main><p>Accountant role at CFProbe.</p>'
              f'<a data-cfemail="{_cf_hex(_cf_email)}">Apply</a></main></body></html>')
_disc._fetch_html_browser = lambda url, timeout=15: _cf_detail
try:
    _em_c, _cl_c, _q_c = _agent_mod._enrich_job_listing(
        db.row("SELECT * FROM jobs WHERE id=?", (_wjid,)), force=True)
finally:
    _disc._fetch_html_browser = _orig_browser_se
assert _em_c == _cf_email, _em_c
assert db.row("SELECT apply_email FROM jobs WHERE id=?", (_wjid,))["apply_email"] == _cf_email

# Manual queue: stored-email handoffs convert with zero network, unattended
# auto-send still enforces threshold/senior gates, eligible ones queue.
def _seed_manual_probe(app_id, job_id, url):
    _now = db.now_iso()
    db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,
                  attachments,prepared_at,submitted_at,origin,created_at,updated_at)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
               (app_id, job_id, "Manual action required", "manual", "", "", "", "", "[]",
                _now, "", "cloud", _now, _now))
    db.execute("""INSERT INTO handoffs(id,job_id,application_id,url,reason,remaining,status,deadline,created_at)
                  VALUES(?,?,?,?,?,?,?,?,?)""",
               (app_id + "-h", job_id, app_id, url, "probe handoff", "", "pending", "", _now))

_ms_ok_id, _ = db.upsert_job({"title": "Accountant", "company": "ManualStoredOkCo",
    "url": "https://probe.example/manual-stored-ok", "description": _cloud_desc,
    "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "hr@manualstoredok.co.ke", "source": "ProbeManual", "published_at": ""})
_seed_manual_probe("manprobe001", _ms_ok_id, "https://probe.example/manual-stored-ok")
_net_urls = []
def _net_trace(url, timeout=15):
    _net_urls.append(url)
    raise OSError("offline probe")
_disc._fetch_html_browser = _net_trace
try:
    _rc_stored = _agent_mod.AGENT.recheck_manual_queue()
finally:
    _disc._fetch_html_browser = _orig_browser_se
_ms_ok_app = db.row("SELECT * FROM applications WHERE id='manprobe001'")
assert _ms_ok_app and _ms_ok_app["method"] == "email", _ms_ok_app
assert _ms_ok_app["recipient"] == "hr@manualstoredok.co.ke" and _ms_ok_app["status"] == "Awaiting approval", _ms_ok_app
assert _rc_stored["converted"] >= 1 and not any("manual-stored-ok" in u for u in _net_urls), (_rc_stored, _net_urls)

_ms_auto_id, _ = db.upsert_job({"title": "Accountant", "company": "ManualAutoCo",
    "url": "https://probe.example/manual-auto", "description": _cloud_desc,
    "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "hr@manualauto.co.ke", "source": "ProbeManual", "published_at": ""})
_seed_manual_probe("manprobe002", _ms_auto_id, "https://probe.example/manual-auto")
_ms_blk_id, _ = db.upsert_job({"title": "Senior Accountant", "company": "ManualSeniorCo",
    "url": "https://probe.example/manual-senior", "description": _senior_scope_desc,
    "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "hr@manualsenior.co.ke", "source": "ProbeManual", "published_at": ""})
_seed_manual_probe("manprobe003", _ms_blk_id, "https://probe.example/manual-senior")
_ms_int_id, _ = db.upsert_job({"title": "Accountant Intern", "company": "ManualInternCo",
    "url": "https://probe.example/manual-intern", "description": _cloud_desc,
    "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "hr@manualintern.co.ke", "source": "ProbeManual", "published_at": ""})
_seed_manual_probe("manprobe004", _ms_int_id, "https://probe.example/manual-intern")
_enq = []
_orig_enq = _agent_mod.AGENT.enqueue_send
_agent_mod.AGENT.enqueue_send = lambda app_id: _enq.append(app_id)
_net_urls = []
_disc._fetch_html_browser = _net_trace
try:
    _rc_auto = _agent_mod.AGENT.recheck_manual_queue(auto_send=True)
finally:
    _disc._fetch_html_browser = _orig_browser_se
    _agent_mod.AGENT.enqueue_send = _orig_enq
_ms_auto_app = db.row("SELECT * FROM applications WHERE id='manprobe002'")
assert _ms_auto_app and _ms_auto_app["method"] == "email" and _ms_auto_app["status"] == "Prepared", _ms_auto_app
assert _ms_auto_app["recipient"] == "hr@manualauto.co.ke" and _ms_auto_app["origin"] == "cloud", _ms_auto_app
assert "manprobe002" in _enq, (_rc_auto, _enq)
assert _rc_auto["blocked"] >= 1, _rc_auto
_ms_blk_app = db.row("SELECT * FROM applications WHERE id='manprobe003'")
assert _ms_blk_app and _ms_blk_app["method"] == "manual", _ms_blk_app
assert db.row("SELECT id FROM handoffs WHERE application_id='manprobe003'") is not None
# Cloud auto-send conversion skips internships entirely (v1.1.32): the manual
# handoff stays for the user — never converted to a queued send unattended.
_ms_int_app = db.row("SELECT * FROM applications WHERE id='manprobe004'")
assert _ms_int_app and _ms_int_app["method"] == "manual", _ms_int_app
assert db.row("SELECT id FROM handoffs WHERE application_id='manprobe004'") is not None
assert "manprobe004" not in _enq, _enq

# Regression: fresh local/international hunting, resilient inbox, mode/city UI support

# Resilient inbox polling retries transient network errors; IMAP protocol/auth
# errors fail fast without retrying; repeated failures are activity-throttled.
import imaplib as _imaplib
_orig_poll_imap = _mailer.poll_imap
_try_log = []
def _flaky_imap(settings, limit=20, since_date=None):
    _try_log.append(since_date)
    if len(_try_log) < 3:
        raise OSError("temporary DNS failure")
    return [{"external_id": "inbox-probe", "sender": "HR <hr@probe.co.ke>",
             "subject": "Interview invitation", "excerpt": "Interview invitation",
             "category": "Interview",
             "received_at": _dt2.datetime.now(_dt2.timezone.utc).isoformat()}]
_mailer.poll_imap = _flaky_imap
try:
    _resilient_msgs = _mailer.poll_imap_resilient(
        {"imap_host": "imap.gmail.com", "imap_port": "993",
         "imap_user": "u@gmail.com", "imap_pass": "p"},
        since_date=_dt2.date(2026, 12, 17), attempts=3, backoff=(0, 0))
finally:
    _mailer.poll_imap = _orig_poll_imap
assert len(_try_log) == 3 and _resilient_msgs[0]["subject"] == "Interview invitation", (_try_log, _resilient_msgs)
_auth_tries = []
def _auth_fail_imap(settings, limit=20, since_date=None):
    _auth_tries.append(1)
    raise _imaplib.IMAP4.error("AUTHENTICATIONFAILED")
_mailer.poll_imap = _auth_fail_imap
try:
    try:
        _mailer.poll_imap_resilient({}, attempts=3, backoff=(0, 0))
        raise AssertionError("IMAP auth errors must not be retried")
    except _imaplib.IMAP4.error:
        pass
finally:
    _mailer.poll_imap = _orig_poll_imap
assert len(_auth_tries) == 1, _auth_tries
_exhaust_tries = []
def _always_down_imap(settings, limit=20, since_date=None):
    _exhaust_tries.append(1)
    raise OSError("offline")
_mailer.poll_imap = _always_down_imap
try:
    try:
        _mailer.poll_imap_resilient({}, attempts=2, backoff=(0, 0))
        raise AssertionError("exhausted retries must surface the error")
    except OSError as _e:
        assert "offline" in str(_e), _e
finally:
    _mailer.poll_imap = _orig_poll_imap
assert len(_exhaust_tries) == 2, _exhaust_tries

_orig_resilient = _mailer.poll_imap_resilient
_inbox_calls = []
def _inbox_offline(settings, since_date=None, attempts=3, backoff=(1.5, 3.0)):
    _inbox_calls.append(1)
    raise OSError("network unreachable")
db.execute("DELETE FROM activity WHERE kind='inbox' AND title LIKE 'Inbox check failed%'")
_mailer.poll_imap_resilient = _inbox_offline
try:
    _inbox_settings = {"imap_host": "imap.gmail.com", "imap_port": "993",
                       "imap_user": "probe@gmail.com", "imap_pass": "app-pass"}
    _inbox_r1 = _agent_mod.AGENT._poll_inbox(_inbox_settings)
    _inbox_r2 = _agent_mod.AGENT._poll_inbox(_inbox_settings)
finally:
    _mailer.poll_imap_resilient = _orig_resilient
assert len(_inbox_calls) == 2 and "inbox temporarily unavailable" in _inbox_r1 \
    and "inbox temporarily unavailable" in _inbox_r2, (_inbox_calls, _inbox_r1, _inbox_r2)
_inbox_fail_rows = db.rows("SELECT id, detail FROM activity WHERE kind='inbox' AND title LIKE 'Inbox check failed%'")
assert len(_inbox_fail_rows) == 1 and "retried automatically" in _inbox_fail_rows[0]["detail"], _inbox_fail_rows

# Profile restrict_city/restrict_country persistence + coherent mode transitions.
_pcols = {r["name"] for r in db.rows("PRAGMA table_info(profile)")}
assert {"restrict_city", "restrict_country"} <= _pcols, _pcols
db.update_profile({"apply_scope": "all", "restrict_city": "", "restrict_country": "",
                   "home_country": "Kenya", "locations_pref": "Nairobi, Kenya"})
_p0 = db.get_profile()
assert _p0["restrict_city"] == "" and _p0["restrict_country"] == "", _p0
_p1 = db.update_profile({"apply_scope": "local", "restrict_city": "Kericho"})
assert _p1["apply_scope"] == "local" and _p1["restrict_city"] == "Kericho" \
    and _p1["restrict_country"] == "Kenya", _p1
_p2 = db.update_profile({"home_country": "Uganda"})  # Local follows home country
assert _p2["restrict_country"] == "Uganda" and _p2["restrict_city"] == "Kericho", _p2
_p3 = db.update_profile({"apply_scope": "local", "restrict_city": "Nairobi", "restrict_country": "Kenya",
                         "home_country": "Kenya"})
assert _p3["restrict_city"] == "Nairobi" and _p3["restrict_country"] == "Kenya", _p3
_p4 = db.update_profile({"apply_scope": "international"})  # scope switch clears local fields
assert _p4["apply_scope"] == "international" and _p4["restrict_city"] == "" \
    and _p4["restrict_country"] == "", _p4
_p5 = db.update_profile({"apply_scope": "international", "restrict_city": "London"})
assert _p5["restrict_city"] == "London" and _p5["restrict_country"] == "", _p5
_p6 = db.update_profile({"summary": "profile update in international mode"})
assert _p6["restrict_city"] == "London" and _p6["restrict_country"] == "", _p6
_p7 = db.update_profile({"apply_scope": "restricted"})
assert _p7["restrict_city"] == "" and _p7["restrict_country"] == "", _p7
_p8 = db.update_profile({"apply_scope": "restricted", "restrict_city": "Nairobi"})
assert _p8["restrict_city"] == "Nairobi" and _p8["restrict_country"] == "", _p8
_p9 = db.update_profile({"summary": "profile update in restricted mode"})
assert _p9["restrict_city"] == "" and _p9["restrict_country"] == "", _p9
_p10a = db.update_profile({"apply_scope": "restricted", "restrict_city": "Nairobi"})
assert _p10a["restrict_city"] == "Nairobi", _p10a
_p10 = db.update_profile({"apply_scope": "all"})
assert _p10["apply_scope"] == "all" and _p10["restrict_city"] == "" \
    and _p10["restrict_country"] == "", _p10
_p11 = db.update_profile({"apply_scope": "bogus"})
assert _p11["apply_scope"] == "all" and _p11["restrict_city"] == "" \
    and _p11["restrict_country"] == "", _p11

# Mode-aware matching with a selected Local / International city.
from jobpilot.matching import _wanted_places, _city_matches_job, _home_country_key, scope_verdict as _sv
from jobpilot import places as _places
def _verdict(prof, jb):
    return _sv(classify_scope(jb, prof), prof, jb)
assert _home_country_key({"home_country": "", "restrict_country": "Kenya"}) == "kenya"
_ke_base = {"home_country": "Kenya", "location": "Nairobi, Kenya", "locations_pref": "Nairobi, Kenya"}
_p_loc = dict(_ke_base, apply_scope="local", restrict_city="Kericho", restrict_country="Kenya")
assert _wanted_places(_p_loc) == ["kericho"], _wanted_places(_p_loc)
_kericho_job = {"title": "Accountant", "company": "Kericho Tea Co", "location": "Kericho, Kenya",
                "arrangement": "On-site", "description": "Accountant role in Kericho with Excel and QuickBooks.",
                "salary": "$6,000"}
_nairobi_job = {"title": "Accountant", "company": "Nairobi Co", "location": "Nairobi, Kenya",
                "arrangement": "On-site", "description": "Accountant role in Nairobi.", "salary": "$6,000"}
_london_job = {"title": "Accountant", "company": "London Co", "location": "London, UK",
               "arrangement": "Hybrid", "description": "Accountant role in London.", "salary": "$6,000"}
_paris_job = dict(_london_job, location="Paris, France", company="Paris Co")
_desc_city_job = {"title": "Accountant", "company": "TownDescCo", "location": "Kenya",
                  "arrangement": "On-site", "description": "Location: Kericho County. Accountant role."}
assert classify_scope(_kericho_job, _p_loc) == "local", classify_scope(_kericho_job, _p_loc)
assert _city_matches_job(_desc_city_job, ["kericho"])
assert _verdict(_p_loc, _kericho_job)[0] is True, _verdict(_p_loc, _kericho_job)
assert _verdict(_p_loc, _desc_city_job)[0] is True, _verdict(_p_loc, _desc_city_job)
assert _verdict(_p_loc, _nairobi_job)[:2] == (False, True), _verdict(_p_loc, _nairobi_job)
assert _verdict(_p_loc, _london_job)[0] is False, _verdict(_p_loc, _london_job)
_p_loc_nocity = dict(_ke_base, apply_scope="local", restrict_city="", restrict_country="Kenya")
assert set(_wanted_places(_p_loc_nocity)) == {"kenya", "nairobi"}, _wanted_places(_p_loc_nocity)
assert _verdict(_p_loc_nocity, _nairobi_job)[0] is True, _verdict(_p_loc_nocity, _nairobi_job)
assert _verdict(_p_loc_nocity, _london_job)[0] is False, _verdict(_p_loc_nocity, _london_job)
assert _verdict({"apply_scope": "local"}, _nairobi_job)[0] is False
_p_loc_full = dict(profile, home_country="Kenya", location="Nairobi, Kenya", apply_scope="local",
                   restrict_city="Kericho", restrict_country="Kenya", locations_pref="Nairobi, Kenya")
_r_kericho = score_job(_p_loc_full, dict(job, location="Kericho, Kenya", arrangement="On-site"))
assert _r_kericho["recommendation"] != "exclude" and _r_kericho["components"]["location"] == 10, _r_kericho
_p_intl = dict(_ke_base, apply_scope="international", restrict_city="London", restrict_country="")
assert _wanted_places(_p_intl) == ["london"], _wanted_places(_p_intl)
assert _verdict(_p_intl, _london_job)[0] is True, _verdict(_p_intl, _london_job)
assert _verdict(_p_intl, _nairobi_job)[:2] == (False, True), _verdict(_p_intl, _nairobi_job)
assert _verdict(_p_intl, _paris_job)[:2] == (False, True), _verdict(_p_intl, _paris_job)
_p_intl_nocity = dict(_ke_base, apply_scope="international", restrict_city="", restrict_country="")
assert _wanted_places(_p_intl_nocity) == []
assert _verdict(_p_intl_nocity, _london_job)[0] is True, _verdict(_p_intl_nocity, _london_job)
assert _verdict(_p_intl_nocity, _nairobi_job)[0] is False, _verdict(_p_intl_nocity, _nairobi_job)
_p_rest_city = dict(_ke_base, apply_scope="restricted", restrict_city="Nairobi", restrict_country="")
assert _wanted_places(_p_rest_city) == ["nairobi"], _wanted_places(_p_rest_city)
assert _verdict(_p_rest_city, _nairobi_job)[0] is True
assert _verdict(_p_rest_city, _kericho_job)[0] is False
_p_rest_country = dict(_ke_base, apply_scope="restricted", restrict_city="", restrict_country="Kenya")
assert _wanted_places(_p_rest_country) == ["kenya"], _wanted_places(_p_rest_country)
assert _verdict(_p_rest_country, _kericho_job)[0] is True
assert _verdict(_p_rest_country, _london_job)[0] is False

# Discovery search target/city filters + MyJobMag location pages follow the mode.
_p_disc_local = {"apply_scope": "local", "restrict_city": "Kericho", "restrict_country": "Kenya",
                 "home_country": "Kenya", "location": "Nairobi, Kenya"}
_t_disc = _disc.search_target(_p_disc_local)
assert _t_disc["mode"] == "local" and _t_disc["city"] == "Kericho" and _t_disc["city_slug"] == "kericho", _t_disc
assert _t_disc["country"].lower() == "kenya", _t_disc
assert _disc.local_search_paths(_p_disc_local) == ["/jobs-location/kericho"]
assert _disc.local_search_paths({"apply_scope": "restricted", "restrict_city": "Nairobi, Kenya",
                                  "home_country": "Kenya"}) == ["/jobs-location/nairobi-kenya"]
assert _disc.local_search_paths({"apply_scope": "international", "restrict_city": "London",
                                  "home_country": "Kenya"}) == []
assert _disc.job_matches_search(_p_disc_local, _kericho_job) is True
assert _disc.job_matches_search(_p_disc_local, _desc_city_job) is True
assert _disc.job_matches_search(_p_disc_local, _nairobi_job) is False
assert _disc.job_matches_search(_p_disc_local, _london_job) is False
_p_disc_local_nocity = {"apply_scope": "local", "restrict_city": "", "restrict_country": "Kenya",
                        "home_country": "Kenya"}
assert _disc.job_matches_search(_p_disc_local_nocity, _nairobi_job) is True
assert _disc.job_matches_search(_p_disc_local_nocity, _london_job) is False
_p_disc_intl = {"apply_scope": "international", "restrict_city": "London", "restrict_country": "",
                "home_country": "Kenya", "location": "Nairobi, Kenya"}
assert _disc.job_matches_search(_p_disc_intl, _london_job) is True
assert _disc.job_matches_search(_p_disc_intl, _nairobi_job) is False
assert _disc.job_matches_search(_p_disc_intl, _paris_job) is False
_p_disc_intl_nocity = {"apply_scope": "international", "restrict_city": "", "restrict_country": "",
                       "home_country": "Kenya"}
assert _disc.job_matches_search(_p_disc_intl_nocity, _london_job) is True
assert _disc.job_matches_search(_p_disc_intl_nocity, _nairobi_job) is False
assert _disc.job_matches_search({"apply_scope": "restricted", "locations_pref": "Nairobi"}, _london_job) is True
assert _disc.job_matches_search({"apply_scope": "all"}, _london_job) is True
assert _disc.job_matches_search(_p_disc_local, None) is False
# Beginner mode classification: clear internship/entry-level signals pass;
# senior-titled or 4+yr postings and signal-free postings do not.
assert _disc.classify_experience({"title": "Accountant Intern", "description": ""}) == "beginner"
assert _disc.classify_experience({"title": "Graduate Trainee - Finance", "description": ""}) == "beginner"
assert _disc.classify_experience({"title": "Junior Accountant", "description": "Great first role."}) == "beginner"
assert _disc.classify_experience({"title": "Assistant Accountant", "description": ""}) == "beginner"
assert _disc.classify_experience({"title": "Accountant", "description": "Entry-level role, 0-1 years of experience."}) == "beginner"
assert _disc.classify_experience({"title": "Accountant", "description": "No prior experience required; training provided."}) == "beginner"
assert _disc.classify_experience({"title": "Senior Accountant", "description": "Join our junior team."}) == "experienced"
assert _disc.classify_experience({"title": "Finance Manager", "description": ""}) == "experienced"
assert _disc.classify_experience({"title": "Accountant", "description": "Requires 5+ years of experience."}) == "experienced"
assert _disc.classify_experience({"title": "Accountant", "description": "3-5 years of experience required."}) == "experienced"
assert _disc.classify_experience({"title": "Accountant", "description": "Accounting role with Excel."}) == "unknown"
assert _disc.is_beginner_job({"title": "Banking Intern", "description": ""}) is True
assert _disc.is_beginner_job({"title": "Accountant", "description": "Accounting role."}) is False
assert _disc.classify_experience(None) == "unknown"
db.set_settings({"beginner_mode": "true"})
assert db.get_settings()["beginner_mode"] == "true"
db.set_settings({"beginner_mode": "false"})

db.update_profile({"apply_scope": "local", "home_country": "Kenya", "restrict_city": "Kericho",
                   "restrict_country": "Kenya", "locations_pref": "Nairobi, Kenya"})
assert _disc.search_target()["city"] == "Kericho" and _disc.local_search_paths() == ["/jobs-location/kericho"]
_seen_mj_city = []
_orig_mj_city_fetch = _disc._fetch_html
def _fake_mj_city_fetch(url, timeout=20):
    _seen_mj_city.append(url)
    if url.endswith("jobsxml.xml"):
        return "<rss><channel></channel></rss>"
    if "/jobs-location/kericho" in url:
        return _mj_html
    return "<html><body></body></html>"
_disc._fetch_html = _fake_mj_city_fetch
try:
    _mj_city_jobs = _disc.fetch_myjobmag()
finally:
    _disc._fetch_html = _orig_mj_city_fetch
assert any("/jobs-location/kericho" in u for u in _seen_mj_city), _seen_mj_city
assert _mj_city_jobs and any(j["url"].endswith("/job/accountant-adept-systems-4") for j in _mj_city_jobs), _mj_city_jobs
db.update_profile({"apply_scope": "international", "restrict_city": "London", "restrict_country": ""})
_seen_mj_intl = []
def _fake_mj_intl_fetch(url, timeout=20):
    _seen_mj_intl.append(url)
    return "<rss><channel></channel></rss>" if url.endswith("jobsxml.xml") else "<html><body></body></html>"
_disc._fetch_html = _fake_mj_intl_fetch
try:
    _disc.fetch_myjobmag()
finally:
    _disc._fetch_html = _orig_mj_city_fetch
assert _seen_mj_intl and not any("/jobs-location/" in u for u in _seen_mj_intl), _seen_mj_intl

# City selector lists + /api/places/cities default/explicit country behavior.
_ke_cities = _places.cities_for("Kenya")
assert "Nairobi" in _ke_cities and "Kericho" in _ke_cities, _ke_cities
assert len(_ke_cities) == len({c.lower() for c in _ke_cities}), _ke_cities
_ug_cities = _places.cities_for("Uganda")
assert "Kampala" in _ug_cities and "Nairobi" not in _ug_cities, _ug_cities
_intl_cities = _places.international_cities("Kenya")
assert "London" in _intl_cities and "Dubai" in _intl_cities and "Kampala" in _intl_cities, _intl_cities[:10]
assert "Nairobi" not in _intl_cities and "Kericho" not in _intl_cities, _intl_cities[:10]
assert "Kampala" not in _places.international_cities("Uganda")
assert _places.cities_for("Atlantis") == []
db.update_profile({"home_country": "Kenya", "apply_scope": "local", "restrict_city": "Kericho",
                   "restrict_country": "Kenya", "locations_pref": "Nairobi, Kenya"})
_hcity = _api_mod.Handler.__new__(_api_mod.Handler)
_hcap = {}
_hcity._ok = lambda obj, code=200: (_hcap.clear(), _hcap.update(obj))
_hcity._get("/api/places/cities", {"scope": ["local"]})
assert _hcap.get("scope") == "local" and _hcap.get("country") == "Kenya", _hcap
assert "Kericho" in _hcap.get("cities", []) and "Nairobi" in _hcap.get("cities", []), _hcap.get("cities", [])[:5]
_hcity._get("/api/places/cities", {"scope": ["local"], "country": ["Uganda"]})
assert _hcap.get("country") == "Uganda" and "Kampala" in _hcap.get("cities", []) \
    and "Nairobi" not in _hcap.get("cities", []), _hcap
_hcity._get("/api/places/cities", {"scope": ["international"]})
assert _hcap.get("scope") == "international" and _hcap.get("country") == "", _hcap
assert "London" in _hcap.get("cities", []) and "Nairobi" not in _hcap.get("cities", []), _hcap.get("cities", [])[:5]
_hcity._get("/api/places/cities", {"scope": ["international"], "country": ["Uganda"]})
assert "Kampala" not in _hcap.get("cities", []) and "London" in _hcap.get("cities", []), _hcap.get("cities", [])[:5]

# Hub snapshots (cloud bundle + local API) expose selected mode/city fields.
db.update_profile({"apply_scope": "local", "home_country": "Kenya", "restrict_city": "Kericho",
                   "restrict_country": "Kenya", "locations_pref": "Nairobi, Kenya"})
_hub2_path = _agent_mod.write_hub_status("scan", {"ok": True, "detail": "scope probe"})
_hub2 = json.loads(Path(_hub2_path).read_text(encoding="utf-8"))
_hprof = _hub2.get("profile") or {}
assert _hprof.get("apply_scope") == "local" and _hprof.get("restrict_city") == "Kericho" \
    and _hprof.get("restrict_country") == "Kenya", _hprof
_orig_crs = _api_mod.cloudsync_mod.cloud_run_status
_orig_cfst = _api_mod.cf_mod.status
_api_mod.cloudsync_mod.cloud_run_status = lambda: {
    "repo": "chelotianempire/jobpilot-ai", "schedule_state": "disabled",
    "last_runs": [], "bundle": None, "cron": ""}
_api_mod.cf_mod.status = lambda: {}
try:
    _hcity._get("/api/cloud/hub", {})
finally:
    _api_mod.cloudsync_mod.cloud_run_status = _orig_crs
    _api_mod.cf_mod.status = _orig_cfst
_scope_api = _hcap.get("scope") or {}
assert _scope_api.get("apply_scope") == "local" and _scope_api.get("restrict_city") == "Kericho" \
    and _scope_api.get("restrict_country") == "Kenya", _scope_api

# Scan source selection + batch filter follow Local / International mode.
_presrc = db.get_settings().get("sources") or ""
_presmode = db.get_settings().get("automation_mode") or "hybrid"
_prethresh = db.get_settings().get("match_threshold") or "55"
assert _prethresh == "55", _prethresh  # match floor lowered 70 -> 55 (review band now sendable in cloud)
_orig_rem_fetch = _agent_mod.discovery.FETCHERS["remotive"]
_orig_mj_fetch_scan = _agent_mod.discovery.FETCHERS["myjobmag"]
_skip_calls = {"global": 0, "local": 0}
_agent_mod.discovery.FETCHERS["remotive"] = lambda: (_skip_calls.__setitem__("global", _skip_calls["global"] + 1) or [])
_agent_mod.discovery.FETCHERS["myjobmag"] = lambda: (_skip_calls.__setitem__("local", _skip_calls["local"] + 1) or [])
db.set_settings({"sources": "remotive,myjobmag", "automation_mode": "approval"})
db.update_profile({"apply_scope": "local", "home_country": "Kenya", "restrict_city": "Kericho",
                   "restrict_country": "Kenya", "locations_pref": "Nairobi, Kenya"})
try:
    _local_scan = _agent_mod.AGENT.scan_once("test-local-source-skip")
finally:
    _agent_mod.discovery.FETCHERS["remotive"] = _orig_rem_fetch
    _agent_mod.discovery.FETCHERS["myjobmag"] = _orig_mj_fetch_scan
assert _skip_calls == {"global": 0, "local": 1}, _skip_calls
assert "skipped 1 global source(s) in Local mode" in (_local_scan.get("detail") or ""), _local_scan

_today_iso = _dtmod.date.today().isoformat()
_city_scan_jobs = [
    {"title": "Accountant", "company": "CityFilterKerichoCo",
     "url": "https://probe.example/city-filter-kericho",
     "description": "Accountant role with Excel, QuickBooks and accounting in Kericho.",
     "requirements": "", "location": "Kericho, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeCity", "published_at": _today_iso},
    {"title": "Accountant", "company": "CityFilterNairobiCo",
     "url": "https://probe.example/city-filter-nairobi",
     "description": "Accountant role with Excel, QuickBooks and accounting in Nairobi.",
     "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeCity", "published_at": _today_iso},
]
_orig_mj_scan = _agent_mod.discovery.FETCHERS["myjobmag"]
_agent_mod.discovery.FETCHERS["myjobmag"] = lambda: list(_city_scan_jobs)
db.set_settings({"sources": "myjobmag", "automation_mode": "approval", "match_threshold": "90"})
db.update_profile({"apply_scope": "local", "home_country": "Kenya", "restrict_city": "Kericho",
                   "restrict_country": "Kenya", "locations_pref": "Nairobi, Kenya"})
try:
    _city_scan = _agent_mod.AGENT.scan_once("test-local-city-filter")
finally:
    _agent_mod.discovery.FETCHERS["myjobmag"] = _orig_mj_scan
assert _city_scan.get("ok") is True and (_city_scan.get("pipeline") or {}).get("search_skipped") == 1, _city_scan
assert db.row("SELECT id FROM jobs WHERE url=?", ("https://probe.example/city-filter-kericho",)) is not None
assert db.row("SELECT id FROM jobs WHERE url=?", ("https://probe.example/city-filter-nairobi",)) is None

# Beginner mode: with the setting on, producers keep only clear
# internship/entry-level listings (senior/ambiguous ones never reach scoring).
_beginner_scan_jobs = [
    {"title": "Accountant Intern", "company": "BeginnerInternCo",
     "url": "https://probe.example/beginner-intern",
     "description": "Internship for accounting students, Excel and QuickBooks.",
     "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$500", "apply_email": "", "source": "ProbeBeginner", "published_at": _today_iso},
    {"title": "Senior Accountant", "company": "BeginnerSeniorCo",
     "url": "https://probe.example/beginner-senior",
     "description": "Senior accountant with 6+ years of experience to lead the team.",
     "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeBeginner", "published_at": _today_iso},
    {"title": "Accountant", "company": "BeginnerAmbiguousCo",
     "url": "https://probe.example/beginner-ambiguous",
     "description": "Accountant role with Excel and QuickBooks.",
     "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site",
     "salary": "$6,000", "apply_email": "", "source": "ProbeBeginner", "published_at": _today_iso},
]
_agent_mod.discovery.FETCHERS["myjobmag"] = lambda: list(_beginner_scan_jobs)
db.set_settings({"sources": "myjobmag", "automation_mode": "approval", "match_threshold": "90", "beginner_mode": "true"})
db.update_profile({"apply_scope": "all", "home_country": "Kenya", "restrict_city": "", "restrict_country": "", "locations_pref": "Nairobi, Kenya"})
try:
    _beginner_scan = _agent_mod.AGENT.scan_once("test-beginner-mode")
finally:
    _agent_mod.discovery.FETCHERS["myjobmag"] = _orig_mj_scan
    db.set_settings({"beginner_mode": "false"})
assert _beginner_scan.get("ok") is True and (_beginner_scan.get("pipeline") or {}).get("beginner_skipped") == 2, _beginner_scan
assert db.row("SELECT id FROM jobs WHERE url=?", ("https://probe.example/beginner-intern",)) is not None
assert db.row("SELECT id FROM jobs WHERE url=?", ("https://probe.example/beginner-senior",)) is None
assert db.row("SELECT id FROM jobs WHERE url=?", ("https://probe.example/beginner-ambiguous",)) is None
assert "2 non-beginner skipped (Beginner mode)" in (_beginner_scan.get("detail") or ""), _beginner_scan

# Per-account job pools: a listing main already applied to is a FRESH
# candidate for a second profile — upserted into HER OWN job row (own
# bucket), scored and applied there — while main's row/console are untouched
# and still see it as applied.
_fresh_pj, _fresh_new = db.upsert_job({"title": "Accountant", "company": "FreshGateCo",
    "url": "https://probe.example/fresh-gate-1", "description": "Accountant role with Excel, QuickBooks and accounting in Nairobi.",
    "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "jobs@freshgate.example", "source": "ProbeFresh", "published_at": _today_iso})
assert _fresh_new
db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,origin,created_at,updated_at,profile_id)
  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
  ("fresh-app-main", _fresh_pj, "Prepared", "email", "jobs@freshgate.example", "s", "b", "", "[]",
   db.now_iso(), "local", db.now_iso(), db.now_iso(), "main"))
db.set_job_state(_fresh_pj, "applied", "application already exists")
_fresh_dict = {"title": "Accountant", "company": "FreshGateCo", "url": "https://probe.example/fresh-gate-1",
               "description": "Accountant role with Excel, QuickBooks and accounting in Nairobi.", "location": "Nairobi, Kenya"}
assert _agent_mod._job_fresh_skip(dict(_fresh_dict))[0] == "applied"  # main: already handled
# Gate-reject + follow-up fixtures (also created under main, like the real pool):
_gate_pj, _gate_new = db.upsert_job({"title": "Registered Nurse", "company": "GateCo",
    "url": "https://probe.example/fresh-gate-2", "description": "Registered Nurse needed for ward duties, patient care and nursing care plans in Nairobi. Nursing diploma required.",
    "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "jobs@gateco.example", "source": "ProbeFresh", "published_at": _today_iso})
assert _gate_new
db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,prepared_at,origin,created_at,updated_at,profile_id)
  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
  ("gate-app-main", _gate_pj, "Prepared", "email", "jobs@gateco.example", "s", "b", "", "[]",
   db.now_iso(), "local", db.now_iso(), db.now_iso(), "main"))
db.set_job_state(_gate_pj, "applied", "application already exists")
_gate_dict = {"title": "Registered Nurse", "company": "GateCo", "url": "https://probe.example/fresh-gate-2",
              "description": "Registered Nurse needed for ward duties, patient care and nursing care plans in Nairobi. Nursing diploma required.",
              "location": "Nairobi, Kenya"}
_fu_pj, _fu_new = db.upsert_job({"title": "Clinic Nurse", "company": "FuCo",
    "url": "https://probe.example/fresh-gate-3", "description": "Clinic Nurse role in Nairobi.",
    "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "jobs@fuco.example", "source": "ProbeFresh", "published_at": _today_iso})
assert _fu_new
db.execute("""INSERT INTO applications(id,job_id,status,method,recipient,subject,body,cover_letter,attachments,submitted_at,prepared_at,origin,created_at,updated_at,profile_id)
  VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
  ("fu-app-main", _fu_pj, "Submitted", "email", "jobs@fuco.example", "s", "b", "", "[]",
   "2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z", "local", "2020-01-01T00:00:00Z", "2020-01-01T00:00:00Z", "main"))
_second = db.create_profile("Fresh Person", {"full_name": "Fresh Person", "email": "fresh@example.com",
    "skills": "Excel, Accounting, QuickBooks", "target_titles": "Accountant"})
db.switch_profile(_second["id"])
assert _agent_mod._job_fresh_skip(dict(_fresh_dict))[0] == ""  # second workspace: fresh candidate
# Own bucket: the same listing upserts to HER OWN job row, never main's row.
_fresh_own, _fresh_own_new = db.upsert_job({"title": "Accountant", "company": "FreshGateCo",
    "url": "https://probe.example/fresh-gate-1", "description": "Accountant role with Excel, QuickBooks and accounting in Nairobi.",
    "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "jobs@freshgate.example", "source": "ProbeFresh", "published_at": _today_iso})
assert _fresh_own_new and _fresh_own != _fresh_pj
assert (db.row("SELECT profile_id FROM jobs WHERE id=?", (_fresh_own,)) or {}).get("profile_id") == _second["id"]
assert db.upsert_job({"title": "Accountant", "company": "FreshGateCo",
                      "url": "https://probe.example/fresh-gate-1"}) == (_fresh_own, False)  # same bucket: same row
_res_fresh = _agent_mod.AGENT._score_and_maybe_apply(_fresh_own, db.get_profile(), db.get_settings())
_app2 = db.row("SELECT * FROM applications WHERE job_id=? AND profile_id=?", (_fresh_own, _second["id"]))
_match2 = db.row("SELECT * FROM matches WHERE job_id=? AND profile_id=?", (_fresh_own, _second["id"]))
assert _app2 and _match2, (_res_fresh, _app2, _match2)
assert not db.row("SELECT * FROM matches WHERE job_id=? AND profile_id=?", (_fresh_pj, _second["id"]))  # main's row untouched
# Scored-once-but-gate-rejected listing: quietly "seen" next scan (no
# re-score / re-logged rejection every scan), until a new employer email.
assert _agent_mod._job_fresh_skip(dict(_gate_dict))[0] == ""
_gate_own, _gate_own_new = db.upsert_job({"title": "Registered Nurse", "company": "GateCo",
    "url": "https://probe.example/fresh-gate-2", "description": "Registered Nurse needed for ward duties, patient care and nursing care plans in Nairobi. Nursing diploma required.",
    "requirements": "", "location": "Nairobi, Kenya", "arrangement": "On-site", "salary": "$6,000",
    "apply_email": "jobs@gateco.example", "source": "ProbeFresh", "published_at": _today_iso})
assert _gate_own_new and _gate_own != _gate_pj
_agent_mod.AGENT._score_and_maybe_apply(_gate_own, db.get_profile(), db.get_settings())
assert db.row("SELECT * FROM matches WHERE job_id=? AND profile_id=?", (_gate_own, _second["id"]))
assert not db.row("SELECT * FROM applications WHERE job_id=? AND profile_id=?", (_gate_own, _second["id"]))
assert _agent_mod._job_fresh_skip(dict(_gate_dict))[0] == "reviewed"  # her OWN row: owner cooldown next scan
_gate_reopen = dict(_gate_dict); _gate_reopen["apply_email"] = "newjobs@gateco.co.ke"
assert _agent_mod._job_fresh_skip(_gate_reopen)[0] == ""
# Producer relevance gate: only her target roles enter scoring at all.
assert _agent_mod._profile_relevant(db.get_profile(), dict(_fresh_dict)) is True
assert _agent_mod._profile_relevant(db.get_profile(), dict(_gate_dict)) is False
assert _agent_mod._profile_relevant(db.get_profile(), {"title": "Vacancies", "description": ""}) is True  # generic: enrichment decides
assert _agent_mod.discovery.profession_relevant(db.get_profile(), {"title": "Human Resources Assistant", "description": "HR administration role supporting staff"}) is False
assert _agent_mod.discovery.profession_relevant(db.get_profile(), {"title": "Junior Finance Officer", "description": "Finance role in Nairobi"}) is True
assert _agent_mod.discovery.profession_relevant(db.get_profile(), {"title": "Associate I Accounts", "description": "Accounts role"}) is True  # accountant cluster: significant words
# Non-cluster (human-services) profiles: one level word (intern/development)
# alone must not pass as profession-relevant — HR/finance internships did.
_sw_prof = {"target_titles": "Social Work Intern, Community Development Intern, Rehabilitation Support Attache, Field Support Assistant, Child Care Assistant, Community Outreach Assistant, Social Work Volunteer, Program Assistant - Community Development, Support Worker",
            "skills": "Social work practice: Counseling, case support and community development",
            "education": "Certificate in Social Work", "experience": "Attache at rehabilitation centre",
            "summary": "", "home_country": "Kenya", "apply_scope": "local", "locations_pref": "Nairobi"}
assert _agent_mod.discovery.profession_relevant(_sw_prof, {"title": "Accounts Intern", "description": "Accounts role"}) is False
assert _agent_mod.discovery.profession_relevant(_sw_prof, {"title": "Internship-Human Resource Management & Development", "description": "HR internship"}) is False
assert _agent_mod.discovery.profession_relevant(_sw_prof, {"title": "Community Health Worker", "description": "Ward role"}) is True
assert _agent_mod.discovery.profession_relevant(_sw_prof, {"title": "Program Assistant (WASH)", "description": "Programme support"}) is True
assert _agent_mod.discovery.classify_experience({"title": "Rehabilitation Support Attache"}) == "beginner"
assert _agent_mod.discovery.classify_experience({"title": "Social Work Volunteer"}) == "beginner"
_sk_res = score_job(_sw_prof, {"title": "Social Work Intern",
    "description": "Counseling and case support for community development clients in Nairobi. Diploma required.",
    "requirements": "counseling case support", "location": "Nairobi, Kenya"})
assert _sk_res["components"]["skills"] > 4 and _sk_res["components"]["role"] == 15, _sk_res
assert score_job(_sw_prof, {"title": "Program Assistant (WASH and Infrastructure)", "description": "Programme support role", "location": "Nairobi, Kenya"})["components"]["role"] == 12
# Unrelated own-bucket jobs auto-discard from discovery; applied rows and
# other accounts' rows are never touched.
assert _agent_mod._auto_discard_unrelated(_gate_own, "auto-discarded from discovery: outside target roles") is True
assert (db.row("SELECT status,pipeline_state FROM jobs WHERE id=?", (_gate_own,)) or {}).get("status") == "discarded"
assert _agent_mod._auto_discard_unrelated(_fresh_own, "x") is False  # carries her application
assert _agent_mod._auto_discard_unrelated(_gate_pj, "x") is False  # main's row, not her bucket
assert (db.row("SELECT status FROM jobs WHERE id=?", (_gate_pj,)) or {}).get("status") != "discarded"
# Inbox matching is workspace-scoped: replies never link to another
# account's application.
assert _agent_mod.AGENT._match_message({"subject": "Re: Clinic Nurse", "sender": "hr@fuco.example"}) == ""
assert _agent_mod.AGENT._match_message({"subject": "Re: Accountant application", "sender": "jobs@freshgate.example"}) == _app2["id"]
# Follow-up nudges are the ACTIVE workspace's only: main's submitted app must
# not be flagged (or logged to her activity) while she is active.
_agent_mod.AGENT._followup_nudges()
_fu_app = db.row("SELECT status, followup_notified FROM applications WHERE id='fu-app-main'")
assert _fu_app["status"] == "Submitted" and not _fu_app["followup_notified"], _fu_app
assert not db.row("SELECT id FROM activity WHERE profile_id=? AND title LIKE '%Follow-up due: Clinic Nurse%'", (_second["id"],))
# Switch-refresh polls the ACTIVE profile only (stubbed — no network).
from jobpilot import api as _api_mod
_seen_poll = {}
_agent_mod.AGENT._poll_inbox = lambda s=None: _seen_poll.setdefault("pid", db.active_profile_id())
try:
    _api_mod._refresh_active_profile_now()
finally:
    del _agent_mod.AGENT.__dict__["_poll_inbox"]
assert _seen_poll.get("pid") == _second["id"]
_fu_app = db.row("SELECT status FROM applications WHERE id='fu-app-main'")
assert _fu_app["status"] == "Submitted", _fu_app  # refresh follow-ups are scoped too
# Rescore touches only her visible jobs: the one she applied to, not main's pool.
_rescore_ids = []
_agent_mod.AGENT._score_and_maybe_apply = lambda jid, p, s: _rescore_ids.append(jid)
try:
    _agent_mod.AGENT.rescore_all()
finally:
    del _agent_mod.AGENT.__dict__["_score_and_maybe_apply"]
assert _fresh_own in _rescore_ids and _fresh_pj not in _rescore_ids and _gate_pj not in _rescore_ids and _fu_pj not in _rescore_ids, _rescore_ids
db.switch_profile("main")
assert _agent_mod._job_fresh_skip(dict(_gate_dict))[0] == "applied"  # main's OWN row: her score never touched it
_agent_mod.AGENT._followup_nudges()
_fu_app = db.row("SELECT status, followup_notified FROM applications WHERE id='fu-app-main'")
assert _fu_app["status"] == "Follow-up due" and _fu_app["followup_notified"], _fu_app
assert db.row("SELECT id FROM activity WHERE profile_id='main' AND title LIKE '%Follow-up due: Clinic Nurse%'")
db.delete_profile(_second["id"])

# Future profiles are never blind: targets auto-derive from skills at
# creation, hunt terms derive from skills when targets are blank, and an
# identified but blank profile yields NO finance-default search terms.
_bare = db.create_profile("Bare Person", {"full_name": "Bare Person", "skills": "Counseling, case support and community development"})
db.switch_profile(_bare["id"])
_bare_prof = db.get_profile()
assert "counseling" in (_bare_prof.get("target_titles") or "").lower(), _bare_prof.get("target_titles")
assert _agent_mod.discovery.hunt_terms(_bare_prof)[:1] == ["counseling"]
assert _agent_mod.discovery.profession_relevant(_bare_prof, {"title": "Junior Accountant", "description": "Accounts role"}) is False
assert _agent_mod.discovery.profession_relevant(_bare_prof, {"title": "Counseling Assistant", "description": "Helping role"}) is True
_bare2 = db.create_profile("Blank Person", {"full_name": "Blank Person"})
db.switch_profile(_bare2["id"])
assert _agent_mod.discovery.hunt_terms(db.get_profile()) == []
db.switch_profile("main")
db.delete_profile(_bare["id"]); db.delete_profile(_bare2["id"])

db.set_settings({"sources": "remotive,myjobmag", "automation_mode": "approval"})
db.update_profile({"apply_scope": "international", "restrict_city": "London", "restrict_country": "",
                   "home_country": "Kenya", "locations_pref": "Nairobi, Kenya"})
_skip_calls.clear()
_skip_calls.update({"global": 0, "local": 0})
_agent_mod.discovery.FETCHERS["remotive"] = lambda: (_skip_calls.__setitem__("global", _skip_calls["global"] + 1) or [])
_agent_mod.discovery.FETCHERS["myjobmag"] = lambda: (_skip_calls.__setitem__("local", _skip_calls["local"] + 1) or [])
_disc._hunt_state_set("due:remotive", 1)  # slow lane: next tick (2) is due
try:
    _intl_scan = _agent_mod.AGENT.scan_once("test-intl-source-skip")
finally:
    _agent_mod.discovery.FETCHERS["remotive"] = _orig_rem_fetch
    _agent_mod.discovery.FETCHERS["myjobmag"] = _orig_mj_scan
assert _skip_calls == {"global": 1, "local": 0}, _skip_calls
assert "skipped 1 local source(s) in International mode" in (_intl_scan.get("detail") or ""), _intl_scan
db.set_settings({"sources": _presrc or "myjobmag", "automation_mode": _presmode, "match_threshold": _prethresh})
db.update_profile({"apply_scope": "all", "home_country": "Kenya", "restrict_city": "",
                   "restrict_country": "", "locations_pref": "Nairobi, Kenya"})

# Fresh-run lifecycle: persistent state, source cursors, AI review advisory,
# stale handoff cleanup, and encrypted-bundle schema transfer.
_cols = {r["name"] for r in db.rows("PRAGMA table_info(jobs)")}
assert {"pipeline_state", "state_reason", "state_at", "next_check_at", "last_seen_at"} <= _cols, _cols
assert db.row("SELECT v FROM settings WHERE k='freshness_state_version'")["v"] == "3"

db.execute("DELETE FROM hunt_state WHERE k='cursor:test-rotate'")
assert _disc._rotate_persistent(["a", "b", "c", "d"], "test-rotate", 2) == ["a", "b"]
assert _disc._rotate_persistent(["a", "b", "c", "d"], "test-rotate", 2) == ["c", "d"]
assert _disc._rotate_persistent(["a", "b", "c", "d"], "test-rotate", 2) == ["a", "b"]

_fresh_url = "https://probe.example/fresh-lifecycle-probe"
_fresh_id, _ = db.upsert_job({"title": "Accountant", "company": "FreshLifecycleCo",
    "url": _fresh_url, "description": "Accountant role in Nairobi.", "location": "Nairobi, Kenya",
    "apply_email": "", "source": "ProbeFresh", "published_at": ""})
db.set_job_state(_fresh_id, "applied", "already submitted")
assert _agent_mod._job_fresh_skip({"url": _fresh_url, "title": "Accountant",
                                   "company": "FreshLifecycleCo"})[0] == "applied"
db.set_job_state(_fresh_id, "no_email", "no employer-listed email", 72)
assert _agent_mod._job_fresh_skip({"url": _fresh_url, "title": "Accountant",
                                   "company": "FreshLifecycleCo"})[0] == "no_email"
# Our own stored address is not a fresh signal; only a newly listed address is.
db.execute("UPDATE jobs SET apply_email='hr@storedemployer.co.ke' WHERE id=?", (_fresh_id,))
db.set_job_state(_fresh_id, "seen", "migrated from an earlier scan", 12)
assert _agent_mod._job_fresh_skip({"url": _fresh_url, "title": "Accountant",
                                   "company": "FreshLifecycleCo"})[0] == "seen"
assert _agent_mod._job_fresh_skip({"url": _fresh_url, "title": "Accountant", "company": "FreshLifecycleCo",
                                   "apply_email": "hr@newemployer.co.ke"})[0] == ""

_ai_key = "ai-review:" + db.dedupe_key({"url": "https://probe.example/ai-review-probe"})
db.execute("DELETE FROM hunt_state WHERE k=?", (_ai_key,))
_ai_job = {"url": "https://probe.example/ai-review-probe", "title": "Accountant", "company": "AIReviewCo"}
_ai_res = {"score": 60, "band": "Review", "recommendation": "review"}
_saved_cfg, _saved_review = _agent_mod.llm.configured_for, _agent_mod.llm.review_match
try:
    _agent_mod.llm.configured_for = lambda settings, agent: False
    assert _agent_mod._ai_review_ok({}, profile, _ai_job, _ai_res) == (True, "")
    _agent_mod.llm.configured_for = lambda settings, agent: True
    _agent_mod.llm.review_match = lambda settings, prof, job, result: {
        "verdict": "exclude", "reason": "asks 5+ years", "confidence": 0.9}
    _ok, _note = _agent_mod._ai_review_ok({}, profile, _ai_job, _ai_res)
    assert not _ok and "asks 5+ years" in _note, (_ok, _note)
    # Persistent verdict: a later scan does not re-call the model for the
    # same profile + listing.
    _agent_mod.llm.review_match = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("cached verdict expected"))
    assert _agent_mod._ai_review_ok({}, profile, _ai_job, _ai_res)[0] is False
finally:
    _agent_mod.llm.configured_for, _agent_mod.llm.review_match = _saved_cfg, _saved_review

# Stale no-email manual handoffs close once and stay closed; valid pending
# handoffs are untouched.
db.execute("UPDATE applications SET status='Failed / expired' WHERE method='manual'")
_hc_url = "https://probe.example/stale-no-email-handoff"
_hc_id, _ = db.upsert_job({"title": "Accountant", "company": "StaleHandoffCo", "url": _hc_url,
    "description": "Accountant role.", "location": "Nairobi, Kenya", "apply_email": "",
    "source": "ProbeStale", "published_at": ""})
_old_iso = (_dtmod.datetime.now(_dtmod.timezone.utc) - _dtmod.timedelta(days=9)).isoformat()
db.execute("UPDATE jobs SET discovered_at=?,last_seen_at=?,enriched_at=? WHERE id=?",
           (_old_iso, _old_iso, _old_iso, _hc_id))
_seed_manual_probe("stalehandoff001", _hc_id, _hc_url)
_rc = _agent_mod.AGENT.recheck_manual_queue()
assert _rc.get("closed_no_email") == 1, _rc
assert db.row("SELECT status FROM applications WHERE id='stalehandoff001'")["status"] == "Failed / expired"
assert db.row("SELECT status FROM handoffs WHERE application_id='stalehandoff001'")["status"] == "closed"
assert db.row("SELECT pipeline_state FROM jobs WHERE id=?", (_hc_id,))["pipeline_state"] == "no_email"
assert _agent_mod.AGENT.recheck_manual_queue().get("closed_no_email") == 0

# The encrypted cloud bundle carries the same schema (no plaintext DB/keys in
# git): pack + unpack a temp bundle and read the lifecycle columns back.
from jobpilot import clouddata
_broot = Path(tempfile.mkdtemp())
_bdata = _broot / "bundle-data"
_bdata.mkdir()
(_bdata / "jobpilot.db").write_bytes(clouddata._db_snapshot_bytes(db.DB_PATH))
_key = clouddata.ensure_local_key(_bdata)[0]
_enc = _broot / "data.enc"
assert clouddata.pack(_bdata, _enc, _key)["files"] >= 1
_restored = _broot / "restored"
clouddata.unpack(_enc, _restored, _key)
_rc_conn = _sqlite3.connect(_restored / "jobpilot.db")
try:
    _rc_cols = {r[1] for r in _rc_conn.execute("PRAGMA table_info(jobs)")}
    assert {"pipeline_state", "next_check_at", "last_seen_at"} <= _rc_cols, _rc_cols
    assert _rc_conn.execute("SELECT COUNT(*) FROM jobs WHERE pipeline_state<>'active'").fetchone()[0] >= 1
finally:
    _rc_conn.close()

# Snapshot is VACUUM-compact: freelist pages from deleted rows are not packed
_snap_src = _broot / "snap-src.db"
_sc = _sqlite3.connect(_snap_src)
_sc.execute("CREATE TABLE t(x TEXT)")
_sc.executemany("INSERT INTO t VALUES(?)", [("x" * 500,) for _ in range(2000)])
_sc.commit(); _sc.execute("DELETE FROM t WHERE rowid>10"); _sc.commit(); _sc.close()
_snap_bytes = clouddata._db_snapshot_bytes(str(_snap_src))
assert len(_snap_bytes) < _snap_src.stat().st_size, (len(_snap_bytes), _snap_src.stat().st_size)
_snap_db = _broot / "snap-out.db"; _snap_db.write_bytes(_snap_bytes)
_sc2 = _sqlite3.connect(_snap_db)
assert _sc2.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 10
_sc2.close()

# Bundle encoding is hex (GitHub push protection intermittently flags
# base64 ciphertext substrings like VolcEngine AKLT keys -> GH013 lost runs);
# legacy base64 tokens must still unpack.
import re as _re_b
_enc_now = _enc.read_bytes().strip()
assert _re_b.fullmatch(rb"[0-9a-f]+", _enc_now) and len(_enc_now) % 2 == 0, _enc_now[:60]
import io as _io_b, zipfile as _zip_b
_buf_b = _io_b.BytesIO()
with _zip_b.ZipFile(_buf_b, "w") as _zb:
    _zb.writestr("legacy.txt", "legacy-probe")
_leg_enc = _broot / "legacy.enc"
_leg_enc.write_bytes(clouddata._fernet(_key).encrypt(_buf_b.getvalue()))
_leg_out = _broot / "legacy-out"
clouddata.unpack(str(_leg_enc), str(_leg_out), _key)
assert (_leg_out / "legacy.txt").read_text(encoding="utf-8") == "legacy-probe"

# Bundle save-back retries transient push rejections (GH013 races) instead
# of losing the whole run; persistent failure still surfaces after 3 tries.
class _FakeRun:
    def __init__(self, rc): self.returncode = rc; self.stdout = ""; self.stderr = "push rejected (probe)" if rc else ""
_pb_calls = {"push": 0, "fail_until": 3}
_orig_crun = clouddata._run
def _fake_crun(cmd, cwd=None, binary=False, **kw):
    if len(cmd) > 1 and cmd[1] == "push":
        _pb_calls["push"] += 1
        return _FakeRun(1 if _pb_calls["push"] < _pb_calls["fail_until"] else 0)
    return _FakeRun(0)
clouddata._run = _fake_crun
try:
    clouddata.push_bundle(str(_enc), {"updated_at": "2026-12-22T00:00:00+00:00"},
                          remote="https://github.com/o/r.git", token="testtok")
    assert _pb_calls["push"] == 3, _pb_calls
    _pb_calls.update({"push": 0, "fail_until": 99})
    _pb_raised = False
    try:
        clouddata.push_bundle(str(_enc), {"updated_at": "2026-12-22T00:00:00+00:00"},
                              remote="https://github.com/o/r.git", token="testtok")
    except SystemExit:
        _pb_raised = True
    assert _pb_raised and _pb_calls["push"] == 3, _pb_calls
finally:
    clouddata._run = _orig_crun

# Cloud schedule pause/resume must use GitHub's PUT endpoints. POST is
# unrouted and GitHub reports a misleading 404 ("workflow/repo not found").
_root = Path(__file__).resolve().parents[1]
_cs_src = (_root / "jobpilot" / "cloudsync.py").read_text(encoding="utf-8")
_hub_src = (_root / "cloud-command" / "public" / "index.html").read_text(encoding="utf-8")
assert '_gh_request("PUT", f"/repos/{repo_slug()}/actions/workflows/{WORKFLOW}/{verb}")' in _cs_src
assert '${verb}`, {method: "PUT"}' in _hub_src

# Pause semantics: pausing stops FUTURE scheduled runs only — it must never
# cancel an in-flight run (that run finishes; work picks up on resume), and
# the backend waits for GitHub to confirm the flipped state before reporting.
_pause_src = _cs_src.split("def set_schedule_enabled(enabled):", 1)[1].split("\ndef ", 1)[0]
assert "/cancel" not in _pause_src, "pause must never cancel a run"
assert "_auth_ts" in _cs_src and "stale meta.json" in _cs_src, "sync tick must re-check bundle ts authoritatively"
# Restricted/Local scope must also skip the newer global boards (Jobicy/
# Himalayas/WWR), not just Remotive/RemoteOK/Arbeitnow.
_agent_src = (_root / "jobpilot" / "agent.py").read_text(encoding="utf-8")
assert '_GLOBAL = {"remotive", "remoteok", "arbeitnow", "jobicy", "himalayas", "wwr"}' in _agent_src
assert "time.time() + 1200" in _agent_src and "min(600, int(_enrich_remain))" in _agent_src, \
    "enrichment budget fits the schedule interval (1200s scan-wide, 600s/source)"
assert "_need = _need[:60]" not in _agent_src, "enrichment must not cap candidates at 60"
assert "_pending = [i for i in _need if i not in _enriched_idx" in _agent_src, "in-scan enrichment retry pass"
_disc_src = (_root / "jobpilot" / "discovery.py").read_text(encoding="utf-8")
assert "myjobmag-pages3" in _disc_src
_yml_src = (_root / ".github" / "workflows" / "jobpilot-agent.yml").read_text(encoding="utf-8")
assert "timeout-minutes: 45" in _yml_src and "cancel-in-progress: false" in _yml_src
# Dropped-slot hardening: off-peak cron minutes (not */30 at :00/:30), a
# per-step scan timeout so the always-run save-back still executes, and a
# watchdog workflow that re-dispatches when the last save goes stale.
assert 'cron: "7,37 * * * *"' in _yml_src and '"*/30 * * * *"' not in _yml_src
assert _yml_src.count("timeout-minutes: 35") == 1 and "if: always()" in _yml_src
assert "- name: Save cloud data back (encrypted bundle)" in _yml_src and _yml_src.count("run: python main.py --headless-scan") == 1
_wd_src = (_root / ".github" / "workflows" / "jobpilot-watchdog.yml").read_text(encoding="utf-8")
assert 'cron: "22,52 * * * *"' in _wd_src and "gh workflow run jobpilot-agent.yml" in _wd_src
assert "3000" in _wd_src and "actions: write" in _wd_src and "JOBPILOT_ACTIONS_SCHEDULE" in _wd_src
# Save-back failures are loud: a missing restore marker / data key exits
# nonzero (red run) instead of silently discarding the whole scan.
_cd_src = (_root / "tools" / "cloud_data.py").read_text(encoding="utf-8")
assert "return 4" in _cd_src and "was NOT saved" in _cd_src
# Profile uniqueness (v1.1.61): the cloud executor is main-only. The headless
# entry activates main before any cloud action, and the CLI seed refuses to
# pack a data dir whose active profile is another person.
_main_src = (_root / "main.py").read_text(encoding="utf-8")
assert '_db.switch_profile("main")' in _main_src and '_db.active_profile_id() != "main"' in _main_src, _main_src[:2000]
import importlib.util as _ilu, sqlite3 as _sq3
_spec_cd = _ilu.spec_from_file_location("cloud_data_tool", str(_root / "tools" / "cloud_data.py"))
_cd_tool = _ilu.module_from_spec(_spec_cd); _spec_cd.loader.exec_module(_cd_tool)
_seed_dir = Path(tempfile.mkdtemp())
_sc = _sq3.connect(str(_seed_dir / "jobpilot.db"))
_sc.execute("CREATE TABLE settings(k TEXT,v TEXT)")
_sc.execute("INSERT INTO settings VALUES('active_profile_id','someone-else')")
_sc.commit(); _sc.close()
assert _cd_tool._bundle_active_profile(str(_seed_dir)) == "someone-else"
class _SeedArgs: data = str(_seed_dir)
assert _cd_tool.cmd_seed(_SeedArgs()) == 2
assert not (_seed_dir / "cloud-data.key").exists()
_sc = _sq3.connect(str(_seed_dir / "jobpilot.db"))
_sc.execute("UPDATE settings SET v='main'"); _sc.commit(); _sc.close()
assert _cd_tool._bundle_active_profile(str(_seed_dir)) == "main"
assert "confirmed" in _pause_src and "schedule_state(timeout=10)" in _pause_src, _pause_src[-800:]
_app_src2 = (_root / "static" / "app.js").read_text(encoding="utf-8")
assert "does NOT cancel" in _app_src2 and "does NOT cancel" in _hub_src
assert "pause never cancels it" in (_root / "static" / "index.html").read_text(encoding="utf-8")
_cs_mod = _api_mod.cloudsync_mod
_orig_gh3 = _cs_mod._gh_request
_gh_seq = {"gets": 0}
_seen3 = []
def _fake_gh3(method, path, body=None, timeout=60):
    _seen3.append((method, path))
    if method == "PUT":
        return {}
    if method == "GET":
        _gh_seq["gets"] += 1
        return {"state": "active" if _gh_seq["gets"] < 2 else "disabled_manually"}
    return {}
_cs_mod._gh_request = _fake_gh3
try:
    _pr = _cs_mod.set_schedule_enabled(False)
    assert _pr.get("enabled") is False and _pr.get("confirmed") is True \
        and _pr.get("state") == "disabled_manually", _pr
    assert not any("/cancel" in p for _, p in _seen3), _seen3
finally:
    _cs_mod._gh_request = _orig_gh3
    _cs_mod._sched_cache.update(at=0.0, state="unknown")

# SMTP blocker: only the LATEST send outcome matters — a transient failure
# followed by a successful send must not flag forever (wifi-drop regression).
_sub_app = db.row("SELECT id, submitted_at FROM applications WHERE COALESCE(submitted_at,'')<>'' "
                  "ORDER BY submitted_at DESC LIMIT 1")
assert _sub_app, "need a submitted application for the blocker test"
def _smtp_blocker_ids():
    return {b["id"] for b in blockers_mod.compute() if b["id"] == "smtp-send-failing"}
try:
    db.execute("INSERT INTO app_events(id,application_id,event,detail,created_at) VALUES(?,?,?,?,?)",
               (db.new_id(), _sub_app["id"], "Send failed",
                "SMTPServerDisconnected: Server not connected (stale probe)", "2000-01-01T00:00:00+00:00"))
    assert "smtp-send-failing" not in _smtp_blocker_ids(), "later success must clear the blocker"
    db.execute("INSERT INTO app_events(id,application_id,event,detail,created_at) VALUES(?,?,?,?,?)",
               (db.new_id(), _sub_app["id"], "Send failed",
                "SMTPServerDisconnected: Server not connected (fresh probe)", "2999-01-01T00:00:00+00:00"))
    _sb = [b for b in blockers_mod.compute() if b["id"] == "smtp-send-failing"]
    assert _sb and "1 failed attempt" in _sb[0]["title"] and "fresh probe" in _sb[0]["detail"], _sb
finally:
    db.execute("DELETE FROM app_events WHERE detail LIKE '%probe)'")

# SMTP send: transient disconnect retries once on a fresh connection;
# authentication failure does not retry.
_mailer_mod = _agent_mod.mailer
class _FakeSMTP:
    attempts = 0; logins = 0; mode = "disconnect"
    def __init__(self, host, port, timeout=25): _FakeSMTP.attempts += 1
    def starttls(self): pass
    def login(self, user, pw):
        _FakeSMTP.logins += 1
        if _FakeSMTP.mode == "auth":
            raise _mailer_mod.smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
    def send_message(self, msg):
        if _FakeSMTP.mode == "disconnect" and _FakeSMTP.attempts < 2:
            raise _mailer_mod.smtplib.SMTPServerDisconnected("Server not connected")
    def quit(self): pass
_orig_smtp_cls = _mailer_mod.smtplib.SMTP
_mailer_mod.smtplib.SMTP = _FakeSMTP
try:
    _smtp_settings = {"smtp_host": "smtp.gmail.com", "smtp_port": "587", "smtp_tls": "true",
                      "smtp_user": "me@example.com", "smtp_pass": "app-password", "smtp_from": "me@example.com"}
    _smtp_profile = {"full_name": "Jane Doe", "email": "me@example.com", "phone": "+254700000000",
                     "location": "Nairobi"}
    _smtp_app = {"recipient": "hr@example.com", "subject": "Application for Accountant - Jane Doe",
                 "body": "Dear Hiring Team,\n\nI am applying for the Accountant role.\n\nThank you.",
                 "cover_letter": "Dear Hiring Team,\n\nI am applying.\n\nKind regards,\nJane Doe"}
    _FakeSMTP.attempts = 0; _FakeSMTP.logins = 0; _FakeSMTP.mode = "disconnect"
    _ref = _mailer_mod.send_email(_smtp_settings, _smtp_profile, _smtp_app, [])
    assert _ref.startswith("smtp:smtp.gmail.com:") and _FakeSMTP.attempts == 2 and _FakeSMTP.logins == 2, (_ref, _FakeSMTP.attempts, _FakeSMTP.logins)
    _FakeSMTP.attempts = 0; _FakeSMTP.logins = 0; _FakeSMTP.mode = "auth"
    _auth_raised = False
    try:
        _mailer_mod.send_email(_smtp_settings, _smtp_profile, _smtp_app, [])
    except _mailer_mod.smtplib.SMTPAuthenticationError:
        _auth_raised = True
    assert _auth_raised and _FakeSMTP.attempts == 1 and _FakeSMTP.logins == 1, (_auth_raised, _FakeSMTP.attempts)
finally:
    _mailer_mod.smtplib.SMTP = _orig_smtp_cls

# Network healing: a failed detail fetch must not earn a no-email cooldown
# (fetched=False), while a fetched page with no email reports fetched=True.
_orig_det_fetch = _agent_mod.discovery._fetch_html_browser
_enrich_job = {"id": "", "url": "https://probe.example/net-fail", "source": "MyJobMag",
               "description": "Accountant role in Nairobi.", "apply_email": ""}
try:
    def _net_fail(url, timeout=15):
        raise _ue_mod.URLError("network unreachable (probe)")
    _agent_mod.discovery._fetch_html_browser = _net_fail
    _em_x, _cl_x, _q_x, _fetched_x = _agent_mod._enrich_job_listing_ex(_enrich_job)
    assert _fetched_x is False and not _em_x, (_em_x, _fetched_x)
    _enrich_job2 = dict(_enrich_job, url="https://probe.example/net-ok")
    _agent_mod.discovery._fetch_html_browser = \
        lambda url, timeout=15: "<html><body><p>Accountant role. Apply on our careers page.</p></body></html>"
    _em_y, _cl_y, _q_y, _fetched_y = _agent_mod._enrich_job_listing_ex(_enrich_job2)
    assert _fetched_y is True and not _em_y, (_em_y, _fetched_y)
finally:
    _agent_mod.discovery._fetch_html_browser = _orig_det_fetch

# MyJobMag fetcher bails after 3 consecutive page failures (dead network
# must not drag the scan through every rotated path at 20s timeouts).
_mj_calls = []
_orig_fetch_html = _agent_mod.discovery._fetch_html
def _mj_down(url, timeout=20):
    _mj_calls.append(url)
    raise _ue_mod.URLError("network unreachable (probe)")
_agent_mod.discovery._fetch_html = _mj_down
try:
    _mj_raised = False
    try:
        _agent_mod.discovery.fetch_myjobmag()
    except _ue_mod.URLError:
        _mj_raised = True
    assert _mj_raised and len(_mj_calls) == 4, (_mj_raised, _mj_calls)  # feed + 3 pages, then bail
finally:
    _agent_mod.discovery._fetch_html = _orig_fetch_html

# --- Expanded Kenyan sources (2026-12-27): parsers, apply-URL, Kenya gate ---
assert {"vacancyco", "workke", "jobooro", "careerjet", "indeedke"} <= set(_disc.FETCHERS), sorted(_disc.FETCHERS)
assert {"pigiame", "jobinkenya", "atomcareer", "joballer"} <= set(_disc.FETCHERS), sorted(_disc.FETCHERS)
assert "indeedke" not in db.DEFAULT_SETTINGS["sources"]  # retired: ke.indeed.com DNS is dead
assert {"internshipske", "campusbiz", "cazini"} <= set(_disc.FETCHERS), sorted(_disc.FETCHERS)
assert {"internshipske", "campusbiz", "cazini"} <= set(db.DEFAULT_SETTINGS["sources"].split(","))
assert {"employd", "sslrecruitment", "earlyhr"} <= set(_disc.FETCHERS), sorted(_disc.FETCHERS)
assert {"employd", "sslrecruitment", "earlyhr"} <= set(db.DEFAULT_SETTINGS["sources"].split(","))
# Sources are account-global: never per-profile overlay keys (one list
# serves every profile + the cloud schedule).
assert "sources" not in db.PROFILE_SETTING_KEYS and "sources" not in db._PROFILE_PREF_KEYS
assert "custom_sources" not in db.PROFILE_SETTING_KEYS and "career_pages" not in db.PROFILE_SETTING_KEYS
for _bk in ("myjobmag", "brightermonday", "jobwebkenya", "careerpoint", "jobsinkenya",
            "corporate_staffing", "ajiraplex", "fuzu", "vacancyco", "workke",
            "jobooro", "careerjet", "pigiame", "jobinkenya", "atomcareer", "joballer",
            "internshipske", "campusbiz", "cazini", "employd", "sslrecruitment", "earlyhr"):
    assert _bk in db.DEFAULT_SETTINGS["sources"].split(",") and _bk in _disc.KENYAN_SOURCE_KEYS, _bk
    assert _bk in _agent_mod._LOCAL_BOARDS, _bk
_cp_all = "\n".join(db.DEFAULT_CAREER_PAGES)
for _expect in ("summitrecruitment.com/careers", "recoursfour.com/careers",
                "peoplelink.co.ke/jobs", "flexi-personnel.com/careers",
                "workforceafrica.com/career", "careerdirections.co.ke/careers",
                "stratostaff.com/careers", "britesmanagement.com/jobs",
                "reedsafrica.co.ke/careers", "publicservice.go.ke/careers",
                "psckjobs.go.ke", "neaims.go.ke", "kra.go.ke/careers",
                "centralbank.go.ke/careers", "treasury.go.ke/careers",
                "kcbgroup.com/careers", "equitygroupholdings.com/careers",
                "co-opbank.co.ke/careers", "absakenya.co.ke/careers",
                "ncbagroup.com/careers", "dtbafrica.com/careers", "imbank.com/careers",
                "stanbicbank.co.ke/careers", "familybank.co.ke/careers",
                "nationalbank.co.ke/careers", "sbmbank.co.ke/careers",
                "boakenya.com/careers", "kwft.co.ke/careers", "faulu.co.ke/careers",
                "4gcapital.com/careers", "musoni.co.ke/careers", "tala.co.ke/careers",
                "branch.co/careers", "mkopa.com/careers", "watucredit.com/careers",
                "mogo.co.ke/careers", "safaricom.co.ke/careers", "pesapal.com/careers",
                "cellulant.io/careers", "flutterwave.com/careers", "onafriq.com/careers",
                "britam.com/careers", "jubileeinsurance.com/careers", "cic.co.ke/careers",
                "icealion.com/careers", "apainsurance.org/careers",
                "madison.co.ke/careers", "kenindia.com/careers"):
    assert _expect in _cp_all, _expect
_vc = _disc.parse_vacancyco_page(
    '<a href="/jobs/accountant-acme-abc123">Accountant \u2013 Acme Ltd, Nairobi</a>'
    '<a href="/about">About us page link</a>')
assert _vc and _vc[0]["title"] == "Accountant" and _vc[0]["company"] == "Acme Ltd" \
    and _vc[0]["location"] == "Nairobi" and _vc[0]["source"] == "Vacancy.co.ke", _vc
_wk = _disc.parse_workke_page(
    '<a href="/jobs/accountant-nairobi-a1b2c3">Acme Ltd \u00b7 Nairobi Accountant Closing 31 December 2026</a>')
assert _wk and _wk[0]["title"] == "Accountant" and _wk[0]["company"] == "Acme Ltd" \
    and _wk[0]["location"] == "Nairobi" and _wk[0]["closing_at"] == "2026-12-31", _wk
_gb = _disc.parse_generic_board_page(
    '<a href="/viewjob?jk=123">Accountant at Acme</a>'
    '<a href="/rc/clk?jk=9">Remote Finance Officer Worldwide</a>'
    '<a href="/jobs">Find Jobs</a>',
    "https://ke.indeed.com/", "Indeed KE")
assert len(_gb) == 2 and _gb[0]["title"] == "Accountant" and _gb[0]["company"] == "Acme" \
    and _gb[1]["location"] == "Worldwide", _gb
assert _disc.find_apply_url('<a href="/apply/9">Details</a><a href="/x">Apply Now</a>',
                            "https://probe.example/job/1") == "https://probe.example/apply/9"
assert _disc.find_apply_url('<a href="/posting/1">Apply Now</a>',
                            "https://probe.example/job/1") == "https://probe.example/posting/1"
assert _disc.find_apply_url('<a href="/posting/1">Read more</a>',
                            "https://probe.example/job/1") == ""
# Board service addresses from the new boards are never employer emails.
assert _disc._clean_email("services@vacancy.co.ke") == ""
assert _disc._clean_email("support@work.ke") == ""
assert _disc._clean_email("jobs@careerjet.co.ke") == ""
assert not _agent_mod._usable_board_email("no-reply@indeed.com")
# Freshness buckets: <=24h / <=7d / <=30d / older / undated.
_now = _dtmod.datetime.now(_dtmod.timezone.utc)
_rk = lambda d: _agent_mod._published_rank({"published_at": d})
assert _rk(_now.isoformat()) == 0 and _rk((_now - _dtmod.timedelta(days=3)).date().isoformat()) == 1
assert _rk((_now - _dtmod.timedelta(days=10)).date().isoformat()) == 2
assert _rk((_now - _dtmod.timedelta(days=40)).date().isoformat()) == 3 and _rk("") == 4
assert {"fresh_24h", "fresh_7d", "fresh_30d", "fresh_undated", "career_page_failures",
        "source_unavailable"} <= set(_agent_mod.Agent._fresh_pipeline())
# Kenya gate: positively outside-Kenya listings from Kenyan sources are
# excluded (incl. worldwide-remote accepting Kenyan applicants); unplaced
# and Kenyan-evidenced listings stay.
_ke_prof = {"home_country": "Kenya", "apply_scope": "all"}
assert _disc.based_outside_kenya({"location": "London", "title": "Accountant"}, _ke_prof) is True
assert _disc.based_outside_kenya({"location": "Worldwide", "arrangement": "Remote",
                                  "title": "Accountant"}, _ke_prof) is True
assert _disc.based_outside_kenya({"location": "Worldwide", "title": "Accountant Nairobi"}, _ke_prof) is False
assert _disc.based_outside_kenya({"location": "Nairobi, Kenya", "title": "Accountant"}, _ke_prof) is False
assert _disc.based_outside_kenya({"location": "", "title": "Accountant"}, _ke_prof) is False
assert _disc.job_matches_search(_ke_prof, {"location": "London", "title": "Accountant"}, source="indeedke") is False
assert _disc.job_matches_search(_ke_prof, {"location": "London", "title": "Accountant"}, source="remotive") is True
assert _disc.job_matches_search({"home_country": "Kenya", "apply_scope": "local"},
                                {"location": "Worldwide", "arrangement": "Remote", "title": "Accountant"}) is False
assert _disc.job_matches_search({"home_country": "Kenya", "apply_scope": "local"},
                                {"location": "Nairobi, Kenya", "title": "Accountant"}) is True
# --- More local Kenyan boards: PigiaMe / JobInKenya / AtomCareer / Joballer ---
_pg = _disc.parse_pigiame_jobs(
    '<a href="https://www.pigiame.co.ke/listings/junior-accountant-6884838">JUNIOR ACCOUNTANT</a>'
    '<a href="https://www.pigiame.co.ke/jobs">Jobs in Kenya</a>'
    '<a href="/listings/operations-manager-123">OPERATIONS MANAGER</a>')
assert [j["title"] for j in _pg] == ["JUNIOR ACCOUNTANT", "OPERATIONS MANAGER"], _pg
assert all(j["source"] == "PigiaMe" and j["location"] == "Kenya" for j in _pg), _pg
_orig_fhb = _disc._fetch_html_browser
_atom_html = ('<a href="https://www.atomcareer.co.ke/jobs/finance-accounting/legal-officer-acme">Legal Officer\u2197</a>'
              '<a href="https://www.atomcareer.co.ke/jobs-categories">Categories</a>'
              '<a href="https://www.atomcareer.co.ke/companies/acme">Acme</a>'
              '<a href="https://www.atomcareer.co.ke/jobs-categories/finance-accounting">Finance &amp; Accounting Jobs</a>')
_disc._fetch_html_browser = lambda url, timeout=15: _atom_html
try:
    _atom = _disc.fetch_atomcareer()
finally:
    _disc._fetch_html_browser = _orig_fhb
assert [j["title"] for j in _atom] == ["Legal Officer"] and _atom[0]["source"] == "AtomCareer", _atom
_jb_html = ('<a href="https://joballer.com/kca-university-vacancies/lecturer-in-books">Lecturer In Books</a>'
            '<a href="https://joballer.com/kca-university-vacancies">KCA University</a>'
            '<a href="https://joballer.com/kca-university-vacancies/lecturer-in-books-2">Lecturer In Books</a>')
_disc._fetch_html_browser = lambda url, timeout=15: _jb_html
try:
    _jb = _disc.fetch_joballer()
finally:
    _disc._fetch_html_browser = _orig_fhb
assert [j["title"] for j in _jb] == ["Lecturer In Books"], _jb
_rss_jik = ("<rss><channel>"
            "<item><title>Finance Trainee</title><link>https://jobinkenya.co.ke/job/finance-trainee-at-acme/</link>"
            "<description>Finance Trainee role in Nairobi, Kenya.</description>"
            "<pubDate>Fri, 02 Jan 2027 10:00:00 +0300</pubDate></item>"
            "<item><title>Lecturer</title><link>https://jobinkenya.co.ke/job/lecturer-at-gretsa/</link>"
            "<description>Lecturer position.</description><pubDate>Fri, 02 Jan 2027 09:00:00 +0300</pubDate></item>"
            "</channel></rss>")
def _jik_fetch(url, timeout=15):
    if "nairobi" in url: return _rss_jik
    if "mombasa" in url: raise _ue_t.URLError("timed out")
    return "<rss><channel></channel></rss>"
_disc._fetch_html_browser = _jik_fetch
try:
    _jik = _disc.fetch_jobinkenya()
finally:
    _disc._fetch_html_browser = _orig_fhb
assert [j["title"] for j in _jik] == ["Finance Trainee", "Lecturer"], _jik
assert all(j["published_at"] for j in _jik), _jik
# Internships.co.ke: /job/<slug>-at-<employer>/ cards only, employer from slug
_ike_html = ('<a href="https://internships.co.ke/job/finance-intern-at-acme-ltd/">Finance Intern</a>'
             '<a href="https://internships.co.ke/job-type/internship/">Internships</a>'
             '<a href="https://internships.co.ke/job-location-type/on-site/">On-site 78 Jobs</a>')
_disc._fetch_html_browser = lambda url, timeout=15: _ike_html
try:
    _ike = _disc.fetch_internshipske()
finally:
    _disc._fetch_html_browser = _orig_fhb
assert [j["title"] for j in _ike] == ["Finance Intern"] and _ike[0]["company"] == "Acme Ltd", _ike
# CampusBiz: '<type> <title> at <company> ...' vacancy cards, type prefix dropped
_cb = _disc.parse_campusbiz_jobs(
    '<a href="https://campusbiz.co.ke/careers/vacancy/1008137-kuehnenagel-road-logistics-internship-nrb/">'
    'Internship Road Logistics / Customs Internship at Kuehne+Nagel Kuehne+Nagel, a global logistics company</a>'
    '<a href="https://campusbiz.co.ke/careers/jobs-in-kenya/internships/">Internships</a>')
assert [j["title"] for j in _cb] == ["Road Logistics / Customs Internship"], _cb
# Cazini internships: avatar initial dropped, company/location split, relative date parsed
_cz = _disc.parse_cazini_jobs(
    '<a href="https://jobs.cazini.co.ke/jobs/legal-services-attachment-ca-nairobi">'
    'C Legal Services Attachment at Communications Authority of Kenya (CA) \u00b7 Nairobi \u00b7 internship Posted 21 hours ago</a>'
    '<a href="https://jobs.cazini.co.ke/jobs/latest">Latest jobs</a>')
assert len(_cz) == 1 and _cz[0]["title"] == "Legal Services Attachment", _cz
assert _cz[0]["company"].startswith("Communications Authority") and _cz[0]["location"] == "Nairobi", _cz
assert _cz[0]["published_at"], _cz
# --- Email-rich agency boards: Employd / SSL Recruitment / Early HR ---
_emp = _disc.parse_employd_jobs(
    '<h3>Account Assistant</h3><p>Account assistant role in Nairobi, reconciliations and invoicing duties. '
    'Qualified candidates share CVs to jobs@employd.co.ke with the subject line.</p>'
    '<a href="mailto:hro@employd.co.ke">Apply</a>'
    '<h3>Site Engineer</h3><p>Site engineer role in Mombasa, civil works supervision experience required for projects.</p>')
assert [j["title"] for j in _emp] == ["Account Assistant", "Site Engineer"], _emp
assert _emp[0]["apply_email"] == "jobs@employd.co.ke" and _emp[0]["location"] == "Nairobi", _emp
assert _emp[0]["url"] != _emp[1]["url"] and _emp[1]["location"] == "Mombasa", _emp
_ssl_html = ('<a href="https://sslrecruitment.com/jobs/accounts-assistant-local/">ACCOUNTS ASSISTANT \u2013 LOCAL</a>'
             '<a href="https://sslrecruitment.com/local-recruitment-jobs-in-kenya/">Local Recruitment Jobs</a>')
_disc._fetch_html_browser = lambda url, timeout=15: _ssl_html
try:
    _ssl = _disc.fetch_sslrecruitment()
finally:
    _disc._fetch_html_browser = _orig_fhb
assert [j["title"] for j in _ssl] == ["ACCOUNTS ASSISTANT \u2013 LOCAL"], _ssl
_ehr_html = ('<a href="https://earlyhrconsultants.com/jobs/telesales-agents-in-nairobi">TELESALES AGENTS</a>'
             '<a href="https://earlyhrconsultants.com/about/">About Us</a>')
_disc._fetch_html_browser = lambda url, timeout=15: _ehr_html
try:
    _ehr = _disc.fetch_earlyhr()
finally:
    _disc._fetch_html_browser = _orig_fhb
assert [j["title"] for j in _ehr] == ["TELESALES AGENTS"], _ehr
# Internship boards hunt only when the active profile's Beginner mode is on
assert _agent_mod._drop_internship_sources(["myjobmag", "cazini", "campusbiz"], True) == (["myjobmag", "cazini", "campusbiz"], 0)
assert _agent_mod._drop_internship_sources(["myjobmag", "Cazini", "internshipske"], False) == (["myjobmag"], 2)
assert _agent_mod._drop_internship_sources([], False) == ([], 0)
# --- Daily auto-discovery: validated additions only, dry-run writes nothing ---
_canned_v = [
    {"name": "Good Jobs", "url": "https://goodjobs.example/jobs", "kind": "job_board", "reason": "", "valid": True, "detail": "9 listings", "count": 9, "sample_titles": []},
    {"name": "Thin Board", "url": "https://thin.example/jobs", "kind": "job_board", "reason": "", "valid": True, "detail": "1", "count": 1, "sample_titles": []},
    {"name": "Dead Feed", "url": "https://dead.example/feed.xml", "kind": "rss_feed", "reason": "", "valid": False, "detail": "unreachable", "count": 0, "sample_titles": []},
    {"name": "RSS Wire", "url": "https://rsswire.example/feed.xml", "kind": "rss_feed", "reason": "", "valid": True, "detail": "12 items", "count": 12, "sample_titles": []}]
_fake_cands = [{"name": c["name"], "url": c["url"], "kind": c["kind"]} for c in _canned_v]
_orig_vsc = _disc.validate_source_candidates
_disc.validate_source_candidates = lambda cands, existing=(): _canned_v
try:
    _ad_dry = _disc.auto_discover_sources(db.get_settings(), db.get_profile(), candidates=_fake_cands, dry_run=True)
    assert _ad_dry["checked"] == 4 and _ad_dry["eligible"] == 2 and not _ad_dry["added"], _ad_dry
    assert [p["name"] for p in _ad_dry["would_add"]] == ["Good Jobs", "RSS Wire"], _ad_dry
    _bak_pages = db.get_settings().get("career_pages") or ""
    _bak_custom = db.get_settings().get("custom_sources") or ""
    _bak_srcs = db.get_settings().get("sources") or ""
    try:
        _ad = _disc.auto_discover_sources(db.get_settings(), db.get_profile(), candidates=_fake_cands)
        assert len(_ad["added"]) == 2, _ad
        _now_s = db.get_settings()
        assert "https://goodjobs.example/jobs" in (_now_s.get("career_pages") or ""), _now_s.get("career_pages")
        assert "rsswire.example" in (_now_s.get("custom_sources") or ""), _now_s.get("custom_sources")
        assert "careers" in (_now_s.get("sources") or "").split(",") and "custom-rss-" in (_now_s.get("sources") or "")
        # daily gate: ran today -> not due; yesterday -> due; disabled -> not due
        assert _disc.auto_discover_due(_now_s) is False
        _disc._hunt_state_set("auto_discover_date", "2000-01-01")
        assert _disc.auto_discover_due(_now_s) is True
        assert _disc.auto_discover_due({**_now_s, "auto_discover_sources": "false"}) is False
        # daily report carries checked/added
        _rep = _agent_mod.build_report(since_iso="2000-01-01", cloud_only=False)
        assert "Auto-discovered sources: checked" in _rep and "Good Jobs" in _rep and "RSS Wire" in _rep, _rep[:2000]
    finally:
        db.set_settings({"career_pages": _bak_pages, "custom_sources": _bak_custom, "sources": _bak_srcs})
finally:
    _disc.validate_source_candidates = _orig_vsc
    _disc._hunt_state_set("auto_discover_date", "")
    _disc._hunt_state_set("auto_discover_history", [])
# custom sources added by discovery actually fetch in scans (kind dispatch)
_bak_custom2 = db.get_settings().get("custom_sources") or ""
db.set_settings({"custom_sources": json.dumps([{"id": "custom-test1", "name": "Test Board", "url": "https://board.example/jobs", "kind": "job_board"}])})
_disc._fetch_html_browser = lambda url, timeout=15: '<a href="https://board.example/jobs/accountant-1">Accountant Job Vacancy</a>'
try:
    _cf = _disc._custom_fetcher("custom-test1")
    assert _cf is not None
    _cf_jobs = _cf()
    assert _cf_jobs and "Accountant" in _cf_jobs[0]["title"], _cf_jobs
finally:
    _disc._fetch_html_browser = _orig_fhb
    db.set_settings({"custom_sources": _bak_custom2})
# --- Daily source maintenance: heal recovered, retire confirmed-dead ---
_old_iso = "2000-01-01T00:00:00+00:00"
_now_iso = db.now_iso()
_bak_health = _disc._hunt_state_get("health", {}) or {}
_bak_page_health = _disc._hunt_state_get("career_page_health", {}) or {}
_bak_maint_hist = _disc._hunt_state_get("source_maintenance_history", []) or []
# streak bookkeeping: zero-yield + failure streaks accumulate and reset
_disc.record_source_health("streaksrc", fetched=0)
_disc.record_source_health("streaksrc", fetched=0)
assert (_disc._hunt_state_get("health", {}) or {}).get("streaksrc", {}).get("zero_runs") == 2
_disc.record_source_health("streaksrc", fetched=5)
_sr = (_disc._hunt_state_get("health", {}) or {}).get("streaksrc", {})
assert _sr.get("zero_runs") == 0 and _sr.get("failures") == 0, _sr
_disc.record_source_health("streaksrc", fetched=0, error="TimeoutError: slow")
_disc.record_source_health("streaksrc", fetched=0, error="TimeoutError: slow")
_sr = (_disc._hunt_state_get("health", {}) or {}).get("streaksrc", {})
assert _sr.get("failures") == 2 and _sr.get("fail_since"), _sr
_bak_srcs2 = db.get_settings().get("sources") or ""
_bak_pages2 = db.get_settings().get("career_pages") or ""
try:
    db.set_settings({"sources": "goodsrc,deadsrc,zerosrc,flakysrc,watchsrc,careers",
                     "career_pages": "https://dead.example/careers\nhttps://alive.example/careers"})
    _disc._hunt_state_set("health", {
        "deadsrc": {"runs": 9, "failures": 3, "fail_since": _old_iso,
                    "last_error": "URLError: urlopen error [Errno -2] Name or service not known"},
        "zerosrc": {"runs": 40, "failures": 0, "zero_runs": 20, "zero_since": _old_iso},
        "flakysrc": {"runs": 8, "failures": 2, "fail_since": _now_iso,
                     "last_error": "TimeoutError: slow"},
        "watchsrc": {"runs": 8, "failures": 2, "fail_since": _now_iso,
                     "last_error": "TimeoutError: slow"}})
    _disc._hunt_state_set("career_page_health", {
        "https://dead.example/careers": {"failures": 6, "fail_since": _old_iso,
                                         "last_error": "HTTPError: HTTP Error 404: Not Found"}})
    _disc._hunt_state_set("source_maintenance_date", "")
    _disc._hunt_state_set("source_maintenance_history", [])
    _probe_map = {"deadsrc": (False, 0, "URLError: getaddrinfo failed"),
                  "zerosrc": (False, 0, ""),
                  "flakysrc": (True, 7, ""),
                  "watchsrc": (False, 0, "TimeoutError: slow")}
    _page_map = {"https://dead.example/careers": (False, 0, "HTTPError: HTTP Error 404: Not Found")}
    assert _disc.maintain_due(db.get_settings()) is True
    _m_dry = _disc.maintain_sources(db.get_settings(), dry_run=True,
                                    probe=_probe_map, page_probe=_page_map)
    assert _m_dry["probed"] == 4 and _m_dry["healed"] == ["flakysrc"], _m_dry
    assert {d["name"] for d in _m_dry["disabled"]} == {"deadsrc", "zerosrc", "dead.example"}, _m_dry
    assert _m_dry["watching"] == ["watchsrc"] and _m_dry["pages_removed"] == ["https://dead.example/careers"], _m_dry
    # dry-run wrote nothing
    assert "deadsrc" in (db.get_settings().get("sources") or "")
    assert _disc.maintain_due(db.get_settings()) is True
    assert not (_disc._hunt_state_get("source_maintenance_history", []) or [])
    _m = _disc.maintain_sources(db.get_settings(), probe=_probe_map, page_probe=_page_map)
    assert _m["healed"] == ["flakysrc"] and _m["watching"] == ["watchsrc"], _m
    _now_s2 = db.get_settings()
    _ids2 = (_now_s2.get("sources") or "").split(",")
    assert "deadsrc" not in _ids2 and "zerosrc" not in _ids2, _ids2
    assert "flakysrc" in _ids2 and "watchsrc" in _ids2 and "goodsrc" in _ids2 and "careers" in _ids2, _ids2
    assert "dead.example" not in (_now_s2.get("career_pages") or "") and "alive.example" in (_now_s2.get("career_pages") or "")
    _fh = (_disc._hunt_state_get("health", {}) or {}).get("flakysrc", {})
    assert _fh.get("failures") == 0, _fh
    assert _disc.maintain_due(_now_s2) is False  # ran today
    _rep2 = _agent_mod.build_report(since_iso="2000-01-01", cloud_only=False)
    assert "Source maintenance: probed" in _rep2 and "retired deadsrc" in _rep2 and "healed flakysrc" in _rep2, _rep2[:2500]
finally:
    db.set_settings({"sources": _bak_srcs2, "career_pages": _bak_pages2})
    _disc._hunt_state_set("health", _bak_health)
    _disc._hunt_state_set("career_page_health", _bak_page_health)
    _disc._hunt_state_set("source_maintenance_history", _bak_maint_hist)
    _disc._hunt_state_set("source_maintenance_date", "")
# Sources migration v9-v12: indeedke stripped, new boards added, version stamped
import sqlite3 as _sq3_t
_mc3 = _sq3_t.connect(":memory:")
_mc3.execute("CREATE TABLE settings(k TEXT PRIMARY KEY, v TEXT)")
_mc3.execute("INSERT INTO settings VALUES('sources','myjobmag,brightermonday,careerpoint,linkedin,indeedke')")
_mc3.execute("INSERT INTO settings VALUES('sources_version','8')")
db._migrate_sources(_mc3)
_msrc9 = _mc3.execute("SELECT v FROM settings WHERE k='sources'").fetchone()[0]
assert "indeedke" not in _msrc9.split(",") and {"pigiame", "jobinkenya", "atomcareer", "joballer",
                                                "internshipske", "campusbiz", "cazini",
                                                "employd", "sslrecruitment", "earlyhr"} <= set(_msrc9.split(",")), _msrc9
assert _mc3.execute("SELECT v FROM settings WHERE k='sources_version'").fetchone()[0] == "12"
_mc3.close()
# _detail_enrich returns the actual application URL and caches it.
_orig_browser_au = _disc._fetch_html_browser
_au_html = ("<html><body><main><p>Accountant role at Acme in Nairobi, reconciliations and "
            "payables. " * 3 + "</p><a href=\"https://probe.example/apply/123\">Apply Now</a>"
            "</main></body></html>")
_disc._fetch_html_browser = lambda url, timeout=15: _au_html
try:
    _au_job = {"id": "", "url": "https://probe.example/au-probe", "source": "ProbeBoard",
               "description": "", "apply_email": ""}
    _em_a, _cl_a, _q_a, _txt_a, _fetched_a, _au_a = _agent_mod._detail_enrich(_au_job)
    assert _fetched_a is True and _au_a == "https://probe.example/apply/123", (_fetched_a, _au_a)
    _em_b, _cl_b, _q_b, _txt_b, _fetched_b, _au_b = _agent_mod._detail_enrich(_au_job)
    assert _fetched_b is False and _au_b == "https://probe.example/apply/123", (_fetched_b, _au_b)
finally:
    _disc._fetch_html_browser = _orig_browser_au

# Skills-coverage denominator: alternate department tracks and email-address
# words must not count against the applicant (NHC Management Trainee case).
_nhc_prof = {"skills": "Finance, Microsoft Office Suite, Data Analysis, Communication",
             "target_titles": "Accountant, Finance Officer, Treasury Accountant",
             "experience": "2 years finance experience", "summary": "", "cv_text": "",
             "max_years_exp": "3", "home_country": "Kenya", "apply_scope": "restricted",
             "restrict_country": "Kenya", "location": "Nairobi, Kenya"}
_nhc_text = ("Management Trainee Program. Available Departments Accounts / Finance "
             "Communication Nursing Marketing IT Graphic Design Patient Assistant. "
             "Assist with record keeping, reporting and data analysis. "
             "Degree in Finance or a related field. Proficient in Microsoft Office suite. "
             "Strong communication skills. Email CV to recruitment@nhcmaisha.co.ke "
             "on or before 30-12-2026, subject must include position title.")
_cov_skills = _agent_mod._coverage_skill_set(_nhc_text, _nhc_prof)
assert "nursing" not in _cov_skills and "marketing" not in _cov_skills \
    and "graphic design" not in _cov_skills and "recruitment" not in _cov_skills, _cov_skills
assert {"finance", "microsoft office", "data analysis"} <= set(_cov_skills), _cov_skills
_nhc_job = {"title": "Management Trainee", "company": "NHC Maisha", "description": _nhc_text,
            "requirements": "", "location": "Kenya, Nairobi", "arrangement": "",
            "salary": "", "apply_email": "recruitment@nhcmaisha.co.ke",
            "source": "Jobs in Kenya", "published_at": ""}
_nhc_met, _nhc_reasons = _agent_mod._cloud_requirements_met(
    _nhc_job, score_job(_nhc_prof, _nhc_job), _nhc_prof)
assert not any("skills coverage" in r for r in _nhc_reasons), _nhc_reasons
# Deadline formats: dd-mm-yyyy with deadline wording parses; a bare invoice
# date with no deadline context is never taken as a closing date.
assert _disc.find_deadline("email your CV on or before 30-12-2026") == "2026-12-30"
assert _disc.find_deadline("Submit by 5/1/2027 please") == "2027-01-05"
assert _disc.find_deadline("Invoice dated 15-01-2027 for services rendered.") == ""
# AI gate judge: soft reasons only, confident verdicts cached, hard reasons
# never reach the judge, unconfigured AI -> inconclusive (None).
assert _agent_mod._soft_gate_reasons(["skills coverage 50% < 60%", "title does not match your target roles"]) \
    == ["skills coverage 50% < 60%", "title does not match your target roles"]
assert _agent_mod._soft_gate_reasons(["senior/management scope (x)", "skills coverage 50% < 60%"]) \
    == ["skills coverage 50% < 60%"]
_jkey = _agent_mod._AI_JUDGE_CACHE_PREFIX + db.dedupe_key({"url": "https://probe.example/gate-judge-probe"})
db.execute("DELETE FROM hunt_state WHERE k=?", (_jkey,))
_jjob = {"url": "https://probe.example/gate-judge-probe", "title": "Management Trainee",
         "company": "JudgeCo", "description": _nhc_text, "requirements": "",
         "location": "Kenya, Nairobi", "apply_email": "hr@judge.co.ke",
         "source": "ProbeJudge", "published_at": ""}
_saved_cfg2, _saved_judge = _agent_mod.llm.configured_for, _agent_mod.llm.judge_gate_override
try:
    _agent_mod.llm.configured_for = lambda settings, agent: False
    assert _agent_mod._ai_soft_gate_judge({}, _nhc_prof, _jjob, {"score": 62},
                                          ["skills coverage 50% < 60%"])[0] is None
    _agent_mod.llm.configured_for = lambda settings, agent: True
    _agent_mod.llm.judge_gate_override = lambda settings, prof, job, result, reasons: {
        "verdict": "approve", "reason": "Finance-track duties match treasury background",
        "confidence": 0.9}
    _jv, _jn = _agent_mod._ai_soft_gate_judge({}, _nhc_prof, _jjob, {"score": 62},
                                              ["skills coverage 50% < 60%"])
    assert _jv == "approve" and "Finance-track" in _jn, (_jv, _jn)
    # Confident verdict is cached for the same profile + listing.
    _agent_mod.llm.judge_gate_override = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("cached judge expected"))
    assert _agent_mod._ai_soft_gate_judge({}, _nhc_prof, _jjob, {"score": 62},
                                          ["skills coverage 50% < 60%"])[0] == "approve"
    # Low confidence -> inconclusive, and NOT cached (retries next run).
    db.execute("DELETE FROM hunt_state WHERE k=?", (_jkey,))
    _agent_mod.llm.judge_gate_override = lambda settings, prof, job, result, reasons: {
        "verdict": "approve", "reason": "maybe", "confidence": 0.2}
    assert _agent_mod._ai_soft_gate_judge({}, _nhc_prof, _jjob, {"score": 62},
                                          ["skills coverage 50% < 60%"])[0] is None
    assert not db.row("SELECT v FROM hunt_state WHERE k=?", (_jkey,))
    # Hard reasons never reach the judge.
    _agent_mod.llm.judge_gate_override = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("judge must not be called"))
    assert _agent_mod._ai_soft_gate_judge({}, _nhc_prof, _jjob, {"score": 62},
                                          ["senior/management scope (leads a team)"])[0] is None
finally:
    _agent_mod.llm.configured_for, _agent_mod.llm.judge_gate_override = _saved_cfg2, _saved_judge
# Root-match trap: "techn" (from Accounting Technician) substring-matches
# "Field Technician", and <3 detected skills skips coverage — the gate must
# still flag the title (soft) so the AI judge decides, never auto-pass.
_fiber_prof = {**_nhc_prof, "target_titles": "Accountant, Finance Officer, Accounting Technician"}
_fiber_job = {"title": "Field Technician- Fiber Network", "company": "Techminds Technologies",
              "description": "Install and maintain fiber services, resolve tickets, communication and safety documentation.",
              "requirements": "", "location": "Nairobi Region Kenya Department", "arrangement": "",
              "salary": "", "apply_email": "hr@techminds.co.ke", "source": "CareerPoint Kenya",
              "published_at": "", "url": "https://probe.example/fiber-tech"}
assert _disc.hunt_title_match(_fiber_prof, _fiber_job) is True  # loose root hits
_fiber_met, _fiber_reasons = _agent_mod._cloud_requirements_met(
    _fiber_job, score_job(_fiber_prof, _fiber_job), _fiber_prof)
assert not _fiber_met and "title does not match your target roles" in _fiber_reasons, _fiber_reasons
assert _agent_mod._soft_gate_reasons(_fiber_reasons) == _fiber_reasons  # judge-eligible
# Pre-send AI scan is mandatory when configured: approve -> send allowed,
# exclude/inconclusive -> blocked; no AI configured -> deterministic path.
_saved_cfg3, _saved_judge3 = _agent_mod.llm.configured_for, _agent_mod.llm.judge_gate_override
try:
    _pj = lambda n: {**_jjob, "url": f"https://probe.example/presend-{n}",
                     "company": f"PreSendCo{n}"}
    for _n in (1, 2, 3):
        db.execute("DELETE FROM hunt_state WHERE k=?",
                   (_agent_mod._AI_JUDGE_CACHE_PREFIX + db.dedupe_key(_pj(_n)),))
    _agent_mod.llm.configured_for = lambda settings, agent: False
    _agent_mod.llm.judge_gate_override = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("must not be called"))
    assert _agent_mod._ai_presend_ok({}, _nhc_prof, _pj(1), {"score": 80}) == (True, "")
    _agent_mod.llm.configured_for = lambda settings, agent: True
    _agent_mod.llm.judge_gate_override = lambda *a, **k: {"verdict": "approve", "reason": "duties match", "confidence": 0.9}
    assert _agent_mod._ai_presend_ok({}, _nhc_prof, _pj(1), {"score": 80})[0] is True
    _agent_mod.llm.judge_gate_override = lambda *a, **k: {"verdict": "exclude", "reason": "fiber duties, not finance", "confidence": 0.9}
    _ok3, _note3 = _agent_mod._ai_presend_ok({}, _nhc_prof, _pj(2), {"score": 80})
    assert _ok3 is False and "fiber" in _note3, (_ok3, _note3)
    _agent_mod.llm.judge_gate_override = lambda *a, **k: None
    assert _agent_mod._ai_presend_ok({}, _nhc_prof, _pj(3), {"score": 80})[0] is False
finally:
    _agent_mod.llm.configured_for, _agent_mod.llm.judge_gate_override = _saved_cfg3, _saved_judge3

# Finance-track judge policy (Vellmont Investment Analyst, 2026-12-27): the
# judge receives a deterministic finance_track_role flag + years allowance;
# sector-specific finance experience within the allowance must not exclude,
# while non-finance titles / non-finance profiles never get the flag. Cache
# and recheck policy versions were bumped so pre-change cached excludes and
# recheck fingerprints are not reused.
from jobpilot.matching import finance_track_job as _ftj, _deterministic_years as _dety
assert _agent_mod._AI_JUDGE_CACHE_PREFIX.startswith("ai-gate-judge:v2")
assert _agent_mod._RECHECK_POLICY.startswith("eligibility-recheck-v5")
assert _ftj(_fin_prof, {"title": "Investment Analyst"}) is True
assert _ftj(_fin_prof, {"title": "Data Analyst"}) is False
assert _ftj(_fin_prof, {"title": "HVAC Technician"}) is False
assert _ftj(_nonfin_prof, {"title": "Investment Analyst"}) is False
assert _ftj(_fin_prof, {"title": "Senior Financial & Investment Analyst (PhD Level)"}) is True  # credential still judges separately
_det_v = _dety(_fin_prof, {"title": "Investment Analyst",
                           "description": "Requires 2+ years real estate investment analysis and property valuation experience."})
assert _det_v["required"] == 2 and _det_v["within_allowance"] is True, _det_v
_cap_j = {}
_saved_jcfg, _saved_jchat = llm.configured_for, llm.chat_auto
try:
    llm.configured_for = lambda settings, agent: True
    def _cap_chat(settings, agent, system, payload, **k):
        _cap_j["system"] = system; _cap_j["payload"] = payload
        return ('{"verdict":"approve","reason":"finance track","confidence":0.8}', {})
    llm.chat_auto = _cap_chat
    _jout = llm.judge_gate_override({}, _fin_prof,
                                    {"title": "Investment Analyst", "company": "Vellmont Advisory Ltd",
                                     "description": "Requires 2+ years real estate investment analysis and property valuation experience.",
                                     "location": "Nairobi"}, {"score": 81}, ())
    assert _jout and _jout["verdict"] == "approve", _jout
    _pay_j = json.loads(_cap_j["payload"])
    assert _pay_j["finance_track_role"] is True and _pay_j["deterministic_years"]["within_allowance"] is True, _pay_j
    assert "Finance-track roles" in _cap_j["system"]
    llm.judge_gate_override({}, _fin_prof,
                            {"title": "Data Analyst", "company": "DataCo",
                             "description": "Dashboards and SQL.", "location": "Nairobi"}, {"score": 70}, ())
    assert json.loads(_cap_j["payload"])["finance_track_role"] is False
finally:
    llm.configured_for, llm.chat_auto = _saved_jcfg, _saved_jchat
# Cache bump: a verdict cached under the OLD key must be ignored (judge re-asked).
_cache_job = {"id": "v3cachejob", "url": "https://probe.example/v3-cache-probe",
              "title": "Investment Analyst", "company": "CacheProbeCo",
              "description": _inv_desc_rc, "requirements": "", "location": "Nairobi, Kenya",
              "apply_email": "hr@cacheprobe.co.ke", "source": "ProbeCache", "published_at": ""}
_old_jkey = "ai-gate-judge:" + db.dedupe_key(_cache_job)
_disc._hunt_state_set(_old_jkey, {"fingerprint": _agent_mod._profile_fingerprint(_fin_prof),
                                      "checked_at": db.now_iso(),
                                      "decision": {"verdict": "exclude", "reason": "old cached exclude", "confidence": 0.9}})
_saved_judge4 = _agent_mod.llm.judge_gate_override
try:
    _agent_mod.llm.judge_gate_override = lambda *a, **k: {"verdict": "approve", "reason": "fresh finance-track approve", "confidence": 0.9}
    _cv, _cn = _agent_mod._ai_scan_verdict({}, _fin_prof, _cache_job, {})
    assert _cv == "approve", (_cv, _cn)  # old-key cached exclude not reused
finally:
    _agent_mod.llm.judge_gate_override = _saved_judge4
    db.execute("DELETE FROM hunt_state WHERE k=?", (_old_jkey,))
    db.execute("DELETE FROM hunt_state WHERE k=?", (_agent_mod._AI_JUDGE_CACHE_PREFIX + db.dedupe_key(_cache_job),))

# Outcome traction + employer-style learning: interview replies record the
# employer and finance title words; hunt relevance boosts similar titles and
# learned employer styles (generic-title / email-in-detail employers);
# vague titles from generic-style employers get full retitle evidence while
# exact titles never retitle; the judge payload carries interview traction
# and its cache fingerprint follows traction changes.
_disc._hunt_state_set("reply_employers", [])
_disc._hunt_state_set("reply_title_words", {})
_disc._hunt_state_set("employer_styles", {})
_tj_base = _disc.hunt_relevance(_fin_prof, {"title": "Investment Analyst", "company": "OtherCo", "description": "", "category": ""})
_agent_mod._note_traction("TractionCo Ltd", "Investment Analyst")
assert int((_disc._hunt_state_get("reply_title_words", {}) or {}).get("investment") or 0) == 1
_tj_after = _disc.hunt_relevance(_fin_prof, {"title": "Investment Analyst", "company": "OtherCo", "description": "", "category": ""})
assert _tj_after - _tj_base >= 2, (_tj_base, _tj_after)
_sj = {"title": "Ongoing Recruitment", "company": "StyleLearnCo Ltd",
       "description": "Method of Application Finance Accountant Job Type Full-time. Excel required.",
       "apply_email": ""}
_sigs = _agent_mod._listing_style_signals(_sj)
assert "generic_title" in _sigs and "method_segment" in _sigs, _sigs
_agent_mod._record_employer_style(_sj, _sigs, count_listing=True)
assert _agent_mod._company_generic_style("StyleLearnCo Ltd") is True
_gj = {"title": "Ongoing Recruitment", "company": "StyleLearnCo Ltd", "description": "", "category": ""}
_oj = {"title": "Ongoing Recruitment", "company": "OtherCo", "description": "", "category": ""}
assert _disc.hunt_relevance(_fin_prof, _gj) - _disc.hunt_relevance(_fin_prof, _oj) >= 3
_rng_desc = "Open Jobs: Treasury Accountant Job Type: Full-time. Qualification: Bachelor degree. Experience: 2 years. Location: Nairobi. Apply by email with your CV today please."
assert _agent_mod._retitle_generic_job({"title": "Join Our Team", "company": "NoStyleCo", "description": _rng_desc}, _fin_prof).get("title") == "Join Our Team"
assert _agent_mod._retitle_generic_job({"title": "Join Our Team", "company": "StyleLearnCo Ltd", "description": _rng_desc}, _fin_prof).get("title") == "Treasury Accountant"
assert _agent_mod._retitle_generic_job({"title": "Accountant", "company": "StyleLearnCo Ltd", "description": _rng_desc}, _fin_prof).get("title") == "Accountant"
_cap_t = {}
_saved_tcfg, _saved_tchat = llm.configured_for, llm.chat_auto
try:
    llm.configured_for = lambda s, a: True
    def _cap_tchat(settings, agent, system, payload, **k):
        _cap_t["payload"] = payload
        return ('{"verdict":"approve","reason":"traction finance","confidence":0.8}', {})
    llm.chat_auto = _cap_tchat
    llm.judge_gate_override({}, _fin_prof,
                            {"title": "Investment Analyst", "company": "StyleLearnCo Ltd",
                             "description": _inv_desc_rc, "location": "Nairobi"}, {"score": 81}, ())
    _facts_t = json.loads(_cap_t["payload"])["confirmed_profile_facts"]
    assert "TractionCo Ltd" in _facts_t.get("interview_traction", "") and "investment" in _facts_t.get("interview_traction", ""), _facts_t
finally:
    llm.configured_for, llm.chat_auto = _saved_tcfg, _saved_tchat
_tfp_job = {"id": "tractioncache", "url": "https://probe.example/traction-cache", "title": "Investment Analyst",
            "company": "TractionCacheCo", "description": _inv_desc_rc, "requirements": "",
            "location": "Nairobi, Kenya", "apply_email": "hr@tractioncache.co.ke", "source": "ProbeTraction", "published_at": ""}
_tkey = _agent_mod._AI_JUDGE_CACHE_PREFIX + db.dedupe_key(_tfp_job)
_disc._hunt_state_set(_tkey, {"fingerprint": _agent_mod._profile_fingerprint(_fin_prof),
                              "checked_at": db.now_iso(),
                              "decision": {"verdict": "exclude", "reason": "stale pre-traction exclude", "confidence": 0.9}})
_saved_judge5 = _agent_mod.llm.judge_gate_override
try:
    _agent_mod.llm.judge_gate_override = lambda *a, **k: {"verdict": "approve", "reason": "traction approve", "confidence": 0.9}
    _tv, _tn = _agent_mod._ai_scan_verdict({}, _fin_prof, _tfp_job, {})
    assert _tv == "approve", (_tv, _tn)
finally:
    _agent_mod.llm.judge_gate_override = _saved_judge5
    db.execute("DELETE FROM hunt_state WHERE k=?", (_tkey,))
_disc._hunt_state_set("reply_employers", [])
_disc._hunt_state_set("reply_title_words", {})
_disc._hunt_state_set("employer_styles", {})

# Generic-first enrichment guarantee: generic-titled listings (which score
# low on relevance and would otherwise starve behind the detail budget,
# dying unevidenced at no_email) are moved to the front of the enrichment
# queue, capped, with all other order preserved; exact titles unaffected.
_batch_gf = [{"title": t} for t in (["Accountant"] * 30 + ["Vacancies"] * 3 + ["Open Roles", "Engineer"])]
_need_gf = list(range(len(_batch_gf)))[::-1]
_front_gf = _agent_mod._generic_enrichment_front(_need_gf, _batch_gf)
assert _front_gf[:4] == [33, 32, 31, 30], _front_gf[:4]
assert _front_gf[4:] == [i for i in _need_gf if i not in (30, 31, 32, 33)], _front_gf
assert _agent_mod._generic_enrichment_front(_need_gf, _batch_gf, cap=2)[:2] == [33, 32]
assert _agent_mod._generic_enrichment_front([2, 0, 1], [{"title": "Engineer"}, {"title": "Accountant"}, {"title": "Clerk"}]) == [2, 0, 1]

# Global detail-fetch priority gate: with the single permit held, an
# ordinary waiter queued first must still yield to a generic-title
# waiter arriving later — per-source queue order alone cannot stop
# cross-source starvation at the shared fetch cap. Aged waiters promote
# so ordinary fetches cannot starve forever either.
import threading as _th
_gate = _agent_mod._DetailGate(permits=1)
_gate.acquire(1)  # holder takes the only permit
_order = []
def _gate_waiter(_name, _prio):
    _gate.acquire(_prio)
    _order.append(_name)
    _gate.release()
_tw1 = _th.Thread(target=_gate_waiter, args=("ordinary", 1), daemon=True); _tw1.start()
_th.Event().wait(0.3)  # ordinary waiter is queued first
_tw2 = _th.Thread(target=_gate_waiter, args=("generic", 0), daemon=True); _tw2.start()
_th.Event().wait(0.3)  # generic waiter queues behind it
_gate.release()  # free the permit: generic must be admitted first
_tw1.join(timeout=10); _tw2.join(timeout=10)
assert _order == ["generic", "ordinary"], _order
_gate2_old = _gate._waiters  # (white-box: aging promotion uses enqueue stamps)
assert _agent_mod._DetailGate._AGE_PROMOTE_S == 45.0

# Detail-text preference: longer detail wins; a substantial clean detail
# text replaces even a LONGER excerpt for generic titles (the excerpt
# evidences no role); ordinary titles keep the longer excerpt unless it
# is page-chrome polluted.
_pref_old = "x" * 500
_pref_new = ("Method of Application Treasury Accountant Job Type Full-time. " * 4)
assert len(_pref_new) < len(_pref_old)
assert _agent_mod._prefer_detail_text(_pref_old, _pref_new, "Vacancies") == _pref_new
assert _agent_mod._prefer_detail_text(_pref_old, _pref_new, "Accountant") == _pref_old
assert _agent_mod._prefer_detail_text(_pref_old, "y" * 900, "Accountant") == "y" * 900
assert _agent_mod._prefer_detail_text("MyJobMag x employers " + "z" * 400, "q" * 250, "Accountant") == "q" * 250
assert _agent_mod._prefer_detail_text(_pref_old, "", "Vacancies") == _pref_old

# Detail cache round-trips the fetched TEXT (v4): an unsaved listing's
# cache hit returns the description for retitling instead of "" — and a
# cache hit is fetch evidence (fetched=False, text present), which the
# cloud producer now credits toward persist+cooldown via _apply_enriched.
_cache_url = "https://probe.example/generic-cache-page"
_cache_desc = "Method of Application Accounts Assistant Job Type Full-time. Apply with your CV by email."
_agent_mod._detail_cache_put(_cache_url, "jobs@cacheco.co.ke", "2027-01-31", "", "", _cache_desc)
_cre = _agent_mod._detail_enrich({"id": "", "url": _cache_url, "title": "Vacancies",
                                  "company": "CacheCo", "source": "ProbeCache",
                                  "description": "", "apply_email": "", "apply_url": ""})
assert _cre[3] == _cache_desc and _cre[4] is False and _cre[0] == "jobs@cacheco.co.ke", _cre
assert _agent_mod._detail_cache_get(_cache_url).get("description") == _cache_desc
# Retitle from the cache-hit text alone (no listing excerpt at all).
assert _agent_mod._retitle_generic_job(
    {"title": "Open Roles", "company": "CacheCo", "description": ""}, _fin_prof, _cache_desc).get("title") == "Accounts Assistant"

# --- v1.1.54 upgrade migration: a v1.1.53-shape database (UNIQUE(job_id) on
# matches/applications, no matches.profile_id) rebuilds in place to
# UNIQUE(job_id, profile_id) with every row preserved and legacy unstamped
# rows stamped 'main' — the second workspace can then hold its own
# application/score for the same listing.
import sqlite3 as _mig_sq
_mig_path = tmp / "old-shape.db"
_mig = _mig_sq.connect(str(_mig_path))
_mig.executescript("""
CREATE TABLE jobs(id TEXT PRIMARY KEY, title TEXT, company TEXT, url TEXT, dedupe_key TEXT UNIQUE, profile_id TEXT DEFAULT '');
CREATE TABLE matches(id TEXT PRIMARY KEY, job_id TEXT UNIQUE, score INTEGER, band TEXT,
  explanation TEXT DEFAULT '[]', missing TEXT DEFAULT '[]', recommendation TEXT,
  model_version TEXT DEFAULT 'local-rules-1', created_at TEXT, scope TEXT DEFAULT 'unknown');
CREATE TABLE applications(id TEXT PRIMARY KEY, job_id TEXT UNIQUE, status TEXT, method TEXT,
  recipient TEXT DEFAULT '', subject TEXT DEFAULT '', body TEXT DEFAULT '', cover_letter TEXT DEFAULT '',
  attachments TEXT DEFAULT '[]', provider_ref TEXT DEFAULT '', artifact_path TEXT DEFAULT '',
  prepared_at TEXT DEFAULT '', submitted_at TEXT DEFAULT '', followup_notified TEXT DEFAULT '',
  origin TEXT DEFAULT '', created_at TEXT, updated_at TEXT, profile_id TEXT DEFAULT '');
INSERT INTO jobs(id,title,company,url,dedupe_key,profile_id) VALUES('mig-job-1','Accountant','MigCo','https://example.com/mig-1','https://example.com/mig-1','');
INSERT INTO matches(id,job_id,score,band,recommendation,created_at) VALUES('mig-match-1','mig-job-1',80,'Good','eligible','2026-01-01T00:00:00Z');
INSERT INTO applications(id,job_id,status,method,recipient,subject,body,created_at,updated_at,profile_id)
  VALUES('mig-app-1','mig-job-1','Prepared','email','jobs@mig.example','s','b','2026-01-01T00:00:00Z','2026-01-01T00:00:00Z','');
""")
_mig.commit(); _mig.close()
_mig_saved_conn, _mig_saved_path = db._conn, db.DB_PATH
try:
    db._conn = None; db.DB_PATH = _mig_path
    db.connect()  # init_schema: ALTERs + backfill + UNIQUE(job_id, profile_id) rebuild
    _mig_app = db.row("SELECT * FROM applications WHERE id='mig-app-1'")
    assert _mig_app and _mig_app["job_id"] == "mig-job-1" and _mig_app["profile_id"] == "main", _mig_app
    _mig_match = db.row("SELECT * FROM matches WHERE id='mig-match-1'")
    assert _mig_match and _mig_match["score"] == 80 and _mig_match["profile_id"] == "main", _mig_match
    assert (db.row("SELECT profile_id FROM jobs WHERE id='mig-job-1'") or {}).get("profile_id") == "main"
    # one application per (job, profile); a second workspace may add its own:
    db.execute("INSERT INTO applications(id,job_id,status,method,profile_id) VALUES('mig-app-2','mig-job-1','Prepared','email','other-profile')")
    db.execute("INSERT INTO matches(id,job_id,score,profile_id) VALUES('mig-match-2','mig-job-1',70,'other-profile')")
    _mig_dup_blocked = False
    try:
        db.execute("INSERT INTO applications(id,job_id,status,profile_id) VALUES('mig-app-3','mig-job-1','Prepared','other-profile')")
    except Exception:
        _mig_dup_blocked = True
    assert _mig_dup_blocked, "duplicate (job, profile) application must be blocked"
    db.init_schema(db.connect())  # rebuild is a no-op once migrated; rows survive
    assert db.row("SELECT id FROM applications WHERE id='mig-app-1'") and db.row("SELECT id FROM applications WHERE id='mig-app-2'")
    _mig2 = _mig_sq.connect(str(_mig_path))
    _mig_uq = [[_x[2] for _x in _mig2.execute(f"PRAGMA index_info({_r[1]})")] for _r in _mig2.execute("PRAGMA index_list(applications)") if _r[2]]
    assert ["job_id", "profile_id"] in _mig_uq, _mig_uq
    _mig_uq_jobs = [[_x[2] for _x in _mig2.execute(f"PRAGMA index_info({_r[1]})")] for _r in _mig2.execute("PRAGMA index_list(jobs)") if _r[2]]
    assert ["dedupe_key", "profile_id"] in _mig_uq_jobs, _mig_uq_jobs  # per-account job buckets
    _mig2.close()
finally:
    try: db._conn.close()
    except Exception: pass
    db._conn = _mig_saved_conn; db.DB_PATH = _mig_saved_path

print("ALL CORE TESTS PASSED")
