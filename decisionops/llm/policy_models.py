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
    tokenizer.enable_truncation(max_length=384)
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
    options.intra_op_num_threads = 2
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


@lru_cache(maxsize=4)
def frozen_policy_selector(directory: Path):
    manifest = Path(__file__).resolve().parents[2] / "data/policies/v2/titan-retest.json"
    contract = json.loads(manifest.read_text())
    for name in (RERANKER_WEIGHTS, "tokenizer.json"):
        with (directory / name).open("rb") as artifact:
            if file_digest(artifact, "sha256").hexdigest() != contract["artifact_sha256"][name]:
                raise ValueError("Policy selector weights do not match the measured release")
    return contract, LocalReranker(directory, contract["reranker"])


@dataclass(frozen=True)
class PolicyModelSettings:
    embedding_provider: str = "ollama"
    embedding_model: str | None = None
    ollama_url: str = "http://127.0.0.1:11434"
    bedrock_region: str = "eu-north-1"
    reranker_dir: str | None = None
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
