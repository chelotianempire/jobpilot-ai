"""Background agent: discovery -> matching -> (policy-aware) preparation/sending
-> handoffs -> inbox. Runs in a daemon thread inside the local app process, so
it keeps working after the browser/UI is closed or minimized."""
import json, os, queue, re, threading, time, traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path

_PREPARE_LOCK = threading.RLock()  # serialize draft creation (idempotency under concurrency)
_SEND_LOCK = threading.RLock()     # serialize duplicate check + SMTP send + Submitted update


class _DetailGate:
    """Global cap on concurrent detail-page fetches, priority-ordered.

    Scan producers run per-source in parallel and each queues its own
    relevance-ordered enrichment list at this shared gate. A plain
    semaphore admits waiters in arrival order, so a generic-titled listing
    (low relevance, at the front of its OWN source queue) could still
    starve behind ordinary fetches from faster sources and die
    unevidenced (no email found, no text to retitle from) when its feed
    rotates on. Generic-title fetches (priority 0) therefore jump ahead
    of ordinary ones (1) still waiting; a waiter older than
    _AGE_PROMOTE_S is promoted to the front class so ordinary fetches
    cannot starve indefinitely either."""

    _AGE_PROMOTE_S = 45.0

    def __init__(self, permits=8):
        self._cond = threading.Condition()
        self._permits = permits
        self._in_use = 0
        self._seq = 0
        self._waiters = []  # [seq, priority, enqueued_at (time.monotonic)]

    def _effective(self, waiter, now):
        if waiter[1] <= 0 or (now - waiter[2]) > self._AGE_PROMOTE_S:
            return 0
        return 1

    def acquire(self, priority=1):
        with self._cond:
            self._seq += 1
            ticket = [self._seq, 1 if priority is None else int(priority), time.monotonic()]
            self._waiters.append(ticket)
            while True:
                now = time.monotonic()
                mine = (self._effective(ticket, now), ticket[0])
                ahead = any(w is not ticket and (self._effective(w, now), w[0]) < mine
                            for w in self._waiters)
                if self._in_use < self._permits and not ahead:
                    self._waiters.remove(ticket)
                    self._in_use += 1
                    return True
                self._cond.wait(timeout=5)

    def release(self):
        with self._cond:
            self._in_use = max(0, self._in_use - 1)
            self._cond.notify_all()


_DETAIL_GATE = _DetailGate(8)  # global cap on detail-page fetches across sources
_LOCAL_BOARDS = {"myjobmag", "brightermonday", "jobwebkenya", "careerpoint", "jobsinkenya",
                 "careers", "corporate_staffing", "ajiraplex", "fuzu", "vacancyco",
                 "workke", "jobooro", "careerjet", "indeedke",
                 "pigiame", "jobinkenya", "atomcareer", "joballer",
                 "internshipske", "campusbiz", "cazini",
                 "employd", "sslrecruitment", "earlyhr"}
_DETAIL_CACHE_TTL = timedelta(hours=24)
# Page-chrome signatures from older full-page detail enrichment; fresh clean
# descriptions may replace these even when shorter.
_JUNK_DESC_MARKERS = (
    "myjobmag x employers", "brightermonday we have an app",
    "jobs in kenya cover letter/cv about us", "arbeitnow is now in the uk",
    "join remote ok", "jobs in kenya .co .ke jobs in kenya .co .ke",
)


def _prefer_detail_text(old, new, title=""):
    """Which description text stands: the fetched detail text, or the
    listing excerpt it was compared against. Longer wins; a clean detail
    text also replaces page-chrome-polluted excerpts, and — for generic
    titles, whose listing excerpt evidences no role at all — any
    substantial detail text (its Method-of-Application segment is the
    only retitle/email evidence, even when the excerpt is longer)."""
    if not new:
        return old or ""
    old = old or ""
    if len(new) > len(old):
        return new
    if len(new) >= 200 and _is_generic_title(title or ""):
        return new
    low = old.lower()
    if any(m in low for m in _JUNK_DESC_MARKERS):
        return new
    return old

def _cloud_mode():
    """Unattended cloud run (VPS/Docker/Render/GitHub Actions/headless):
    JOBPILOT_CLOUD=1. In cloud mode scans are EMAIL-ONLY (listings without a
    found application email are skipped, never handoffs), eligible matches
    auto-approve + send with no human queue, and a daily report is due."""
    return os.environ.get("JOBPILOT_CLOUD", "").strip().lower() in ("1", "true", "yes")

def _cloud_guard_active():
    """True on a desktop install where local/cloud mutual exclusion applies."""
    if _cloud_mode(): return False
    try:
        from . import cloudsync as _cs
        if not _cs.guard_enabled(): return False
        from . import account as _acct
        if _acct.server_exposed(): return False
    except Exception:
        return False
    return True

from . import cleanup, db, discovery, formsubmit, generator, llm, mailer, notify, places
from .matching import (KNOWN_SKILLS, _required_years, _skill_present, _years,
                       profile_covers_skill, score_job)

_SENIOR_SCOPE_PATTERNS = (
    (r"\b(?:lead|manage[sd]?|supervis\w+|oversee\w*|head)\b[^.\n]{0,50}"
     r"\b(?:team|department|unit|staff|direct reports?)\b", "manages a team/department"),
    (r"\bteam of\s+\d+", "leads a team"),
    (r"\b\d+\s+(?:direct reports?|subordinates|team members?)\b", "has direct reports"),
    (r"\b(?:head of|chief|director)\s+(?:finance|accounting|accounts|treasury|financial)\b",
     "heads the finance function"),
    (r"\bdepartment\s+(?:head|manager)\b", "department head/manager"),
    (r"\bstrategic\s+(?:planning|leadership|direction|management)\b", "strategic ownership"),
)


def _senior_scope_evidence(text_l):
    """Short label when the posting's own text evidences genuinely senior /
    management scope (team or department ownership, direct reports, heading
    the finance function, strategic ownership), else ''. A senior-sounding
    title alone ('Senior Accountant' asking 2-4 years for accountant-level
    duties) is not evidence — responsibilities and requirements decide."""
    import re as _re
    text_l = text_l or ""
    for pat, label in _SENIOR_SCOPE_PATTERNS:
        for m in _re.finditer(pat, text_l):
            # Mentions of a senior PERSON this role coordinates with / reports
            # to ("Coordinating closely with the head of finance" — ICEA Lion
            # Associate I: Accounts, 2026-12-29) describe somebody else's
            # scope, not this role's. Genuine owned scope ("Head of Finance
            # responsible for…", "you will manage a team of 5") has no such
            # coordination/reporting prefix in its sentence.
            _start = max(text_l.rfind(".", 0, m.start()), text_l.rfind("\n", 0, m.start()))
            _prefix = text_l[_start + 1:m.start()]
            if _re.search(r"\b(coordinat\w+|reporting|reports?|liais\w+|working with|work\w* closely|supervis\w+ by|under|consults? with)\b[^.]{0,40}$", _prefix):
                continue
            return label
    return ""


def _coverage_skill_set(text, profile):
    """Skills counted in the 60% coverage denominator. Email addresses/URLs
    are stripped first (a `recruitment@…` address must not count as the
    'recruitment' skill). In multi-department adverts ('Available
    Departments: Accounts/Finance, Nursing, Marketing…') a skill that only
    names an alternate track — not covered by the profile and not part of
    the target titles — is excluded: the applicant joins ONE track, so
    other tracks' skills must not sink coverage (NHC Management Trainee
    case, 2026-12-27: nursing/marketing/graphic-design dragged a Finance
    applicant to 50%)."""
    import re as _re
    t = _re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", " ", text or "")
    t = _re.sub(r"https?://\S+|www\.\S+", " ", t, flags=_re.I)
    low = t.lower()
    skills = [s for s in KNOWN_SKILLS if _skill_present(s, low)]
    m = _re.search(r"(available departments?|departments? offered|available tracks?|tracks? offered)"
                   r"\s*[:\-]?\s*(.{0,400})|departments?\s*:\s*(.{0,400})",
                   t, _re.I | _re.S)
    if m:
        window = (m.group(2) or m.group(3) or "")
        stop = _re.search(r"\b(key responsibilities|responsibilities|skill|requirements?|"
                          r"qualifications?|how to apply|application instructions|"
                          r"method of application)\b", window, _re.I)
        if stop:
            window = window[:stop.start()]
        wlow = window.lower()
        targets_l = ((profile.get("target_titles") or "") + " " +
                     (profile.get("skills") or "")).lower()
        alt = [s for s in skills
               if not profile_covers_skill(s, profile)
               and _skill_present(s, wlow)
               and not _skill_present(s, targets_l)]
        if alt:
            skills = [s for s in skills if s not in alt]
    return skills


def _cloud_requirements_met(job, res, profile):
    """Strict unattended-send gate for cloud mode: most stated requirements
    must demonstrably be met — no evidenced senior/management scope (judged
    on responsibilities, not title words alone), asked-for years within the
    candidate's experience (+1 stretch) or their own stated experience
    limit, at least 60% of listed skills covered, a target-role title match,
    and education met when demanded.
    Returns (met, reasons[]) — reasons feed the skipped counter/report."""
    import re as _re
    reasons = []
    text = ((job.get("title") or "") + " " + (job.get("description") or "") + " " + (job.get("requirements") or "")).lower()
    _scope = _senior_scope_evidence(text)
    if _scope:
        reasons.append(f"senior/management scope ({_scope})")
    # Vague/generic titles that survived retitling evidence no specific role:
    # never auto-send a generic application ("Application for Ongoing
    # Recruitment"). Hard reason — the AI judge cannot override it; callers
    # retitle first, so this only fires when no specific role is evidenced.
    if _is_generic_title(job.get("title") or ""):
        reasons.append("vague/generic posting title — no specific role evidenced")
    # Internships/attachments are excluded from cloud eligibility outright
    # (v1.1.32): they may be discovered/listed in local runs, but a cloud run
    # never assesses them as sendable. Hard reason — the AI judge cannot
    # override it (not a soft skills/title reason).
    if _is_internship(job):
        reasons.append("internship/attachment posting — excluded from cloud eligibility")
    need = _required_years(text)
    have = _years((profile.get("experience", "") or "") + " " + (profile.get("summary", "") or "")
                  + " " + (profile.get("cv_text") or "")) or 0
    try:
        _maxy = int(_re.sub(r"[^0-9]", "", str(profile.get("max_years_exp", "") or "")) or 0) or None
    except Exception:
        _maxy = None
    allowed = max(have + 2, (_maxy or 0) + 1)
    if need is not None and need > allowed:
        reasons.append(f"asks ~{need}+ years (you have ~{have}, limit {allowed})")
    job_skills = _coverage_skill_set(text, profile)
    if len(job_skills) >= 3:
        covered = [s for s in job_skills if profile_covers_skill(s, profile)]
        cov = len(covered) / len(job_skills)
        # Seeded default 60% (Settings default skills_coverage_pct); clamped
        # so a stray setting can never disable or absolutize the gate.
        try:
            _cov_pct = int(float((db.get_settings().get("skills_coverage_pct") or "60")))
        except Exception:
            _cov_pct = 60
        _cov_pct = max(1, min(100, _cov_pct))
        if cov * 100 < _cov_pct:
            reasons.append(f"skills coverage {cov:.0%} < {_cov_pct}%")
    comps = res.get("components") or {}
    # Title check uses an exact target-phrase match, NOT loose hunt roots:
    # roots substring-match unrelated professions ("techn" from Accounting
    # Technician matched "Field Technician — Fiber Network", which sailed
    # through with 1 detected skill and no judge consult, 2026-12-27).
    # Root-only matches become soft failures routed to the AI gate judge.
    _title_l = (job.get("title") or "").lower()
    _phrase_hit = any(t.replace("-", " ") in _title_l
                      for t in discovery.hunt_terms(profile))
    if comps.get("role", 0) < 9 and not _phrase_hit:
        reasons.append("title does not match your target roles")
    if comps.get("education", 0) < 10 and any(w in text for w in ("bachelor", "master", "phd", "degree required", "qualification required")):
        reasons.append("education requirement unmet")
    return (not reasons), reasons


def _title_phrase_hit(job, profile):
    """Exact target-title phrase in the job title (word-boundary, optional
    plural on the phrase's last word: 'Accounts Payable' matches the
    commonly posted 'Accounts Payables'). Same phrase universe score_job
    credits role=15 for: profile target_titles + hunt cluster terms.
    '&' normalizes to 'and' so 'Finance & Admin Officer' can hit."""
    import re as _re
    def _norm(s):
        return _re.sub(r"\s+", " ", (s or "").strip().lower().replace("-", " ").replace("&", " and "))
    title_l = _norm((job or {}).get("title") or "")
    if not title_l:
        return False
    phrases = [_norm(s) for s in _re.split(r"[,;\n]", (profile or {}).get("target_titles", "") or "") if s.strip()]
    try:
        for ht in discovery.hunt_terms(profile):
            hp = _norm(ht)
            if hp and hp not in phrases:
                phrases.append(hp)
    except Exception:
        pass
    for ph in phrases:
        if ph and _re.search(r"(?<![a-z])" + _re.escape(ph) + r"(?:s|es)?(?![a-z])", title_l):
            return True
    return False


def _local_prepare_ok(job, res, profile):
    """Profession gate for AUTO-preparing a draft in local (non-cloud) mode.

    score_job is additive with generous defaults (education 15 for any
    degree mentioned, experience 12 when no digit-years are stated, skills
    floor 4, salary/other defaults), so an unrelated Nairobi job can reach
    55+ on location+education alone — the 2026-12-27 Obstetrician/
    Gynecologist draft (role=6, score=55) and three NHC attachee drafts
    (role=9, score=58) were prepared from exactly that. Locally the strict
    cloud gate only guarded unattended sends, so nothing stopped them.

    A draft is auto-prepared only when the job is RELEVANT to this profile:
    the title itself matches a target role (role=15 / exact phrase hit), or
    — for variant titles the phrase list misses ('Finance & Administration
    Assistant' vs target 'Finance Assistant') — the full cloud requirements
    gate passes (its title check via a significant-word role match plus
    coverage/years/education). Score threshold stays the user's own (55):
    relevance decides preparation, not the 70+ eligibility band. Postings
    that hard-require current student enrolment are never auto-prepared
    either (the NHC attachee case). Blocked jobs stay scored/listed and can
    still be prepared manually from the Jobs page; they are simply never
    drafted (or auto-sent) unattended.
    Returns (ok, reasons[])."""
    # Student-enrolment postings: only a currently-enrolled student with an
    # institution introduction letter can take these, whatever the title.
    _jtext = " ".join(str((job or {}).get(k) or "") for k in ("title", "description", "requirements")).lower()
    if re.search(r"continuing student|current student|enrolled student|must be a student|"
                 r"student pursuing|pursuing a (degree|diploma|certificate)|"
                 r"introduction letter from|valid introduction letter|for students only", _jtext):
        return False, ["posting requires current student enrolment"]
    comps = (res or {}).get("components") or {}
    try:
        if comps.get("role", 0) >= 15 or _title_phrase_hit(job, profile):
            return True, []
    except Exception:
        pass
    reasons = ["title does not match your target roles"]
    try:
        met, why = _cloud_requirements_met(job, res, profile)
    except Exception:
        met, why = False, []
    if met:
        return True, []
    return False, reasons + [r for r in (why or []) if r not in reasons]


def _setup_ready():
    """True once first-run setup is done (wizard finished, or a profile a
    pre-wizard install could already have). The background loop must not
    scan/draft before this: a fresh install previously auto-prepared
    applications within seconds — against pre-seeded default titles and an
    empty profile, before the new user had entered their name."""
    try:
        from . import account as _acct
        if _acct.public().get("setup_complete"):
            return True
    except Exception:
        pass
    try:
        p = db.get_profile() or {}
        return bool((p.get("full_name") or "").strip()
                    and (p.get("target_titles") or "").strip()
                    and (p.get("skills") or "").strip())
    except Exception:
        return False


def _parse_utc(value):
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _published_rank(job):
    """Recency bucket for enrichment ordering: 0 = posted within 24h,
    1 = within 7 days, 2 = within 30 days, 3 = older, 4 = unknown date.
    Freshest relevant listings are detail-enriched first within the
    shared budget."""
    _dt = _parse_utc(job.get("published_at") or "")
    if _dt is None:
        return 4
    _age = (datetime.now(timezone.utc) - _dt).total_seconds()
    if _age <= 86400:
        return 0
    if _age <= 7 * 86400:
        return 1
    if _age <= 30 * 86400:
        return 2
    return 3


def _generic_enrichment_front(need, batch, cap=25):
    """Move up to `cap` generic-titled listings (relevance order preserved)
    to the front of the detail-enrichment queue. Generic aggregator titles
    score low on hunt relevance, so without this they starve at the back of
    the enrichment budget and die unevidenced (no email found, no role to
    retitle from) before rotating off the feed. Their detail page is the
    only place both the employer email and the real role title exist."""
    front = [i for i in need if _is_generic_title((batch[i].get("title") or "") if i < len(batch) else "")][:cap]
    if not front:
        return need
    front_set = set(front)
    return front + [i for i in need if i not in front_set]


# Two-lane cadence: email-rich fast-lane boards run EVERY scan (new ads
# roll off their latest-N windows quickly); slow-lane sources run every
# second due scan so the shared detail-enrichment budget stays focused.
# Dedicated internship/graduate/attachment boards: hunted ONLY when the
# active profile's Beginner mode is on (beginner_mode is per-profile, so
# internship hunting follows each person's own toggle even though the
# sources list itself is account-global).
_INTERNSHIP_SOURCES = {"internshipske", "campusbiz", "cazini"}


def _drop_internship_sources(names, beginner_on):
    """Return (kept_names, dropped_count): internship boards are removed
    from the scan unless Beginner mode is on for this profile."""
    if beginner_on:
        return list(names), 0
    kept = [s for s in names if s.strip().lower() not in _INTERNSHIP_SOURCES]
    return kept, len(names) - len(kept)


_FAST_SOURCES = {"careerpoint", "corporate_staffing", "jobsinkenya", "myjobmag",
                 "brightermonday", "vacancyco", "workke", "jobooro", "careerjet",
                 "indeedke", "careers",
                 "pigiame", "jobinkenya", "atomcareer", "joballer",
                 "employd", "sslrecruitment", "earlyhr"}
_SLOW_SOURCES = {"remotive", "remoteok", "arbeitnow", "linkedin", "reliefweb",
                 "jobicy", "himalayas", "wwr",
                 # Internship boards refresh daily/weekly, not per-scan.
                 "internshipske", "campusbiz", "cazini"}


def _source_due(name):
    """Low-yield/blocked sources run less often, so every scan spends its
    fetch budget on boards actually producing fresh work. State lives in the
    encrypted DB and is shared by desktop + cloud."""
    try:
        # Per-source tick counter: incremented on every _source_due call so
        # lane cadence works for fetchers that never bump runs:<name>.
        _tick_no = int(discovery._hunt_state_get("due:" + name, 0) or 0) + 1
        discovery._hunt_state_set("due:" + name, _tick_no)
        health = discovery._hunt_state_get("health", {}) or {}
        h = health.get(name) or {}
        run = int(discovery._hunt_state_get("runs:" + name, 0) or 0) + 1
        failures = int(h.get("failures") or 0)
        if failures >= 3:
            return _tick_no % 4 == 0
        if name in _FAST_SOURCES:
            return True  # fast lane: every scan, regardless of last yield
        if name in _SLOW_SOURCES:
            return _tick_no % 2 == 0
        if int(h.get("runs") or 0) >= 3 and not int(h.get("last_new") or 0) \
                and int(h.get("last_fetched") or 0) >= 20:
            return _tick_no % 3 == 0
    except Exception:
        pass
    return True


def _profile_relevant(profile, job):
    """Cheap ACTIVE-workspace relevance gate for the scan producer: a listing
    only enters scoring when its title/text evidences the active profile's
    own target roles. Board "latest" feeds are profile-blind (a Kenyan
    board's general listings are finance-heavy whatever Faith hunts), and
    without this gate a second profile's scan spends itself re-scoring the
    first profile's pool — finance titles, finance scores, gate-rejection
    spam — instead of hunting her targets. Generic aggregator titles and
    text-less listings always pass (detail enrichment can still evidence a
    target role), as do profiles with no target titles saved."""
    if not isinstance(profile, dict) or not (profile.get("target_titles") or "").strip():
        return True
    if _is_generic_title(job.get("title") or ""):
        return True
    if not (job.get("description") or "").strip() and not (job.get("category") or "").strip():
        return True
    return discovery.profession_relevant(profile, job)


def _auto_discard_unrelated(job_id, reason):
    """Tombstone an OWN-bucket listing that does not relate to the active
    profile's profession, so it leaves discovery entirely (Jobs list,
    matches, future scans). Never touches another account's row, or a row
    carrying this profile's application/handoff. Returns True when discarded."""
    job = db.row("SELECT profile_id FROM jobs WHERE id=?", (job_id,))
    if not job:
        return False
    _pid = db.active_profile_id()
    if (job.get("profile_id") or "main") != _pid:
        return False
    _af, _aa = db.profile_scope("profile_id", "")
    if db.row(f"SELECT id FROM applications WHERE job_id=? AND ({_af})", [job_id] + list(_aa)):
        return False
    if db.row(f"SELECT id FROM handoffs h WHERE h.job_id=? AND EXISTS (SELECT 1 FROM applications a WHERE a.id=h.application_id AND ({_af}))",
              [job_id] + list(_aa)):
        return False
    db.execute("UPDATE jobs SET status='discarded', pipeline_state='discarded', state_reason=?, state_at=?, next_check_at='' WHERE id=?",
               (str(reason or "")[:300], db.now_iso(), job_id))
    db.execute(f"DELETE FROM matches WHERE job_id=? AND ({_af})", [job_id] + list(_aa))
    return True


def _job_fresh_skip(job):
    """Return (state, row) when a listing is already handled. Fresh email
    information overrides a no-email/seen cooldown; applied/expired/closed
    listings never come back. The incoming job dict is patched with a stored
    employer email when one exists, avoiding needless re-enrichment."""
    key = db.dedupe_key(job)
    fp = db.job_fingerprint(job)
    # Own bucket first: each account hunts its OWN job pool, so lifecycle
    # lookups are scoped to the active profile's rows. Other accounts' rows
    # are consulted only for globally-dead listings + a stored employer
    # email (below) — never shared into this profile's bucket.
    _pid_now = db.active_profile_id()
    _scope = "(profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))"
    _sargs = [_pid_now, _pid_now]
    found = None
    if key:
        found = db.row(f"SELECT * FROM jobs WHERE dedupe_key=? AND {_scope}", [key] + _sargs)
    if not found and fp:
        _fp_row = db.row(f"SELECT * FROM jobs WHERE fingerprint=? AND fingerprint<>'' AND {_scope} LIMIT 1", [fp] + _sargs)
        # Same title+company in a different city is a different posting —
        # do not inherit the other city's applied/closed state.
        if _fp_row and _same_place(job.get("location") or "", _fp_row.get("location") or ""):
            found = _fp_row
    if not found:
        # Cross-site syndication can change the URL; reuse the existing
        # lifecycle decision for an obvious same-role/same-employer listing.
        for old in db.rows(f"SELECT * FROM jobs WHERE COALESCE(pipeline_state,'active')<>'active' AND {_scope} "
                           "ORDER BY COALESCE(last_seen_at,'') DESC LIMIT 400", _sargs):
            try:
                if db._is_same_listing(old, job):
                    found = old
                    break
            except Exception:
                continue
    if not found:
        other = None
        if key:
            other = db.row("SELECT * FROM jobs WHERE dedupe_key=?", (key,))
        if not other and fp:
            _fp2 = db.row("SELECT * FROM jobs WHERE fingerprint=? AND fingerprint<>'' LIMIT 1", (fp,))
            if _fp2 and _same_place(job.get("location") or "", _fp2.get("location") or ""):
                other = _fp2
        if not other:
            for old in db.rows("""SELECT * FROM jobs WHERE COALESCE(pipeline_state,'active')<>'active'
                                  ORDER BY COALESCE(last_seen_at,'') DESC LIMIT 400"""):
                try:
                    if db._is_same_listing(old, job):
                        other = old
                        break
                except Exception:
                    continue
        if other:
            _se = _usable_board_email((other.get("apply_email") or "").strip())
            if _se and not _usable_board_email((job.get("apply_email") or "").strip()):
                job["apply_email"] = _se  # reuse the address; the ROW stays unshared
            _ostate = (other.get("pipeline_state") or "active").strip().lower()
            if (other.get("status") or "") == "discarded" or _ostate in ("closed", "expired", "discarded"):
                return _ostate, other  # dead posting for everyone (e.g. user-discarded)
        return "", other
    stored_email = _usable_board_email((found.get("apply_email") or "").strip())
    incoming_email = _usable_board_email((job.get("apply_email") or "").strip())
    if stored_email and not incoming_email:
        job["apply_email"] = stored_email  # reuse, but this is NOT new information
    state = (found.get("pipeline_state") or "active").strip().lower()
    if (found.get("status") or "") == "discarded" or state in ("closed", "expired", "discarded"):
        return state, found  # listing-level outcomes are global (dead posting for everyone)
    _pid_now = db.active_profile_id()
    _mine = (found.get("profile_id") or "main") == _pid_now
    if state in ("applied", "prepared", "manual"):
        # Per-workspace outcomes: another profile having applied/prepared this
        # listing must not skip it here — this profile has its own application.
        if _mine:
            return state, found
        _myapp = db.row("SELECT id FROM applications WHERE job_id=? AND (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))",
                        (found["id"], _pid_now, _pid_now))
        if _myapp:
            return state, found
        # Already scored in THIS workspace (gate-rejected or left below the
        # prepare threshold — neither leaves an application): skip quietly
        # instead of re-scoring the owner's pool on every scan.
        if db.row("SELECT id FROM matches WHERE job_id=? AND (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))",
                  (found["id"], _pid_now, _pid_now)):
            return "seen", found
        return "", found
    # Only a freshly listed email, changed title/employer, or newer post date
    # reopens a handled listing. Reusing our own stored address must not make
    # every previous scan's job look new again.
    new_fingerprint = db.job_fingerprint(job)
    if incoming_email or (found.get("fingerprint") and new_fingerprint
                          and new_fingerprint != found.get("fingerprint")):
        return "", found
    _posted, _state_at = _parse_utc(job.get("published_at")), _parse_utc(found.get("state_at"))
    if _posted and _state_at and _posted > _state_at:
        return "", found
    if _mine and state in ("no_email", "seen", "reviewed"):
        nxt = _parse_utc(found.get("next_check_at"))
        if nxt and nxt > datetime.now(timezone.utc):
            return state, found
    if not _mine:
        # Per-workspace handled: this profile already scored the listing
        # (own match row) and none of the reopen signals above fired. The
        # global pipeline_state/cooldown belongs to the job's owner profile,
        # so without this check every scan of a second workspace re-scores
        # the first workspace's whole known pool (and re-logs a gate
        # rejection per listing). Manual rescore bypasses fresh-skip
        # (rescore_all -> _score_and_maybe_apply directly).
        if db.row("SELECT id FROM matches WHERE job_id=? AND (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))",
                  (found["id"], _pid_now, _pid_now)):
            return "seen", found
    return "", found


def _mark_fresh_state(jid, state, reason="", cooldown_hours=0):
    try:
        db.set_job_state(jid, state, reason, cooldown_hours=cooldown_hours)
    except Exception:
        pass


def _close_manual_handoff(app_id, job, reason, state):
    """Close a handoff that can no longer be completed from a listed email.
    Keeps the application/events as history; only the pending handoff is
    closed so it stops reappearing in the manual queue every scan."""
    jid = job.get("id") or ""
    db.execute("""UPDATE handoffs SET status='closed', remaining=? WHERE application_id=?""",
               (reason[:600], app_id))
    db.execute("UPDATE applications SET status='Failed / expired', updated_at=? WHERE id=?",
               (db.now_iso(), app_id))
    _mark_fresh_state(jid, state, reason, 0)
    db.add_event(app_id, "Manual handoff closed", reason[:400])
    db.log_activity("handoff", "Manual handoff closed",
                    f"{job.get('title','')} at {job.get('company','')} — {reason[:240]}")


def _append_match_note(job_id, note):
    if not note: return
    try:
        _mf2, _ma2 = db.profile_scope("profile_id", "")
        m = db.row(f"SELECT explanation FROM matches WHERE job_id=? AND ({_mf2})", [job_id] + list(_ma2))
        if not m: return
        try: items = json.loads(m.get("explanation") or "[]")
        except Exception: items = []
        if note not in items:
            items.append(note)
        db.execute(f"UPDATE matches SET explanation=? WHERE job_id=? AND ({_mf2})",
                   [json.dumps(items[:12]), job_id] + list(_ma2))
    except Exception:
        pass


# Bump _RECHECK_POLICY whenever eligibility policy changes (gates/skills/
# judge rules): previously rechecked failed drafts become candidates again
# under the new fingerprint, unchanged ones are skipped without loops.
_RECHECK_POLICY = "eligibility-recheck-v5-internshipgate"
# Bump when the AI judge system prompt/payload policy changes so stale
# cached verdicts (14d) under the old key are never reused.
_AI_JUDGE_CACHE_PREFIX = "ai-gate-judge:v2-financetrack:"


def _profile_fingerprint(profile):
    blob = "|".join(str(profile.get(k) or "") for k in
                    ("target_titles", "skills", "experience", "summary", "max_years_exp",
                     "home_country", "apply_scope", "restrict_city", "match_threshold"))
    import hashlib
    return hashlib.sha256(blob.encode("utf-8", "ignore")).hexdigest()[:16]


def _note_reply_employer(company):
    """Reply-driven learning: remember employers who actually replied /
    interviewed so hunting relevance (and future detail enrichment)
    favours companies where this candidate gets traction."""
    company = (company or "").strip()
    if not company:
        return
    try:
        cur = discovery._hunt_state_get("reply_employers", []) or []
        if not isinstance(cur, list):
            cur = []
        if company.lower() not in {str(x).strip().lower() for x in cur}:
            cur.append(company)
            discovery._hunt_state_set("reply_employers", cur[-50:])
    except Exception:
        pass


