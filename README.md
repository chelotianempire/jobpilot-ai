# JobPilot AI — standalone local app

Automated job search that runs **on your PC**, works **online**, and keeps
running **in the background** while you do other things.

> Built from `JOBPILOT_AI_DESIGN.md`. The design proposed a cloud stack
> (Next.js + FastAPI + PostgreSQL + Redis + Celery). For a standalone local
> app with instant startup, that was adapted to the same module blueprint
> (Vault → Profile → Discovery → Matching → Generator → Router → Tracker →
> Inbox) implemented as a zero-install Python + SQLite app. No Docker,
> no database server, no `npm install` — it starts in about a second.

## Start / stop

- **Start:** double-click **`Start JobPilot.bat`** (or the desktop shortcut
  “JobPilot AI”), or run `python main.py`. Your browser opens at
  `http://127.0.0.1:8765/`.
- **Background:** the agent runs inside the app process, not the browser tab.
  Close or minimize the browser and it keeps scanning, matching and preparing
  applications. Re-open the URL (or double-click Start again) any time to see
  new results. A second launch just re-opens the UI — single instance.
- **Stop:** double-click **`Stop JobPilot.bat`**.

Requires Python 3.10+ on PATH. PDF/DOCX text extraction uses PyMuPDF /
python-docx if installed and degrades gracefully if not.

## First run (2 minutes)

1. **Career Vault** — drop in your CV (PDF/DOCX/TXT). Text is extracted
   locally and *suggested* into your profile; nothing is auto-saved.
2. **My Profile → ✦ Auto-complete from CV** — upload your CV there and every
   extracted field is shown for review: your current value, the suggested
   value (editable if misparsed), and a tick-box per field. Apply only the
   fields you keep; anything omitted stays blank to fill in the form. Then
   add skills/target titles and Save (jobs rescore automatically). The
   agent button sits in the **top bar** — it starts automatically on
   first run. In Job preferences set **Your country** and **Apply to**:
   *Local only* (your country), *International only* (outside it), or
   *All countries*. Worldwide-remote jobs pass both pure scopes; jobs
   with no stated place are never excluded on scope alone. On **Job
   Discovery**, the **Local / International** mode buttons and **City**
   dropdown change searches and application targeting too: Local uses
   local boards for your city/country, International uses global sources
   for the selected city while excluding your home country.
