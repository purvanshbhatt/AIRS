# Air-gapped install

ResilAI can run on one host with no internet connection. Scoring, findings, reports and the Logic Firewall are deterministic code and need no model. Executive narratives come from a local model behind an OpenAI-compatible API (llama.cpp, Ollama or vLLM) instead of Gemini.

## What runs offline

| Part | Offline behaviour |
| --- | --- |
| Readiness scoring, findings, tiers, frameworks | Unchanged (deterministic) |
| Executive summary, roadmap, board story narratives | Local model via `LLM_PROVIDER=openai_compatible` |
| Other Gemini features (agent audits, forensic trail, smart annotations, explanations, governance forecast, board intelligence) | Their deterministic fallback text |
| Data | SQLite on the `resilai-data` volume (`OFFLINE_MODE=true`: Firestore is never contacted) |
| Sign-in | None (`AUTH_REQUIRED=false`). The UI is bound to `127.0.0.1:8080`; expose it only behind your own SSO proxy. |
| Connectors (Microsoft 365, Splunk Cloud, Duo, GitHub, cloud consoles) | Not available: they need the internet. An on-prem Wazuh or Splunk needs a network route from the `api` container to that host. |

## Build on a connected machine

```bash
cd frontend && npm ci && npm run build:airgap && cd ..   # writes frontend/dist-airgap/
docker compose -f docker-compose.airgap.yml build api
docker pull nginx:1.27-alpine
docker pull ghcr.io/ggml-org/llama.cpp:server
docker save resilai-api:airgap nginx:1.27-alpine ghcr.io/ggml-org/llama.cpp:server -o resilai-airgap-images.tar
```

Copy to the offline host: `resilai-airgap-images.tar`, `docker-compose.airgap.yml`, `deploy/airgap/`, `frontend/dist-airgap/`, and a GGUF model saved as `models/model.gguf`.

## Run on the offline host

```bash
docker load -i resilai-airgap-images.tar
# Once: create the key that encrypts stored connector credentials, and keep it (a new key cannot read old data)
echo "ENCRYPTION_SECRET=$(python3 -c 'import secrets,base64;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')" >> .env
docker compose -f docker-compose.airgap.yml up -d
```

Compose reads `ENCRYPTION_SECRET` from `.env` next to the compose file and refuses to start without it.

Open `http://localhost:8080`. If users reach it by another name, set `RESILAI_URL` (for example `RESILAI_URL=https://resilai.internal`) before `up`.

`api` and `llm` sit only on the `airgap` network, which Docker creates with `internal: true` (no route out of the host). `web` also joins `edge` so its port can be published.

## Model sizing

With the 3B model (qwen2.5-coder:3b, Q4 GGUF, 1.9 GB) on CPU, the `llm` container (llama.cpp) wrote a short narrative in 6.3 seconds; through Ollama in the earlier namespace test it took 48 to 117 seconds. The ten-section board story still did not finish within the 90-second local timeout, so the deterministic board story was returned. Use a GPU, or a smaller `LLM_MAX_TOKENS`, for model-written board stories.

## What has been tested

- Unit tests: `tests/test_local_llm.py` (request format, provider switch, offline Firestore skip).
- On 2026-12-25, inside a Linux network namespace with only loopback (`unshare -rn`, no internet): Ollama, the API (`OFFLINE_MODE=true`, local provider) and nginx with `deploy/airgap/nginx.conf`. `/health` 200, `/api/narratives/status` reported the local server ready, an organization was created and listed, a narrative was generated, and the UI loaded.
- On 2026-12-25, as containers: `resilai-api:airgap` (1.08 GB) built here, with `nginx:1.27-alpine` and `ghcr.io/ggml-org/llama.cpp:server` pulled. Through nginx on port 8080: `/health` 200, `/api/narratives/status` ready (local server), an organization created and listed, and an assessment answered, submitted and scored (55.5, "Defined", 5 domains, 15 findings). A narrative came from the `llm` container. From inside `api` and `llm`: DNS lookups fail and connections to `1.1.1.1:443` fail (network unreachable), while `api` reaches `llm`. In a browser, the UI opened the workspace with no sign-in, and its API calls stayed on the same origin. Data survived recreating the `api` container. Frontend: `tsc -b` clean, vitest 575 passed.

## Known limits

- The page loads the Inter and Material Symbols fonts from Google Fonts and a badge from `maidensail.com`. Offline, text falls back to the system font, the few Material Symbols icons (Connectors and IT Workspace pages) show as words, and the badge is missing.
- The board story needs a GPU (see Model sizing).
- After editing `deploy/airgap/nginx.conf`, recreate `web` (`docker compose -f docker-compose.airgap.yml up -d --force-recreate web`): the file is mounted on its own, so a reload keeps the old copy.
