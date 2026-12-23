import asyncio
import hashlib
from io import BytesIO
from pathlib import Path
import re

import numpy as np
import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile
from docx import Document as WordDocument

import app.services.document_service as document_service_module
from app.core.config import CAPGEMINI_EMBEDDING_DIMENSION
from app.rag.retriever import Retriever
from app.services.document_service import DocumentService
from app.rag.embeddings import EmbeddingIndex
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


def test_txt_upload_duplicate_reindex_and_delete(tmp_path, monkeypatch):
    documents_dir = tmp_path / "documents"
    monkeypatch.setattr(document_service_module, "DOCUMENTS_DIR", documents_dir)
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    index = _index(store)
    service = DocumentService(store, index)
    user = UserContext(id=4, email="customer@example.test", role="CUSTOMER")

    upload = UploadFile(
        filename="rental-policy.txt",
        file=BytesIO(b"Rental cancellation policy allows a full refund before pickup."),
    )
    result = asyncio.run(service.upload(upload, user, "private"))
    assert result["status"] == "indexed"
    assert result["total_chunks"] == 1
    assert list(documents_dir.glob("*.txt"))

    duplicate = UploadFile(
        filename="copy.txt",
        file=BytesIO(b"Rental cancellation policy allows a full refund before pickup."),
    )
    assert asyncio.run(service.upload(duplicate, user, "private"))["status"] == "duplicate"

    store.set_setting("chunk_size", 25)
    store.set_setting("chunk_overlap", 5)
    reindexed = service.reindex(result["document_id"], user)
    assert reindexed["total_chunks"] > 1

    assert service.delete(result["document_id"], user)
    assert store.list_documents(user) == []
    assert list(documents_dir.iterdir()) == []


def test_customer_cannot_publish_shared_documents(tmp_path, monkeypatch):
    monkeypatch.setattr(document_service_module, "DOCUMENTS_DIR", tmp_path / "documents")
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    service = DocumentService(store, _index(store))
    user = UserContext(id=4, email="customer@example.test", role="CUSTOMER")
    upload = UploadFile(filename="policy.txt", file=BytesIO(b"Some valid policy text."))

    with pytest.raises(HTTPException) as error:
        asyncio.run(service.upload(upload, user, "shared"))

    assert error.value.status_code == 403


def test_markdown_is_extracted_as_utf8_text():
    text, file_type = DocumentService._extract(
        "README.md", b"# Rental system\nThis is project context."
    )

    assert file_type == "md"
    assert text.startswith("# Rental system")


def test_common_project_document_formats_extract_text():
    cases = [
        ("rows.csv", b"name,status\nCar A,AVAILABLE", "Car A"),
        ("data.json", b'{"status": "AVAILABLE"}', "AVAILABLE"),
        ("page.html", b"<html><body><h1>Rental guide</h1></body></html>", "Rental guide"),
        ("data.xml", b"<root><status>AVAILABLE</status></root>", "AVAILABLE"),
    ]
    for filename, data, expected in cases:
        text, _ = DocumentService._extract(filename, data)
        assert expected in text

    document = WordDocument()
    document.add_paragraph("DOCX rental guide")
    file_data = BytesIO()
    document.save(file_data)
    text, file_type = DocumentService._extract("guide.docx", file_data.getvalue())

    assert file_type == "docx"
    assert "DOCX rental guide" in text


