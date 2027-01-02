"""Local SQLite store for JobPilot AI (standalone, single-user)."""
import hashlib, json, os, re, secrets, sqlite3, sys, threading, uuid
from datetime import datetime, timedelta, timezone

from . import credstore
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# Frozen (PyInstaller .exe): data lives in a `data` folder NEXT TO THE EXE,
# so the downloaded app is portable and its SQLite DB travels with it.
# Dev mode (python main.py): data lives in <project>/data.
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent
# JOBPILOT_DATA_DIR overrides the location (Docker volumes / PaaS disks can
# mount data anywhere, e.g. /data); default keeps <root>/data next to the app.
DATA_DIR = Path(os.environ["JOBPILOT_DATA_DIR"]).expanduser() if os.environ.get("JOBPILOT_DATA_DIR") else ROOT / "data"
DB_PATH = DATA_DIR / "jobpilot.db"
VAULT_DIR = DATA_DIR / "vault"
GENERATED_DIR = DATA_DIR / "generated"

_lock = threading.RLock()
_conn = None

def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def new_id():
    return uuid.uuid4().hex

def resolve_document_path(doc):
    """Locate a vault document's bytes on THIS machine.

    documents.storage_path is the absolute path from the PC that uploaded the
    file (e.g. C:\\Users\\...\\vault\\<id>_<name>.pdf). A cloud run restores
    the same vault/ folder into a different data dir, so that path no longer
    exists there — resolve by document id/filename inside the current
    VAULT_DIR instead of silently dropping CV attachments."""
    if not doc: return None
    sp = (doc.get("storage_path") or "").strip()
    did = (doc.get("id") or "").strip()
    fn = (doc.get("filename") or "").strip()
    cands = []
    if sp: cands.append(Path(sp))
    if did: cands.extend(Path(VAULT_DIR).glob(f"{did}_*"))
    if fn:
        cands.append(Path(VAULT_DIR) / fn)
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", fn)[:80]
        if safe: cands.append(Path(VAULT_DIR) / safe)
    if did:
        # last resort: a vault file whose name contains the document id
        try:
            cands.extend(p for p in Path(VAULT_DIR).iterdir() if did in p.name)
        except OSError:
            pass
    for p in cands:
        try:
            if p.is_file(): return p
        except OSError:
            continue
    return None

def connect():
    global _conn
    with _lock:
        if _conn is None:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            VAULT_DIR.mkdir(parents=True, exist_ok=True)
            GENERATED_DIR.mkdir(parents=True, exist_ok=True)
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA foreign_keys=ON")
            init_schema(_conn)
        return _conn

