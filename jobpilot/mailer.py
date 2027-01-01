"""SMTP sending (only when SMTP is configured locally) + IMAP inbox polling.
With no SMTP configured, applications are saved as ready-to-send drafts /
.eml files — never falsely marked sent.

Gmail OAuth2 (optional alternative to an SMTP/IMAP app password): when the
user connects Gmail with their OWN Google OAuth client (Settings → Email),
a refresh token is stored (encrypted, see credstore) and sending/polling
use XOAUTH2. App-password SMTP/IMAP continues to work unchanged.
"""
import base64, email, email.policy, hashlib, imaplib, json, mimetypes, re, smtplib, time
import urllib.parse, urllib.request
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path

GMAIL_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GMAIL_TOKEN_URL = "https://oauth2.googleapis.com/token"
# IMAP XOAUTH2 requires the full-mail scope; it also covers gmail.send.
GMAIL_SCOPES = ["https://mail.google.com/"]


def gmail_connected(s):
    return bool((s.get("gmail_refresh_token") or "").strip()
                and (s.get("gmail_client_id") or "").strip()
                and (s.get("gmail_client_secret") or "").strip())


def gmail_auth_url(client_id, redirect_uri, state):
    q = urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri,
        "response_type": "code", "scope": " ".join(GMAIL_SCOPES),
        "access_type": "offline", "prompt": "consent", "state": state,
    })
    return GMAIL_AUTH_URL + "?" + q


def _post_form(url, params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def gmail_exchange_code(s, code, redirect_uri):
    """Authorization code -> token dict (contains refresh_token on consent)."""
    return _post_form(GMAIL_TOKEN_URL, {
        "code": code, "client_id": s.get("gmail_client_id", ""),
        "client_secret": s.get("gmail_client_secret", ""),
        "redirect_uri": redirect_uri, "grant_type": "authorization_code"})


def gmail_access_token(s):
    """Fresh access token from the stored refresh token. Raises on failure."""
    tok = _post_form(GMAIL_TOKEN_URL, {
        "client_id": s.get("gmail_client_id", ""),
        "client_secret": s.get("gmail_client_secret", ""),
        "refresh_token": s.get("gmail_refresh_token", ""),
        "grant_type": "refresh_token"})
    if not tok.get("access_token"):
        raise RuntimeError(f"Gmail token refresh failed: {tok.get('error_description') or tok.get('error') or 'no access_token'}")
    return tok["access_token"]


def xoauth2_string(user, access_token):
    raw = f"user={user}\x01auth=Bearer {access_token}\x01\x01"
    return base64.b64encode(raw.encode()).decode()

def smtp_missing(s):
    """List of missing pieces — email sending is MANDATORY-configured:
    host, valid port, a From address, and a password when a username is set.
    A connected Gmail OAuth (refresh token) replaces host/port/password:
    Gmail defaults apply and the account email is in smtp_user/from."""
    if gmail_connected(s):
        miss = []
        frm = (s.get("smtp_from") or s.get("smtp_user") or "").strip()
        if "@" not in frm: miss.append("From address (your Gmail address)")
        return miss
    miss = []
    if not (s.get("smtp_host") or "").strip(): miss.append("SMTP host")
    try:
        port = int(s.get("smtp_port") or 0)
        if not (1 <= port <= 65535): miss.append("SMTP port")
    except Exception: miss.append("SMTP port")
    frm = (s.get("smtp_from") or s.get("smtp_user") or "").strip()
    if "@" not in frm: miss.append("From address (your sending email)")
    if (s.get("smtp_user") or "").strip() and not (s.get("smtp_pass") or "").strip():
        miss.append("SMTP password / app password")
    return miss

def smtp_ready(s):
    return not smtp_missing(s)

def build_message(settings, profile, application, attachments):
    """attachments: list of (filename, bytes). The user's configured email
    signature (Settings → Email sending) is appended at send time — mail
    providers only add signatures in their own compose UI, never on SMTP
    submissions, so without this the signature would simply not appear."""
    msg = EmailMessage()
    frm = settings.get("smtp_from") or settings.get("smtp_user") or profile.get("email","")
    msg["From"] = frm
    msg["To"] = application.get("recipient","")
    msg["Subject"] = application.get("subject","")
    _body = application.get("body","") or ""
    _sig = (settings.get("email_signature") or "").strip()
    if _sig and _sig.splitlines()[0].strip() not in _body:
        _body = _body.rstrip() + "\n\n" + _sig + "\n"
    # Portfolio link guarantee at send time: when the profile carries one
    # and neither the drafted body nor the signature already carries it
    # (e.g. a draft prepared before the field existed), append it so the
    # SENT email body always contains the link.
    _pf = str((profile or {}).get("portfolio_url") or "").strip().rstrip(".,;")
    if _pf and _pf.lower().startswith("www."):
        _pf = "https://" + _pf
    if _pf and _pf not in _body and _pf.rstrip("/") not in _body:
        _body = _body.rstrip() + f"\nPortfolio: {_pf}\n"
    msg.set_content(_body)
    for fname, data in attachments:
        ctype, _ = mimetypes.guess_type(fname)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=fname)
    return msg