def _traction_snapshot():
    """Learned outcome traction from inbox replies: employers that replied/
    interviewed plus finance title words from interview-track roles."""
    try:
        emp = discovery._hunt_state_get("reply_employers", []) or []
        words = discovery._hunt_state_get("reply_title_words", {}) or {}
        return (list(emp) if isinstance(emp, list) else [],
                dict(words) if isinstance(words, dict) else {})
    except Exception:
        return [], {}


def _traction_fingerprint():
    emp, words = _traction_snapshot()
    blob = ",".join(sorted(str(x).strip().lower() for x in emp)) + "|" + \
        ",".join(f"{k}:{int(words.get(k) or 0)}" for k in sorted(words))
    import hashlib
    return hashlib.sha256(blob.encode("utf-8", "ignore")).hexdigest()[:12]


def _note_traction(company, title=""):
    """Record outcome traction from an Interview/Assessment/Offer reply:
    the employer (existing learning) plus finance title words of the role
    that got traction, so hunting and the AI judge can favour similar
    finance roles. Positive signals only; counts capped."""
    _note_reply_employer(company)
    try:
        from .matching import _FINANCE_TITLE_WORDS
        words = set(re.findall(r"[a-z]+", (title or "").lower())) & _FINANCE_TITLE_WORDS
        if not words:
            return
        cur = discovery._hunt_state_get("reply_title_words", {}) or {}
        if not isinstance(cur, dict):
            cur = {}
        for w in words:
            cur[w] = int(cur.get(w) or 0) + 1
        if len(cur) > 80:  # keep the strongest signals only
            cur = dict(sorted(cur.items(), key=lambda kv: -int(kv[1]))[:80])
        discovery._hunt_state_set("reply_title_words", cur)
    except Exception:
        pass


_STYLE_LOCK = threading.Lock()


def _employer_styles():
    try:
        styles = discovery._hunt_state_get("employer_styles", {}) or {}
        return styles if isinstance(styles, dict) else {}
    except Exception:
        return {}


def _record_employer_style(job, signals=(), count_listing=False):
    """Scan-time employer-style learning: remember how each employer's
    listings are written (generic aggregator titles, quoted subjects,
    Method-of-Application segments, email in listing vs only in detail,
    form-only) so later scans can prioritise fetching/detail evidence and
    retitle vague titles from such employers more effectively. Counts are
    best-effort (concurrent producers may lose an increment)."""
    company = (job.get("company") or "").strip()
    if not company:
        return
    try:
        key = _company_key(company)
        if not key:
            return
        with _STYLE_LOCK:
            styles = _employer_styles()
            entry = styles.get(key) or {}
            for s in signals or ():
                entry[s] = int(entry.get(s) or 0) + 1
            if count_listing:
                entry["listings"] = int(entry.get("listings") or 0) + 1
            styles[key] = entry
            if len(styles) > 300:
                for _old in list(styles)[:100]:
                    styles.pop(_old, None)
            discovery._hunt_state_set("employer_styles", styles)
    except Exception:
        pass


def _employer_style(company):
    try:
        return _employer_styles().get(_company_key(company or "") or "", {}) or {}
    except Exception:
        return {}


def _company_generic_style(company):
    """True when scans have seen this employer use generic/category titles
    (aggregator style) — its vague titles get full retitle evidence."""
    return int(_employer_style(company).get("generic_title") or 0) >= 1


def _listing_style_signals(job):
    sigs = []
    try:
        if _is_generic_title(job.get("title") or ""):
            sigs.append("generic_title")
        desc = job.get("description") or ""
        if desc:
            if discovery.find_subject_quote(desc):
                sigs.append("quoted_subject")
            if re.search(r"method of application [a-z0-9 ]{3,70}? job type", _norm_role_text(desc)):
                sigs.append("method_segment")
        if _usable_board_email((job.get("apply_email") or "").strip()):
            sigs.append("email_in_listing")
    except Exception:
        pass
    return sigs


def _ai_review_ok(settings, profile, job, res):
    """Advisory Matching-Agent check for cloud Review-band jobs. Returns
    (allowed, reason). No AI configured -> deterministic gate alone (never a
    regression); an AI 'exclude' with usable confidence blocks a weak send."""
    if (res.get("recommendation") or "") != "review":
        return True, ""
    if not llm.configured_for(settings, "matching"):
        return True, ""
    key = "ai-review:" + (db.dedupe_key(job) or str(job.get("id") or ""))
    cached = discovery._hunt_state_get(key, {}) or {}
    fp = _profile_fingerprint(profile)
    decision = None
    if isinstance(cached, dict) and cached.get("fingerprint") == fp:
        checked = _parse_utc(cached.get("checked_at"))
        if checked and (datetime.now(timezone.utc) - checked).total_seconds() < 14 * 86400:
            decision = cached.get("decision")
    if not decision:
        try:
            decision = llm.review_match(settings, profile, job, res)
        except Exception:
            decision = None
        if decision:
            discovery._hunt_state_set(key, {"fingerprint": fp,
                                            "checked_at": db.now_iso(),
                                            "decision": decision})
    if not decision:
        return True, ""
    verdict = str(decision.get("verdict") or "review").lower()
    reason = "AI review: " + str(decision.get("reason") or "")[:240]
    if verdict == "exclude" and float(decision.get("confidence") or 0) >= 0.5:
        return False, reason
    return True, reason


def _soft_gate_reasons(reasons):
    """Gate reasons an AI judge may override: keyword-coverage percentage and
    title wording. Senior scope, years and education are hard reasons and
    can never be overridden."""
    return [r for r in (reasons or [])
            if str(r).startswith("skills coverage")
            or str(r).startswith("title does not match")]


def _ai_scan_verdict(settings, profile, job, res, reasons=()):
    """Core AI scan: the Matching Agent judges the FULL posting against the
    confirmed profile facts (duties, not title roots/keywords). Returns
    (verdict, note): 'approve'/'exclude' at confidence >= 0.5, else
    (None, note). Confident verdicts cached 14d per profile fingerprint;
    inconclusive verdicts are never cached (retry next run)."""
    reasons = list(reasons or [])
    key = _AI_JUDGE_CACHE_PREFIX + (db.dedupe_key(job) or str(job.get("id") or ""))
    cached = discovery._hunt_state_get(key, {}) or {}
    # Traction joins the fingerprint: new interview traction re-judges
    # borderline roles instead of reusing a stale cached verdict.
    fp = _profile_fingerprint(profile) + ":" + _traction_fingerprint()
    decision = None
    if isinstance(cached, dict) and cached.get("fingerprint") == fp:
        checked = _parse_utc(cached.get("checked_at"))
        if checked and (datetime.now(timezone.utc) - checked).total_seconds() < 14 * 86400:
            decision = cached.get("decision")
    if not decision:
        try:
            decision = llm.judge_gate_override(settings, profile, job, res, reasons)
        except Exception:
            decision = None
        if decision:
            # Cache only confident verdicts: a low-confidence/inconclusive
            # judgment must retry next run, not stick for 14 days.
            try:
                _conf = float(decision.get("confidence") or 0)
            except Exception:
                _conf = 0.0
            if _conf >= 0.5 and str(decision.get("verdict") or "").lower() in ("approve", "exclude", "eligible"):
                discovery._hunt_state_set(key, {"fingerprint": fp,
                                                "checked_at": db.now_iso(),
                                                "decision": decision})
    if not decision:
        return None, "AI gate judge unavailable"
    verdict = str(decision.get("verdict") or "").lower()
    try:
        conf = float(decision.get("confidence") or 0)
    except Exception:
        conf = 0.0
    note = "AI gate judge: " + str(decision.get("reason") or "")[:240]
    if verdict == "approve" and conf >= 0.5:
        return "approve", note
    if verdict == "exclude" and conf >= 0.5:
        return "exclude", note
    return None, note + " (inconclusive)"


def _ai_soft_gate_judge(settings, profile, job, res, reasons):
    """AI judgment for soft-gate failures in cloud mode (nothing should sit
    awaiting manual approval when a configured Matching Agent can judge it).
    Returns (verdict, note): 'approve'/'exclude' at confidence >= 0.5, else
    (None, note) — inconclusive or unavailable, so callers keep the safe
    path (awaiting retry / reviewed cooldown). Hard reasons are never sent
    to the judge."""
    reasons = list(reasons or [])
    if not reasons or len(_soft_gate_reasons(reasons)) != len(reasons):
        return None, ""
    return _ai_scan_verdict(settings, profile, job, res, reasons)


def _ai_presend_ok(settings, profile, job, res, judge_reasons=()):
    """Required pre-send AI scan for cloud auto-sends: when a Matching Agent
    is configured, NOTHING is approved/sent without its approve verdict on
    the full posting — deterministic gates/roots alone never approve.
    Returns (allowed, note). No AI configured -> deterministic path (True).
    Configured but exclude/inconclusive/error -> (False, note): the caller
    blocks this run (awaiting retry / reviewed cooldown), never sends."""
    if not llm.configured_for(settings, "matching"):
        return True, ""
    verdict, note = _ai_scan_verdict(settings, profile, job, res, judge_reasons)
    if verdict == "approve":
        return True, note
    return False, note or "AI pre-send scan inconclusive"


def _unsupported_metrics(body, profile):
    """Percentage metrics in a draft that appear nowhere in the confirmed
    profile facts (e.g. an invented '100% accuracy'). Models echo posting
    requirements back as results; a percentage with no source fact is the
    deterministic, checkable case. Returns the offending tokens."""
    facts = " ".join(str((profile or {}).get(k) or "") for k in
                      ("summary", "experience", "skills", "education", "certifications", "cv_text")).lower()
    facts_n = re.sub(r"(\d)\s+%", r"\1%", facts.replace(",", ""))
    out = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*%", body or ""):
        tok = m.group(1) + "%"
        if tok not in facts_n and tok not in out:
            out.append(tok)
    return out


def _generate_smart(settings, profile, job, attachments, style="standard"):
    """Generation Agent: AI model when delegated+configured, local template otherwise."""
    try:
        if _is_generic_title(job.get("title") or ""):
            job = _retitle_generic_job(job, profile)
    except Exception:
        pass
    if llm.configured_for(settings, "generation"):
        got = None
        model = ""
        try:
            _avoid = []
            try:
                _vsf, _vsa = db.profile_scope("profile_id", "")
                for _r in db.rows(f"SELECT body FROM applications WHERE job_id<>? AND body<>'' AND ({_vsf}) "
                                  "ORDER BY created_at DESC LIMIT 3", [(job.get("id") or "")] + list(_vsa)):
                    _avoid.append(_r.get("body") or "")
            except Exception:
                _avoid = []
            got = llm.generate_application(settings, profile, job, attachments, style=style,
                                           avoid_bodies=_avoid)
            _on, model = llm.agent_cfg(settings, "generation")
        except Exception:
            got = None
        if got and generator.draft_is_complete(got):
            # Relevance guardrail: a fluent but generic AI draft that ignores
            # this posting's requirements loses to the relevance-ranked
            # local draft (which leads with the most relevant experience).
            try:
                _jw = generator._job_words(job)
                def _rel(_b):
                    # Exclude the mechanical skills/education/cert lines —
                    # they keyword-stuff any draft; relevance is about the
                    # prose actually addressing this posting.
                    _bl = "\n".join(_l for _l in (_b or "").splitlines()
                                    if not _l.strip().lower().startswith(
                                        ("relevant skills:", "education:", "certifications:"))).lower()
                    return sum(1 for _w in _jw if _w in _bl)
                _local = generator.generate(profile, job, attachments, style=style)
                if _rel(got["body"]) + 3 < _rel(_local["body"]):
                    # Tailoring retry (v1.1.32): every email is AI-drafted and
                    # fine-tuned to THIS job — a generic AI draft is re-asked
                    # ONCE with corrective guidance naming the posting's own
                    # requirements and the candidate's most relevant facts.
                    # The relevance-ranked local draft is only the last resort
                    # when the retry also misses the posting.
                    _retry = None
                    try:
                        _reqs2 = generator.job_requirement_sentences(
                            job, [profile.get("summary", ""), profile.get("skills", ""),
                                  profile.get("experience", "")], limit=3)
                        _lead2, _ls2 = generator.lead_sentence(profile, job)
                        _guide = ("CORRECTION — your previous draft was generic and ignored this posting. "
                                  "Rewrite from scratch for THIS job: lead with this confirmed fact: "
                                  + (_lead2 or "the experience most relevant to the duties below")
                                  + ". Address these posting requirements BY NAME: "
                                  + ("; ".join(_reqs2) if _reqs2 else (job.get("title") or "the role"))
                                  + ". Different opening, structure and closing from the previous draft; "
                                  "no stock phrases.")
                        _retry = llm.generate_application(
                            settings, profile, job, attachments, style=style,
                            avoid_bodies=list(_avoid) + [got.get("body") or ""],
                            extra_guidance=_guide)
                    except Exception:
                        _retry = None
                    if _retry and generator.draft_is_complete(_retry) \
                            and _rel(_retry["body"]) + 3 >= _rel(_local["body"]):
                        db.log_activity("ai", "Generation Agent (AI) re-drafted application to fit posting",
                                        f"{job.get('title','')} at {job.get('company','')} · model {model}")
                        return _retry
                    db.log_activity("ai", "Generation Agent draft ignored relevant experience — using tailored local draft",
                                    f"{job.get('title','')} at {job.get('company','')} · AI model {model}")
                    return _local
                # Grounding guardrail: percentages/metrics with no source in
                # the confirmed facts are invented results (e.g. '100%
                # accuracy') — re-ask once with the unsupported tokens named,
                # else fall back to the fact-safe local draft (profile
                # sentences only, nothing invented).
                _unsupported = _unsupported_metrics(got["body"], profile)
                if _unsupported:
                    _retry = None
                    try:
                        _guide = ("GROUNDING CORRECTION — your previous draft contained metrics absent "
                                  "from the confirmed facts: " + ", ".join(_unsupported) + ". Rewrite "
                                  "without ANY number, percentage or result that is not in the "
                                  "confirmed facts supplied; drop the metric or replace it with the "
                                  "confirmed fact itself. Never present a posting requirement as the "
                                  "candidate's own experience — connect unmatched requirements only "
                                  "through confirmed analogous work.")
                        _retry = llm.generate_application(
                            settings, profile, job, attachments, style=style,
                            avoid_bodies=list(_avoid) + [got.get("body") or ""],
                            extra_guidance=_guide)
                    except Exception:
                        _retry = None
                    if _retry and generator.draft_is_complete(_retry) \
                            and _rel(_retry["body"]) + 3 >= _rel(_local["body"]) \
                            and not _unsupported_metrics(_retry["body"], profile):
                        db.log_activity("ai", "Generation Agent (AI) re-drafted application with grounded claims",
                                        f"{job.get('title','')} at {job.get('company','')} · model {model}")
                        return _retry
                    db.log_activity("ai", "Generation Agent draft contained unsupported metrics — using fact-safe tailored local draft",
                                    f"{job.get('title','')} at {job.get('company','')} · unsupported: {', '.join(_unsupported[:4])} · model {model}")
                    return _local
            except Exception:
                pass
            db.log_activity("ai", "Generation Agent (AI) drafted application",
                            f"{job.get('title','')} at {job.get('company','')} · model {model}")
            return got
        db.log_activity("ai", "Generation Agent fell back to local template",
                        ("AI generation failed or returned nothing usable — "
                         + (getattr(llm, "LAST_GEN_ERROR", "") or "unknown error"))[:320])
    return generator.generate(profile, job, attachments, style=style)

_REGEN_BLOCKED = {"Submitted", "Acknowledged", "Interview", "Assessment requested", "Offer received",
                  "Accepted", "Declined", "Rejected", "Withdrawn", "Failed / expired"}

def regenerate_application(app_id, style="standard"):
    """Re-cut a pending draft's text (standard/short/detailed) before approval.
    Keeps recipient/method/status/attachments; honours a quoted subject when
    the posting demands one. Returns (application_row, "") or (None, error)."""
    if style not in ("standard", "short", "detailed"): style = "standard"
    app = db.row("SELECT * FROM applications WHERE id=?", (app_id,))
    if not app: return None, "application not found"
    if (app.get("status") or "") in _REGEN_BLOCKED:
        return None, f"cannot regenerate a {app['status']} application"
    job = db.row("SELECT * FROM jobs WHERE id=?", (app["job_id"],))
    if not job: return None, "job not found"
    if (job.get("status") or "") == "discarded": return None, "job was discarded — restore it first"
    job = _retitle_generic_job(job, db.get_profile())
    settings = db.get_settings(); profile = db.get_profile(); profile["cv_text"] = db.get_cv_text()
    att_bytes, att_names = _cv_attachments()
    try: atts = json.loads(app.get("attachments") or "[]")
    except Exception: atts = []
    if (app.get("method") or "") == "email" and att_names:
        atts = att_names  # always regenerate against the current vault CV
    method = app.get("method") or "email"
    gen = _generate_smart(settings, profile, job, atts, style=style)
    gen, repairs, checks = repair_application_draft(gen, profile, job, app.get("recipient", ""),
                                                    att_bytes, atts, method=method, style=style)
    quote = discovery.find_subject_quote(job.get("description", "") or "")
    if quote:
        gen = {**gen, "subject": quote[:200]}
        checks = application_checklist(gen.get("subject", ""), gen.get("body", ""), gen.get("cover_letter", ""),
                                       profile, job, app.get("recipient", ""), att_bytes, atts, method=method)
        if checklist_failures(checks):
            gen, _more, checks = repair_application_draft(gen, profile, job, app.get("recipient", ""),
                                                          att_bytes, atts, method=method, style=style)
            repairs.extend(_more)
    db.execute("UPDATE applications SET subject=?, body=?, cover_letter=?, attachments=?, updated_at=? WHERE id=?",
               (gen["subject"], gen["body"], gen["cover_letter"], json.dumps(atts), db.now_iso(), app_id))
    db.add_event(app_id, "Draft regenerated", f"Style: {style} — review the new draft before approving "
                                               f"· checklist {checklist_summary(checks)}")
    if repairs:
        db.add_event(app_id, "Checklist auto-corrected", "; ".join(repairs))
    reason = checklist_failures(checks)
    if reason:
        db.add_event(app_id, "Checklist failed", "; ".join(reason))
    return db.row("SELECT * FROM applications WHERE id=?", (app_id,)), ""