3. **Find jobs** - the agent fetches live openings from Remotive, RemoteOK,
   Arbeitnow and the Kenyan boards (MyJobMag, BrighterMonday, JobWebKenya,
   CareerPoint Kenya, Jobs in Kenya, Corporate Staffing, Ajiraplex, Fuzu,
   Vacancy.co.ke, Work.ke, Jobooro, CareerJet KE, Indeed KE) plus your direct
   employer career watchlist — seeded with Kenyan banks, microfinance/
   lenders, fintechs/payments, insurers, recruitment agencies (Summit,
   PeopleLink, Flexi Personnel, Workforce Africa, Brites, Reed's Africa…),
   government and public institutions (PSC, KRA, CBK, Treasury, state
   corporations, Nairobi County), universities, and retail/manufacturing/
   logistics employers (no API key, no login/CAPTCHA bypass — blocked
   sources fail cleanly, are health-tracked and backed off). Listings are
   de-duplicated across boards (kept with both the original listing URL and
   the actual application URL when the detail page shows one) and scored
   each one (skills 25 · experience 20 · education 15 · role 15 · location
   10 · salary 10 · other 5) with written reasons and hard-constraint checks.
   Each run rotates profile-driven title searches (finance, accounting,
   treasury, payments, credit, loans, banking, reconciliation) and recent
   postings (last 30 days or open deadline), processed freshest-first —
   the scan detail reports the ≤24h / ≤7d / ≤30d / undated buckets, and
   career-watchlist pages that failed to load. Kenyan sources drop
   vacancies positively based outside Kenya, including international-remote
   jobs that merely accept Kenyan applicants. The first scan runs
   automatically on first launch.
4. **Start agent** (top bar) — from then on it scans in the background
   (default every 5 minutes). Strong eligible matches are auto-prepared in
   Hybrid mode; lower scores wait for your approval.

## Applications: email, form, handoff

- **Email jobs** (employer published an address in the listing — JobPilot
  never guesses one): a tailored email + cover letter is generated **only
  from facts in your profile** (blanks are omitted, never invented).
  Approve it, then send. **Email setup is mandatory for sending:** until
  SMTP host/port/From/password are saved in Settings, the Send button is
  locked, the backend refuses the send (and logs “Send blocked”), and the
  draft simply stays unsent. Once configured, sending records the
  submission evidence.
- **Online-form jobs:** a **Manual Handoff** is created with the exact
  continuation link, why automation stopped and what to do. You submit,
  then click “I submitted it”. CAPTCHA/MFA/tests are always handed to you.
  **✦ Assist form** (on the handoff) additionally opens the form
  in a headed Playwright/Chromium browser and fills the fields it can map
  to your confirmed profile facts (name/email/phone/location/summary/
  skills/education/experience/languages/availability, cover letter, CV
  upload) — it leaves passwords, salary, work-authorisation and free-text
  assessment questions blank, detects CAPTCHA/MFA and **never submits**:
  the browser stays open for you to finish. The browser **auto-configures
  with no downloads**: it uses Playwright's Chromium when already installed,
  otherwise your system Chrome/Edge/Chromium (auto-detected; Edge ships
  with Windows). Settings → Optional tools shows what was detected and
  allows an override path.
- Duplicates are blocked everywhere: one application per job, ever — and
  the *same listing on different boards* (e.g. MyJobMag vs another site,
  different URLs) is merged by normalized title/employer/description
  fingerprint before applying, so it can never double-send.
- **Pipelined scanning:** sources stream into a bucket while Matching +
  Generation workers convert jobs to applications and the Email Agent
  sends approved ones concurrently. The status-icon panel shows live
  bucket counters (fetched · converted · auto-approved · sent ·
  duplicates skipped).
- **Approval modes** (Settings): *Hybrid* — the agent auto-approves
  eligible 85+ matches and queues the send; other prepared drafts wait
  for your **Approve** button (per-row in Applications, or Approve &
  send in the detail view; the backend refuses to send unapproved
  drafts). *Auto* — same at your match threshold. Relevant jobs at your
  threshold are auto-prepared (profession gate: irrelevant titles and
  student-only postings are never drafted); internships/attachments are
  never unattended-auto-approved — cloud runs skip them entirely and
  local runs leave them awaiting approval. Email setup is still
  mandatory before anything actually sends.
- Every status change is written to the application timeline.

## Optional: AI agents

Settings → **AI agents**: add any OpenAI-compatible provider (OpenAI,
OpenRouter, Groq, or local Ollama at `http://localhost:11434/v1`) — base
URL, model and API key, stored only in the local SQLite database.
The **Generation Agent** then drafts applications with the model (only
from your confirmed facts, falling back to the local template on any
error), the **Document Agent** extracts CV fields smarter, the
**Matching Agent** can explain a score in a job's detail view, and the
**Inbox Agent** classifies ambiguous replies. With no key, the built-in
local agents do all of this by rules — the app never depends on AI being
up. Use **Test AI connection** after saving. Each specialist can be
delegated independently (Settings → Specialist agents: AI on/off per
agent, optional per-agent model override); unticked agents stay local.
The pulse-icon in the top bar opens the live **agent status panel**
(what's running now + every specialist's engine). Countries/places for
Local/International scope come from the open **mledoze/countries**
dataset (245 countries, cached in `data\countries.json`, built-in
fallback offline) and power the Profile country search.

## Optional: real sending & inbox intelligence

In **Settings** you can store (locally, only on this PC):

- **SMTP** (e.g. Gmail/Outlook app password) → send approved applications
  from the app.
- **Gmail OAuth2** (alternative to a Gmail app password): create your own
  Google OAuth client (Google Cloud Console → APIs & Services →
  Credentials → type **Desktop app**), paste Client ID + secret in
  *Settings → Email sending* and click **Connect Gmail**. JobPilot runs
  the installed-app consent flow, stores the refresh token encrypted and
  then sends/polls via XOAUTH2. Google does not allow apps to ship a
  shared OAuth client secret, which is why the client is yours; the
  app-password path keeps working without it.
- **IMAP** → the background agent polls your inbox, classifies replies
  (acknowledgement / interview / assessment / offer / rejection / document
  request), links them to applications and updates statuses. You can also
  log responses manually in **Inbox & Responses**.
- Automation mode: Approval-first / Hybrid (default) / Auto-within-rules,
  scan interval, match threshold, sources.

It is a single-user app: the setup wizard creates a local account
(name, email, profile picture, PBKDF2-hashed password in
`data\account.json`) and can require that password on sign-in. Locally
it binds only to `127.0.0.1`. All data lives in `data\`
(`jobpilot.db`, `vault\` originals, `generated\` drafts).
**Settings → Export** downloads everything as JSON; **Reset** wipes the
database. Stop the app before copying/deleting `data\`.

## Honest limitations

- Online forms are **assisted, never auto-submitted**: Playwright fills
  known fields from your profile, but CAPTCHA/MFA/login/tests and the
  final submit always stay with you (blind automation of CAPTCHA-heavy
  portals is unreliable — and unsafe to fake).
- Scanned/image CVs are OCR'd **locally when Tesseract is installed**
  (`pip install pytesseract` + the Tesseract binary, or set its path under
  Settings → Optional tools), or **online via OCR.space** when you add a
  free OCR.space API key there (page images are sent to OCR.space only in
  that case — nothing is uploaded without a key). With neither, files are
  stored with an “OCR unavailable” status instead of failing silently.
  No large OCR/browser binaries are bundled or downloaded by the app.
- Stored credentials (SMTP/IMAP passwords, AI keys, Gmail OAuth tokens)
  are encrypted at rest with a key in `data\secret.key` — backs up/moves
  with the folder, so treat the whole `data\` folder as private.
- Live sources are remote-friendly public feeds; add specific jobs
  manually anytime (Jobs → “Add a job manually”) and they get scored and
  prepared the same way.
- Matching is transparent keyword/evidence scoring, not an LLM — scores
  always come with reasons you can inspect.
- Single-user by design (the local adaptation of the original cloud
  design): no multi-tenancy/billing. Cloud runs (Docker/Render/Actions/
  Tunnel) host the same single-user app behind your account lock.

## Cloud run (Docker)

The project ships a `Dockerfile` + `docker-compose.yml` so JobPilot can
run 24/7 on a small cloud server while you're away from this machine —
agents keep scanning, applying and monitoring, and you sign in to the
deployed URL from anywhere. Deploying needs your own cloud/VPS account
(JobPilot can't host itself from here):

```bash
# on the server, after copying this project (set a password in the wizard first!)
docker compose up -d --build
# data persists in ./data (SQLite + vault + account) on the volume
```

The container binds `0.0.0.0:8765` internally; compose publishes it on
`127.0.0.1` only — put it behind your own HTTPS reverse proxy or VPN
before exposing it, and save the public URL under Settings → Cloud run.
Locally, the app still binds `127.0.0.1` only (override with
`JOBPILOT_HOST` / `JOBPILOT_PORT`; `PORT` is also honoured for
Render/Railway/Fly).

**Cloud mode (`JOBPILOT_CLOUD=1` — set by `--headless-scan`; the live
Docker/app deployment defaults to interactive `JOBPILOT_CLOUD=0`, see
below):** the unattended pipeline for running
while your own machine is off. It is **email-only at the fetch stage** —
the cloud run's work is sending applications, so for each listing it
searches for an employer-listed application email (the listing, a
previously stored employer email, then the posting's detail page — board
teasers omit addresses the posting lists; board service addresses don't
count). Listings with **no listed email anywhere are not pulled, queued,
scored or prepared** — the scan skips that listing and continues with the
next one; they are counted as `skipped no-email` in the scan detail. Eligible matches at/above your match threshold
are thoroughly scored (scope, experience limit, deadline checks) and must
also pass a strict requirements gate — no senior-titled roles, asked-for
years within your experience (+1 stretch), at least 60% of listed skills
covered, and a target-role title match — then they are **auto-approved and
sent with no human queue**; everything else is counted as skipped
(no-email / below-threshold / expired / unmet-requirements) in the scan detail. Once a day at *Daily report time*
(Settings → Automation; `TZ=Africa/Nairobi` is preset in the workflow/compose
so that time is Nairobi time there too) it
emails a report (scans, sent/failed applications, employer replies) to
*Cloud report email* (default: your sending address) and saves it under
`data\reports\`. Local interactive runs are unaffected. Once a day
(Settings → Automation → *Daily source discovery & repair*, on by
default) the first scan also **maintains current sources** — probing
suspects from scan health, healing recovered ones and retiring
confirmed-dead ones — and **auto-discovers new sources** with the
configured AI models + curated catalogue (live-validated, max 2/day,
account-global so they sync to cloud). Both passes are counted in the
daily report (checked/added and probed/healed/retired, with names). The cloud report
covers **scheduled cloud-run work only** (runs/applications/replies are
tagged `cloud` vs `local` at creation — local history synced in the same
database is excluded), and cloud sending goes **only to the employer's
listed application email**: a job-board service address (e.g.
`services@myjobmag.co.ke`) picked up from a listing excerpt is rejected at
prepare, cloud-gate and submit time — never sent to.

Every email draft must also pass a **pre-approval / pre-send checklist**:
valid employer recipient, complete subject naming the role, proper greeting,
substantive multi-paragraph body with profile-backed facts, a mentioned role,
closing paragraph, complete cover letter with contact details + sign-off, no
placeholders or dangling `…`/`...`, and — when a CV is in Career Vault — the CV
attached and referenced in the email. A draft that fails is **not
auto-approved or sent**; it stays in *Awaiting approval* with the failed items
logged in its events. The checklist is shown in the application modal, saved
in the draft artifact, and re-checked again immediately before sending. CV
attachments resolve from the restored cloud `vault/` even though
`documents.storage_path` points at the PC that seeded the bundle.

Ways to run it away from this machine:

| Option | What you get | Notes |
|---|---|---|
| **VPS + Docker** (Hetzner, Oracle Free ARM, …) | Live app 24/7 at your URL | Cheapest real option; `docker compose up -d` |
| **Render** (`render.yaml` blueprint) from GitHub | Live app, managed | Connect repo in Render; persistent disk needs a paid instance |
| **Railway / Fly.io** from GitHub | Live app, managed | Attach the `data/` volume; set a password first |
| **GitHub Actions** (`.github/workflows/jobpilot-agent.yml`) | Headless agent every 30 min, no live UI | **The scheduled cloud run.** Seed once with `Seed Cloud Data.bat`, then the desktop auto-syncs; your PC can stay off. Works on a public repo — data travels encrypted |
| **Cloudflare Tunnel** (`start-cloudflare-tunnel.bat`) | Secure public URL to this machine/VPS, no open ports | Free; needs `cloudflared`. Quick tunnels give a temporary `*.trycloudflare.com` URL; Named Tunnels give a stable one. Set a password first! |
| GitHub Pages / Cloudflare Pages | — | Static hosting only: cannot run this Python + SQLite server |
| Cloudflare Workers / D1 | — | Would need a JS rewrite (Workers has no filesystem/Python server); possible future port, not included |
| Cloudflare Containers | Live container on Cloudflare's network | Beta + Workers Paid; Docker image may work, persistence differs — VPS/Render are simpler today |

### Scheduled cloud runs on GitHub Actions (moved off your PC)

The workflow runs unattended every 30 minutes (`python main.py --headless-scan`,
cloud mode). It cannot see this PC's `data/`, so the data travels as **one
Fernet-encrypted bundle** (`data.enc`) on a dedicated **`cloud-data` branch** —
ciphertext only, plus a tiny plaintext `meta.json` (timestamps/sizes). The key
lives in the `JOBPILOT_DATA_KEY` GitHub Actions secret and locally in
`data\cloud-data.key` (git-ignored; back it up — losing both means re-seeding
with a fresh key).

1. **Seed once:** double-click **`Seed Cloud Data.bat`** (or use Cloud Hub
   → Sync cloud ← PC) — it packs a consistent SQLite snapshot of `data/`
   (safe even while the app is running), sets the secret via `gh`,
   force-pushes the bundle, and dispatches a first cloud run. Needs `gh`
   (logged in) + git.
2. **Every scheduled run:** restores the bundle → scans/sends/reports →
   saves the updated bundle back. The **Cloud Hub** page (nav → Cloud Hub)
   shows the schedule, readiness (SMTP/AI), auto-sync state, last scan and
   commands.
3. **Automatic sync after seeding:** while the GitHub cloud schedule is
   ACTIVE, this PC auto-syncs with the encrypted bundle every ~2 minutes.
   It pulls newer cloud-run progress (backup first), publishes local edits
   after a short debounce, and pauses on conflict instead of overwriting
   either side. Toggle it in Settings → Automation → Automatic cloud sync.
   The `.bat` sync tools remain manual fallbacks.
4. **Strict local/cloud mutual exclusion:** the desktop publishes a short
   lease to the `jobpilot-state` branch (240s TTL, heartbeated while it is
   active); the workflow `guard` job skips a scheduled run while that lease
   is live. In the other direction, local scans and cloud dispatch refuse
   while a cloud run is queued/running, and dispatching a cloud run pauses
   the local agent first. Neither executor starts while the other is active.
5. **Self-update is automatic by default:** the app checks every 30 minutes
   and silently installs newer releases (data kept). A clean git checkout
   fast-forwards `origin/main` and restarts itself; local uncommitted
   changes are never overwritten.
6. **No secret/branch yet?** The run starts with an empty database and
   warns in the log — it never overwrites a good bundle with an empty one (a
   decrypt failure aborts the save-back).

**Online command hub (Cloudflare):**
https://jobpilot-command.quickserviceslqs.workers.dev (source in
`cloud-command/`) — a full remote command hub: run a scan / generate a report
/ repair & resend failed drafts on demand, pause/resume and edit the schedule,
view saved cloud reports, readiness, recent applications and activity, inspect
the encrypted cloud bundle, cancel active runs and see workflow runs/logs from
anywhere. The Worker decrypts the cloud bundle server-side with its
`JOBPILOT_DATA_KEY` secret and authenticates via your browser fine-grained
GitHub token (this repo, Actions + Contents read/write, stored only in your
browser). See `cloud-command/README.md`.

### Entire app online (24/7 live server) instead of the desktop app

The same Docker image can serve the **full app** at your own URL — sign in
from anywhere, edit profile/settings, upload CVs, approve applications —
with the in-process agent scanning on your Settings interval around the
clock (approval policy in Settings still decides what auto-sends). Set
`JOBPILOT_CLOUD=1` instead for the unattended email-only auto-send
pipeline. Canonical remote topology: **VPS + Docker** (non-root app user,
`./data` volume) behind your existing **Cloudflare Tunnel + subdomain**
(compose `cloudflared` service, hostname → `http://jobpilot:8765`, ideally
plus a Cloudflare Access email policy); the server's seeded SMTP/profile
send from day one. Server-mode behavior is enforced in code: the account
password is **required on any non-loopback bind** (even if "Require
password" is unchecked locally — and a Blocker asks you to set one if none
exists), session cookies get `Secure` behind HTTPS, and the desktop-only
surfaces are cleanly disabled with explanations instead of failing
mid-flow: in-app installer upgrades (redeploy instead: `git pull &&
docker compose up -d --build`), in-app tunnel creation (the deployment's
Tunnel owns it), browser **Quit**, and headed **Assist form** (complete
handoffs manually from any browser). Trade-offs vs desktop: **Assist
form** (Playwright headed browser) and Windows toasts remain desktop-only;
**Gmail OAuth now works remotely** — use a **Web application** OAuth client
and register the `https://<your-subdomain>/api/gmail/callback` redirect
URI JobPilot shows when you connect (the Desktop-app loopback flow stays
for local runs); SMTP app-password sending works everywhere.

