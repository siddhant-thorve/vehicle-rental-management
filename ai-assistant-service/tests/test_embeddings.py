import numpy as np
import pytest
from fastapi import HTTPException

import app.rag.embeddings as embeddings_module
from app.rag.embeddings import EmbeddingIndex
from app.vector_store.sqlite_store import SQLiteStore


def _add_chunk(store: SQLiteStore) -> None:
    store.add_document(
        {
            "id": "policy",
            "filename": "policy.txt",
            "file_type": "txt",
            "file_hash": "policy-hash",
            "file_size": 20,
            "extracted_text": "Rental policy content",
            "stored_path": "policy.txt",
            "uploaded_at": "2026-12-23T00:00:00+00:00",
            "owner_user_id": 1,
            "branch_id": None,
            "access_scope": "shared",
        },
        [
            {
                "id": "policy-0",
                "index": 0,
                "text": "Rental policy content",
                "character_count": 21,
            }
        ],
    )


def test_embedding_request_uses_capgemini_endpoint_contract(monkeypatch, tmp_path):
    monkeypatch.setattr(embeddings_module, "CAPGEMINI_EMBEDDING_DIMENSION", 1024)

    class Response:
        status_code = 200
        is_error = False

        @staticmethod
        def json():
            return {"ok": True, "data": {"embedding": [0.25] * 1024}}

    class Client:
        def __init__(self, timeout):
            assert timeout == 45.0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, json, headers):
            assert url == "https://example.test/v1/embeddings"
            assert json == {
                "model": "amazon.titan-embed-text-v2:0",
                "input": "rental policy",
                "dimension": 1024,
            }
            assert headers == {
                "Authorization": "Bearer test-key",
                "Content-Type": "application/json",
            }
            return Response()

    monkeypatch.setattr(embeddings_module, "CAPGEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        embeddings_module, "CAPGEMINI_EMBEDDINGS_URL", "https://example.test/v1/embeddings"
    )
    monkeypatch.setattr(
        embeddings_module,
        "CAPGEMINI_EMBEDDING_MODEL",
        "amazon.titan-embed-text-v2:0",
    )
    monkeypatch.setattr(embeddings_module.httpx, "Client", Client)

    index = EmbeddingIndex(
        SQLiteStore(tmp_path / "unused.db"),
        embed_text=lambda _text: np.zeros(1024, dtype=np.float32),
    )

    assert index._request_embedding("rental policy") == [0.25] * 1024


def test_rebuild_reuses_matching_vectors_and_migrates_old_index(tmp_path):
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    _add_chunk(store)
    calls = []

    def embed(text):
        calls.append(text)
        return np.ones(embeddings_module.CAPGEMINI_EMBEDDING_DIMENSION, dtype=np.float32)

    index = EmbeddingIndex(store, embed_text=embed)
    index.rebuild()
    assert calls == ["Rental policy content"]

    restarted_index = EmbeddingIndex(
        store,
        embed_text=lambda _text: pytest.fail("matching vector should be reused"),
    )
    restarted_index.rebuild()
    assert restarted_index.ready

    with store.connection() as connection:
        connection.execute(
            "UPDATE index_metadata SET vectorizer_type = ? WHERE id = 1",
            ("sklearn.TfidfVectorizer",),
        )

    migrated_index = EmbeddingIndex(store, embed_text=embed)
    migrated_index.rebuild()
    assert calls == ["Rental policy content", "Rental policy content"]
    assert store.index_metadata()["vectorizer_type"] == migrated_index.vectorizer_type


def test_embedding_dimension_is_validated(tmp_path):
    index = EmbeddingIndex(
        SQLiteStore(tmp_path / "unused.db"),
        embed_text=lambda _text: [0.0],
    )

    with pytest.raises(HTTPException) as error:
        index._validated_vector([0.0])
    assert error.value.status_code == 502
    assert "invalid dimension" in error.value.detail
