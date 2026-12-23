from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class UserContext:
    id: int
    email: str
    role: str
    branch_id: Optional[int] = None


@dataclass(frozen=True)
class Chunk:
    id: str
    document_id: str
    document_name: str
    chunk_index: int
    text: str
    character_count: int
    embedding: Optional[bytes] = None


@dataclass(frozen=True)
class RetrievedChunk:
    id: str
    document_id: str
    document_name: str
    chunk_index: int
    text: str
    character_count: int
    similarity: float

