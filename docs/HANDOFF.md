# Handoff
_Updated by the last agent session. Keep under 40 lines._

## Current state
- Branch `staging`. Production frontend (deployed 2026-12-05) = commit `cd264ef` plus the `frontend/` and `firebase.json` changes of `cb91581`, `6d49918`, `34f0d99` and `d87c8bc`, built in a throwaway worktree and deployed by hand with `firebase deploy --only hosting:marketing`. One edit exists only in that build: the old Pricing FAQ "What telemetry connectors are supported?" no longer names CrowdStrike (staging has no such FAQ). The other staging changes since 16 Nov, including the contact-form fix and the 5 Dec work below, are not in production.
- Tests on 6 Dec: frontend `tsc -b` clean, 560 vitest tests pass, `npm run build:production` works. Backend 1890 passed, 1 failed (the known 403-vs-404 test below), 5 skipped.

## What changed last session (2026-12-05, post-quantum)
- NSA's advisory "Immediate Actions to Push Toward Post-Quantum" (2 Dec 2026) was checked against our own stack; no code change was needed. Field encryption is AES-256-GCM. `resilai.org` and `api.resilai.org` negotiate TLS 1.3 with the hybrid group `X25519MLKEM768` (`openssl s_client`, 5 Dec). Outside our control: Google-managed RSA 2048 certificates, Firebase Auth tokens. Left alone: SHA-256 in evidence hashes and report HMAC (CNSA 2.0 asks for SHA-384; changing it breaks stored hashes).
- Website check (`app/services/vuln_intel/web_scanner.py`): records TLS version, cipher and certificate key, marks the key against the advisory's CNSA tables (`cnsa2`, `cnsa1`, `not_approved`), raises a low issue below TLS 1.3. Shown in the detail line of `WebAssetsPanel.tsx`. `key_exchange` stays null until the runtime is Python 3.15 (`ssl` has no `group()` before that).
- `compliance_engine.py`: "NSA CNSA 2.0 (CNSS Policy 15)", recommended, for US organisations with `handles_dod_data` or `government_contractor`. Public copy does not mention it.

## Security fixes (2026-12-06, not deployed)
- Fixed from the 5 Dec audit of `app/`: the hardcoded telemetry webhook secret (now `WEBHOOK_SECRET`, refused when unset); ownership checks on the `{org_id}` routes of continuous scoring, mobile, simulations, decisions, policies and the three legacy technology routes; control verification no longer shares one tenant; webhook delivery validates the URL on every send; an API key only writes telemetry for its own organization; Stripe events need a signature outside local; roles are not read from the email; mock auth is local only. Tests: `tests/test_audit_fixes.py`.
- `npm audit fix` updated `react-router` and `re2js`. Left: 8 advisories in Node-only packages under `firebase` (`@grpc/grpc-js`, `websocket-driver`); npm's only offered fix is a downgrade to `firebase@9.14.0`.
- Still open: no replay window on the HMAC webhooks and `WEBHOOK_SECRET` is one secret for all tenants; do not set `RESILAI_AWS_ACCESS_KEY_ID` until the role-ARN path sends a server-issued ExternalId; `pip-audit` is not installed, so Python dependencies were not audited.

## Still true from earlier sessions
- Regional pages `/us`, `/europe`, `/gulf`, `/australia`: copy, hreflang and sitemap come from one file, `frontend/src/seo/publicRoutes.json`. `frontend/scripts/prerender-seo.mjs` writes a static HTML file per public route after `build` and `build:production`; `firebase.json` has `cleanUrls: true` on the `marketing` target only.
- Marketing and fundraising drafts are in the untracked folders `docs/marketing/` and `docs/investor/`. Never `git add` them; they are not in `.gitignore`, so avoid `git add .`. Nothing has been sent, posted or submitted.
- Unsupported public claims still live: "led by security engineers" in `About.tsx`; "Case Studies" link label and AWS standby claim in `llms.txt`.

## Next steps
0. Deploy the API, then the site. Production still runs the code from before the 6 Dec security fixes and drops every contact inquiry (`api.resilai.org/api/v1/contact` was 404 on 2026-11-29). Confirm `POST /api/v1/contact` returns 201 afterwards.
0. Run Microsoft 365 against a real tenant before any demo or outreach.
1. The GitHub pipeline cannot deploy: step "Governance CLI validation" has failed on every staging push since 2026-11-08.
2. Submit `https://resilai.org/sitemap.xml` in Google Search Console and Bing Webmaster Tools.
3. Sign in to OpenSEO (`/mcp` → OpenSEO), then run `/openseo:seo-audit` and `/openseo:ai-visibility-audit`.
4. `public/sitemap.xml` is generated. Refresh it with `node scripts/prerender-seo.mjs dist-production --public` after editing the JSON, and bump `lastmod` there.

## Open questions / gotchas
- Open since 2026-11-29: `tests/test_backend_contract_verification.py` cross-tenant test expects 403, the API returns 404; the slowapi limiter is commented out in `app/main.py`; `app/api/v1/contact.py` advertises `secure@resilai.com` (the domain is `.org`); CI runs `pytest ... || true`.
- Regional copy only claims what `app/services/governance/compliance_engine.py` lists. If a framework is added or removed there, update `publicRoutes.json`.
- Pages with their own `<SEOHead>` duplicate their title and description in `publicRoutes.json` for the static file. Keep both in step.
- `npm run lint` fails before it starts: installed ESLint is 4.19.1 but the config is the v9 flat format.
- `graphify-out/`, the agent instruction files and the untracked local folders were already uncommitted before these sessions and were left alone.
- Staging and demo builds are not prerendered and have no `cleanUrls`.
