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
docker compose -f docker-compose.airgap.yml up -d
```

Open `http://localhost:8080`. If users reach it by another name, set `RESILAI_URL` (for example `RESILAI_URL=https://resilai.internal`) before `up`.

`api` and `llm` sit only on the `airgap` network, which Docker creates with `internal: true` (no route out of the host). `web` also joins `edge` so its port can be published.

## Model sizing

On CPU, a 3B model (qwen2.5-coder:3b) took 48 to 117 seconds for a short narrative. The ten-section board story did not finish within the 90-second local timeout and the deterministic board story was returned instead. Use a GPU, or a smaller `LLM_MAX_TOKENS`, for model-written board stories.

## What has been tested

- Unit tests: `tests/test_local_llm.py` (request format, provider switch, offline Firestore skip).
- On 2026-12-25, inside a Linux network namespace with only loopback (`unshare -rn`, no internet): Ollama, the API (`OFFLINE_MODE=true`, local provider) and nginx with `deploy/airgap/nginx.conf`. `/health` 200, `/api/narratives/status` reported the local server ready, an organization was created and listed, a narrative was generated, and the UI loaded.
- `docker compose -f docker-compose.airgap.yml config` validates. The images have not yet been built and run together as containers.
