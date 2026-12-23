import re
from typing import Optional

import numpy as np

from app.rag.embeddings import EmbeddingIndex
from app.vector_store.models import RetrievedChunk, UserContext
from app.vector_store.sqlite_store import SQLiteStore


class Retriever:
    def __init__(self, store: SQLiteStore, index: EmbeddingIndex):
        self.store = store
        self.index = index

    def search(
        self,
        query: str,
        user: UserContext,
        top_k: int,
        threshold: float,
        document_ids: Optional[list[str]] = None,
    ) -> list[RetrievedChunk]:
        query = self._normalize_query(query)
        if not query:
            return []
        with self.index.lock:
            query_vector = self.index.query_vector(query)
            if query_vector.size == 0:
                return []
            rows = self.store.visible_chunks(
                user=user,
                document_ids=document_ids,
                limit=10000,
                offset=0,
            )
            selected: list[dict] = []
            matrices: list[np.ndarray] = []
            for row in rows:
                blob = row["embedding"]
                if blob is None:
                    continue
                if len(blob) != query_vector.size * 4:
                    raise RuntimeError("Stored RAG vectors do not match the active index")
                matrix = np.frombuffer(blob, dtype=np.float32)
                selected.append(row)
                matrices.append(matrix)
            if not matrices:
                return []

            matrix = np.vstack(matrices)
            query_norm = np.linalg.norm(query_vector)
            row_norms = np.linalg.norm(matrix, axis=1)
            denominators = row_norms * query_norm
            scores = np.divide(
                matrix @ query_vector,
                denominators,
                out=np.zeros(len(matrix), dtype=np.float32),
                where=denominators != 0,
            )
            order = np.argsort(-scores, kind="stable")[:top_k]
            results: list[RetrievedChunk] = []
            for index in order:
                score = float(scores[index])
                if score < threshold:
                    continue
                row = selected[int(index)]
                results.append(
                    RetrievedChunk(
                        id=row["id"],
                        document_id=row["document_id"],
                        document_name=row["filename"],
                        chunk_index=row["chunk_index"],
                        text=row["chunk_text"],
                        character_count=row["character_count"],
                        similarity=score,
                    )
                )
            return results

    @staticmethod
    def _normalize_query(query: str) -> str:
        query = re.sub(r"\bcancelation\b", "cancellation", query, flags=re.IGNORECASE)
        query = re.sub(
            r"^\s*(?:please\s+)?tell\s+me\s+about\s+",
            "",
            query,
            flags=re.IGNORECASE,
        )
        if re.search(r"\b(cancellation|cancel|refund)\b", query, flags=re.IGNORECASE):
            query += " booking confirmed deposit refund pickup 24 hours"
        return query.strip()