Migration (pick **one** executor — never run the live app and the
GitHub Actions schedule at the same time, or their databases diverge and
applications can duplicate):

1. **Pick a host with a persistent disk/volume** for `data/`:
   VPS + Docker (cheapest; Hetzner/Oracle Free/…) or Render blueprint
   (`render.yaml`, paid disk) / Fly / Railway. Free ephemeral tiers lose
   `data/` on redeploy.
2. **Seed the data** with your real profile/SMTP/CV — either copy the
   installed app's data folder (`%LOCALAPPDATA%\JobPilotAI\data`) to the
   server volume, or set env `JOBPILOT_DATA_KEY` (from that folder's
   `cloud-data.key`): an empty volume boot-seeds itself from the encrypted
   `cloud-data` bundle (`entrypoint.sh`). On a fresh Ubuntu VPS,
   **`sudo bash deploy-vps.sh`** does the whole install (Docker, clone,
   `.env` secrets, SSH-only firewall, boot-seed, start app + tunnel).
3. **Put HTTPS + auth in front**: `docker compose --profile tunnel up -d`
   with `CLOUDFLARE_TUNNEL_TOKEN` (remotely-managed tunnel → hostname →
   `http://jobpilot:8765`, ideally with a Cloudflare Access email policy),
   or your own reverse proxy. Keep the app password **required** and strong.