def init_schema(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS profile(id INTEGER PRIMARY KEY CHECK(id=1),
      full_name TEXT DEFAULT '', email TEXT DEFAULT '', phone TEXT DEFAULT '',
      portfolio_url TEXT DEFAULT '',
      location TEXT DEFAULT '', summary TEXT DEFAULT '', skills TEXT DEFAULT '',
      education TEXT DEFAULT '', experience TEXT DEFAULT '', certifications TEXT DEFAULT '',
      availability TEXT DEFAULT '', target_titles TEXT DEFAULT '', industries TEXT DEFAULT '',
      locations_pref TEXT DEFAULT '', remote_pref TEXT DEFAULT 'Remote or hybrid',
      min_salary TEXT DEFAULT '', currency TEXT DEFAULT 'USD', exclusions TEXT DEFAULT '',
      home_country TEXT DEFAULT '', apply_scope TEXT DEFAULT 'all',
      restrict_city TEXT DEFAULT '', restrict_country TEXT DEFAULT '',
      max_years_exp TEXT DEFAULT '',
      automation_mode TEXT DEFAULT 'hybrid', match_threshold INTEGER DEFAULT 55,
      updated_at TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS person_profiles(id TEXT PRIMARY KEY, label TEXT DEFAULT '',
      data TEXT DEFAULT '{}', settings TEXT DEFAULT '', password_hash TEXT DEFAULT '',
      password_salt TEXT DEFAULT '', created_at TEXT DEFAULT '', updated_at TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, filename TEXT, category TEXT,
      mime TEXT, size INTEGER, storage_path TEXT, extracted_text TEXT DEFAULT '',
      extraction_status TEXT DEFAULT '', verified INTEGER DEFAULT 0,
      issuer TEXT DEFAULT '', issue_date TEXT DEFAULT '', expiry_date TEXT DEFAULT '',
      created_at TEXT);
    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, title TEXT, company TEXT,
      description TEXT DEFAULT '', requirements TEXT DEFAULT '', location TEXT DEFAULT '',
      arrangement TEXT DEFAULT '', salary TEXT DEFAULT '', url TEXT, apply_email TEXT DEFAULT '',
      apply_url TEXT DEFAULT '',
      source TEXT DEFAULT '', published_at TEXT DEFAULT '', closing_at TEXT DEFAULT '',
      discovered_at TEXT, last_verified TEXT DEFAULT '', status TEXT DEFAULT 'discovered',
      dedupe_key TEXT DEFAULT '', fingerprint TEXT DEFAULT '', enriched_at TEXT DEFAULT '',
      pipeline_state TEXT DEFAULT 'active', state_reason TEXT DEFAULT '', state_at TEXT DEFAULT '',
      next_check_at TEXT DEFAULT '', last_seen_at TEXT DEFAULT '', profile_id TEXT DEFAULT '',
      UNIQUE(dedupe_key, profile_id));
    CREATE TABLE IF NOT EXISTS matches(id TEXT PRIMARY KEY, job_id TEXT, score INTEGER,
      band TEXT, explanation TEXT DEFAULT '[]', missing TEXT DEFAULT '[]',
      recommendation TEXT, model_version TEXT DEFAULT 'local-rules-1', created_at TEXT,
      scope TEXT DEFAULT 'unknown', profile_id TEXT DEFAULT '',
      UNIQUE(job_id, profile_id));
    CREATE TABLE IF NOT EXISTS applications(id TEXT PRIMARY KEY, job_id TEXT,
      status TEXT, method TEXT, recipient TEXT DEFAULT '', subject TEXT DEFAULT '',
      body TEXT DEFAULT '', cover_letter TEXT DEFAULT '', attachments TEXT DEFAULT '[]',
      provider_ref TEXT DEFAULT '', artifact_path TEXT DEFAULT '',
      prepared_at TEXT DEFAULT '', submitted_at TEXT DEFAULT '', followup_notified TEXT DEFAULT '',
      origin TEXT DEFAULT '', created_at TEXT, updated_at TEXT, profile_id TEXT DEFAULT '',
      UNIQUE(job_id, profile_id));
    CREATE TABLE IF NOT EXISTS app_events(id TEXT PRIMARY KEY, application_id TEXT,
      event TEXT, detail TEXT DEFAULT '', created_at TEXT);
    CREATE TABLE IF NOT EXISTS handoffs(id TEXT PRIMARY KEY, job_id TEXT, application_id TEXT,
      url TEXT, reason TEXT, remaining TEXT DEFAULT '', status TEXT DEFAULT 'pending',
      deadline TEXT DEFAULT '', created_at TEXT);
    CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY, application_id TEXT DEFAULT '',
      external_id TEXT UNIQUE, sender TEXT DEFAULT '', subject TEXT DEFAULT '',
      excerpt TEXT DEFAULT '', category TEXT DEFAULT 'Other', received_at TEXT DEFAULT '',
      deadline TEXT DEFAULT '', origin TEXT DEFAULT '', created_at TEXT, profile_id TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS activity(id TEXT PRIMARY KEY, kind TEXT, title TEXT,
      detail TEXT DEFAULT '', is_read INTEGER DEFAULT 0, created_at TEXT);
    CREATE TABLE IF NOT EXISTS agent_runs(id TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT DEFAULT '',
      status TEXT, detail TEXT DEFAULT '', jobs_found INTEGER DEFAULT 0, jobs_new INTEGER DEFAULT 0,
      mode TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS detail_cache(url TEXT PRIMARY KEY, apply_email TEXT DEFAULT '',
      closing_at TEXT DEFAULT '', quote TEXT DEFAULT '', fetched_at TEXT,
      apply_url TEXT DEFAULT '', v INTEGER DEFAULT 0, description TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS hunt_state(k TEXT PRIMARY KEY, v TEXT);
    """)
    c.execute("INSERT OR IGNORE INTO profile(id,updated_at) VALUES(1,?)", (now_iso(),))
    # migrations for DBs created before these columns existed
    for stmt in ("ALTER TABLE profile ADD COLUMN portfolio_url TEXT DEFAULT ''",
                 "ALTER TABLE profile ADD COLUMN languages TEXT DEFAULT ''",
                 "ALTER TABLE profile ADD COLUMN home_country TEXT DEFAULT ''",
                 "ALTER TABLE profile ADD COLUMN apply_scope TEXT DEFAULT 'all'",
                 "ALTER TABLE profile ADD COLUMN restrict_city TEXT DEFAULT ''",
                 "ALTER TABLE profile ADD COLUMN restrict_country TEXT DEFAULT ''",
                 "ALTER TABLE profile ADD COLUMN max_years_exp TEXT DEFAULT ''",
                 "ALTER TABLE matches ADD COLUMN scope TEXT DEFAULT 'unknown'",
                 "ALTER TABLE jobs ADD COLUMN fingerprint TEXT DEFAULT ''",
                 # Provenance: 'cloud' (scheduled/headless cloud run) vs 'local'
                 # (this PC's interactive runs) — the cloud report counts only
                 # cloud-tagged work, never local history synced into the bundle.
                 "ALTER TABLE applications ADD COLUMN origin TEXT DEFAULT ''",
                 "ALTER TABLE messages ADD COLUMN origin TEXT DEFAULT ''",
                 "ALTER TABLE agent_runs ADD COLUMN mode TEXT DEFAULT ''",
                 "ALTER TABLE jobs ADD COLUMN enriched_at TEXT DEFAULT ''",
                 "ALTER TABLE detail_cache ADD COLUMN v INTEGER DEFAULT 0",
                  # Fresh-run lifecycle: synced inside the encrypted DB so the
                  # cloud runner and desktop share the same seen/closed state.
                  "ALTER TABLE jobs ADD COLUMN pipeline_state TEXT DEFAULT 'active'",
                  "ALTER TABLE jobs ADD COLUMN state_reason TEXT DEFAULT ''",
                  "ALTER TABLE jobs ADD COLUMN state_at TEXT DEFAULT ''",
                  "ALTER TABLE jobs ADD COLUMN next_check_at TEXT DEFAULT ''",
                  "ALTER TABLE jobs ADD COLUMN last_seen_at TEXT DEFAULT ''",
                   # Actual application URL (detail-page Apply link), kept
                   # alongside the original listing URL in `url`.
                   "ALTER TABLE jobs ADD COLUMN apply_url TEXT DEFAULT ''",
                   "ALTER TABLE detail_cache ADD COLUMN apply_url TEXT DEFAULT ''",
                   "ALTER TABLE detail_cache ADD COLUMN description TEXT DEFAULT ''",
                   # Multi-profile (one account login, several person profiles):
                   # each vault document belongs to one person profile. Existing
                   # documents belong to the legacy 'main' profile.
                   # Per-profile history (v1.1.52): jobs/applications/activity
                   # belong to the person profile that created them; legacy
                   # rows (''/NULL) count as 'main' (see profile_scope).
                   "ALTER TABLE jobs ADD COLUMN profile_id TEXT DEFAULT ''",
                   "ALTER TABLE applications ADD COLUMN profile_id TEXT DEFAULT ''",
                   "ALTER TABLE activity ADD COLUMN profile_id TEXT DEFAULT ''",
                   "ALTER TABLE matches ADD COLUMN profile_id TEXT DEFAULT ''",
                   "ALTER TABLE agent_runs ADD COLUMN profile_id TEXT DEFAULT ''",
                   "ALTER TABLE messages ADD COLUMN profile_id TEXT DEFAULT ''",
                   "ALTER TABLE documents ADD COLUMN profile_ref TEXT DEFAULT 'main'",
                   "ALTER TABLE person_profiles ADD COLUMN settings TEXT DEFAULT ''",
                   # Standalone per-profile accounts (v1.1.38): each non-main
                   # profile can carry its OWN sign-in password (PBKDF2 like
                   # the account password); main keeps using account.json.
                   "ALTER TABLE person_profiles ADD COLUMN password_hash TEXT DEFAULT ''",
                   "ALTER TABLE person_profiles ADD COLUMN password_salt TEXT DEFAULT ''"):
        try: c.execute(stmt)
        except sqlite3.OperationalError: pass
    # Per-profile history backfill + one-row-per-(job, profile) rebuild:
    # legacy unstamped rows belong to main; matches inherit their job's owner.
    try:
        for _t in ("jobs", "applications", "activity", "agent_runs"):
            c.execute(f"UPDATE {_t} SET profile_id='main' WHERE profile_id='' OR profile_id IS NULL")
        c.execute("UPDATE matches SET profile_id=COALESCE((SELECT profile_id FROM jobs WHERE jobs.id=matches.job_id),'main') WHERE profile_id='' OR profile_id IS NULL")
        try:
            for _r in c.execute("SELECT id,title,company,url FROM jobs WHERE dedupe_key='' OR dedupe_key IS NULL"):
                _d = dict(_r)
                c.execute("UPDATE jobs SET dedupe_key=? WHERE id=?", (dedupe_key(_d), _d["id"]))
        except Exception:
            pass
        _rebuild_profile_unique(c)
    except Exception:
        pass
    _seed_person_profiles(c)
    _migrate_portfolio_url(c)
    _migrate_sources(c)
    _migrate_career_pages(c)
    _migrate_target_titles(c)
    _migrate_freshness_state(c)
    _migrate_secrets(c)
    c.commit()


def _rebuild_profile_unique(c):
    """Replace legacy UNIQUE(job_id) on applications/matches and
    UNIQUE(dedupe_key) on jobs with per-workspace uniqueness
    (UNIQUE(job_id, profile_id) / UNIQUE(dedupe_key, profile_id)) so each
    account has its OWN job pool (bucket), scores and applications for the
    same listing. No-op when already rebuilt."""
    def _unique_on(tbl, cols):
        for r in c.execute(f"PRAGMA index_list({tbl})"):
            if r[2] and [x[2] for x in c.execute(f"PRAGMA index_info({r[1]})")] == cols:
                return True
        return False
    for tbl, ucols in (("applications", ["job_id", "profile_id"]),
                       ("matches", ["job_id", "profile_id"]),
                       ("jobs", ["dedupe_key", "profile_id"])):
        if _unique_on(tbl, ucols):
            continue
        cols = [r[1] for r in c.execute(f"PRAGMA table_info({tbl})")]
        if ucols[0] not in cols:
            continue
        parts = []
        for _cid, name, typ, _nn, dflt, pk in c.execute(f"PRAGMA table_info({tbl})"):
            p = f"{name} {typ or 'TEXT'}"
            if pk:
                p += " PRIMARY KEY"
            else:
                if _nn:
                    p += " NOT NULL"
                if dflt is not None:
                    p += f" DEFAULT {dflt}"
            parts.append(p)
        if "profile_id" not in cols:
            parts.append("profile_id TEXT DEFAULT ''")
            cols = cols + ["profile_id"]
        collist = ", ".join(cols)
        c.execute(f"CREATE TABLE {tbl}_new({', '.join(parts)}, UNIQUE({', '.join(ucols)}))")
        c.execute(f"INSERT OR IGNORE INTO {tbl}_new({collist}) SELECT {collist} FROM {tbl}")
        c.execute(f"DROP TABLE {tbl}")
        c.execute(f"ALTER TABLE {tbl}_new RENAME TO {tbl}")


def _migrate_portfolio_url(c):
    """One-time backfill of profile.portfolio_url + per-profile isolation.

    The portfolio link is a fact of the MAIN profile (its owner's CV /
    signature) — it must never appear on another person profile. Sources,
    in order: the main person snapshot, the email signature, the newest
    main-profile CV's extracted text. Backfill is marker-guarded so a user
    clearing the field later sticks.

    Isolation (v1.1.60): profile id=1 holds whoever is ACTIVE, so the
    backfill writes it only when main is active. v1.1.59 wrote id=1
    unconditionally, and _sync_active_snapshot then persisted main's URL
    into a non-main active profile's own snapshot — a one-time repair pass
    clears that exact URL from every non-main snapshot (and from id=1
    while a non-main profile is active); re-entering it there is always
    possible from that profile's own My Profile screen."""
    try:
        def _norm(u):
            u = str(u or "").strip().rstrip(".,;")
            if u.lower().startswith("www."):
                u = "https://" + u
            return u.rstrip("/")
        def _setting(k):
            r_ = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
            return str(r_[0]).strip() if r_ and r_[0] else ""
        active_id = _setting("active_profile_id") or "main"
        url = ""
        try:
            r_ = c.execute("SELECT data FROM person_profiles WHERE id='main'").fetchone()
            if r_ and r_[0]:
                data = json.loads(r_[0])
                if isinstance(data, dict):
                    url = _norm(data.get("portfolio_url"))
        except Exception:
            pass
        pat = r"portfolio\s*[:\-]?\s*((?:https?://|www\.)[^\s|\"'<>]+)"
        if not url:
            try:
                sig = _setting("email_signature")
                m = re.search(pat, sig, re.I) if sig else None
                if m: url = _norm(m.group(1))
            except Exception:
                pass
        if not url:
            try:
                for r_ in c.execute("""SELECT extracted_text FROM documents
                                      WHERE category='CV / Resume'
                                        AND (profile_ref='main' OR profile_ref='' OR profile_ref IS NULL)
                                      ORDER BY created_at DESC LIMIT 5"""):
                    m = re.search(pat, r_[0] or "", re.I)
                    if m:
                        url = _norm(m.group(1)); break
            except Exception:
                pass
        # Isolation repair (once): drop main's exact URL from other profiles.
        if url and _setting("portfolio_url_isolation_fixed") != "1":
            try:
                for r_ in c.execute("SELECT id,data FROM person_profiles WHERE id<>'main'"):
                    try: data = json.loads(r_[1] or "{}")
                    except Exception: continue
                    if isinstance(data, dict) and _norm(data.get("portfolio_url")) == url:
                        data["portfolio_url"] = ""
                        c.execute("UPDATE person_profiles SET data=? WHERE id=?",
                                  (json.dumps(data), r_[0]))
            except Exception:
                pass
            if active_id != "main":
                try:
                    r_ = c.execute("SELECT portfolio_url FROM profile WHERE id=1").fetchone()
                    if r_ and _norm(r_[0]) == url:
                        c.execute("UPDATE profile SET portfolio_url='' WHERE id=1")
                except Exception:
                    pass
            c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('portfolio_url_isolation_fixed','1')")
        if _setting("portfolio_url_backfilled") == "1":
            return
        if url:
            # id=1 is the ACTIVE profile — main's URL lands there only when
            # main itself is active; the main snapshot always gets it.
            if active_id == "main":
                c.execute("UPDATE profile SET portfolio_url=? WHERE id=1 AND COALESCE(portfolio_url,'')=''",
                          (url,))
            try:
                r_ = c.execute("SELECT data FROM person_profiles WHERE id='main'").fetchone()
                if r_:
                    data = json.loads(r_[0] or "{}")
                    if isinstance(data, dict) and not str(data.get("portfolio_url") or "").strip():
                        data["portfolio_url"] = url
                        c.execute("UPDATE person_profiles SET data=? WHERE id='main'",
                                  (json.dumps(data),))
            except Exception:
                pass
        # Marker ONLY when a URL was actually found: stamping it on an empty
        # result permanently blocked the backfill for users whose CV/signature
        # gained a Portfolio line only later (the cloud bundle hit exactly
        # this). A deliberate manual clear still sticks — the marker is set
        # whenever a URL was once found/written.
        if url:
            c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('portfolio_url_backfilled','1')")
    except Exception:
        pass


def _seed_person_profiles(c):
    """Ensure the legacy singleton profile (profile id=1) exists as the 'main'
    person profile, and that every pre-existing vault document belongs to it.
    Multi-profile: one account login can hold several person profiles (own
    profile fields + CV/documents each); the ACTIVE one's fields are mirrored
    into profile id=1, which all existing agent code reads."""
    try:
        n = c.execute("SELECT COUNT(*) FROM person_profiles").fetchone()[0]
        if not n:
            r = c.execute("SELECT * FROM profile WHERE id=1").fetchone()
            data = {}
            label = "Main profile"
            ts = now_iso()
            if r:
                cols = [d[0] for d in c.execute("SELECT * FROM profile WHERE id=1 LIMIT 0").description or []]
                rd = dict(zip(cols, r))
                data = {f: (rd.get(f) or "") for f in
                        ["full_name","email","phone","portfolio_url","location","summary","skills","education",
                         "experience","certifications","languages","availability","target_titles",
                         "industries","locations_pref","remote_pref","min_salary","currency",
                         "exclusions","home_country","apply_scope","restrict_city","restrict_country",
                         "max_years_exp","automation_mode","match_threshold"]}
                label = (rd.get("full_name") or "").strip() or "Main profile"
                ts = rd.get("updated_at") or ts
            c.execute("INSERT OR IGNORE INTO person_profiles(id,label,data,created_at,updated_at) VALUES('main',?,?,?,?)",
                      (label, json.dumps(data), ts, ts))
        c.execute("UPDATE documents SET profile_ref='main' WHERE profile_ref IS NULL OR profile_ref=''")
    except Exception:
        pass


_OLD_DEFAULT_SOURCES = {"remotive", "remoteok", "arbeitnow", "myjobmag", "brightermonday", "jobwebkenya", "careers"}

# Approved finance/accounting title clusters only — the 3-year experience
# ceiling and the senior-role exclusion stay exactly as configured.
TARGET_TITLE_CLUSTERS = [
    "Accountant", "Assistant Accountant", "Accounts Assistant", "Junior Accountant",
    "Treasury Accountant", "Accounts Payable", "Payments Officer", "Cashier",
    "Finance Officer", "Credit Officer", "Credit Control", "Loans Officer",
    "Reconciliation Officer",
]


def _migrate_target_titles(c):
    """Add the approved finance-title clusters without removing custom titles."""
    try:
        marker = c.execute("SELECT v FROM settings WHERE k='target_titles_version'").fetchone()
        if marker and str(marker[0]).strip() == "1":
            return
        r = c.execute("SELECT target_titles FROM profile WHERE id=1").fetchone()
        raw = (r[0] if r and r[0] else "").strip()
        if not raw:
            # Truly fresh install: do NOT presume finance titles — the setup
            # wizard requires the user's own targets (mandatory step), and
            # pre-seeded accountant titles made first scans hunt the wrong
            # profession before the wizard was even completed.
            c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('target_titles_version','1')")
            return
        parts = [p.strip() for p in re.split(r"[,;\n]", raw) if p.strip()]
        known = {p.casefold() for p in parts}
        for title in TARGET_TITLE_CLUSTERS:
            if title.casefold() not in known:
                parts.append(title)
                known.add(title.casefold())
        c.execute("UPDATE profile SET target_titles=?,updated_at=? WHERE id=1",
                  (", ".join(parts), now_iso()))
        c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('target_titles_version','1')")
    except Exception:
        pass


def _migrate_freshness_state(c):
    """One-time closure of the historical backlog so already-submitted and
    clearly expired/no-email listings stop being rescored every 30 minutes."""
    try:
        marker = c.execute("SELECT v FROM settings WHERE k='freshness_state_version'").fetchone()
        if marker and int(str(marker[0]).strip() or 0) >= 3:
            return
        now = now_iso()
        today = datetime.now(timezone.utc).date().isoformat()
        no_email_until = (datetime.now(timezone.utc) + timedelta(hours=72)).isoformat()
        seen_until = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat()
        # Sent applications (including corrected resends) are final. Manual
        # handoffs are NOT applied yet and deliberately stay actionable.
        c.execute("""UPDATE jobs SET pipeline_state='applied', state_reason='already submitted',
                     state_at=?, next_check_at='' WHERE id IN (
                       SELECT job_id FROM applications WHERE status='Submitted'
                         OR COALESCE(submitted_at,'')<>''
                         OR EXISTS (SELECT 1 FROM app_events e WHERE e.application_id=applications.id
                                    AND e.event IN ('Submitted by email','Corrected resend sent')))""", (now,))
        c.execute("""UPDATE jobs SET pipeline_state='expired', state_reason='application deadline passed',
                     state_at=?, next_check_at='' WHERE COALESCE(pipeline_state,'active') NOT IN ('applied')
                     AND (COALESCE(status,'')='expired'
                          OR (COALESCE(closing_at,'')<>'' AND closing_at<?))""", (now, today))
        c.execute("""UPDATE jobs SET pipeline_state='no_email',
                     state_reason='no employer-listed email found', state_at=?, next_check_at=?
                     WHERE COALESCE(pipeline_state,'active')='active' AND COALESCE(enriched_at,'')<>''
                     AND COALESCE(apply_email,'')=''""", (now, no_email_until))
        c.execute("""UPDATE jobs SET pipeline_state='seen', state_reason='migrated from an earlier scan',
                     state_at=?, next_check_at=? WHERE COALESCE(pipeline_state,'active')='active'""",
                  (now, seen_until))
        c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('freshness_state_version','3')")
    except Exception:
        pass


# Employer-direct watchlist seeded for fresh installs (banks, telco, brewer,
# public sector). Users can replace/extend it in Settings — the migration
# runs once (career_pages_version marker) and never overwrites user edits.
DEFAULT_CAREER_PAGES = [
    "https://www.safaricom.co.ke/careers",
    "https://www.kcbgroup.com/careers",
    "https://equitygroupholdings.com/careers",
    "https://www.ncbagroup.com/careers",
    "https://www.absakenya.co.ke/careers",
    "https://www.stanbicbank.co.ke/careers",
    "https://www.co-opbank.co.ke/careers",
    "https://www.eabl.com/careers",
    "https://www.publicservice.go.ke/careers",
    "https://www.kra.go.ke/careers",
    # Probe-verified (parseable job links) 2026-12-27: agencies + banks +
    # lenders/fintech + insurers.
    "https://www.peoplelink.co.ke/jobs",
    "https://www.sbmbank.co.ke/careers",
    "https://www.tala.co.ke/careers",
    "https://branch.co/careers",
    "https://www.britam.com/careers",
    "https://www.madison.co.ke/careers",
    "https://www.kenindia.com/careers",
    "https://www.workforceafrica.com/career",
    "https://britesmanagement.com/jobs",
    "https://www.boakenya.com/careers",
    "https://www.mogo.co.ke/careers",
    # Government / public institutions.
    "https://www.psckjobs.go.ke/",
    "https://neaims.go.ke/",
    "https://www.centralbank.go.ke/careers",
    "https://www.treasury.go.ke/careers",
    # Remaining banks.
    "https://www.dtbafrica.com/careers",
    "https://www.imbank.com/careers",
    "https://familybank.co.ke/careers",
    "https://www.nationalbank.co.ke/careers",
    # Microfinance / lending.
    "https://www.kwft.co.ke/careers",
    "https://www.faulu.co.ke/careers",
    "https://www.4gcapital.com/careers",
    "https://musoni.co.ke/careers",
    "https://www.mkopa.com/careers",
    "https://www.watucredit.com/careers",
    # Fintech / payments.
    "https://www.pesapal.com/careers",
    "https://cellulant.io/careers",
    "https://www.flutterwave.com/careers",
    "https://www.onafriq.com/careers",
    # Insurance / pensions.
    "https://www.jubileeinsurance.com/careers",
    "https://www.cic.co.ke/careers",
    "https://icealion.com/careers",
    "https://www.apainsurance.org/careers",
    # Recruitment agencies (conventional /careers paths; unreachable from
    # the probing network — the careers fetcher health-tracks failures and
    # rotates pages, and GitHub runners may reach them).
    "https://www.summitrecruitment.com/careers",
    "https://www.recoursfour.com/careers",
    "https://flexi-personnel.com/careers",
    "https://careerdirections.co.ke/careers",
    "https://stratostaff.com/careers",
    "https://reedsafrica.co.ke/careers",
    # Probe-verified 2026-12-27 (HTTP 200): state corporations, county,
    # universities, retail and manufacturing/logistics employers.
    "https://www.kpa.co.ke/careers",
    "https://www.ntsa.go.ke/careers",
    "https://www.iebc.or.ke/careers",
    "https://www.kephis.go.ke/careers",
    "https://www.nssf.or.ke/careers",
    "https://www.sha.go.ke/vacancies",
    "https://krc.co.ke/careers",
    "https://nairobi.go.ke/vacancies",
    "https://www.ku.ac.ke/careers",
    "https://www.strathmore.edu/vacancies",
    "https://www.daystar.ac.ke/vacancies",
    "https://www.carrefourkenya.com/careers",
    "https://www.bidcoafrica.com/careers",
    "https://www.sameerafrica.com/careers",
    "https://siginon.com/careers",
    # Hosts live but bot-walled (403) from the probing network — kept and
    # health-tracked; other networks (cloud runners) may reach them.
    "https://www.kplc.co.ke/careers",
    "https://www.kaa.go.ke/careers",
    "https://www.quickmart.co.ke/careers",
]


def _migrate_career_pages(c):
    try:
        marker = c.execute("SELECT v FROM settings WHERE k='career_pages_version'").fetchone()
        try:
            version = int(str(marker[0]).strip() or 0) if marker else 0
        except Exception:
            version = 0
        if version >= 3:
            return
        r = c.execute("SELECT v FROM settings WHERE k='career_pages'").fetchone()
        urls = [u.strip() for u in str(r[0] or "").splitlines() if u.strip()] if r else []
        if not urls:
            urls = list(DEFAULT_CAREER_PAGES)
        else:
            # v2/v3: append any new default watchlist pages (agencies, govt,
            # banks, lenders, fintechs, insurers, state corporations,
            # counties, universities, retail/manufacturing/logistics)
            # without dropping or reordering the user's existing pages.
            have = {u.rstrip("/").lower() for u in urls}
            urls.extend(u for u in DEFAULT_CAREER_PAGES
                        if u.rstrip("/").lower() not in have)
        c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('career_pages',?)",
                  ("\n".join(urls),))
        c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('career_pages_version','3')")
    except Exception:
        pass


def _migrate_sources(c):
    """Upgrade an existing install's old default source list to include the
    newer Kenyan boards without overwriting a genuinely customised list."""
    try:
        r = c.execute("SELECT v FROM settings WHERE k='sources'").fetchone()
        cur = [x.strip().lower() for x in str(r[0]).split(",") if x.strip()] if r and r[0] else []
        if not cur:
            return
        cur_set = set(cur)
        if cur_set == _OLD_DEFAULT_SOURCES:
            cur = list(DEFAULT_SETTINGS["sources"].split(","))
        elif {"myjobmag", "brightermonday", "jobwebkenya", "careers"} <= cur_set and "careerpoint" not in cur_set:
            # Keep the user's other choices, just add the two new email-rich local boards.
            cur.extend(["careerpoint", "jobsinkenya"])
        marker = c.execute("SELECT v FROM settings WHERE k='sources_version'").fetchone()
        version = 0
        try: version = int(str(marker[0]).strip() or 0) if marker else 0
        except Exception: version = 0
        if version < 2 and any(x in cur for x in ("myjobmag", "brightermonday", "jobwebkenya",
                                                  "careerpoint", "jobsinkenya")):
            for extra in ("corporate_staffing", "ajiraplex"):
                if extra not in cur:
                    cur.append(extra)
            version = 2
        if version < 3 and any(x in cur for x in ("myjobmag", "brightermonday", "careerpoint")):
            # Fresh-source rotation: Fuzu's public JSON-LD listing and
            # LinkedIn's logged-out guest jobs feed are both no-login sources.
            for extra in ("fuzu", "linkedin"):
                if extra not in cur:
                    cur.append(extra)
            version = 3
        if version < 4 and any(x in cur for x in ("myjobmag", "brightermonday", "careerpoint")):
            # ReliefWeb (UN/NGO) is a major Kenya hiring channel.
            if "reliefweb" not in cur:
                cur.append("reliefweb")
            version = 4
        if version < 6 and any(x in cur for x in ("myjobmag", "brightermonday", "careerpoint")):
            # Keyless free remote APIs (no account/card/phone): Jobicy,
            # Himalayas, We Work Remotely RSS.
            for extra in ("jobicy", "himalayas", "wwr"):
                if extra not in cur:
                    cur.append(extra)
            version = 6
        if version < 7:
            # SerpApi/Adzuna removed (key signups demanded card/phone
            # verification): strip them from any migrated list and drop
            # their stored keys outright.
            cur = [x for x in cur if x not in ("serpapi", "adzuna")]
            for _k in ("serpapi_key", "adzuna_app_id", "adzuna_app_key"):
                c.execute("DELETE FROM settings WHERE k=?", (_k,))
            version = 7
        if version < 8 and any(x in cur for x in ("myjobmag", "brightermonday", "careerpoint")):
            # Expanded Kenyan boards: vacancy.co.ke, work.ke, Jobooro,
            # CareerJet KE, Indeed KE (public pages only; failures are
            # health-tracked and backed off automatically).
            for extra in ("vacancyco", "workke", "jobooro", "careerjet", "indeedke"):
                if extra not in cur:
                    cur.append(extra)
            version = 8
        if version < 9:
            # Indeed KE retired: ke.indeed.com no longer resolves at all
            # (authoritative DNS returns SOA only — no A/CNAME record)
            # and www.indeed.com bot-blocks urllib clients, so strip the
            # dead source from every migrated list. The fetcher stays
            # registered, so a deliberate manual re-add still works.
            cur = [x for x in cur if x != "indeedke"]
            version = 9
        if version < 10 and any(x in cur for x in ("myjobmag", "brightermonday", "careerpoint")):
            # More local Kenyan boards (live-validated public pages/feeds):
            # PigiaMe classifieds, JobInKenya location RSS, AtomCareer
            # and Joballer aggregator listings.
            for extra in ("pigiame", "jobinkenya", "atomcareer", "joballer"):
                if extra not in cur:
                    cur.append(extra)
            version = 10
        if version < 11 and any(x in cur for x in ("myjobmag", "brightermonday", "careerpoint")):
            # Dedicated internship/graduate boards for Beginner mode:
            # Internships.co.ke, CampusBiz and Cazini internships.
            for extra in ("internshipske", "campusbiz", "cazini"):
                if extra not in cur:
                    cur.append(extra)
            version = 11
        if version < 12 and any(x in cur for x in ("myjobmag", "brightermonday", "careerpoint")):
            # Email-rich Nairobi agency boards (apply-by-email on the
            # advert): Employd, SSL Recruitment, Early HR Consultants.
            for extra in ("employd", "sslrecruitment", "earlyhr"):
                if extra not in cur:
                    cur.append(extra)
            version = 12
        if version:
            c.execute("INSERT OR REPLACE INTO settings(k,v) VALUES('sources_version',?)", (str(version),))
        seen = []
        for x in cur:
            if x not in seen:
                seen.append(x)
        c.execute("UPDATE settings SET v=? WHERE k='sources'", (",".join(seen),))
    except Exception:
        pass

def rows(sql, args=()):
    c = connect()
    with _lock:
        return [dict(r) for r in c.execute(sql, args).fetchall()]

def row(sql, args=()):
    c = connect()
    with _lock:
        r = c.execute(sql, args).fetchone()
        return dict(r) if r else None

def execute(sql, args=()):
    c = connect()
    with _lock:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid

# settings -----------------------------------------------------------------
DEFAULT_SETTINGS = {
    "agent_enabled": "false", "agent_interval": "300", "automation_mode": "hybrid",
    "match_threshold": "55",
    # Beginner mode (Settings -> Automation): keep only clear internship /
    # entry-level / junior / graduate roles in scans (see discovery.classify_experience).
    "beginner_mode": "false",
    # Seeded percentage defaults (fresh installs start sane, no blank zeros):
    # strict-gate skills coverage an unattended/local auto-send must meet.
    # Score bands themselves live in matching.band_for (Strong 85 / Good 70
    # / Review 55); match_threshold above is the user's own review floor.
    "skills_coverage_pct": "60",
    # User-created profession templates (JSON list; built-ins live in
    # jobpilot/professions.py). Created from a CV with AI, or manually.
    "custom_profession_templates": "[]",
    # AI-discovered RSS job feeds added by the user: [{id, name, url, kind}]
    "auto_discover_sources": "true",
    "custom_sources": "[]", "sources": "remotive,remoteok,arbeitnow,myjobmag,brightermonday,jobwebkenya,careerpoint,jobsinkenya,careers,corporate_staffing,ajiraplex,fuzu,linkedin,reliefweb,jobicy,himalayas,wwr,vacancyco,workke,jobooro,careerjet,pigiame,jobinkenya,atomcareer,joballer,internshipske,campusbiz,cazini,employd,sslrecruitment,earlyhr",
    "career_pages": "\n".join(DEFAULT_CAREER_PAGES),
    # ReliefWeb jobs API: pre-approved appname (Settings -> Automation).
    # Blank = unapproved default; the fetcher parks the source quietly.
    "reliefweb_appname": "",
    "form_autosubmit_enabled": "false", "form_daily_cap": "3",
    "report_email": "", "daily_report_time": "18:00",
    "last_report_date": "", "last_cloud_report_at": "", "cloud_report_enabled": "true",
    "smtp_host": "", "smtp_port": "587", "smtp_user": "", "smtp_pass": "", "smtp_from": "",
    "smtp_tls": "true", "imap_host": "", "imap_port": "993", "imap_user": "", "imap_pass": "",
    "email_signature": "",
    "imap_watermark": "", "last_cleanup_at": "",
    "notifications": "true",
    "ai_base_url": "https://api.openai.com/v1", "ai_api_key": "", "ai_model": "gpt-4o-mini",
    # Specialist-agent delegation: per-agent AI on/off + optional model override
    "agent_ai_generation": "true", "agent_ai_document": "true",
    "agent_ai_matching": "true", "agent_ai_inbox": "true",
    "ai_model_generation": "", "ai_model_document": "", "ai_model_matching": "", "ai_model_inbox": "",
    "run_limit_minutes": "0", "run_started_at": "", "cloud_url": "",
    "cloud_tunnel_name": "", "cloud_tunnel_id": "", "cloud_tunnel_mode": "", "cloud_tunnel_pid": "",
    # Main-account decision (account-wide, writable only from the main
    # profile): when "true", profiles without their own tunnel config use
    # the main account's tunnel; default off = every profile its own tunnel.
    "cloud_tunnel_share_profiles": "false",
    "ai_models_pool": "[]",
    # Gmail OAuth2 (installed-app flow): user supplies their own Google
    # OAuth client; refresh token is stored encrypted (credstore).
    "gmail_client_id": "", "gmail_client_secret": "", "gmail_refresh_token": "",
    "gmail_oauth_state": "", "gmail_oauth_redirect": "",
    # Optional external tools (Settings -> Optional tools): explicit paths so
    # OCR / the form-filling browser work without environment variables.
    "tesseract_cmd": "", "form_browser_path": "", "ocr_space_key": "",
    # App updates (Settings -> App updates): online manifest URL (blank =
    # the official GitHub releases feed), local installer override, and the
    # last version that ran (upgrade proof). Updates are FORCED — the mode
    # is always "install" (silent auto-upgrade); see updater.normalize_*.
    "update_manifest_url": "https://api.github.com/repos/chelotianempire/jobpilot-ai/releases/latest",
    "update_local_installer": "", "app_version_seen": "",
    "auto_update_mode": "install",
    # Cloud Hub GitHub controls (dispatch/schedule/cron + bundle push remote).
    # github_token is optional when the gh CLI is already signed in on this PC;
    # stored encrypted (credstore) when set.
    "github_repo": "chelotianempire/jobpilot-ai", "github_token": "",
    # Automatic cloud sync (Cloud Hub): while the GitHub cloud schedule is
    # active, auto-pull newer bundles + safely auto-seed local edits.
    "auto_cloud_sync": "true",
    # Multi-profile: several person profiles (own fields + CV/documents) under
    # the one account login; active_profile_id mirrors into profile id=1.
    "active_profile_id": "main",
    # Linked machines (admin inspection): other JobPilot installs this admin
    # may inspect read-only via their admin token. linked_accounts holds the
    # remote tokens (credstore-encrypted); admin_token_hash is the SHA-256 of
    # THIS machine's inspector token (plaintext shown once at generation).
    "linked_accounts": "[]", "linked_cache": "{}", "admin_token_hash": "",
}
# Settings that belong to a PERSON, not the account: a second profile must
# send as itself (its own SMTP identity, Gmail OAuth, IMAP inbox, signature
# and report address), never as the main profile. These keys are stored per
# person profile (person_profiles.settings, secrets encrypted like the base
# settings) and overlaid onto get_settings() for the ACTIVE profile; the main
# profile starts with no overlay (inherits the existing account values), a
# newly added profile starts blank — sends stay blocked until that person
# configures their own email, exactly as a fresh install behaves. Everything
# else (account, tunnel, AI models, sources, automation) stays account-wide.
PROFILE_SETTING_KEYS = ["smtp_host", "smtp_port", "smtp_from", "smtp_user", "smtp_pass", "smtp_tls",
                        "email_signature", "imap_host", "imap_port", "imap_user", "imap_pass", "imap_watermark",
                        "gmail_client_id", "gmail_client_secret", "gmail_refresh_token", "report_email",
                        # Cloud tunnel is per-profile too (v1.1.52): other profiles
                        # don't auto-share the main account's tunnel unless main
                        # enables cloud_tunnel_share_profiles (see get_settings).
                        "cloud_tunnel_name", "cloud_tunnel_id", "cloud_tunnel_mode", "cloud_url",
                        # GitHub/Cloud Hub identity is per-profile workspace too:
                        "github_repo", "github_token",
                        # Personal preferences: each profile keeps its own
                        # (seeded from defaults at creation, then independent).
                        "beginner_mode", "agent_interval", "run_limit_minutes", "notifications",
                        "skills_coverage_pct", "form_autosubmit_enabled", "form_daily_cap",
                        "daily_report_time", "cloud_report_enabled"]
# NOTE: sources / custom_sources / career_pages are deliberately NOT
# per-profile keys — job sources are account-global: one list (migrated
# centrally by _migrate_sources) serves every profile and the cloud
# schedule, and edits from any profile apply to all of them. Stale
# overlay copies from older versions are simply ignored.

# Preference keys seeded from DEFAULT_SETTINGS for a new profile (then the
# profile's own independent values); identity keys start blank instead.
_PROFILE_PREF_KEYS = {"beginner_mode", "agent_interval", "run_limit_minutes", "notifications", "imap_watermark",
                      "skills_coverage_pct", "form_autosubmit_enabled", "form_daily_cap",
                      "daily_report_time", "cloud_report_enabled"}
# Machine-wide shared settings managed ONLY from the main profile (for
# non-main consoles set_settings ignores them): AI models and the like.
_SHARED_MAIN_ONLY_KEYS = {"ai_base_url", "ai_api_key", "ai_model", "ai_models_pool",
                          "ai_model_generation", "ai_model_document", "ai_model_matching", "ai_model_inbox",
                          "agent_ai_generation", "agent_ai_document", "agent_ai_matching", "agent_ai_inbox",
                          "reliefweb_appname", "tesseract_cmd", "form_browser_path", "ocr_space_key",
                          "update_manifest_url", "update_local_installer", "auto_cloud_sync",
                          "cloud_tunnel_share_profiles"}

def _profile_settings_overlay(pid):
    try:
        r = row("SELECT settings FROM person_profiles WHERE id=?", (pid,))
        if not r or not r.get("settings"):
            return {}
        ov = json.loads(r["settings"])
        if not isinstance(ov, dict):
            return {}
        return {k: credstore.decrypt_value(DATA_DIR, k, ov.get(k) or "")
                for k in PROFILE_SETTING_KEYS if k in ov}
    except Exception:
        return {}

def get_settings():
    s = dict(DEFAULT_SETTINGS)
    for r in rows("SELECT k,v FROM settings"):
        s[r["k"]] = credstore.decrypt_value(DATA_DIR, r["k"], r["v"])
    # Forced updates: a legacy stored off/notify/download mode (or a blank
    # manifest URL) must never opt a client out of detecting + auto-upgrading
    # to the newest release — coerce on read so old installs migrate instantly.
    s["auto_update_mode"] = "install"
    if not str(s.get("update_manifest_url") or "").strip():
        s["update_manifest_url"] = DEFAULT_SETTINGS["update_manifest_url"]
    # Per-person overlay for a non-main active profile (see
    # PROFILE_SETTING_KEYS). The MAIN profile's storage IS the base settings
    # table (upgrades keep working exactly as before); secondary profiles
    # carry their own values in person_profiles.settings.
    try:
        pid = str(s.get("active_profile_id") or "main")
        if pid != "main":
            _base = dict(s)
            _ov = _profile_settings_overlay(pid)
            for k, v in _ov.items():
                s[k] = v
            # Keys this profile's overlay predates (added to PROFILE_SETTING_KEYS
            # after it was created): preferences fall back to shipped defaults,
            # identity keys to blank — never silently to main's current values.
            for _k in PROFILE_SETTING_KEYS:
                if _k not in _ov:
                    s[_k] = str(DEFAULT_SETTINGS.get(_k, "")) if _k in _PROFILE_PREF_KEYS else ""
            # Cloud tunnel: per-profile by default — never auto-share the main
            # account's tunnel. A profile with its own tunnel config keeps it;
            # with none, it inherits main's ONLY when main enabled sharing
            # (cloud_tunnel_share_profiles, decided by the main account).
            _share = str(_base.get("cloud_tunnel_share_profiles") or "false").strip().lower() in ("true", "1", "yes", "on")
            for _tk in ("cloud_tunnel_name", "cloud_tunnel_id", "cloud_tunnel_mode", "cloud_url"):
                if not str(_ov.get(_tk) or "").strip():
                    s[_tk] = _base.get(_tk, "") if _share else ""
    except Exception:
        pass
    return s

def set_settings(patch):
    s = get_settings()
    pid = str(s.get("active_profile_id") or "main")
    for k, v in patch.items():
        if k in DEFAULT_SETTINGS:
            if pid != "main" and k in _SHARED_MAIN_ONLY_KEYS:
                continue  # shared machine settings are main-managed only
            if k == "auto_update_mode":
                v = "install"  # forced updates: never store an opt-out mode
            s[k] = "" if v is None else str(v)
            # Secondary profiles keep person-specific keys in their own
            # overlay only — never overwrite the main profile's base values.
            if pid != "main" and k in PROFILE_SETTING_KEYS:
                continue
            stored = credstore.encrypt_value(DATA_DIR, k, s[k])
            execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, stored))
    # Secondary profile: persist person-specific keys into its own settings
    # row (secrets encrypted like the base table), so switching profiles
    # switches the sending identity with it.
    try:
        mine = [k for k in (patch or {}) if k in PROFILE_SETTING_KEYS]
        if mine and pid != "main":
            r = row("SELECT settings FROM person_profiles WHERE id=?", (pid,))
            ov = {}
            if r and r.get("settings"):
                try: ov = json.loads(r["settings"]) or {}
                except Exception: ov = {}
                if not isinstance(ov, dict): ov = {}
            for k in mine:
                ov[k] = credstore.encrypt_value(DATA_DIR, k, s.get(k, ""))
            execute("UPDATE person_profiles SET settings=? WHERE id=?", (json.dumps(ov), pid))
    except Exception:
        pass
    return get_settings()

