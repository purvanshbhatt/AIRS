# Handoff
_Updated by the last agent session. Keep under 40 lines._

## Current state
- Branch `staging`; `main` is brought up to it through a pull request at the end of each session (a direct push to `main` is not permitted). PR #16 merged 2026-12-22 (`b580789`). PR #17 merged into `staging` 2026-12-24 (`378f2ac`); not on `main` yet.
- Production API: `airs-api-00119-won` since 2026-12-22, promoted by CI (run 51106616935, approved by the owner) from staging's image (`commit=ec33da8`); health 200, no errors. Rollback target `airs-api-00117-vom`. Staging: `airs-api-staging-00097-5n9` (`378f2ac`, 2026-12-24; health 200, no ERROR logs). Both 1 GiB, at most 1 instance.
- Production site (`resilai.org`, target `marketing`) = commit `4369cd5`; site source is unchanged up to `ec33da8`. The CI site deploy was skipped because the API check before it failed (see the DNS problem below). Hosting channel `prev-live-dec10` expired on 2026-12-19.
- **DNS problem (open):** `api.resilai.org` has only AAAA records at Squarespace (`nse1.squarespacedns.com`); the four A records Cloud Run's domain mapping asks for (216.239.32.21, .34.21, .36.21, .38.21) are missing. IPv4-only clients cannot reach the API, including GitHub runners and visitors on IPv4-only networks; the live site calls `https://api.resilai.org`.
- Tests on 24 Dec at PR #17's head: backend 1941 passed, 5 skipped (local Python 3.14; CI uses 3.11); frontend `tsc -b` clean, vitest 575 passed, `build:staging` and `build:production` ok. CI runs these suites only on PRs into `main` and `release/*`, not into `staging`.

## PR #17, `fix/stitch-calendar-netmap-ai-threats` (merged into `staging` 2026-12-24, deployed to staging only)
- Stitch loop findings fixed: cross-tenant reads in Sentinel `/status` `/evidence` `/reports` and Wazuh legacy routes; `/ws/telemetry` needs a first-message token and the caller's own org (closes 1008). Full findings: side-session notes `stitch-loops-2026-12-23.md`.
- Audit calendar: days counted as calendar days (was floored timedeltas, so "Today" for tomorrow), dates parsed as local days, forecast errors shown.
- Network map rebuilt: one canvas-2D 3D view (drag to turn, focused-wheel zoom, keys, click/hover details), list view fallback with no canvas, on error, on phones and over 1,500 nodes. `Graph2D/3D/3DLite` deleted; `three`, `3d-force-graph`, `react-force-graph-2d` still in package.json (npm remote fetch blocked here).
- New "AI Scam Readiness" page (`/ai-scam-readiness`, API `/api/ai-attack-readiness/{org_id}`): 9 fixed controls (call-back rule, code word, phishing-resistant MFA, assistant oversharing, agent approvals, AI add-ons, AI CLI flags, PHI BAA, training), each citing a real incident. Outside the 0-100 score. New table `ai_attack_answers`, migration `f4b2c8d1e7a3` (after `d7e4b1f2a9c3`). Staging has no `DATABASE_URL` (SQLite, tables from `create_all` at startup; the Alembic step is skipped). On staging the route answers 401 without a token and the page is in the bundle.
- Logic Firewall `screen_prompt_input` now guards Gemini input in `llm_narrative`, `forensic_trail`, `agent_audits`, `smart_annotations`: instruction-takeover text means the deterministic fallback.

## Air-gapped install, branch `feat/airgap-local-llm` (2026-12-25; PR #18 into `staging`, open; cut from `staging` `5f89243`)
- `LLM_PROVIDER=openai_compatible` + `LLM_BASE_URL` sends narratives to a local server (`app/services/local_llm.py`, no Gemini SDK needed, no retries); `OFFLINE_MODE=true` keeps SQLite only (Firestore never initialised); `docker-compose.airgap.yml` puts api and llm on an internal network; `npm run build:airgap`; `docs/AIRGAP.md`. Backend 1932 passed, 5 skipped; frontend vitest 575 passed. Run as containers on 2026-12-25: org, assessment and score, local narrative, UI without sign-in, no egress from `api`/`llm` (details in `docs/AIRGAP.md`). Compose needs `ENCRYPTION_SECRET`. Gemini mode is unchanged by default.

## Keyless GitHub deploys (2026-12-19/20)
- `scripts/setup_github_deploy_identity.sh`: WIF pool `github`, SA `github-deployer`, no key. `production` env needs owner approval, `main` only; `staging` allows `staging` and `dev`. `ci-deploy`: push to `staging`/`dev` deploys staging API and site; push to `main` waits for approval, promotes staging's image, then deploys `hosting:marketing` (never `hosting:demo`).

## Still true from earlier sessions
- `resilai-guard/` (Apache-2.0, rest AGPL-3.0): stdio MCP policy proxy, 14 tests, not published, never run from a desktop client or on Windows. Do not publish an injection-detection benchmark on its four-phrase response scan. "MCP" in `app/` is the Splunk client; no Garak, PyRIT or Promptfoo code. Logic Firewall: regex only, no model.
- Leads persist in `<env>_mirror_pilot_requests` (Firestore). No route or notification reads them. Deploy scripts default to one Cloud Run instance. API deploys: `bash scripts/deploy_cloud_run.sh --target staging` with `MEMORY=1Gi` from a clean worktree (the script has no exec bit). Production: promote staging's digest with `gcloud run deploy airs-api --image <digest> --no-traffic --tag candidate --max-instances 1`, check, then `update-traffic --to-latest`.
- Marketing and fundraising drafts in untracked `docs/marketing/` and `docs/investor/`: never `git add` them, avoid `git add .`. Nothing has been sent.

## Next steps (owner decisions first)
1. Owner: add the four A records for host `api` in Squarespace DNS (still missing on 2026-12-24 after two tries). Then open a `staging` to `main` PR and approve its production deploy. Do not re-run run 51106616935: staging now runs `378f2ac`, whose backend differs from that run's `main`, so its promotion check fails. Production keeps the cross-tenant Sentinel/Wazuh/telemetry leaks until PR #17 reaches it.
2. Delete `orchestrator` and `researcher`? Restrict the Firebase browser API key to Firebase APIs? Add a GCP budget alert (Billing console; the Budget API is off)?
3. `demo.resilai.org` shows a blank page ("LOCKED AT NIST CSF 2.0 MILESTONE"): redeploy the `demo` target or stop linking it.
4. GitHub description, website link and topics are empty. A way to see new leads. Microsoft 365 against a real tenant. Unfixed Stitch items (error screens with stack traces, hard-coded Recovery chart, silent failed saves) and six AI-feature proposals: side-session notes and the session report.
6. Air-gap: review and merge PR #18 into `staging` (merge auto-deploys staging); self-host the Google Fonts for fully offline icons. Launch video and copy: untracked `brag-output-2026-12-25-194213/`.

## Open questions / gotchas
- The sandbox demo orgs serve AWS Security Hub findings that include the test AWS account number (also served by the production API for those org ids). Not secret, but internal.
- `scripts/deploy_cloud_run.ps1` deploys with `512Mi`; `boto3` needs more. Port 8000 on this machine is used by another project; the local AIRS backend needs `API_BASE_URL` set when run on another port.
- This Kali machine (Chrome Remote Desktop, display `:20`): `gh` hangs unless run with `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus`; the default bus has no keyring, and keyring unlock prompts open on `:0`.
- Open since 2026-11-29: slowapi limiter commented out in `app/main.py`; `npm run lint` fails (ESLint 4.19.1 vs a v9 flat config).