def eml_bytes(settings, profile, application, attachments):
    return build_message(settings, profile, application, attachments).as_bytes()

def send_email(settings, profile, application, attachments):
    """Returns provider ref. Raises on failure (caller records it).
    Gmail OAuth (when connected) authenticates with XOAUTH2 instead of a
    password, against Gmail's SMTP defaults unless overridden."""
    msg = build_message(settings, profile, application, attachments)
    oauth = gmail_connected(settings)
    host = (settings.get("smtp_host") or "").strip() or ("smtp.gmail.com" if oauth else "")
    port = int(settings.get("smtp_port") or (587 if oauth else 587))
    user = settings.get("smtp_user","") or (settings.get("smtp_from","") if oauth else "")
    pw = settings.get("smtp_pass","")
    tls = (settings.get("smtp_tls") or "true").lower() == "true"
    def _once():
        srv = None
        try:
            if tls and port == 465:
                srv = smtplib.SMTP_SSL(host, port, timeout=25)
            else:
                srv = smtplib.SMTP(host, port, timeout=25)
                if tls: srv.starttls()
            if oauth:
                token = xoauth2_string(user, gmail_access_token(settings))
                code, resp = srv.docmd("AUTH XOAUTH2 " + token)
                if code != 235:
                    raise smtplib.SMTPAuthenticationError(code, resp)
            elif user:
                srv.login(user, pw)
            srv.send_message(msg)
        finally:
            if srv is not None:
                try: srv.quit()
                except Exception: pass
    # One retry on a fresh connection for transient transport failures
    # (server disconnect, connection reset/timeout — e.g. wifi drops).
    # Auth and permanent SMTP rejections are not transient: fail fast.
    # NOTE: every smtplib exception inherits OSError, so permanent SMTP
    # responses (auth 535, data/recipient rejections) must be excluded
    # explicitly — only transport-level failures are transient.
    _transient = (smtplib.SMTPServerDisconnected, ConnectionError, TimeoutError, OSError)
    for _attempt in range(2):
        try:
            _once()
            break
        except smtplib.SMTPResponseException:
            raise  # auth/permanent rejection: retrying cannot help
        except _transient:
            if _attempt:
                raise
            time.sleep(2)
    return f"{'gmail-oauth' if oauth else 'smtp'}:{host}:{application.get('recipient','')}"

# --- Inbox -----------------------------------------------------------------
KEYWORDS = [
    ("Interview", ["interview", "schedule a call", "meet with", "video call"]),
    ("Assessment", ["assessment", "test task", "coding test", "take-home", "online test"]),
    ("Offer", ["offer letter", "pleased to offer", "job offer", "congratulations, we would like to offer"]),
    ("Rejected", ["unfortunately", "regret to inform", "not selected", "decided to move forward with another"]),
    ("Document request", ["please send", "kindly share", "attach your", "provide your certificate", "academic documents"]),
    ("Acknowledgement", ["thank you for applying", "application received", "received your application", "we have received",
                         "acknowledgement", "acknowledgment", "application confirmation", "application status", "your application"]),
]
def classify(subject, excerpt):
    t = ((subject or "") + " " + (excerpt or "")).lower()
    for label, words in KEYWORDS:
        if any(w in t for w in words): return label
    return "Other"

# Inbox hygiene: only employer replies are worth storing/notifying about.
# Promotions, board digests (e.g. "Equity Bank, Kiambu Polytechnic +30 More"),
# bank transaction alerts, security alerts and subscription nags are noise —
# a Cytonn monthly promo is not a job reply just because it landed in INBOX.
_NOISE_SUBJECT = ("unsubscribe", "security alert", "welcome to", "job match", "job matches",
                  "new job matches", "transactions notification", "transaction advice",
                  "transactions advice", "expiring soon", "your free month", "monthly –",
                  "monthly -", "special offer", "limited time", "discount", "webinar",
                  "newsletter", "statement is ready", "your e-statement")
_NOISE_SENDER = ("no-reply@accounts.google", "accounts.google.com", "myjobmag", "obrajobs",
                 "jobs2web", "notify.nodi")
_EMPLOYER_SIGNALS = ("application", "interview", "assessment", "shortlist", "offer letter",
                     "thank you for applying", "your application", "application confirmation",
                     "application acknowledgement", "application acknowledgment", "regret to inform",
                     "we received your", "candidate", "recruitment", "hiring team", "human resources")


