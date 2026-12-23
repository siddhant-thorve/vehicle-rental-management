from datetime import datetime, timezone
import hashlib
import re

import numpy as np
import pytest

from app.core.config import CAPGEMINI_EMBEDDING_DIMENSION
from app.rag.chunking import split_text
from app.rag.embeddings import EmbeddingIndex
from app.rag.retriever import Retriever
from app.vector_store.models import UserContext
from app.vector_store.sqlite_store import SQLiteStore


def _test_embedding(text: str) -> np.ndarray:
    vector = np.zeros(CAPGEMINI_EMBEDDING_DIMENSION, dtype=np.float32)
    for token in re.findall(r"\w+", text.lower()):
        offset = int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big")
        vector[offset % vector.size] += 1
    norm = np.linalg.norm(vector)
    return vector / norm if norm else vector


def _index(store: SQLiteStore) -> EmbeddingIndex:
    return EmbeddingIndex(store, embed_text=_test_embedding)


def _add_document(
    store: SQLiteStore,
    doc_id: str,
    owner_id: int,
    scope: str,
    text: str,
    branch_id: int | None = None,
):
    now = datetime.now(timezone.utc).isoformat()
    store.add_document(
        {
            "id": doc_id,
            "filename": f"{doc_id}.txt",
            "file_type": "txt",
            "file_hash": f"hash-{doc_id}",
            "file_size": len(text),
            "extracted_text": text,
            "stored_path": f"{doc_id}.txt",
            "uploaded_at": now,
            "owner_user_id": owner_id,
            "branch_id": branch_id if scope == "branch" else None,
            "access_scope": scope,
        },
        [
            {
                "id": f"chunk-{doc_id}",
                "index": 0,
                "text": text,
                "character_count": len(text),
            }
        ],
    )


def test_chunking_overlap_and_validation():
    chunks = split_text("abcdefghij", chunk_size=6, chunk_overlap=2)
    assert [item.text for item in chunks] == ["abcdef", "efghij"]
    with pytest.raises(ValueError):
        split_text("text", chunk_size=5, chunk_overlap=5)


def test_retrieval_only_returns_authorized_documents(tmp_path):
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    _add_document(
        store,
        "owner-a",
        owner_id=1,
        scope="private",
        text="confidential customer booking details",
    )
    _add_document(
        store,
        "shared",
        owner_id=3,
        scope="shared",
        text="general vehicle rental policy",
    )
    index = _index(store)
    index.rebuild()
    retriever = Retriever(store, index)

    customer = UserContext(id=2, email="customer@example.test", role="CUSTOMER")
    results = retriever.search(
        "customer booking details", customer, top_k=5, threshold=0.0
    )

    assert all(result.document_id != "owner-a" for result in results)
    assert retriever.search(
        "general vehicle rental policy", customer, top_k=5, threshold=0.0
    )[0].document_id == "shared"


def test_branch_staff_only_sees_their_branch(tmp_path):
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    _add_document(
        store,
        "branch-ten",
        owner_id=1,
        scope="branch",
        text="branch ten process",
        branch_id=10,
    )
    _add_document(
        store,
        "branch-twenty",
        owner_id=2,
        scope="branch",
        text="branch twenty process",
        branch_id=20,
    )
    index = _index(store)
    index.rebuild()
    retriever = Retriever(store, index)
    staff = UserContext(
        id=9, email="staff@example.test", role="BRANCH_STAFF", branch_id=10
    )

    results = retriever.search(
        "branch process", staff, top_k=10, threshold=0.0
    )

    assert {result.document_id for result in results} == {"branch-ten"}


def test_role_scoped_project_documents_are_not_cross_retrieved(tmp_path):
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    _add_document(store, "public", owner_id=0, scope="shared", text="general rental guide")
    _add_document(
        store,
        "customer-guide",
        owner_id=0,
        scope="role:customer",
        text="customer cancellation instructions",
    )
    _add_document(
        store,
        "staff-guide",
        owner_id=0,
        scope="role:branch_staff",
        text="branch staff operating procedures",
    )
    _add_document(
        store,
        "admin-guide",
        owner_id=0,
        scope="role:admin",
        text="administrator tariff management procedures",
    )
    index = _index(store)
    index.rebuild()
    retriever = Retriever(store, index)
    customer = UserContext(id=4, email="customer@example.test", role="CUSTOMER")
    staff = UserContext(
        id=5, email="staff@example.test", role="BRANCH_STAFF", branch_id=10
    )
    admin = UserContext(id=6, email="admin@example.test", role="ADMIN")

    def visible_ids(user):
        return {
            chunk.document_id
            for chunk in retriever.search(
                "rental guide cancellation operating tariff procedures",
                user,
                top_k=10,
                threshold=0.0,
            )
        }

    assert visible_ids(customer) == {"public", "customer-guide"}
    assert visible_ids(staff) == {"public", "staff-guide"}
    assert visible_ids(admin) == {
        "public",
        "customer-guide",
        "staff-guide",
        "admin-guide",
    }


def test_customer_can_retrieve_cancellation_policy_with_natural_query(tmp_path):
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    now = datetime.now(timezone.utc).isoformat()
    store.add_document(
        {
            "id": "cancellation-policy",
            "filename": "rental_cancellation_policy.md",
            "file_type": "md",
            "file_hash": "hash-cancellation-policy",
            "file_size": 100,
            "extracted_text": (
                "Booking Cancellation Policy. Customers may cancel only their "
                "own CONFIRMED booking. Deposit refund rules apply before pickup."
            ),
            "stored_path": "rental_cancellation_policy.md",
            "uploaded_at": now,
            "owner_user_id": 0,
            "branch_id": None,
            "access_scope": "shared",
        },
        [
            {
                "id": "cancellation-policy-0",
                "index": 0,
                "text": (
                    "Booking Cancellation Policy. Customers may cancel only "
                    "their own CONFIRMED booking."
                ),
                "character_count": 90,
            },
            {
                "id": "cancellation-policy-1",
                "index": 1,
                "text": (
                    "Deposit refund rules: more than 24 hours before pickup, "
                    "the full deposit is refunded. Within 24 hours, 50 percent "
                    "is refunded."
                ),
                "character_count": 130,
            },
        ],
    )
    index = _index(store)
    index.rebuild()
    retriever = Retriever(store, index)
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    results = retriever.search(
        "tell me about cancelation policy",
        customer,
        top_k=5,
        threshold=0.2,
    )

    assert {result.document_id for result in results} == {"cancellation-policy"}
    assert len(results) == 2