def test_project_readme_can_be_indexed_for_shared_rag(tmp_path, monkeypatch):
    monkeypatch.setattr(document_service_module, "DOCUMENTS_DIR", tmp_path / "documents")
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    index = _index(store)
    service = DocumentService(store, index)
    readme = Path(__file__).resolve().parents[1] / "README.md"
    upload = UploadFile(filename="README.md", file=BytesIO(readme.read_bytes()))
    admin = UserContext(id=1, email="admin@example.test", role="ADMIN")
    customer = UserContext(id=2, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(service.upload(upload, admin, "shared"))
    sources = Retriever(store, index).search(
        "How are documents split and converted into vectors?",
        customer,
        top_k=20,
        threshold=0.0,
    )

    assert result["status"] == "indexed"
    assert any("embedding" in source.text.casefold() for source in sources)


def test_project_documents_sync_add_update_delete_and_persist(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    project_root.mkdir()
    project_readme = project_root / "README.md"
    project_readme.write_text(
        "Fleet service listens on port eight thousand two.\n"
        "| **ADMIN** | `admin@example.test` | `DemoPassword123` | Test account |",
        encoding="utf-8",
    )
    project_documents = project_root / "documents"
    project_documents.mkdir()
    policy_path = project_documents / "policy.txt"
    policy_path.write_text("The original rental policy.", encoding="utf-8")
    monkeypatch.setattr(document_service_module, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(document_service_module, "PROJECT_README_PATH", project_readme)
    monkeypatch.setattr(
        document_service_module, "PROJECT_DOCUMENTS_DIR", project_documents
    )

    database_path = tmp_path / "rag.db"
    store = SQLiteStore(database_path)
    store.initialize()
    index = _index(store)
    service = DocumentService(store, index)
    customer = UserContext(id=9, email="customer@example.test", role="CUSTOMER")

    assert service.sync_project_documents(force_rebuild=True) == {
        "updated": 2,
        "removed": 0,
        "skipped": 0,
    }
    initial = store.list_documents(customer)
    assert {item["filename"] for item in initial} == {"README.md", "documents/policy.txt"}
    project_readme_doc = next(
        item for item in initial if item["filename"] == "README.md"
    )
    stored_readme = store.visible_document(customer, project_readme_doc["id"])
    assert "DemoPassword123" not in stored_readme["extracted_text"]
    assert "[REDACTED]" in stored_readme["extracted_text"]
    assert service.sync_project_documents() == {
        "updated": 0,
        "removed": 0,
        "skipped": 0,
    }

    policy_path.write_text("The updated rental policy.", encoding="utf-8")
    assert service.sync_project_documents()["updated"] == 1
    assert store.visible_document(customer, next(
        item["id"] for item in initial if item["filename"] == "documents/policy.txt"
    ))["extracted_text"] == "The updated rental policy."

    policy_path.unlink()
    result = service.sync_project_documents()
    assert result["removed"] == 1
    assert len(store.list_documents(customer)) == 1

    restarted_store = SQLiteStore(database_path)
    restarted_store.initialize()
    restarted_index = _index(restarted_store)
    restarted_index.rebuild()
    restored = Retriever(restarted_store, restarted_index).search(
        "Fleet service port", customer, top_k=5, threshold=0.0
    )
    assert restored
    assert "eight thousand two" in restored[0].text


def test_project_document_folder_sets_role_access_scope(tmp_path, monkeypatch):
    project_root = tmp_path / "project"
    project_documents = project_root / "documents"
    project_root.mkdir()
    project_documents.mkdir()
    project_readme = project_root / "README.md"
    project_readme.write_text("General system overview.", encoding="utf-8")
    role_docs = {
        "customer": "Customer booking guidance.",
        "branch_staff": "Staff branch guidance.",
        "admin": "Administrator management guidance.",
        "shared": "General rental guidance.",
    }
    for role, text in role_docs.items():
        role_dir = project_documents / role
        role_dir.mkdir()
        (role_dir / "guide.txt").write_text(text, encoding="utf-8")

    monkeypatch.setattr(document_service_module, "PROJECT_ROOT", project_root)
    monkeypatch.setattr(document_service_module, "PROJECT_README_PATH", project_readme)
    monkeypatch.setattr(
        document_service_module, "PROJECT_DOCUMENTS_DIR", project_documents
    )
    store = SQLiteStore(tmp_path / "rag.db")
    store.initialize()
    service = DocumentService(store, _index(store))

    result = service.sync_project_documents(force_rebuild=True)

    assert result["updated"] == 5
    scopes = {
        item["filename"]: item["access_scope"]
        for item in store.list_documents(
            UserContext(id=1, email="admin@example.test", role="ADMIN")
        )
    }
    assert scopes["documents/customer/guide.txt"] == "role:customer"
    assert scopes["documents/branch_staff/guide.txt"] == "role:branch_staff"
    assert scopes["documents/admin/guide.txt"] == "role:admin"
    assert scopes["documents/shared/guide.txt"] == "shared"
