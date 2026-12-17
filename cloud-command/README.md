# JobPilot Cloud Command (Cloudflare Pages)

An online command page for the scheduled cloud runs — no PC needed:

- **Run scan now** — dispatches one GitHub Actions cloud scan
- **Pause / Resume schedule** — disables/enables the workflow on GitHub
- **Edit scan schedule** — publishes a new cron interval by committing
  `.github/workflows/jobpilot-agent.yml` on `main`
- **Recent runs** — status + links to logs

The page itself is static (Cloudflare Pages). It calls the GitHub API
directly from your browser with a token **you** create and paste in once;
the token is stored only in that browser's `localStorage` and sent only to
`api.github.com`. Nothing to host or secure server-side.

## One-time setup

1. **GitHub token:** https://github.com/settings/tokens?type=beta →
   *Generate new token* → Repository access: **Only select repositories** →
   `jobpilot-ai` → Permissions: **Actions = Read/write**,
   **Contents = Read/write**. Copy it.
2. **Deploy — live at https://jobpilot-command.quickserviceslqs.workers.dev**
   (Cloudflare Pages project `jobpilot-command`, deployed via Wrangler).
   Redeploy after edits: `cd cloud-command && npx wrangler deploy`
   (config in `wrangler.jsonc`) — or `npx wrangler pages deploy . --project-name jobpilot-command`.
   Dashboard alternative: Workers & Pages → Create → Upload assets → this folder.
3. Open the `*.pages.dev` URL, paste the token, Save & connect.

## What this page does not edit

Profile facts, SMTP/IMAP credentials, sources and the daily-report time
live in the encrypted cloud data bundle. Change those in the JobPilot app
(loc desktop app), then double-click **Seed Cloud Data.bat** to publish
them to the cloud.
