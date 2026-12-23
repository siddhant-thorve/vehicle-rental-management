from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile

from app.core.security import get_current_user, require_admin
from app.schemas import DocumentScope
from app.vector_store.models import UserContext


router = APIRouter(prefix="/api/ai", tags=["Documents"])


def _services(request: Request):
    return request.app.state.store, request.app.state.document_service


def _chunk_response(chunk: dict) -> dict:
    result = dict(chunk)
    embedding = result.pop("embedding", None)
    result["embedding_status"] = "indexed" if embedding is not None else "not indexed"
    return result


@router.post("/upload")
async def upload_documents(
    request: Request,
    files: Annotated[list[UploadFile], File()],
    user: Annotated[UserContext, Depends(get_current_user)],
    access_scope: DocumentScope = Query("private"),
    branch_id: Optional[int] = Query(None, ge=1),
):
    _, service = _services(request)
    results = []
    for upload in files:
        try:
            results.append(
                await service.upload(upload, user, access_scope, branch_id)
            )
        except HTTPException as exc:
            results.append(
                {
                    "status": "failed",
                    "filename": upload.filename,
                    "error": exc.detail,
                }
            )
        finally:
            await upload.close()
    return {"results": results}


@router.get("/documents")
def list_documents(
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    store, _ = _services(request)
    return {"documents": store.list_documents(user)}


@router.get("/documents/{document_id}")
def get_document(
    document_id: str,
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    store, _ = _services(request)
    document = store.visible_document(user, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    for field in ("extracted_text", "stored_path", "file_hash", "owner_user_id"):
        document.pop(field, None)
    return document


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: str,
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    _, service = _services(request)
    service.delete(document_id, user)
    return {"document_id": document_id, "status": "deleted"}


@router.post("/documents/{document_id}/reindex")
def reindex_document(
    document_id: str,
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    _, service = _services(request)
    return service.reindex(document_id, user)


@router.delete("/documents")
def clear_documents(
    request: Request,
    admin: Annotated[UserContext, Depends(require_admin)],
):
    _, service = _services(request)
    return service.clear()


@router.get("/chunks")
def list_chunks(
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
    document_id: Optional[str] = None,
    search: Optional[str] = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    store, _ = _services(request)
    chunks = store.visible_chunks(
        user,
        document_ids=[document_id] if document_id else None,
        search=search,
        limit=limit,
        offset=offset,
    )
    return {
        "chunks": [_chunk_response(chunk) for chunk in chunks],
        "limit": limit,
        "offset": offset,
    }


@router.get("/chunks/{chunk_id}")
def get_chunk(
    chunk_id: str,
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    store, _ = _services(request)
    chunk = store.visible_chunk(user, chunk_id)
    if chunk is None:
        raise HTTPException(status_code=404, detail="Chunk not found")
    return _chunk_response(chunk)


@router.get("/documents/{document_id}/chunks")
def list_document_chunks(
    document_id: str,
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    store, _ = _services(request)
    document = store.visible_document(user, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    chunks = store.visible_chunks(
        user, document_ids=[document_id], limit=limit, offset=offset
    )
    return {
        "chunks": [_chunk_response(chunk) for chunk in chunks],
        "limit": limit,
        "offset": offset,
    }

