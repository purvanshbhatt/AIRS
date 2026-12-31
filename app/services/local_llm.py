"""
Local, OpenAI-compatible LLM client for offline (air-gapped) deployments.

Set LLM_PROVIDER=openai_compatible and LLM_BASE_URL (for example
http://llm:8080/v1 for llama.cpp's server, or http://127.0.0.1:11434/v1
for Ollama). The client exposes the small part of the google-genai surface
the narrative services use (client.models.generate_content(...).text), so
those services keep one code path for both providers.

Only narrative text comes from the model. Scores, tiers and findings stay
deterministic, exactly as with Gemini.
"""

from types import SimpleNamespace
from typing import Any, Optional

import httpx

from app.core.config import settings

LOCAL_PROVIDER = "openai_compatible"
# Local CPU inference is slow; the callers fall back to deterministic text on timeout.
# Stays under gunicorn's --timeout 120 so the worker lives to return that fallback.
LOCAL_TIMEOUT_SECONDS = 90.0


def is_local_provider() -> bool:
    return settings.LLM_PROVIDER == LOCAL_PROVIDER


class _Models:
    def __init__(self, base_url: str, api_key: Optional[str]):
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def generate_content(self, model: str, contents: str, config: Any = None) -> SimpleNamespace:
        body = {
            "model": model,
            "messages": [{"role": "user", "content": contents}],
            "temperature": getattr(config, "temperature", None) or settings.LLM_TEMPERATURE,
            "max_tokens": getattr(config, "max_output_tokens", None) or settings.LLM_MAX_TOKENS,
        }
        if getattr(config, "response_mime_type", None) == "application/json":
            body["response_format"] = {"type": "json_object"}
        resp = httpx.post(self._url, json=body, headers=self._headers, timeout=LOCAL_TIMEOUT_SECONDS)
        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"] or ""
        tokens = (data.get("usage") or {}).get("total_tokens")
        return SimpleNamespace(text=text, usage_metadata=SimpleNamespace(total_token_count=tokens))


class LocalLLMClient:
    def __init__(self, base_url: str, api_key: Optional[str] = None):
        self.models = _Models(base_url, api_key)


def generation_config(**kwargs: Any) -> Any:
    """Gemini's GenerateContentConfig, or a plain stand-in so the local provider needs no Gemini SDK."""
    if is_local_provider():
        return SimpleNamespace(**kwargs)
    from google.genai import types
    return types.GenerateContentConfig(**kwargs)


def local_llm_client() -> Optional[LocalLLMClient]:
    """The local client when the local provider is configured, else None."""
    if is_local_provider() and settings.LLM_BASE_URL:
        return LocalLLMClient(settings.LLM_BASE_URL, settings.LLM_API_KEY)
    return None