def _migrate_secrets(c):
    """Encrypt any plaintext credentials left by older versions (one-time,
    runs on every connect; rows already encrypted are skipped)."""
    try:
        for k, v in c.execute("SELECT k,v FROM settings").fetchall():
            if credstore.needs_encryption(k, v):
                c.execute("UPDATE settings SET v=? WHERE k=?",
                          (credstore.encrypt_value(DATA_DIR, k, v), k))
    except Exception:
        pass

# profile ------------------------------------------------------------------
PROFILE_FIELDS = ["full_name","email","phone","portfolio_url","location","summary","skills","education",
    "experience","certifications","languages","availability","target_titles","industries",
    "locations_pref","remote_pref","min_salary","currency","exclusions","home_country","apply_scope",
    "restrict_city","restrict_country","max_years_exp","automation_mode","match_threshold"]
def get_profile():
    p = row("SELECT * FROM profile WHERE id=1")
    for f in PROFILE_FIELDS:
        p.setdefault(f, "")
    return p

# -- person profiles (multi-profile under the one account login) --------------
# The singleton profile row (id=1) always holds the ACTIVE person profile —
# every existing consumer (agent, matching, mailer, UI forms) keeps reading
# it unchanged. person_profiles stores one JSON snapshot per person; switching
# copies the target snapshot into profile id=1 (after saving the outgoing
# active profile's edits back to its snapshot). Documents carry profile_ref,
# so each person has their own CV/resources while account, settings (SMTP/AI)
# and the shared jobs/applications history stay account-wide by design.

