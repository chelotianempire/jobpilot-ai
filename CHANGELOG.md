# Changelog

## v1.1.65 - Cloud Hub 503 fixed; daily AI source discovery + automatic source repair

### Fixed
- **Cloud Command "Hub API failed (503)" fixed for good.** Two compounding
  causes: (1) the Worker decoded the multi-MB hex bundle with string
  operations (a 41 MB string, twice-copied, regex-scanned, 20M
  `parseInt(substr(...))` calls) that intermittently blew its CPU/memory
  budget on a cache miss — bundle decoding is now byte-level; (2) the
  packed SQLite snapshot carried freelist pages from deleted rows, and
  the raw-file fetch didn't retry Varnish's transient 503. Snapshots now
  pack via `VACUUM INTO` (compact), and the Worker retries a 503 once
  before its Contents-API fallback.

### Added
- **Daily automatic discovery of NEW job sources.** Once a day (first
  scan, local and cloud), the configured AI models plus the curated
  catalogue propose candidates for the active profile; every candidate
  is live-validated and only real, working sources (≥3 listings found)
  are auto-added, capped at 2/day. Additions write the account-global
  settings, so they appear on every profile and travel in the cloud
  bundle. Custom-board sources now fetch properly too (generic board /
  career-page parsing by kind, not RSS-only).
- **Daily automatic repair of CURRENT sources.** The same daily pass
  probes suspect sources (from scan health: consecutive failures,
  zero-yield streaks, per-page watchlist counters). Recovered sources
  are healed (streaks reset); confirmed-dead ones — dead DNS, HTTP
  404/410, TLS failures, or long failure/zero streaks (≥12h / ≥48h) —
  are disabled (watchlist pages removed) so scans stop tripping over
  them; transient blips stay enabled under the existing backoff. The
  last enabled source is never disabled, and everything is reversible.
- **Daily report now counts both:** "Auto-discovered sources: checked N
  candidate(s) over D day(s), added M" (names/URLs listed) and "Source
  maintenance: probed N suspect source(s) … healed X, retired Y" with
  reasons. Toggle: Settings → Automation → *Daily source discovery &
  repair* (on by default; off stops both passes).

## v1.1.64 - Email-rich agency boards: Employd, SSL Recruitment, Early HR

### Added
- **Three Nairobi agency boards whose adverts carry apply-by-email
  addresses** (researched and live-probed for detail-page email rates;
  existing boards audited first — CareerPoint 100% / Jobs in Kenya 55% /
  Ajiraplex 50% email-bearing vs the new title-only boards at 0%):
  **Employd Staffing** (all ~29 live roles on one page, every advert
  with a direct apply email — parsed with description + email attached),
  **SSL Recruitment** (15 adverts, 5/5 sampled details carry the agency
  apply address) and **Early HR Consultants** (12 adverts, 4/5 sampled
  details carry one). The two aggregator-style boards attach their
  emails through the scan's detail enrichment. Sources migration v12
  seeds all three into existing installs (account-global, incl. cloud).

## v1.1.63 - Sources: transient failures no longer cry wolf, Indeed KE retired, 7 new boards (4 local + 3 internship), sources now account-global

