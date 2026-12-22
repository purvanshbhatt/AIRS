# Handoff
_Updated by the last agent session. Keep under 40 lines._

## Current state
- Branch `staging`; `main` is brought up to it through a pull request at the end of each session (a direct push to `main` is not permitted). PR #16 merged 2026-12-22 (`b580789`).
- Production API: `airs-api-00119-won` since 2026-12-22, promoted by CI (run 51106616935, approved by the owner) from staging's image (`commit=ec33da8`); health 200, no errors. Rollback target `airs-api-00117-vom`. Staging: `airs-api-staging-00095-qdf` (`ec33da8`). Both 1 GiB, at most 1 instance.
- Production site (`resilai.org`, target `marketing`) = commit `4369cd5`; site source is unchanged up to `ec33da8`. The CI site deploy was skipped because the API check before it failed (see the DNS problem below). Hosting channel `prev-live-dec10` expired on 2026-12-19.
- **DNS problem (open):** `api.resilai.org` has only AAAA records at Squarespace (`nse1.squarespacedns.com`); the four A records Cloud Run's domain mapping asks for (216.239.32.21, .34.21, .36.21, .38.21) are missing. IPv4-only clients cannot reach the API, including GitHub runners and visitors on IPv4-only networks; the live site calls `https://api.resilai.org`.
- Tests on 12 Dec: backend 1908 passed, 0 failed, 5 skipped. CI now fails on a failing backend test (`|| true` removed from the pytest steps). Frontend: `tsc -b` clean, vitest 441 passed in 27 files with 7 logged errors (tests rendering outside a provider; not caused by this change).

## What changed last session (2026-12-19/20): keyless GitHub deploys
- GCP (`scripts/setup_github_deploy_identity.sh`, safe to re-run): pool `github`, provider `github-oidc` (only repo id 1138449658, only jobs in environment `staging` or `production`), SA `github-deployer` with `run.sourceDeveloper`, `firebasehosting.admin`, and `serviceAccountUser` on the compute SA. No key exists.
- GitHub: variables `GCP_PROJECT_ID`, `GCP_DEPLOY_SA`, `GCP_WIF_PROVIDER`. Environment `production` needs the owner's approval and allows `main` only; `staging` allows `staging` and `dev`.
- `ci-deploy`: a push to `staging`/`dev` deploys the staging API (1 GiB, revision label `commit=<sha>`) and site. A push to `main` waits for approval, then promotes staging's image (refused if that `commit` differs from `main` in `app gcp Dockerfile requirements.txt`), no traffic first, then deploys `hosting:marketing`. CI never deploys `hosting:demo`.

## Earlier (2026-12-12)
- Untrue public claims removed (fake offices, `.com` address, "led by security engineers", 38/50 seats fallback, `llms.txt` case studies, "ResilAI Inc."). Deploy scripts default to one Cloud Run instance (`durable_mirror.py` expects one).
- GCP cost, 30 days to 11 Dec: Cloud Run inside the free tier; no SQL, VMs or load balancers; Artifact Registry 10.2 GiB, no cleanup policy (about $1 a month).
- Demo video `brag-output-2026-12-12-174328/brag.mp4` (untracked, like the other `brag-output*` folders).

## Still true from earlier sessions
- `resilai-guard/` (Apache-2.0, rest AGPL-3.0): stdio MCP policy proxy, 14 tests, not published, never run from a desktop client or on Windows. Do not publish an injection-detection benchmark on its four-phrase response scan.
- Checked against the code on 9 Dec: the Logic Firewall is nine fixed patterns used only by its demo route; "MCP" in `app/` is the Splunk client; no Garak, PyRIT or Promptfoo code.
- Leads persist in `<env>_mirror_pilot_requests` (Firestore). No route or notification reads them.
- API deploys: `bash scripts/deploy_cloud_run.sh --target staging` with `MEMORY=1Gi` from a clean worktree (the script has no exec bit). Production: promote staging's digest with `gcloud run deploy airs-api --image <digest> --no-traffic --tag candidate --max-instances 1`, check, then `update-traffic --to-latest`.
- Marketing and fundraising drafts in untracked `docs/marketing/` and `docs/investor/`: never `git add` them, avoid `git add .`. Nothing has been sent.

## Next steps (owner decisions first)
1. Owner: add the four A records for host `api` in Squarespace DNS. Then re-run the failed `deploy-production` job of run 51106616935 (it re-promotes the same image and deploys the site).
2. Delete `orchestrator` and `researcher`? Restrict the Firebase browser API key to Firebase APIs? Add a GCP budget alert (Billing console; the Budget API is off)?
3. `demo.resilai.org` shows a blank page ("LOCKED AT NIST CSF 2.0 MILESTONE"): redeploy the `demo` target or stop linking it.
4. GitHub description, website link and topics are empty. A way to see new leads. Microsoft 365 against a real tenant.

## Open questions / gotchas
- The sandbox demo orgs serve AWS Security Hub findings that include the test AWS account number (also served by the production API for those org ids). Not secret, but internal.
- `scripts/deploy_cloud_run.ps1` deploys with `512Mi`; `boto3` needs more. Port 8000 on this machine is used by another project; the local AIRS backend needs `API_BASE_URL` set when run on another port.
- This Kali machine (Chrome Remote Desktop, display `:20`): `gh` hangs unless run with `DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus`; the default bus has no keyring, and keyring unlock prompts open on `:0`.
- Open since 2026-11-29: slowapi limiter commented out in `app/main.py`; `npm run lint` fails (ESLint 4.19.1 vs a v9 flat config).