def _profile_defaults():
    return {"remote_pref": "Remote or hybrid", "currency": "USD", "apply_scope": "all",
            "automation_mode": "hybrid", "match_threshold": 55}

def _snapshot(p):
    out = {f: (p or {}).get(f, "") for f in PROFILE_FIELDS}
    for k, v in _profile_defaults().items():
        if out.get(k) in (None, ""): out[k] = v
    try: out["match_threshold"] = max(0, min(100, int(out.get("match_threshold"))))
    except Exception: out["match_threshold"] = 55
    return out

def _clamp_patch(patch):
    out = {}
    for f in PROFILE_FIELDS:
        if f not in (patch or {}): continue
        v = patch[f]
        if f == "match_threshold":
            try: v = max(0, min(100, int(v)))
            except Exception: v = 55
        elif f == "apply_scope":
            v = str(v or "all").strip().lower()
            if v not in ("all", "local", "international", "restricted"): v = "all"
        elif f in ("restrict_city", "restrict_country"):
            v = str(v or "").strip()[:160]
        elif f == "portfolio_url":
            v = str(v or "").strip()[:300]
        out[f] = v
    return out

def active_profile_id():
    try:
        pid = str(get_settings().get("active_profile_id") or "main").strip()
    except Exception:
        pid = "main"
    return pid or "main"

