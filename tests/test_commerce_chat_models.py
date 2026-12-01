"""Provider protocol checks use a loopback server and a synthetic credential."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from decisionops.llm.local import LocalModel


@pytest.fixture
def completion_server(monkeypatch):
    requests = []
    completion = {
        "id": "local-check",
        "object": "chat.completion",
        "created": 1,
        "model": "fictional-choice",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": '{"kind":"overdue"}'},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, self.headers.get("Authorization"), payload))
            body = json.dumps(completion).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        endpoint = f"http://127.0.0.1:{server.server_port}"
        # A regression that ignores provider selection still stays on loopback.
        monkeypatch.setenv("COMMERCE_OLLAMA_URL", endpoint)
        for prefix in ("MISTRAL", "OPENAI"):
            monkeypatch.setenv(prefix + "_BASE_URL", endpoint + "/v1")
            monkeypatch.setenv(prefix + "_API_KEY", "fictional-loopback-only")
        monkeypatch.setenv("COMMERCE_LLM_MODEL", "fictional-choice")
        try:
            yield requests, completion
        finally:
            server.shutdown()
            thread.join()


def choose(*, config=None):
    return LocalModel.from_environment().route(
        {"role": "staff", "message": "Which parcels are late?", "allowed_actions": ["overdue"]},
        config=config,
    )


@pytest.mark.parametrize("provider", ["mistral", "openai"])
def test_routes_with_native_json_schema(monkeypatch, completion_server, provider):
    monkeypatch.setenv("COMMERCE_LLM_PROVIDER", provider)

    assert choose() == {"kind": "overdue"}

    requests, _ = completion_server
    ((path, authorization, payload),) = requests
    assert path == "/v1/chat/completions"
    assert authorization == "Bearer fictional-loopback-only"
    assert payload.get("tools") is None
    assert not payload.get("stream")
    response_format = payload["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    schema = response_format["json_schema"]["schema"]
    assert schema["properties"]["kind"]["enum"] == ["overdue"]
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize(
    "content",
    [
        '{"kind":"execute"}',
        '{"kind":true}',
        '{"kind":"overdue","reason":"extra"}',
        '{"kind":"overdue","kind":"overdue"}',
        '{"kind":"overdue"}' + " " * 2048,
        '{"kind":"overdue"',
    ],
)
def test_rejects_invalid_or_oversized_actions(monkeypatch, completion_server, content):
    monkeypatch.setenv("COMMERCE_LLM_PROVIDER", "mistral")
    _, completion = completion_server
    completion["choices"][0]["message"]["content"] = content

    with pytest.raises(ValueError):
        choose()


def test_rejects_oversized_wire_response_before_provider_parsing(monkeypatch, completion_server):
    monkeypatch.setenv("COMMERCE_LLM_PROVIDER", "mistral")
    _, completion = completion_server
    completion["unrelated"] = "x" * 65536

    with pytest.raises(ValueError, match="response cap"):
        choose()


def test_missing_hosted_provider_key_does_not_make_an_http_request(monkeypatch, completion_server):
    monkeypatch.setenv("COMMERCE_LLM_PROVIDER", "mistral")
    monkeypatch.delenv("MISTRAL_API_KEY")

    with pytest.raises(ValueError, match="MISTRAL_API_KEY"):
        choose()

    requests, _ = completion_server
    assert requests == []


def test_model_usage_reaches_an_injected_callback(monkeypatch, completion_server):
    from langchain_core.callbacks import BaseCallbackHandler

    class CaptureUsage(BaseCallbackHandler):
        usage = None

        def on_llm_end(self, response, **_):
            self.usage = response.generations[0][0].message.usage_metadata

    monkeypatch.setenv("COMMERCE_LLM_PROVIDER", "mistral")
    callback = CaptureUsage()
    assert choose(config={"callbacks": [callback]}) == {"kind": "overdue"}
    assert callback.usage == {"input_tokens": 11, "output_tokens": 3, "total_tokens": 14}