4. Sign in at your URL, verify Settings (SMTP ready, profile present).
5. **Switch off the GitHub Actions schedule** — set repo variable
   `JOBPILOT_ACTIONS_SCHEDULE=false` (Settings → Secrets and variables →
   Actions → Variables), pause the workflow on the Cloud Command page, or
   disable it in the Actions tab — then close/uninstall the desktop app:
   the server is now the only executor. (Until this step, do NOT run both:
   two executors diverge and applications can duplicate. `JOBPILOT_CLOUD=1`
   unattended runs keep their scheduled daily report; the live interactive
   server reports from Settings.)

**No domain?** Two free routes: (1) the Quick Tunnel above — no account/domain, temporary URL; or
(2) a free subdomain (e.g. DuckDNS `you.duckdns.org`) + a Named Tunnel: sign in via
Settings → Cloud run, then add a **CNAME** record at DuckDNS pointing your hostname to
`<tunnel-id>.cfargotunnel.com` (the app shows this target when automatic DNS routing
isn't available for external zones), then Start tunnel.

Started tunnels **persist until you press Stop** — signing out or closing
the browser never stops them, and after an app restart a previously
started tunnel resumes automatically (same process adopted when still
alive, otherwise restarted).

## Optional: single-file executable

```powershell
pyinstaller --onefile --windowed --name JobPilotAI --add-data "static;static" main.py
```
(PyInstaller is already installed on this machine. The `.bat` launcher above
is the recommended path — same app, faster startup, no unpacking delay.)

**Windows installer (Inno Setup):** `installer\JobPilotAI.iss` builds
`release\JobPilotAI-v1.1.28-Setup.exe` (per-user install, Start Menu +
optional desktop shortcuts, brand icon from `installer\jobpilot.ico`):
```powershell
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\JobPilotAI.iss
```
**Upgrading — forced, automatic:** every desktop client polls the official
GitHub latest-release feed at startup and every 5 minutes, and when a newer
release exists it **automatically downloads, silently installs and restarts**
(data kept; the app confirms “Upgrade successful ✓ (old → new)”). There is no
opt-out mode — legacy Off/Notify/Download settings are coerced to forced
install. A running scan is deferred rather than interrupted, failed downloads
retry on the next pass, and a clean source checkout fast-forwards
`origin/main` and restarts instead of using the installer. Manual
Settings → **App updates** → *Check for updates* / *Upgrade now* still works
(it finds newer installers in the local `release\` folder or next to the app,
or online via the manifest URL in the same card; blank = the official feed).
(First upgrade onto the version that introduced forced updates — v1.1.42 — is
manual: run the new Setup.exe once; it upgrades in place.)

**Publishing a release:** bump `__version__` (`jobpilot/__init__.py`), the
installer `AppVersion`, and the CHANGELOG, commit, then push a matching tag
(`git tag v1.2.3 && git push origin v1.2.3`). `.github/workflows/release.yml`
verifies the tag, builds the app + `JobPilotAI-v<version>-Setup.exe` on a
Windows runner, and publishes the GitHub Release with the installer attached —
clients detect it on their next check and forced-upgrade themselves. Silent
installs work best with a code-signed build.

**This project's releases:** https://github.com/chelotianempire/jobpilot-ai/releases —
the default manifest URL is
`https://api.github.com/repos/chelotianempire/jobpilot-ai/releases/latest`
(Settings → App updates → *Update manifest URL*; blank uses this feed
automatically).

The build is **unsigned** until you sign it with your own code-signing
certificate (signing cannot be done without one): `installer\sign-exe.ps1`
signs `dist\JobPilotAI.exe` + the Setup .exe when a thumbprint/PFX is
configured — run it and sign *before* building the installer if you want
the installer itself signed too.

## Tests

```powershell
python tests\test_core.py
python tests\test_remote.py
python tests\test_linked_profiles.py
```
test_core covers matching/hard constraints, email extraction safety,
generation (no invented facts), CV extraction and duplicate-application
prevention. test_remote covers the server-deployment guards: password
enforcement on public binds, desktop-only features (installer, in-app
tunnel, form assist) refusing cleanly on a server, the Tunnel Gmail
redirect URI, `JOBPILOT_DATA_DIR`, and the exposed-server blockers.
test_linked_profiles covers multi-profile accounts (per-profile fields,
CV/documents and SMTP/Gmail/IMAP settings; one active run at a time) and
linked machines (admin-token hashing/gating, redacted diagnostic summary,
encrypted linked-account tokens, remote admin actions).

### Linked machines + multiple profiles (v1.1.36)

**Several people, one account login:** My Profile → *Profiles on this
account* (or the sidebar switcher / sign-in picker) manages person profiles.
The sign-in screen always shows the picker and a "Create a new profile
instead" toggle — creation is password-first (unlock verifies before the
profile is created), then the new profile becomes active. **Each profile is
a standalone account like the main one (v1.1.38):** it has its OWN sign-in
password (the picker unlock verifies that profile's password; the main
profile uses the account password), and whenever it becomes active without
finished setup it runs its own setup wizard — own password step when it has
none yet, CV upload + parsing, career essentials, its own SMTP/IMAP — while
shared account steps (AI models, tunnel) are skipped, never duplicated.
Deleting a profile (as main) deletes that standalone account **entirely with
all its data** — own password, fields, email setup and Vault documents/CV
files — never merged into main (v1.1.39); shared jobs/applications history
(by design account-wide) is unaffected.
Each profile owns its fields, CV/Career Vault documents and its email setup
(SMTP, Gmail OAuth, IMAP, signature, report address — blank until configured
for that person, so sends are blocked rather than sent as someone else).
**Only one profile runs at a time:** switching is refused mid-scan and the
new profile's rescore serializes on the agent scan lock. The tunnel and AI
models stay shared; jobs/applications history is account-wide and matches
always score against the active profile.

**Admin-inspect another machine (Settings → Linked machines):** the target
machine's admin generates an inspector token there (shown once; only its
hash is stored). The inspector machine adds the target's tunnel/LAN URL +
token and gets a read-only diagnostic summary (scan health/errors,
performance counts, blockers, readiness without secret values, recent
activity) plus remote admin actions — scan now, rescore, agent
pause/start, tunnel start/stop, update check, and shipping a silent
upgrade install (installer URL or its configured update source; data kept).
Revoke the token on the target machine at any time to cut access instantly.
