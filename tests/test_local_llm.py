"""Local OpenAI-compatible provider: the offline path for executive narratives."""

from types import SimpleNamespace

import httpx

from app.core.config import settings
from app.services import local_llm
from app.services.llm_narrative import LLMNarrativeGenerator


def _use_local(monkeypatch, base_url="http://llm:8080/v1"):
    monkeypatch.setattr(settings, "AIRS_USE_LLM", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "openai_compatible")
    monkeypatch.setattr(settings, "LLM_BASE_URL", base_url)


def _fake_post(calls):
    def post(url, json, headers, timeout):
        calls.append({"url": url, "json": json, "headers": headers})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Local narrative."}}], "usage": {"total_tokens": 42}},
            request=httpx.Request("POST", url),
        )
    return post


def test_offline_mode_skips_firestore_entirely(monkeypatch):
    from app.db import firestore

    monkeypatch.setattr(settings, "OFFLINE_MODE", True)
    firestore.reset_firestore_state()
    try:
        assert firestore._init_firestore() is False  # conftest mocks is_firestore_available
        assert firestore.firestore_save_org(object()) is True
        assert firestore.firestore_purge_org_documents("org-1") == 0
    finally:
        firestore.reset_firestore_state()


def test_gemini_provider_gets_no_local_client(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "http://llm:8080/v1")
    assert local_llm.local_llm_client() is None


def test_local_provider_needs_a_base_url(monkeypatch):
    _use_local(monkeypatch, base_url=None)
    assert settings.is_llm_enabled is False
    assert local_llm.local_llm_client() is None
    _use_local(monkeypatch)
    assert settings.is_llm_enabled is True


def test_generate_content_speaks_openai_chat(monkeypatch):
    _use_local(monkeypatch, base_url="http://llm:8080/v1/")
    calls = []
    monkeypatch.setattr(local_llm.httpx, "post", _fake_post(calls))
    config = SimpleNamespace(temperature=0.2, max_output_tokens=300, response_mime_type="application/json")

    resp = local_llm.local_llm_client().models.generate_content(model="qwen", contents="hi", config=config)

    assert resp.text == "Local narrative."
    assert resp.usage_metadata.total_token_count == 42
    sent = calls[0]
    assert sent["url"] == "http://llm:8080/v1/chat/completions"
    assert sent["json"]["messages"] == [{"role": "user", "content": "hi"}]
    assert sent["json"]["max_tokens"] == 300
    assert sent["json"]["response_format"] == {"type": "json_object"}
    assert sent["headers"] == {}


def test_narrative_generator_uses_local_server_without_gemini_credentials(monkeypatch):
    _use_local(monkeypatch)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    monkeypatch.setattr(settings, "GCP_PROJECT_ID", None)
    monkeypatch.setattr(settings, "DEMO_MODE", False)
    calls = []
    monkeypatch.setattr(local_llm.httpx, "post", _fake_post(calls))

    gen = LLMNarrativeGenerator()
    assert gen.is_available() is True
    text, tokens = gen._generate_content("Summarize.")

    assert (text, tokens) == ("Local narrative.", 42)
    assert calls[0]["url"] == "http://llm:8080/v1/chat/completions"
