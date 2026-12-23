from datetime import datetime, timezone
import logging
from threading import RLock
from typing import Callable, Sequence

import httpx
import numpy as np
from fastapi import HTTPException

from app.core.config import (
    CAPGEMINI_API_KEY,
    CAPGEMINI_EMBEDDING_DIMENSION,
    CAPGEMINI_EMBEDDING_MODEL,
    CAPGEMINI_EMBEDDINGS_URL,
)
from app.vector_store.sqlite_store import SQLiteStore


logger = logging.getLogger(__name__)


class EmbeddingIndex:
    def __init__(
        self,
        store: SQLiteStore,
        embed_text: Callable[[str], Sequence[float]] | None = None,
    ):
        self.store = store
        self.embed_text = embed_text or self._request_embedding
        self.vectorizer_type = (
            f"capgemini:{CAPGEMINI_EMBEDDING_MODEL}:"
            f"{CAPGEMINI_EMBEDDING_DIMENSION}"
        )
        self.ready = False
        self.lock = RLock()

    def rebuild(self) -> int:
        with self.lock:
            chunks = self.store.all_chunks()
            metadata = self.store.index_metadata()
            version = int(metadata["index_version"]) + 1 if metadata else 1
            vectors: dict[str, bytes] = {}
            can_reuse_vectors = (
                metadata is not None
                and metadata["vectorizer_type"] == self.vectorizer_type
            )
            for chunk in chunks:
                cached = chunk.embedding
                if (
                    can_reuse_vectors
                    and cached is not None
                    and len(cached) == CAPGEMINI_EMBEDDING_DIMENSION * 4
                ):
                    vectors[chunk.id] = cached
                    continue
                vector = self._validated_vector(self.embed_text(chunk.text))
                vectors[chunk.id] = vector.tobytes()
            self.store.replace_embeddings(
                vectors=vectors,
                vectorizer_type=self.vectorizer_type,
                index_version=version,
                updated_at=datetime.now(timezone.utc).isoformat(),
            )
            self.ready = bool(chunks)
            return version

    def query_vector(self, query: str) -> np.ndarray:
        with self.lock:
            if not self.ready:
                return np.empty(0, dtype=np.float32)
            return self._validated_vector(self.embed_text(query))

    @staticmethod
    def _validated_vector(values: Sequence[float]) -> np.ndarray:
        try:
            vector = np.asarray(values, dtype=np.float32)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Embedding API returned a non-numeric vector",
            ) from exc
        if (
            vector.ndim != 1
            or vector.size != CAPGEMINI_EMBEDDING_DIMENSION
            or not np.isfinite(vector).all()
        ):
            raise HTTPException(
                status_code=502,
                detail="Embedding API returned a vector with an invalid dimension or value",
            )
        return vector

    @staticmethod
    def _extract_vector(payload: object) -> Sequence[float]:
        if not isinstance(payload, dict):
            raise HTTPException(
                status_code=502, detail="Embedding API returned an unsupported response"
            )
        data = payload.get("data")
        candidates = [
            payload.get("embedding"),
            payload.get("vector"),
        ]
        if isinstance(data, dict):
            candidates.extend((data.get("embedding"), data.get("vector")))
        elif isinstance(data, list):
            if data and isinstance(data[0], dict):
                candidates.extend((data[0].get("embedding"), data[0].get("vector")))
            else:
                candidates.append(data)

        for candidate in candidates:
            if isinstance(candidate, list) and candidate:
                if all(
                    isinstance(value, (int, float)) and not isinstance(value, bool)
                    for value in candidate
                ):
                    return candidate
        raise HTTPException(
            status_code=502,
            detail="Embedding API response did not contain an embedding vector",
        )

    def _request_embedding(self, text: str) -> Sequence[float]:
        if not CAPGEMINI_API_KEY:
            raise HTTPException(
                status_code=503,
                detail="CAPGEMINI_API_KEY must be configured to create or search embeddings",
            )
        payload = {
            "model": CAPGEMINI_EMBEDDING_MODEL,
            "input": text,
            "dimension": CAPGEMINI_EMBEDDING_DIMENSION,
        }
        try:
            with httpx.Client(timeout=45.0) as client:
                response = client.post(
                    CAPGEMINI_EMBEDDINGS_URL,
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {CAPGEMINI_API_KEY}",
                        "Content-Type": "application/json",
                    },
                )
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=504, detail="Capgemini embedding request timed out"
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("Capgemini embedding request failed: %s", type(exc).__name__)
            raise HTTPException(
                status_code=503,
                detail="Capgemini embedding service could not be reached",
            ) from exc

        if response.status_code in {401, 403}:
            raise HTTPException(
                status_code=502,
                detail="Capgemini rejected the configured embedding API key",
            )
        if response.is_error:
            logger.warning("Capgemini embeddings returned HTTP %s", response.status_code)
            raise HTTPException(
                status_code=502,
                detail=f"Capgemini embedding request failed with HTTP {response.status_code}",
            )
        try:
            vector = self._extract_vector(response.json())
        except ValueError as exc:
            raise HTTPException(
                status_code=502, detail="Capgemini returned invalid embedding JSON"
            ) from exc
        return vector

