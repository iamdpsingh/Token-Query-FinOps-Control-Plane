"""Local CPU embeddings: deterministic zero-download projection + bounded FastEmbed ONNX adapter."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import math
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from finops.domain.errors import ControlPlaneUnavailableError

DEFAULT_EMBEDDING_DIMENSIONS = 384
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingLoadShedError(ControlPlaneUnavailableError):
    """Raised when the local embedding queue exceeds its bounded saturation limit."""


class DeterministicHashEmbeddingProvider:
    """Fast 384-d L2-normalized token+trigram embedding for offline CI and deterministic demos."""

    def __init__(self, *, dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS) -> None:
        self.dimensions = dimensions

    async def embed(self, text: str) -> list[float]:
        return self._embed_sync(text)

    def _embed_sync(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        normalized = " ".join(text.lower().split())
        tokens = _TOKEN_RE.findall(normalized)
        features: list[tuple[str, float]] = []
        for token in tokens:
            features.append((f"w:{token}", 2.0))
            if len(token) >= 3:
                for i in range(len(token) - 2):
                    features.append((f"c:{token[i : i + 3]}", 0.5))
        for i in range(len(tokens) - 1):
            features.append((f"b:{tokens[i]}_{tokens[i + 1]}", 1.5))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dimensions
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            return vec
        return [v / norm for v in vec]


class FastEmbedLocalProvider:
    """Production local CPU ONNX embeddings (BAAI/bge-small-en-v1.5) with bounded load shedding."""

    def __init__(
        self,
        *,
        model_name: str = "BAAI/bge-small-en-v1.5",
        max_workers: int = 4,
        queue_limit: int = 64,
        dimensions: int = DEFAULT_EMBEDDING_DIMENSIONS,
    ) -> None:
        self.dimensions = dimensions
        self._model_name = model_name
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="fastembed",
        )
        self._queue_limit = max(1, queue_limit)
        self._in_flight = 0
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            fastembed_mod = importlib.import_module("fastembed")
            self._model = fastembed_mod.TextEmbedding(model_name=self._model_name)
        return self._model

    def _embed_sync(self, text: str) -> list[float]:
        model = self._get_model()
        vectors = list(model.embed([text]))
        return [float(x) for x in vectors[0]]

    async def embed(self, text: str) -> list[float]:
        if self._in_flight >= self._queue_limit:
            raise EmbeddingLoadShedError(
                "Local embedding queue saturated; shedding load to fail-open upstream.",
                details={"queue_limit": self._queue_limit},
            )
        self._in_flight += 1
        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(self._executor, self._embed_sync, text)
        finally:
            self._in_flight -= 1

    def close(self) -> None:
        self._executor.shutdown(wait=False)
