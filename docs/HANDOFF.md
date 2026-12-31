# Handoff
_Updated by the last agent session. Keep under 40 lines._

## Current state
- Branch `staging`; `main` is brought up to it through a pull request at the end of each session (a direct push to `main` is not permitted). PR #16 merged 2026-12-22 (`b580789`). PRs #17 and #21 to #23 are on `staging` and in production since 2026-12-27.
- Production API: `airs-api-00119-won` since 2026-12-22, promoted by CI (run 51106616935, approved by the owner) from staging's image (`commit=ec33da8`); health 200, no errors. Rollback target `airs-api-00117-vom`. Staging: `airs-api-staging-00097-5n9` (`378f2ac`, 2026-12-24; health 200, no ERROR logs). Both 1 GiB, at most 1 instance.
- Production site (`resilai.org`, target `marketing`) = commit `4369cd5`; site source is unchanged up to `ec33da8`. The CI site deploy was skipped because the API check before it failed (see the DNS problem below). Hosting channel `prev-live-dec10` expired on 2026-12-19.
- DNS problem solved 2026-12-27: `api.resilai.org` has its four A records.
- Tests on 24 Dec at PR #17's head: backend 1941 passed, 5 skipped (local Python 3.14; CI uses 3.11); frontend `tsc -b` clean, vitest 575 passed, `build:staging` and `build:production` ok. CI runs these suites only on PRs into `main` and `release/*`, not into `staging`.

## Backend for the native Android app, `fix/narrative-get-routes` (2026-12-27)
- For the app: `docs/dev/android-api-contract.md`. New routes: `/api/v1/request-checks`, `/api/v1/questionnaires/frameworks`, `/api/v1/alerts`, `/api/v1/ai-act/{org}/discovered`. Migration `a6c3e9f1b5d2` (after `f4b2c8d1e7a3`).
- AI scams answers and audit dates now survive a restart (`MIRROR_SPECS`). The executive summary and roadmap routes no longer answer 500.
- Alerts send nothing yet: `POST /api/v1/alerts/run` answers 404 until `ALERTS_JOB_AUDIENCE` and `ALERTS_JOB_SERVICE_ACCOUNT` are set and an hourly Cloud Scheduler job with a Google identity token calls it. The Cloud Run account also needs the right to send Firebase messages (not checked).
- AI app discovery needs the optional Microsoft permission `Directory.Read.All`. Customers are not asked for it yet; without it the route answers `permission_missing`.
- Lost at a restart, not fixed here: API keys and webhooks.

## PR #17 (details in `docs/agent_memory/ACTIVE_CONTEXT.md`, 2026-12-23)
- Tenant leaks closed, audit calendar days, one canvas network map, AI Scam Readiness (`ai_attack_answers`, migration `f4b2c8d1e7a3`), Logic Firewall on Gemini input.
- `three`, `3d-force-graph` and `react-force-graph-2d` are still in `package.json`. Staging has no `DATABASE_URL`: SQLite, tables from `create_all`, Alembic step skipped.

## Air-gapped install, branch `feat/airgap-local-llm` (2026-12-25; PR #18 into `staging`, open; cut from `staging` `5f89243`)
- `LLM_PROVIDER=openai_compatible` + `LLM_BASE_URL` sends narratives to a local server (`app/services/local_llm.py`, no Gemini SDK needed, no retries); `OFFLINE_MODE=true` keeps SQLite only (Firestore never initialised); `docker-compose.airgap.yml` puts api and llm on an internal network; `npm run build:airgap`; `docs/AIRGAP.md`. Backend 1932 passed, 5 skipped; frontend vitest 575 passed. Run as containers on 2026-12-25: org, assessment and score, local narrative, UI without sign-in, no egress from `api`/`llm` (details in `docs/AIRGAP.md`). Compose needs `ENCRYPTION_SECRET`. Gemini mode is unchanged by default.

## Keyless GitHub deploys (2026-12-19/20)
- `scripts/setup_github_deploy_identity.sh`: WIF pool `github`, SA `github-deployer`, no key. `production` env needs owner approval, `main` only; `staging` allows `staging` and `dev`. `ci-deploy`: push to `staging`/`dev` deploys staging API and site; push to `main` waits for approval, promotes staging's image, then deploys `hosting:marketing` (never `hosting:demo`).

## Still true from earlier sessions
- `resilai-guard/` (Apache-2.0, rest AGPL-3.0): stdio MCP policy proxy, 14 tests, not published, never run from a desktop client or on Windows. Do not publish an injection-detection benchmark on its four-phrase response scan. "MCP" in `app/` is the Splunk client; no Garak, PyRIT or Promptfoo code. Logic Firewall: regex only, no model.
- Leads persist in `<env>_mirror_pilot_requests` (Firestore). No route or notification reads them. Deploy scripts default to one Cloud Run instance. API deploys: `bash scripts/deploy_cloud_run.sh --target staging` with `MEMORY=1Gi` from a clean worktree (the script has no exec bit). Production: promote staging's digest with `gcloud run deploy airs-api --image <digest> --no-traffic --tag candidate --max-instances 1`, check, then `update-traffic --to-latest`.
- Marketing and fundraising drafts in untracked `docs/marketing/` and `docs/investor/`: never `git add` them, avoid `git add .`. Nothing has been sent.

## Next steps (owner decisions first)
1. Owner: create the hourly alerts job? Ask customers for `Directory.Read.All`? Is the first connected system free (connecting answers 402 on the free plan)?
2. Delete `orchestrator` and `researcher`? Restrict the Firebase browser API key to Firebase APIs? Add a GCP budget alert (Billing console; the Budget API is off)?
3. `demo.resilai.org` shows a blank page ("LOCKED AT NIST CSF 2.0 MILESTONE"): redeploy the `demo` target or stop linking it.
4. GitHub description, website link and topics are empty. A way to see new leads. Microsoft 365 against a real tenant. Unfixed Stitch items (error screens with stack traces, hard-coded Recovery chart, silent failed saves) and six AI-feature proposals: side-session notes and the session report.
6. Air-gap: review and merge PR #18 into `staging` (merge auto-deploys staging); self-host the Google Fonts for fully offline icons. Launch video and copy: untracked `brag-output-2026-12-25-194213/`.

## Open questions / gotchas
- The sandbox demo orgs serve AWS Security Hub findings that include the test AWS account number (also served by the production API for those org ids). Not secret, but internal.
- `scripts/deploy_cloud_run.ps1` deploys with `512Mi`; `boto3` needs more. Port 8000 on this machine is used by another project; the local AIRS backend needs `API_BASE_URL` set when run on another port.
- This Kali machine (Chrome Remote Desktop, display `:20`): `gh` hangs unless run with `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus`; the default bus has no keyring, and keyring unlock prompts open on `:0`.
- Open since 2026-11-29: slowapi limiter commented out in `app/main.py`; `npm run lint` fails (ESLint 4.19.1 vs a v9 flat config).
