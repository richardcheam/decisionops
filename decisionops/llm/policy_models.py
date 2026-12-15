"""Model adapters for policy retrieval. A selected local model runs on this host."""

from dataclasses import dataclass
from functools import lru_cache
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import httpx

from decisionops.llm.model import BoundedTransport, OLLAMA_HOSTS


LOCAL_EMBEDDING = "qwen3-embedding:0.6b"
BEDROCK_EMBEDDING = "amazon.titan-embed-text-v2:0"
RERANKER_ID = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
RERANKER_WEIGHTS = "onnx/model_quint8_avx2.onnx"
MAX_TOKENS = 256
RERANK_TIMEOUT = 5.0
RERANK_RESPONSE_BYTES = 64 * 1024
DIMENSIONS = 1024
EMBED_TIMEOUT = 30.0
EMBED_RESPONSE_BYTES = 2 * 1024 * 1024
QWEN_QUERY = (
    "Instruct: Retrieve the store policy clauses that answer the English or French question.\n"
    "Query: "
)


class OllamaEmbedder:
    def __init__(self, endpoint: str, model: str):
        url = urlsplit(endpoint)
        if (
            url.scheme != "http"
            or url.hostname not in OLLAMA_HOSTS
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:-]{0,127}", model)
            or model.lower().endswith((":cloud", "-cloud"))
        ):
            raise ValueError("Policy embedding requires an installed local Ollama model")
        self.endpoint = endpoint.rstrip("/")
        self.model = model
        self.model_id = f"ollama:{model}"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        with httpx.Client(
            base_url=self.endpoint,
            transport=BoundedTransport(EMBED_RESPONSE_BYTES, EMBED_TIMEOUT, local=True),
            timeout=EMBED_TIMEOUT,
            trust_env=False,
        ) as client:
            response = client.post(
                "/api/embed",
                json={"model": self.model, "input": texts, "truncate": False},
            )
            response.raise_for_status()
            return response.json()["embeddings"]

    def embed_query(self, query: str) -> list[float]:
        if self.model.startswith("qwen3-embedding"):
            query = QWEN_QUERY + query
        return self.embed_documents([query])[0]


@lru_cache(maxsize=4)
def _bedrock_client(region: str):
    import boto3
    from botocore.config import Config

    return boto3.Session(region_name=region).client(
        "bedrock-runtime",
        config=Config(
            connect_timeout=3,
            read_timeout=EMBED_TIMEOUT,
            retries={"mode": "standard", "total_max_attempts": 1},
        ),
    )


class BedrockEmbedder:
    def __init__(self, region: str, model: str):
        if model != BEDROCK_EMBEDDING:
            raise ValueError("The Bedrock policy adapter requires Amazon Titan Text Embeddings V2")
        self.region = region
        self.model = model
        self.model_id = f"bedrock:{model}"

    def embed_query(self, query: str) -> list[float]:
        result = _bedrock_client(self.region).invoke_model(
            modelId=self.model,
            contentType="application/json",
            accept="application/json",
            body=json.dumps({"inputText": query, "dimensions": DIMENSIONS, "normalize": True}),
        )
        with result["body"] as body:
            data = body.read(65537)
        if len(data) > 65536:
            raise ValueError("Oversized Bedrock policy embedding response")
        return json.loads(data)["embedding"]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(value) for value in texts]


