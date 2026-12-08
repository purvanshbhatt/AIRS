# Handoff
_Updated by the last agent session. Keep under 40 lines._

## Current state
- Branch `staging`. API deployed 2026-12-08 from commit `d4665f0` with `MEMORY=1Gi`: production `airs-api` revision `airs-api-00103-cg7`, staging `airs-api-staging` revision `airs-api-staging-00089-jbn`. The previous production revision is `airs-api-00102-hlp` (code of 6 Nov); it stays a rollback target only while the registry keeps its image.
- Production frontend (deployed 2026-12-05) = commit `cd264ef` plus the `frontend/` and `firebase.json` changes of `cb91581`, `6d49918`, `34f0d99` and `d87c8bc`, built in a throwaway worktree and deployed by hand with `firebase deploy --only hosting:marketing`. One edit exists only in that build: the old Pricing FAQ "What telemetry connectors are supported?" no longer names CrowdStrike (staging has no such FAQ). Later frontend work (contact-form error message, CNSA detail line, `react-router` update) is not in the production site.
- Tests on 6 Dec: frontend `tsc -b` clean, 560 vitest tests pass, `npm run build:production` works. Backend 1890 passed, 1 failed (the known 403-vs-404 test below), 5 skipped.

## What changed last session (2026-12-08, API deploy)
- Deployed with `scripts/deploy_cloud_run.sh` from a clean worktree (so untracked local files are not uploaded), staging first, then production with `--prod`. The script replaces every plain environment variable with the env file; file and live service had the same names on both services.
- `Dockerfile`: `pip wheel` no longer uses `--no-deps`. Each requirement used to resolve alone, and `httpx 0.29.0` broke the build against `firebase-admin 7.8.0` (pins `httpx==0.28.1`). Requirements are still unpinned, so every build takes the newest releases.
- Checked on both hosts after the deploy: `/health` 200; a wrongly signed `POST /api/external/telemetry/webhook` answers 503 (401 before, while the literal secret was still active); `POST /api/v1/contact` with `{}` answers 422 (404 before); seven guarded `{org_id}` routes answer 401 without a token; no errors or out-of-memory kills in the logs. Not checked: anything behind a login.
- Production now loads 44 organizations at startup; the old revision loaded 82. Expected: staging and production share the Firestore `organizations` collection under different keys, and documents this environment cannot decrypt are skipped instead of shown as "Encrypted Organization (Key Missing)". The decryption errors for those documents were logged before the deploy too.

## Still true from earlier sessions
- 5 Dec: the website check records TLS version, cipher and certificate key against NSA's CNSA tables (`web_scanner.py`, `WebAssetsPanel.tsx`); `compliance_engine.py` lists "NSA CNSA 2.0 (CNSS Policy 15)" as recommended. Our own stack needed no change (AES-256-GCM, TLS 1.3 with `X25519MLKEM768`). `key_exchange` stays null until Python 3.15.
- 6 Dec security fixes (`tests/test_audit_fixes.py`) are now live. Still open: no replay window on the HMAC webhooks and `WEBHOOK_SECRET` is one secret for all tenants (unset on both services, so that route answers 503); do not set `RESILAI_AWS_ACCESS_KEY_ID` until the role-ARN path sends a server-issued ExternalId; `pip-audit` not run; 8 npm advisories in Node-only packages under `firebase`.
- Regional pages `/us`, `/europe`, `/gulf`, `/australia`: copy, hreflang and sitemap come from one file, `frontend/src/seo/publicRoutes.json`. `frontend/scripts/prerender-seo.mjs` writes a static HTML file per public route after `build` and `build:production`; `firebase.json` has `cleanUrls: true` on the `marketing` target only.
- Marketing and fundraising drafts are in the untracked folders `docs/marketing/` and `docs/investor/`. Never `git add` them; they are not in `.gitignore`, so avoid `git add .`. Nothing has been sent, posted or submitted.
- Unsupported public claims still live: "led by security engineers" in `About.tsx`; "Case Studies" link label and AWS standby claim in `llms.txt`.

## Next steps
0. Contact, pilot-request and enterprise-lead submissions are still lost. The routes answer 201 but only write `pilot_requests` in the per-instance SQLite cache: the table is not in the durable mirror (`app/db/durable_mirror.py`) and no route reads it. Production cold-started about ten times a day before the deploy. Mirror the table and give the owner a way to read leads.
0. Deploy the site, so the contact form shows an error when the API refuses a message.
0. Run Microsoft 365 against a real tenant before any demo or outreach.
1. The GitHub pipeline cannot deploy: step "Governance CLI validation" has failed on every staging push since 2026-11-08.
2. Submit `https://resilai.org/sitemap.xml` in Google Search Console and Bing Webmaster Tools.
3. Sign in to OpenSEO (`/mcp` → OpenSEO), then run `/openseo:seo-audit` and `/openseo:ai-visibility-audit`.
4. `public/sitemap.xml` is generated. Refresh it with `node scripts/prerender-seo.mjs dist-production --public` after editing the JSON, and bump `lastmod` there.

## Open questions / gotchas
- Open since 2026-11-29: `tests/test_backend_contract_verification.py` cross-tenant test expects 403, the API returns 404; the slowapi limiter is commented out in `app/main.py`; `app/api/v1/contact.py` advertises `secure@resilai.com` (the domain is `.org`); CI runs `pytest ... || true`.
- Production `airs-api` allows 2 instances, staging 1. The SQL cache is per instance and `durable_mirror.py` asks for a single instance.
- Regional copy only claims what `app/services/governance/compliance_engine.py` lists. If a framework is added or removed there, update `publicRoutes.json`.
- Pages with their own `<SEOHead>` duplicate their title and description in `publicRoutes.json` for the static file. Keep both in step.
- `npm run lint` fails before it starts: installed ESLint is 4.19.1 but the config is the v9 flat format.
- `graphify-out/`, the agent instruction files and the untracked local folders were already uncommitted before these sessions and were left alone. Staging and demo site builds are not prerendered and have no `cleanUrls`.