def _ensure_person_profiles():
    try: _seed_person_profiles(connect())
    except Exception: pass

def _sync_active_snapshot():
    """Persist profile id=1's current fields into the active person's row
    (skipped when unchanged, so read paths stay write-free)."""
    try:
        pid = active_profile_id()
        snap = _snapshot(get_profile())
        r = row("SELECT data FROM person_profiles WHERE id=?", (pid,))
        if r:
            try: cur = json.loads(r.get("data") or "{}")
            except Exception: cur = {}
            if isinstance(cur, dict) and {k: str(cur.get(k, "")) for k in PROFILE_FIELDS} == \
                    {k: str(snap.get(k, "")) for k in PROFILE_FIELDS}:
                return
        execute("UPDATE person_profiles SET data=?,updated_at=? WHERE id=?",
                (json.dumps(snap), now_iso(), pid))
    except Exception:
        pass

def _person_public(r, active_id):
    try: data = json.loads(r.get("data") or "{}")
    except Exception: data = {}
    if not isinstance(data, dict): data = {}
    label = (r.get("label") or "").strip()
    if r.get("id") == "main" and (not label or label == "Main profile"):
        label = str(data.get("full_name") or "").strip() or "Main profile"
    pid = r.get("id") or ""
    dref = row("SELECT COUNT(*) c FROM documents WHERE profile_ref=? OR (profile_ref='' AND ?='main')", (pid, pid)) or {}
    return {"id": pid, "label": label or str(data.get("full_name") or pid),
            "has_password": bool((r.get("password_hash") or "").strip()),
            "full_name": data.get("full_name") or "", "email": data.get("email") or "",
            "target_titles": data.get("target_titles") or "",
            "home_country": data.get("home_country") or "",
            "apply_scope": data.get("apply_scope") or "all",
            "active": pid == active_id, "documents": int(dref.get("c") or 0),
            "updated_at": r.get("updated_at") or ""}