### Fixed
- **Dead/rate-limited sources stop failing every scan.** DNS failures
  (indeedke's `getaddrinfo failed`), timeouts (jobooro) and HTTP
  403/429 (LinkedIn) were recorded as scan errors, so the blockers
  centre warned "A job source had errors on the last scan" forever and
  its only suggested fix was a rescan — which cannot resurrect a dead
  DNS name. Transient network/rate-limit failures are now classified
  (`discovery.is_transient_source_error`), recorded in source health
  (which already backs a failing source off to every 4th due scan) and
  reported as "N source(s) unavailable" in the scan detail instead of
  the error channel. The blocker also stays silent when every named
  failure is transient or the named source has since been disabled;
  genuine fetcher bugs still raise it.
- **The source-errors blocker fix now actually fixes something.** When a
  scan errors on a named source, "AI suggest fix" proposes disabling
  exactly that source (the removal list is recomputed deterministically
  at apply time — the AI only words the explanation, it never picks
  which sources to drop). Disabling clears the warning immediately.
- **Indeed KE retired.** `ke.indeed.com` no longer resolves at all
  (authoritative DNS returns SOA only, no A/CNAME) and
  `www.indeed.com` bot-blocks this app's HTTP client, so the source
  could never fetch anywhere. Migration v9 strips it from existing
  installs; the fetcher stays registered for a manual re-add.
- **Sources are account-global.** `sources`, `custom_sources` and
  `career_pages` are no longer per-profile settings: one centrally
  migrated list serves every profile and the cloud schedule, and edits
  from any profile apply to all. (Stale per-profile copies in older
  databases are simply ignored.) Beginner mode stays per-profile, so
  internship hunting follows each person's own toggle.

### Added
- **Four more local Kenyan boards** (live-validated through the app's
  own fetcher + parsers): PigiaMe classifieds, JobInKenya location RSS
  feeds, AtomCareer listings, and Joballer employer-grouped vacancies.
  Kenyajob.com and Jooble Kenya were probed and rejected (403 to this
  client); Kazi.ke is JS-only with no server-rendered listings.
- **Three dedicated internship boards for Beginner mode**:
  Internships.co.ke, CampusBiz (internship / graduate-trainee /
  attachment categories) and Cazini internships (268 live
  internships/attachments/trainee programmes). These hunt **only**
  when the active profile's Beginner mode is on — with it off they are
  not fetched at all (noted in the scan detail). Existing installs
  pick all seven boards up via sources migrations v9–v11; the cloud
  schedule applies the same migration to its synced database on the
  next run.

## v1.1.62 - No duplicate employer contacts: portfolio-only resends stopped, company variants + form channels guarded

### Fixed
- **Corrected-resend sweep no longer resends for a portfolio-only miss.**
  When `portfolio_url` was first configured, every cloud email sent before
  that (which had passed the checklist then) suddenly "failed" the new
  portfolio item and 22 employers got a second, duplicate-looking email.
  The sweep now only resends for material defects in the delivered email
  (missing CV, broken/placeholder body); a portfolio-only miss is left alone.
- **Employer matching tolerates syndication variants.** The cross-channel
  duplicate guard compared employer names exactly, so "Kenya Accreditation
  Service (KENAS)" vs "KENAS" (and shortened forms like "Acme" vs "Acme
  Holdings") slipped through and the same position was submitted twice.
  Matching now also accepts a shared parenthetical acronym, an
  initials match, or one name's tokens contained in the other's.
- **Form channels are duplicate-guarded too.** Manual form-assist
  (`start_assist`) and the cloud auto-submit (`formsubmit.attempt`, defense
  in depth behind the caller's check) now refuse when this profile already
  sent the same employer+position by any channel — previously only the
  email send path was guarded, which is how a position got submitted by
  form after an earlier form/email submission under a variant name.

## v1.1.61 - AI drafts weave in the portfolio link; cloud runs always execute as main

### Fixed
- **AI application drafts creatively include the portfolio link.** The
  Generation Agent prompt no longer asks for one stock "My portfolio is
  available at …" sentence: it must weave the exact `portfolio_url` into the
  body (and cover letter) as evidence for THIS posting — tied to a confirmed
  fact/requirement, phrased freshly per employer, never claiming portfolio
  contents that are not in the confirmed facts, and copied
  character-for-character. A per-request mandatory block repeats the exact
  URL in the instruction itself; a draft that drops/mangles it is re-asked
  from the next model with an explicit note, and if every model omits it the
  best AI draft is kept with the exact URL inserted before the closing
  instead of falling back to the stock template.
- **Cloud runs can never execute as the wrong profile.** The headless cloud
  entry (`main.py --headless-scan`) now activates the main profile before
  scan/report/repair: a bundle seeded while another profile was active
  previously ran the scheduled executor as that person (their profile mirror,
  CV and settings). The CLI seed (`tools/cloud_data.py seed`) likewise
  refuses to pack a data dir whose active profile is not main.
- **Portfolio backfill no longer gives up permanently.** The one-time
  backfill marker was stamped even when no URL was found anywhere, blocking
  the link forever for users whose CV/signature gained a Portfolio line
  later (this is what starved the cloud bundle). The marker is now set only
  when a URL was found; a deliberate manual clear still sticks.

## v1.1.60 - Portfolio URL stays on its own profile

### Fixed
- **Portfolio link no longer leaks across profiles.** v1.1.59's one-time
  backfill wrote the main profile's `portfolio_url` into the singleton
  profile row unconditionally — but that row holds whichever profile is
  *active*, so upgrading while another profile was active gave that
  profile (and its snapshot) the main profile's link, and its
  applications would have carried it. The backfill now writes the active
  row only when main itself is active (main's snapshot always gets the
  URL), and a one-time repair pass clears main's exact URL from any
  non-main snapshot or non-main-active row it reached. Every other path
  (generator, AI facts, checklist/repair, mailer, form-fill, CV
  suggestions) already read only the active profile's own field.

## v1.1.59 - Portfolio link in every application email

### Added
- **Portfolio URL profile field.** A new confirmed profile field
  (`portfolio_url`, My Profile → Identity & contact) extracted from a
  CV's "Portfolio:" header line by both the built-in parser and the AI
  Document Agent (validated against the CV text — never invented), and
  backfilled one-time from existing CVs/signatures on upgrade.
- **Portfolio link guaranteed in application emails.** When set, the
  local generator puts "My portfolio is available at …" in the email
  body and cover letter; the AI Generation Agent is instructed to
  include the exact URL; the pre-send checklist gains a "Portfolio
  link appears in the email body" item and the draft repair inserts
  the sentence when an AI draft omits it; and the mailer appends the
  link at send time if a prepared draft still lacks it. Online-form
  Assist also fills Portfolio/Website fields from the same fact.

## v1.1.58 - Always-visible Sign out & switch account

### Fixed
- **Sign out is now discoverable.** The only Sign out button lived inside
  the My Profile account form; the always-visible sidebar now has
  "Sign out & switch account" under the profile selector, wired to the
  same logout flow (pause the profile's agent, drop queued sends, release
  the executor lease) → the lock-screen account picker, where the next
  person must enter THAT account's own password before anything runs
  (profiles: their own sign-in password; main: the account password).
  The sidebar switcher and per-profile buttons already enforced this
  server-side (401 without/with the wrong password) — this makes the
  path findable, which matters especially for non-main consoles whose
  dropdown lists only themselves.

## v1.1.57 - Profession-first scoring that works for every profession; new profiles are never blind

### Fixed
- **Startup no longer pauses other profiles.** The startup cloud check in
  `serve()` auto-paused the local agent profile-blind: every restart while
  Faith was active (cloud schedule on) silently flipped `agent_enabled`
  off (reproduced live). It is now main-workspace-only
  (`cloud_startup_applies`), matching the runtime workspace-aware guards.
- **Profession gate tightened.** A single level word ("intern",
  "development") no longer makes a posting profession-relevant for
  non-cluster profiles, and stem matching no longer lets "Associate" pass
  as social work: relevance needs an exact target phrase, a target-phrase
  prefix, or two significant profession words in the title (the expanded
  finance cluster keeps its one-word variant rule). Top Matches/Jobs for a
  social-work profile no longer headline HR/finance postings.
- **Beginner classifier covers attache/volunteer titles** — Faith's own
  target roles ("Rehabilitation Support Attache", "Social Work
  Volunteer") were being beginner-skipped as "unknown".
- **Scoring works beyond finance.** The known-skills universe now includes
  social-work/human-services skills (counseling, case management,
  community development, child care, rehabilitation, advocacy, …) with
  synonyms; CV-dump skill phrases are normalized (colon tails and
  "X and Y" splits become matchable skills, instead of whole sentences
  that never appear verbatim in a posting); covered known skills are no
  longer floored back to 4 points by a verbatim-phrase miss; and
  title-prefix variants of a target phrase ("Program Assistant (WASH)"
  vs "Program Assistant - Community Development") earn partial role
  credit. Her relevant live jobs rose from a 52 plateau to 56–66.
- **New profiles are never blind.** Hunt terms derive from the profile's
  own skills when target titles are blank; `create_profile` auto-derives
  target roles from skills at creation; searched feeders
  (Fuzu/LinkedIn/ReliefWeb/Himalayas/CareerJet/Indeed KE) skip instead of
  defaulting to an "accountant" search; an identified profile with no
  targets/skills yields no finance-default terms. (Completely blank
  legacy profiles keep the historical defaults.)

## v1.1.56 - Every account has its own job pool (bucket)

### Fixed
- **Job pools are per-account now.** Jobs carried a global
  `UNIQUE(dedupe_key)`: one listing row existed per URL, owned by whoever
  discovered it first, and every other profile scored/applied against that
  shared row (shared pipeline state, shared Rediscover pool). Jobs now use
  `UNIQUE(dedupe_key, profile_id)` — existing databases rebuild in place at
  startup with all rows kept — and upsert/fresh-skip lookups are scoped to
  the signed-in account's bucket: each profile hunts, stores, scores and
  discards its OWN job rows for the same listing. Other accounts' rows are
  consulted only to inherit globally-dead listings (discarded/closed/
  expired) and a stored employer email. Search rotation and detail-text
  caching remain shared infrastructure; fetched jobs, scores,
  applications and pipeline state no longer are.
- **Profession-first relevance + auto-discard.** Additive scores let
  unrelated postings (HR/finance for a social-work graduate) top the
  rankings on location/education defaults, via loose stem matching
  ('socia' in 'Associate', two generic words anywhere in the text). A
  strict `profession_relevant` check — exact target-role phrase in
  title/text, or a significant whole target word in the title — now gates
  the scan producer, Top Matches headlines only profession-relevant
  listings, and the Jobs list orders relevant roles first. Unrelated
  own-bucket listings are auto-discarded (tombstoned) when re-fetched or
  profession-gate-rejected — never another account's row, and never a row
  carrying your application/handoff.
- **Applications/Handoffs/Inbox stay current per account.** Inbox reply
  matching and the known-employer set are scoped to the active profile (a
  reply can no longer link to or status-update another account's
  application); the IMAP watermark is per-profile; imported messages are
  stamped with the importing profile so unlinked replies stay visible to
  their owner; local scans now run the manual-handoff recheck for the
  active profile (stored-email conversions and no-email closures —
  previously cloud-only); switching/signing in background-refreshes the
  new profile's inbox and follow-ups immediately instead of waiting for
  the next completed scan; Applications list/detail scores are scoped to
  the active profile's match.

## v1.1.55 - A local scan hunts only the signed-in profile

### Fixed
- **Local scans no longer score the other profile's pool.** Board "latest"
  feeds are profile-blind — a second profile's scan was spending itself
  re-scoring the first profile's finance listings (gate-rejecting each with
  activity spam) instead of hunting her targets. The producer now applies
  a cheap relevance gate: a listing enters scoring only when its title/text
  evidences the ACTIVE profile's target roles (generic aggregator titles
  and text-less listings still pass for detail enrichment; cloud runs,
  which are main-bundle-only and deliberately widen email enrichment, are
  unchanged). The scan detail now names the profile it ran for and counts
  "N skipped (outside <name> target roles)".
- **Already-scored listings stay scored.** A listing a workspace scored
  once (gate-rejected, no application) is a quiet fresh-skip on later scans
  via its own match row — previously the global pipeline state belonged to
  the job's owner profile, so every scan of a second workspace re-scored
  the owner's whole known pool. A newly listed employer email, changed
  fingerprint or newer posting still reopens it, and manual Rescore still
  rescans on demand.
- **Follow-up nudges, rescore and dashboard matches are workspace-scoped.**
  `_followup_nudges` flagged every profile's submitted applications under
  whoever was signed in (main's finance follow-ups landing in Faith's bell
  and consuming the one-time notified flag), `rescore_all` rescored ALL
  jobs under the active profile, and the dashboard recent-matches join
  could show another workspace's score. All three now respect the active
  profile; the bell/activity feeds were already scoped to stamped rows.

## v1.1.54 - Each workspace gets its own application per listing; Beginner Mode switch finishes

### Fixed
- **One application per (listing, workspace).** `matches`/`applications`
  carried a global `UNIQUE(job_id)`, so a listing main had applied to was
  skipped as already handled in every other profile, and duplicate-send
  guards fired across workspaces. The tables now use
  `UNIQUE(job_id, profile_id)` (existing databases are rebuilt in place at
  startup with all rows kept and legacy rows stamped `main`): each profile
  scores and prepares its own application for the same listing, the
  duplicate/resend guards only see the active workspace, Rediscover wipes
  only the active profile's pool, and job/match queries are scoped
  consistently. A signed-in non-main console also no longer lists other
  profiles (the directory is for the sign-in picker), and the admin
  summary refuses non-main consoles.
- **Beginner Mode is a real switch.** Settings → Automation now shows a
  proper toggle with an ON/OFF state that saves immediately for the active
  profile when flipped (reverting with an error toast if the save fails)
  instead of a plain checkbox whose label always read OFF.
- **Onboarding requires a home country** (it drives the local/international
  search scope): the wizard rejects an empty country — falling back to the
  country part of "city, country" — instead of saving scope-blind (this
  also fixes a Python-ism, `rsplit`, that broke that fallback in the JS).
- **Speed + scoping:** GitHub workflow state is cached 20s for polling
  paths (the agent-start guard still reads fresh), browser/OCR detection
  is cached 60s and warmed up at startup, executor-lease publishes run in
  the background serialized to the latest state so they never stall
  start/pause and can never land out of order, and blockers (SMTP send
  failures, awaiting approvals, handoffs, source/inbox errors) now count
  only the active workspace.

## v1.1.53 - Cloud guards are workspace-aware; upgrades fire from any profile

### Fixed
- **Main's cloud schedule no longer blocks other profiles locally.** The
  local/cloud mutual exclusion was profile-blind: while the GitHub cloud
  schedule/run was active, every local profile was refused/auto-paused and
  starting a local agent tried to pause main's schedule. Now the exclusion
  applies only to the main profile (the cloud bundle's workspace): other
  profiles scan/run locally regardless — without pausing main's schedule,
  publishing the executor lease (lease payloads now carry `profile_id` and
  only main publishes), or syncing the bundle (sync up/down and auto-sync
  are main-only, as is cloud dispatch/scheduling). Still only one profile
  runs locally at a time (single active profile + switch pauses).
- **Automatic upgrades happen from whichever profile is active.** The
  forced-upgrade thread, manifest feed, download/resume, close-first
  install and notifications are profile-independent (verified by a new
  second-profile forced-upgrade test); upgrade activity is stamped to the
  active workspace, and toasts no longer borrow main's account avatar in
  other profiles' consoles.

## v1.1.52 - Each profile is its own workspace (protected per-person consoles)

### Fixed
- **Profiles no longer see or touch each other's data.** Jobs, applications
  and activity now carry a `profile_id` stamp (legacy rows count as main);
  every console surface — dashboard/analytics counts, Jobs, Applications,
  Handoffs, Inbox, Activity, exports, and detail/mutation endpoints
  (approve/submit/discard/regenerate/handoff actions) — is scoped to the
  active profile, so e.g. Faith Okatch no longer inherits Cheloti Amos's
  inbox/handoffs: each profile starts from its own history. Deleting a
  profile deletes its stamped history with it. Documents were already
  partitioned; the account page now shows the active profile's own
  identity, and account password/avatar changes are main-profile only.
- **Switching into a profile requires its password.** The in-session
  profile-switch endpoint previously switched with no credential check;
  it now mirrors sign-in (target profile's own password, or the account
  password for main/legacy, rate-limited), profile-password changes
  require the current password (or the main account), and linked-machine
  admin actions are main-only.
- **Cloud tunnel and GitHub identity are per-profile.** Other profiles no
  longer auto-share the main tunnel (their console reports no tunnel and
  starting a named tunnel refuses) until they configure their own or main
  enables "share tunnel with other profiles" in Cloud Hub (a main-only
  decision); GitHub repo/token are likewise per-profile.
- **Settings ownership enforced:** personal preferences (beginner mode,
  scan interval, sources, notifications, report/form prefs…) are stored
  per profile; shared machine settings (AI models/keys, tool paths,
  update feed, tunnel sharing) are main-managed only — other profiles'
  consoles show them read-only and the server ignores attempts to change
  them. Covered by new `test_linked_profiles` partition/tunnel/switch/
  settings-ownership cases.

## v1.1.51 - Automatic installer cleanup + Beginner mode (internship/entry-level search)

### Fixed
- **Only the current version's installer is kept.** Every downloaded
  Setup.exe and partial `.download` in `data\updates\` accumulated forever
  (five versions, ~700 MB, on the dev PC — the same on every client).
  `cleanup_old_installers()` now runs at startup and on every background
  auto-check pass, deleting superseded versions while keeping the running
  version's installer and any newer in-flight (resumable) download;
  locked files are skipped and retried next pass. Covered by new
  `test_core` cases (explicit/default keep, newer-download preservation,
  startup hook).
- **Beginner mode for students and new graduates:** a new Settings →
  Automation switch ("Beginner mode — internships & entry-level jobs only").
  When on, scans (local and cloud — the setting syncs in the cloud DB
  snapshot) keep only clear internship/entry-level/junior/graduate-trainee/
  assistant postings or 0–2 years' requirements, via
  `discovery.classify_experience`; senior-titled, 4+ years, and signal-free
  ambiguous postings are skipped before scoring and counted in the scan
  detail ("N non-beginner skipped"). The Discovery Agent status shows the
  mode while it is on. Covered by new `test_core` classification cases and
  a full pipeline scan test.

## v1.1.50 - Installer downloads resume after network drops instead of restarting

### Fixed
- **Upgrade downloads survive network switches/drops.** The installer
  downloader re-opened its `.exe.download` partial with `"wb"` on every
  retry (truncating all progress), had no HTTP Range resume, and used a
  600s read timeout — so a network change mid-download stalled for minutes
  and then restarted the 141 MB download from zero (stuck partials from
  v1.1.39/v1.1.45 were still on disk; a v1.1.49 attempt lost 52.9 MB the
  same way). Downloads now resume with `Range: bytes=<saved>-` (append on
  206; full rewrite only if the server ignores Range), a silent read times
  out after 30s and resumes, retries back off in-call, `IncompleteRead`
  bytes are saved, the advertised total is verified before the file is
  accepted, and the partial is preserved across auto-check passes so a
  download still completes when the network returns after a long outage.
  GitHub's asset endpoint was verified to honor Range (206 probe); new
  `test_core` cases cover reset-mid-transfer, preserved-partial resume on
  the next call, and Range-ignored rewrite.

## v1.1.49 - Automatic upgrades survive GitHub API rate limits

### Fixed
- **Update checks no longer go blind when `api.github.com` is rate-limited.**
  Clients poll the releases API every 5 minutes, and the anonymous quota is
  only 60 requests/hour per IP — several clients behind one IP (or one busy
  client) exhaust it, get HTTP 403, and then see no new releases at all
  until the quota resets, stalling the whole forced-upgrade chain. When the
  API check fails, `check()` now falls back to the GitHub releases web page
  (`github.com/<repo>/releases/latest`, no API quota): the latest tag comes
  from the redirect, and the Setup.exe link from the page's lazy-loaded
  `expanded_assets` fragment (the deterministic
  `JobPilotAI-v<version>-Setup.exe` name is the last resort). A configured
  GitHub token still avoids the quota on the API path; the web fallback
  covers everyone else. Covered by new `test_core` cases for all three
  shapes (asset in page, asset only in the fragment, neither).

## v1.1.48 - Verification release for the forced-upgrade chain

Release published to verify that a v1.1.47+ client automatically detects a
new GitHub release, closes first, installs silently, and relaunches cleanly
(no PyInstaller DLL error), restoring the last view. No functional changes
beyond v1.1.47.

## v1.1.47 - Fix "Failed to load Python DLL" on upgrade relaunch

### Fixed
- **Upgrade relaunch no longer inherits PyInstaller's worker environment.**
  The detached runner now strips `_PYI_*`, `PYINSTALLER_*` and `_MEIPASS*`
  from its environment (in both Python and the PowerShell relay) and sets
  `PYINSTALLER_RESET_ENVIRONMENT=1`. PyInstaller 6.10+ otherwise sees an
  inherited `_PYI_ARCHIVE_FILE` matching the exe path, assumes the relaunched
  exe is the old app's worker child, skips extraction and tries to load
  `python313.dll` from the old `_MEI` folder deleted on shutdown — producing
  "Failed to load Python DLL" on the post-upgrade launch while a direct
  launch worked. This completes the close-first upgrade chain: app exits →
  silent installer → fresh top-level relaunch → last view restored.

## v1.1.46 - Close-first upgrade runner verifies the old process exited

### Fixed
- The detached upgrade runner now explicitly checks that the old JobPilot PID
  is gone after `Wait-Process` before starting the installer (and aborts if
  it is still alive), so files can never be replaced under a running app.
  Installer args are passed as a proper list; download log wording matches
  the close-first sequence.

## v1.1.45 - Relaunch returns to your last view (sign-in page fallback)

### Fixed
- **Upgrade/restart relaunch restores where you were:** every navigation
  persists the current view (`localStorage jp_last_view`); on boot the app
  restores that view instead of always landing on Overview. When the
  server-side session ended (typical after an upgrade restart) the lock /
  sign-in page shows first — the requested fallback — and boot restores the
  saved view right after sign-in. Unknown/absent saved view → Overview.
  Applies to installed-app relaunches (new browser tab, same browser
  profile) and in-tab reloads after a version change alike.

## v1.1.44 - Close the app before upgrading; pinned release toolchain

### Fixed
- **Upgrades close the app first, then install, then relaunch:** forced
  auto-upgrades, manual "Upgrade now", and remote-admin installs now detach a
  small runner that waits for the JobPilot process to fully exit (files
  unlocked — nothing is replaced under a running exe) before launching the
  installer; Inno's postinstall step relaunches the upgraded app. Previously
  the installer was launched first and the app closed seconds later, racing
  file replacement.
- **Release toolchain pinned to the proven combo** (PyInstaller 6.17.0 +
  Python 3.13.7 in `release.yml`): v1.1.43's CI build (PyInstaller 6.22.3)
  died at launch with "Security validation failure: unexpected name of
  application's home directory!" and was pulled from `releases/latest`
  (marked prerelease). Clients on v1.1.42 go straight to v1.1.44.

## v1.1.43 - One local agent control; pausing really stops in-flight work

### Fixed
- **Pause is real, not just "no future scans":** pausing the local agent now
  cancels any in-flight scan/rescore cooperatively (generation token checked
  by workers between items and by producers between fetches; the run is
  recorded as `cancelled`) and drops queued auto-sends — previously a scan
  already running kept scoring, creating applications and sending to
  completion while the UI said "paused". Applies to manual pause, the
  cloud-executor takeover, and sign-out/account switching. A one-off
  "Scan now" started while paused still runs to completion (explicit user
  action), and cloud-mode runs are unaffected.
- **Exactly one local Start/Pause control:** the duplicate toggles on the
  Overview setup card, in the agent status panel, and in Cloud Hub are gone
  (Cloud Hub now shows a read-only local-agent state pill). The single
  top-bar toggle always reads fresh state from `GET /api/agent` before
  deciding (never a cached dashboard snapshot), ignores re-clicks while a
  toggle is in flight, asks before starting locally while the cloud
  schedule is ACTIVE (starting local pauses the cloud schedule), and
  refreshes every surface afterwards. No more contradictory buttons.

## v1.1.42 - New releases are detected online and forced-upgraded on every client

### Fixed
- **Clients now detect new releases out of the box and must upgrade:** every
  desktop client polls the official GitHub `releases/latest` feed by default
  (a blank manifest URL now falls back to it instead of disabling online
  detection), at startup and every 5 minutes. When a newer release exists the
  client automatically downloads it and silently installs + restarts (data
  kept) — the old Off/Notify/Download modes are gone and any legacy stored
  value is coerced to forced install on read/write, so no install can stay
  behind (first upgrade to v1.1.42 itself is still manual: run the new
  Setup.exe once). A running scan is deferred rather than interrupted, failed
  downloads retry on the next pass, and already-launched versions never loop.
- **Publishing a release now actually reaches clients:** new
  `.github/workflows/release.yml` — pushing a `v*.*.*` tag that matches
  `jobpilot/__init__.py` builds the PyInstaller app + Inno installer on a
  Windows runner and publishes the GitHub Release with
  `JobPilotAI-v<version>-Setup.exe` attached (the asset clients poll and
  forced-install). Manual workflow runs can build only (artifact upload).
  The installer filename now derives from `AppVersion`, so CI/local builds
  always agree.
- **Settings → App updates** now shows the single forced mode and says blank
  manifest = official releases feed; `check()` reports `forced`,
  `manifest_url`, and `update_source` (local/online/git), and manifest
  fetches use the saved GitHub token when present (avoids the anonymous
  API rate limit). Server deployments still update by redeploying only.

## v1.1.41 - Switch accounts via pause + sign-out, clearer profile labels, strict local/cloud exclusion

### Fixed
- **Selecting another profile account now pauses + signs out first:** the sidebar
  switcher and the "Sign out & sign in as this account" button no longer swap
  profiles silently while you are signed in. They refuse mid-scan, pause the
  local agent, drop queued auto-sends, release the desktop executor lease, and
  sign you out (the lock screen preselects the requested account); only after
  you enter that profile's own password does `POST /api/unlock` activate it
  (atomically, with a single background rescore). Signing out from Settings
  uses the same pause-first cleanup.
- **Local and cloud can never run together:** besides the startup check, the
  agent supervisor now checks the GitHub cloud schedule/run at runtime and
  auto-pauses the local agent (clearing any stale local executor lease) as soon
  as the cloud is active; the lease heartbeat clears stale leases too, and
  local rescores refuse while the cloud is the executor. Status labels now say
  explicitly which executor is active and that the local agent is paused
  because the cloud is active.
- **No more confusing "same account login" / "● active" wording:** the sidebar
  now says "Signed-in profile · one account at a time", profile rows show
  "Signed in" / "Signed out" (separate from the local/cloud agent status),
  and the lock-screen picker marks the current account as "(signed in)".
  Requires the app password lock to be enabled to switch accounts.

## v1.1.40 - Sign-in screen subtitle follows the picked profile account

### Fixed
- **No more misleading "Signed in as \<main account\>" on the lock screen:**
  with several standalone profile accounts, the subtitle now starts neutral
  ("Choose the profile account you're signing in as…") and updates with the
  picker selection — `Signing in to the "\<label\>" account — enter its own
  password` (or "the account password" for main/legacy profiles) — and
  switches to a creation message while the create-a-profile form is open.

## v1.1.39 - Deleting a profile deletes the entire account with all its data

### Fixed
- **Profile deletion is now total, never a merge into main:** deleting a
  standalone profile (My Profile → Delete, as the main account) removes the
  whole account — its row (own password, profile fields, per-person email
  settings/secrets) **and** all its Career Vault documents and CV files on
  disk. Previously its documents were moved to the main profile; that no
  longer happens. Deleting the currently active profile switches back to
  main first (refused mid-scan); the main profile itself remains
  undeletable. Account-wide jobs/applications history is shared by design
  and is unaffected, as it carries no per-profile ownership.

## v1.1.38 - Standalone profile accounts: own password each + per-profile setup wizard

### Added
- **Each new profile is a complete standalone account, like the main one —
  with its OWN sign-in password.** `person_profiles` gains a PBKDF2
  password (same scheme as the account password); the sign-in picker's
  unlock verifies the picked profile's own password (the main profile and
  legacy profiles without one still use the account password). The
  lock-screen "create a new profile" flow now collects the new account's
  own password (current account password only authorizes creation), the
  in-app add-profile form accepts one too, and My Profile → *Its sign-in
  password* sets/changes it later (`POST /api/profiles/<id>`).
- **New profiles run the setup wizard scoped to themselves:** whenever a
  non-main profile becomes active without finished setup (blank essentials
  and/or no own password — after lock-screen creation, in-app creation, or a
  sidebar switch), the wizard opens in profile mode: its own password step
  (only when it has none yet), CV upload + parsing into ITS Career Vault,
  career essentials + profession templates, its own SMTP step and IMAP
  extras. Shared account steps are skipped and never duplicated — AI model
  connection (models are account-wide) and the Cloudflare tunnel step stay
  main-account only; a profile-mode save never touches the main account
  identity or password.

## v1.1.37 - Sign-in screen: always-visible profile picker + create-a-second-profile

### Fixed
- **Sign-in (lock) screen now shows the profile picker always and can create
  a second profile:** v1.1.36's picker was hidden (`display:none`) until more
  than one profile already existed, and creating a profile was only possible
  inside My Profile after sign-in — so from the sign-in page there was no way
  to choose a profile or add one. The picker now renders whenever any profile
  exists, and a "＋ Create a new profile instead" toggle on the lock screen
  collects label/name/email. Creation stays password-first: the account
  password is verified via unlock before `POST /api/profiles` runs (an
  unauthenticated create is still refused 401), then the new profile is
  switched to active and the app reloads into it, ready to fill in My Profile
  and upload its CV.

## v1.1.36 - Linked machines (admin inspection + remote fixes/upgrades), multi-profile accounts, upload progress everywhere

### Added
- **Linked machines (Settings → Linked machines — admin inspection):** this
  machine's admin generates an inspector token (shown once, stored only as a
  SHA-256 hash); another JobPilot registers this machine's address + token
  and can fetch a **read-only diagnostic summary** (agent/scan health +
  last-run errors, performance counts, blockers/issues, readiness —
  email/AI/IMAP/Gmail/tunnel — profiles, recent activity; never any secret
  values) and, crucially, **run admin actions without physical access**:
  start a scan, rescore, pause/start the agent, start/stop the tunnel,
  check for updates, and **ship an upgrade** (silent install from a
  Setup.exe URL such as a GitHub Release, or the machine's configured
  update source; data kept, app reopens upgraded). Tokens are
  credstore-encrypted on the inspector, revocable instantly on the target,
  and can never send mail, change settings or read CVs/passwords.
- **Multiple person profiles under one account login (My Profile + sidebar
  switcher + sign-in profile picker):** add profiles with their own fields,
  CV and Career Vault documents (documents carry a profile owner; uploads,
  matching CV text, attachments and the Vault all scope to the ACTIVE
  profile). **Only one profile runs at a time** — switching is refused
  mid-scan, and the incoming profile's rescore serializes on the agent scan
  lock. Account password, SMTP/AI settings and shared jobs/applications
  history stay account-wide; the legacy profile becomes "main" automatically.
- **Per-model AI test/save/status:** every AI pool row now shows its own
  status pill (✓ Configured / ✗ Not configured — missing… / ● Unsaved
  changes / Saved · disabled) plus **Test this model** (tests the row as
  typed; a blank key reuses the saved key for that base URL + model) and
  **Save this model** (upserts only that row, preserving saved keys) buttons.
- **Upload/parsing progress everywhere:** Vault batch uploads now show
  per-file working/done/failed rows that stay visible (the category filter
  resets so new files actually show), and the My Profile CV upload, wizard
  CV upload, Vault re-parse and "Tailor a custom template from CV" flows get
  a persistent status box with a moving bar + elapsed-seconds timer while
  the server works, ending in a stayed ✓/✗ result (never a disappearing
  toast alone).

## v1.1.35 - Permanent GitHub-task failure fixes: watchdog pause stand-down, new-key sync guard, Node 24 actions

### Fixes
- **Watchdog no longer fails red when the cloud schedule is paused:**
  starting the local agent auto-pauses (disables) the GitHub workflow by
  design, and the watchdog then failed every stale-save check with HTTP 422
  "disabled workflow". The watchdog now checks the workflow state first and
  stands down green while it is deliberately paused (PC executor / manual
  pause), and also treats a dispatch-time 422 the same way. Dropped-slot
  self-healing is unchanged while the workflow is active.
- **Sync refuses to push with a brand-new key over an existing bundle:**
  if `cloud-data.key` is missing locally, a fresh key was generated and the
  next sync pushed a bundle the scheduled runs (secret key) could not
  decrypt — cloud restore `InvalidToken` failures. `sync_up` now refuses in
  that case and directs you to seed once (publishes the key to the GitHub
  secret); first-ever seeds (no remote bundle yet) still push.
- **Actions bumped off Node 20:** `actions/checkout` v4→v7 and
  `actions/setup-python` v5→v7 in the cloud workflow, removing the
  deprecation warnings on every run.

## v1.1.34 - Senior-scope false-positive fix; email signature satisfies cover sign-off check

### Fixes
- **Coordinating with a senior person is no longer "senior scope":** the
  scope detector ignored sentence context, so "Coordinating closely with the
  head of finance, the Accounts Associate I is responsible for bank
  reconciliations..." (ICEA Lion) was rejected as heading the finance
  function. Coordination/reporting prefixes ("reporting to the…", "working
  with…") now suppress the match — genuine owned scope ("Head of Finance
  responsible for…", "you will manage a team of 5") still fires.
- **Configured email signature satisfies the cover-letter sign-off check:**
  drafts failed/send-blocked on "Cover letter … contact missing" even though
  the sender's signature (appended to every sent email) already carries the
  sign-off and contact details. The checklist now accepts that signature
  instead of demanding the same block duplicated inside the cover text.

## v1.1.33 - Cloud bundle diet (hub 503 fix); AI grounding guardrail + cover-letter retry

### Fixes
- **Cloud Command "Hub API failed (503)" fixed:** local `jobpilot.db.bak-*`
  safety backups (~18 MB each) were being packed into every encrypted cloud
  bundle, inflating `data.enc` to ~60 MB that the Cloudflare command-hub
  Worker must download and decrypt on every cache miss — intermittently
  failing at the edge. `clouddata.pack()` now excludes `.bak*` backups (they
  stay on this PC as recovery points) and SQLite `-journal` files, shrinking
  the bundle by roughly two-thirds.
- **AI drafts are fact-grounded:** the generation prompt now forbids
  presenting a posting requirement as your own experience or inventing
  metrics, and a deterministic checker rejects percentage metrics that appear
  nowhere in your confirmed facts (e.g. an invented "100% accuracy") —
  the AI is re-asked once with the unsupported tokens named, otherwise the
  fact-safe tailored local draft is used.
- **Cover letters:** an unusable AI cover letter is re-asked from the next
  model for a distinct complete letter. No signature/contact block is ever
  appended by code — your configured email signature at send time remains
  the single sign-off, exactly as before.

## v1.1.32 - Automation-only preparation; internships never auto-approved unattended

### Fixes
- **The Manual approval mode is gone — preparation is automated:**
  Settings → Automation → Approval mode now offers only Hybrid (auto-approve
  strong 85+; the rest wait for your Approve button) and Auto. Any legacy
  `manual`/`approval` value saved by older versions normalizes to Hybrid, so
  relevant jobs at your match threshold are always auto-prepared. The
  "Draft preparation" opt-in is also removed (`prepare_review_band_drafts`
  setting deleted): Review-band (55+) jobs are drafted again as awaiting-
  approval drafts — **relevance decides preparation, not the eligibility
  band**. The local profession gate still blocks unrelated titles, and now
  variant titles pass on the full cloud requirements gate alone (no more
  70+ floor for a gate-passing variant title). Postings that hard-require
  current student enrolment (continuing-student / introduction-letter
  wording) are never auto-prepared, whatever the title.
- **Internships/attachments are excluded from cloud eligibility:**
  the strict cloud gate itself rejects them (hard reason, never
  AI-overridable), so a cloud run never assesses them as sendable — they
  may still be discovered/listed locally. Cloud runs skip fresh ones
  entirely (no draft, no send, counted as `cloud_skipped_internship`);
  the cloud awaiting-draft sweep leaves locally-drafted ones Awaiting for
  your own decision instead of auto-sending them; manual-handoff conversion
  and the fallback draft skip them too. Locally they may be drafted but
  auto-approval is always withheld. Graduate TRAINEE programmes are
  salaried entry roles and are not affected.
- **Every email is AI-drafted and fine-tuned to its own job:** a generic
  AI draft that ignores the posting is now re-asked once with corrective
  guidance naming that posting's duties/requirements and your most
  relevant facts (previous draft fed back as do-not-copy) — the re-drafted
  AI letter is stored; the relevance-ranked local draft is only the last
  resort when the retry also misses the posting, instead of one standard
  template being reused for all jobs.

## v1.1.31 - Fast-first AI with next-model fallthrough; relevance-led applications

### Fixes
- **AI generation no longer stalls on slow models or re-asks failing ones:**
  free-router/reasoning entries are demoted in pool ranking (measured
  latency + consecutive-failure health now feeds the ranking), generation
  timeouts drop to 20s, and — critically — an unusable reply (unparseable,
  placeholder, empty) now falls through to the NEXT model with the tried
  entry excluded, instead of retrying the same model. The only same-model
  retry left is rate limiting (HTTP 429 honours Retry-After, capped 20s);
  every other failure fails fast to the next model. Generation calls are
  serialized behind a lock so parallel pipeline workers cannot burst
  free-tier limits into 429s. Fallbacks are logged with the exact reason
  (`LAST_GEN_ERROR`: provider message, unusable reply from model X, or
  all-models-rate-limited) instead of a generic shrug. Local-template
  fallback remains only as the last resort after every configured model
  has been tried.
- **More free models preconfigured, and Groq reasoning fixed at the source:**
  live diagnosis showed Groq's gpt-oss burning its entire token budget on
  reasoning (1398/1400 tokens, zero content). `reasoning_effort=low` is now
  sent for gpt-oss/o-series on Groq/OpenAI (reasoning tokens 1398→27, full
  tailored body in <1s), length-truncated empty replies retry once with
  doubled budget, and only 429/503 retry the same model. New seeded
  presets (verified against providers' live model lists + a real
  generation call): Groq GPT-OSS 120B, Groq Qwen 3.8 27B, OpenRouter GLM
  5.3 Free, Gemma 4 31B Free, Nemotron Lightning Free — appended to
  existing installs' pools too, keyless until you paste the provider key
  once (it then propagates to that provider's sibling models on save).
- **Qualified-only draft preparation (saves model calls):** locally, only
  eligible (70+) jobs are auto-prepared now. Review-band (55-69) jobs stay
  scored/listed for manual preparation instead of spending AI generation
  on borderline drafts (opt back in via Settings → Automation → Draft
  preparation). Cloud runs already only prepare post-gate-qualified jobs.
- **Applications lead with the experience THIS job needs:** a relevance
  engine (`generator.lead_sentence`, job-reworded highlight ranking,
  `job_requirement_sentences`) picks the strongest-matching experience
  sentence to open with — e.g. loan repayments/delinquencies/portfolio
  work for a collections posting instead of a treasury summary dump.
  The AI prompt receives the pre-ranked relevant experience and the
  posting's requirement lines as grounding, with stock phrases banned;
  a relevance guardrail in `_generate_smart` rejects a fluent-but-generic
  AI draft when the tailored local draft covers the posting's wording
  better. Same path locally and in cloud runs.

## v1.1.30 - First-run fixes: no scans before setup, extensive CV analysis, installer hardening

### Fixes
- **Fresh installs no longer scan/draft before the setup wizard is
  finished:** the background loop waited on nothing — first run defaulted
  the agent ON and the startup scan auto-prepared applications against an
  empty profile and pre-seeded finance titles within seconds (verified on
  a clean data dir). `_setup_ready()` now gates the startup/scheduled
  scans and the Agent-start immediate scan; finishing the wizard triggers
  the first scan with the user's real profile (unchanged `finishWizard`
  flow). Fresh profiles are also no longer pre-seeded with finance target
  titles — the wizard's mandatory targets step collects the user's own.
- **First page no longer waits on GitHub:** the startup cloud-guard checks
  (up to ~30s of network timeouts offline) ran synchronously before the
  HTTP port bound. Still synchronous for set-up installs; for pre-setup
  installs they now run in a background thread (scanning is setup-gated,
  so mutual exclusion cannot race).

### Improvements (CV analysis)
- **Extensive CV parsing** (`documents.suggest_profile_fields`): word-
  boundary keyword scans (the old substring scan hallucinated skills like
  "HR" from "through") over KNOWN_SKILLS plus an extended cross-profession
  vocabulary (healthcare, teaching, logistics, sales, trades, IT, admin);
  cleaner skill tokens (proficiency tails stripped, `/` splits); known
  certifications detected anywhere in the CV; availability and industries
  suggested from actual CV wording; education fallback now pulls the
  institution line; experience fallback reconstructs role blocks around
  date ranges when no work-history section exists.
- **Experience-length analysis → max-years cap:** `_experience_months`
  merges every employment date range (month names, `MM/YYYY`, open-ended
  "Present", year-only) without double-counting overlaps; the suggested
  `max_years_exp` is now `ceil(total years) + 1` (clamped 1–15) — the
  approximated ceiling the matcher uses for its hard year limit. Years
  detection also understands spelled-out and parenthesised numbers
  ("five years", "three (3) years") in both CVs (`matching._years`) and
  postings (`matching._required_years`).

### AI setup & profession templates
- **API-key setup can no longer silently wipe a working key:** the wizard
  saved the model pool as only its own entry (deleting previously
  configured models), and choosing a saved preset minted a keyless entry
  the server could not match to the stored key. The wizard now merges
  into the existing pool, the server preserves saved keys by id *or* by
  (base_url, model), pasted base URLs are normalized (bare hosts gain
  /v1, pasted /chat/completions suffixes are trimmed, keys trimmed),
  transient provider failures retry once before pool fallthrough, and
  "Test connection" can validate one specific entry (key + base + model)
  with a reasoning-aware ping plus an advisory /models listing check —
  provider error messages (401 bad key, 404 model…) surface verbatim.
- **AI CV analysis is extensive and cross-checked:** the Document Agent
  prompt now reasons section-by-section (every role's exact dates, merged
  years total, exhaustive named skills) and returns industries/target
  titles; its output is validated deterministically against the CV text
  (invented emails/phones/skills/metrics are dropped) and merged safely
  over the built-in parse (skills/certifications unioned, labelled
  contact facts and the computed max-years cap win). `<think>` reasoning
  blocks are stripped before parsing.
- **Profession templates:** 14 optional templates (Accounting & Finance,
  Nursing & Healthcare, Teaching, IT & Software, Sales & Marketing, HR &
  Admin, Logistics, Construction & Engineering, Customer Service, Banking
  Operations, Media, Hospitality, Agriculture, General/Entry Level), each
  with an extensive curated target-role list plus core skills. Pick one in
  the setup wizard or My Profile to fill the fields, then edit/add/remove
  titles freely. The built-in CV parser also suggests the matching
  template's titles when a CV demonstrably held one of its roles. A
  **custom template can be tailored from the user's own CV** in one click
  ("✦ Tailor from my CV (AI)" in the wizard/profile pickers): configured
  AI models design the extensive role list from the actual CV (pool
  fallthrough, validated skills), the built-in parser templates it when
  no AI is configured; the result is saved as a deletable custom template
  and applied to the profile fields for free editing.
- **Applications are tailored per job, not one stock template:** the local
  generator now seeds opening/structure/closing variants by job and ranks
  highlights + skills by overlap with the posting's own wording (blank or
  "Anonymous" employers no longer print "Dear Hiring Team at your
  company"). The AI Generation Agent's prompt requires referencing the
  posting's stated duties by name, varying structure by job type, and
  deliberately differing from samples of recent applications (passed as
  anti-copy context); an unusable first reply retries once at higher
  temperature instead of silently falling back to the template. The
  checklist-repair regeneration path uses the same AI-first generation
  (`_generate_smart`) as first drafting, so cloud runs get identical
  per-job AI tailoring — no path rebuilds from the stock template while
  a model is configured.

- **AI job-source discovery (seeded sources stay the baseline):** Settings
  → "✦ Discover sources with AI" has the configured models propose new
  boards, employer career pages and RSS feeds tailored to the profile
  (curated country/profession catalogue when no AI is configured). Every
  candidate is live-validated before it can be added — reachable, feed
  items or job listings actually detected, duplicates and already-seeded
  hosts rejected — and only ticked, valid sources are persisted:
  career/board pages join the existing watchlist, RSS feeds become
  `custom_sources` fetched generically each scan. Additions re-validate
  server-side; nothing is added on a client's say-so.

### Defaults / installer
- **Seeded percentage defaults:** `skills_coverage_pct=60` joins
  DEFAULT_SETTINGS and now actually drives the strict requirements gate
  (clamped 1–100), alongside the existing seeded match threshold (55) and
  score bands (Strong 85 / Good 70 / Review 55).
- **Installer:** requires Windows 10+ (`MinVersion=10.0`); uninstalling
  interactively offers to also delete the `data\` folder (skipped during
  silent/upgrade runs so upgrades never wipe data); PyInstaller UPX
  packing dropped (fewer AV false-positives on first launch).

## v1.1.29 - Local profession gate: unrelated jobs are never auto-drafted

### Fixes
- **Local scans no longer prepare applications for unrelated professions:**
  additive scoring defaults (full education points for any degree mentioned,
  default experience points when no digit-years are stated, a skills floor,
  salary/other defaults) could carry a completely unrelated Nairobi posting
  to 55+ on location+education alone, and the local review branch drafted
  every 55+ job — hence an Obstetrician/Gynecologist draft (score 55) and
  NHC attachee drafts for a finance profile. A new local prepare gate
  (`_local_prepare_ok`) now runs before any local auto-draft: the title must
  match a target role (exact target/hunt phrase, optional plural) or, for
  variant titles, score >=70 with the full cloud requirements gate green.
  Auto-send additionally requires that strict gate locally (otherwise the
  draft is downgraded to awaiting approval). Blocked jobs stay
  scored/listed and can still be prepared manually from Jobs; cloud mode
  is unchanged. Eligibility recheck policy bumped to v4.

## v1.1.28 - Generic titles enriched first; dropped cloud slots self-heal

### Fixes
- **Generic aggregator titles no longer starve unevidenced in no-email:**
  detail fetches now pass through a shared priority gate — generic-titled
  (or generic-style-employer) pages jump ahead of ordinary fetches still
  waiting across ALL sources, not just their own queue (with a 45s aging
  promotion so ordinary fetches cannot starve). Previously a "Vacancies"
  page sat at the back of the global fetch semaphore behind faster
  sources' ordinary listings and rotated off its feed with no employer
  email found and no text to retitle from. Generic titles also lead each
  source's enrichment queue (bounded front), on top of the learned
  +3 hunt priority for generic-style employers.
- **Fetched detail text is cached and used as evidence:** the 24h detail
  cache now stores the fetched description (v4), the cloud producer
  reuses it instead of refetching the same page every scan/from every
  duplicate source, cache hits count as fetch evidence for
  persist+cooldown, and retitling uses the fetched detail text even when
  it is SHORTER than the listing excerpt (clean detail replaces long
  page-chrome excerpts for generic titles). Scoring prepares/sends and
  all gates are unchanged.
- **Dropped scheduled slots self-heal:** the cron moves off the congested
  :00/:30 boundaries to :07/:37 (GitHub delays/drops peak-minute
  schedules), the scan step gets a 35-minute hard timeout inside a
  45-minute job so the always-run save-back still executes after an
  overrunning scan, scan-wide enrichment is budgeted to 20 minutes so a
  typical run finishes inside the 30-minute interval (no
  concurrency-queue slot swallowing), and a new watchdog workflow
  (:22/:52) checks the cloud-data bundle timestamp and re-dispatches a
  scan when the last save is over 50 minutes old.
- **Save-back failures are loud:** the cloud-data push step exits nonzero
  when the restore marker or data key is missing, instead of warning and
  exiting 0 — a green scheduled run now always means its work was saved
  (the bundle-overwrite guard itself is unchanged).

## v1.1.27 - Skills-coverage gate: alternate-track skills no longer lose roles

### Fixes
- **Multi-department adverts no longer sink coverage:** skills that only
  name an alternate department track in the same advert (e.g. Nursing /
  Marketing / Graphic Design alongside Accounts/Finance), and words inside
  email addresses (`recruitment@…`), are excluded from the 60% coverage
  denominator. (NHC Maisha Management Trainee: a Finance applicant scored
  50% because the advert recruited for 8 departments.)
- **Coverage-only failures are never discarded on keywords alone:** the
  cloud sweep sends soft-only failures (skills coverage / title wording) to
  a trained Matching-Agent judge — approve falls through to auto-send,
  exclude discards on the AI's stated reason, unavailable/inconclusive
  stays awaiting the next run's retry. Jobs previously closed for soft
  reasons alone are reopened once for that AI recheck. Hard gate reasons
  (senior scope, years, education) are never AI-overridable.
- **dd-mm-yyyy deadlines recognised** (`on or before 30-12-2026`,
  `Submit by 5/1/2027`) with deadline-context guarding against bare dates.
- **Exact-phrase title gate + mandatory pre-send AI scan:** loose hunt
  roots (e.g. `techn` matching "Field Technician") no longer approve a
  role on their own — the gate requires an exact target-phrase title match,
  and when a Matching Agent is configured every cloud auto-send must pass
  an AI scan of the full posting against the confirmed profile first
  (approve → send; exclude → discard/blocked; inconclusive → retry next
  run). Nothing is approved on keyword roots alone.

## v1.1.26 - Expanded Kenyan sources: 5 new boards, full employer watchlist, freshness buckets

### Highlights
- **New Kenyan boards** (`vacancyco`, `workke`, `jobooro`, `careerjet`,
  `indeedke`): Vacancy.co.ke and Work.ke are live-verified parsers;
  CareerJet KE / Indeed KE / Jobooro are fetched as plain public pages (no
  CAPTCHA/login bypass — where a site blocks the fetch it fails cleanly,
  is health-tracked and backed off automatically). All 13 Kenyan boards
  are in the default source list and the fast lane.
- **Employer watchlist completed** (migration v3 appends without touching
  user edits): remaining banks (DTB, I&M, Family, National, SBM, Bank of
  Africa), microfinance/lenders (KWFT, Faulu, 4G Capital, Musoni, Tala,
  Branch, M-KOPA, Watu, Mogo), fintechs (Pesapal, Cellulant, Flutterwave,
  Onafriq), insurers (Britam, Jubilee, CIC, ICEA Lion, APA, Madison,
  Kenindia), all 9 recruitment agencies, government (PSC, NEAIMS, KRA,
  CBK, Treasury, KPA, NTSA, IEBC, KEPHIS, NSSF, SHA, KRC, KPLC, KAA,
  Nairobi County), universities (KU, Strathmore, Daystar) and
  retail/manufacturing/logistics (Carrefour, QuickMart, Bidco, Sameer,
  Siginon). The watchlist rotates each scan (60 pages / 240s cap) and
  per-page failures are tracked in source health.
- **Freshness prioritisation:** listings are processed freshest-first
  (≤24h → ≤7d → ≤30d → undated/open-deadline); the scan detail reports the
  buckets and any career pages that failed to load.
- **Original + actual URLs:** `jobs.apply_url` stores the detail page's
  real application link alongside the listing URL (also cached per detail
  page); cross-site duplicates merge both.
- **Kenya gate:** Kenyan sources drop vacancies positively based outside
  Kenya — including international-remote jobs that merely accept Kenyan
  applicants — in every scope except International.
- **Cloud pages wrap long lists:** target roles and sources render as
  contained wrapping chips (full-width cards) on the Cloud Command page,
  and the app Cloud Hub gained a wrapping target-roles line.

## v1.1.25 - Hex-encoded bundles: push protection can no longer reject save-back

### Fixes
- **GH013 bundle rejections eliminated:** GitHub Push Protection randomly
  matched partner secret patterns (e.g. VolcEngine `AKLT…` access keys)
  inside the Fernet bundle's base64 ciphertext, rejecting save-back pushes
  with `GH013: Repository rule violations` and losing whole scheduled runs
  (observed Dec 22 and Dec 26). Bundles are now hex-encoded — lowercase hex
  cannot contain those uppercase-prefixed patterns. `clouddata.unpack` and
  the Cloudflare Worker's decryptor accept both hex (new) and legacy base64
  tokens, so existing bundles and seeds keep working.

## v1.1.24 - Cloud awaiting sweep: correct, approve, or discard

### Highlights
- **Waiting drafts are re-checked every cloud run** (`_approve_awaiting_drafts`):
  score/threshold, seniority/experience/skills/title/education gate, AI review,
  duplicate-sent guards and deadline. Drafts failing only on content are
  repaired in place and, if still failing, regenerated from the confirmed
  profile and re-repaired; the best version is persisted even when blocked.
  Passers are auto-approved (origin=cloud) and queued to send.
- **Not-applicable drafts are discarded:** gate/threshold/AI failures,
  unusable recipients, expired postings and unfixable content close the draft
  (Failed/expired) with the reason recorded and the job marked closed, so the
  awaiting queue only holds actionable drafts. CV-only failures stay awaiting.
- **Fallback drafts require target-title relevance** (`hunt_title_match` or
  role component ≥ 9) — off-target review-band jobs are no longer drafted
  just to fill a run. Sweep cap raised to 100/run so blocked drafts at the
  head of the queue cannot starve newer passable ones.

## v1.1.23 - Auto-sync no longer latches false conflicts after its own push

### Fixes
- **Stale CDN meta caused false divergence:** the auto-sync tick compared the
  local marker against `meta.json` fetched from raw.githubusercontent, which
  can serve the pre-push timestamp for a while after our own push — latching
  a conflict on the next tick. On any marker mismatch the tick now re-checks
  the timestamp authoritatively via the GitHub contents API (`bundle_meta`)
  before declaring divergence.

## v1.1.22 - Bundle save-back retries transient push rejections

### Fixes
- **Cloud-data push retries 3× with backoff:** a transient rejection of the
  encrypted bundle save-back (e.g. GH013 during a concurrent auto-sync push)
  no longer loses the whole scheduled run — scan results, sent-application
  records and fresh-state are preserved on the next successful push instead
  of the runner's work vanishing and risking duplicate sends later.

## v1.1.21 - Network healing: SMTP retry, honest blocker, no cooldown on outages

### Fixes
- **SMTP send retries once on a fresh connection** after transport failures
  (server disconnect, connection reset/timeout — e.g. wifi drops). Permanent
  SMTP responses (auth, recipient/data rejections) still fail fast; note every
  smtplib exception inherits OSError, so response exceptions are excluded
  explicitly.
- **"SMTP send failing" blocker clears after a later success:** it now flags
  only when the latest send outcome is a failure (counting attempts since the
  last successful submission), mirroring the IMAP blocker. A transient
  disconnect that sends fine seconds later no longer warns forever.
- **No no-email cooldown on network failure:** detail enrichment reports
  whether the page was actually fetched; the 72-hour no-email cooldown (cloud
  producer, unattended gate, manual-handoff recheck) now applies only on a
  successful fetch with no listed email. Outages simply retry next scan.
- **MyJobMag fetcher bails after 3 consecutive page failures**, returning
  whatever the feed already produced instead of dragging the scan through
  sequential timeouts while the network is down.

## v1.1.20 - Per-run production safety net, paced LinkedIn, graceful ReliefWeb

### Highlights
- **Cloud runs always produce something:** after a 0-conversion scan, stored
  gate-passing emailed jobs are drained through the existing unattended gates
  until one queues to send; if none pass, the best eligible emailed job is
  prepared as an approval-only fallback draft. No standards lowered, no
  duplicate sends, and a run with no eligible job anywhere still honestly
  produces nothing.
- **LinkedIn paced:** one rotated term × one past-week page per run, stopping
  at the first 403/429 (source-health backoff defers later runs) instead of
  bursting 4 requests into HTTP 429.
- **ReliefWeb appname:** the jobs API now requires a pre-approved appname.
  Settings → Automation gains a ReliefWeb API appname field (persisted via
  DEFAULT_SETTINGS); an unapproved-appname 403 parks the source quietly for
  7 days instead of erroring every run, and saving an approved appname
  retries immediately.
- **Confirmed schedule pause:** the in-app backend polls GitHub until the
  workflow state actually flips and reports confirmed vs pending. Pausing
  never cancels an in-flight run — it finishes, and scheduled work picks up
  on resume (wording made explicit in both hubs).
- **Local boards stay fresh:** BrighterMonday joins MyJobMag, CareerPoint,
  Corporate Staffing and Jobs in Kenya on the every-scan fast lane, so a
  high-fetch/zero-new run no longer defers the source for later scans.

## v1.1.19 - Cloud pause fixed and daily reports scoped to today

### Fixes
- **Cloud schedule pause/resume works:** GitHub's enable/disable-workflow
  endpoints require `PUT`; the app and Cloud Command hub were sending `POST`,
  which GitHub answers with a misleading `404 Not Found` that looked like a
  wrong owner/repo. Both now use `PUT`, and the hub's 404 message names the
  token permission as a possible cause.
- **Daily cloud report window is timestamp-based:** after a successful daily
  email, the next report starts from that exact timestamp rather than from
  yesterday midnight. Upgrades without a timestamp report only today's
  activity, so yesterday is never repeated.

## v1.1.18 - Fresh-only scans, persistent job lifecycle & AI-assisted review

### Highlights
- **Already-handled listings stop coming back:** sent, expired, closed and
  drafted jobs carry a persistent `pipeline_state` inside the encrypted cloud
  database. Scans skip them before detail enrichment or rescoring, while a
  newly listed employer email, changed title/employer or newer posting date
  still reopens the listing.
- **No-email cooldowns are shared by the PC and cloud:** failed enrichment is
  recorded for 72 hours instead of being rediscovered every 30 minutes. A
  newly published employer address overrides the cooldown; guessed or
  job-board service addresses never do.
- **Fresher source rotation:** Fuzu's public JSON-LD board and LinkedIn's
  logged-out guest feed were added, and MyJobMag, BrighterMonday, Fuzu and
  LinkedIn now advance persistent per-source cursors stored in the encrypted
  database. Low-yield or repeatedly failing sources are deferred between runs.
- **Approved finance-title expansion:** the 13 agreed accounting, treasury,
  credit, loans, payments and reconciliation clusters are added to target
  titles; the 3-year experience ceiling and senior-role exclusion are unchanged.
- **AI-assisted Review classification:** a Matching-Agent verdict can explain
  or block a borderline cloud Review job, with the decision cached against the
  profile and listing. It is advisory only: the strict unattended requirements
  gate, checklist, duplicate guard and SMTP guards still apply unchanged.
- **Stale handoffs close cleanly:** week-old or URL-less manual handoffs with
  no employer email are closed once (with a listing-form instruction) instead
  of being requeued every scan. Valid handoffs with stored employer emails
  still convert to checked drafts.
- **Test harness fix:** `tests/test_remote.py` now exercises the real mutual-
  exclusion guard with `JOBPILOT_NO_CLOUD_GUARD` and `JOBPILOT_NO_GIT_UPDATE`
  unset when run on its own.

## v1.1.17 - Unattended AI fallback, strict local cloud-mode guard & atomic sync restore

### Fixes
- **Unattended AI generation errors fixed:** malformed/unparseable AI
  replies (no JSON object) now fall back cleanly to the local template
  instead of raising `AttributeError: 'NoneType' object has no attribute 'get'`
  and dropping a cloud scan worker. Worker error details include a bounded
  file:line location for diagnosis.
- **Strict local/cloud mutual exclusion for cloud mode:** a local desktop
  running `--headless-scan` / `JOBPILOT_CLOUD=1` is refused unless it is the
  GitHub Actions runner, an exposed live server, or explicitly overridden
  with `JOBPILOT_ALLOW_LOCAL_CLOUD=1` (which still refuses while the cloud
  workflow is active). Local cloud-mode actions can no longer bypass the
  desktop lease or race the scheduled cloud run.
- **Atomic, lock-safe cloud bundle restore:** `unpack` decrypts and extracts
  into a staging folder first, then swaps the live data folder; a locked file
  (e.g. a tunnel log on Windows) fails the pull cleanly with the previous data
  folder intact and clear restore error messages.
- **Duplicate application emails stopped:** a recipient+position checklist
  item and pre-send gate now refuse to email the same position to the same
  recipient twice, even when the vacancy was syndicated across different
  boards/URLs or an old already-approved draft is queued. Different positions
  at the same recipient still send normally. Corrected resends are limited to
  one per recipient+position, so the same role can never be resent by two
  duplicate applications. Duplicate checks and sends are serialized under one
  lock to close concurrent click/queue races.
- **Automatic sync can no longer hang on background git:** background
  git/`gh` helper calls now have finite timeouts and disable interactive
  credential prompts, so a stalled push fails cleanly (visible in sync state)
  instead of blocking the auto-sync thread forever.
- **Notification read toggles no longer cause sync conflicts:** marking
  activity as read is local UI state, so it never marks the database dirty or
  pauses automatic sync. Older false "cloud changed" conflicts created by
  that marker self-heal on the next auto-sync tick and pull the latest cloud
  bundle automatically.
- **Automatic pull no longer gets locked out on Windows:** cloudflared
  runtime logs now live in a sibling `logs/` folder instead of inside the
  synced `data/` folder, so a persistent tunnel cannot block the data-folder
  swap. Legacy tunnels are migrated on startup; old-format tunnels are safely
  stopped before a pull and resumed afterwards. Fetches happen before the DB
  lock, the DB lock covers the swap, and a failed pull now restores files
  without deleting local sync state or tripping over locked logs.

## v1.1.16 - Fresh profile-driven hunting, auto cloud sync & self-update

### Highlights
- **Intelligent fresh hunting:** each run rotates profile-driven title
  searches/pages instead of repeating one fixed list. MyJobMag now also reads
  its public XML feed; BrighterMonday rotates deeper finance/secondary pages;
  postings older than 14 days are dropped unless their deadline is still open.
- **New email-rich Kenyan sources:** Corporate Staffing Services (public
  WordPress tag RSS feed) and Ajiraplex (public Kenya partner JSON feed with
  bounded detail enrichment). Cloudflare `data-cfemail` obfuscation is decoded
  for JobWebKenya detail pages. Board service addresses stay excluded.
- **More conversions from existing handoffs:** detail enrichment never erases
  a stored employer email when the detail page omits it or fails; the manual
  queue conversion uses stored emails with zero network calls and enforces the
  same threshold/recommendation/requirements gate for unattended auto-send.
- **Automatic encrypted local ↔ cloud sync:** while the GitHub cloud schedule
  is ACTIVE the desktop app pulls newer bundles (backup first), publishes
  local edits after debounce, and pauses safely on conflict. Cloud Hub and
  Settings show/control it.
- **Automatic self-update by default:** installer mode is `install` (30-min
  background checks); clean source checkouts fast-forward `origin/main` and
  restart, dirty trees are left untouched.
- **Strict mutual exclusion:** desktop lease published to `jobpilot-state`
  (240s TTL); workflow `guard` skips cloud runs while the local executor is
  active. Local scans/dispatch refuse while a cloud run is scheduled/running.
- **Dashboard Local / International hunt mode + city selector:** Job
  Discovery now has one-click Local and International mode buttons plus a city
  dropdown. Local searches only local boards and keeps/targets your selected
  city or country; International skips local boards, excludes home-country
  jobs, and targets the selected international city. The mode/city is stored
  with the profile, shown in Cloud Hub, and synced with cloud runs.
- **Resilient inbox checks and no console flashes:** transient DNS/network
  inbox failures retry briefly and repeated failures log once per 30 minutes
  instead of erroring every scan; background git/GitHub/updater helpers use
  `CREATE_NO_WINDOW` so no PowerShell/console windows flash on Windows.
- Regression tests added for new parsers/fetchers, rotation/freshness,
  Cloudflare decoding, stored-email preservation, threshold-gated manual
  conversion and auto-sync/self-update/lease behavior.

## v1.1.15 — Cloud Hub GitHub-Actions controls + remote-migration completion

### Highlights
- **Cloud Hub manages the cloud runs in-app:** ⇩ Sync PC ← cloud,
  ⇪ Sync cloud ← PC (seed), ▶ Run cloud scan now, pause/resume the GitHub
  schedule, and publish the scan interval — via an optional encrypted
  repo-scoped GitHub token setting or the signed-in `gh` CLI. Bundle logic
  moved to `jobpilot/clouddata.py` (shared with the CLI/Actions runner) with
  a clone-mode pull so the installed exe can sync without a repo checkout.
- Server-mode hardening, non-root Docker image, tunnel-owned
  deployment gating, remote Gmail OAuth redirect, and the
  `JOBPILOT_ACTIONS_SCHEDULE=false` cutover switch (see Unreleased entries
  below from the v1.1.15 development line).
- New `tests/test_remote.py` + `tests/test_core.py` both pass.

## Unreleased — Cloud Hub controls for the GitHub-Actions executor
- The app's **Cloud Hub** page now manages the scheduled cloud runs directly:
  **⇩ Sync PC ← cloud** (pull latest bundle state; backup-first, agent/tunnel
  stopped during the swap, auto-restore on failure), **⇪ Sync cloud ← PC**
  (seed/push the encrypted bundle), **▶ Run cloud scan now** (dispatch),
  **pause/resume the GitHub schedule**, and **publish a new scan interval**
  (cron edit committed to the workflow on GitHub). Auth uses an optional
  encrypted `github_token` setting (repo-scoped fine-grained token) or the
  signed-in `gh` CLI. Hub status shows schedule state, cron, recent cloud
  runs and bundle timestamp. New `jobpilot/cloudsync.py`; the .bat sync
  tools remain the fallback for installed-exe runs.

## Unreleased — Desktop→remote migration completed (server-mode hardening)
- **Password enforced on public binds:** any non-loopback `JOBPILOT_HOST`
  (Docker/VPS/PaaS behind the Cloudflare Tunnel subdomain) requires the
  account password even if the local "Require password" box is unchecked;
  a Blocker appears when no password exists at all. Session cookies carry
  `Secure` behind HTTPS (Tunnel/proxy), and unlock attempts rate-limit
  (5 failures / 5 min → 429).
- **Desktop-only surfaces refuse cleanly on a server:** in-app Windows
  installer upgrades (use git pull + docker rebuild), in-app Cloudflare
  tunnel creation/resume (the deployment's Tunnel service owns it — no
  more second-tunnel fights or Windows-binary-on-Linux spawns), browser
  Quit, and headed form-assist all explain themselves remotely instead of
  erroring. Linux cloudflared detection is platform-correct with a
  /proc fallback when pgrep is absent.
- **Gmail OAuth works remotely:** behind the Tunnel subdomain the redirect
  URI is `https://<subdomain>/api/gmail/callback` for a Web-application
  OAuth client (loopback Desktop-app flow unchanged locally).
- **Container hardening:** non-root `app` user (entrypoint boot-seeds as
  root, then drops via gosu), port-aware healthcheck (`JOBPILOT_PORT`/`PORT`),
  `.dockerignore` excludes `.env`, tunnel credentials, keys and `**/*.exe`
  (56 MB windows cloudflared) from the image, SIGTERM graceful shutdown,
  `JOBPILOT_DATA_DIR` override, `docker compose stop_grace_period`.
- **Cutover switch:** repo variable `JOBPILOT_ACTIONS_SCHEDULE=false`
  cleanly skips the scheduled GitHub Actions runs when the live server
  takes over (unset = today's behaviour). New `tests/test_remote.py`.

## Unreleased — Entire app online (24/7 live server) + Cloudflare command page
- **Live-server deployment is now first-class:** the Docker image defaults
  to the full interactive app (`JOBPILOT_CLOUD=0`; set `1` for unattended
  email-only auto-send), installs `cryptography` (encrypted credentials at
  rest in the container), and `entrypoint.sh` boot-seeds an empty data
  volume from the encrypted `cloud-data` bundle when `JOBPILOT_DATA_KEY`
  is set. `docker-compose.yml` gains an optional `cloudflared` tunnel
  service (profile `tunnel`) for HTTPS custom domains with no open ports;
  `main.py` no longer tries to open a local browser on a server bind.
  Desktop-only limitations online: form-assist browser and Gmail OAuth
  connect flow (see README migration notes).
- **Cloudflare command page** (`cloud-command/`, live at
  `jobpilot-command.quickserviceslqs.workers.dev`): run/pause/resume and
  reschedule the GitHub Actions cloud runs from any browser using a
  repo-scoped GitHub token stored only locally.

## Unreleased — Scheduled cloud runs move to GitHub Actions (encrypted data)
- **Cloud Hub page completed** (nav → Cloud Hub): schedule, cloud-mode and
  readiness status (SMTP/AI), last scan, specialist agents, and commands
  (scan now, send report now, pause/resume, internet check) backed by
  `GET /api/cloud/hub` + `POST /api/cloud/report-now`.
- **Scheduled runs no longer need this PC on:** the GitHub Actions workflow
  (every 30 min) now restores your real `data/` from an encrypted bundle
  (`data.enc`, Fernet) on the dedicated `cloud-data` branch, runs the cloud
  pipeline, and saves the bundle back (`tools/cloud_data.py`). Seed/resync
  anytime with **`Seed Cloud Data.bat`** (sets the `JOBPILOT_DATA_KEY` secret
  via `gh`, pushes the bundle, dispatches a run). Previously the cloud ran on
  an empty cache-seeded database (354 fetched, 0 converted). A decrypt
  failure aborts the save-back so an empty DB can never overwrite the bundle.
- **Cloud report = cloud-run work only:** agent runs, applications and inbox
  messages are tagged `cloud`/`local` at creation (`mode`/`origin` columns);
  the cloud-mode report counts only cloud-tagged rows, so local history in
  the synced database is never reported as cloud work (the report header now
  says `cloud-run` vs `local` accordingly).
- **Applications only to listed employer emails:** job-board service
  addresses found in listing excerpts are rejected when preparing, in the
  cloud email-only gate, and again at submit time — sending requires the
  employer's own published application address.
- **Cloud fetch stage is email-only:** scheduled cloud runs no longer pull
  jobs that have no listed application email — each listing is searched
  (listing → stored email → posting detail page) and, with no listed email
  anywhere, skipped (counted `cloud_skipped_no_email`) while the scan
  continues with the next one, so cloud scans only
  pull/score/prepare/send jobs they can email.

## v1.1.14 — Cloud run mode: email-only, auto-send, daily report

### Highlights
- **Cloud mode (`JOBPILOT_CLOUD=1`; Dockerfile/compose/Render blueprint and
  `--headless-scan` set it):** the unattended pipeline for when your own
  machine is off. **Email-only** — listings without an employer-published
  application email (listing or detail page; board service addresses don't
  count) are skipped entirely, never queued as manual handoffs.
  Thoroughly scored eligible matches at/above threshold must also pass a
  strict requirements gate — no senior-titled roles, asked-for years within
  your experience (+1 stretch), at least 60% of listed skills covered,
  target-role title match, education met — then they are **auto-approved
  and sent with no human queue**; everything else is counted as skipped
  (no-email / below-threshold / expired / unmet-requirements) in the scan detail.
- **Scheduled daily report:** once a day at *Daily report time*
  (Settings → Automation, server-local; UTC on GitHub runners) the cloud
  run emails an activity report (scans, sent/failed applications with
  recipients and references, employer replies) to *Cloud report email*
  (default your sending address) and saves it under `data\reports\`.
  Headless Actions runs (every 30 min) only report when due.
- Live-feed stats, upsert preservation, skills-coverage scoring and
  structured templates carry over from the v1.1.13 development line.

## v1.1.13 — Tabs reload into the new build after sign-in

### Highlights
- **Unlocking now reloads the page:** after a server restart (e.g. an
  upgrade) the old tab's session is gone; signing back in now reloads into
  the current build instead of re-booting stale in-memory JS — so new
  buttons/banner always appear after sign-in. Entering Job Discovery also
  refreshes the agent banner immediately.
- **Stats show what's live now, not all-time:** dashboard/analytics/job
  counts are based on the latest scan's feed (verified since it started,
  not discarded/expired/past-deadline) — “available now” and “matching now”
  replace the misleading cumulative totals, and the Jobs list itself only
  shows currently-available jobs (manual and applied jobs always shown).
- **Refetches no longer erase enrichment:** a board re-fetch with a short
  excerpt can no longer overwrite a cached full description or a found
  application email on the job row. Skills scoring now blends coverage of
  the job's own skills so a broad profile list doesn't dilute a fully
  covered role. The daily cleaner never deletes a dev `build/` mid-build.

## v1.1.12 — Bulk discard, scope-and-rescan, live agent banner

### Highlights
- **Discard in bulk:** tick pending applications, manual handoffs or jobs and
  discard them together (submitted applications are protected; jobs with
  applications are skipped). In Jobs, **Discard all matching current filter**
  tombstones every shown unapplied job in one action.
- **Scope & rescan from Job Discovery:** the banner's scope selector sets
  Apply-to (Restricted to your places / Local / International / All) and
  rescans fresh under it — e.g. wipe the pool and rescan only Kenya/Nairobi
  listings.
- **The scan banner tells the truth about the agent:** when the agent is on
  it says so with the next auto-scan countdown (the loop publishes
  `next_scan_at`; shown in the banner and agent status), and the button
  reads “Scan now (auto-scan on)” instead of implying nothing is running.
  When paused, it says auto-scan is off.

## v1.1.11 — Discard on manual items + tab auto-refresh after upgrades

### Highlights
- **Discard covers manual applications too:** Applications list rows and the
  detail view now show Discard/Regenerate for Manual-action-required items
  as well as Awaiting/Prepared (handoffs already had Discard). Discarding
  tombstones the job so it is never rediscovered.
- **Open tabs refresh themselves after an upgrade:** the UI periodically
  compares its loaded version with the server's and reloads into the new
  UI automatically — no more hunting for buttons that only exist in the
  new build while staring at the old tab.

## v1.1.10 — Structured application emails

### Highlights
- **Rebuilt email/cover-letter template:** greeting, short applying-for
  paragraph, 1–2 summary sentences, metric-backed “Recent highlights”
  bullets, a skills line and one education line — instead of dumping the
  whole CV into one truncated paragraph (the old template cut facts
  mid-word). AI drafts follow the same structure via the generation prompt.
- **Duplicate listings fixed at the source:** job upserts are now serialized,
  so the same role arriving from two boards in parallel during one scan can
  no longer race into two job rows (and two applications).
- **Regenerate any pending draft:** in the application detail view, re-cut
  the email/cover text in Standard, Shorter or More-detail style before
  approving (recipient, method and status are preserved; submitted/closed
  applications refuse). Discard now also exists on manual handoffs, and
  discarded jobs are tombstoned — hidden from lists, never re-prepared or
  resurrected by Rediscover, until explicitly Restored.

## v1.1.9 — Your email signature, applied at send time

### Highlights
- **Email signature setting (Settings → Email sending):** mail providers only
  add signatures in their own compose window — SMTP-sent applications never
  carried yours. JobPilot now appends your configured signature to every
  application email at send time (draft previews show it too). Generated
  bodies carry no sign-off block of their own, so nothing is duplicated.
- **Discard pending approvals:** Awaiting/Prepared drafts can be discarded
  from the Applications list or detail view (with confirmation) — the draft,
  its handoff and events are removed and replies unlink, while the job stays
  in Jobs to prepare again later.

## v1.1.8 — Upgrade wizard flow

### Highlights
- **Auto-detect → prompt → wizard, in one click:** update notifications now
  land directly on the App updates card (their Review button maps to it and
  the card scrolls into view), opening Settings auto-checks for updates
  (cached for an hour), and the Upgrade button appears as soon as a newer
  release is found — confirm, and the installer runs and relaunches the app.
  Published releases: https://github.com/chelotianempire/jobpilot-ai/releases
- **No generated sign-off in application emails:** email bodies no longer
  append a name/contact sign-off block (your own email signature follows the
  message — duplicating it showed twice). Cover letters keep theirs.
- **Discard works everywhere, permanently:** pending approvals *and* manual
  handoffs now have Discard (list, detail and handoff cards). Discarding
  tombstones the job (`status='discarded'`): it is hidden from job lists
  (find it under Match band → Discarded to Restore), never re-prepared on
  later scans, and survives a Rediscover wipe — discarded means discarded,
  with no duplicate applications resurrecting it. Restoring clears the
  tombstone.

## v1.1.7 — Local-only scans in Restricted mode, experience limit, inbox hygiene

### Highlights
- **Restricted mode skips global boards:** when Apply-to is Restricted,
  Remotive/RemoteOK/Arbeitnow are not fetched at all (the scan detail notes
  the skip) — local searching uses the Kenyan boards + company watchlist
  instead of filling the bucket with abroad listings to then exclude.
- **Experience limit (My Profile → Max experience required):** roles asking
  for more years than your limit are hard-excluded with the reason shown
  (e.g. a “10+ years” role at a 3-year limit). Requirement parsing reads the
  range bottom (“2–4 years” → 2). CV auto-complete suggests a limit from
  your actual years + stretch. Blank = no limit.
- **Inbox only keeps employer replies:** promotions (Cytonn etc.), board
  digests (“+250 More”), bank transaction alerts, security alerts and
  subscription nags are no longer stored or notified — only mail that looks
  like an employer responding (or mentions an applied-for employer/title)
  is kept. Acknowledgement detection now also catches bare
  “APPLICATION ACKNOWLEDGEMENT/CONFIRMATION” subjects.
- **Inbox watermark:** polls only import mail newer than the last successful
  check (first run: last 2 days), so old employer responses and already-
  cleaned noise never reappear as “new”. Message dates are normalised to
  ISO UTC so the inbox sorts by true age.
- **Vault uploads ask first:** dropped/selected files now queue with a
  per-file category dropdown (suggested from the filename, changeable) —
  nothing is added until you press “Add to Vault”, and your chosen category
  is saved with the file instead of everything landing as a CV.
- **Posting-detail enrichment at prepare time:** listing excerpts often omit
  the “send to vacancies@…” instructions at the end of the posting, so
  email-route jobs were falling back to manual handoffs. Preparing a job now
  fetches its detail page once (cached on the job row) to find the
  employer-published email, the deadline and any quoted subject line
  (“quote Finance Officer in the subject” is honoured verbatim). Past-
  deadline postings are marked expired instead of becoming handoffs, and
  scoring hard-excludes jobs whose closing date has passed.

## v1.1.6 — Duplicate-handoff guard + stale IMAP blocker fix

### Highlights
- **No duplicate handoffs:** preparing a manual (form) application never
  creates a second handoff for the same job, even when two scans race.
- **IMAP blocker recency:** the “Inbox check failing” warning now clears
  once a later scan completes its inbox check, instead of warning forever
  about a long-fixed failure.

## v1.1.5 — Restricted location mode + named-tunnel ingress fix

### Highlights
- **Restricted mode (My Profile → Apply to):** keep only jobs whose listing
  location mentions your places — a country (Kenya), a city (Nairobi), or
  both (“Nairobi, Kenya”) from Preferred locations. Non-matching, worldwide-
  remote and unplaced listings are hard-excluded with the reason shown in the
  match evidence. Put just a city for city-only restriction. (Local-only
  remains the country-level mode where worldwide-remote passes.)
- **MyJobMag (Kenya) job source:** live Kenyan listings (latest jobs plus
  accountant / finance-officer title pages and the banking field) are fetched
  every scan alongside Remotive/RemoteOK/Arbeitnow — so Restricted mode (and
  Kenyan matching generally) has real local jobs to work with, not just
  global remote boards. Listing pages only, per robots.txt.
- **More local sources + company career watchlist:** BrighterMonday Kenya
  (accounting/finance category + latest) and JobWebKenya (accounting
  category, one request per scan to respect its crawl-delay) — plus a
  **Company career pages** watchlist (Settings → Automation): paste direct
  company career-search URLs (e.g. found via Google) and job links are
  harvested from those pages every scan. LinkedIn blocks automated access,
  so Kenyan employers are covered via these boards carrying the same posts.
- **CV analysis actually understands the document:** the built-in parser now
  reads real CV section headings (“CAREER PROFILE SUMMARY”, “KEY SKILLS AND
  COMPETENCIES ACQUIRED”), takes the phone from the Tel: line (not the
  P.O. Box code), and keeps full summary/experience text instead of
  truncating at 500–600 chars. The AI Document Agent extracts summary,
  certifications and availability too (previously impossible), with
  generous field caps, a reasoning-proof JSON parser, and structured
  role-list flattening. Matching now also derives years of experience from
  CV date ranges (“Jul 2025–Jul 2026”, “Feb–Jun 2025”), not only explicit
  “X years” statements. The built-in Gemini preset now points at
  `gemini-3.5-flash-lite` and Groq at `openai/gpt-oss-20b` (older model IDs
  were retired by both providers), and AI requests now always send an
  identifying User-Agent (Python's default is bot-flagged by Groq/Cloudflare
  with HTTP 403 before auth is even checked).
- **Named Cloudflare tunnels now actually route:** setup/start writes
  `~/.cloudflared/config.yml` ingress (hostname → local app). Previously
  `tunnel create` + `route dns` without ingress rules made every request to
  the hostname fail with 503. Windows credential paths use forward slashes
  (YAML `\U` escape trap).

## v1.1.4 — Live CV-matched job scan

### Highlights
- **Live scan banner on Job Discovery:** a prominent “Scan for jobs matching
  my CV” button with a loading bar and live counters (fetched · scored · new ·
  applications prepared · queued) that update while the agent works — including
  when you open the page mid-scan — and the list refreshes automatically when
  the scan finishes.
- **Relevant by default:** the Jobs page now defaults to “Matches for my CV
  (55+)” instead of dumping every fetched job (backed by a new `min_score`
  filter on `/api/jobs`). Pick “All jobs” to browse everything fetched.
- **Review-band matches become drafts:** in Hybrid/Auto mode, jobs scoring
  55–69 are now auto-prepared as *Awaiting approval* drafts (form jobs become
  handoffs) so every live scan surfaces CV-relevant applications to review —
  never auto-approved or sent; sending still requires your approval (85+ in
  Hybrid keeps the existing auto-approve + send behaviour). Manual
  (approval-first) mode is unchanged.

## v1.1.3 — Crash logging, clearer server errors, clearable settings fields

### Highlights
- **Crash logging (`data\app-error.log`):** startup/server crashes are now
  appended to `data\app-error.log` with a timestamped traceback. The windowed
  .exe previously died silently — if the UI ever just shows a connection
  error, this log says why.
- **Clearer “server not responding” message:** when the backend is closed or
  restarting, the UI now says so (and that saved data is safe) instead of a
  raw “Failed to fetch” — including when the connection drops mid-response.
- **Settings fields can be cleared again:** emptying the AI base URL, cloud
  URL, update manifest URL / local installer path, Tesseract path or form
  browser path now actually clears the saved value (the backend `/api/settings`
  handler previously discarded the empty strings the UI sent). Secret fields
  (passwords/keys) are still never cleared by an empty submit.
- **AI “Test AI connection” now shows the real provider error:** HTTP failures
  (401 bad key, 404 unknown model, 429 rate limit) surface the provider’s own
  message instead of a bare “HTTP Error 401”, the test ping allows a larger
  token budget for reasoning models, and multi-model pools fall through to the
  next model on failure. Online checks (`/api/online`) verified against the
  live job sources.

## v1.1.2 — Automatic update checks

### Highlights
- **Automatic update modes (Settings → App updates):** checks run shortly after
  startup and then daily. *Notify* (default) announces new versions; *Download*
  also fetches the installer in the background; *Install* silently installs and
  restarts with the usual “Upgrade successful ✓” confirmation (data kept).
  Online detection needs a published release source — point the manifest URL
  at a GitHub latest-release API URL or a small JSON manifest you host; each
  release is just the Inno Setup.exe uploaded there. Silent installs work
  best with a code-signed build (unsigned builds may still hit SmartScreen/AV).

## v1.1.1 — In-app upgrades + OpenRouter reliability fix

### Highlights
- **App upgrade module (Settings → App updates):** one click checks for a newer
  installer (local `release\` folder / next-to-app, or an online manifest/GitHub
  releases URL you configure), downloads it when needed, launches the installer,
  closes the app cleanly, and — after the installer relaunches the upgraded app —
  shows an **“Upgrade successful ✓”** message with old → new versions (activity
  log + notification + toast). Data folder is untouched by upgrades. The first
  upgrade to v1.1.1 is manual (run the new Setup.exe over the old install — it
  upgrades in place and shows the success message); upgrades after that work
  from the button.
- **AI test fix:** OpenRouter/reasoning-model replies with `content: null` no
  longer crash with `AttributeError: 'NoneType' object has no attribute 'strip'`;
  provider error payloads now show their real message, empty replies fall
  through to the next model, and the connection-test token budget was raised.

## v1.1.0 — Assisted forms, OCR, encrypted credentials, Gmail OAuth2

### Highlights
- **Assisted online-form filling (Phase 4, safe mode):** manual handoffs gain an
  “✦ Assist form” button that opens the employer's form in a headed Playwright/
  Chromium browser and fills only empty fields mappable to your confirmed profile
  facts (name, email, phone, location, summary, skills, education, experience,
  availability, languages, cover letter) plus your CV upload. It **never clicks
  submit**, leaves passwords/salary/work-authorisation/assessment questions
  blank, detects CAPTCHA/MFA/login walls and leaves the browser open for you.
  The browser auto-configures with **no downloads**: Playwright's Chromium
  when present, otherwise auto-detected system Chrome/Edge/Chromium
  (Settings → Optional tools shows the detected browser; a path override
  is optional).
- **OCR for scanned documents (no large downloads):** image CVs (PNG/JPG/…)
  and scanned/image-only PDFs are OCR'd locally when Tesseract +
  pytesseract are installed (path configurable in Settings), or online via
  OCR.space when the user adds a free API key in Settings (only then are
  page images sent to OCR.space). Status messages say exactly what is
  missing otherwise. Vault “re-parse” re-runs extraction (incl. OCR) on
  the stored original. `cloudflared` likewise downloads itself one-time
  (~50 MB) on first tunnel use instead of being bundled.
- **Credentials encrypted at rest:** SMTP/IMAP passwords, AI API keys (incl. the
  model pool) and Gmail OAuth secrets are stored Fernet-encrypted
  (`enc:v1:…`) with the key in `data\secret.key`; existing databases migrate
  automatically on connect. The whole `data\` folder must still stay private
  (the key lives beside the DB — this protects the `.db` file on its own).
- **Gmail OAuth2:** optionally connect Gmail with your own Google OAuth client
  (Desktop app type) in Settings → Email; sending and IMAP polling then use
  XOAUTH2 with a stored (encrypted) refresh token instead of an app password.
  App-password SMTP/IMAP continues to work unchanged.
- Code-signing helper `installer\sign-exe.ps1` (signs with your certificate
  when one is configured; the release .exe remains unsigned until then).

### Known limitations (v1.1.0)
- Assisted filling never submits and never bypasses CAPTCHA/MFA — by design.
- OCR needs the external Tesseract binary; without it scanned files are
  stored with a clear “OCR unavailable” status.
- Gmail OAuth needs your own Google Cloud OAuth client (Desktop app) —
  Google does not allow shipping a shared client secret in apps like this.
- Multi-tenancy/billing (original design Phase 6) remains out of scope: this
  is a single-user local app by design (see README).

## v1.0.0 — First production release

### Highlights
- Standalone local app (Python + SQLite, zero install for the .exe build) with a background job-application agent that works while you do other things.
- First-run setup wizard: account + profile picture + hashed password & optional app lock, mandatory profile essentials, CV auto-complete with review, mandatory-to-send email setup, optional IMAP/AI, and a Connect step.
- Live job discovery (Remotive, RemoteOK, Arbeitnow) pipelined into a conversion bucket: fetch → score → convert to applications → auto-approve (Hybrid/Auto) or manual Approve → send, all concurrently, with bucket counters in the agent status panel.
- Cross-site duplicate prevention: same listing on different boards merges to one job/application; duplicates are also blocked at send time.
- Local / International / All scope using the open mledoze/countries dataset (245 countries, cached locally), with a searchable country picker.
- Email-first applications with mandatory SMTP setup (send stays locked until configured), manual handoffs with direct links for online forms, IMAP inbox classification, and follow-up nudges.
- AI model pool: preconfigured free/open providers (OpenRouter free, Groq, Gemini, Mistral, DeepSeek, local Ollama, OpenAI) — paste a key and JobPilot auto-delegates each task to the best available model by ability, falling through to the next model, then built-in local agents. Custom endpoints can be added.
- Notifications with Review buttons (in-app bell, Windows toasts, browser notifications) carrying your profile picture.
- Blockers centre: problems are surfaced with Review targets and AI-proposed fixes that apply only after you approve.
- Cloud run: Docker image + compose, Render blueprint, GitHub Actions scheduled headless agent (`--headless-scan`), and in-app Cloudflare Tunnel provisioning (Quick Tunnel without an account; Named Tunnel with your free Cloudflare account; exactly one tunnel at a time, persists across logout/restart until you press Stop).
- Security hardening for release: CSRF header required on all mutating requests, PBKDF2 password hashing, HttpOnly session cookie, localhost-only binding by default.

### Known limitations
- Online application forms are handed off to you (no CAPTCHA/MFA bypass, by design); browser form automation is a later phase.
- Scanned/image CVs are stored but not OCR'd locally.
- SMTP/AI credentials are stored in the local SQLite DB (single-user device trust model) — protect the machine; a/bits-level encryption at rest is a future enhancement.
- Windows toast registration is best-effort (in-app + browser notifications are the reliable channels).
- The .exe is unsigned — Windows SmartScreen may warn on first run (More info → Run anyway).