@lru_cache(maxsize=2)
def _cross_encoder(directory: Path, weights: str):
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    # The longest (question, clause) pair in the frozen sets is 117 tokens, so this cap changes no
    # measured decision; it bounds the memory and time of an unexpectedly long passage.
    tokenizer.enable_truncation(max_length=MAX_TOKENS)
    padding = next(
        (
            (tokenizer.token_to_id(token), token)
            for token in ("<pad>", "[PAD]")
            if tokenizer.token_to_id(token) is not None
        ),
        None,
    )
    if padding is None:
        raise ValueError("Policy reranker tokenizer is missing a padding token")
    tokenizer.enable_padding(pad_id=padding[0], pad_token=padding[1])
    options = ort.SessionOptions()
    # Memory over speed: no arena that keeps the peak of every earlier call, no pattern cache, one
    # thread (five short passages score in tens of milliseconds, well inside the 300 ms budget).
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(
        str(directory / weights),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    return tokenizer, session


class LocalReranker:
    """Quantized multilingual cross-encoder with weights installed offline."""

    def __init__(
        self, directory: Path, model_id: str = RERANKER_ID, weights: str = RERANKER_WEIGHTS
    ):
        self.directory = Path(directory).expanduser().resolve()
        self.model_id = model_id
        self.weights = weights

    def score(self, query: str, passages: list[str]) -> list[float]:
        import numpy as np

        tokenizer, session = _cross_encoder(self.directory, self.weights)
        tokens = tokenizer.encode_batch([(query, value) for value in passages])
        fields = {
            "input_ids": np.asarray([item.ids for item in tokens], dtype=np.int64),
            "attention_mask": np.asarray([item.attention_mask for item in tokens], dtype=np.int64),
            "token_type_ids": np.asarray([item.type_ids for item in tokens], dtype=np.int64),
        }
        (logits,) = session.run(
            None, {spec.name: fields[spec.name] for spec in session.get_inputs()}
        )
        return logits.reshape(-1).tolist()


def _frozen_contract():
    manifest = Path(__file__).resolve().parents[2] / "data/policies/v2/titan-retest.json"
    return json.loads(manifest.read_text())


def artifact_digests(directory: Path) -> dict[str, str]:
    result = {}
    for name in (RERANKER_WEIGHTS, "tokenizer.json"):
        with (directory / name).open("rb") as artifact:
            result[name] = file_digest(artifact, "sha256").hexdigest()
    return result


@lru_cache(maxsize=4)
def frozen_policy_selector(directory: Path):
    contract = _frozen_contract()
    if artifact_digests(directory) != contract["artifact_sha256"]:
        raise ValueError("Policy selector weights do not match the measured release")
    return contract, LocalReranker(directory, contract["reranker"])


class RemoteReranker:
    """Scores passages in the shared internal reranker service (decisionops.llm.rerank_service).

    Any failure is an OSError, so policy lookup falls back to full text exactly as it does when the
    model cannot score in this process.
    """

    def __init__(self, base_url: str, timeout: float = RERANK_TIMEOUT):
        url = urlsplit(base_url)
        if (
            url.scheme != "http"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.path not in ("", "/")
        ):
            raise ValueError("The reranker service address must be a plain internal http URL")
        self.base_url = f"http://{url.netloc}"
        self.timeout = timeout

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        try:
            with httpx.Client(
                timeout=self.timeout, follow_redirects=False, trust_env=False
            ) as client:
                response = client.request(method, self.base_url + path, json=body)
            if response.status_code != 200 or len(response.content) > RERANK_RESPONSE_BYTES:
                raise OSError(f"Reranker service answered {response.status_code}")
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise OSError("Reranker service unavailable") from error

    def digests(self) -> dict[str, str]:
        return self._call("GET", "/health")["artifact_sha256"]

    def score(self, query: str, passages: list[str]) -> list[float]:
        scores = self._call("POST", "/score", {"query": query, "passages": passages})["scores"]
        if not isinstance(scores, list) or len(scores) != len(passages):
            raise OSError("Reranker service returned the wrong number of scores")
        return [float(value) for value in scores]


def remote_policy_selector(base_url: str):
    """The frozen contract and a client, after the service proves it holds the pinned artifacts."""
    contract = _frozen_contract()
    client = RemoteReranker(base_url)
    if client.digests() != contract["artifact_sha256"]:
        raise ValueError("Policy selector weights do not match the measured release")
    return contract, client


@dataclass(frozen=True)
class PolicyModelSettings:
    embedding_provider: str = "ollama"
    embedding_model: str | None = None
    ollama_url: str = "http://127.0.0.1:11434"
    bedrock_region: str = "eu-north-1"
    reranker_dir: str | None = None
    reranker_url: str | None = None
    reranker_model: str = RERANKER_ID
    reranker_weights: str = RERANKER_WEIGHTS

    @classmethod
    def from_env(cls):
        return cls(
            embedding_provider=os.getenv("COMMERCE_POLICY_EMBEDDING_PROVIDER", "ollama"),
            embedding_model=os.getenv("COMMERCE_POLICY_EMBEDDING_MODEL") or None,
            ollama_url=os.getenv("COMMERCE_OLLAMA_URL", "http://127.0.0.1:11434"),
            bedrock_region=os.getenv("COMMERCE_POLICY_BEDROCK_REGION", "eu-north-1"),
            reranker_dir=os.getenv("COMMERCE_POLICY_RERANKER_DIR") or None,
            reranker_url=os.getenv("COMMERCE_POLICY_RERANKER_URL") or None,
            reranker_model=os.getenv("COMMERCE_POLICY_RERANKER_MODEL", RERANKER_ID),
            reranker_weights=os.getenv("COMMERCE_POLICY_RERANKER_WEIGHTS", RERANKER_WEIGHTS),
        )

    def embedder(self) -> OllamaEmbedder | BedrockEmbedder:
        if self.embedding_provider == "ollama":
            return OllamaEmbedder(self.ollama_url, self.embedding_model or LOCAL_EMBEDDING)
        if self.embedding_provider == "bedrock":
            return BedrockEmbedder(self.bedrock_region, self.embedding_model or BEDROCK_EMBEDDING)
        raise ValueError("Policy embedding provider must be ollama or bedrock")

    def reranker(self) -> LocalReranker:
        if not self.reranker_dir:
            raise ValueError("Set COMMERCE_POLICY_RERANKER_DIR to an installed reranker")
        return LocalReranker(Path(self.reranker_dir), self.reranker_model, self.reranker_weights)
