import asyncio
import csv
import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import xml.etree.ElementTree as ET

from fastapi import HTTPException, UploadFile, status
from pypdf import PdfReader
from docx import Document as WordDocument

from app.core.config import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    DOCUMENTS_DIR,
    MAX_UPLOAD_SIZE_BYTES,
    PROJECT_DOCUMENTS_DIR,
    PROJECT_README_PATH,
    PROJECT_ROOT,
)
from app.rag.chunking import split_text
from app.rag.embeddings import EmbeddingIndex
from app.vector_store.models import UserContext
from app.vector_store.sqlite_store import SQLiteStore


logger = logging.getLogger(__name__)
ALLOWED_SCOPES = {"private", "branch", "shared"}
SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".docx", ".csv", ".json", ".html", ".htm", ".xml"}
CREDENTIAL_TABLE_ROW = re.compile(
    r"^(\s*\|\s*\*\*(?:ADMIN|BRANCH_STAFF|CUSTOMER)\b[^|]*\|\s*`[^`]+`\s*\|)"
    r"\s*`[^`]+`(\s*\|.*)$",
    re.IGNORECASE,
)


class _HTMLTextParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = data.strip()
        if value:
            self.parts.append(value)


class DocumentService:
    def __init__(self, store: SQLiteStore, index: EmbeddingIndex):
        self.store = store
        self.index = index
        DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _extract(filename: str, data: bytes) -> tuple[str, str]:
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Unsupported document format",
            )
        if suffix in {".txt", ".md", ".csv", ".json", ".html", ".htm", ".xml"}:
            try:
                decoded = data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Text document formats must use UTF-8 encoding",
                ) from exc
            if suffix in {".txt", ".md"}:
                text = decoded
            elif suffix == ".csv":
                try:
                    rows = list(csv.reader(decoded.splitlines()))
                except csv.Error as exc:
                    raise HTTPException(
                        status_code=422, detail="The CSV file could not be read"
                    ) from exc
                text = "\n".join(" | ".join(row) for row in rows)
            elif suffix == ".json":
                try:
                    text = json.dumps(json.loads(decoded), ensure_ascii=False, indent=2)
                except json.JSONDecodeError as exc:
                    raise HTTPException(
                        status_code=422, detail="The JSON file is invalid"
                    ) from exc
            elif suffix in {".html", ".htm"}:
                parser = _HTMLTextParser()
                parser.feed(decoded)
                parser.close()
                text = "\n".join(parser.parts)
            else:
                try:
                    text = "\n".join(ET.fromstring(decoded).itertext())
                except ET.ParseError as exc:
                    raise HTTPException(
                        status_code=422, detail="The XML file is invalid"
                    ) from exc
            return text, suffix[1:]
        if suffix == ".docx":
            try:
                document = WordDocument(BytesIO(data))
                paragraphs = [paragraph.text for paragraph in document.paragraphs]
                tables = [
                    " | ".join(cell.text for cell in row.cells)
                    for table in document.tables
                    for row in table.rows
                ]
                return "\n".join(paragraphs + tables), "docx"
            except Exception as exc:
                raise HTTPException(
                    status_code=422, detail="The DOCX file could not be read"
                ) from exc

        if not data.startswith(b"%PDF-"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The uploaded file is not a valid PDF",
            )
        try:
            reader = PdfReader(BytesIO(data), strict=False)
            if reader.is_encrypted:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Password-protected PDFs are not supported",
                )
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The PDF could not be read",
            ) from exc
        if not text.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The PDF contains no extractable text",
            )
        return text, "pdf"

    @staticmethod
    def _redact_shared_project_credentials(text: str) -> str:
        lines = []
        for line in text.splitlines():
            if CREDENTIAL_TABLE_ROW.match(line):
                line = CREDENTIAL_TABLE_ROW.sub(r"\1 [REDACTED] \2", line)
            lines.append(line)
        return "\n".join(lines)

    def sync_project_documents(self, force_rebuild: bool = False) -> dict[str, int]:
        with self.index.lock:
            return self._sync_project_documents_locked(force_rebuild)

    def _sync_project_documents_locked(
        self, force_rebuild: bool
    ) -> dict[str, int]:
        PROJECT_DOCUMENTS_DIR.mkdir(parents=True, exist_ok=True)
        candidates: list[Path] = []
        if PROJECT_README_PATH.is_file():
            candidates.append(PROJECT_README_PATH)
        candidates.extend(
            path
            for path in PROJECT_DOCUMENTS_DIR.rglob("*")
            if path.is_file()
        )

        root_docs = PROJECT_DOCUMENTS_DIR.resolve()
        active_paths: set[str] = set()
        updated = 0
        skipped = 0
        existing_by_path = {
            item["stored_path"]: item
            for item in self.store.filesystem_documents()
        }

        for path in candidates:
            resolved_path = path.resolve()
            if path != PROJECT_README_PATH and not resolved_path.is_relative_to(root_docs):
                logger.warning("Skipping project document outside documents folder: %s", path)
                skipped += 1
                continue
            suffix = resolved_path.suffix.lower()
            if suffix not in SUPPORTED_EXTENSIONS:
                logger.info("Skipping unsupported project document format: %s", path)
                skipped += 1
                continue

            source_path = str(resolved_path)
            active_paths.add(source_path)
            try:
                stat = resolved_path.stat()
                previous = existing_by_path.get(source_path)
                if stat.st_size == 0:
                    logger.warning("Skipping empty project document: %s", path)
                    skipped += 1
                    continue
                if stat.st_size > MAX_UPLOAD_SIZE_BYTES:
                    logger.warning(
                        "Skipping project document over configured size limit: %s",
                        path,
                    )
                    skipped += 1
                    continue

                data = resolved_path.read_bytes()
                file_hash = hashlib.sha256(data).hexdigest()
                if previous and previous["file_hash"] == file_hash:
                    continue
                modified_at = datetime.fromtimestamp(
                    stat.st_mtime, timezone.utc
                ).isoformat()
                extracted_text, file_type = self._extract(resolved_path.name, data)
                extracted_text = self._redact_shared_project_credentials(
                    extracted_text
                )
                if not extracted_text.strip():
                    logger.warning("Skipping project document with no extractable text: %s", path)
                    skipped += 1
                    continue
                chunks = split_text(
                    extracted_text,
                    int(self.store.get_setting("chunk_size", DEFAULT_CHUNK_SIZE)),
                    int(
                        self.store.get_setting(
                            "chunk_overlap", DEFAULT_CHUNK_OVERLAP
                        )
                    ),
                )
                if not chunks:
                    logger.warning("Skipping project document with no chunks: %s", path)
                    skipped += 1
                    continue

                try:
                    relative_name = resolved_path.relative_to(PROJECT_ROOT).as_posix()
                except ValueError:
                    relative_name = resolved_path.name
                try:
                    relative_to_docs = resolved_path.relative_to(root_docs)
                except ValueError:
                    audience = ""
                else:
                    audience = (
                        relative_to_docs.parts[0].lower()
                        if len(relative_to_docs.parts) > 1
                        else ""
                    )
                access_scope = {
                    "customer": "role:customer",
                    "branch_staff": "role:branch_staff",
                    "admin": "role:admin",
                }.get(audience, "shared")
                document = {
                    "id": str(uuid.uuid4()),
                    "filename": relative_name,
                    "file_type": file_type,
                    "file_hash": file_hash,
                    "file_size": len(data),
                    "extracted_text": extracted_text,
                    "stored_path": source_path,
                    "uploaded_at": modified_at,
                    "branch_id": None,
                    "access_scope": access_scope,
                }
                changed = self.store.sync_filesystem_document(
                    document,
                    [
                        {
                            "id": str(uuid.uuid4()),
                            "index": chunk.index,
                            "text": chunk.text,
                            "character_count": chunk.character_count,
                        }
                        for chunk in chunks
                    ],
                )
                updated += int(changed)
            except (OSError, HTTPException, ValueError) as exc:
                logger.warning(
                    "Could not sync project document %s: %s",
                    path,
                    getattr(exc, "detail", str(exc)),
                )
                skipped += 1

        removed = self.store.remove_missing_filesystem_documents(active_paths)
        if (
            force_rebuild
            or updated
            or removed
            or self.store.has_unindexed_chunks()
        ):
            self.index.rebuild()
        return {"updated": updated, "removed": removed, "skipped": skipped}

    @staticmethod
    def _validate_scope(
        scope: str, user: UserContext, target_branch_id: int | None
    ) -> None:
        if scope not in ALLOWED_SCOPES:
            raise HTTPException(status_code=422, detail="Invalid document access scope")
        if user.role == "CUSTOMER" and scope != "private":
            raise HTTPException(
                status_code=403,
                detail="Customers may upload private documents only",
            )
        if user.role == "BRANCH_STAFF" and scope == "shared":
            raise HTTPException(
                status_code=403,
                detail="Only admins may publish shared documents",
            )
        if scope == "branch":
            if user.role == "ADMIN" and target_branch_id is None:
                raise HTTPException(
                    status_code=422,
                    detail="Admins must provide a branch ID for branch-scoped documents",
                )
            if user.role != "ADMIN" and target_branch_id is not None:
                raise HTTPException(
                    status_code=403,
                    detail="Only admins may choose a document branch",
                )
        elif target_branch_id is not None:
            raise HTTPException(
                status_code=422,
                detail="A branch ID is valid only for branch-scoped documents",
            )

    async def upload(
        self,
        upload: UploadFile,
        user: UserContext,
        access_scope: str,
        target_branch_id: int | None = None,
    ) -> dict:
        self._validate_scope(access_scope, user, target_branch_id)
        filename = Path(upload.filename or "").name
        if not filename or len(filename) > 255:
            raise HTTPException(status_code=422, detail="A valid filename is required")
        data = await upload.read(MAX_UPLOAD_SIZE_BYTES + 1)
        if not data:
            raise HTTPException(status_code=422, detail="Empty files cannot be indexed")
        if len(data) > MAX_UPLOAD_SIZE_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds the {MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)} MB upload limit",
            )

        extracted_text, file_type = self._extract(filename, data)
        file_hash = hashlib.sha256(data).hexdigest()
        duplicate = self.store.find_duplicate(user, file_hash)
        if duplicate:
            return {
                "status": "duplicate",
                "document_id": duplicate["id"],
                "filename": duplicate["filename"],
            }

        chunk_size = int(
            self.store.get_setting("chunk_size", DEFAULT_CHUNK_SIZE)
        )
        chunk_overlap = int(
            self.store.get_setting("chunk_overlap", DEFAULT_CHUNK_OVERLAP)
        )
        try:
            text_chunks = split_text(extracted_text, chunk_size, chunk_overlap)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not text_chunks:
            raise HTTPException(
                status_code=422,
                detail="No usable text was extracted from the document",
            )

        document_id = str(uuid.uuid4())
        stored_path = DOCUMENTS_DIR / f"{document_id}.{file_type}"
        stored_path.write_bytes(data)
        chunks = [
            {
                "id": str(uuid.uuid4()),
                "index": chunk.index,
                "text": chunk.text,
                "character_count": chunk.character_count,
            }
            for chunk in text_chunks
        ]
        document = {
            "id": document_id,
            "filename": filename,
            "file_type": file_type,
            "file_hash": file_hash,
            "file_size": len(data),
            "extracted_text": extracted_text,
            "stored_path": str(stored_path),
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
            "owner_user_id": user.id,
            "branch_id": (
                target_branch_id if user.role == "ADMIN" else user.branch_id
            )
            if access_scope == "branch"
            else None,
            "access_scope": access_scope,
        }
        try:
            version = await asyncio.to_thread(
                self._store_and_index_document, document, chunks
            )
        except (ValueError, RuntimeError) as exc:
            self.store.delete_document(document_id)
            stored_path.unlink(missing_ok=True)
            logger.warning("Document indexing failed for id=%s", document_id)
            raise HTTPException(
                status_code=422,
                detail=f"Document could not be indexed: {exc}",
            ) from exc
        except Exception:
            self.store.delete_document(document_id)
            stored_path.unlink(missing_ok=True)
            logger.exception("Document storage failed for id=%s", document_id)
            raise
        return {
            "status": "indexed",
            "document_id": document_id,
            "filename": filename,
            "total_chunks": len(chunks),
            "index_version": version,
        }

    def _store_and_index_document(
        self, document: dict, chunks: list[dict]
    ) -> int:
        with self.index.lock:
            self.store.add_document(document, chunks)
            return self.index.rebuild()

    def delete(self, document_id: str, user: UserContext) -> bool:
        document = self.store.visible_document(user, document_id)
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found")
        if document["source_kind"] == "filesystem":
            raise HTTPException(
                status_code=409,
                detail=(
                    "This project document is managed from the repository root. "
                    "Remove it from README.md or the root documents folder instead."
                ),
            )
        with self.index.lock:
            stored_path = self.store.delete_document(document_id)
            self.index.rebuild()
        if stored_path:
            Path(stored_path).unlink(missing_ok=True)
        return True

    def reindex(self, document_id: str, user: UserContext) -> dict:
        document = self.store.visible_document(user, document_id)
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found")
        try:
            text_chunks = split_text(
                document["extracted_text"],
                int(self.store.get_setting("chunk_size", DEFAULT_CHUNK_SIZE)),
                int(self.store.get_setting("chunk_overlap", DEFAULT_CHUNK_OVERLAP)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not text_chunks:
            raise HTTPException(
                status_code=422, detail="Document has no text to reindex"
            )
        chunks = [
            {
                "id": str(uuid.uuid4()),
                "index": chunk.index,
                "text": chunk.text,
                "character_count": chunk.character_count,
            }
            for chunk in text_chunks
        ]
        with self.index.lock:
            self.store.rechunk_document(document_id, chunks)
            version = self.index.rebuild()
        return {
            "document_id": document_id,
            "status": "indexed",
            "total_chunks": len(chunks),
            "index_version": version,
        }

    def clear(self) -> dict:
        with self.index.lock:
            paths = self.store.clear_documents()
            version = self.index.rebuild()
        for path in paths:
            Path(path).unlink(missing_ok=True)
        return {"deleted_documents": len(paths), "index_version": version}