def is_employer_reply(sender, subject, excerpt="", known=()):
    """True only for mail that looks like an employer responding to a job
    application (or mentions a known applied-for employer/title). Default
    deny: promos/digests/alerts return False even when the inbox is busy."""
    s = (sender or "").lower(); subj = (subject or "").lower()
    text = s + " " + subj + " " + (excerpt or "").lower()
    if re.search(r"\+\d+\s+more\b", subj): return False  # board digest subject pattern
    if any(w in subj for w in _NOISE_SUBJECT): return False
    if any(w in s for w in _NOISE_SENDER) and "application" not in text:
        return False  # board/account digests, unless it's actually about an application
    for k in known:
        # A known employer in the SUBJECT counts; in the sender alone does not
        # (every marketing mail from a company you've applied to — e.g. Adobe
        # promos when an old draft targeted Adobe — would otherwise sail in).
        k = (k or "").strip().lower()
        if len(k) >= 4 and k in subj: return True
    return any(w in text for w in _EMPLOYER_SIGNALS)

def poll_imap(settings, limit=20, since_date=None):
    """Returns list of dicts {external_id,sender,subject,excerpt,category,received_at}.
    Uses IMAP XOAUTH2 when Gmail is connected (imap_host defaults to
    imap.gmail.com), otherwise username + (app) password."""
    oauth = gmail_connected(settings)
    host = (settings.get("imap_host","") or "").strip() or ("imap.gmail.com" if oauth else "")
    user = settings.get("imap_user","") or (settings.get("smtp_user","") if oauth else "")
    pw = settings.get("imap_pass","")
    if not oauth and not (host and user and pw): return []
    if oauth and not user: return []
    port = int(settings.get("imap_port") or 993)
    out = []
    box = imaplib.IMAP4_SSL(host, port)
    try:
        if oauth:
            sasl = xoauth2_string(user, gmail_access_token(settings))
            box.authenticate("XOAUTH2", lambda _resp, _s=sasl: _s.encode())
        else:
            box.login(user, pw)
        box.select("INBOX", readonly=True)
        # IMAP SINCE takes a real date (03-Dec-2026) — "14d" is Gmail web-search
        # syntax and the server rejects it with BAD "Could not parse command".
        # Callers pass a watermark date so already-seen (or deliberately
        # deleted) old mail is never re-imported as if it were new.
        from datetime import datetime, timedelta, timezone as _tz
        if since_date is None:
            _since_d = datetime.now().date() - timedelta(days=14)
        elif isinstance(since_date, datetime):
            _since_d = since_date.date()
        else:
            _since_d = since_date
        _, data = box.search(None, f"(SINCE {_since_d.strftime('%d-%b-%Y')})")
        ids = (data[0].split() if data and data[0] else [])[-60:]
        for mid in ids[:limit * 3]:
            _, msgdata = box.fetch(mid, "(RFC822.HEADER BODY.PEEK[HEADER])")
            if not msgdata or not msgdata[0]: continue
            raw = msgdata[0][1]
            m = email.message_from_bytes(raw, policy=email.policy.default)
            frm = str(m.get("From","")); subj = str(m.get("Subject","")); date = str(m.get("Date",""))
            try:  # normalise to ISO UTC so UI sorting shows true age, not import time
                _dt = parsedate_to_datetime(date)
                received = _dt.astimezone(_tz.utc).isoformat() if _dt else date
            except Exception:
                received = date
            mid_hdr = str(m.get("Message-ID","")) or f"{frm}|{subj}|{date}|{mid.decode()}"
            ext = hashlib.sha256(mid_hdr.encode()).hexdigest()
            excerpt = subj
            out.append({"external_id": ext, "sender": frm[:300], "subject": subj[:400],
                        "excerpt": excerpt, "category": classify(subj, ""),
                        "received_at": received})
            if len(out) >= limit: break
    finally:
        try: box.logout()
        except Exception: pass
    return out


def poll_imap_resilient(settings, since_date=None, attempts=3, backoff=(1.5, 3.0)):
    """poll_imap with short retries for transient network/DNS blips.

    A momentary `socket.gaierror` / timeout while checking the inbox must not
    surface as a failed inbox check; retry a couple of times before giving up.
    Auth/IMAP protocol errors are not retried (they need a settings fix)."""
    attempts = max(1, int(attempts or 1))
    last = None
    for i in range(attempts):
        try:
            return poll_imap(settings, since_date=since_date)
        except (OSError, imaplib.IMAP4.abort) as e:
            last = e
            if i < attempts - 1:
                try:
                    delay = backoff[min(i, len(backoff) - 1)] if backoff else 0
                    if delay: time.sleep(delay)
                except Exception:
                    pass
        except imaplib.IMAP4.error:
            raise
    raise last