class Agent:
    def __init__(self):
        self._stop = threading.Event()
        self._scan_lock = threading.Lock()
        self._thread = None
        self._send_thread = None
        self._send_q = queue.Queue()          # Email Agent work queue (approved apps)
        self._send_lock = threading.Lock()
        self._pipe_lock = threading.Lock()
        self.pipeline = self._fresh_pipeline()
        self.last_scan_at = ""
        self.last_result = ""
        self.scanning = False
        self.next_scan_at = ""
        self._scan_gen = 0             # bumped on pause: in-flight scans compare + stop
        self._cloud_pause_reason = ""   # last cloud-executor auto-pause, logged once
        self._lease_lock = threading.Lock()
        self._inbox_lock = threading.Lock()
        self._lease_pending = None      # latest requested lease publish state
        self._lease_pending_seq = 0
        self._lease_pub_running = False

    @staticmethod
    def _fresh_pipeline():
        return {"active": False, "fetched": 0, "new_jobs": 0, "scored": 0,
                "applications_created": 0, "auto_approved": 0, "sent": 0, "send_failed": 0,
                "handoffs": 0, "duplicates_skipped": 0, "in_bucket": 0, "sending_now": 0,
                "cloud_skipped_no_email": 0, "cloud_skipped_below": 0, "cloud_skipped_expired": 0,
                "cloud_skipped_requirements": 0, "cloud_skipped_internship": 0, "local_gate_skipped": 0, "stale_skipped": 0, "search_skipped": 0, "beginner_skipped": 0, "profile_skipped": 0,
                "fresh_24h": 0, "fresh_7d": 0, "fresh_30d": 0, "fresh_undated": 0,
                "career_page_failures": 0,
                 "fresh_skipped_seen": 0, "fresh_skipped_no_email": 0, "fresh_skipped_applied": 0,
                 "fresh_skipped_closed": 0, "fresh_skipped_expired": 0, "source_deferred": 0,
                 "source_unavailable": 0,
                 "ai_review_skipped": 0, "handoffs_closed": 0,
                 "backlog_tried": 0, "backlog_created": 0, "fallback_draft": 0,
                 "awaiting_checked": 0, "awaiting_approved": 0, "awaiting_discarded": 0,
                  "recheck_checked": 0, "recheck_resurrected": 0, "recheck_jobs_reset": 0,
                "errors": []}

    def _pipe_inc(self, key, by=1):
        with self._pipe_lock:
            self.pipeline[key] += by

    def pipeline_snapshot(self):
        with self._pipe_lock:
            snap = dict(self.pipeline)
        snap["send_queue"] = self._send_q.qsize()
        snap["bucket_depth"] = snap["in_bucket"] + snap["send_queue"]
        return snap

    def enqueue_send(self, app_id):
        self._send_q.put(app_id)

    def clear_pending_sends(self):
        """Drop queued auto-sends on pause/sign-out so a profile that was just
        left behind cannot keep sending after its agent is paused."""
        while True:
            try:
                self._send_q.get_nowait()
                self._send_q.task_done()
            except queue.Empty:
                return

    def request_scan_stop(self):
        """Invalidate any in-flight scan/rescore: workers and producers
        captured the previous generation and stop cooperatively at the next
        item instead of running to completion after a pause."""
        self._scan_gen += 1

    def _send_loop(self):
        """Email Agent worker: drains approved applications while discovery
        keeps filling the bucket — sending never blocks fetching/scoring."""
        while not self._stop.is_set():
            try:
                app_id = self._send_q.get(timeout=2)
            except queue.Empty:
                continue
            try:
                with self._pipe_lock: self.pipeline["sending_now"] += 1
                # On a desktop, pausing the agent (or signing out of a profile)
                # must stop queued sends immediately; cloud mode has its own
                # process/lifecycle and must still send its approved queue.
                if not _cloud_mode() and not self.enabled():
                    self.clear_pending_sends()
                    continue
                ok, detail = submit_application(app_id)
                self._pipe_inc("sent" if ok else "send_failed")
            except Exception:
                self._pipe_inc("send_failed")
            finally:
                with self._pipe_lock: self.pipeline["sending_now"] = max(0, self.pipeline["sending_now"] - 1)
                self._send_q.task_done()

    # -- lifecycle ----------------------------------------------------------
    def start_thread(self):
        # First-ever run (no saved agent_enabled row): default ON so the app
        # is live immediately. An explicit user pause is persisted and kept.
        try:
            if not db.rows("SELECT k FROM settings WHERE k='agent_enabled'"):
                db.set_settings({"agent_enabled": "true"})
                db.log_activity("agent", "Agent started (first run)",
                                "Background Discovery + Matching Agents are ON — pause anytime from the sidebar or top bar")
        except Exception:
            pass
        if not (self._send_thread and self._send_thread.is_alive()):
            self._send_thread = threading.Thread(target=self._send_loop, daemon=True, name="jobpilot-email-agent")
            self._send_thread.start()
        if self._thread and self._thread.is_alive(): return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="jobpilot-agent")
        self._thread.start()

    def enabled(self):
        return db.get_settings().get("agent_enabled") == "true"

    def request_stop(self):
        self._stop.set()

    def _publish_local_executor(self, scanning=None):
        # Lease writes are GitHub network calls (seconds when slow/flaky):
        # never stall start/pause/scan transitions on them — publish in the
        # background, serialized + coalesced to the LATEST request so a slow
        # older publish can never land after (and overwrite) a newer one.
        with self._lease_lock:
            self._lease_pending = scanning
            self._lease_pending_seq += 1
            if self._lease_pub_running:
                return
            self._lease_pub_running = True
        threading.Thread(target=self._lease_pub_loop, daemon=True, name="jobpilot-lease").start()

    def _lease_pub_loop(self):
        while True:
            with self._lease_lock:
                scanning = self._lease_pending
                seq = self._lease_pending_seq
            try:
                self._publish_local_executor_now(scanning)
            except Exception:
                pass
            with self._lease_lock:
                if seq == self._lease_pending_seq:
                    self._lease_pub_running = False
                    return

    def _publish_local_executor_now(self, scanning=None):
        """Publish/refresh the desktop lease the cloud workflow checks.
        Best-effort: offline/auth failures never break local scanning."""
        try:
            if _cloud_mode(): return
            from . import account as _acct
            from . import cloudsync as _cs
            if _acct.server_exposed() or not _cs.guard_enabled(): return
            # Never hold a local executor lease while the cloud schedule is
            # active: the cloud is the only executor in that state.
            if _cs.schedule_state_cached(ttl=60) == "active":
                _cs.publish_local_executor_state(False, False, force=True)
                return
            _scanning = bool(self.scanning if scanning is None else scanning)
            # Lease blocks the cloud executor only while a LOCAL SCAN is
            # actually running — an idle-but-enabled agent must not starve
            # scheduled cloud runs all day (local scans still refuse to
            # start while a cloud run is active, via the fresh GH check).
            _cs.publish_local_executor_state(
                bool(self.enabled() and _scanning),
                _scanning, force=True)
        except Exception:
            pass

    def set_enabled(self, on):
        if on:
            # Mutual exclusion (desktop only): check GitHub FIRST. Refuse to
            # start when a cloud run is queued/running; otherwise pause the
            # cloud schedule and verify it is off before local scanning starts.
            try:
                from . import cloudsync as _cs
                _cs.prepare_local_agent_start()  # raises RuntimeError when blocked
            except RuntimeError as _e:
                db.log_activity("agent", "Local agent start blocked", str(_e)[:300])
                raise
            except Exception:
                pass
        if not on: self.next_scan_at = ""
        patch = {"agent_enabled": "true" if on else "false"}
        if on: patch["run_started_at"] = db.now_iso()
        db.set_settings(patch)
        db.log_activity("agent", "Agent started" if on else "Agent paused",
                        "Background discovery is ON" if on else "Background discovery is paused")
        if on:
            self._publish_local_executor(scanning=False)
            if _setup_ready():
                self.scan_async("agent started")
            else:
                db.log_activity("agent", "Agent armed — first scan after setup",
                                "Finish the setup wizard; scanning starts automatically when your profile is saved.")
        else:
            # Pause is real, not just "no future scans": cancel any in-flight
            # scan/rescore and drop queued auto-sends immediately.
            self.request_scan_stop()
            self.clear_pending_sends()
            self._publish_local_executor()

    def _sync_with_cloud_executor(self):
        """Desktop mutual exclusion at runtime, not just at startup: as soon
        as the GitHub cloud schedule/run becomes active, pause the local agent
        and release its executor lease so local and cloud can never run
        concurrently (even if the schedule was resumed elsewhere)."""
        if _cloud_mode() or not _cloud_guard_active():
            return
        try:
            if db.active_profile_id() != "main":
                return  # main's cloud schedule never pauses another profile's local run
        except Exception:
            pass
        try:
            from . import cloudsync as _cs
            st = _cs.workflow_state_cached(timeout=12)
        except Exception:
            return
        if not st.get("reachable") or not st.get("active"):
            self._cloud_pause_reason = ""
            return
        reason = st.get("reason") or "Cloud executor is active."
        if self.enabled():
            self.set_enabled(False)
            if self._cloud_pause_reason != reason:
                self._cloud_pause_reason = reason
                db.log_activity("cloud", "Local agent auto-paused (cloud executor active)", reason)
                try:
                    notify.push("cloud", "Local agent auto-paused",
                                "GitHub cloud runs are active; local scanning is paused to prevent duplicates.", "cloud")
                except Exception:
                    pass
        # Clear any stale lease while the cloud is the executor (a live lease
        # would skip cloud runs). Only write when one is actually held.
        try:
            from . import cloudsync as _cs2
            if _cs2.local_executor_state().get("active"):
                _cs2.publish_local_executor_state(False, False, force=True, timeout=8)
        except Exception:
            pass

    def _run_limit_exceeded(self, settings):
        try: limit = int(settings.get("run_limit_minutes") or 0)
        except Exception: limit = 0
        started = (settings.get("run_started_at") or "").strip()
        if limit <= 0 or not started: return False
        try:
            t0 = datetime.fromisoformat(started.replace("Z", "+00:00"))
            return (datetime.now(timezone.utc) - t0).total_seconds() > limit * 60
        except Exception:
            return False

    def _loop(self):
        # Scan immediately on boot when enabled (fresh data every launch,
        # not after waiting a full interval looking dead) — but never before
        # first-run setup is complete: an empty/default profile must not
        # produce drafts for a user who hasn't told us who they are yet.
        # The wizard's finish step triggers its own scan; this poll simply
        # arms the startup scan for once setup is done.
        try:
            _waited_ready = 0
            while (self.enabled() and not _setup_ready()
                   and not self._stop.is_set() and _waited_ready < 6 * 3600):
                self._stop.wait(5); _waited_ready += 5
            if self.enabled() and _setup_ready():
                self.scan_async("startup scan")
        except Exception:
            pass
        waited = 0
        last_cloud_check = 0.0
        while not self._stop.is_set():
            try:
                # Runtime mutual exclusion: if the cloud schedule/run turns on
                # while this PC is running, pause the local agent promptly.
                if time.monotonic() - last_cloud_check >= 20:
                    last_cloud_check = time.monotonic()
                    self._sync_with_cloud_executor()
                if self.enabled():
                    settings = db.get_settings()
                    if self._run_limit_exceeded(settings):
                        self.set_enabled(False)
                        db.log_activity("agent", "Agent auto-stopped (run limit reached)",
                                        f"Ran for {settings.get('run_limit_minutes')} minutes as configured — start it again anytime.")
                        notify.push("agent", "Agent auto-stopped (run limit)",
                                    f"It ran {settings.get('run_limit_minutes')} minutes as configured.", "overview")
                        waited = 0
                        continue
                    interval = max(60, int(settings.get("agent_interval") or 300))
                    self.next_scan_at = (datetime.now(timezone.utc) + timedelta(seconds=max(0, interval - waited))).isoformat()
                    try: maybe_cloud_report(settings)
                    except Exception: pass
                    self._stop.wait(10); waited += 10
                    if waited >= interval:
                        waited = 0
                        if self.enabled() and _setup_ready() and not self._stop.is_set():
                            self.scan_async("scheduled")
                else:
                    waited = 0
                    self.next_scan_at = ""
                    self._stop.wait(3)
            except Exception:
                self._stop.wait(5)

    def scan_async(self, why="manual"):
        t = threading.Thread(target=self.scan_once, args=(why,), daemon=True)
        t.start()
        return t

    def recheck_manual_queue(self, auto_send=False):
        """Re-examine every manual-handoff application against its posting's
        detail page: convert to an email draft when an employer-published
        application email was missed in the listing excerpt, expire the job
        when its deadline has passed, otherwise leave the handoff as-is.
        Converted drafts land in Awaiting approval (Approve sends at once).

        auto_send=True is the cloud path: a converted draft is checked against
        the strict unattended gate and, when it passes, marked Prepared and
        queued to send immediately. This is how manual handoffs already in the
        account become real cloud sends instead of blocking forever."""
        settings = db.get_settings(); profile = db.get_profile(); profile["cv_text"] = db.get_cv_text()
        converted = expired = still = blocked = queued = closed_no_email = 0
        threshold = int(settings.get("match_threshold") or profile.get("match_threshold") or 55)
        _af, _aa = db.profile_scope("profile_id", "a")
        apps = db.rows(f"""SELECT a.id, a.job_id FROM applications a
                          WHERE a.method='manual' AND COALESCE(a.submitted_at,'')=''
                            AND a.status NOT IN ('Failed / expired', 'Closed')
                            AND EXISTS (SELECT 1 FROM handoffs h WHERE h.application_id=a.id
                                        AND COALESCE(h.status,'pending')='pending')
                            AND ({_af})""", _aa)
        queue = []
        for a in apps:
            job = db.row("SELECT * FROM jobs WHERE id=?", (a["job_id"],))
            if not job: continue
            stored = _usable_board_email((job.get("apply_email") or "").strip())
            queue.append((a, job, stored))
        # Stored-email handoffs convert with zero network calls; only retry
        # missing detail enrichments that are older than 24h (or never tried).
        queue.sort(key=lambda t: (0 if t[2] else 1, 0 if not t[1].get("enriched_at") else 1))
        _t0 = time.time()
        for a, job, stored in queue:
            email = stored
            closing = (job.get("closing_at") or "")[:10]
            quote = discovery.find_subject_quote(job.get("description") or "")
            if not email:
                def _no_email_age():
                    _posted = _parse_utc(job.get("discovered_at") or job.get("last_seen_at") or "")
                    return ((datetime.now(timezone.utc) - _posted).total_seconds() / 86400) if _posted else 0
                def _close_no_email():
                    _raw = (job.get("apply_email") or "").strip()
                    reason = (_form_note if _raw and not _usable_board_email(_raw) else
                              "No employer-listed application email was found after review — use the official "
                              "listing form/careers page if the vacancy is still open.")
                    _close_manual_handoff(a["id"], job, reason, "no_email")
                _raw_email = (job.get("apply_email") or "").strip()
                _board_only = bool(_raw_email and not _usable_board_email(_raw_email))
                _form_note = ("This listing only shows a job-board service address, not the employer's email. "
                              "Use the employer's official listing form/careers page to apply and upload your CV.")
                if _board_only:
                    db.execute("UPDATE handoffs SET remaining=? WHERE application_id=?",
                               (_form_note, a["id"]))
                    _mark_fresh_state(job["id"], "no_email", "board-service-address-only", 72)
                # A week-old handoff (or one with no posting URL) can no longer
                # be completed from a listed email: close it once, keep the
                # listing as history, and never requeue it every scan.
                if _no_email_age() >= 7 or not (job.get("url") or "").strip():
                    _close_no_email()
                    closed_no_email += 1
                    continue
                _enr = job.get("enriched_at") or ""
                _age_ok = False
                if _enr:
                    try:
                        _ts = datetime.fromisoformat(_enr.replace("Z", "+00:00"))
                        if _ts.tzinfo is None:
                            _ts = _ts.replace(tzinfo=timezone.utc)
                        _age_ok = (datetime.now(timezone.utc) - _ts).total_seconds() < 86400
                    except Exception:
                        _age_ok = False
                if _age_ok:
                    still += 1; continue
                if time.time() - _t0 > 240:
                    still += 1; continue  # enrichment budget: next run picks up the rest
                email, _closing, _quote, _fetched = _enrich_job_listing_ex(job, force=True)
                _fresh_job = db.row("SELECT * FROM jobs WHERE id=?", (a["job_id"],))
                if _fresh_job: job = _fresh_job
                if _closing: closing = _closing
                if _quote: quote = _quote
                email = (_usable_board_email((email or "").strip()) or
                         _usable_board_email((job.get("apply_email") or "").strip()))
                if not email:
                    if not _fetched:
                        # Network failure, not a checked page: retry on the
                        # next recheck instead of cooling down/closing.
                        still += 1; continue
                    if _no_email_age() >= 7 or not (job.get("url") or "").strip():
                        _close_no_email()
                        closed_no_email += 1
                        continue
                    _mark_fresh_state(job["id"], "no_email", "awaiting employer email", 72)
                    still += 1; continue
            if closing and closing < datetime.now(timezone.utc).date().isoformat():
                db.execute("UPDATE jobs SET status='expired', closing_at=? WHERE id=?", (closing, job["id"]))
                _mark_fresh_state(job["id"], "expired", "deadline " + closing)
                db.execute("DELETE FROM handoffs WHERE application_id=?", (a["id"],))
                db.execute("DELETE FROM app_events WHERE application_id=?", (a["id"],))
                db.execute("DELETE FROM applications WHERE id=?", (a["id"],))
                expired += 1
                continue
            if not email:
                still += 1; continue
            job = {**job, "apply_email": email}
            job = _retitle_generic_job(job, profile)
            if auto_send:
                # Internships/attachments are never unattended-auto-approved
                # (v1.1.32): leave the manual handoff for the user — the cloud
                # run neither converts it to a sendable draft nor queues a send.
                if _is_internship(job):
                    _append_match_note(job["id"], "Internship/attachment — skipped by cloud auto-approve (manual handoff left for you)")
                    self._pipe_inc("cloud_skipped_internship")
                    blocked += 1; continue
                # Unattended send: same strict gate as freshly discovered jobs
                # (threshold + recommendation + senior/experience/skills/title/education).
                _res = score_job(profile, job)
                if (_res.get("recommendation") not in ("eligible", "review")
                        or int(_res.get("score") or 0) < threshold):
                    blocked += 1; continue
                _met, _why = _cloud_requirements_met(job, _res, profile)
                if not _met:
                    _soft = _soft_gate_reasons(_why)
                    _jv, _jnote = (None, "")
                    if _soft and len(_soft) == len(_why):
                        _jv, _jnote = _ai_soft_gate_judge(settings, profile, job, _res, _why)
                    if _jv == "approve":
                        _append_match_note(job["id"], _jnote + " — soft gate overridden for unattended send")
                    else:
                        blocked += 1; continue
                # Required pre-send AI scan before any unattended conversion.
                _pre_ok, _pre_note = _ai_presend_ok(
                    settings, profile, job, _res, _why if not _met else ())
                if not _pre_ok:
                    _append_match_note(job["id"], _pre_note)
                    blocked += 1; continue
                if _pre_note:
                    _append_match_note(job["id"], _pre_note)
            _att_bytes, att_names = _cv_attachments()
            gen = _generate_smart(settings, profile, job, att_names)
            gen, repairs, checks = repair_application_draft(gen, profile, job, email,
                                                            _att_bytes, att_names, method="email")
            if quote:
                gen = {**gen, "subject": quote[:200]}
                checks = application_checklist(gen.get("subject", ""), gen.get("body", ""), gen.get("cover_letter", ""),
                                               profile, job, email, _att_bytes, att_names)
                if checklist_failures(checks):
                    gen, _more, checks = repair_application_draft(
                        gen, profile, job, email, _att_bytes, att_names, method="email")
                    repairs.extend(_more)
            fails = checklist_failures(checks)
            _send_ok = bool(auto_send and not fails)
            _status = "Prepared" if _send_ok else "Awaiting approval"
            db.execute("""UPDATE applications SET method='email', recipient=?, status=?,
                subject=?, body=?, cover_letter=?, attachments=?, origin=?, updated_at=? WHERE id=?""",
                (email, _status,
                 gen["subject"], gen["body"], gen["cover_letter"], json.dumps(att_names),
                 "cloud" if (auto_send or _cloud_mode()) else "local", db.now_iso(), a["id"]))
            art = db.GENERATED_DIR / f"{a['id']}.txt"
            try:
                art.write_text("Subject: " + gen["subject"] + "\nTo: " + email + "\n\n" + gen["body"]
                               + "\n\n--- COVER LETTER ---\n" + gen["cover_letter"]
                               + "\n\n--- CHECKLIST (" + checklist_summary(checks) + ") ---\n"
                               + "\n".join(("✓ " if c["ok"] else "✗ ") + c["item"]
                                           + (f" — {c['detail']}" if c.get("detail") else "")
                                           for c in checks) + "\n", encoding="utf-8")
                db.execute("UPDATE applications SET artifact_path=? WHERE id=?", (str(art), a["id"]))
            except Exception:
                pass
            db.execute("DELETE FROM handoffs WHERE application_id=?", (a["id"],))
            db.add_event(a["id"], "Manual → Email converted",
                         f"Recheck found employer email {email} on the posting · checklist {checklist_summary(checks)} — "
                         + ("approved and queued to send by the cloud agent." if _send_ok
                            else ("auto-approval withheld by checklist; awaiting review." if auto_send
                                  else "draft regenerated and awaiting your approval (Approve sends immediately).")))
            if repairs:
                db.add_event(a["id"], "Checklist auto-corrected", "; ".join(repairs))
                db.log_activity("apply", "Checklist auto-corrected before sending",
                                f"{job.get('title','')} at {job.get('company','')} — {'; '.join(repairs)}")
            if fails:
                db.add_event(a["id"], "Checklist failed", "; ".join(fails))
                db.log_activity("apply", "Pre-approval checklist failed (converted handoff)",
                                f"{job.get('title','')} at {job.get('company','')} — {'; '.join(fails[:5])}")
            converted += 1
            if _send_ok:
                self.enqueue_send(a["id"])
                queued += 1
            elif auto_send:
                blocked += 1
        db.log_activity("apply", "Manual queue rechecked",
                        f"{converted} converted to email drafts"
                        + (f" ({queued} approved + queued to send now)" if auto_send else "")
                        + (f", {blocked} blocked by the unattended gate" if auto_send else "")
                        + f", {expired} expired (deadline passed), {closed_no_email} closed (no employer email), {still} remain manual handoffs.")
        return {"ok": True, "converted": converted, "queued": queued, "blocked": blocked,
                "expired": expired, "closed_no_email": closed_no_email, "handoffs_closed": closed_no_email,
                "still_manual": still, "checked": len(apps)}

    # -- cloud per-run production safety net ------------------------------------
    # A scheduled run that fetches only ineligible/no-email listings would
    # otherwise produce nothing, while gate-passing jobs discovered by earlier
    # runs sit stored forever (runs only score jobs fetched in that run). The
    # drain below revisits that stored backlog through the SAME unattended
    # gates; the fallback draft guarantees the run still produces one reviewed
    # application when no gate-passing backlog exists. Nothing is ever sent
    # unattended outside the existing gates/dedupe/checklist.

    def _backlog_candidates(self, fresh_only=True, limit=300):
        """Stored jobs with a usable employer email and no application yet,
        best stored match first. fresh_only=True drops terminal states and
        jobs still inside a reviewed/no-email/seen cooldown (mirrors
        _job_fresh_skip for stored rows, whose own email must not count as
        'freshly listed')."""
        rows = db.rows("""SELECT j.*, COALESCE(m.score,0) AS _mscore
                          FROM jobs j LEFT JOIN matches m ON m.job_id=j.id
                          LEFT JOIN applications a ON a.job_id=j.id
                          WHERE a.id IS NULL AND COALESCE(j.apply_email,'')<>''
                          ORDER BY _mscore DESC, j.discovered_at DESC LIMIT ?""", (limit,))
        _terminal = {"applied", "closed", "expired", "discarded", "prepared", "manual"}
        _now = datetime.now(timezone.utc)
        out = []
        for j in rows:
            if (j.get("status") or "") == "discarded":
                continue
            if not _usable_board_email((j.get("apply_email") or "").strip()):
                continue
            st = (j.get("pipeline_state") or "active").strip().lower()
            if st in _terminal:
                continue
            if fresh_only and st in ("no_email", "seen", "reviewed"):
                nxt = _parse_utc(j.get("next_check_at") or "")
                if nxt and nxt > _now:
                    continue
            cl = (j.get("closing_at") or "")[:10]
            if cl and cl < _now.date().isoformat():
                continue
            out.append(j)
        return out

    def _backlog_drain(self, profile, settings):
        """Cloud only: after a 0-conversion scan, rescore stored backlog jobs
        (best first) through the normal _score_and_maybe_apply path — same
        threshold, requirements gate, AI review, dedupe and checklist — until
        one application is actually queued to send (bounded attempts/drafts).
        Returns {tried, created, queued}."""
        stats = {"tried": 0, "created": 0, "queued": 0}
        if not _cloud_mode():
            return stats
        for job in self._backlog_candidates(fresh_only=True):
            if stats["queued"] >= 1 or stats["created"] >= 3 or stats["tried"] >= 25:
                break
            stats["tried"] += 1
            self._pipe_inc("backlog_tried")
            try:
                res = self._score_and_maybe_apply(job["id"], profile, settings)
            except Exception as e:
                with self._pipe_lock:
                    self.pipeline["errors"].append(f"backlog-drain: {type(e).__name__}: {e}")
                continue
            app = (res or {}).get("_app") if res else None
            if not app:
                continue
            stats["created"] += 1
            self._pipe_inc("applications_created")
            self._pipe_inc("backlog_created")
            if app.get("method") == "manual":
                self._pipe_inc("handoffs")
            if res.get("_auto_approved"):
                self._pipe_inc("auto_approved")
            if res.get("_queued_send"):
                self.enqueue_send(app["id"])
                stats["queued"] += 1
        if stats["created"]:
            db.log_activity("apply",
                            f"Backlog drain: {stats['created']} application(s) from stored jobs ({stats['queued']} queued to send)",
                            f"Tried {stats['tried']} stored emailed job(s) after a 0-conversion scan — same unattended gates, no standards lowered.")
        return stats

    def _fallback_draft(self, profile):
        """Cloud only: if a run still produced nothing, prepare the single
        best stored emailed job that passes scoring hard constraints
        (eligible/review band, deadline open) as an Awaiting-approval draft.
        It is NEVER auto-approved or queued here — the user approves it in
        the UI, and only then can it send. Returns {created, ...}."""
        if not _cloud_mode():
            return {"created": 0}
        _tried = 0
        for job in self._backlog_candidates(fresh_only=False):
            if _tried >= 100:
                break
            _tried += 1
            job = _retitle_generic_job(job, profile)
            try:
                res = score_job(profile, job)
            except Exception:
                continue
            if res.get("recommendation") not in ("eligible", "review") or int(res.get("score") or 0) < 55:
                continue
            # Fallback drafts are for target roles only: an off-title job that
            # scraped into the review band on generic components (sales,
            # pharmacist, ...) is not worth the user's approval queue.
            if not discovery.hunt_title_match(profile, job) \
                    and int((res.get("components") or {}).get("role") or 0) < 9:
                continue
            # Internships/attachments: never a cloud fallback draft (v1.1.32) —
            # unattended runs skip them entirely, same as fresh discoveries.
            if _is_internship(job):
                continue
            try:
                app = prepare_application(job["id"], db.get_profile(), auto_approve=False)
            except Exception as e:
                with self._pipe_lock:
                    self.pipeline["errors"].append(f"fallback-draft: {type(e).__name__}: {e}")
                continue
            if not app or app.get("method") != "email":
                continue
            if not _usable_board_email((app.get("recipient") or "").strip()):
                continue
            self._pipe_inc("applications_created")
            self._pipe_inc("fallback_draft")
            _mark_fresh_state(job["id"], "prepared",
                              "fallback draft: run produced no sent application", 0)
            db.add_event(app["id"], "Fallback draft (cloud)",
                         "This run sent no application through the unattended gate, so the best eligible emailed job was prepared as a draft for your approval. It was NOT sent unattended.")
            db.log_activity("apply",
                            f"Fallback draft prepared: {job.get('title','')} at {job.get('company','')}",
                            f"Score {res.get('score')} — awaiting your approval (not sent).")
            return {"created": 1, "job_id": job["id"], "title": job.get("title", ""),
                    "score": res.get("score")}
        return {"created": 0}

    def recheck_failed_applications(self, profile, settings, limit=100):
        """Cloud only: re-check FAILED/SKIPPED applications so no eligible
        application stays failed because of a since-fixed gate. System-
        discarded drafts (status 'Failed / expired' with a sweep 'Discarded —
        not applicable' event — never user-set statuses or duplicate-closed
        drafts) and no-application jobs skipped/closed for soft or generic
        reasons are re-evaluated against TODAY's profile and gates (finance-
        cluster skill coverage, investment-analyst hunt phrase, generic-title
        retitling). Qualifying drafts are restored to 'Awaiting approval'
        and the normal awaiting sweep then gates, repairs, auto-approves and
        sends them through the regular send process in this same run;
        qualifying skipped jobs are reset to active for the normal
        score/prepare/backlog path. A profile+policy fingerprint recorded on
        each rechecked application/job stops re-evaluation loops: unchanged
        profile/policy -> checked once; any profile edit or policy bump ->
        checked again."""
        stats = {"checked": 0, "resurrected": 0, "jobs_reset": 0,
                 "already_rechecked": 0, "not_qualifying": 0}
        if not _cloud_mode():
            return stats
        threshold = int(settings.get("match_threshold") or profile.get("match_threshold") or 55)
        _fp = _RECHECK_POLICY + ":" + _profile_fingerprint(profile)
        # -- 1) system-discarded failed email drafts -------------------------
        try:
            rows = db.rows("""SELECT a.id AS app_id, a.job_id AS job_id, a.recipient
                              FROM applications a JOIN jobs j ON j.id=a.job_id
                              WHERE a.status='Failed / expired' AND a.method='email'
                                AND COALESCE(j.status,'')<>'discarded'
                                AND (COALESCE(j.closing_at,'')='' OR j.closing_at>=date('now'))
                                AND EXISTS (SELECT 1 FROM app_events e
                                            WHERE e.application_id=a.id
                                              AND e.event='Discarded — not applicable')
                                AND NOT EXISTS (SELECT 1 FROM applications s
                                                WHERE s.job_id=j.id AND s.status='Submitted')
                                AND NOT EXISTS (SELECT 1 FROM app_events e2
                                                WHERE e2.application_id=a.id
                                                  AND e2.event='Eligibility recheck'
                                                  AND e2.detail LIKE ?)
                              ORDER BY a.updated_at ASC LIMIT ?""", ("%" + _fp + "%", int(limit)))
        except Exception:
            rows = []
        for _r in rows or []:
            stats["checked"] += 1
            self._pipe_inc("recheck_checked")
            _aid, _jid = _r["app_id"], _r["job_id"]
            if db.row("""SELECT 1 FROM app_events WHERE application_id=? AND event='Eligibility recheck'
                         AND detail LIKE ? LIMIT 1""", (_aid, "%" + _fp + "%")):
                stats["already_rechecked"] += 1
                continue
            app = db.row("SELECT * FROM applications WHERE id=?", (_aid,))
            job = db.row("SELECT * FROM jobs WHERE id=?", (_jid,))
            if not app or not job or app.get("status") != 'Failed / expired':
                continue
            job = _retitle_generic_job(job, profile)
            _why = ""
            try:
                res = score_job(profile, job)
            except Exception:
                res = None
            if not res or res.get("recommendation") not in ("eligible", "review") \
                    or int(res.get("score") or 0) < threshold:
                _why = f"score {res.get('score') if res else '?'} ({res.get('band') if res else 'unscorable'}) below threshold {threshold} or not eligible"
            elif not _usable_board_email((app.get("recipient") or job.get("apply_email") or "").strip()):
                _why = "no usable employer-listed email recipient"
            else:
                _met, _reasons = _cloud_requirements_met(job, res, profile)
                if not _met:
                    _soft = _soft_gate_reasons(_reasons)
                    if not (_soft and len(_soft) == len(_reasons)):
                        _why = "; ".join(_reasons[:3])
                    # soft-only: resurrect anyway — the awaiting sweep's AI
                    # gate judge decides (approve -> send, exclude -> discard).
            if _why:
                stats["not_qualifying"] += 1
                db.add_event(_aid, "Eligibility recheck",
                             f"[{_fp}] Re-checked after failure: still not qualifying ({_why}). "
                             f"Left failed; re-checked again only if profile/policy changes.")
                continue
            db.execute("UPDATE applications SET status='Awaiting approval', updated_at=? "
                       "WHERE id=? AND status='Failed / expired'",
                       (db.now_iso(), _aid))
            _mark_fresh_state(_jid, "prepared", "eligibility recheck", 0)
            db.add_event(_aid, "Eligibility recheck",
                         f"[{_fp}] Previously failed draft now qualifies (score "
                         f"{res.get('score')}, '{job.get('title','')}' at {job.get('company','')}). "
                         f"Restored to Awaiting approval — the normal sweep re-gates, "
                         f"repairs and sends it this run if it still passes.")
            stats["resurrected"] += 1
            self._pipe_inc("recheck_resurrected")
        # -- 2) skipped jobs with no application (soft/generic gate skips) ---
        try:
            _sjobs = db.rows("""SELECT j.id, j.title, j.company, j.apply_email FROM jobs j
                                LEFT JOIN applications a ON a.job_id=j.id
                                WHERE a.id IS NULL AND j.pipeline_state IN ('closed','reviewed')
                                  AND (j.state_reason LIKE 'skills coverage%'
                                       OR j.state_reason LIKE 'title does not match%'
                                       OR j.state_reason LIKE '%generic%')
                                  AND COALESCE(j.status,'')<>'discarded'
                                  AND (COALESCE(j.closing_at,'')='' OR j.closing_at>=date('now'))
                                ORDER BY j.discovered_at DESC LIMIT ?""", (int(limit),))
        except Exception:
            _sjobs = []
        for _j in _sjobs or []:
            if not _usable_board_email((_j.get("apply_email") or "").strip()):
                continue
            _key = "eligibility-recheck:" + (db.dedupe_key(_j) or _j["id"])
            _seen = discovery._hunt_state_get(_key, {}) or {}
            if isinstance(_seen, dict) and _seen.get("fp") == _fp:
                stats["already_rechecked"] += 1
                continue
            discovery._hunt_state_set(_key, {"fp": _fp, "checked_at": db.now_iso()})
            _mark_fresh_state(_j["id"], "active",
                              "eligibility recheck: restored after soft/generic skip", 0)
            stats["jobs_reset"] += 1
            self._pipe_inc("recheck_jobs_reset")
        if stats["resurrected"] or stats["jobs_reset"]:
            db.log_activity("apply",
                            f"Eligibility recheck: {stats['resurrected']} failed draft(s) restored, "
                            f"{stats['jobs_reset']} skipped job(s) reset",
                            f"Checked {stats['checked']} failed draft(s) against today's gates "
                            f"(threshold {threshold}); restored drafts go through the normal "
                            f"sweep gates and send process.")
        return stats

    def _approve_awaiting_drafts(self, profile, settings, limit=100):
        """Cloud only: re-check Awaiting-approval email drafts (prepared
        locally in Manual/Hybrid review mode, or by an earlier fallback)
        against the full unattended checks — score/threshold, seniority/
        experience/skills/title/education gate, AI review (review band),
        the pre-send checklist (with repair), duplicate-sent guards and
        deadline. Passers are auto-approved (origin=cloud), queued to send,
        and counted as this run's production; duplicates of already-sent
        positions are closed as applied. Drafts that are not applicable
        (gate/threshold/AI failures, unusable recipient, expired, or content
        still failing after repair+regeneration) are DISCARDed — closed with
        EXCEPTION: soft-only failures (skills coverage / title wording) go to
        the AI gate judge — approve falls through to auto-send, exclude
        discards on the AI's reason, unavailable/inconclusive stays awaiting
        for the next run's retry; jobs once closed for soft reasons alone are
        reopened once for that AI recheck.
        the reason recorded and the job marked closed — so the awaiting
        queue only holds actionable drafts. CV-only failures stay awaiting
        (fixable by uploading the CV). Nothing sends on checklist alone.
        Internship/attachment drafts are never auto-approved by this sweep
        (v1.1.32) — they stay Awaiting for the user's own approval."""
        stats = {"checked": 0, "approved": 0, "queued": 0, "blocked": 0, "closed_dup": 0, "discarded": 0}
        if not _cloud_mode():
            return stats
        threshold = int(settings.get("match_threshold") or profile.get("match_threshold") or 55)
        att_bytes, att_names = _cv_attachments()
        # Recovery: jobs closed ONLY by soft gate reasons (skills coverage /
        # title wording) get one AI-judge recheck — the fixed denominator
        # excludes alternate-track/email skills, and the judge below decides
        # approve/exclude. The NOT EXISTS guard on the reopen event stops a
        # reopen->rediscard loop across runs. Drafts return to Awaiting
        # approval so the loop below re-gates them this same run.
        try:
            _reopen = db.rows("""SELECT j.id AS job_id, a.id AS app_id FROM jobs j
                 JOIN applications a ON a.job_id=j.id
                 WHERE j.pipeline_state='closed'
                   AND (j.state_reason LIKE 'skills coverage%'
                        OR j.state_reason LIKE 'title does not match%')
                   AND a.status='Failed / expired' AND a.method='email'
                   AND (COALESCE(j.closing_at,'')='' OR j.closing_at>=date('now'))
                   AND NOT EXISTS (SELECT 1 FROM applications s
                                    WHERE s.job_id=j.id AND s.status='Submitted')
                   AND NOT EXISTS (SELECT 1 FROM app_events e
                                    WHERE e.application_id=a.id
                                      AND e.event='Reopened — AI gate recheck')
                 LIMIT 50""")
        except Exception:
            _reopen = []
        for _rr in _reopen or []:
            db.execute("UPDATE applications SET status='Awaiting approval', updated_at=? "
                       "WHERE id=? AND status='Failed / expired'",
                       (db.now_iso(), _rr["app_id"]))
            _mark_fresh_state(_rr["job_id"], "prepared",
                              "reopened: AI gate recheck", 0)
            db.add_event(_rr["app_id"], "Reopened — AI gate recheck",
                         "This draft was discarded only for soft gate reasons "
                         "(skills coverage / title wording). Restored to awaiting "
                         "approval for an AI gate-judge recheck — not sent yet.")
        rows = db.rows("SELECT id, job_id FROM applications WHERE status='Awaiting approval' "
                       "AND method='email' ORDER BY created_at ASC LIMIT ?", (int(limit),))
        for _r in rows:
            stats["checked"] += 1
            self._pipe_inc("awaiting_checked")
            app = db.row("SELECT * FROM applications WHERE id=?", (_r["id"],))
            if not app or app.get("status") != "Awaiting approval":
                continue
            job = db.row("SELECT * FROM jobs WHERE id=?", (app["job_id"],))
            def _discard(reason, _job_state="closed"):
                db.execute("UPDATE applications SET status='Failed / expired', updated_at=? WHERE id=?",
                           (db.now_iso(), app["id"]))
                db.execute("UPDATE handoffs SET status='closed', remaining=? "
                           "WHERE application_id=? AND COALESCE(status,'pending')='pending'",
                           (f"Discarded by cloud sweep: {reason}", app["id"]))
                db.add_event(app["id"], "Discarded — not applicable",
                             f"Cloud sweep discarded this draft: {reason}. It was not sent.")
                if job is not None and _job_state:
                    _mark_fresh_state(job["id"], _job_state, str(reason)[:200], 0)
                stats["discarded"] += 1
                self._pipe_inc("awaiting_discarded")
            if not job:
                _discard("job no longer exists", _job_state=None)
                continue
            if (job.get("status") or "") == "discarded":
                _discard("job was discarded by the user")
                continue
            _now_s = datetime.now(timezone.utc)
            _cl = (job.get("closing_at") or "")[:10]
            if _cl and _cl < _now_s.date().isoformat():
                _discard(f"posting deadline {_cl} has passed")
                continue
            recipient = _usable_board_email((app.get("recipient") or "").strip())
            if not recipient:
                _discard("no usable employer-listed email")
                continue
            _dup = _find_sent_duplicate(recipient, job.get("title") or "",
                                         location=(job.get("location") or ""),
                                         exclude_app_id=app["id"], exclude_job_id=job["id"])
            if not _dup:
                _dup = _find_sent_duplicate_by_company(job.get("company") or "", job.get("title") or "",
                                                        location=(job.get("location") or ""),
                                                        exclude_app_id=app["id"])
            if _dup:
                db.execute("UPDATE applications SET status='Failed / expired', updated_at=? WHERE id=?",
                           (db.now_iso(), app["id"]))
                db.add_event(app["id"], "Closed — already sent",
                             f"Cloud sweep closed this duplicate draft: same position already sent "
                             f"(application {_dup.get('id','')}).")
                _mark_fresh_state(job["id"], "applied",
                                  f"same position already sent (application {_dup.get('id','')})", 0)
                stats["closed_dup"] += 1
                continue
            _old_title = job.get("title") or ""
            job = _retitle_generic_job(job, profile)
            _retitled = bool((job.get("title") or "") != _old_title)
            if _is_internship(job):
                # Internships/attachments are never unattended-auto-approved
                # (v1.1.32): keep the draft Awaiting for the user's own
                # decision — not discarded, not sent by the cloud sweep.
                self._pipe_inc("cloud_skipped_internship")
                _append_match_note(job["id"], "Internship/attachment — skipped by cloud auto-approve sweep (draft left awaiting your approval)")
                stats["blocked"] += 1
                continue
            try:
                res = score_job(profile, job)
            except Exception:
                stats["blocked"] += 1
                continue
            _eligible = res.get("recommendation") == "eligible" or res.get("recommendation") == "review"
            if not _eligible or int(res.get("score") or 0) < threshold:
                _discard(f"score {res.get('score')} ({res.get('band')}) below cloud threshold {threshold} or not eligible")
                continue
            _met, _reasons = _cloud_requirements_met(job, res, profile)
            _jv = None
            if not _met:
                # Soft-only failures (skills-coverage % / title wording) go to
                # the AI gate judge instead of manual limbo: approve -> falls
                # through to checklist/auto-send below; exclude -> discarded
                # on the AI's stated reason; unavailable/inconclusive -> kept
                # awaiting for the next run's retry (never discarded on a
                # keyword denominator alone). Hard reasons always discard.
                _soft = _soft_gate_reasons(_reasons)
                _soft_only = bool(_soft) and len(_soft) == len(_reasons)
                _jv, _jnote = (None, "")
                if _soft_only:
                    _jv, _jnote = _ai_soft_gate_judge(settings, profile, job, res, _reasons)
                if _jv == "approve":
                    _append_match_note(job["id"], _jnote + " — soft gate overridden for unattended send")
                    db.add_event(app["id"], "AI gate judge approved",
                                 _jnote + f" Deterministic soft reasons overridden: "
                                 f"{'; '.join(_reasons[:3])}. Remaining hard checks "
                                 f"(scope/years/education), the pre-send AI scan "
                                 f"and the checklist still apply before sending.")
                elif _jv == "exclude":
                    _discard(f"AI gate judge excluded ({_jnote}); deterministic "
                             f"reasons: {'; '.join(_reasons[:2])}")
                    continue
                elif _soft_only:
                    _append_match_note(job["id"], "Cloud gate: " + "; ".join(_reasons[:2])
                                       + " — AI judge unavailable/inconclusive, kept awaiting retry (not discarded)")
                    stats["blocked"] += 1
                    continue
                else:
                    _discard("; ".join(_reasons[:3]) or "requirements gate not met")
                    continue
            # Required pre-send AI scan (when a Matching Agent is configured):
            # the judge reads the FULL posting against the confirmed facts —
            # deterministic roots/keywords alone never approve a cloud send.
            # Confident exclude -> discard on the AI's reason; inconclusive/
            # unavailable -> keep awaiting for the next run's retry.
            if llm.configured_for(settings, "matching"):
                _sv, _snote = _ai_scan_verdict(settings, profile, job, res,
                                               _reasons if not _met else ())
                if _sv == "exclude":
                    _append_match_note(job["id"], _snote)
                    _discard(f"AI pre-send scan excluded ({_snote})")
                    continue
                if _sv != "approve":
                    _append_match_note(job["id"], _snote + " — AI pre-send scan inconclusive, kept awaiting retry (not discarded)")
                    stats["blocked"] += 1
                    continue
                if _jv != "approve":
                    _append_match_note(job["id"], _snote + " — AI pre-send scan approved")
            _gen = {"subject": app.get("subject") or "", "body": app.get("body") or "",
                    "cover_letter": app.get("cover_letter") or ""}
            _retitle_repairs = []
            if _retitled:
                # The stored draft was written against the old vague title
                # (subject/body may say e.g. "Ongoing Recruitment"); regenerate
                # against the evidenced role and prefer it unless it is worse.
                try:
                    _rg = _generate_smart(settings, profile,
                                          {**job, "apply_email": recipient}, att_names)
                    _rg, _rr, _rc = repair_application_draft(
                        _rg, profile, job, recipient, att_bytes, att_names,
                        method="email", duplicate_ok=True)
                    _ec = application_checklist(
                        _gen["subject"], _gen["body"], _gen["cover_letter"], profile, job,
                        recipient, att_bytes, att_names, method="email", duplicate_ok=True)
                    if len(checklist_failures(_rc)) <= len(checklist_failures(_ec)):
                        _gen = _rg
                        _retitle_repairs = [f"regenerated after retitle to '{job.get('title')}'"] + list(_rr)
                except Exception:
                    pass
            # Correct before deciding: repair in place first; if still failing,
            # regenerate the whole draft from the confirmed profile (AI when
            # configured, else local template) and repair that. Keep whichever
            # version passes — or fails fewest checklist items — and persist
            # improvements even when still blocked, so the next run starts
            # from the best draft instead of re-bouncing the same text.
            _checks0 = application_checklist(
                _gen["subject"], _gen["body"], _gen["cover_letter"], profile, job,
                recipient, att_bytes, att_names, method="email", duplicate_ok=True)
            _best = (_gen, list(_retitle_repairs), _checks0)
            if checklist_failures(_checks0):
                _f1, _r1, _c1 = repair_application_draft(
                    _gen, profile, job, recipient, att_bytes, att_names,
                    method="email", duplicate_ok=True)
                if len(checklist_failures(_c1)) < len(checklist_failures(_best[2])):
                    _best = (_f1, _r1, _c1)
                if checklist_failures(_best[2]):
                    _gen2 = _generate_smart(settings, profile,
                                             {**job, "apply_email": recipient}, att_names)
                    _f2, _r2, _c2 = repair_application_draft(
                        _gen2, profile, job, recipient, att_bytes, att_names,
                        method="email", duplicate_ok=True)
                    if len(checklist_failures(_c2)) < len(checklist_failures(_best[2])):
                        _best = (_f2, ["regenerated draft from profile"] + list(_r2), _c2)
            _fixed, _repairs, _checks = _best
            if checklist_failures(_checks):
                _fails_now = checklist_failures(_checks)
                if _repairs:
                    db.execute("UPDATE applications SET subject=?, body=?, cover_letter=?, "
                               "attachments=?, updated_at=? WHERE id=?",
                               (_fixed["subject"], _fixed["body"], _fixed["cover_letter"],
                                json.dumps(att_names), db.now_iso(), app["id"]))
                    db.add_event(app["id"], "Cloud repaired draft — still awaiting",
                                 f"Repairs: {'; '.join(_repairs)}. Remaining: "
                                 f"{'; '.join(_fails_now[:3])}.")
                if all(f.startswith("CV/Resume is attached") for f in _fails_now):
                    # Only the CV attachment is missing — keep awaiting so
                    # uploading/seeding a readable CV can unblock it.
                    stats["blocked"] += 1
                else:
                    _discard(f"draft could not be corrected to pass the checklist "
                             f"({'; '.join(_fails_now[:2])})"
                             + (f"; repairs attempted: {'; '.join(_repairs)}" if _repairs else ""))
                continue
            db.execute("""UPDATE applications SET status='Prepared', origin='cloud',
                          subject=?, body=?, cover_letter=?, attachments=?, updated_at=? WHERE id=?""",
                       (_fixed["subject"], _fixed["body"], _fixed["cover_letter"],
                        json.dumps(att_names), db.now_iso(), app["id"]))
            _mark_fresh_state(job["id"], "prepared", "cloud approved awaiting draft", 0)
            db.add_event(app["id"], "Cloud auto-approved",
                         f"Re-checked by cloud schedule (score {res.get('score')}, checklist "
                         f"{checklist_summary(_checks)}) and queued to send."
                         + (f" Repairs: {'; '.join(_repairs)}." if _repairs else ""))
            db.log_activity("apply",
                            f"Cloud approved awaiting draft: {job.get('title','')} at {job.get('company','')}",
                            f"Score {res.get('score')} ({res.get('band')}) — queued to send unattended.")
            self.enqueue_send(app["id"])
            stats["approved"] += 1
            stats["queued"] += 1
            self._pipe_inc("awaiting_approved")
            self._pipe_inc("auto_approved")
        if stats["approved"] or stats["closed_dup"]:
            db.log_activity("apply",
                            f"Cloud awaiting sweep: {stats['approved']} approved ({stats['queued']} queued), "
                            f"{stats['closed_dup']} duplicates closed",
                            f"Checked {stats['checked']} awaiting draft(s); {stats['blocked']} left awaiting.")
        return stats

    def send_pending(self, limit=25):
        """Send already-approved email drafts (status Prepared) right now.
        Awaiting-approval drafts are deliberately NOT auto-sent."""
        rows = db.rows("""SELECT id, recipient, subject FROM applications
                          WHERE status='Prepared' AND method='email' AND recipient<>''
                          ORDER BY prepared_at ASC LIMIT ?""", (limit,))
        sent = failed = 0
        for r in rows:
            ok, detail = submit_application(r["id"])
            if ok: sent += 1
            else: failed += 1
        if rows:
            db.log_activity("email", f"Pending send sweep: {sent} sent, {failed} not sent",
                            f"Checked {len(rows)} approved draft(s).")
        return {"ok": True, "sent": sent, "failed": failed, "checked": len(rows)}

    def correct_failed_sends(self, limit=50):
        """Self-repair already-sent applications whose delivered email failed
        the checklist (old signature-only bodies, clipped text, missing CV):
        rebuild/correct from the profile + current vault CV and resend once.
        A marker event prevents repeat sends, and at most one corrected resend
        is allowed per recipient + position; cover-letter-only failures don't
        trigger a resend because the employer already received the full email."""
        with _SEND_LOCK:
            return self._correct_failed_sends_locked(limit=limit)

    def _correct_failed_sends_locked(self, limit=50):
        settings = db.get_settings(); profile = db.get_profile(); profile["cv_text"] = db.get_cv_text()
        att_bytes, att_names = _cv_attachments()
        rows = db.rows("""SELECT * FROM applications a
                          WHERE a.method='email' AND a.status='Submitted' AND a.origin='cloud'
                            AND NOT EXISTS (SELECT 1 FROM app_events e
                                            WHERE e.application_id=a.id
                                              AND e.event IN ('Corrected resend sent', 'Duplicate resend skipped'))
                          ORDER BY a.updated_at ASC LIMIT ?""", (limit,))
        checked = resent = blocked = failed = duplicate_blocked = 0
        missing = mailer.smtp_missing(settings)
        has_cv_doc = db.has_cv_document()
        for a in rows:
            job = db.row("SELECT * FROM jobs WHERE id=?", (a["job_id"],))
            if not job: continue
            job = _retitle_generic_job(job, profile)
            recipient = (a.get("recipient") or "").strip()
            if not _usable_board_email(recipient):
                continue
            # Only ONE corrected resend per recipient + position, even when
            # the same role was originally emailed via two different boards.
            _dup_resend = _find_corrected_resend(recipient, job.get("title") or "",
                                                 location=(job.get("location") or ""), exclude_app_id=a["id"])
            if _dup_resend:
                duplicate_blocked += 1
                db.add_event(a["id"], "Duplicate resend skipped",
                             f"Position '{job.get('title','')}' was already corrected-resent to {recipient} "
                             f"for application {_dup_resend.get('id','')} - not sending another duplicate")
                db.log_activity("email", "Duplicate resend blocked",
                                f"{job.get('title','')} at {job.get('company','')}  {recipient} "
                                f"(already resent for same position)")
                continue
            try: stored_atts = json.loads(a.get("attachments") or "[]")
            except Exception: stored_atts = []
            sent_att_bytes = att_bytes if stored_atts else ()
            checks = application_checklist(a.get("subject", ""), a.get("body", ""), a.get("cover_letter", ""),
                                           profile, job, recipient, sent_att_bytes, stored_atts,
                                           app_id=a["id"], job_id=a.get("job_id") or "", duplicate_ok=True)
            if not checklist_failures(checks):
                continue
            non_cover = [c for c in checks if not c["ok"] and not c["item"].startswith("Cover letter")]
            if not non_cover:
                continue  # delivered email itself was complete (cover letter isn't attached)
            # Portfolio-only misses never justify a second email: the link
            # requirement is retroactive for sends that passed when no
            # portfolio_url was configured, and a duplicate-looking resend
            # reads as spam to employers. Material defects (missing CV,
            # broken/placeholder body) still resend below.
            if all(c["item"].startswith("Portfolio link") for c in non_cover):
                continue
            checked += 1
            if missing or ((not att_bytes) and has_cv_doc):
                blocked += 1
                continue
            fixed, repairs, _ = repair_application_draft(
                {"subject": a.get("subject", ""), "body": a.get("body", ""),
                 "cover_letter": a.get("cover_letter", "")},
                profile, job, recipient, att_bytes, att_names, method="email", duplicate_ok=True)
            fixed_body = _add_correction_note(fixed["body"], bool(att_bytes and att_names))
            final = {"recipient": recipient, "subject": fixed["subject"], "body": fixed_body,
                     "cover_letter": fixed["cover_letter"]}
            final_checks = application_checklist(final["subject"], final["body"], final["cover_letter"],
                                                 profile, job, recipient, att_bytes, att_names,
                                                 app_id=a["id"], job_id=a.get("job_id") or "", duplicate_ok=True)
            if checklist_failures(final_checks):
                blocked += 1
                continue
            try:
                ref = mailer.send_email(settings, profile, final, att_bytes)
            except Exception as e:
                failed += 1
                db.add_event(a["id"], "Corrected resend failed",
                             f"To {recipient}: {type(e).__name__}: {e}")
                db.log_activity("email", "Corrected resend failed",
                                f"{job.get('title','')} at {job.get('company','')} → {recipient} — {e}")
                continue
            ts = db.now_iso()
            db.execute("""UPDATE applications SET subject=?, body=?, cover_letter=?, attachments=?,
                          provider_ref=?, submitted_at=?, updated_at=? WHERE id=?""",
                       (final["subject"], final["body"], final["cover_letter"], json.dumps(att_names),
                        ref, ts, ts, a["id"]))
            why = "; ".join(repairs) if repairs else "rebuilt complete email and attached current CV"
            db.add_event(a["id"], "Corrected resend sent",
                         f"To {recipient} · ref {ref} · attachments: {', '.join(att_names) or 'none'} "
                         f"· auto-corrected: {why}")
            db.log_activity("email", "Corrected application resent",
                            f"{job.get('title','')} at {job.get('company','')} → {recipient} · {why}")
            resent += 1
        if resent or failed or duplicate_blocked or (blocked and not missing):
            db.log_activity("email", "Corrected resend sweep",
                            f"{resent} resent, {failed} failed, {duplicate_blocked} duplicate resend(s) blocked, "
                            f"{blocked} still blocked (of {checked} flagged)")
        return {"ok": True, "checked": checked, "resent": resent, "blocked": blocked,
                "duplicate_blocked": duplicate_blocked,
                "failed": failed, "smtp_missing": bool(missing)}

    def rediscover(self):
        """Wipe the previously discovered pool for a fresh scan. Jobs already
        applied to (applications/handoffs exist) and everything else —
        applications, documents, messages, profile — are kept untouched."""
        if self.scanning:
            return {"ok": False, "detail": "a scan is already running — wait for it to finish, then rediscover"}
        _keep = ("SELECT job_id FROM applications UNION SELECT job_id FROM handoffs")
        # Only THIS workspace's pool is wiped — another profile's discovered
        # jobs/matches must survive this profile's rediscovery.
        _jf2, _ja2 = db.profile_scope("profile_id", "")
        _mf2, _ma2 = db.profile_scope("profile_id", "")
        _before_jobs = db.row(f"SELECT COUNT(*) c FROM jobs WHERE ({_jf2})", _ja2)["c"]
        _before_matches = db.row(f"SELECT COUNT(*) c FROM matches WHERE ({_mf2})", _ma2)["c"]
        _kept = db.row(f"SELECT COUNT(*) c FROM jobs WHERE ({_jf2}) AND id IN ({_keep})", _ja2)["c"]
        # Discarded tombstones survive rediscovery too — otherwise the next
        # scan would resurrect listings the user explicitly threw away.
        db.execute(f"DELETE FROM matches WHERE ({_mf2}) AND job_id NOT IN ({_keep}) AND job_id NOT IN (SELECT id FROM jobs WHERE status='discarded')", _ma2)
        db.execute(f"DELETE FROM jobs WHERE ({_jf2}) AND id NOT IN ({_keep}) AND COALESCE(status,'') <> 'discarded'", _ja2)
        _removed_jobs = _before_jobs - db.row(f"SELECT COUNT(*) c FROM jobs WHERE ({_jf2})", _ja2)["c"]
        _removed_matches = _before_matches - db.row(f"SELECT COUNT(*) c FROM matches WHERE ({_mf2})", _ma2)["c"]
        db.log_activity("agent", "Rediscover: found pool wiped",
                        f"Removed {_removed_jobs} job(s) and {_removed_matches} match(es); kept {_kept} applied job(s) plus all applications, handoffs and documents. Fresh scan started.")
        return {"ok": True, "removed_jobs": _removed_jobs, "removed_matches": _removed_matches, "kept_jobs": _kept}

    # -- one scan cycle: pipelined bucket --------------------------------------
    # Fetchers fill the bucket while Matching/Generation workers convert jobs
    # to applications and the Email Agent sends approved ones — all at once,
    # like a bucket being filled as it's emptied.
    def scan_once(self, why="manual"):
        if not self._scan_lock.acquire(blocking=False):
            return {"ok": False, "detail": "scan already running"}
        # Generation captured now: a pause bumped after this point cancels this
        # scan cooperatively; a one-off manual scan started while paused
        # captures the post-pause generation and still runs to completion.
        _gen = self._scan_gen
        def _cancelled():
            return self._scan_gen != _gen
        # Mutual exclusion: on a desktop (non-server) run, never scan locally
        # while the GitHub cloud executor is active. Uses a FRESH GitHub read
        # (schedule + recent workflow runs), not the short cache, so a run that
        # was just queued cannot slip through.
        if not _cloud_mode():
            try:
                from . import cloudsync as _cs
                _detail = _cs.local_scan_block_reason()
                if _detail:
                    self.last_result = _detail
                    try:
                        db.log_activity("agent", "Local scan blocked (cloud executor active)", _detail)
                    except Exception:
                        pass
                    self._scan_lock.release()
                    return {"ok": False, "detail": _detail, "blocked_by_cloud": True}
            except Exception:
                pass  # state unknown (offline/no auth): don't block local work
        else:
            # Strict mutual exclusion for cloud mode too: a scheduled GitHub
            # Actions run must never share the data/targets with a local
            # desktop process invoking --headless-scan (JOBPILOT_CLOUD=1).
            try:
                from . import cloudsync as _cs
                _detail = _cs.cloud_mode_local_block_reason()
                if _detail:
                    self.last_result = _detail
                    self._scan_lock.release()
                    return {"ok": False, "detail": _detail, "blocked_by_local_cloud_guard": True}
            except Exception:
                pass
        self.scanning = True
        self._publish_local_executor(scanning=True)
        with self._pipe_lock:
            self.pipeline = self._fresh_pipeline(); self.pipeline["active"] = True
        run_id = db.new_id(); started = db.now_iso()
        db.execute("INSERT INTO agent_runs(id,started_at,status,mode,profile_id) VALUES(?,?,?,?,?)",
                   (run_id, started, "running", "cloud" if _cloud_mode() else "local", db.active_profile_id()))
        job_q = queue.Queue()
        try:
            if places.cache_stale(): places.refresh_async()
            settings = db.get_settings(); profile = db.get_profile(); profile["cv_text"] = db.get_cv_text()
            if _cloud_mode():
                _email_missing = mailer.smtp_missing(settings)
                if _email_missing:
                    with self._pipe_lock:
                        self.pipeline["errors"].append("email not configured (sends will be blocked): " + ", ".join(_email_missing))
                if not (profile.get("skills") or profile.get("target_titles") or profile.get("cv_text")):
                    with self._pipe_lock:
                        self.pipeline["errors"].append("profile/CV is empty (no matches will be eligible) — seed cloud data from this PC")
            # Daily source maintenance first (probe suspect current
            # sources: heal recovered ones, retire confirmed-dead ones),
            # then daily auto-discovery of new job sources (AI + catalogue,
            # live-validated, capped). Both write global settings so
            # changes reflect on every profile and in the cloud bundle,
            # and the updated source list applies from this very scan.
            try:
                if discovery.maintain_due(settings):
                    discovery.maintain_sources(settings)
                    settings = db.get_settings()
            except Exception:
                pass
            try:
                if discovery.auto_discover_due(settings):
                    discovery.auto_discover_sources(settings, profile)
                    settings = db.get_settings()
            except Exception:
                pass
            names = [s for s in (settings.get("sources") or "").split(",") if s.strip()]
            # Search mode changes the sources searched, not just scoring:
            #   Restricted/Local -> local boards only (skip global remote boards)
            #   International    -> global remote/company sources (skip country boards)
            # and the city selector narrows local/international batches below.
            _skip_note = ""
            _scope_mode = (profile.get("apply_scope") or "all").strip().lower()
            _beginner_on = str(settings.get("beginner_mode") or "").strip().lower() in ("true", "1", "yes", "on")
            _GLOBAL = {"remotive", "remoteok", "arbeitnow", "jobicy", "himalayas", "wwr"}
            if _scope_mode in ("restricted", "local"):
                _kept = [s for s in names if s.strip().lower() not in _GLOBAL]
                if len(_kept) != len(names):
                    _skip_note = (f"; skipped {len(names) - len(_kept)} global source(s) "
                                  f"in {_scope_mode.title()} mode")
                    names = _kept
            elif _scope_mode == "international":
                _kept = [s for s in names if s.strip().lower() not in _LOCAL_BOARDS]
                if len(_kept) != len(names):
                    _skip_note = (f"; skipped {len(names) - len(_kept)} local source(s) "
                                  f"in International mode")
                    names = _kept
            # Internship boards hunt only in Beginner mode (per-profile):
            # with it off they are not fetched at all this scan.
            names, _intern_dropped = _drop_internship_sources(names, _beginner_on)
            if _intern_dropped:
                _skip_note += (f"; skipped {_intern_dropped} internship source(s) "
                               f"(Beginner mode off)")
            # --- conversion workers (match -> maybe prepare/approve) ---
            def worker():
                while True:
                    item = job_q.get()
                    try:
                        if item is None: return
                        if _cancelled(): continue  # drain the bucket without scoring/sending
                        jid, count_new = item
                        if count_new: self._pipe_inc("new_jobs")
                        # Always (re)score, even when an application already
                        # exists, so profile/scope changes (e.g. switching to
                        # Restricted) update stale matches instead of leaving
                        # abroad jobs showing as matches. _score_and_maybe_apply
                        # itself guards against re-preparing an existing app.
                        if not count_new:
                            _sf, _sa = db.profile_scope("profile_id", "")
                            if db.row(f"SELECT id FROM applications WHERE job_id=? AND ({_sf})", [jid] + list(_sa)):
                                self._pipe_inc("duplicates_skipped")
                        res = self._score_and_maybe_apply(jid, profile, settings)
                        self._pipe_inc("scored")
                        app = (res or {}).get("_app") if res else None
                        if app:
                            self._pipe_inc("applications_created")
                            if app.get("method") == "manual": self._pipe_inc("handoffs")
                            if res.get("_auto_approved"): self._pipe_inc("auto_approved")
                            if res.get("_queued_send"): self.enqueue_send(app["id"])
                    except Exception as e:
                        _loc = ""
                        try:
                            _tb = traceback.extract_tb(e.__traceback__)
                            if _tb:
                                _f = _tb[-1]
                                _loc = f" ({Path(_f.filename).name}:{_f.lineno} in {_f.name})"
                        except Exception:
                            pass
                        with self._pipe_lock:
                            self.pipeline["errors"].append(
                                f"worker: {type(e).__name__}: {e}{_loc}"[:500])
                    finally:
                        with self._pipe_lock: self.pipeline["in_bucket"] = max(0, self.pipeline["in_bucket"] - 1)
                        job_q.task_done()
            workers = [threading.Thread(target=worker, daemon=True, name=f"convert-{i}") for i in range(2)]
            for w in workers: w.start()
            # Global detail-enrichment deadline for this scan: producers run
            # in parallel, so per-source budgets must share one wall clock.
            # 20 minutes of enrichment leaves room inside the Actions scan
            # step's 35-minute hard stop for the post-producer sweeps, the
            # send drain and the always-run cloud save-back — and keeps a
            # typical run inside the 30-minute schedule interval, so the
            # concurrency queue never swallows a scheduled slot whole.
            self._enrich_deadline = time.time() + 1200
            # --- producers: one fetch thread per source, streaming into the bucket ---
            def produce(name):
                _key = name.strip().lower()
                _fetched = _emails = _new = _raw_fetched = 0
                try:
                    fn = discovery.FETCHERS.get(_key) or discovery._custom_fetcher(_key)
                    if not fn: return
                    if not _source_due(_key):
                        self._pipe_inc("source_deferred")
                        return
                    _limit = 300
                    batch = [j for j in fn()[:_limit] if (j.get("title") or "").strip()]
                    _raw_fetched = len(batch)  # honest health counts (pre-filter)
                    # Freshness: drop stale postings unless a stated deadline
                    # is still open (undated listings are kept).
                    _fresh = []
                    for j in batch:
                        if not discovery._job_is_fresh(j, 30):
                            self._pipe_inc("stale_skipped")
                        elif not discovery.job_matches_search(profile, j, source=_key):
                            self._pipe_inc("search_skipped")
                        elif _beginner_on and not discovery.is_beginner_job(j):
                            self._pipe_inc("beginner_skipped")
                        elif not _cloud_mode() and not _profile_relevant(profile, j):
                            # Local scans hunt the ACTIVE profile only. Cloud
                            # runs are main-bundle-only by construction and
                            # deliberately widen email enrichment to every
                            # fresh listing, so they keep the old reach.
                            self._pipe_inc("profile_skipped")
                            _own = db.row("SELECT id FROM jobs WHERE dedupe_key=? AND (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main'))",
                                          (db.dedupe_key(j), db._active_pid_fast(), db._active_pid_fast()))
                            if _own:
                                _auto_discard_unrelated(_own["id"],
                                    f"auto-discarded from discovery: outside {(profile.get('full_name') or 'active profile')} target roles")
                        else:
                            _fresh.append(j)
                            # Recency buckets (24h / 7d / 30d) for reporting;
                            # undated or open-deadline older postings land in
                            # fresh_undated (rank 3/4).
                            _rk = _published_rank(j)
                            self._pipe_inc({0: "fresh_24h", 1: "fresh_7d",
                                            2: "fresh_30d"}.get(_rk, "fresh_undated"))
                    if _key == "careers":
                        try:
                            _cf = discovery._hunt_state_get("career_page_failures", {}) or {}
                            if _cf:
                                self._pipe_inc("career_page_failures", len(_cf))
                        except Exception:
                            pass
                    # Fresh-only gate: already-applied/expired/closed listings
                    # and listings inside a no-email/seen cooldown never reach
                    # enrichment or rescoring again this scan.
                    _fresh2 = []
                    for j in _fresh:
                        _skip, _st = _job_fresh_skip(j)
                        if _skip:
                            _ckey = {"applied": "fresh_skipped_applied",
                                     "expired": "fresh_skipped_expired",
                                     "closed": "fresh_skipped_closed",
                                     "discarded": "fresh_skipped_closed",
                                     "prepared": "fresh_skipped_applied",
                                     "manual": "fresh_skipped_closed",
                                     "no_email": "fresh_skipped_no_email"}.get(_skip, "fresh_skipped_seen")
                            self._pipe_inc(_ckey)
                        else:
                            _fresh2.append(j)
                    batch = _fresh2
                    # Scan-time employer-style learning: record how this
                    # scan's fresh listings are written, per employer.
                    for _sj in batch:
                        _record_employer_style(_sj, _listing_style_signals(_sj), count_listing=True)
                    # Freshest first: ≤24h, then ≤7d, then ≤30d, then older/
                    # undated (stable — fetcher order breaks ties). Conversion
                    # workers drain the queue in this order.
                    batch.sort(key=_published_rank)
                    _fetched = len(batch)
                    _enriched_idx = set()
                    if _cloud_mode() and batch:
                        # Cloud runs exist to SEND applications: pull ONLY
                        # listings with a usable LISTED application email.
                        # Search order: the listing itself, a previously
                        # stored employer email, then the posting's detail
                        # page. Fresh listings missing an email are detail-
                        # enriched (most relevant first)
                        # within a bounded time budget: fuller descriptions
                        # also improve scoring for borderline jobs. Results
                        # are cached 24h so later scans are cheap.
                        _need = []
                        for idx, j in enumerate(batch):
                            _em = _usable_board_email((j.get("apply_email") or "").strip())
                            if _em:
                                j["apply_email"] = _em
                                continue
                            _st = db.row("SELECT apply_email FROM jobs WHERE dedupe_key=? ORDER BY (profile_id=? OR ((profile_id='' OR profile_id IS NULL) AND ?='main')) DESC LIMIT 1",
                                           [db.dedupe_key(j), db._active_pid_fast(), db._active_pid_fast()]) or {}
                            _em = _usable_board_email((_st.get("apply_email") or "").strip())
                            if _em:
                                j["apply_email"] = _em
                                continue
                            _need.append(idx)
                        _enrich_remain = getattr(self, "_enrich_deadline", 0) - time.time()
                        if _need and _enrich_remain < 30:
                            _need = []  # scan-wide enrichment budget spent
                        if _need:
                            _need.sort(key=lambda i: (-discovery.hunt_relevance(profile, batch[i]),
                                                      _published_rank(batch[i])))
                            # Generic titles first (bounded): their detail page
                            # holds both the email and the real role title.
                            _need = _generic_enrichment_front(_need, batch)
                            # No top-N cap: the shared deadline bounds the work.
                            def _one(idx):
                                j = batch[idx]
                                # Title/company ride along so the detail gate
                                # can prioritise generic-titled fetches and
                                # the 24h detail cache (text included) is
                                # reused instead of refetching the same page
                                # every scan / from every duplicate source.
                                return idx, _detail_enrich({"id": "", "url": j.get("url", ""),
                                                            "title": j.get("title", ""),
                                                            "company": j.get("company", ""),
                                                            "source": j.get("source", ""),
                                                            "description": j.get("description", ""),
                                                            "apply_email": j.get("apply_email", ""),
                                                            "apply_url": j.get("apply_url", "")})
                            def _apply_enriched(idx, res):
                                try:
                                    _em2, _cl, _q, _txt, _fetched_d, _au2 = res
                                except Exception:
                                    return
                                if idx < 0 or idx >= len(batch):
                                    return
                                # A cache hit (fetched=False but text present)
                                # is fetch evidence too: the 24h detail cache
                                # stands in for a fresh page fetch.
                                if _fetched_d or _txt:
                                    _enriched_idx.add(idx)
                                _em2 = _usable_board_email((_em2 or "").strip())
                                if _em2:
                                    batch[idx]["apply_email"] = _em2
                                if _au2:
                                    batch[idx]["apply_url"] = _au2
                                if _txt:
                                    batch[idx]["_detail_text"] = _txt[:12000]
                                    batch[idx]["description"] = _prefer_detail_text(
                                        batch[idx].get("description") or "", _txt,
                                        batch[idx].get("title") or "")[:12000]
                                if _cl:
                                    batch[idx]["_closing"] = _cl
                                if _q:
                                    batch[idx]["_subject_quote"] = _q
                            _pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="detail")
                            try:
                                _futs = {_pool.submit(_one, i): i for i in _need}
                                try:
                                    _budget = max(30, min(600, int(_enrich_remain)))
                                    for _fut in as_completed(_futs, timeout=_budget):
                                        try:
                                            _ridx, _rres = _fut.result()
                                        except Exception:
                                            continue
                                        _apply_enriched(_ridx, _rres)
                                except Exception:
                                    pass  # time budget hit: remaining listings stay no-email this scan
                            finally:
                                _pool.shutdown(wait=False, cancel_futures=True)
                            # One in-scan retry for listings whose detail fetch
                            # failed/timed out: transient network blips heal
                            # within this run instead of waiting for the next.
                            _pending = [i for i in _need if i not in _enriched_idx
                                        and not _usable_board_email((batch[i].get("apply_email") or "").strip())]
                            _remain2 = getattr(self, "_enrich_deadline", 0) - time.time()
                            if _pending and _remain2 >= 30:
                                _pool2 = ThreadPoolExecutor(max_workers=6, thread_name_prefix="detail")
                                try:
                                    _futs2 = {_pool2.submit(_one, i): i for i in _pending}
                                    try:
                                        for _fut in as_completed(_futs2, timeout=max(30, min(600, int(_remain2)))):
                                            try:
                                                _ridx, _rres = _fut.result()
                                            except Exception:
                                                continue
                                            _apply_enriched(_ridx, _rres)
                                    except Exception:
                                        pass
                                finally:
                                    _pool2.shutdown(wait=False, cancel_futures=True)
                        # Employer-style outcome of detail enrichment:
                        # email only in detail vs form-only, per employer.
                        for _ei in _enriched_idx:
                            try:
                                _record_employer_style(
                                    batch[_ei],
                                    ("email_in_detail",) if _usable_board_email(
                                        (batch[_ei].get("apply_email") or "").strip())
                                    else ("form_only",))
                            except Exception:
                                pass
                    _form_on = formsubmit.enabled(settings)
                    for _bidx, j in enumerate(batch):
                        if _cancelled(): break  # paused mid-scan: stop fetching into the bucket
                        # Generic aggregator titles ("Vacancies", "Careers",
                        # "Submit CVs ...") get the specific role their
                        # enriched detail text evidences, before persist/scoring.
                        # The fetched detail text is retitle evidence even
                        # when it is shorter than the listing excerpt (the
                        # excerpt may be longer page chrome that evidences
                        # no role at all).
                        _dtxt = j.pop("_detail_text", "") or ""
                        j = _retitle_generic_job(
                            j, profile,
                            ((_dtxt + " " + (j.get("description") or "")) if _dtxt else None))
                        batch[_bidx] = j
                        if _cloud_mode() and not _form_on:
                            _em = _usable_board_email((j.get("apply_email") or "").strip())
                            if not _em:
                                self._pipe_inc("cloud_skipped_no_email")
                                if _bidx in _enriched_idx:
                                    # Persist detail-checked no-email listings (with
                                    # the enriched description) under a 72h cooldown
                                    # instead of dropping them pre-database and
                                    # re-enriching the same posting every run.
                                    try:
                                        _jid2, _isnew2 = db.upsert_job(j)
                                        _row2 = db.row("SELECT apply_email FROM jobs WHERE id=?", (_jid2,)) or {}
                                        if not _usable_board_email((_row2.get("apply_email") or "").strip()):
                                            _mark_fresh_state(_jid2, "no_email",
                                                              "detail page lists no employer email", 72)
                                        if _isnew2: _new += 1
                                    except Exception:
                                        pass
                                continue
                            j = {**j, "apply_email": _em}
                            _emails += 1
                        elif _usable_board_email((j.get("apply_email") or "").strip()):
                            _emails += 1
                        _closing = j.pop("_closing", "")
                        j.pop("_subject_quote", None)
                        if _closing and not j.get("closing_at"):
                            j["closing_at"] = _closing
                        jid, is_new = db.upsert_job(j)
                        if is_new: _new += 1
                        if _closing:
                            db.execute("UPDATE jobs SET closing_at=CASE WHEN ?<>'' THEN ? ELSE closing_at END WHERE id=?",
                                       (_closing, _closing, jid))
                        self._pipe_inc("fetched")
                        _sf2, _sa2 = db.profile_scope("profile_id", "")
                        if not is_new and db.row(f"SELECT id FROM applications WHERE job_id=? AND ({_sf2})", [jid] + list(_sa2)):
                            # fetched listing already applied to (cross-site dup) — still score-check below
                            pass
                        with self._pipe_lock: self.pipeline["in_bucket"] += 1
                        job_q.put((jid, is_new))
                    discovery.record_source_health(_key, fetched=_raw_fetched, emails=_emails, new=_new)
                except Exception as e:
                    discovery.record_source_health(_key, fetched=_raw_fetched, emails=_emails, new=_new,
                                                   error=f"{type(e).__name__}: {e}")
                    if discovery.is_transient_source_error(e):
                        # DNS / timeout / HTTP 403/429/5xx: the source is
                        # unavailable this run (health-tracked + backed
                        # off by _source_due), not a scan error.
                        self._pipe_inc("source_unavailable")
                    else:
                        with self._pipe_lock: self.pipeline["errors"].append(f"{name}: {type(e).__name__}: {e}")
            producers = [threading.Thread(target=produce, args=(n,), daemon=True, name=f"fetch-{n}") for n in names]
            for t in producers: t.start()
            for t in producers: t.join()
            for _ in workers: job_q.put(None)
            for w in workers: w.join()
            job_q.join()
            if _cancelled():
                # Paused mid-scan (manual pause, cloud-executor takeover, or
                # sign-out): stop here — no sweeps, no send drain, no inbox poll.
                snap = self.pipeline_snapshot()
                detail = (f"{why}: stopped — local agent paused (scan cancelled; "
                          f"{snap['fetched']} fetched, {snap['scored']} scored before the pause)")
                self.last_result = detail; self.last_scan_at = db.now_iso()
                db.execute("UPDATE agent_runs SET finished_at=?,status=?,detail=? WHERE id=?",
                           (db.now_iso(), "cancelled", detail, run_id))
                db.log_activity("agent", "Local scan stopped (agent paused)", detail)
                return {"ok": False, "detail": detail, "cancelled": True}
            # Cloud runs also clear the manual-handoff backlog: a handoff whose
            # posting now lists an employer email is converted, gate-checked and
            # queued to send in this same run. Without this, jobs that already
            # have an application row would block cloud forever (existing
            # applications are never re-prepared), which is why runs reported
            # 0 converted while the emailed pool looked non-empty.
            _ho = None
            if _cloud_mode():
                try: _ho = self.recheck_manual_queue(auto_send=True)
                except Exception as _e:
                    with self._pipe_lock:
                        self.pipeline["errors"].append(f"handoff-convert: {type(_e).__name__}: {_e}")
            else:
                # Local scans likewise keep the ACTIVE profile's manual queue
                # current: stored-email handoffs convert to awaiting-approval
                # drafts, week-old no-email handoffs close with guidance —
                # previously only cloud runs updated handoffs at all.
                try: _ho = self.recheck_manual_queue(auto_send=False)
                except Exception as _e:
                    with self._pipe_lock:
                        self.pipeline["errors"].append(f"handoff-convert: {type(_e).__name__}: {_e}")
            # Eligibility recheck (cloud): failed/skipped applications from
            # earlier gate versions are re-evaluated against today's profile
            # and gates; qualifying drafts return to Awaiting approval so
            # the sweep below prepares/sends them through the normal process.
            if _cloud_mode():
                try: self.recheck_failed_applications(profile, settings)
                except Exception as _e:
                    with self._pipe_lock:
                        self.pipeline["errors"].append(f"eligibility-recheck: {type(_e).__name__}: {_e}")
            # Cloud approval sweep: waiting email drafts (local review drafts
            # and earlier fallbacks) that pass the full unattended checks are
            # auto-approved and queued here, instead of sitting forever.
            _aw = None
            if _cloud_mode():
                try: _aw = self._approve_awaiting_drafts(profile, settings)
                except Exception as _e:
                    with self._pipe_lock:
                        self.pipeline["errors"].append(f"awaiting-approve: {type(_e).__name__}: {_e}")
            # Per-run production safety net (cloud): a run whose fresh fetch
            # converted nothing first drains the stored gate-passing backlog
            # (same gates, until one sends); if still nothing was produced,
            # the best eligible emailed job becomes a fallback draft for the
            # user's approval — never an unattended send outside the gates.
            _bd = None; _fb = None
            if _cloud_mode():
                with self._pipe_lock:
                    _created0 = self.pipeline.get("applications_created", 0)
                _produced0 = bool(_created0 or (_aw and _aw.get("queued")) or (_ho and (_ho.get("queued") or _ho.get("converted"))))
                if not _produced0:
                    try: _bd = self._backlog_drain(profile, settings)
                    except Exception as _e:
                        with self._pipe_lock:
                            self.pipeline["errors"].append(f"backlog-drain: {type(_e).__name__}: {_e}")
                    with self._pipe_lock:
                        _created0 = self.pipeline.get("applications_created", 0)
                    _produced0 = bool(_created0 or (_aw and _aw.get("queued")) or (_ho and (_ho.get("queued") or _ho.get("converted"))))
                if not _produced0:
                    try: _fb = self._fallback_draft(profile)
                    except Exception as _e:
                        with self._pipe_lock:
                            self.pipeline["errors"].append(f"fallback-draft: {type(_e).__name__}: {_e}")
            # drain the Email Agent queue for this scan's auto-approved sends
            if not (self._send_thread and self._send_thread.is_alive()):
                self._send_thread = threading.Thread(target=self._send_loop, daemon=True, name="jobpilot-email-agent")
                self._send_thread.start()
            try: self._send_q.join()
            except Exception: pass
            # Cloud self-repair: correct and resend previously delivered emails
            # that failed the checklist (signature-only/clipped body, missing
            # CV). One marker event per application prevents repeat sends.
            _rs = None
            if _cloud_mode():
                try: _rs = self.correct_failed_sends()
                except Exception as _e:
                    with self._pipe_lock:
                        self.pipeline["errors"].append(f"corrected-resend: {type(_e).__name__}: {_e}")
            if _cancelled():
                inbox_note = "inbox check skipped (agent paused)"
            else:
                inbox_note = self._poll_inbox(settings)
                self._followup_nudges()
            snap = self.pipeline_snapshot()
            _pname = (profile.get("full_name") or "").strip() or "active profile"
            detail = (f"{why} for {_pname}: {snap['fetched']} fetched into bucket, {snap['scored']} scored, "
                      f"{snap['applications_created']} converted to applications "
                      f"({snap['auto_approved']} auto-approved, {snap['sent']} sent, {snap['send_failed']} send-failed), "
                      f"{snap['handoffs']} handoffs, {snap['duplicates_skipped']} duplicates skipped"
                      + (f"; errors: {'; '.join(snap['errors'][:3])}" if snap["errors"] else "") + _skip_note
                      + (f"; {snap.get('stale_skipped', 0)} stale skipped" if snap.get("stale_skipped") else "")
                      + (f"; {snap.get('search_skipped', 0)} off-mode/city skipped" if snap.get("search_skipped") else "")
                      + (f"; {snap.get('profile_skipped', 0)} skipped (outside {_pname} target roles)" if snap.get("profile_skipped") else "")
                       + (f"; {snap.get('beginner_skipped', 0)} non-beginner skipped (Beginner mode)" if snap.get("beginner_skipped") else "")
                       + (f"; fresh-state skipped: {snap.get('fresh_skipped_seen',0)} seen, "
                          f"{snap.get('fresh_skipped_no_email',0)} no-email, "
                          f"{snap.get('fresh_skipped_applied',0)} applied/drafted, "
                          f"{snap.get('fresh_skipped_closed',0)} closed, "
                          f"{snap.get('fresh_skipped_expired',0)} expired"
                          if any(snap.get(k) for k in ("fresh_skipped_seen","fresh_skipped_no_email",
                                                       "fresh_skipped_applied","fresh_skipped_closed",
                                                       "fresh_skipped_expired")) else "")
                       + (f"; {snap.get('source_deferred',0)} low-yield source(s) deferred" if snap.get("source_deferred") else "")
                       + (f"; {snap.get('source_unavailable',0)} source(s) unavailable (network/rate-limit/timeout — tracked in source health)" if snap.get("source_unavailable") else "")
                       + (f"; fresh buckets: {snap.get('fresh_24h',0)} ≤24h, {snap.get('fresh_7d',0)} ≤7d, {snap.get('fresh_30d',0)} ≤30d, {snap.get('fresh_undated',0)} undated/open-deadline"
                          if any(snap.get(k) for k in ("fresh_24h", "fresh_7d", "fresh_30d", "fresh_undated")) else "")
                       + (f"; {snap.get('career_page_failures',0)} career page(s) failed to load (tracked in source health)" if snap.get("career_page_failures") else "")
                       + (f"; AI review blocked {snap.get('ai_review_skipped',0)}" if snap.get("ai_review_skipped") else "")
                      + (f"; cloud email-only: skipped {snap.get('cloud_skipped_no_email', 0)} no-email, {snap.get('cloud_skipped_below', 0)} below-threshold, {snap.get('cloud_skipped_expired', 0)} expired, {snap.get('cloud_skipped_requirements', 0)} unmet-requirements" if _cloud_mode() else "")
                      + (f"; corrected resends: {_rs.get('resent', 0)} sent, {_rs.get('failed', 0)} failed, {_rs.get('blocked', 0)} blocked" if _rs and (_rs.get('resent') or _rs.get('failed') or _rs.get('blocked')) else "")
                      + (f"; handoff queue: {_ho.get('converted', 0)} converted ({_ho.get('queued', 0)} queued to send), {_ho.get('blocked', 0)} gate-blocked, {_ho.get('still_manual', 0)} still manual, {_ho.get('closed_no_email', 0)} closed no-email"
                       if _ho else "")
                      + (f"; awaiting approvals: {_aw.get('checked', 0)} checked, {_aw.get('approved', 0)} approved ({_aw.get('queued', 0)} queued to send), {_aw.get('discarded', 0)} discarded (not applicable), {_aw.get('blocked', 0)} kept awaiting, {_aw.get('closed_dup', 0)} closed duplicates"
                        if _aw and (_aw.get('checked') or _aw.get('approved') or _aw.get('closed_dup')) else "")
                       + (f"; backlog drain: {_bd.get('tried', 0)} tried, {_bd.get('created', 0)} created ({_bd.get('queued', 0)} queued to send)"
                       if _bd and _bd.get('tried') else "")
                      + (f"; fallback draft prepared: {_fb.get('title','')} (awaiting approval, not sent)"
                       if _fb and _fb.get('created') else "")
                      + inbox_note)
            self.last_result = detail; self.last_scan_at = db.now_iso()
            db.execute("UPDATE agent_runs SET finished_at=?,status=?,detail=?,jobs_found=?,jobs_new=? WHERE id=?",
                       (db.now_iso(), "done", detail, snap["fetched"], snap["new_jobs"], run_id))
            db.log_activity("scan", "Discovery Agent: pipeline scan complete", detail)
            if snap["new_jobs"] > 0 or snap["applications_created"] > 0 or snap["sent"] > 0:
                # Background writes must reach the cloud bundle too, not
                # only UI edits (mark_local_dirty no-ops in cloud mode).
                try:
                    from . import cloudsync as _cs_mark
                    _cs_mark.mark_local_dirty("local scan")
                except Exception:
                    pass
            if snap["applications_created"] > 0 or snap["sent"] > 0:
                notify.push("scan",
                            f"Scan complete — {snap['applications_created']} application(s) ready to review",
                            f"{snap['sent']} sent · {snap['auto_approved']} auto-approved · {snap['duplicates_skipped']} duplicates skipped",
                            "applications")
            try: cleanup.maybe_cleanup()
            except Exception: pass
            return {"ok": True, "detail": detail, "found": snap["fetched"], "new": snap["new_jobs"],
                    "errors": snap["errors"], "pipeline": snap}
        except Exception as e:
            detail = f"{type(e).__name__}: {e}"
            self.last_result = detail
            db.execute("UPDATE agent_runs SET finished_at=?,status=?,detail=? WHERE id=?",
                       (db.now_iso(), "failed", detail, run_id))
            db.log_activity("scan", "Scan failed", detail)
            return {"ok": False, "detail": detail}
        finally:
            with self._pipe_lock: self.pipeline["active"] = False
            self.scanning = False
            self._publish_local_executor(scanning=False)
            self._scan_lock.release()

    # -- matching + policy ------------------------------------------------------
    def _score_and_maybe_apply(self, job_id, profile, settings, dry_extra=False):
        job = db.row("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job: return None
        if _is_generic_title(job.get("title") or "") \
                or not discovery.hunt_title_match(profile, job):
            # Titles are not the only evidence: when the title matches no
            # target role, the description may still evidence one (generic
            # aggregator pages, vague titles). Retitle from the stored text
            # first; only generic titles fetch the detail page (once, cached)
            # when this row was never enriched — bucket listings already
            # carry the producer-enriched description.
            _new = _retitle_generic_job(job, profile)
            if _new.get("title") == job.get("title") \
                    and _is_generic_title(job.get("title") or "") \
                    and not (job.get("enriched_at") or ""):
                try:
                    _em0, _cl0, _q0, _txt2, _f0, _au0 = _detail_enrich(job, force=False)
                except Exception:
                    _txt2 = ""
                if _txt2:
                    _new = _retitle_generic_job(_new, profile, _txt2)
                    # The detail text that just evidenced the retitle is the
                    # better scoring text too, even when shorter than the
                    # stored excerpt (_prefer_detail_text rules).
                    _new = {**_new, "description": _prefer_detail_text(
                        _new.get("description") or "", _txt2, job.get("title") or "")}
            job = _new
        res = score_job(profile, job)
        db.execute("""INSERT INTO matches(id,job_id,score,band,explanation,missing,recommendation,created_at,scope,profile_id)
          VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(job_id, profile_id) DO UPDATE SET score=excluded.score,band=excluded.band,
          explanation=excluded.explanation,missing=excluded.missing,recommendation=excluded.recommendation,
          created_at=excluded.created_at,scope=excluded.scope""",
          (db.new_id(), job_id, res["score"], res["band"], json.dumps(res["explanation"]),
           json.dumps(res["missing"]), res["recommendation"], db.now_iso(), res.get("scope", "unknown"), db.active_profile_id()))
        mode = settings.get("automation_mode") or profile.get("automation_mode") or "hybrid"
        threshold = int(settings.get("match_threshold") or profile.get("match_threshold") or 55)
        cloud = _cloud_mode()
        if cloud: mode = "auto"  # unattended: eligible at threshold auto-approves + sends; no human queue
        # Automation-only (v1.1.32): the manual/approval-first mode is gone —
        # any legacy value normalizes to Hybrid so relevant jobs at the
        # user's threshold (55) are always auto-prepared.
        if mode not in ("hybrid", "auto"):
            mode = "hybrid"
        _esf, _esa = db.profile_scope("profile_id", "")
        existing = db.row(f"SELECT id FROM applications WHERE job_id=? AND ({_esf})", [job_id] + list(_esa))
        if existing:
            _mark_fresh_state(job_id, "applied", "application already exists")
            return res
        # Already SENT for this employer+position (by the cloud schedule into
        # a since-diverged synced DB, or via another board's copy of the same
        # posting): show it as applied, never prepare a second draft. The
        # submit-time duplicate guard remains the last line of defence.
        _sent_dup = _find_sent_duplicate_by_company(
            job.get("company") or "", job.get("title") or "",
            location=(job.get("location") or ""))
        if not _sent_dup:
            _rec_dup = _usable_board_email((job.get("apply_email") or "").strip())
            if _rec_dup:
                _sent_dup = _find_sent_duplicate(
                    _rec_dup, job.get("title") or "",
                    location=(job.get("location") or ""), exclude_job_id=job_id)
        if _sent_dup:
            _mark_fresh_state(job_id, "applied",
                              f"same position already sent (application {_sent_dup.get('id','')})", 0)
            db.log_activity("apply",
                            f"Skipped already-sent job: {job.get('title','')} at {job.get('company','')}",
                            "Same employer + position already submitted — duplicate draft suppressed.")
            return res
        if (job.get("status") or "") == "discarded":
            _mark_fresh_state(job_id, "closed", "discarded by user")
            return res  # tombstoned by the user — never re-prepare
        # Approval policy:
        #  approval = never self-approve; drafts wait for the user's Approve button
        #  hybrid   = auto-approve (+queue send) at 85+ eligible
        #  auto     = auto-approve (+queue send) at your threshold when eligible
        # Cloud mode also sends the review band (55-69, no hard fail) when the
        # user's threshold is lowered into it — the strict requirements gate
        # below still decides. Locally, review jobs only become drafts.
        eligible = res["recommendation"] == "eligible" or (cloud and res["recommendation"] == "review")
        auto_approve = bool(eligible and (
            (mode == "hybrid" and res["score"] >= max(threshold, 85)) or
            (mode == "auto" and res["score"] >= threshold)))
        if mode in ("hybrid", "auto") and eligible and res["score"] >= threshold:
            if cloud:
                # Internships/attachments are never unattended-auto-approved
                # (v1.1.32): skip entirely in cloud runs — no draft, no send.
                if _is_internship(job):
                    self._pipe_inc("cloud_skipped_internship")
                    _mark_fresh_state(job_id, "reviewed", "internship/attachment — skipped by unattended cloud run", 24)
                    return res
                # Strict unattended gate first: senior/unmatched/underqualified
                # roles are skipped before any email enrichment or sending.
                _met, _reasons = _cloud_requirements_met(job, res, profile)
                if not _met:
                    # Soft-only failures get the AI gate judge here too:
                    # approve -> proceed to enrichment/send below; exclude or
                    # unavailable -> reviewed cooldown and retry next scan
                    # (never a manual-approval draft for a soft reason).
                    _soft = _soft_gate_reasons(_reasons)
                    _jv, _jnote = (None, "")
                    if _soft and len(_soft) == len(_reasons):
                        _jv, _jnote = _ai_soft_gate_judge(settings, profile, job, res, _reasons)
                    if _jv == "approve":
                        _append_match_note(job_id, _jnote + " — soft gate overridden for unattended send")
                        db.log_activity("ai", "AI gate judge approved soft-gate job",
                                        f"{job.get('title','')} at {job.get('company','')} — {_jnote}")
                    else:
                        self._pipe_inc("cloud_skipped_requirements")
                        _mark_fresh_state(job_id, "reviewed", "; ".join(_reasons[:3]), 24)
                        return res
                # Email-only cloud pipeline: enrich the posting for an
                # employer email first; no email -> skip entirely (no handoff).
                # A board service address stored from the listing excerpt is
                # NOT the employer's listed email — treat it as missing.
                _form_on = formsubmit.enabled(settings)
                if not _usable_board_email((job.get("apply_email") or "").strip()):
                    _em, _closing, _quote, _fetched = _enrich_job_listing_ex(job)
                    if not _em and not _form_on:
                        self._pipe_inc("cloud_skipped_no_email")
                        # Cooldown only when the page was actually fetched and
                        # lists no email. A network failure leaves the job
                        # active so the next scan retries (self-healing).
                        if _fetched:
                            _mark_fresh_state(job_id, "no_email", "no employer-listed email on posting", 72)
                        return res
                    if _em:
                        job = {**job, "apply_email": _em}
                    # else: form channel (opt-in) — prepare creates a manual
                    # handoff and the guarded form attempt happens below.
                _jr = db.row("SELECT closing_at FROM jobs WHERE id=?", (job_id,)) or {}
                _cl = (_jr.get("closing_at") or "")[:10]
                if _cl and _cl < datetime.now(timezone.utc).date().isoformat():
                    self._pipe_inc("cloud_skipped_expired")
                    _mark_fresh_state(job_id, "expired", "deadline " + _cl)
                    return res
                # Required pre-send AI scan (when a Matching Agent is
                # configured): the judge reads the FULL posting against the
                # confirmed facts before anything is approved/sent — title
                # roots and keyword gates alone never approve a cloud send.
                # Exclude/inconclusive blocks this run (reviewed cooldown,
                # retried next scan); every deterministic requirement, email,
                # duplicate and checklist gate still applies unchanged.
                _pre_ok, _pre_note = _ai_presend_ok(
                    settings, profile, job, res, _reasons if not _met else ())
                if not _pre_ok:
                    self._pipe_inc("ai_review_skipped")
                    _mark_fresh_state(job_id, "reviewed", _pre_note, 24)
                    _append_match_note(job_id, _pre_note)
                    return res
                if _pre_note:
                    _append_match_note(job_id, _pre_note)
            else:
                # Local profession gate (2026-12-27 OB/GYN case): additive
                # totals alone must never auto-draft/auto-send an unrelated
                # profession. Title must match a target role (or score>=70
                # with the full requirements gate green); auto-send further
                # requires that same strict gate — otherwise the draft is
                # downgraded to awaiting the user's approval.
                _prep_ok, _prep_why = _local_prepare_ok(job, res, profile)
                if not _prep_ok:
                    self._pipe_inc("local_gate_skipped")
                    if (_prep_why and _prep_why[0] == "title does not match your target roles"
                            and _auto_discard_unrelated(job_id, "auto-discarded from discovery: title outside target roles"
                                                        + (" — " + "; ".join(_prep_why[:2]) if len(_prep_why) > 1 else ""))):
                        db.log_activity("match",
                                        f"Auto-discarded (outside target roles): {job.get('title','')} at {job.get('company','')}",
                                        "Local profession gate: " + "; ".join(_prep_why[:3]))
                    else:
                        _mark_fresh_state(job_id, "reviewed",
                                          "local prepare gate: " + "; ".join(_prep_why[:3]), 24)
                        db.log_activity("match",
                                        f"Not auto-prepared (title/requirements gate): {job.get('title','')} at {job.get('company','')}",
                                        "Local prepare gate: " + "; ".join(_prep_why[:3]))
                    return res
                if auto_approve and _is_internship(job):
                    auto_approve = False
                    _append_match_note(job_id,
                                       "Internship/attachment — auto-approve withheld (draft awaiting approval)")
                elif auto_approve:
                    _met, _why = _cloud_requirements_met(job, res, profile)
                    if not _met:
                        auto_approve = False
                        _append_match_note(job_id,
                                           "Auto-send withheld locally — requirements gate: "
                                           + "; ".join(_why[:3]) + " (draft awaiting approval)")
            app = prepare_application(job_id, db.get_profile(), auto_approve=auto_approve)
            if app:
                _auto_ok = bool(auto_approve and app.get("method") == "email" and app.get("status") == "Prepared")
                res["_app"] = app
                res["_auto_approved"] = _auto_ok
                _mark_fresh_state(job_id, "manual" if app.get("method") == "manual" else "prepared",
                                  "draft created for review")
                if _auto_ok:
                    # Mark for the scan worker to enqueue (avoids double-enqueue
                    # and prevents rescore_all() from accidentally sending).
                    res["_queued_send"] = True
                db.log_activity("apply",
                                f"{'Auto-approved + queued to send' if _auto_ok else ('Prepared for review — auto-approval withheld by checklist' if auto_approve else 'Auto-prepared')}: {job.get('title','')} at {job.get('company','')}",
                                f"Score {res['score']} ({res['band']}) · mode {mode} · {app.get('status')}")
                if cloud and app.get("method") == "manual" and formsubmit.enabled(settings):
                    # Guarded cloud form channel (opt-in settings): the strict
                    # gate above already passed; formsubmit re-checks enabled
                    # + daily cap + blockers + required fields before clicking.
                    _dup_co = _find_sent_duplicate_by_company(
                        job.get("company") or "", job.get("title") or "",
                        location=(job.get("location") or ""), exclude_app_id=app["id"])
                    if _dup_co:
                        db.add_event(app["id"], "Cloud form-fill skipped - duplicate position",
                                     f"Same employer + position in the same place already sent "
                                     f"(application {_dup_co.get('id','')}) - handoff remains for manual review.")
                        db.log_activity("apply",
                                        f"Cloud form-fill skipped (duplicate): {job.get('title','')} at {job.get('company','')}",
                                        f"already sent as application {_dup_co.get('id','')}")
                        _fok, _fwhy, _shot = False, "duplicate position already sent", ""
                    else:
                        try:
                            _cv_doc = db.latest_cv_document() or {}
                            _cv_path = ""
                            try:
                                _p = db.resolve_document_path(_cv_doc) if _cv_doc else None
                                _cv_path = str(_p) if _p else ""
                            except Exception:
                                _cv_path = ""
                            _fok, _fwhy, _shot = formsubmit.attempt(
                                job, db.get_profile(), app, settings, cv_path=_cv_path)
                        except Exception as _fe:
                            _fok, _fwhy, _shot = False, f"form-fill error: {type(_fe).__name__}: {str(_fe)[:160]}", ""
                    if _fok:
                        _ts = db.now_iso()
                        db.execute("""UPDATE applications SET status='Submitted', submitted_at=?,
                                      updated_at=?, provider_ref=? WHERE id=?""",
                                   (_ts, _ts, f"cloud-form:{Path(_shot).name}" if _shot else "cloud-form", app["id"]))
                        db.execute("UPDATE handoffs SET status='closed', remaining=? WHERE application_id=?",
                                   (f"Submitted via guarded cloud form-fill ({_fwhy})"
                                    + (f" · evidence screenshot: {_shot}" if _shot else ""), app["id"]))
                        db.add_event(app["id"], "Submitted via cloud form-fill",
                                     f"{_fwhy}" + (f" · screenshot: {_shot}" if _shot else ""))
                        db.log_activity("apply",
                                        f"Cloud form-fill submitted: {job.get('title','')} at {job.get('company','')}",
                                        _fwhy + (f" · {_shot}" if _shot else ""))
                        res["_form_submitted"] = True
                    else:
                        db.add_event(app["id"], "Cloud form-fill not submitted",
                                     str(_fwhy)[:400] + (f" · screenshot: {_shot}" if _shot else "")
                                     + " — handoff remains for manual completion.")
                        db.log_activity("apply",
                                        f"Cloud form-fill skipped: {job.get('title','')} at {job.get('company','')}",
                                        str(_fwhy)[:300])
        elif cloud:
            self._pipe_inc("cloud_skipped_below")  # below eligible/threshold: skipped unattended, never queued for a human
            _mark_fresh_state(job_id, "reviewed", "below unattended threshold", 24)
        elif mode in ("hybrid", "auto") and res["score"] >= 55 and res["recommendation"] != "exclude":
            # Review band (55-69, at the user's own threshold): prepare a draft
            # for the user's approval so live scans always surface CV-relevant
            # applications to review. NEVER auto-approved/sent from here —
            # sending stays gated on approval (see submit_application).
            # Profession gate first: 55+ on education/location defaults alone
            # (e.g. an Obstetrician/Gynecologist posting scoring 55) must
            # never become a draft — the job stays scored/listed for manual
            # application only.
            _prep_ok, _prep_why = _local_prepare_ok(job, res, profile)
            if not _prep_ok:
                self._pipe_inc("local_gate_skipped")
                _mark_fresh_state(job_id, "reviewed",
                                  "local prepare gate: " + "; ".join(_prep_why[:3]), 24)
                db.log_activity("match",
                                f"Not auto-prepared (title/requirements gate): {job.get('title','')} at {job.get('company','')}",
                                "Local prepare gate: " + "; ".join(_prep_why[:3]))
                return res
            app = prepare_application(job_id, db.get_profile(), auto_approve=False)
            if app:
                res["_app"] = app
                _mark_fresh_state(job_id, "manual" if app.get("method") == "manual" else "prepared",
                                  "review draft created for local approval")
                db.log_activity("apply",
                                f"Auto-prepared (Review — awaiting your approval): {job.get('title','')} at {job.get('company','')}",
                                f"Score {res['score']} ({res['band']}) · mode {mode} · {app.get('status')}")
        elif res["score"] < 55:
            _mark_fresh_state(job_id, "reviewed", "below review band", 72)
        return res

    def rescore_all(self):
        profile = db.get_profile(); settings = db.get_settings()
        _gen = self._scan_gen
        _done = 0
        # Active workspace's visible jobs only: rescoring the whole pool
        # under a second profile stamped hundreds of the owner's listings
        # with her matches (and gate-rejection activity) in one click.
        _jf, _ja = db.job_scope("j")
        for j in db.rows(f"SELECT j.id FROM jobs j WHERE ({_jf})", _ja):
            if self._scan_gen != _gen:
                db.log_activity("match", "Matching Agent: rescore stopped (agent paused)",
                                f"Rescore cancelled after {_done} job(s) — scores already written stay written.")
                return
            self._score_and_maybe_apply(j["id"], profile, settings)
            _done += 1
        db.log_activity("match", "Matching Agent: jobs rescored", "Match scores refreshed from your current profile (SQLite matches table)")

    # -- inbox / follow-ups -------------------------------------------------------
    def _poll_inbox(self, settings):
        with self._inbox_lock:
            return self._poll_inbox_now(settings)

    def _poll_inbox_now(self, settings):
        if not mailer.gmail_connected(settings) and not (
                settings.get("imap_host") and settings.get("imap_user") and settings.get("imap_pass")):
            return ""
        _af, _aa = db.profile_scope("profile_id", "a")
        _actf, _acta = db.profile_scope("profile_id", "")
        # Watermark: only mail newer than the last successful poll is imported,
        # so old employer responses (and already-cleaned noise) never keep
        # reappearing as "new". First ever poll looks back just 2 days.
        _now = datetime.now(timezone.utc)
        _wm = None
        try:
            _wraw = (settings.get("imap_watermark") or "").strip()
            if _wraw: _wm = datetime.fromisoformat(_wraw.replace("Z", "+00:00"))
        except Exception:
            _wm = None
        _since = (_wm - timedelta(days=1)) if _wm else (_now - timedelta(days=2))
        try:
            msgs = mailer.poll_imap_resilient(settings, since_date=_since)
        except Exception as e:
            # Retries already absorbed brief DNS/network blips; only record a
            # failure after they were exhausted, and throttle repeats so one
            # offline stretch does not flood the activity feed.
            _recent = False
            try:
                _last = db.row(f"SELECT created_at FROM activity WHERE kind='inbox' "
                               f"AND title LIKE 'Inbox check failed%' AND ({_actf}) ORDER BY created_at DESC LIMIT 1", _acta)
                if _last and _last.get("created_at"):
                    _ts = datetime.fromisoformat(str(_last["created_at"]).replace("Z", "+00:00"))
                    if _ts.tzinfo is None:
                        _ts = _ts.replace(tzinfo=timezone.utc)
                    _recent = (datetime.now(timezone.utc) - _ts).total_seconds() < 1800
            except Exception:
                _recent = False
            if not _recent:
                db.log_activity("inbox", "Inbox check failed",
                                f"{type(e).__name__}: {e} (retried automatically; will try again next scan)")
            return "; inbox temporarily unavailable (will retry next run)"
        # Advance watermark only after a successful poll so next run starts here.
        try:
            db.set_settings({"imap_watermark": _now.isoformat()})
        except Exception:
            pass
        added = 0
        _known = set()
        for _a in db.rows(f"SELECT j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id WHERE ({_af})", _aa):
            if _a.get("company"): _known.add(_a["company"])
            if _a.get("title"): _known.add(_a["title"])
        for m in msgs:
            if db.row("SELECT id FROM messages WHERE external_id=?", (m["external_id"],)): continue
            app_id = self._match_message(m)
            if not mailer.is_employer_reply(m.get("sender", ""), m.get("subject", ""), m.get("excerpt", ""), known=_known):
                continue  # promo/digest/alert (even from a known employer) — don't store or notify
            cat = mailer.classify(m.get("subject",""), m.get("excerpt",""))
            if cat == "Other":  # Inbox Agent: AI classification when configured
                ai_cat = llm.classify(settings, m.get("subject",""), m.get("excerpt",""))
                if ai_cat: cat = ai_cat
            db.execute("""INSERT INTO messages(id,application_id,external_id,sender,subject,excerpt,category,received_at,origin,created_at,profile_id)
              VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
              (db.new_id(), app_id, m["external_id"], m["sender"], m["subject"], m["excerpt"], cat, m["received_at"],
               "cloud" if _cloud_mode() else "local", db.now_iso(), db.active_profile_id()))
            added += 1
            if cat in ("Interview", "Offer", "Assessment"):
                db.log_activity("inbox", f"{cat} detected", m["subject"])
                notify.push("inbox", f"{cat} detected", m["subject"], "inbox")
                if app_id:
                    _jr = db.row("SELECT j.company, j.title FROM applications a JOIN jobs j "
                                 "ON j.id=a.job_id WHERE a.id=?", (app_id,)) or {}
                    _note_traction(_jr.get("company") or "", _jr.get("title") or "")
            if app_id and cat not in ("Other",):
                db.execute("UPDATE applications SET status=?,updated_at=? WHERE id=?",
                           ({"Interview":"Interview","Assessment":"Assessment requested","Offer":"Offer received",
                             "Rejected":"Rejected","Acknowledgement":"Acknowledged"}.get(cat, "Submitted"), db.now_iso(), app_id))
                db.add_event(app_id, cat, m["subject"])
        return f"; inbox: {added} new" if added else "; inbox checked"

    def _match_message(self, m):
        # Active workspace only: a reply must never link to (and status-update)
        # another account's application.
        _af, _aa = db.profile_scope("profile_id", "a")
        subj = (m.get("subject","") + " " + m.get("sender","")).lower()
        for a in db.rows(f"SELECT a.id, j.title, j.company FROM applications a JOIN jobs j ON j.id=a.job_id WHERE ({_af})", _aa):
            comp = (a.get("company") or "").lower(); title = (a.get("title") or "").lower()
            if (comp and comp in subj) or (title and title in subj):
                return a["id"]
        return ""

    def _followup_nudges(self):
        # Active workspace ONLY: nudging another profile's submitted
        # applications stamps the follow-up activity (and consumes the
        # one-time followup_notified flag) under whoever is signed in —
        # main's finance follow-ups landing in Faith's bell while she scans.
        _af, _aa = db.profile_scope("profile_id", "a")
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        for a in db.rows(f"""SELECT a.id, a.status, a.submitted_at, j.title, j.company FROM applications a
                             JOIN jobs j ON j.id=a.job_id WHERE a.status='Submitted'
                             AND a.submitted_at<>'' AND a.submitted_at<? AND (a.followup_notified IS NULL OR a.followup_notified='')
                             AND ({_af})""", [cutoff] + list(_aa)):
            db.execute("UPDATE applications SET followup_notified=?,status='Follow-up due',updated_at=? WHERE id=?",
                       (db.now_iso(), db.now_iso(), a["id"]))
            db.add_event(a["id"], "Follow-up due", "Submitted 7+ days ago with no linked employer reply")
            db.log_activity("followup", f"Follow-up due: {a.get('title','')}", f"{a.get('company','')} — no reply yet")


# ---------------------------------------------------------------------------
def _cv_attachments():
    doc = db.latest_cv_document()
    if not doc: return [], []
    # cloud runs restore vault/ under a different data dir — resolve there
    # (documents.storage_path points at the seeding PC's absolute path)
    p = db.resolve_document_path(doc)
    if not p: return [], []
    try:
        return [(doc["filename"], p.read_bytes())], [doc["filename"]]
    except OSError:
        return [], []

_BOARD_DOMAINS = tuple(dict.fromkeys(
    tuple(getattr(discovery, "BOARD_EMAIL_DOMAINS", ())) +
    ("myjobmag.co.ke", "myjobmag.com", "brightermonday.co.ke", "jobwebkenya.com",
     "careerpointkenya.co.ke", "jobsinkenya.co.ke", "fuzu.com")))

def _usable_board_email(email):
    """Employer-listed addresses only: reject board service addresses
    (services@myjobmag.co.ke from page chrome) and malformed/stale extraction
    artefacts ("Auditor@Accor.This") via the shared email validator."""
    if not email: return ""
    cleaned = discovery._clean_email(email)
    if not cleaned: return ""
    dom = cleaned.rsplit("@", 1)[-1].lower()
    return "" if any(dom == d or dom.endswith("." + d) for d in _BOARD_DOMAINS) else cleaned

# --- duplicate-email guard: at most one email per recipient + position ------
# The same vacancy is often syndicated on several boards under different URLs,
# company spellings and title casing. A recipient may receive different roles
# from the same employer, but never the SAME position twice (including a
# corrected resend to fix an earlier incomplete email).
def _position_key(title):
    s = (title or "").casefold().replace("&", " and ")
    s = re.sub(r"\b\d+\s*(?:posts?|positions?|openings?|vacancies)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())

# Duplicate rule: same position at the same employer/recipient in the SAME
# place is never sent twice. The same title in a DIFFERENT city (Accountant
# in Nairobi vs Eldoret) is a different posting and may be applied to.
# Unknown/blank/generic locations are treated as the same place (conservative).
_LOC_STOP = {"kenya", "remote", "hybrid", "onsite", "online", "worldwide", "global",
             "anywhere", "fulltime", "parttime", "contract", "permanent", "position",
             "office", "based", "only", "work", "from", "home"}

def _location_tokens(loc):
    return {w for w in re.findall(r"[a-zà-ÿ]+", (loc or "").lower())
            if len(w) >= 4 and w not in _LOC_STOP}

def _same_place(loc_a, loc_b):
    ta, tb = _location_tokens(loc_a), _location_tokens(loc_b)
    if not ta or not tb:
        return True
    return bool(ta & tb)

def _company_key(company):
    s = re.sub(r"[^a-z0-9]+", " ", (company or "").casefold()).strip()
    toks = [t for t in s.split() if t not in ("ltd", "limited", "company", "co")]
    return " ".join(toks)

def _company_match(a, b):
    """Employer identity tolerant of board syndication variants the exact
    key misses: 'Kenya Accreditation Service (KENAS)' vs 'KENAS' (KENAS was
    emailed twice under both spellings), shortened forms ('Acme' vs 'Acme
    Holdings'). Conservative: needs a shared acronym token, an initials
    match, or one name's tokens wholly contained in the other's."""
    ka, kb = _company_key(a), _company_key(b)
    if not ka or not kb: return False
    if ka == kb: return True
    la, lb = ka.split(), kb.split()
    ta, tb = set(la), set(lb)
    def _acros(s):
        out = set()
        for grp in re.findall(r"\(([^)]+)\)", s or ""):
            for tok in re.findall(r"[a-z0-9]+", grp.lower()):
                if len(tok) >= 3: out.add(tok)
        return out
    if (_acros(a) & tb) or (_acros(b) & ta): return True
    if "".join(t[0] for t in la) in tb or "".join(t[0] for t in lb) in ta: return True
    return ta <= tb or tb <= ta

def _find_sent_duplicate(recipient, title, location="", exclude_app_id="", exclude_job_id=""):
    """Return a previously SENT application for the same recipient + position
    (case/punctuation-normalised title) in the same place, ignoring the given
    application/job. Different cities are NOT duplicates."""
    rec = (recipient or "").strip().lower()
    key = _position_key(title)
    if not rec or not key: return None
    rows = db.rows("""SELECT a.id, a.profile_id, a.job_id, a.recipient, a.status, a.submitted_at, a.subject,
                             j.title, j.company, j.location AS job_location
                      FROM applications a JOIN jobs j ON j.id=a.job_id
                      WHERE lower(trim(a.recipient))=?
                        AND COALESCE(a.method,'')='email'
                        AND (a.status='Submitted' OR COALESCE(a.submitted_at,'')<>''
                             OR EXISTS (SELECT 1 FROM app_events e
                                        WHERE e.application_id=a.id
                                          AND e.event IN ('Submitted by email','Corrected resend sent')))
                      ORDER BY COALESCE(NULLIF(a.submitted_at,''), NULLIF(a.updated_at,''), a.created_at)""",
                   (rec,))
    for r in rows:
        if exclude_app_id and r.get("id") == exclude_app_id: continue
        if exclude_job_id and r.get("job_id") == exclude_job_id: continue
        if not db.row_visible(r): continue  # another workspace's sent application never suppresses this profile's
        if _position_key(r.get("title") or "") == key and _same_place(location, r.get("job_location") or ""):
            return r
    return None

def _find_sent_duplicate_by_company(company, title, location="", exclude_app_id=""):
    """Cross-channel duplicate guard: a SENT application (email or cloud
    form-fill) to the same employer for the same position in the same place,
    whatever recipient/channel the other copy used."""
    ck = _company_key(company)
    key = _position_key(title)
    if not ck or not key: return None
    rows = db.rows("""SELECT a.id, a.profile_id, a.job_id, a.status, a.submitted_at, a.method,
                             j.title, j.company, j.location AS job_location
                      FROM applications a JOIN jobs j ON j.id=a.job_id
                      WHERE a.status='Submitted' OR COALESCE(a.submitted_at,'')<>''""")
    for r in rows:
        if exclude_app_id and r.get("id") == exclude_app_id: continue
        if not db.row_visible(r): continue  # another workspace's sent application never suppresses this profile's
        if not _company_match(company, r.get("company") or ""):
            continue
        if _position_key(r.get("title") or "") == key and _same_place(location, r.get("job_location") or ""):
            return r
    return None

def _find_corrected_resend(recipient, title, location="", exclude_app_id=""):
    """Return another application already corrected-resent to this recipient
    for the same position in the same place (one corrective resend per
    position+place, max; a different city may be corrected separately)."""
    rec = (recipient or "").strip().lower()
    key = _position_key(title)
    if not rec or not key: return None
    rows = db.rows("""SELECT a.id, a.profile_id, a.job_id, a.recipient, j.title, j.company, j.location AS job_location, e.created_at
                      FROM applications a
                      JOIN app_events e ON e.application_id=a.id AND e.event='Corrected resend sent'
                      JOIN jobs j ON j.id=a.job_id
                      WHERE lower(trim(a.recipient))=? ORDER BY e.created_at""", (rec,))
    for r in rows:
        if exclude_app_id and r.get("id") == exclude_app_id: continue
        if not db.row_visible(r): continue  # another workspace's resend never counts here
        if _position_key(r.get("title") or "") == key and _same_place(location, r.get("job_location") or ""):
            return r
    return None

# --- pre-approval / pre-send application checklist --------------------------
# Every application must match this checklist before it can be auto-approved
# or emailed. It guards against placeholder AI drafts ("..."), signature-only
# bodies, missing CVs and half-written cover letters.
_CHECKLIST_PLACEHOLDER_RE = re.compile(
    r"(\{\{|\}\}|\[(?:your|name|company|role|position|email|phone|date|address|salary)[^\]]*\]|"
    r"\blorem ipsum\b|\bplaceholder\b)", re.I)
_CHECKLIST_STOP = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "your", "you", "are", "our", "job",
    "role", "position", "company", "team", "hiring", "application", "apply", "applying",
    "dear", "will", "have", "has", "was", "were", "been", "into", "over", "under", "their",
    "they", "them", "its", "all", "any", "can", "may", "must", "should", "would", "could",
    "not", "but", "more", "than", "about", "also", "such", "who", "what", "when", "where",
    "which", "while", "within", "across", "including", "least", "plus", "etc", "work",
    "working", "years", "year", "months", "month", "experience", "experienced",
})

def _checklist_words(text):
    return {w for w in re.findall(r"[a-z][a-z0-9]{2,}", (text or "").lower())
            if w not in _CHECKLIST_STOP}

def _has_placeholder(*texts):
    for t in texts:
        t = t or ""
        if _CHECKLIST_PLACEHOLDER_RE.search(t) or re.search(r"(?:\.\.\.|…)", t):
            return True
    return False

def application_checklist(subject="", body="", cover_letter="", profile=None, job=None,
                          recipient="", att_bytes=(), att_names=(), has_cv_doc=None,
                          method="email", app_id="", job_id="", duplicate_ok=None):
    """Reviewable checklist run before auto-approval and again before every
    send. Returns a list of {item, ok, detail} dicts (see checklist_failures).
    app_id/job_id exclude the current application when checking duplicate sends;
    duplicate_ok lets the one-time corrected-resend flow supply its own result."""
    checks = []
    def add(item, ok, detail=""):
        checks.append({"item": item, "ok": bool(ok), "detail": str(detail or "")[:240]})
    prof = profile or {}; jb = job or {}
    subject = (subject or "").strip(); body = (body or "").strip(); cover = (cover_letter or "").strip()
    recipient = (recipient or "").strip()
    title = (jb.get("title") or "").strip()
    company = (jb.get("company") or "").strip()
    title_words = _checklist_words(title)
    body_words = _checklist_words(body)

    # 1. Recipient: valid employer-listed email, never a job-board service address
    if method == "email":
        rec_valid = bool(re.match(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$", recipient))
        rec_ok = bool(rec_valid and _usable_board_email(recipient))
        add("Recipient is a valid employer email (not a job-board service address)", rec_ok,
            recipient or "missing")
        # 1b. No duplicate email to the same recipient for the SAME position.
        # Different positions at the same recipient are allowed; a syndicated
        # copy of the same role (other board/URL/company spelling) is blocked.
        if duplicate_ok is None:
            _dup = _find_sent_duplicate(recipient, title, location=(jb.get("location") or ""),
                                        exclude_app_id=app_id,
                                        exclude_job_id=job_id or (jb.get("id") or ""))
            if _dup is None:
                _dup = _find_sent_duplicate_by_company(company, title,
                                                       location=(jb.get("location") or ""),
                                                       exclude_app_id=app_id)
            duplicate_ok = _dup is None
            if _dup is None:
                dup_detail = "no earlier email for this position in this city"
            else:
                dup_detail = ("already sent: " + (title or "") + " at "
                              + (_dup.get("company") or _dup.get("title") or "")
                              + " (application " + str(_dup.get("id") or "")
                              + ") - different positions or different cities only")
        else:
            dup_detail = ("corrected resend checked separately (one per position)" if duplicate_ok
                          else "this position was already emailed to this recipient")
        add("No duplicate email sent to this recipient for the same position",
            bool(duplicate_ok), dup_detail)
    else:
        add("Manual form handoff (no email recipient needed)", True, "application form")

    # 2. Subject: present, meaningful, not placeholder, names the role/post
    # (or exactly follows a subject line the employer asked candidates to quote)
    _quoted_subject = discovery.find_subject_quote(jb.get("description") or "")
    subj_ok = (generator._meaningful(subject, 5, 2)
               and not _has_placeholder(subject)
               and (bool(_quoted_subject) and subject.lower() == _quoted_subject.strip().lower()
                    or not title_words or bool(title_words & _checklist_words(subject))
                    or any(w in subject.lower() for w in ("application", "apply", "vacanc", "role", "position"))))
    add("Subject is complete and names the role", subj_ok, subject[:140])
    # 2b. The role named must be a specific job, not an aggregator category
    # ("Ongoing Recruitment", "Vacancies", ...) — a draft can pass items 2/5
    # by merely repeating a generic title, so this fails it explicitly.
    _generic_frag = _draft_names_generic_role(subject, body)
    _quoted_ok = bool(_quoted_subject) and subject.lower() == _quoted_subject.strip().lower()
    _generic_ok = (not _is_generic_title(title)
                   and not (_generic_frag and not _quoted_ok))
    add("Role title is specific (not a generic recruitment category)", _generic_ok,
        title if _is_generic_title(title) else (_generic_frag or title))

    # 3. Greeting addressed properly (not starting mid-message / with the signature)
    head = body[:320]
    greet_ok = bool(re.search(r"\b(dear|hello|hi)\b", head, re.I))
    if greet_ok and company:
        greet_ok = any(x in head.lower() for x in ("hiring", "team", "manager", "recruit", "sir", "madam", "company"))
    add("Email opens with a proper greeting", greet_ok, head.splitlines()[0][:120] if head else "empty")

    # 4. Body: substantive multi-paragraph text, not blank/placeholder/signature-only
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    body_ok = (generator._meaningful(body, 120, 25)
               and not _has_placeholder(body)
               and len(paras) >= 2
               and body.endswith((".", "!", "?")))
    add("Email body is complete (multiple paragraphs, not just a signature)", body_ok,
        f"{len(body)} chars · {len(body.split())} words · {len(paras)} paragraph(s)")
    if body:
        _sig_first = None
        try:
            _sig_first = ((db.get_settings().get("email_signature") or "").strip().splitlines() or [""])[0].strip()
        except Exception:
            pass
        if _sig_first and body.lstrip().lower().startswith(_sig_first.lower()):
            add("Email is not just the sender signature", False, "body begins with the signature")

    # 5. Role title mentioned in the email body
    role_ok = bool(title_words & body_words) if title_words else ("position" in body.lower() or "role" in body.lower())
    add("Role title appears in the email body", role_ok, title)

    # 6. Personalised with confirmed profile facts (or attached-CV reference for a bare profile)
    facts_blob = " ".join(str(prof.get(k) or "") for k in ("summary", "skills", "experience", "education", "certifications"))
    if facts_blob.strip():
        overlap = _checklist_words(facts_blob) & body_words
        fact_ok = bool(overlap)
        if not fact_ok:
            fact_ok = bool(att_bytes) and ("attached cv" in body.lower() or "refer to" in body.lower())
        add("Body uses confirmed profile facts (not a generic blank template)", fact_ok,
            f"{len(overlap)} profile term(s) matched")
    else:
        fact_ok = bool(att_bytes) and ("attached cv" in body.lower() or "refer to" in body.lower())
        add("Minimal profile — body references the attached CV", fact_ok, "")

    # 7. Closing paragraph present (email isn't cut off before the closing)
    close_ok = bool(re.search(
        r"(?i)(thank you for your consideration|welcome the opportunity|look forward to|"
        r"available for an interview|would be glad|kind regards|best regards|yours sincerely|sincerely)", body))
    add("Email has a closing paragraph and is not cut off", close_ok, "")

    # 8. No placeholders or dangling ellipses anywhere in the draft
    ph_ok = not _has_placeholder(subject, body, cover)
    add("No placeholders or dangling ellipses (..., [...], {{...}})", ph_ok,
        "placeholder text found" if not ph_ok else "")

    # 9. Cover letter: complete letter with candidate contact + sign-off
    name = (prof.get("full_name") or "").strip()
    email = (prof.get("email") or "").strip()
    contact_ok = ((bool(name) and name.lower() in cover.lower())
                  or (bool(email) and email.lower() in cover.lower()))
    # A configured email signature already carries the sign-off + contact
    # details and is appended to every sent email — that signature prevails;
    # drafts must not fail (or duplicate it) for lacking the same block again
    # inside the cover-letter text.
    try:
        _sig_present = bool((db.get_settings().get("email_signature") or "").strip())
    except Exception:
        _sig_present = False
    _signoff_ok = bool(re.search(r"(?i)(kind regards|best regards|warm regards|yours sincerely|yours faithfully|sincerely|regards)", cover)) or _sig_present
    cover_ok = (generator._meaningful(cover, 150, 25)
                and not _has_placeholder(cover)
                and bool(re.search(r"\b(dear|hello|hi)\b", cover[:400], re.I))
                and (contact_ok or _sig_present)
                and _signoff_ok
                and (not title_words or bool(title_words & _checklist_words(cover))))
    add("Cover letter is complete with contact details and sign-off", cover_ok,
        f"{len(cover)} chars · contact {'yes' if contact_ok else ('via email signature' if _sig_present else 'missing')}")

    # 10. CV attached when one exists in Career Vault, and mentioned in the email
    if has_cv_doc is None:
        try:
            has_cv_doc = db.has_cv_document()
        except Exception:
            has_cv_doc = False
    if method != "email":
        add("CV/Resume available for the online form", True,
            "upload it on the employer's form" if has_cv_doc else "no CV uploaded yet")
    elif has_cv_doc:
        have_bytes = bool(att_bytes) and any((b or b"") for _n, b in att_bytes)
        mentions = bool(re.search(r"(?i)\b(cv|resume|curriculum vitae)\b", body))
        att_ok = have_bytes and bool(att_names) and mentions
        add("CV/Resume is attached and referenced in the email", att_ok,
            (", ".join(att_names) if att_names else "no attachment")
            + ("" if mentions else " · body never mentions the CV"))
    else:
        add("CV/Resume attachment (none uploaded in Career Vault — optional)", True, "no CV uploaded")

    # 11. Portfolio link: when the profile carries one (the CV header's
    # Portfolio: line, extracted into portfolio_url), the email body itself
    # must carry the exact link — employers open it from the message, and
    # the pre-send repair inserts it when a draft (e.g. an AI draft) omits
    # it. No portfolio configured -> nothing to require.
    _pf_url = str(prof.get("portfolio_url") or "").strip().rstrip(".,;")
    if not _pf_url:
        add("Portfolio link (none configured for this profile)", True, "")
    elif method == "email":
        _pf_core = _pf_url.rstrip("/")
        _pf_ok = (_pf_url in body or _pf_core in body)
        add("Portfolio link appears in the email body", bool(_pf_ok), _pf_url)
    else:
        _pf_core = _pf_url.rstrip("/")
        add("Portfolio link appears in the application (online form)",
            bool(_pf_url in cover or _pf_core in cover or _pf_url in body or _pf_core in body),
            _pf_url)

    return checks

def checklist_failures(checks):
    return [c["item"] + (f" ({c['detail']})" if c.get("detail") else "") for c in checks if not c["ok"]]

def checklist_summary(checks, failures=None):
    failures = checklist_failures(checks) if failures is None else failures
    passed = sum(1 for c in checks if c["ok"])
    if not failures:
        return f"passed {passed}/{len(checks)} checks"
    return f"failed {len(failures)}/{len(checks)}: " + "; ".join(failures[:4])

def application_checklist_for(app_row, profile=None, job=None):
    """Run the checklist against a stored application row (API/UI review)."""
    if not app_row: return []
    if isinstance(app_row, str):
        app_row = db.row("SELECT * FROM applications WHERE id=?", (app_row,))
    profile = profile or db.get_profile()
    job = job or db.row("SELECT * FROM jobs WHERE id=?", (app_row.get("job_id"),)) or {}
    att_b, att_n = _cv_attachments()
    return application_checklist(app_row.get("subject", ""), app_row.get("body", ""),
                                 app_row.get("cover_letter", ""), profile, job,
                                 app_row.get("recipient", "") if app_row.get("method") == "email" else "",
                                 att_b, att_n, method=app_row.get("method") or "email",
                                 app_id=app_row.get("id") or "", job_id=app_row.get("job_id") or "")

def _insert_paragraph_after_greeting(body, paragraph):
    paras = [p.strip() for p in re.split(r"\n\s*\n", (body or "").strip()) if p.strip()]
    if paras and re.match(r"^(dear|hello|hi)\b", paras[0], re.I):
        paras.insert(1, paragraph)
        return "\n\n".join(paras)
    return (paragraph + ("\n\n" + (body or "").strip() if (body or "").strip() else "")).strip()

_CORRECTION_CLOSING_RE = re.compile(
    r"(?im)^(?:I would welcome|I would be glad|Thank you for your|I look forward|"
    r"I am available|Kind regards|Best regards|Yours sincerely|Sincerely)\b")

def _insert_before_closing(body, sentence):
    body = (body or "").strip()
    m = _CORRECTION_CLOSING_RE.search(body)
    if m:
        before = body[:m.start()].rstrip()
        after = body[m.start():].lstrip()
        return (before + ("\n\n" if before else "") + sentence + "\n\n" + after).strip()
    return (body + ("\n\n" if body else "") + sentence).strip()

def repair_application_draft(gen, profile, job, recipient="", att_bytes=(), att_names=(),
                             method="email", style="standard", duplicate_ok=None):
    """Correct a draft that fails the checklist instead of bouncing it back.

    Missing pieces are added in place (greeting, role sentence, CV reference,
    closing, subject); placeholder/truncated drafts are regenerated from the
    confirmed profile. Returns (fixed_draft, repairs, checks)."""
    prof = profile or {}; jb = job or {}
    try:
        if _is_generic_title(jb.get("title") or ""):
            jb = _retitle_generic_job(jb, prof)
    except Exception:
        pass
    if not isinstance(gen, dict): gen = {}
    subject = (gen.get("subject") or "").strip()
    body = (gen.get("body") or "").strip()
    cover = (gen.get("cover_letter") or "").strip()
    repairs = []

    def checks_for(s, b, c):
        return application_checklist(s, b, c, prof, jb, recipient, att_bytes, att_names,
                                     method=method, duplicate_ok=duplicate_ok)

    def tpl():
        # AI-tailored regeneration (local AND cloud runs share this path):
        # never rebuild a failed draft from the stock local template when a
        # configured model can tailor it to this posting instead.
        try:
            g = _generate_smart(db.get_settings(), prof, jb,
                                att_names if method == "email" else [], style=style)
            if not generator.draft_is_complete(g):
                g = generator.generate(prof, jb, att_names if method == "email" else [], style=style)
        except Exception:
            g = generator.generate(prof, jb, att_names if method == "email" else [], style=style)
        return g.get("subject", ""), g.get("body", ""), g.get("cover_letter", "")

    checks = checks_for(subject, body, cover)
    fails = checklist_failures(checks)
    if not fails:
        return {"subject": subject, "body": body, "cover_letter": cover}, repairs, checks

    rebuilt = False
    if (_has_placeholder(subject, body, cover)
            or not generator._meaningful(body, 120, 25)
            or not generator._meaningful(cover, 150, 25)):
        subject, body, cover = tpl()
        rebuilt = True
        repairs.append("regenerated incomplete/placeholder draft from profile")
        checks = checks_for(subject, body, cover); fails = checklist_failures(checks)

    if fails:
        title = (jb.get("title") or "").strip() or "the position"
        company = (jb.get("company") or "").strip()
        def failing(prefix):
            return any(f.startswith(prefix) for f in fails)
        if failing("Subject is complete"):
            _quoted = discovery.find_subject_quote(jb.get("description") or "")
            if _quoted and subject.strip().lower() == _quoted.strip().lower():
                pass  # employer asked for this exact subject line
            else:
                name = (prof.get("full_name") or "").strip()
                subject = f"Application for {title} - {name}" if name else f"Application for {title}"
                repairs.append("corrected subject line")
        if failing("Email opens with a proper greeting"):
            greeting = f"Dear Hiring Team at {company}," if company else "Dear Hiring Team,"
            body = greeting + ("\n\n" + body.lstrip() if body else "")
            repairs.append("added proper greeting")
        if failing("Role title appears"):
            loc = (jb.get("location") or "").strip()
            addr = f" ({loc})" if loc and loc.lower() != "remote" else ""
            body = _insert_paragraph_after_greeting(
                body, f"I am writing to apply for the {title} position{addr}.")
            repairs.append("added role title sentence")
        if failing("CV/Resume is attached"):
            if att_bytes and att_names and not re.search(r"(?i)\b(cv|resume|curriculum vitae)\b", body):
                body = _insert_before_closing(body, "Please find my CV attached for your consideration.")
                repairs.append("added CV attachment reference")
        if failing("Portfolio link appears in the email body"):
            _pf_url = str(prof.get("portfolio_url") or "").strip().rstrip(".,;")
            if _pf_url:
                if _pf_url.lower().startswith("www."):
                    _pf_url = "https://" + _pf_url
                body = _insert_before_closing(body, f"My portfolio is available at {_pf_url}.")
                repairs.append("added portfolio link")
        if failing("Email has a closing paragraph"):
            body = (body.rstrip() + "\n\n"
                    "I would welcome the opportunity to discuss how my background fits this role. "
                    "I am available for an interview at your convenience. Thank you for your consideration.")
            repairs.append("added closing paragraph")
        if body and not body.endswith((".", "!", "?")):
            body += "."
            repairs.append("completed final sentence punctuation")
        checks = checks_for(subject, body, cover); fails = checklist_failures(checks)

    if fails and not rebuilt:
        t_subject, t_body, t_cover = tpl()
        t_checks = checks_for(t_subject, t_body, t_cover)
        t_fails = checklist_failures(t_checks)
        if len(t_fails) < len(fails):
            subject, body, cover = t_subject, t_body, t_cover
            checks, fails = t_checks, t_fails
            repairs.append("regenerated from profile to fix remaining checklist items")

    return {"subject": subject, "body": body, "cover_letter": cover}, repairs, checks

def _add_correction_note(body, has_cv=True):
    note = ("Please find my complete application below"
            + (", with my CV attached" if has_cv else "")
            + ". This replaces my earlier email, which was sent incomplete.")
    return _insert_paragraph_after_greeting(body, note)

def _apply_section_email(text):
    """Prefer an email in the posting's apply/method section over page chrome
    (headers/footers full of board contact addresses near 'Apply' nav links)."""
    low = (text or "").lower()
    markers = ("method of application", "mode of application", "how to apply",
               "application instructions", "application procedure", "send your application",
               "submit your application", "applications should be sent", "applications should be submitted",
               "qualified applicants", "qualified candidates", "interested candidates",
               "to apply", "apply now", "send your cv", "send your resume", "submit your cv",
               "submit your resume", "email your application", "email your cv")
    for marker in markers:
        start = 0
        while True:
            i = low.find(marker, start)
            if i < 0: break
            e = _usable_board_email(discovery.find_apply_email(text[i:i + 1000]))
            if e: return e
            start = i + len(marker)
    return ""

_DETAIL_CACHE_V = 4  # bump invalidates caches built with older extraction (v4 adds the fetched text)

def _detail_cache_get(url):
    if not url: return None
    try:
        r = db.row("SELECT * FROM detail_cache WHERE url=? AND v=?", (url, _DETAIL_CACHE_V))
    except Exception:
        return None
    if not r or not r.get("fetched_at"):
        return None
    try:
        ts = datetime.fromisoformat(r["fetched_at"])
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - ts > _DETAIL_CACHE_TTL:
            return None
    except Exception:
        return None
    return r

def _detail_cache_put(url, email, closing, quote, apply_url="", description=""):
    if not url: return
    try:
        db.execute("""INSERT INTO detail_cache(url,apply_email,closing_at,quote,fetched_at,apply_url,v,description)
                      VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET
                      apply_email=excluded.apply_email, closing_at=excluded.closing_at,
                      quote=excluded.quote, fetched_at=excluded.fetched_at,
                      apply_url=excluded.apply_url, v=excluded.v,
                      description=CASE WHEN excluded.description<>''
                                       THEN excluded.description ELSE detail_cache.description END""",
                   (url, email or "", closing or "", quote or "", db.now_iso(),
                    apply_url or "", _DETAIL_CACHE_V, (description or "")[:12000]))
    except Exception:
        pass

_GENERIC_TITLE_CORES = {
    "vacancies", "vacancy", "careers", "career", "jobs", "job", "job vacancies",
    "latest jobs", "latest vacancies", "fresh jobs", "new jobs", "new recruitment",
    "recruitment", "hiring", "open positions", "current vacancies", "join us",
    "work with us", "opportunities", "career opportunities", "jobs in kenya",
    "kenya jobs", "submit cvs", "submit cv", "submit your cv", "submit your cvs",
    "submit your application", "latest recruitment",
    "ongoing recruitment", "ongoing hiring", "continuous recruitment",
    "current recruitment", "ongoing vacancies",
    "call for applications", "applications invited", "invited applications",
    "vacancy announcement", "vacancy announcements", "job announcement",
    "announcement of vacancy", "we are hiring", "now hiring", "hiring now",
    "we're hiring", "open vacancies", "open vacancy", "new vacancies",
    "fresh vacancies", "latest vacancy", "current openings", "job openings",
    "openings", "job opportunities", "employment opportunities",
    "career opportunity", "opportunities in kenya", "several positions",
    "multiple positions", "various positions", "open roles",
    "ongoing recruitment drive", "mass recruitment", "general recruitment",
    "recruitment drive", "hiring drive", "continuous hiring",
    "talent pool", "general applications",
}
_GENERIC_TITLE_PREFIXES = ("submit cv", "submit your cv", "latest recruitment",
                           "new recruitment", "vacancies at", "careers at", "jobs at",
                           "latest jobs", "job vacancies", "ongoing recruitment",
                           "ongoing hiring", "continuous recruitment",
                           "current recruitment", "recruitment drive", "hiring drive",
                           "call for applications", "vacancy announcement",
                           "we are hiring", "now hiring", "hiring now",
                           "open vacancies", "open vacancy", "new vacancies",
                           "fresh vacancies", "openings at", "job opportunities",
                           "employment opportunities", "continuous hiring",
                           "mass recruitment", "general recruitment",
                           "several positions", "multiple positions",
                           "various positions", "open roles", "current openings",
                           "job openings")


def _is_generic_title(title):
    """Aggregator/category pages (MyJobMag/JobWebKenya) often carry no role at
    all in the title — 'Vacancies', 'Careers', 'Submit CVs – New Recruitment'.
    Such listings can never pass the title gate as-is, however target-shaped
    their body is."""
    core = re.split(r"[|\u2013\u2014\-:]", title or "")[0].strip().lower()
    core = re.sub(r"\s+at\s+.+$", "", core).strip()
    core = re.sub(r"\s*\([^)]*\)\s*$", "", core).strip()
    core = re.sub(r"\s+(?:19|20)\d{2}\s*$", "", core).strip()
    core = re.sub(r"[!.,]+$", "", core).strip()
    core = re.sub(r"\s+", " ", core)
    return core in _GENERIC_TITLE_CORES or any(
        core.startswith(p) for p in _GENERIC_TITLE_PREFIXES)


def _is_internship(job):
    """Internship/attachment/apprenticeship posting (title-led, with a couple
    of unambiguous description phrases). Graduate TRAINEE programmes are
    salaried entry roles and deliberately do NOT match — only true
    intern/attachment posts are skipped by unattended auto-approval."""
    title = ((job or {}).get("title") or "").lower()
    if re.search(r"\b(intern|internship|internships|attachee|attache|apprentice|apprenticeship|industrial attachment)\b", title):
        return True
    desc = (((job or {}).get("description") or "") + " " + ((job or {}).get("requirements") or "")).lower()
    return bool(re.search(r"industrial attachment|internship programme|internship program|attachment programme|attachment program", desc))


def _draft_names_generic_role(subject="", body=""):
    """Generic role fragment a frozen draft names ('Application for Ongoing
    Recruitment - Jane Doe' / 'apply for the Ongoing Recruitment position'),
    or '' — drafts written before a job was retitled keep the old wording."""
    frags = []
    m = re.search(r"application for\s+(.+?)(?:\s+-\s+|\s*$)", subject or "", re.I)
    if m:
        frags.append(m.group(1))
    m = re.search(r"apply for (?:the\s+)?(.+?)\s+position\b", body or "", re.I | re.S)
    if m:
        frags.append(m.group(1))
    for frag in frags:
        frag = re.sub(r"\s+", " ", (frag or "")).strip(" .,-–—")
        if frag and _is_generic_title(frag):
            return frag
    return ""


def _norm_role_text(s):
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9\u00e0-\u00ff]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _role_phrases(profile):
    phrases, seen = [], set()
    for term in discovery.hunt_terms(profile):
        ph = _norm_role_text((term or "").replace("-", " "))
        if ph and ph not in seen:
            seen.add(ph); phrases.append(ph)
    if isinstance(profile, dict):
        for seg in re.split(r"[,;\n]", profile.get("target_titles") or ""):
            ph = _norm_role_text(seg)
            if ph and ph not in seen:
                seen.add(ph); phrases.append(ph)
    return phrases


def _role_display(ph):
    return ph.title().replace(" And ", " & ")


_ROLE_MARKERS_BEFORE = ("method of application", "open jobs", "job title",
                        "position title", "role title", "we are hiring",
                        "hiring for", "vacancy for")
_ROLE_MARKERS_AFTER = ("job type", "qualification", "experience", "location",
                       "job field", "method of application", "key responsibilities",
                       "job purpose", "job summary", "reporting to", "deadline")
_ROLE_SEGMENT_WORDS = {"assistant", "officer", "clerk", "analyst", "manager",
                       "trainee", "intern", "cashier", "controller", "accountant",
                       "auditor", "associate", "administrator", "executive", "consultant"}
_GENERIC_ROLE_WORDS = {"assistant", "officer", "junior", "senior", "clerk", "manager",
                       "lead", "principal", "executive", "trainee", "associate",
                       "chief", "head", "staff", "control", "sales", "customer",
                       "client", "support", "service", "services", "operations",
                       "processing", "specialist", "administrator", "administration",
                       "merchant", "digital", "back", "office", "branch", "corporate",
                       "analyst", "reporting", "monitoring"}


def _extract_generic_role_title(profile, text, segment_only=False):
    """Specific target role evidenced by a generic-titled listing's detail
    text, or '' when none is evidenced. Two evidence tiers, both requiring
    real posting structure (never a bare mention in prose):
    1. a 'Method of Application <Role> Job Type' (or 'Job Title: <Role> ...')
       segment that carries a target root plus a role word — the role whose
       own detail section follows, e.g. 'Finance & Administration Assistant'
       on a 'Vacancies' page (preferred over list mentions);
    2. a target/hunt phrase sitting in a role-heading context (preceded by
       'Method of Application'/'Open Jobs'/... or followed by 'Job Type'/
       'Qualification'/... template markers)."""
    norm = _norm_role_text(text)
    if len(norm) < 40:
        return ""
    phrases = _role_phrases(profile)
    best = None
    for ph in (phrases if not segment_only else []):
        if ph not in norm:
            continue
        for m in re.finditer(r"(?<![a-z0-9])" + re.escape(ph) + r"(?![a-z0-9])", norm):
            before = norm[max(0, m.start() - 70):m.start()]
            after = norm[m.end():m.end() + 90]
            ctx = (2 if any(k in before for k in _ROLE_MARKERS_BEFORE) else 0) \
                + (2 if any(k in after for k in _ROLE_MARKERS_AFTER) else 0)
            if not ctx:
                continue
            cand = (ctx, len(ph), -m.start(), ph)
            if best is None or cand[:3] > best[:3]:
                best = cand
    _phrase_hit = _role_display(best[3]) if best else ""
    roots = set()
    for ph in phrases:
        for w in ph.split():
            if len(w) >= 3 and w not in _GENERIC_ROLE_WORDS:
                roots.add(w[:5] if len(w) >= 5 else w)
    for pat in (r"method of application ([a-z0-9 ]{3,70}?) job type",
                r"job title ([a-z0-9 ]{3,70}?) (?:job type|qualification|experience|location|job field)"):
        for m in re.finditer(pat, norm):
            seg = m.group(1).strip()
            words = seg.split()
            if not (2 <= len(words) <= 7) or not (set(words) & _ROLE_SEGMENT_WORDS):
                continue
            if any(any(w.startswith(r) or r.startswith(w) for r in roots) for w in words):
                return _role_display(seg)
    return _phrase_hit


def _retitle_generic_job(job, profile, text=None):
    """Replace a listing title that does not itself evidence a target role
    (generic aggregator titles like 'Vacancies', or vague/specific titles
    matching no hunt phrase/root) with the specific target role its detail
    text evidences (see _extract_generic_role_title), persisting the fix on
    stored rows. Titles that already match a target role are never touched,
    a bare prose mention in the body is not enough (role-heading context is
    required), and scoring, the requirements gate, dedupe and checklist all
    still apply unchanged."""
    if not isinstance(job, dict):
        return job
    _generic = _is_generic_title(job.get("title") or "")
    # Employer-style learning: employers whose listings scans have seen use
    # generic aggregator titles get full retitle evidence for vague titles
    # too — but a title carrying an exact hunt phrase still never retitles.
    _style_generic = False
    try:
        _style_generic = _company_generic_style(job.get("company") or "")
    except Exception:
        pass
    if not _generic:
        try:
            _tl = (job.get("title") or "").lower()
            _exact = any(t.replace("-", " ") in _tl for t in discovery.hunt_terms(profile))
        except Exception:
            _exact = False
        if _exact:
            return job
        if not _style_generic:
            try:
                if discovery.hunt_title_match(profile, job):
                    return job
            except Exception:
                return job
    _txt = text if text else " ".join(
        [job.get("description") or "", job.get("requirements") or ""])
    try:
        # A specific title naming a different role ("Pharmacist", "Operations
        # Support Engineer") is only replaced when the posting's own
        # Method/Job-Title section evidences a target role — a passing body
        # mention must never overwrite it. Generic titles, which evidence no
        # role at all, may also use heading-context phrase evidence — as may
        # vague titles from employers learned to use generic aggregator style.
        _role = _extract_generic_role_title(profile, _txt,
                                            segment_only=not (_generic or _style_generic))
    except Exception:
        return job
    if not _role:
        return job
    if job.get("id"):
        try:
            db.execute("UPDATE jobs SET title=? WHERE id=?", (_role, job["id"]))
        except Exception:
            pass
    return {**job, "title": _role}


def _detail_enrich(job, force=False):
    """Fetch/read the posting detail once for application email, actual
    application URL, deadline, quoted subject and fuller description.
    Returns (email, closing, quote, text, fetched, apply_url) — fetched=True
    only when the detail page was actually retrieved this call. Results are
    cached on the job row (enriched_at) and, for not-yet-saved cloud
    listings, in detail_cache for 24h. An already-stored valid employer
    email/apply_url is never erased when the detail page omits it."""
    url = (job.get("url") or "").strip()
    desc = job.get("description") or ""
    jid = job.get("id") or ""
    stored_email = _usable_board_email((job.get("apply_email") or "").strip())
    stored_url = (job.get("apply_url") or "").strip()
    cached = None
    if jid:
        try:
            cached = db.row("SELECT enriched_at, description, apply_email, closing_at, apply_url FROM jobs WHERE id=?", (jid,))
        except Exception:
            cached = None
        if cached and not stored_email:
            stored_email = _usable_board_email((cached.get("apply_email") or "").strip())
        if cached and not stored_url:
            stored_url = (cached.get("apply_url") or "").strip()
        if cached and cached.get("enriched_at") and not force:
            d = cached.get("description") or desc
            em = (stored_email or _apply_section_email(d) or
                  _usable_board_email(discovery.find_apply_email(d)))
            return em, (cached.get("closing_at") or "")[:10], discovery.find_subject_quote(d), d, False, stored_url
    stored_closing = ((cached or {}).get("closing_at") or job.get("closing_at") or "")[:10]
    if not url:
        return stored_email, stored_closing, discovery.find_subject_quote(desc), desc, False, stored_url
    src = (job.get("source") or "").strip()
    if src == "Fuzu":
        # Fuzu cards are JSON-LD; extract_detail_text() only sees page chrome.
        _fz = discovery.fuzu_detail({**job, "apply_email": stored_email or ""})
        _fz_email = _usable_board_email((_fz.get("apply_email") or "").strip())
        _fz_au = ((_fz.get("apply_url") or "").strip() or stored_url)
        _fz_desc = (_fz.get("description") or desc)[:12000]
        _fz_closing = (_fz.get("closing_at") or "")[:10] or stored_closing
        if jid:
            try:
                db.execute("""UPDATE jobs SET
                  apply_email=CASE WHEN ?<>'' THEN ? ELSE apply_email END,
                  apply_url=CASE WHEN ?<>'' THEN ? ELSE apply_url END,
                  closing_at=CASE WHEN ?<>'' THEN ? ELSE closing_at END,
                  description=CASE WHEN ?<>'' THEN ? ELSE description END,
                  enriched_at=?, last_verified=? WHERE id=?""",
                  (_fz_email, _fz_email, _fz_au, _fz_au, _fz_closing, _fz_closing, _fz_desc, _fz_desc,
                   db.now_iso(), db.now_iso(), jid))
            except Exception:
                pass
        else:
            _detail_cache_put(url, _fz_email, _fz_closing, discovery.find_subject_quote(_fz_desc), _fz_au, _fz_desc)
        return (_fz_email or stored_email, _fz_closing,
                discovery.find_subject_quote(_fz_desc), _fz_desc, True, _fz_au)
    if src in ("Remotive", "RemoteOK", "Arbeitnow", "CareerPoint Kenya"):
        # Public API/feed sources already deliver the full posting body; a
        # detail-page fetch would only add page chrome and false emails.
        return (stored_email, discovery.find_deadline(desc) or stored_closing,
                discovery.find_subject_quote(desc), desc, False, stored_url)
    if not jid and not force:
        c = _detail_cache_get(url)
        if c is not None:
            em = _usable_board_email(c.get("apply_email") or "") or stored_email
            return em, (c.get("closing_at") or "")[:10], c.get("quote") or "", (c.get("description") or ""), False, (c.get("apply_url") or stored_url)
    # Generic-titled (or generic-style-employer) pages jump the shared
    # fetch queue: their detail page is the only place the employer
    # email and the real role title exist, and they starve at the back
    # of relevance order otherwise.
    _prio = 1
    try:
        if _is_generic_title(job.get("title") or "") or _company_generic_style(job.get("company") or ""):
            _prio = 0
    except Exception:
        pass
    _DETAIL_GATE.acquire(_prio)
    try:
        raw = discovery._fetch_html_browser(url, timeout=15)
    except Exception:
        return stored_email, stored_closing, discovery.find_subject_quote(desc), desc, False, stored_url
    finally:
        _DETAIL_GATE.release()
    text = discovery.extract_detail_text(raw, src, url)
    full_text = discovery.strip_html(raw) if text != discovery.strip_html(raw) else text
    email = _usable_board_email(_apply_section_email(text) or discovery.find_apply_email(text))
    if not email:
        for _cf in discovery.decode_cf_emails(raw):
            email = _usable_board_email(_cf)
            if email:
                break
    email = email or stored_email
    closing = discovery.find_deadline(text) or discovery.find_deadline(full_text) or stored_closing
    quote = discovery.find_subject_quote(text) or discovery.find_subject_quote(full_text)
    apply_url = discovery.find_apply_url(raw, url) or stored_url
    fuller = text[:12000]
    if jid:
        _set_desc = bool(fuller) and _prefer_detail_text(desc or "", fuller, job.get("title") or "") == fuller
        try:
            db.execute("""UPDATE jobs SET
                apply_email = CASE WHEN ? <> '' THEN ? ELSE apply_email END,
                apply_url = CASE WHEN ? <> '' THEN ? ELSE apply_url END,
                closing_at = CASE WHEN ? <> '' THEN ? ELSE closing_at END,
                description = CASE WHEN ? THEN ? ELSE description END,
                enriched_at = ?, last_verified = ?
                WHERE id = ?""",
                (email, email, apply_url, apply_url, closing, closing, _set_desc, fuller, db.now_iso(), db.now_iso(), jid))
        except Exception:
            pass
        # Unsaved duplicate listings of the same page reuse this fetch
        # (text included) from the 24h cache instead of refetching.
        _detail_cache_put(url, email, closing, quote, apply_url, fuller)
    else:
        _detail_cache_put(url, email, closing, quote, apply_url, fuller)
    return email, closing, quote, fuller, True, apply_url

def _enrich_job_listing_ex(job, force=False):
    """(email, closing, quote, fetched): fetched=True only when the detail
    page was actually retrieved this call. Callers must not apply no-email
    cooldowns on fetched=False caused by a network failure — the next scan
    should simply retry (self-healing after wifi/internet disruptions)."""
    _em, _cl, _q, _txt, _fetched, _au = _detail_enrich(job, force=force)
    return _em, _cl, _q, _fetched

def _enrich_job_listing(job, force=False):
    """Backwards-compatible wrapper: (email, closing, quote)."""
    email, closing, quote, _txt, _fetched, _au = _detail_enrich(job, force=force)
    return email, closing, quote

def _prepare_application_impl(job_id, profile, auto_approve=False):
    """Create draft application (or handoff). Returns application row or None.
    Duplicate-safe: one application per job (also across cross-site dup jobs,
    which resolve to the same job row). Email jobs -> Prepared when the agent
    auto-approves them, else Awaiting approval for the user's Approve button.
    Form jobs -> Manual handoff."""
    job = db.row("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job: return None
    if (job.get("status") or "") == "discarded": return None  # user threw this listing away — stays thrown away
    _psf, _psa = db.profile_scope("profile_id", "")
    existing = db.row(f"SELECT * FROM applications WHERE job_id=? AND ({_psf})", [job_id] + list(_psa))
    if existing: return existing  # idempotent per workspace: no duplicate drafts/handoffs/events
    # Retitle aggregator-category listings from their own detail text before
    # drafting, so the draft names the evidenced role — never "Ongoing
    # Recruitment". Still generic afterwards: the checklist fails it (never
    # auto-approved) and the final send gate blocks it.
    job = _retitle_generic_job(job, profile)
    # Sent-duplicate guard (same rule as the scan path): never prepare a
    # second draft for a position already submitted to this employer.
    _sent_dup = _find_sent_duplicate_by_company(
        job.get("company") or "", job.get("title") or "",
        location=(job.get("location") or ""))
    if not _sent_dup:
        _rec_dup = _usable_board_email((job.get("apply_email") or "").strip())
        if _rec_dup:
            _sent_dup = _find_sent_duplicate(
                _rec_dup, job.get("title") or "",
                location=(job.get("location") or ""), exclude_job_id=job_id)
    if _sent_dup:
        _mark_fresh_state(job_id, "applied",
                          f"same position already sent (application {_sent_dup.get('id','')})", 0)
        db.log_activity("apply",
                        f"Skipped already-sent job: {job.get('title','')} at {job.get('company','')}",
                        "Same employer + position already submitted — duplicate draft suppressed.")
        return None
    settings = db.get_settings()
    att_bytes, att_names = _cv_attachments()
    # Only the employer's LISTED email may be a recipient: a board service
    # address picked up from a listing excerpt (services@myjobmag…) is not
    # it — discard and fall through to detail-page enrichment / handoff.
    email = _usable_board_email((job.get("apply_email") or "").strip())
    if email: job = dict(job, apply_email=email)
    _origin = "cloud" if _cloud_mode() else "local"
    has_url = bool((job.get("url") or "").strip())
    subject_quote = ""
    closing = (job.get("closing_at") or "")[:10]
    if not email and has_url:
        _em, _closing, subject_quote = _enrich_job_listing(job)
        _fresh_job = db.row("SELECT * FROM jobs WHERE id=?", (job_id,))
        if _fresh_job: job = _fresh_job
        if _em:
            email = _em; job = dict(job, apply_email=_em)
        if _closing:
            closing = _closing; job = dict(job, closing_at=_closing)
        job = _retitle_generic_job(job, profile)
    if closing and closing < datetime.now(timezone.utc).date().isoformat():
        db.execute("UPDATE jobs SET status='expired', closing_at=? WHERE id=?", (closing, job_id))
        db.log_activity("apply", f"Skipped expired job: {job.get('title','')}",
                        f"Deadline {closing} has passed — not prepared (no manual handoff for a closed vacancy).")
        return None
    if email:
        gen = _generate_smart(settings, profile, job, att_names)
        gen, repairs, checks = repair_application_draft(gen, profile, job, email,
                                                        att_bytes, att_names, method="email")
        if subject_quote:
            gen = {**gen, "subject": subject_quote[:200]}
            checks = application_checklist(gen.get("subject", ""), gen.get("body", ""), gen.get("cover_letter", ""),
                                           profile, job, email, att_bytes, att_names)
            if checklist_failures(checks):
                gen, _more, checks = repair_application_draft(
                    gen, profile, job, email, att_bytes, att_names, method="email")
                repairs.extend(_more)
        fails = checklist_failures(checks)
        # Defence in depth (v1.1.32): internships/attachments are NEVER
        # auto-approved by any caller — the draft waits for the user's
        # own Approve. (Manual approval via the UI still works.)
        _internship = _is_internship(job)
        _approved = bool(auto_approve and not fails and not _internship)
        status = "Prepared" if _approved else "Awaiting approval"
        aid = db.new_id(); ts = db.now_iso()
        db.execute("""INSERT OR IGNORE INTO applications(id,job_id,status,method,recipient,subject,body,
          cover_letter,attachments,prepared_at,origin,created_at,updated_at,profile_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          (aid, job_id, status, "email", email, gen["subject"], gen["body"],
           gen["cover_letter"], json.dumps(att_names), ts, _origin, ts, ts, db.active_profile_id()))
        app = db.row("SELECT * FROM applications WHERE id=?", (aid,))
        if not app:
            return None  # INSERT OR IGNORE lost a race — never crash the worker
        db.add_event(app["id"], "Prepared",
                     f"Draft prepared for {email} · attachments: {', '.join(att_names) or 'none'} · checklist {checklist_summary(checks)}"
                     + (" · AUTO-APPROVED by agent (approval policy)" if _approved
                        else (" · AUTO-APPROVAL WITHHELD — awaiting review" if auto_approve else " · awaiting your approval")))
        if repairs:
            db.add_event(app["id"], "Checklist auto-corrected", "; ".join(repairs))
            db.log_activity("apply", "Checklist auto-corrected before approval",
                            f"{job.get('title','')} at {job.get('company','')} — {'; '.join(repairs)}")
        if fails:
            db.add_event(app["id"], "Checklist failed",
                         "; ".join(fails))
            db.log_activity("apply", "Pre-approval checklist failed",
                            f"{job.get('title','')} at {job.get('company','')} — {'; '.join(fails[:5])}")
        # artifact file (email draft + cover letter + checklist for review)
        art = db.GENERATED_DIR / f"{app['id']}.txt"
        art.write_text("Subject: " + gen["subject"] + "\nTo: " + email + "\n\n" + gen["body"]
                       + "\n\n--- COVER LETTER ---\n" + gen["cover_letter"]
                       + "\n\n--- CHECKLIST (" + checklist_summary(checks) + ") ---\n"
                       + "\n".join(("✓ " if c["ok"] else "✗ ") + c["item"]
                                   + (f" — {c['detail']}" if c.get("detail") else "")
                                   for c in checks) + "\n", encoding="utf-8")
        db.execute("UPDATE applications SET artifact_path=? WHERE id=?", (str(art), app["id"]))
        return app
    # Online form / no explicit email -> manual handoff (never claim submitted)
    aid = db.new_id(); ts = db.now_iso()
    # Manual form text: no "Attached:" line — the user uploads files in the portal.
    gen = _generate_smart(settings, profile, job, [])
    if not generator.draft_is_complete(gen):
        gen = generator.generate(profile, job, [])
    if subject_quote: gen = {**gen, "subject": subject_quote[:200]}
    db.execute("""INSERT OR IGNORE INTO applications(id,job_id,status,method,recipient,subject,body,
      cover_letter,attachments,prepared_at,origin,created_at,updated_at,profile_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
      (aid, job_id, "Manual action required", "manual", "", gen["subject"], gen["body"],
       gen["cover_letter"], json.dumps(att_names), ts, _origin, ts, ts, db.active_profile_id()))
    app = db.row("SELECT * FROM applications WHERE id=?", (aid,))
    if not app: return None
    if db.row("SELECT id FROM handoffs WHERE job_id=? LIMIT 1", (job_id,)):
        return app  # handoff already exists (e.g. concurrent scans raced) — never duplicate it
    reason = "No employer-published application email in the listing — complete the online form yourself" if has_url \
        else "No application email or URL in the listing — verify the source before applying"
    db.execute("""INSERT INTO handoffs(id,job_id,application_id,url,reason,remaining,status,deadline,created_at)
      VALUES(?,?,?,?,?,?,?,?,?)""",
      (db.new_id(), job_id, app["id"], job.get("url",""), reason,
       "Open the link, complete the form, upload your CV (" + (", ".join(att_names) or "upload from Career Vault") + "), then mark this handoff complete.",
       "pending", job.get("closing_at",""), ts))
    db.add_event(app["id"], "Manual handoff created", reason)
    db.log_activity("handoff", f"Manual handoff: {job.get('title','')}", f"{job.get('company','')} — {reason}")
    return app

def prepare_application(job_id, profile, auto_approve=False):
    """Thread-safe public entry (pipeline workers call concurrently)."""
    with _PREPARE_LOCK:
        return _prepare_application_impl(job_id, profile, auto_approve=auto_approve)

def submit_application(app_id, settings=None, profile=None):
    """Guarded public entry: duplicate check + SMTP send + status update are
    serialized so two quick clicks/queues can never both deliver the email."""
    with _SEND_LOCK:
        return _submit_application_locked(app_id, settings=settings, profile=profile)

def _submit_application_locked(app_id, settings=None, profile=None):
    """Email setup is MANDATORY for sending: without complete SMTP settings
    the send is refused (logged) and the draft stays unsent. Returns (ok, detail)."""
    settings = settings or db.get_settings()
    profile = profile or db.get_profile()
    app = db.row("SELECT * FROM applications WHERE id=?", (app_id,))
    if not app: return False, "application not found"
    if app["status"] == "Submitted" or app.get("submitted_at"):
        return False, "already submitted — duplicate send blocked"
    if app.get("method") != "email" or not app.get("recipient"):
        return False, "no verified email recipient — this application needs the manual handoff flow"
    # Last line of defence: applications go ONLY to the employer's listed
    # email — never to a job-board service address (even if an older draft
    # was prepared with one before this guard existed).
    if not _usable_board_email(app.get("recipient") or ""):
        db.add_event(app_id, "Send blocked — board service address",
                     f"Recipient {app['recipient']} is a job-board service address, not the employer's listed application email — not sent.")
        db.log_activity("email", "Send blocked: board service address",
                        f"{app.get('subject','')} → {app['recipient']} (not the employer's listed email)")
        return False, "board-service-address"
    # Approval gate: nothing sends before approval (manual or auto-approved).
    if app["status"] == "Awaiting approval":
        db.add_event(app_id, "Send blocked — approval required", "Approve this draft first (or let the agent auto-approve in Hybrid/Auto mode).")
        return False, "approval-required"
    if app["status"] != "Prepared":
        return False, f"not approved/prepared (status: {app['status']})"
    _job = db.row("SELECT * FROM jobs WHERE id=?", (app["job_id"],)) or {}
    # Last line of defence against generic titles ("Application for Ongoing
    # Recruitment"): retitle from the posting's own evidence, regenerate a
    # stale draft that still names the generic category, and block the send
    # (back to Awaiting approval) when no specific role is evidenced. This
    # covers every path — cloud queue, local Approve, manual submit — since
    # all sends funnel through here.
    _job = _retitle_generic_job(_job, profile)
    _quoted_subj = discovery.find_subject_quote(_job.get("description") or "")
    _quoted_ok = bool(_quoted_subj) and (app.get("subject") or "").strip().lower() == _quoted_subj.strip().lower()
    _generic_frag = _draft_names_generic_role(app.get("subject", ""), app.get("body", ""))
    if _is_generic_title(_job.get("title") or "") or (_generic_frag and not _quoted_ok):
        _regen_ok = False
        if not _is_generic_title(_job.get("title") or ""):
            try:
                _att0_bytes, _att0_names = _cv_attachments()
                _rg = _generate_smart(settings, profile,
                                      {**_job, "apply_email": app.get("recipient", "")}, _att0_names)
                _rg, _rr, _rc = repair_application_draft(
                    _rg, profile, _job, app.get("recipient", ""), _att0_bytes, _att0_names,
                    method="email", duplicate_ok=True)
                if (not _draft_names_generic_role(_rg.get("subject", ""), _rg.get("body", ""))
                        and not checklist_failures(_rc)):
                    db.execute("""UPDATE applications SET subject=?, body=?, cover_letter=?,
                                  attachments=?, updated_at=? WHERE id=?""",
                               (_rg["subject"], _rg["body"], _rg["cover_letter"],
                                json.dumps(_att0_names), db.now_iso(), app_id))
                    app = db.row("SELECT * FROM applications WHERE id=?", (app_id,))
                    db.add_event(app_id, "Draft regenerated before send — generic title replaced",
                                 f"Role retitled to '{_job.get('title','')}'; regenerated draft "
                                 f"before sending. Repairs: {'; '.join(_rr) or 'none'}.")
                    _regen_ok = True
            except Exception:
                _regen_ok = False
        if not _regen_ok:
            _generic_what = _job.get("title") or _generic_frag or "generic category"
            db.execute("UPDATE applications SET status='Awaiting approval', updated_at=? WHERE id=?",
                       (db.now_iso(), app_id))
            db.add_event(app_id, "Send blocked — generic role title",
                         f"Posting title '{_generic_what}' names no specific role and its detail "
                         f"text evidences none — not sent. Retitle the job to the specific role "
                         f"or discard it, then regenerate the draft.")
            db.log_activity("email", "Send blocked: generic role title",
                            f"{app.get('subject','')} → {app.get('recipient','')}")
            return False, "generic-title"
    # Hard duplicate-email gate: the same recipient may get DIFFERENT positions,
    # but never the same position again (e.g. the same vacancy syndicated on
    # MyJobMag + Corporate Staffing under two URLs).
    _dup = _find_sent_duplicate(app.get("recipient") or "", _job.get("title") or "",
                                location=(_job.get("location") or ""),
                                exclude_app_id=app_id, exclude_job_id=app.get("job_id") or "")
    if _dup is None:
        # Cross-channel: same employer + position + city already sent via a
        # form (or a different recipient address) — still a duplicate.
        _dup = _find_sent_duplicate_by_company(_job.get("company") or "", _job.get("title") or "",
                                               location=(_job.get("location") or ""),
                                               exclude_app_id=app_id)
    if _dup:
        _dup_detail = (f"Position '{_job.get('title','')}' was already emailed to {_dup.get('recipient','')} "
                       f"(application {_dup.get('id','')}, sent {_dup.get('submitted_at') or 'earlier'}) - "
                       f"duplicate send blocked; only a different position or a different city may be sent.")
        db.add_event(app_id, "Send blocked - duplicate email for same position", _dup_detail)
        db.log_activity("email", "Send blocked: duplicate email for same position",
                        f"{_job.get('title','')} at {_job.get('company','')}  {app['recipient']} "
                        f"(already sent as application {_dup.get('id','')})")
        return False, "duplicate-position-email"
    # re-read current attachments (CV may have changed)
    att_bytes, att_names = _cv_attachments()
    if not att_bytes and db.has_cv_document():
        db.add_event(app_id, "Send blocked — CV attachment unavailable",
                     "A CV is in Career Vault but its file could not be read — application NOT sent without the CV.")
        db.log_activity("email", "Send blocked: CV attachment unavailable",
                        f"{app.get('subject','')} → {app['recipient']} (vault file missing)")
        return False, "cv-attachment-missing"
    # Final pre-send checklist: re-run against the stored draft, current
    # profile/job and current CV bytes right before any email leaves. If the
    # draft is incomplete, correct the missing pieces in place and send the
    # corrected version instead of bouncing it back to review.
    _checks = application_checklist(app.get("subject", ""), app.get("body", ""), app.get("cover_letter", ""),
                                    profile, _job, app.get("recipient", ""), att_bytes, att_names,
                                    app_id=app_id, job_id=app.get("job_id") or "", duplicate_ok=True)
    _draft_ok = generator.draft_is_complete({"subject": app.get("subject", ""), "body": app.get("body", ""),
                                             "cover_letter": app.get("cover_letter", "")})
    if not _draft_ok or checklist_failures(_checks):
        _fixed, _repairs, _checks = repair_application_draft(
            {"subject": app.get("subject", ""), "body": app.get("body", ""), "cover_letter": app.get("cover_letter", "")},
            profile, _job, app.get("recipient", ""), att_bytes, att_names, method="email", duplicate_ok=True)
        if _repairs:
            db.execute("""UPDATE applications SET subject=?, body=?, cover_letter=?, attachments=?, updated_at=?
                          WHERE id=?""",
                       (_fixed["subject"], _fixed["body"], _fixed["cover_letter"], json.dumps(att_names),
                        db.now_iso(), app_id))
            app = db.row("SELECT * FROM applications WHERE id=?", (app_id,))
            db.add_event(app_id, "Checklist auto-corrected before send", "; ".join(_repairs))
            db.log_activity("email", "Checklist auto-corrected before send",
                            f"{_job.get('title','')} at {_job.get('company','')} — {'; '.join(_repairs)}")
        if not generator.draft_is_complete({"subject": app.get("subject", ""), "body": app.get("body", ""),
                                            "cover_letter": app.get("cover_letter", "")}):
            db.add_event(app_id, "Send blocked — incomplete draft",
                         "Draft subject/body is empty or a placeholder and could not be auto-corrected.")
            db.log_activity("email", "Send blocked: incomplete draft",
                            f"{app.get('subject','')} → {app['recipient']} (empty/placeholder body)")
            return False, "incomplete-draft"
        _fails = checklist_failures(_checks)
        if _fails:
            db.add_event(app_id, "Send blocked — checklist failed", "; ".join(_fails))
            db.log_activity("email", "Send blocked: checklist failed",
                            f"{app.get('subject','')} → {app['recipient']} — {'; '.join(_fails[:4])}")
            return False, "checklist-failed: " + "; ".join(_fails[:3])
    missing = mailer.smtp_missing(settings)
    if missing:
        db.add_event(app_id, "Send blocked — email setup required",
                     "Missing: " + ", ".join(missing) + ". Configure email in Settings to send.")
        db.log_activity("email", "Send blocked: email setup incomplete",
                        f"Missing {', '.join(missing)} — application NOT sent")
        return False, "smtp-not-configured"
    try:
        ref = mailer.send_email(settings, profile, app, att_bytes)
    except Exception as e:
        db.add_event(app_id, "Send failed", f"{type(e).__name__}: {e}")
        db.log_activity("email", "Application send failed", f"{app.get('subject','')} — {e}")
        return False, f"{type(e).__name__}: {e}"
    ts = db.now_iso()
    db.execute("UPDATE applications SET status='Submitted',provider_ref=?,submitted_at=?,updated_at=?,attachments=? WHERE id=?",
               (ref, ts, ts, json.dumps(att_names), app_id))
    db.add_event(app_id, "Submitted by email", f"To {app['recipient']} · ref {ref} · attachments: {', '.join(att_names) or 'none'}")
    db.log_activity("email", "Application sent", f"{app.get('subject','')} → {app['recipient']}")
    notify.push("email", "Application sent ✓", f"{app.get('subject','')} → {app['recipient']}", "applications")
    return True, "sent"

# -- cloud scheduled report ---------------------------------------------------
def build_report(since_iso="", cloud_only=None):
    """Plain-text activity report for the window since `since_iso` (default 24h):
    scans, sent/prepared/failed applications, employer replies.

    In cloud mode the report covers ONLY scheduled cloud-run work
    (agent_runs.mode='cloud', applications/messages.origin='cloud') — the
    synced database also holds this PC's local history, which must never be
    reported as cloud work. Local interactive reports keep the full picture."""
    if cloud_only is None: cloud_only = _cloud_mode()
    _run_f = " AND mode='cloud'" if cloud_only else ""
    _app_f = " AND a.origin='cloud'" if cloud_only else ""
    _prep_f = " AND origin='cloud'" if cloud_only else ""
    _msg_f = " AND origin='cloud'" if cloud_only else ""
    since = since_iso or (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    runs = db.rows(f"SELECT started_at, detail, jobs_found FROM agent_runs WHERE started_at>=?{_run_f} ORDER BY started_at", (since,))
    fetched = sum(r.get("jobs_found") or 0 for r in runs)
    sent_rows = db.rows(f"""SELECT a.recipient, a.provider_ref, a.submitted_at, j.title, j.company
                           FROM applications a JOIN jobs j ON j.id=a.job_id
                           WHERE a.submitted_at>=?{_app_f} ORDER BY a.submitted_at""", (since,))
    prepared = db.row(f"SELECT COUNT(*) c FROM applications WHERE prepared_at>=?{_prep_f}", (since,))["c"]
    failed = db.rows(f"""SELECT e.detail, j.title, j.company FROM app_events e
                         JOIN applications a ON a.id=e.application_id JOIN jobs j ON j.id=a.job_id
                         WHERE e.event='Send failed' AND e.created_at>=?{_app_f} ORDER BY e.created_at""", (since,))
    replies = db.rows(f"SELECT category, COUNT(*) c FROM messages WHERE created_at>=?{_msg_f} GROUP BY category ORDER BY c DESC", (since,))
    lines = [f"JobPilot AI {'cloud-run' if cloud_only else 'local'} report",
             f"Scope: {'scheduled cloud runs only (local PC work excluded)' if cloud_only else 'local/interactive runs on this PC'}",
             f"Window: since {since}",
             f"Scans run: {len(runs)} · jobs fetched: {fetched}",
             f"Applications prepared: {prepared} · sent: {len(sent_rows)} · failed sends: {len(failed)}", ""]
    if sent_rows:
        lines.append("Sent:")
        for r in sent_rows:
            lines.append(f"  - {r.get('title','')} at {r.get('company','')} -> {r.get('recipient','')} ({r.get('submitted_at','')}) ref {r.get('provider_ref','')}")
        lines.append("")
    if failed:
        lines.append("Failed sends:")
        for r in failed:
            lines.append(f"  - {r.get('title','')} at {r.get('company','')}: {r.get('detail','')}")
        lines.append("")
    lines.append("Employer replies by category: " + (", ".join(f"{r['category']}={r['c']}" for r in replies) or "none"))
    # Per-source funnel (raw fetched -> with-email -> new) from hunt health,
    # so a dead/quiet source is visible in the daily report, not just totals.
    try:
        _health = discovery._hunt_state_get("health", {}) or {}
        if isinstance(_health, dict) and _health:
            lines.append("")
            lines.append("Source funnel (last run per source):")
            for _sname in sorted(_health):
                _h = _health.get(_sname) or {}
                if not isinstance(_h, dict):
                    continue
                lines.append(f"  - {_sname}: fetched={_h.get('last_fetched', 0)} "
                             f"with-email={_h.get('last_with_email', 0)} new={_h.get('last_new', 0)}"
                             + (f" error={_h.get('last_error')}" if _h.get("last_error") else ""))
    except Exception:
        pass
    # Daily auto-discovered sources in the window (checked/added counts).
    try:
        _adh = discovery._hunt_state_get("auto_discover_history", []) or []
        _win = [e for e in _adh if isinstance(e, dict)
                and str(e.get("date") or "") >= (since or "")[:10]]
        if _win:
            _checked = sum(int(e.get("checked") or 0) for e in _win)
            _added_all = [a for e in _win for a in (e.get("added") or []) if isinstance(a, dict)]
            lines.append("")
            lines.append(f"Auto-discovered sources: checked {_checked} candidate(s) "
                         f"over {len(_win)} day(s), added {len(_added_all)}:")
            for _a in _added_all:
                lines.append(f"  - {_a.get('name','')} ({_a.get('kind','')}) {_a.get('url','')}")
            if not _added_all:
                lines.append("  - none passed live validation in this window")
    except Exception:
        pass
    # Daily source maintenance in the window (probed/healed/retired).
    try:
        _mh = discovery._hunt_state_get("source_maintenance_history", []) or []
        _mwin = [e for e in _mh if isinstance(e, dict)
                 and str(e.get("date") or "") >= (since or "")[:10]]
        if _mwin:
            _probed = sum(int(e.get("probed") or 0) + int(e.get("probed_pages") or 0) for e in _mwin)
            _healed = [h for e in _mwin for h in (e.get("healed") or [])]
            _retired = [d for e in _mwin for d in (e.get("disabled") or []) if isinstance(d, dict)]
            lines.append("")
            lines.append(f"Source maintenance: probed {_probed} suspect source(s) "
                         f"over {len(_mwin)} day(s), healed {len(_healed)}, retired {len(_retired)}:")
            for _hname in _healed:
                lines.append(f"  - healed {_hname}")
            for _d in _retired:
                lines.append(f"  - retired {_d.get('name','')} ({_d.get('reason','')})"
                             + (f" {_d.get('url','')}" if _d.get("url") else ""))
            if not _healed and not _retired:
                lines.append("  - no source needed repair in this window")
    except Exception:
        pass
    lines.append("")
    lines.append("Recent scan details:")
    for r in runs[-5:]:
        lines.append(f"  - {r.get('started_at','')}: {r.get('detail','')}")
    return "\n".join(lines) + "\n"

def send_report(settings=None, since_iso=""):
    """Build the report, save it under data/reports/, and email it to the
    configured report address when SMTP is ready. Returns a summary dict."""
    settings = settings if settings is not None else db.get_settings()
    text = build_report(since_iso)
    rdir = Path(db.DATA_DIR) / "reports"
    try:
        rdir.mkdir(parents=True, exist_ok=True)
        rpath = rdir / f"report-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.txt"
        rpath.write_text(text, encoding="utf-8")
    except Exception:
        rpath = None
    recipient = (settings.get("report_email") or "").strip() or (settings.get("smtp_from") or "").strip() \
        or (settings.get("smtp_user") or "").strip()
    sent, detail = False, ""
    if recipient and mailer.smtp_ready(settings):
        try:
            mailer.send_email(settings, db.get_profile(),
                              {"recipient": recipient,
                               "subject": f"JobPilot {'cloud-run' if _cloud_mode() else 'local'} report — {datetime.now(timezone.utc).date().isoformat()}",
                               "body": text}, [])
            sent = True
        except Exception as e:
            detail = f"email failed: {type(e).__name__}: {e}"
    elif recipient:
        detail = "not emailed (SMTP incomplete) — report saved to file only"
    else:
        detail = "no report recipient configured — report saved to file only"
    db.log_activity("cloud", "Cloud report generated",
                    f"Saved {rpath.name if rpath else '(unsaved)'}; emailed={sent} {detail}".strip())
    return {"ok": True, "sent": sent, "detail": detail, "path": str(rpath) if rpath else "", "report": text}

def maybe_cloud_report(settings=None):
    """Once a day at `daily_report_time` (server-local), generate + email the
    report. No-op when not in cloud mode. Returns the send summary or None."""
    if not _cloud_mode(): return None
    settings = settings if settings is not None else db.get_settings()
    if (settings.get("cloud_report_enabled") or "true").strip().lower() == "false": return None
    tstr = (settings.get("daily_report_time") or "18:00").strip()
    try:
        hh, mm = (int(x) for x in tstr.split(":")[:2])
    except Exception:
        return None
    now = datetime.now()
    if (now.hour, now.minute) < (hh, mm): return None
    today = now.date().isoformat()
    last_date = (settings.get("last_report_date") or "").strip()
    if last_date == today: return None
    # Daily window = since the last successful report timestamp. Never fall
    # back to yesterday midnight: a daily report should not repeat yesterday.
    since_iso = (settings.get("last_cloud_report_at") or "").strip()
    if not since_iso:
        # First run / upgrade without a timestamp: cover today only.
        since_iso = datetime(now.year, now.month, now.day).isoformat()
    out = send_report(settings, since_iso=since_iso)
    # Only mark the report as 'done for today' when it was actually emailed
    # (or there was no report recipient configured). If SMTP wasn't ready or
    # the send failed, keep it due so the next scan retries instead of
    # silently skipping the rest of the day.
    if out.get("sent") or (out.get("detail") or "").startswith("no report recipient configured"):
        db.set_settings({"last_report_date": today, "last_cloud_report_at": db.now_iso()})
    else:
        db.log_activity("cloud", "Cloud report NOT emailed (will retry)",
                        out.get("detail") or "email send failed; report saved to file")
    return out

# -- remote command hub status -------------------------------------------------
# A compact sanitized snapshot written inside the encrypted cloud bundle after
# every headless cloud run. The Cloudflare command hub decrypts the bundle on
# the server (Worker secret) and serves this snapshot to an authenticated
# browser session — reports/emails never live in plaintext in the public repo.
_HUB_SECRET_KEYS = ("smtp_pass", "gmail_client_secret", "gmail_refresh_token",
                    "gmail_access_token", "ai_api_key", "ai_models_pool", "ocr_space_key")

def _hub_app_row(r, profile, att_bytes, att_names, has_cv_doc):
    try: stored_atts = json.loads(r.get("attachments") or "[]")
    except Exception: stored_atts = []
    if not isinstance(stored_atts, list): stored_atts = []
    job = {"title": r.get("title") or "", "company": r.get("company") or "",
           "description": r.get("description") or "", "location": r.get("location") or ""}
    try:
        sent_atts = att_bytes if stored_atts else ()
        checks = application_checklist(r.get("subject") or "", r.get("body") or "", r.get("cover_letter") or "",
                                       profile, job, r.get("recipient") or "", sent_atts, stored_atts,
                                       has_cv_doc=has_cv_doc, method=r.get("method") or "email",
                                       app_id=r.get("id") or "")
        fails = checklist_failures(checks)
        non_cover = [f for f in fails if not f.startswith("Cover letter")
                     and "no duplicate email" not in f.lower()]
        duplicate_position = any("no duplicate email" in f.lower() for f in fails)
    except Exception:
        fails, non_cover, duplicate_position = [], [], False
    return {
        "id": r.get("id") or "", "status": r.get("status") or "", "method": r.get("method") or "",
        "recipient": r.get("recipient") or "", "subject": r.get("subject") or "",
        "attachments": stored_atts, "origin": r.get("origin") or "",
        "prepared_at": r.get("prepared_at") or "", "submitted_at": r.get("submitted_at") or "",
        "updated_at": r.get("updated_at") or "", "provider_ref": r.get("provider_ref") or "",
        "title": r.get("title") or "", "company": r.get("company") or "",
        "location": r.get("location") or "", "source": r.get("source") or "", "url": r.get("url") or "",
        "checklist_ok": not fails, "checklist_failures": fails,
        "duplicate_position": duplicate_position,
        "delivered_complete": not non_cover,
    }

def build_hub_status(last_mode="", last_result=None):
    """Safe snapshot of cloud state for the remote command hub. Never contains
    SMTP/AI credentials; the cloud bundle remains encrypted at rest."""
    settings = db.get_settings(); profile = db.get_profile(); profile["cv_text"] = db.get_cv_text()
    now = db.now_iso()
    since24 = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    def cnt(sql, args=()):
        try: return int((db.row(sql, args) or {}).get("c") or 0)
        except Exception: return 0
    att_bytes, att_names = _cv_attachments()
    try: has_cv_doc = db.has_cv_document()
    except Exception: has_cv_doc = False
    app_sql = """SELECT a.id, a.status, a.method, a.recipient, a.subject, a.attachments,
                        a.prepared_at, a.submitted_at, a.updated_at, a.origin, a.provider_ref,
                        a.body, a.cover_letter, j.title, j.company, j.location, j.source, j.url,
                        j.description
                 FROM applications a LEFT JOIN jobs j ON j.id=a.job_id
                 ORDER BY COALESCE(NULLIF(a.submitted_at,''), NULLIF(a.updated_at,''), a.created_at) DESC LIMIT 25"""
    recent_apps = [_hub_app_row(r, profile, att_bytes, att_names, has_cv_doc) for r in db.rows(app_sql)]
    # Count delivered cloud emails whose body/CV would fail today's checklist.
    sent_sql = """SELECT a.id, a.status, a.method, a.recipient, a.subject, a.attachments,
                         a.prepared_at, a.submitted_at, a.updated_at, a.origin, a.provider_ref,
                         a.body, a.cover_letter, j.title, j.company, j.location, j.source, j.url,
                         j.description
                  FROM applications a LEFT JOIN jobs j ON j.id=a.job_id
                  WHERE a.origin='cloud' AND a.method='email' AND a.status='Submitted'
                  ORDER BY a.updated_at DESC LIMIT 500"""
    incomplete_delivered = 0
    for r in db.rows(sent_sql):
        info = _hub_app_row(r, profile, att_bytes, att_names, has_cv_doc)
        if not info["delivered_complete"]: incomplete_delivered += 1

    reports = []
    rdir = Path(db.DATA_DIR) / "reports"
    report_total = 0
    try:
        if rdir.is_dir():
            txt_files = sorted([p for p in rdir.glob("*.txt") if p.is_file()],
                               key=lambda p: p.name, reverse=True)
            report_total = len(txt_files)
            for p in txt_files[:12]:
                try:
                    st = p.stat()
                    reports.append({
                        "name": p.name, "size": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                        "text": p.read_text(encoding="utf-8", errors="replace")[:30000],
                    })
                except Exception:
                    pass
    except Exception:
        pass

    runs = []
    try:
        for r in db.rows("""SELECT started_at, finished_at, status, mode, detail, jobs_found, jobs_new
                            FROM agent_runs ORDER BY started_at DESC LIMIT 12"""):
            runs.append({"started_at": r.get("started_at") or "", "finished_at": r.get("finished_at") or "",
                         "status": r.get("status") or "", "mode": r.get("mode") or "",
                         "detail": r.get("detail") or "", "jobs_found": r.get("jobs_found") or 0,
                         "jobs_new": r.get("jobs_new") or 0})
    except Exception:
        pass

    activity = []
    try:
        for r in db.rows("""SELECT kind, title, detail, created_at FROM activity
                            ORDER BY created_at DESC LIMIT 30"""):
            activity.append({"kind": r.get("kind") or "", "title": r.get("title") or "",
                             "detail": r.get("detail") or "", "created_at": r.get("created_at") or ""})
    except Exception:
        pass

    try:
        report_email = (settings.get("report_email") or settings.get("smtp_from")
                        or settings.get("smtp_user") or "")
    except Exception:
        report_email = ""
    _amode = settings.get("automation_mode") or profile.get("automation_mode") or ""
    if _amode not in ("hybrid", "auto"):
        _amode = "hybrid"  # automation-only (v1.1.32): legacy values normalize
    readiness = {
        "smtp_ready": bool(mailer.smtp_ready(settings)),
        "smtp_missing": list(mailer.smtp_missing(settings)),
        "ai_ready": bool(llm.configured(settings)),
        "report_email": report_email,
        "cloud_report_enabled": (settings.get("cloud_report_enabled") or "true").strip().lower() != "false",
        "daily_report_time": settings.get("daily_report_time") or "18:00",
        "last_report_date": settings.get("last_report_date") or "",
        "sources": settings.get("sources") or profile.get("sources") or "",
        "automation_mode": _amode,
    }
    profile_info = {k: (profile.get(k) or "") for k in (
        "full_name", "email", "target_titles", "apply_scope", "locations_pref",
        "restrict_city", "restrict_country",
        "max_years_exp", "match_threshold", "home_country")}
    stats = {
        "cloud_sent_total": cnt("SELECT COUNT(*) c FROM applications WHERE origin='cloud' AND method='email' AND status='Submitted'"),
        "cloud_sent_24h": cnt("SELECT COUNT(*) c FROM applications WHERE origin='cloud' AND method='email' AND status='Submitted' AND submitted_at>=?", (since24,)),
        "cloud_awaiting_approval": cnt("SELECT COUNT(*) c FROM applications WHERE origin='cloud' AND status='Awaiting approval'"),
        "cloud_prepared": cnt("SELECT COUNT(*) c FROM applications WHERE origin='cloud' AND status='Prepared'"),
        "pending_handoffs": cnt("SELECT COUNT(*) c FROM handoffs WHERE status='pending'"),
        "manual_required": cnt("SELECT COUNT(*) c FROM applications WHERE status='Manual action required'"),
        "failed_sends_24h": cnt("SELECT COUNT(*) c FROM app_events WHERE event='Send failed' AND created_at>=?", (since24,)),
        "cloud_scans_24h": cnt("SELECT COUNT(*) c FROM agent_runs WHERE mode='cloud' AND started_at>=?", (since24,)),
        "incomplete_delivered": incomplete_delivered,
        "reports_saved": report_total,
        "cv_attached": bool(att_names),
        "cv_files": att_names,
        "cv_in_vault": has_cv_doc,
    }
    return {
        "generated_at": now,
        "last_action": {"mode": last_mode or "", "result": last_result or {}},
        "stats": stats, "readiness": readiness, "profile": profile_info,
        "recent_applications": recent_apps, "reports": reports,
        "recent_runs": runs, "recent_activity": activity,
    }

def write_hub_status(mode="", result=None):
    """Write hub-status.json into the data dir (packed into encrypted bundle)."""
    try:
        status = build_hub_status(mode, result)
        p = Path(db.DATA_DIR) / "hub-status.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)
        return p
    except Exception:
        return None

AGENT = Agent()
