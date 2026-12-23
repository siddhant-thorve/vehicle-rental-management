from typing import Literal, Optional

from pydantic import BaseModel, Field


RetrievalMode = Literal["document", "live", "hybrid", "automatic"]
DocumentScope = Literal["private", "branch", "shared"]
ChatIntent = Literal["general", "document", "database", "hybrid", "out_of_scope"]


class ConversationTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ChatIntentResult(BaseModel):
    intent: ChatIntent
    standalone_question: str = Field(min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    mode: RetrievalMode = "automatic"
    top_k: int = Field(default=5, ge=1, le=20)
    similarity_threshold: float = Field(default=0.2, ge=0.0, le=1.0)
    document_ids: Optional[list[str]] = Field(default=None, max_length=100)
    history: list[ConversationTurn] = Field(default_factory=list, max_length=10)


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    similarity_threshold: float = Field(default=0.2, ge=0.0, le=1.0)
    document_ids: Optional[list[str]] = Field(default=None, max_length=100)


class ChunkingSettings(BaseModel):
    chunk_size: int = Field(ge=200, le=3000)
    chunk_overlap: int = Field(ge=0, le=1000)


class ChatSource(BaseModel):
    type: Literal["document", "live_api"]
    name: str
    reference: str
    similarity: Optional[float] = None
    preview: Optional[str] = None


class ChunkingSettings(BaseModel):
    chunk_size: int = Field(ge=200, le=3000)
    chunk_overlap: int = Field(ge=0, le=1000)

