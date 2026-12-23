import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from app.vector_store.models import Chunk, UserContext


class SQLiteStore:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def connection(self):
        connection = self.connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    extracted_text TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    total_chunks INTEGER NOT NULL DEFAULT 0,
                    indexing_status TEXT NOT NULL,
                    owner_user_id INTEGER NOT NULL,
                    branch_id INTEGER,
                    access_scope TEXT NOT NULL,
                    source_kind TEXT NOT NULL DEFAULT 'upload'
                );
                CREATE INDEX IF NOT EXISTS idx_documents_owner
                    ON documents(owner_user_id);
                CREATE INDEX IF NOT EXISTS idx_documents_scope
                    ON documents(access_scope, branch_id);
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    chunk_text TEXT NOT NULL,
                    character_count INTEGER NOT NULL,
                    embedding BLOB,
                    UNIQUE(document_id, chunk_index)
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_document
                    ON chunks(document_id, chunk_index);
                CREATE TABLE IF NOT EXISTS index_metadata (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    vectorizer_type TEXT NOT NULL,
                    vocabulary_metadata TEXT NOT NULL,
                    idf_metadata TEXT NOT NULL,
                    index_version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(documents)")
            }
            if "source_kind" not in columns:
                connection.execute(
                    "ALTER TABLE documents ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'upload'"
                )

    @staticmethod
    def _visibility(user: UserContext) -> tuple[str, tuple[Any, ...]]:
        if user.role == "ADMIN":
            return "1 = 1", ()
        if user.role == "BRANCH_STAFF":
            return (
                "(access_scope = 'shared' OR owner_user_id = ? OR "
                "(access_scope = 'branch' AND branch_id = ?) OR "
                "access_scope = 'role:branch_staff')",
                (user.id, user.branch_id),
            )
        return (
            "(access_scope = 'shared' OR owner_user_id = ? OR "
            "access_scope = 'role:customer')",
            (user.id,),
        )

    def add_document(self, document: dict[str, Any], chunks: list[dict[str, Any]]) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO documents (
                    id, filename, file_type, file_hash, file_size, extracted_text,
                    stored_path, uploaded_at, total_chunks, indexing_status,
                    owner_user_id, branch_id, access_scope, source_kind
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document["id"],
                    document["filename"],
                    document["file_type"],
                    document["file_hash"],
                    document["file_size"],
                    document["extracted_text"],
                    document["stored_path"],
                    document["uploaded_at"],
                    len(chunks),
                    "indexing",
                    document["owner_user_id"],
                    document["branch_id"],
                    document["access_scope"],
                    document.get("source_kind", "upload"),
                ),
            )
            connection.executemany(
                """
                INSERT INTO chunks (id, document_id, chunk_index, chunk_text, character_count)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        item["id"],
                        document["id"],
                        item["index"],
                        item["text"],
                        item["character_count"],
                    )
                    for item in chunks
                ],
            )

    def delete_document(self, document_id: str) -> Optional[str]:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT stored_path FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
            if row is None:
                return None
            stored_path = str(row["stored_path"])
            connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            return stored_path

    def clear_documents(self) -> list[str]:
        with self.connection() as connection:
            paths = [
                str(row["stored_path"])
                for row in connection.execute(
                    "SELECT stored_path FROM documents WHERE source_kind = 'upload'"
                )
            ]
            connection.execute(
                "DELETE FROM documents WHERE source_kind = 'upload'"
            )
            return paths

    def visible_document(self, user: UserContext, document_id: str) -> Optional[dict[str, Any]]:
        clause, args = self._visibility(user)
        with self.connection() as connection:
            row = connection.execute(
                f"SELECT * FROM documents WHERE id = ? AND ({clause})",
                (document_id, *args),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_documents(self, user: UserContext) -> list[dict[str, Any]]:
        clause, args = self._visibility(user)
        with self.connection() as connection:
            rows = connection.execute(
                f"""
                SELECT id, filename, file_type, file_size, uploaded_at, total_chunks,
                       indexing_status, access_scope, source_kind
                FROM documents WHERE {clause} ORDER BY uploaded_at DESC
                """,
                args,
            ).fetchall()
        return [dict(row) for row in rows]

    def find_duplicate(
        self, user: UserContext, file_hash: str
    ) -> Optional[dict[str, Any]]:
        clause, args = self._visibility(user)
        with self.connection() as connection:
            row = connection.execute(
                f"""
                SELECT id, filename FROM documents
                WHERE file_hash = ? AND ({clause}) LIMIT 1
                """,
                (file_hash, *args),
            ).fetchone()
        return dict(row) if row is not None else None

    def filesystem_documents(self) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT id, stored_path, file_hash, file_size
                FROM documents WHERE source_kind = 'filesystem'
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def sync_filesystem_document(
        self, document: dict[str, Any], chunks: list[dict[str, Any]]
    ) -> bool:
        with self.connection() as connection:
            existing = connection.execute(
                """
                SELECT id, file_hash FROM documents
                WHERE source_kind = 'filesystem' AND stored_path = ?
                """,
                (document["stored_path"],),
            ).fetchone()
            if existing and existing["file_hash"] == document["file_hash"]:
                return False

            document_id = existing["id"] if existing else document["id"]
            values = (
                document["filename"],
                document["file_type"],
                document["file_hash"],
                document["file_size"],
                document["extracted_text"],
                document["stored_path"],
                document["uploaded_at"],
                len(chunks),
                "indexing",
                0,
                None,
                document.get("access_scope", "shared"),
                "filesystem",
            )
            if existing:
                connection.execute(
                    """
                    UPDATE documents SET
                        filename = ?, file_type = ?, file_hash = ?, file_size = ?,
                        extracted_text = ?, stored_path = ?, uploaded_at = ?,
                        total_chunks = ?, indexing_status = ?, owner_user_id = ?,
                        branch_id = ?, access_scope = ?, source_kind = ?
                    WHERE id = ?
                    """,
                    (*values, document_id),
                )
                connection.execute(
                    "DELETE FROM chunks WHERE document_id = ?", (document_id,)
                )
            else:
                connection.execute(
                    """
                    INSERT INTO documents (
                        id, filename, file_type, file_hash, file_size, extracted_text,
                        stored_path, uploaded_at, total_chunks, indexing_status,
                        owner_user_id, branch_id, access_scope, source_kind
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (document_id, *values),
                )
            connection.executemany(
                """
                INSERT INTO chunks (id, document_id, chunk_index, chunk_text, character_count)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        item["id"],
                        document_id,
                        item["index"],
                        item["text"],
                        item["character_count"],
                    )
                    for item in chunks
                ],
            )
            return True

    def remove_missing_filesystem_documents(
        self, active_paths: set[str]
    ) -> int:
        with self.connection() as connection:
            existing = connection.execute(
                "SELECT id, stored_path FROM documents WHERE source_kind = 'filesystem'"
            ).fetchall()
            missing_ids = [
                row["id"] for row in existing if row["stored_path"] not in active_paths
            ]
            connection.executemany(
                "DELETE FROM documents WHERE id = ?",
                [(document_id,) for document_id in missing_ids],
            )
        return len(missing_ids)

    def all_chunks(self) -> list[Chunk]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.document_id, d.filename, c.chunk_index,
                       c.chunk_text, c.character_count, c.embedding
                FROM chunks c JOIN documents d ON d.id = c.document_id
                ORDER BY c.document_id, c.chunk_index
                """
            ).fetchall()
        return [
            Chunk(
                id=row["id"],
                document_id=row["document_id"],
                document_name=row["filename"],
                chunk_index=row["chunk_index"],
                text=row["chunk_text"],
                character_count=row["character_count"],
                embedding=row["embedding"],
            )
            for row in rows
        ]

    def has_unindexed_chunks(self) -> bool:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM chunks WHERE embedding IS NULL LIMIT 1"
            ).fetchone()
        return row is not None

    def replace_embeddings(
        self,
        vectors: dict[str, bytes],
        vectorizer_type: str,
        index_version: int,
        updated_at: str,
    ) -> None:
        with self.connection() as connection:
            connection.execute("UPDATE chunks SET embedding = NULL")
            connection.executemany(
                "UPDATE chunks SET embedding = ? WHERE id = ?",
                [(blob, chunk_id) for chunk_id, blob in vectors.items()],
            )
            connection.execute(
                """
                INSERT INTO index_metadata (
                    id, vectorizer_type, vocabulary_metadata, idf_metadata,
                    index_version, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    vectorizer_type = excluded.vectorizer_type,
                    vocabulary_metadata = excluded.vocabulary_metadata,
                    idf_metadata = excluded.idf_metadata,
                    index_version = excluded.index_version,
                    updated_at = excluded.updated_at
                """,
                (
                    vectorizer_type,
                    "{}",
                    "[]",
                    index_version,
                    updated_at,
                ),
            )
            connection.execute(
                "UPDATE documents SET indexing_status = 'indexed'"
            )

    def visible_chunks(
        self,
        user: UserContext,
        document_ids: Optional[list[str]] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clause, args = self._visibility(user)
        conditions = [clause]
        params: list[Any] = list(args)
        if document_ids:
            placeholders = ",".join("?" for _ in document_ids)
            conditions.append(f"d.id IN ({placeholders})")
            params.extend(document_ids)
        if search:
            conditions.append("c.chunk_text LIKE ?")
            params.append(f"%{search}%")
        params.extend((limit, offset))
        with self.connection() as connection:
            rows = connection.execute(
                f"""
                SELECT c.id, c.document_id, d.filename, c.chunk_index,
                       c.chunk_text, c.character_count, c.embedding
                FROM chunks c JOIN documents d ON d.id = c.document_id
                WHERE {' AND '.join(conditions)}
                ORDER BY d.filename, c.chunk_index
                LIMIT ? OFFSET ?
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def visible_chunk(self, user: UserContext, chunk_id: str) -> Optional[dict[str, Any]]:
        clause, args = self._visibility(user)
        with self.connection() as connection:
            row = connection.execute(
                f"""
                SELECT c.id, c.document_id, d.filename, c.chunk_index,
                       c.chunk_text, c.character_count, c.embedding
                FROM chunks c JOIN documents d ON d.id = c.document_id
                WHERE c.id = ? AND ({clause})
                """,
                (chunk_id, *args),
            ).fetchone()
        return dict(row) if row is not None else None

    def rechunk_document(
        self, document_id: str, chunks: list[dict[str, Any]]
    ) -> None:
        with self.connection() as connection:
            connection.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
            connection.executemany(
                """
                INSERT INTO chunks (id, document_id, chunk_index, chunk_text, character_count)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        item["id"],
                        document_id,
                        item["index"],
                        item["text"],
                        item["character_count"],
                    )
                    for item in chunks
                ],
            )
            connection.execute(
                """
                UPDATE documents
                SET total_chunks = ?, indexing_status = 'indexing'
                WHERE id = ?
                """,
                (len(chunks), document_id),
            )

    def index_metadata(self) -> Optional[dict[str, Any]]:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM index_metadata WHERE id = 1"
            ).fetchone()
        return dict(row) if row is not None else None

    def statistics(self, user: UserContext) -> dict[str, Any]:
        clause, args = self._visibility(user)
        with self.connection() as connection:
            row = connection.execute(
                f"""
                SELECT COUNT(DISTINCT d.id) AS documents,
                       COUNT(c.id) AS chunks,
                       SUM(CASE WHEN c.embedding IS NOT NULL THEN 1 ELSE 0 END) AS vectors,
                       AVG(c.character_count) AS average_chunk_size
                FROM documents d LEFT JOIN chunks c ON c.document_id = d.id
                WHERE {clause}
                """,
                args,
            ).fetchone()
        metadata = self.index_metadata()
        return {
            "total_documents": row["documents"] or 0,
            "total_chunks": row["chunks"] or 0,
            "total_vectors": row["vectors"] or 0,
            "average_chunk_size": round(row["average_chunk_size"] or 0, 2),
            "index_version": metadata["index_version"] if metadata else 0,
            "last_indexed_at": metadata["updated_at"] if metadata else None,
        }

    def get_setting(self, key: str, default: Any) -> Any:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, json.dumps(value)),
            )

    def health(self) -> bool:
        with self.connection() as connection:
            connection.execute("SELECT 1").fetchone()
        return True

