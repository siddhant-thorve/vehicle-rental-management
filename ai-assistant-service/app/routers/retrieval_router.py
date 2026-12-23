from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.security import get_current_user
from app.schemas import RetrieveRequest
from app.vector_store.models import UserContext


router = APIRouter(prefix="/api/ai", tags=["Retrieval"])


@router.post("/retrieve")
def retrieve(
    body: RetrieveRequest,
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    results = request.app.state.retriever.search(
        query=body.query,
        user=user,
        top_k=body.top_k,
        threshold=body.similarity_threshold,
        document_ids=body.document_ids,
    )
    return {"query": body.query, "results": [item.__dict__ for item in results]}


@router.get("/statistics")
def statistics(
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
):
    return request.app.state.store.statistics(user)


@router.get("/session")
def session_info(user: Annotated[UserContext, Depends(get_current_user)]):
    return {
        "user_id": user.id,
        "role": user.role,
        "branch_id": user.branch_id,
    }


