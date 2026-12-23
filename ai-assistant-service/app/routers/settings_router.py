from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.config import DEFAULT_CHUNK_OVERLAP, DEFAULT_CHUNK_SIZE
from app.core.security import get_current_user, require_admin
from app.schemas import ChunkingSettings
from app.vector_store.models import UserContext


router = APIRouter(prefix="/api/ai", tags=["Settings"])


@router.get("/settings")
def get_settings(
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    store = request.app.state.store
    return {
        "chunk_size": store.get_setting("chunk_size", DEFAULT_CHUNK_SIZE),
        "chunk_overlap": store.get_setting("chunk_overlap", DEFAULT_CHUNK_OVERLAP),
        "default_top_k": 5,
        "default_similarity_threshold": 0.2,
    }


@router.put("/settings")
def update_settings(
    body: ChunkingSettings,
    request: Request,
    admin: Annotated[UserContext, Depends(require_admin)],
):
    if body.chunk_overlap >= body.chunk_size:
        raise HTTPException(
            status_code=422,
            detail="Chunk overlap must be smaller than chunk size",
        )
    store = request.app.state.store
    store.set_setting("chunk_size", body.chunk_size)
    store.set_setting("chunk_overlap", body.chunk_overlap)
    return {
        "chunk_size": body.chunk_size,
        "chunk_overlap": body.chunk_overlap,
        "reindex_required": True,
    }

