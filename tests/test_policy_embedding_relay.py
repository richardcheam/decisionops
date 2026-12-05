import pytest

from decisionops.llm.ollama_bridge import relay_payload


def test_relay_requires_explicit_embedding_model_and_limits_the_request():
    request = {"model": "embed:local", "input": ["fictional query"], "keep_alive": -1}
    with pytest.raises(PermissionError):
        relay_payload("/api/embed", request, "chat:local", None)
    with pytest.raises(PermissionError):
        relay_payload("/api/embed", request, "chat:local", "other:local")
    with pytest.raises(ValueError):
        relay_payload("/api/embed", {**request, "input": ["x"] * 33}, "chat:local", "embed:local")
    payload, streaming = relay_payload("/api/embed", request, "chat:local", "embed:local")
    assert payload["keep_alive"] == "60s"
    assert payload["truncate"] is False
    assert not streaming
    assert relay_payload("/api/chat", {"model": "chat:local", "stream": True}, "chat:local", None)[
        1
    ]


def test_relay_allows_only_the_configured_secondary_chat_model():
    request = {"model": "large:local", "stream": False, "keep_alive": -1}
    with pytest.raises(PermissionError):
        relay_payload("/api/chat", request, "chat:local", None)
    with pytest.raises(PermissionError):
        relay_payload("/api/chat", {**request, "model": []}, "chat:local", None, "large:local")
    payload, streaming = relay_payload("/api/chat", request, "chat:local", None, "large:local")
    assert payload["keep_alive"] == "60s"
    assert not streaming
