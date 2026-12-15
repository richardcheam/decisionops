"""The shared policy reranker: one small internal service instead of a model in every API process.

It holds the frozen cross-encoder (decisionops.llm.policy_models) and nothing else: no database, no
store data, no model credentials. It loads lazily on the first request, unloads after an idle period
and gives the memory back, and it will not start on weights that differ from the measured release.
It listens on the internal Compose network only. A caller that cannot reach it falls back to
full-text policy lookup.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import gc
import os
from pathlib import Path
import threading
import time

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from decisionops.llm import policy_models

MAX_PASSAGES = 10
MAX_QUERY_CHARS = 1_000
MAX_PASSAGE_CHARS = 4_000


class ScoreRequest(BaseModel):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    passages: list[str] = Field(min_length=1, max_length=MAX_PASSAGES)


def release_memory() -> None:
    """Drop the loaded model and ask the allocator to return the freed pages to the OS."""
    policy_models._cross_encoder.cache_clear()
    gc.collect()
    library = ctypes.util.find_library("c")
    if library:
        try:
            ctypes.CDLL(library).malloc_trim(0)
        except (AttributeError, OSError):
            pass  # not glibc (for example macOS): nothing to trim


class Service:
    def __init__(self, directory: Path, idle_seconds: float):
        self.contract = policy_models._frozen_contract()
        self.reranker = None
        self.digests: dict[str, str] = {}
        # The model volume is filled by the owner after the stack first starts (docs/public-demo.md), so
        # no files is a visible "no_model" state, not a crash. Files that differ from the release are
        # refused outright.
        if all((directory / name).is_file() for name in self.contract["artifact_sha256"]):
            self.digests = policy_models.artifact_digests(directory)
            if self.digests != self.contract["artifact_sha256"]:
                raise ValueError("Policy selector weights do not match the measured release")
            self.reranker = policy_models.LocalReranker(directory, self.contract["reranker"])
        self.idle_seconds = idle_seconds
        self.lock = threading.Lock()
        self.loaded = False
        self.last_used = time.monotonic()

    def score(self, query: str, passages: list[str]) -> list[float]:
        if self.reranker is None:
            raise LookupError("No reranker model installed")
        with self.lock:
            scores = self.reranker.score(query, passages)
            self.loaded = True
            self.last_used = time.monotonic()
            return scores

    def unload_if_idle(self, now: float | None = None) -> bool:
        with self.lock:
            now = time.monotonic() if now is None else now
            if (
                self.idle_seconds <= 0
                or not self.loaded
                or now - self.last_used < self.idle_seconds
            ):
                return False
            release_memory()
            self.loaded = False
            return True

    def watch(self) -> None:
        while True:
            time.sleep(max(1.0, min(30.0, self.idle_seconds / 4 or 30.0)))
            self.unload_if_idle()


def create_app(directory: Path | None = None, idle_seconds: float | None = None) -> FastAPI:
    directory = Path(directory or os.environ["COMMERCE_POLICY_RERANKER_DIR"]).expanduser()
    if idle_seconds is None:
        idle_seconds = float(os.getenv("COMMERCE_RERANKER_IDLE_SECONDS", "300"))
    service = Service(directory, idle_seconds)  # fails at startup if the weights are wrong
    app = FastAPI(title="DecisionOps policy reranker", docs_url=None, redoc_url=None)
    app.state.service = service
    if idle_seconds > 0:
        threading.Thread(target=service.watch, daemon=True).start()

    @app.get("/health")
    def health():
        return {
            "status": "ready" if service.reranker else "no_model",
            "loaded": service.loaded,
            "artifact_sha256": service.digests,
            "reranker": service.contract["reranker"],
        }

    @app.post("/score")
    def score(request: ScoreRequest):
        if any(len(value) > MAX_PASSAGE_CHARS for value in request.passages):
            raise HTTPException(status_code=413, detail="Passage too long")
        try:
            return {"scores": service.score(request.query, request.passages)}
        except LookupError as error:
            raise HTTPException(status_code=503, detail="No reranker model installed") from error

    return app
