"""The shared policy reranker service and its client (fake model; no ONNX, no network)."""

from hashlib import sha256

from fastapi.testclient import TestClient
import httpx
import pytest

from decisionops.llm import policy_models, rerank_service

MODEL_FILE, TOKENIZER = policy_models.RERANKER_WEIGHTS, "tokenizer.json"


@pytest.fixture
def release(tmp_path, monkeypatch):
    """A directory whose files are the 'measured release' for this test."""
    (tmp_path / "onnx").mkdir()
    (tmp_path / MODEL_FILE).write_bytes(b"weights")
    (tmp_path / TOKENIZER).write_bytes(b"tokens")
    contract = {
        **policy_models._frozen_contract(),
        "artifact_sha256": {
            MODEL_FILE: sha256(b"weights").hexdigest(),
            TOKENIZER: sha256(b"tokens").hexdigest(),
        },
    }
    monkeypatch.setattr(policy_models, "_frozen_contract", lambda: contract)
    monkeypatch.setattr(
        policy_models.LocalReranker, "score", lambda self, query, passages: [0.5] * len(passages)
    )
    return tmp_path, contract


def client_for(app):
    return TestClient(app)


def test_no_model_is_a_visible_state_and_scoring_is_refused(tmp_path, release):
    app = rerank_service.create_app(tmp_path / "empty", idle_seconds=0)
    web = client_for(app)
    assert web.get("/health").json()["status"] == "no_model"
    assert web.post("/score", json={"query": "q", "passages": ["p"]}).status_code == 503


def test_weights_that_differ_from_the_release_stop_the_service(release):
    directory, _ = release
    (directory / MODEL_FILE).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="do not match the measured release"):
        rerank_service.create_app(directory, idle_seconds=0)


def test_scores_and_reports_the_pinned_digests(release):
    directory, contract = release
    web = client_for(rerank_service.create_app(directory, idle_seconds=0))
    health = web.get("/health").json()
    assert health["status"] == "ready" and health["artifact_sha256"] == contract["artifact_sha256"]
    assert web.post("/score", json={"query": "q", "passages": ["a", "b"]}).json() == {
        "scores": [0.5, 0.5]
    }


@pytest.mark.parametrize(
    "body, status",
    [
        ({"query": "q", "passages": ["p"] * (rerank_service.MAX_PASSAGES + 1)}, 422),
        ({"query": "q", "passages": []}, 422),
        ({"query": "", "passages": ["p"]}, 422),
        ({"query": "q" * (rerank_service.MAX_QUERY_CHARS + 1), "passages": ["p"]}, 422),
        ({"query": "q", "passages": ["x" * (rerank_service.MAX_PASSAGE_CHARS + 1)]}, 413),
    ],
)
def test_requests_are_bounded(release, body, status):
    web = client_for(rerank_service.create_app(release[0], idle_seconds=0))
    assert web.post("/score", json=body).status_code == status


def test_the_model_is_unloaded_after_the_idle_period_and_not_before(release, monkeypatch):
    freed = []
    monkeypatch.setattr(rerank_service, "release_memory", lambda: freed.append(1))
    service = rerank_service.Service(release[0], idle_seconds=100)
    assert service.unload_if_idle() is False  # never loaded
    service.score("q", ["p"])
    assert service.loaded
    assert service.unload_if_idle(service.last_used + 99) is False
    assert service.unload_if_idle(service.last_used + 101) is True
    assert freed == [1] and not service.loaded
    assert service.unload_if_idle(service.last_used + 500) is False  # nothing left to free
    disabled = rerank_service.Service(release[0], idle_seconds=0)
    disabled.score("q", ["p"])
    assert disabled.unload_if_idle(disabled.last_used + 10**6) is False


def serve_through(monkeypatch, web):
    """Route the client's HTTP calls to an in-process copy of the service."""

    def handler(request: httpx.Request):
        response = web.request(
            request.method, request.url.path, content=request.content, headers=request.headers
        )
        return httpx.Response(response.status_code, content=response.content)

    real = httpx.Client
    monkeypatch.setattr(
        policy_models.httpx,
        "Client",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )


def test_the_client_checks_the_digests_then_scores(release, monkeypatch):
    directory, contract = release
    serve_through(monkeypatch, client_for(rerank_service.create_app(directory, idle_seconds=0)))
    selector_contract, ranker = policy_models.remote_policy_selector("http://reranker:8780")
    assert selector_contract["artifact_sha256"] == contract["artifact_sha256"]
    assert ranker.score("q", ["a", "b", "c"]) == [0.5, 0.5, 0.5]


def test_a_service_holding_other_weights_is_refused_by_the_client(release, monkeypatch):
    directory, contract = release
    serve_through(monkeypatch, client_for(rerank_service.create_app(directory, idle_seconds=0)))
    other = {**contract, "artifact_sha256": {**contract["artifact_sha256"], TOKENIZER: "0" * 64}}
    monkeypatch.setattr(policy_models, "_frozen_contract", lambda: other)
    with pytest.raises(ValueError, match="do not match the measured release"):
        policy_models.remote_policy_selector("http://reranker:8780")


def test_an_unreachable_or_broken_service_is_an_oserror_so_lookup_falls_back(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("refused")

    real = httpx.Client
    monkeypatch.setattr(
        policy_models.httpx,
        "Client",
        lambda **kwargs: real(transport=httpx.MockTransport(refuse), **kwargs),
    )
    client = policy_models.RemoteReranker("http://reranker:8780")
    with pytest.raises(OSError):
        client.score("q", ["p"])
    with pytest.raises(OSError):
        policy_models.remote_policy_selector("http://reranker:8780")

    monkeypatch.setattr(
        policy_models.httpx,
        "Client",
        lambda **kwargs: real(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"scores": [1.0]})),
            **kwargs,
        ),
    )
    with pytest.raises(OSError, match="wrong number of scores"):
        client.score("q", ["a", "b"])


@pytest.mark.parametrize(
    "address",
    [
        "https://reranker:8780",
        "http://user:pw@reranker:8780",
        "http://reranker:8780/score",
        "http://reranker:8780?x=1",
        "http:///x",
    ],
)
def test_the_client_accepts_only_a_plain_internal_http_address(address):
    with pytest.raises(ValueError):
        policy_models.RemoteReranker(address)


def test_the_production_compose_publishes_no_reranker_port_and_has_no_model_in_the_api():
    compose = (
        policy_models.Path(__file__).resolve().parents[1] / "deploy/production/compose.prod.yaml"
    ).read_text()
    reranker = compose.split("\n  reranker:\n", 1)[1].split("\n  worker:\n", 1)[0]
    assert "ports:" not in reranker and "COMMERCE_DATABASE_URL" not in reranker
    api = compose.split("\n  api:\n", 1)[1].split("\n  reranker:\n", 1)[0]
    assert "policy_models" not in api and "RERANKER_DIR" not in api
    assert "COMMERCE_POLICY_RERANKER_URL: http://reranker:8780" in api
