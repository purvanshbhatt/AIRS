# Handoff
_Updated by the last agent session. Keep under 40 lines._

## Current state
- Branch `staging`; `main` is brought up to it through a pull request at the end of each session (a direct push to `main` is not permitted). Release `v3.0.1` was published on 2026-12-11 when PR #14 merged.
- Production API: `airs-api` revision `airs-api-00117-vom` since 2026-12-12, the image built from `4369cd5` (staging's digest, promoted with no traffic first). Rollback target `airs-api-00115-tew`. Staging: `airs-api-staging-00093-k2c`, same image. Both 1 GiB, at most 1 instance.
- Production site (`resilai.org`, target `marketing`) = commit `4369cd5`. The 10 Dec version is in hosting channel `prev-live-dec10` until 2026-12-19; restore with `firebase hosting:clone resilai-marketing:prev-live-dec10 resilai-marketing:live`.
- Tests on 12 Dec: backend 1908 passed, 0 failed, 5 skipped. CI now fails on a failing backend test (`|| true` removed from the pytest steps). Frontend: `tsc -b` clean, vitest 441 passed in 27 files with 7 logged errors (tests rendering outside a provider; not caused by this change).

## What changed last session (2026-12-12)
- Untrue public claims removed: the schedule-config API listed offices that do not exist and a `.com` address; About said "led by security engineers"; Pricing showed 38 of 50 founding seats when the API was unreachable; `llms.txt` claimed case studies and a running AWS standby; README named "ResilAI Inc.".
- Deploy scripts default to one Cloud Run instance (`durable_mirror.py` expects one; it also caps cost). Unused public services `orchestrator` and `researcher` (created 2026-03-05, no traffic in 30 days) capped at 1 instance; not deleted.
- GCP cost, 30 days to 11 Dec: Cloud Run 4,031 s (production) and 7,945 s (staging) of billable instance time, inside the free tier. No SQL, VMs or load balancers. Artifact Registry 10.2 GiB with no cleanup policy (about $1 a month; `DEVOPS_STATE.md` was wrong about that).
- Demo video: `brag-output-2026-12-12-174328/brag.mp4` (40 s, real app screens from the local sandbox org, account numbers swapped for a fictional one). Untracked, like the earlier `brag-output*` folders.

## Still true from earlier sessions
- `resilai-guard/` (Apache-2.0, rest AGPL-3.0): stdio MCP policy proxy, 14 tests, not published, never run from a desktop client or on Windows. Do not publish an injection-detection benchmark on its four-phrase response scan.
- Checked against the code on 9 Dec: the Logic Firewall is nine fixed patterns used only by its demo route; "MCP" in `app/` is the Splunk client; no Garak, PyRIT or Promptfoo code.
- Leads persist in `<env>_mirror_pilot_requests` (Firestore). No route or notification reads them.
- API deploys: `bash scripts/deploy_cloud_run.sh --target staging` with `MEMORY=1Gi` from a clean worktree (the script has no exec bit). Production: promote staging's digest with `gcloud run deploy airs-api --image <digest> --no-traffic --tag candidate --max-instances 1`, check, then `update-traffic --to-latest`.
- Marketing and fundraising drafts in untracked `docs/marketing/` and `docs/investor/`: never `git add` them, avoid `git add .`. Nothing has been sent.

## Next steps (owner decisions first)
1. GitHub deploys: Workload Identity Federation (a deployer service account, no stored key), staging on push, production on approval. Needs the owner's yes: it creates an identity.
2. Delete `orchestrator` and `researcher`? Restrict the Firebase browser API key to Firebase APIs? Add a GCP budget alert (Billing console; the Budget API is off)?
3. `demo.resilai.org` shows a blank page ("LOCKED AT NIST CSF 2.0 MILESTONE"): redeploy the `demo` target or stop linking it.
4. GitHub description, website link and topics are empty. A way to see new leads. Microsoft 365 against a real tenant.

## Open questions / gotchas
- The sandbox demo orgs serve AWS Security Hub findings that include the test AWS account number (also served by the production API for those org ids). Not secret, but internal.
- `scripts/deploy_cloud_run.ps1` deploys with `512Mi`; `boto3` needs more. Port 8000 on this machine is used by another project; the local AIRS backend needs `API_BASE_URL` set when run on another port.
- Open since 2026-11-29: slowapi limiter commented out in `app/main.py`; `npm run lint` fails (ESLint 4.19.1 vs a v9 flat config).
