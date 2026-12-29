# JobPilot Cloud Command (Cloudflare Worker + static dashboard)

A remote command hub for JobPilot's scheduled cloud runs, reports, applications
and encrypted cloud data bundle — usable from anywhere, with your PC off.

Live at: **https://jobpilot-command.quickserviceslqs.workers.dev**

## Features

- **Schedule controls** — see ACTIVE/PAUSED, run a scan now, pause/resume the
  GitHub Actions workflow, edit the scan cron (presets or custom 5-field cron)
  by committing `.github/workflows/jobpilot-agent.yml` on `main`.
- **On-demand actions** — GitHub workflow dispatch inputs:
  - `scan` — normal discovery → match → prepare/send → daily report if due
  - `report` — generate + email the cloud activity report immediately
  - `repair` — correct and resend previously delivered applications that fail
    the checklist
  - `both` — scan then force a report
- **Overview** — last cloud run, schedule, cloud bundle freshness/size and
  saved report count.
- **Cloud readiness** — SMTP/AI readiness, report email/time, sources, target
  roles, apply scope, CV attachment, last report date.
- **Cloud work snapshot** — sent totals, last 24h, awaiting approval, prepared
  queue, handoffs, incomplete delivered count, failed sends, scans.
- **Reports** — view, copy and download saved cloud reports (latest 12).
- **Recent cloud applications** — role, company, recipient, status, CV
  attachments, checklist result.
- **Recent cloud activity & workflow runs** — including links to GitHub logs,
  duration and active-run cancellation.
- **Cloud data bundle** — commit, updated time, file count, sizes, SHA-256.

## How decryption/auth works

- `cloud-data` branch contains only encrypted `data.enc` + tiny `meta.json`.
- Each cloud run writes `hub-status.json` inside the encrypted bundle (a
  sanitized snapshot: stats, readiness booleans, reports, recent applications,
  activity; no SMTP/AI credentials).
- The Worker holds the Fernet key as the secret `JOBPILOT_DATA_KEY`; it
  decrypts the bundle server-side and unzips only `hub-status.json`.
- `/api/hub`, `/api/health`, `/api/schedule` and the allow-listed `/api/gh/*`
  proxy are served by the Worker; all other paths are static assets from
  `public/`.
- **The GitHub token is stored server-side** as the `GITHUB_TOKEN` Worker
  secret. Each browser/device enters the hub password (`HUB_PASSWORD`
  secret) **once** (kept in `localStorage`); the Worker resolves it to the
  server token and makes every GitHub call itself (snapshot, runs, dispatch,
  cancel, schedule toggle, cron publish). A previously saved fine-grained
  browser token still works for the snapshot endpoint. Anyone holding the
  hub password + URL has full hub control — keep the password private and
  rotate it with `npx wrangler secret put HUB_PASSWORD`.

## One-time setup

1. GitHub fine-grained token: https://github.com/settings/tokens?type=beta →
   *Generate new token* → Repository access: **Only select repositories** →
   `jobpilot-ai` → Permissions: **Actions = Read/write**,
   **Contents = Read/write**.
2. Worker secrets (uses the same key as GitHub's `JOBPILOT_DATA_KEY`):
   `cd cloud-command && npx wrangler secret put JOBPILOT_DATA_KEY`
   (paste the contents of `%LOCALAPPDATA%\JobPilotAI\data\cloud-data.key`).
   Also set `GITHUB_TOKEN` — the server-side GitHub token used for the
   snapshot, schedule toggle and the `/api/gh/*` proxy (a classic token /
   `gh` OAuth token with `repo` + `workflow` scopes works; fine-grained
   browser tokens are rejected (403) by GitHub's workflow enable/disable
   endpoint, which is why this lives server-side):
   `gh auth token | npx wrangler secret put GITHUB_TOKEN`
   Then choose a hub password and set it too:
   `npx wrangler secret put HUB_PASSWORD` — enter it once per
   browser/device on the hub page; the GitHub token itself never enters
   the browser.
3. Deploy: `cd cloud-command && npx wrangler deploy`
   (`wrangler.jsonc`: Worker `src/index.js` + assets `public/`).
4. Open the URL, paste the token, Save & connect.

## What this page does not edit

Profile facts, SMTP/IMAP credentials, sources and the daily-report time live in
the encrypted cloud data bundle. Change those in the JobPilot desktop app; while
the GitHub cloud schedule is active the desktop app auto-syncs them (encrypted)
both ways and pauses safely on conflict. **Seed Cloud Data.bat** remains the
manual fallback.