def list_profiles():
    _ensure_person_profiles(); _sync_active_snapshot()
    active = active_profile_id()
    return [_person_public(r, active) for r in
            rows("SELECT * FROM person_profiles ORDER BY created_at ASC, id ASC")]

def get_person_profile(pid):
    _ensure_person_profiles()
    r = row("SELECT * FROM person_profiles WHERE id=?", (pid,))
    return _person_public(r, active_profile_id()) if r else None

def create_profile(label="", patch=None):
    _ensure_person_profiles()
    data = _snapshot({**_profile_defaults(), **_clamp_patch(patch or {})})
    label = str(label or data.get("full_name") or "New profile").strip()[:80] or "New profile"
    pid = new_id(); ts = now_iso()
    # Per-person settings: identity keys (SMTP/Gmail/IMAP/signature, tunnel,
    # GitHub) start BLANK — configured for THEM (sends stay blocked until
    # then, never silently send as another profile); preference keys seed
    # from shipped defaults and then diverge independently.
    blank_settings = json.dumps({k: (str(DEFAULT_SETTINGS.get(k, "")) if k in _PROFILE_PREF_KEYS else "")
                                 for k in PROFILE_SETTING_KEYS})
    if not (data.get("target_titles") or "").strip() and (data.get("skills") or "").strip():
        # Auto-derive huntable target roles from the new profile's own skills
        # so a scan is never blind (finance-default hunting) for profiles
        # created without explicit targets. The wizard still lets the user
        # replace these with proper titles before/after creation.
        import re as _re2
        _derived = []
        for _s in _re2.split(r"[,;]", data.get("skills", "")):
            _s = _s.strip()
            if not _s:
                continue
            _cands = ([_s.split(":", 1)[1].strip()] if ":" in _s else []) + [p.strip() for p in _s.split(" and ") if p.strip()]
            for _c in _cands:
                _c = _re2.sub(r"\s+", " ", _c).strip()
                if _c and len(_c.split()) <= 4 and not any(ch.isdigit() for ch in _c) and _c.lower() not in [x.lower() for x in _derived]:
                    _derived.append(_c)
            if len(_derived) >= 8:
                break
        if _derived:
            data["target_titles"] = ", ".join(_derived[:8])
    execute("INSERT INTO person_profiles(id,label,data,settings,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (pid, label, json.dumps(data), blank_settings, ts, ts))
    return get_person_profile(pid)

# -- standalone per-profile passwords (v1.1.38) --------------------------------
# A non-main profile is a standalone account like the main one: it can carry
# its OWN sign-in password (PBKDF2, same parameters as account.py). The main
# profile keeps using the account.json password; a profile without its own
# password falls back to the account password at sign-in (legacy behavior).

def _profile_pw_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", (password or "").strip().encode(), bytes.fromhex(salt), 240_000)
    return salt, dk.hex()

def profile_has_password(pid):
    r = row("SELECT password_hash FROM person_profiles WHERE id=?", (pid,))
    return bool(r and (r.get("password_hash") or "").strip())

def set_profile_password(pid, password):
    """Set a profile's own sign-in password. Raises ValueError if too short
    or the profile does not exist. Returns the public profile dict."""
    _ensure_person_profiles()
    if not row("SELECT id FROM person_profiles WHERE id=?", (pid,)):
        raise ValueError("profile not found")
    if len(str(password or "").strip()) < 8:
        raise ValueError("password must be at least 8 characters")
    salt, h = _profile_pw_hash(password)
    execute("UPDATE person_profiles SET password_hash=?,password_salt=?,updated_at=? WHERE id=?",
            (h, salt, now_iso(), pid))
    return get_person_profile(pid)

def verify_profile_password(pid, password):
    """True only when the profile HAS its own password and it matches."""
    r = row("SELECT password_hash,password_salt FROM person_profiles WHERE id=?", (pid,))
    if not r or not (r.get("password_hash") or "").strip():
        return False
    _salt, h = _profile_pw_hash(password or "", r.get("password_salt") or "")
    return secrets.compare_digest(h, r["password_hash"])

def switch_profile(pid):
    _ensure_person_profiles()
    r = row("SELECT * FROM person_profiles WHERE id=?", (pid,))
    if not r: raise ValueError("profile not found")
    _sync_active_snapshot()
    try: data = json.loads(r.get("data") or "{}")
    except Exception: data = {}
    snap = _snapshot(data if isinstance(data, dict) else {})
    cols = [f for f in PROFILE_FIELDS]
    execute(f"UPDATE profile SET {', '.join(f + '=?' for f in cols)},updated_at=? WHERE id=1",
            [snap.get(f, "") for f in cols] + [now_iso()])
    set_settings({"active_profile_id": pid})
    return get_person_profile(pid)

def rename_profile(pid, label):
    _ensure_person_profiles()
    label = str(label or "").strip()[:80]
    if not label: raise ValueError("label is required")
    execute("UPDATE person_profiles SET label=?,updated_at=? WHERE id=?", (label, now_iso(), pid))
    return get_person_profile(pid)

def delete_profile(pid):
    """Delete a standalone profile account ENTIRELY: its row (fields, per-person
    email settings/secrets, own password) plus ALL its Vault documents and their
    files on disk. Nothing is merged into or kept under the main profile.
    Her stamped jobs/applications/activity history is deleted with her.
    The main profile itself can never be deleted. Deleting
    the ACTIVE profile first switches back to main so nothing dangles."""
    _ensure_person_profiles()
    if pid == "main": raise ValueError("the main (first) profile cannot be deleted — rename it instead")
    if not row("SELECT id FROM person_profiles WHERE id=?", (pid,)): raise ValueError("profile not found")
    if pid == active_profile_id():
        switch_profile("main")
    for d in rows("SELECT * FROM documents WHERE profile_ref=?", (pid,)):
        try:
            p = resolve_document_path(d)
            if p: p.unlink(missing_ok=True)
        except Exception:
            pass
    execute("DELETE FROM documents WHERE profile_ref=?", (pid,))
    execute("DELETE FROM messages WHERE application_id IN (SELECT id FROM applications WHERE profile_id=?)", (pid,))
    execute("DELETE FROM handoffs WHERE application_id IN (SELECT id FROM applications WHERE profile_id=?)", (pid,))
    execute("DELETE FROM app_events WHERE application_id IN (SELECT id FROM applications WHERE profile_id=?)", (pid,))
    execute("DELETE FROM applications WHERE profile_id=?", (pid,))
    execute("DELETE FROM jobs WHERE profile_id=?", (pid,))
    execute("DELETE FROM activity WHERE profile_id=?", (pid,))
    execute("DELETE FROM person_profiles WHERE id=?", (pid,))
    return True

def doc_scope():
    """SQL fragment + args restricting documents to the active person profile
    (legacy '' refs count as 'main')."""
    pid = active_profile_id()
    return "(profile_ref=? OR (profile_ref='' AND ?='main'))", [pid, pid]

def document_visible(doc):
    if not doc: return False
    return (doc.get("profile_ref") or "main") == active_profile_id()

def _active_pid_fast():
    """Active person-profile id via one settings-row read (for hot paths like
    log_activity; the pid is stored unencrypted)."""
    try:
        r = row("SELECT v FROM settings WHERE k='active_profile_id'")
        v = ((r or {}).get("v") or "").strip()
        if v and not v.startswith("enc:"):
            return v
    except Exception:
        pass
    return active_profile_id()

def profile_scope(col="profile_id", alias=""):
    """SQL fragment + args restricting rows to the active person profile
    (legacy ''/NULL stamps count as 'main') — same rule as doc_scope."""
    pid = active_profile_id()
    c = f"{alias}.{col}" if alias else col
    return f"({c}=? OR (({c}='' OR {c} IS NULL) AND ?='main'))", [pid, pid]

def row_visible(r, col="profile_id"):
    """Python-side equivalent of profile_scope for single-row fetches."""
    if not r: return False
    return (r.get(col) or "main") == active_profile_id()

def job_scope(alias="j"):
    """Jobs visible in the active console: stamped for this profile (legacy
    '' = main) OR carrying this profile's own application (a listing another
    profile discovered first can still be this profile's application)."""
    jf, ja = profile_scope("profile_id", alias)
    af, aa = profile_scope("profile_id", "ja")
    col = f"{alias}.id" if alias else "jobs.id"
    return f"({jf} OR EXISTS (SELECT 1 FROM applications ja WHERE ja.job_id={col} AND ({af})))", list(ja) + list(aa)

def job_visible(r):
    """Whether a job row belongs in the active console: stamped for this
    profile, or carrying this profile's own application."""
    if not r: return False
    if row_visible(r): return True
    pid = active_profile_id()
    return bool(row("SELECT id FROM applications WHERE job_id=? AND (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))",
                    (r.get("id"), pid, pid)))

def latest_cv_document(min_text=0):
    """Newest CV (then newest document) belonging to the ACTIVE profile."""
    frag, args = doc_scope()
    extra = " AND LENGTH(extracted_text)>=?" if min_text else ""
    r = row(f"SELECT * FROM documents WHERE category='CV / Resume' AND {frag}{extra} ORDER BY created_at DESC LIMIT 1",
            args + ([int(min_text)] if min_text else []))
    if not r:
        r = row(f"SELECT * FROM documents WHERE {frag}{extra} ORDER BY created_at DESC LIMIT 1",
                args + ([int(min_text)] if min_text else []))
    return r

def has_cv_document():
    frag, args = doc_scope()
    return bool(row(f"SELECT id FROM documents WHERE category='CV / Resume' AND {frag} LIMIT 1", args))

def update_profile(patch):
    p = get_profile()
    patch = dict(patch or {})
    # Keep Local / International mode + selected city/country coherent when a
    # form (profile/wizard) changes apply_scope without explicitly supplying
    # the dashboard restrict_* fields. Explicit values from the dashboard win.
    _old = (p.get("apply_scope") or "all").strip().lower()
    _ns = _old
    if "apply_scope" in patch:
        _ns = str(patch.get("apply_scope") or "all").strip().lower()
        if _ns not in ("all", "local", "international", "restricted"):
            _ns = "all"
    _home = str(patch.get("home_country") if "home_country" in patch else (p.get("home_country") or "")).strip()
    if "apply_scope" in patch and _ns != _old:
        if "restrict_city" not in patch:
            patch["restrict_city"] = ""
        if "restrict_country" not in patch:
            patch["restrict_country"] = _home if _ns == "local" else ""
    elif _ns == "local" and "home_country" in patch and "restrict_country" not in patch:
        # Home country changed while Local mode is active: follow it.
        patch["restrict_country"] = _home
    elif _ns in ("international", "restricted", "all"):
        # These modes never keep a stale Local country scope.
        if _ns == "international" and "restrict_country" not in patch:
            patch["restrict_country"] = ""
        if _ns == "restricted" and "restrict_city" not in patch and "restrict_country" not in patch:
            patch["restrict_city"] = ""
            patch["restrict_country"] = ""
    if _ns == "local" and not str(patch.get("restrict_country", p.get("restrict_country") or "")).strip():
        patch["restrict_country"] = _home
    cols, args = [], []
    for f in PROFILE_FIELDS:
        if f in patch:
            v = patch[f]
            if f == "match_threshold":
                try: v = max(0, min(100, int(v)))
                except Exception: v = 55
            elif f == "apply_scope":
                v = str(v or "all").strip().lower()
                if v not in ("all", "local", "international", "restricted"): v = "all"
            elif f in ("restrict_city", "restrict_country"):
                v = str(v or "").strip()[:160]
            elif f == "portfolio_url":
                v = str(v or "").strip()[:300]
            cols.append(f"{f}=?"); args.append(v)
            p[f] = v
    if cols:
        args.append(now_iso())
        execute(f"UPDATE profile SET {','.join(cols)},updated_at=? WHERE id=1", args)
        _sync_active_snapshot()
    return get_profile()

def get_cv_text(limit=12000):
    """Extracted text of the newest CV/resume in Career Vault ('' if none).
    Matching uses it as evidence — a CV in the vault shouldn't be invisible
    to skills/years scoring just because profile fields weren't re-filled."""
    try:
        frag, args = doc_scope()
        r = row(f"SELECT extracted_text FROM documents WHERE category='CV / Resume' AND {frag} "
                "ORDER BY created_at DESC LIMIT 1", args)
        if not r:
            r = row(f"SELECT extracted_text FROM documents WHERE {frag} ORDER BY created_at DESC LIMIT 1", args)
        return ((r or {}).get("extracted_text") or "")[:limit]
    except Exception:
        return ""


# activity -----------------------------------------------------------------
def log_activity(kind, title, detail=""):
    pid = _active_pid_fast()
    execute("INSERT INTO activity(id,kind,title,detail,profile_id,created_at) VALUES(?,?,?,?,?,?)",
            (new_id(), kind, title, detail, pid, now_iso()))
    _norm = "(CASE WHEN profile_id='' OR profile_id IS NULL THEN 'main' ELSE profile_id END)"
    execute(f"DELETE FROM activity WHERE {_norm}=? AND id NOT IN "
            f"(SELECT id FROM activity WHERE {_norm}=? ORDER BY created_at DESC LIMIT 300)", (pid, pid))

def add_event(app_id, event, detail=""):
    execute("INSERT INTO app_events(id,application_id,event,detail,created_at) VALUES(?,?,?,?,?)",
            (new_id(), app_id, event, detail, now_iso()))

# jobs ---------------------------------------------------------------------
def normalize_url(url):
    if not url: return ""
    u = urlparse(url.strip())
    q = [(k, v) for k, v in parse_qsl(u.query) if not k.lower().startswith(("utm_", "fbclid", "gclid")) and k.lower() != "ref"]
    path = u.path.rstrip("/") or "/"
    return urlunparse((u.scheme.lower(), u.netloc.lower(), path, "", urlencode(q), ""))

def dedupe_key(job):
    u = normalize_url(job.get("url", ""))
    if u: return u
    return f"{(job.get('title','') or '').strip().lower()}|{(job.get('company','') or '').strip().lower()}"

import re as _re
_COMPANY_SUFFIX = {"ltd","limited","gmbh","inc","llc","plc","company","co","corp","corporation","sarl","bv","pty","sa","srl","group","holdings"}
_TITLE_STOP = {"the","a","an","and","or","for","in","at","of","role","job","position","hiring"}
def _norm_words(s):
    s = (s or "").lower().replace("&", " and ")
    return [w for w in _re.findall(r"[a-zà-ÿ0-9]+", s) if len(w) > 1]
def _norm_company(s):
    return " ".join(w for w in _norm_words(s) if w not in _COMPANY_SUFFIX)
def _title_tokens(s):
    return {w for w in _norm_words(s) if w not in _TITLE_STOP}
def _jaccard(a, b):
    if not a or not b: return 0.0
    return len(a & b) / len(a | b)
def job_fingerprint(job):
    title = " ".join(sorted(_title_tokens(job.get("title",""))))
    return f"{title}|{_norm_company(job.get('company',''))}"
def _company_compat(a, b):
    na, nb = _norm_company(a), _norm_company(b)
    if not na or not nb: return True
    if na == nb: return True
    return _jaccard(set(na.split()), set(nb.split())) >= 0.5
_PLACE_STOP = {"kenya","remote","hybrid","onsite","online","worldwide","global","anywhere",
               "fulltime","parttime","contract","permanent","position","office","based","only"}
def _place_tokens(loc):
    return {w for w in _re.findall(r"[a-zà-ÿ]+", (loc or "").lower())
            if len(w) >= 4 and w not in _PLACE_STOP}
def _places_disjoint(a, b):
    """Both places name specific towns and they do not overlap
    (Nairobi vs Eldoret) -> different postings, never merged."""
    ta, tb = _place_tokens(a), _place_tokens(b)
    return bool(ta and tb and not (ta & tb))
def _is_same_listing(old, new):
    """Cross-site duplicate: same role at same employer on another board
    (different URL) still counts as ONE listing -> one application.
    Exception: the same title in a DIFFERENT city is a different posting."""
    if not _company_compat(old.get("company",""), new.get("company","")): return False
    if _places_disjoint(old.get("location",""), new.get("location","")): return False
    ot, nt = _title_tokens(old.get("title","")), _title_tokens(new.get("title",""))
    if not ot or not nt: return False
    if ot == nt: return True
    if _jaccard(ot, nt) >= 0.85:
        od = set(_norm_words((old.get("description","") or "")[:2000]))
        nd = set(_norm_words((new.get("description","") or "")[:2000]))
        loc_same = (_norm_words(old.get("location","")) and
                    _norm_words(old.get("location","")) == _norm_words(new.get("location","")))
        return _jaccard(od, nd) >= 0.45 or bool(loc_same)
    return False

_UPSERT_LOCK = threading.Lock()

_JUNK_DESC_MARKERS = (
    "myjobmag x employers", "brightermonday we have an app",
    "jobs in kenya cover letter/cv about us", "arbeitnow is now in the uk",
    "join remote ok", "jobs in kenya .co .ke jobs in kenya .co .ke",
)

def _looks_polluted_desc(s):
    low = (s or "").lower()
    return any(m in low for m in _JUNK_DESC_MARKERS)

def upsert_job(job):
    """Serialized wrapper: scan producers fetch from several boards in
    parallel threads — without the lock, the same listing arriving from two
    boards at once races check-then-insert and lands as two job rows (and
    eventually two applications)."""
    with _UPSERT_LOCK:
        return _upsert_job_impl(job)

def _upsert_job_impl(job):
    """Returns (job_id, is_new). Cross-site duplicates resolve to the
    existing job row, so one listing can never become two applications."""
    key = dedupe_key(job)
    _pid = _active_pid_fast()
    ex = row("SELECT id, description FROM jobs WHERE dedupe_key=? AND (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))",
             (key, _pid, _pid))
    ts = now_iso()
    if ex:
        # Prefer the longer description (detail enrichment), but let a clean
        # posting body replace an older full-page-chrome description even when
        # the clean version is shorter.
        _nd = (job.get("description") or "")[:12000]
        _od = ex.get("description") or ""
        _take_desc = bool(_nd) and (len(_nd) > len(_od) or _looks_polluted_desc(_od))
        execute("""UPDATE jobs SET title=?,company=?,
          description=CASE WHEN ? THEN ? ELSE description END,
          requirements=?,location=?,arrangement=?,salary=?,
          apply_email=CASE WHEN ?<>'' THEN ? ELSE apply_email END,
          apply_url=CASE WHEN ?<>'' THEN ? ELSE apply_url END,
          closing_at=CASE WHEN ?<>'' THEN ? ELSE closing_at END,
          source=?,published_at=?,last_verified=?,last_seen_at=? WHERE id=?""",
          (job.get("title",""), job.get("company",""), _take_desc, _nd,
           job.get("requirements","")[:4000], job.get("location",""), job.get("arrangement",""),
           job.get("salary",""), job.get("apply_email",""), job.get("apply_email",""),
           job.get("apply_url",""), job.get("apply_url",""),
           (job.get("closing_at","") or "")[:10], (job.get("closing_at","") or "")[:10],
           job.get("source",""), job.get("published_at",""), ts, ts, ex["id"]))
        return ex["id"], False
    # Cross-site duplicate check (same listing, different board/URL).
    # Light first pass (no descriptions); fetch text only for real candidates.
    nt = _title_tokens(job.get("title",""))
    for old in rows("SELECT id,title,company,location,apply_email,apply_url FROM jobs WHERE (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))", (_pid, _pid)):
        if not _company_compat(old.get("company",""), job.get("company","")): continue
        ot = _title_tokens(old.get("title",""))
        if ot != nt and _jaccard(ot, nt) < 0.85: continue
        full = row("SELECT id,title,company,description,location,apply_email,apply_url FROM jobs WHERE id=?", (old["id"],)) or old
        if _is_same_listing(full, job):
            patch_email = job.get("apply_email","") if not old.get("apply_email") else old.get("apply_email","")
            patch_apply = job.get("apply_url","") or old.get("apply_url","")
            _nd = (job.get("description") or "")[:12000]
            _od = full.get("description") or ""
            _take_desc = bool(_nd) and (len(_nd) > len(_od) or _looks_polluted_desc(_od))
            execute("""UPDATE jobs SET last_verified=?,apply_email=?,
                       apply_url=CASE WHEN ?<>'' THEN ? ELSE apply_url END,last_seen_at=?,
                       description=CASE WHEN ? THEN ? ELSE description END WHERE id=?""",
                    (ts, patch_email, patch_apply, patch_apply, ts, _take_desc, _nd, old["id"]))
            return old["id"], False
    jid = new_id()
    execute("""INSERT INTO jobs(id,title,company,description,requirements,location,arrangement,
      salary,url,apply_email,apply_url,source,published_at,closing_at,discovered_at,last_verified,dedupe_key,status,fingerprint,
      pipeline_state,state_reason,state_at,next_check_at,last_seen_at,profile_id)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'discovered',?,'active','',?,?,?,?)""",
      (jid, job.get("title",""), job.get("company",""), (job.get("description","") or "")[:12000],
       job.get("requirements","")[:4000], job.get("location",""), job.get("arrangement",""),
       job.get("salary",""), job.get("url",""), job.get("apply_email",""), job.get("apply_url",""), job.get("source",""),
       job.get("published_at",""), (job.get("closing_at","") or "")[:10], ts, ts, key,
       job_fingerprint(job), ts, "", ts, _active_pid_fast()))
    return jid, True

# fresh-run lifecycle -------------------------------------------------------
def job_state(job_id):
    return row("""SELECT id, pipeline_state, state_reason, state_at, next_check_at, last_seen_at
                  FROM jobs WHERE id=?""", (job_id,))


def set_job_state(job_id, state, reason="", cooldown_hours=0, next_check_at=""):
    """Persist why a listing is no longer worth rescore-ing right now.
    `next_check_at` allows a bounded retry for no-email/reviewed jobs; applied,
    expired and closed listings get none and never come back."""
    now = now_iso()
    if not next_check_at and cooldown_hours:
        try:
            nxt = datetime.now(timezone.utc) + timedelta(hours=float(cooldown_hours))
            next_check_at = nxt.isoformat()
        except Exception:
            next_check_at = ""
    execute("""UPDATE jobs SET pipeline_state=?, state_reason=?, state_at=?, next_check_at=?,
               last_seen_at=CASE WHEN ?<>'' THEN ? ELSE last_seen_at END WHERE id=?""",
            (str(state or "active")[:32], str(reason or "")[:300], now,
             str(next_check_at or "")[:40], now, now, job_id))


def reset_all():
    c = connect()
    with _lock:
        for t in ["documents","matches","applications","app_events","handoffs","messages","activity","agent_runs","jobs","detail_cache","hunt_state","person_profiles"]:
            c.execute(f"DELETE FROM {t}")
        c.execute("DELETE FROM profile WHERE id=1")
        c.execute("INSERT INTO profile(id,updated_at) VALUES(1,?)", (now_iso(),))
        c.execute("DELETE FROM settings")
        _seed_person_profiles(c)
        c.commit()
    for d in (VAULT_DIR, GENERATED_DIR):
        if d.exists():
            for f in d.iterdir():
                try: f.unlink()
                except Exception: pass
