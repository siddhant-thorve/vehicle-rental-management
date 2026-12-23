import asyncio
import re
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.core.security import get_access_token, get_current_user
from app.schemas import ChatRequest
from app.vector_store.models import UserContext


router = APIRouter(prefix="/api/ai", tags=["Chat"])
NO_RELEVANT_DOCUMENTS = (
    "I couldn't find that information in the available rental documents."
)
UNSUPPORTED_LIVE_QUESTION = (
    "I can't retrieve that live information through the connected rental "
    "services. Please contact the relevant service or authorized support staff."
)
OUT_OF_SCOPE_ANSWER = (
    "I can help with vehicle rental questions and greetings, but not programming "
    "or unrelated requests."
)
PROGRAMMING_REQUEST_PATTERN = re.compile(
    r"\b(?:programming|programmer|coding|python|javascript|typescript|java|"
    r"c\+\+|c#|ruby|iterator|iterators)\b|"
    r"\b(?:code|program|script|function|class)\s+"
    r"(?:example|examples|snippet|snippets|sample|samples)\b|"
    r"\b(?:write|create|generate|show|give|provide|debug|fix|build)\b"
    r".{0,40}\b(?:code|program|script|function|class|iterator)\b",
    re.IGNORECASE,
)
NON_ANSWER_MARKERS = {"action", "analysis", "final"}
DOCUMENT_FALLBACK_MIN_SIMILARITY = 0.3


def _live_source_name(source: str) -> str:
    names = {
        "booking-service": "Booking Service",
        "catalog-service": "Catalog Service",
        "fleet-service": "Fleet Service",
        "rental-operations-service": "Rental Operations Service",
    }
    source_names = []
    for source_part in source.split("+"):
        service = source_part.strip().partition(":")[0]
        name = names.get(service, "Rental system")
        if name not in source_names:
            source_names.append(name)
    return " and ".join(source_names)


def _role_answer(question: str, user: UserContext) -> str | None:
    text = question.casefold()
    asks_about_access = any(
        phrase in text
        for phrase in (
            "my role",
            "my permission",
            "my access",
            "what can i do",
            "what am i allowed",
        )
    )
    if not asks_about_access:
        return None

    if user.role == "BRANCH_STAFF":
        answer = (
            "You are signed in as branch staff. You can access shared and "
            "branch-staff guides, your own private uploads, and branch-scoped "
            "documents for your assigned branch. Live vehicle and booking access "
            "is limited to your assigned branch. You cannot access other "
            "branches' data or admin-only documents. The chatbot can explain "
            "pickup and return steps, but it does not perform those actions."
        )
        if user.branch_id is not None:
            answer += f" Your assigned branch ID is {user.branch_id}."
        return answer
    if user.role == "CUSTOMER":
        return (
            "You are signed in as a customer. You can ask about shared rental "
            "information and your own booking data, but not another customer's "
            "private information."
        )
    if user.role == "ADMIN":
        return (
            "You are signed in as an administrator. You can access admin and "
            "shared project information and authorized admin reports. The "
            "chatbot does not itself change tariffs or perform rental operations."
        )
    return None


def _is_non_answer(answer: str) -> bool:
    normalized = answer.strip().strip("\"'`.,:;!? \t\r\n").casefold()
    return normalized in NON_ANSWER_MARKERS


def _history_dicts(body: ChatRequest) -> list[dict[str, str]]:
    return [turn.model_dump() for turn in body.history]


def _unsupported_live_response(mode: str) -> dict:
    return {
        "answer": UNSUPPORTED_LIVE_QUESTION,
        "mode": mode,
        "sources": [],
        "live_source": None,
    }


def _out_of_scope_response() -> dict:
    return {
        "answer": OUT_OF_SCOPE_ANSWER,
        "mode": "out_of_scope",
        "sources": [],
        "live_source": None,
    }


@router.post("/chat")
async def chat(
    body: ChatRequest,
    request: Request,
    user: Annotated[UserContext, Depends(get_current_user)],
    token: Annotated[str, Depends(get_access_token)],
):
    database_assistant = request.app.state.database_assistant
    ai_service = request.app.state.ai_service
    history = _history_dicts(body)
    mode = body.mode
    question = body.question
    if PROGRAMMING_REQUEST_PATTERN.search(question):
        return _out_of_scope_response()

    intent = await ai_service.classify_intent(question, history)
    if intent.intent == "out_of_scope":
        return _out_of_scope_response()
    question = intent.standalone_question

    identity_answer = _role_answer(body.question, user)
    if identity_answer is not None:
        return {
            "answer": identity_answer,
            "mode": "identity",
            "sources": [],
            "live_source": None,
        }

    if intent.intent == "general":
        answer = await ai_service.answer(
            body.question, [], None, history=history, general=True
        )
        return {
            "answer": answer,
            "mode": "conversation",
            "sources": [],
            "live_source": None,
        }

    if mode == "automatic":
        if intent.intent == "database":
            mode = "live"
        elif intent.intent == "hybrid":
            mode = "hybrid"
        else:
            mode = "document"

    live_context = None
    if mode in {"live", "hybrid"}:
        if database_assistant.supports(question):
            live_context = await database_assistant.context(question, user, token)
        elif mode == "live":
            return _unsupported_live_response(mode)
        if mode == "live" and live_context is None:
            return _unsupported_live_response(mode)

    document_results = []
    if mode in {"document", "hybrid"}:
        document_results = await asyncio.to_thread(
            request.app.state.retriever.search,
            query=question,
            user=user,
            top_k=body.top_k,
            threshold=body.similarity_threshold,
            document_ids=body.document_ids,
        )

    if mode == "document" and not document_results:
        return {
            "answer": NO_RELEVANT_DOCUMENTS,
            "mode": mode,
            "sources": [],
            "live_source": None,
        }
    if mode == "hybrid" and not document_results and live_context is None:
        return {
            "answer": (
                f"{NO_RELEVANT_DOCUMENTS} {UNSUPPORTED_LIVE_QUESTION}"
            ),
            "mode": mode,
            "sources": [],
            "live_source": None,
        }

    direct_answer = (
        live_context.get("direct_answer")
        if live_context is not None
        else None
    )
    if (
        isinstance(direct_answer, str)
        and direct_answer.strip()
        and mode != "hybrid"
    ):
        answer = direct_answer
    else:
        answer = await request.app.state.ai_service.answer(
            question,
            document_results,
            live_context,
            history=history,
        )
    if _is_non_answer(answer):
        relevant_documents = [
            item
            for item in document_results
            if item.similarity >= DOCUMENT_FALLBACK_MIN_SIMILARITY
        ]
        if relevant_documents:
            best_match = max(relevant_documents, key=lambda item: item.similarity)
            document_results = [best_match]
            answer = (
                f"I found a relevant passage in {best_match.document_name}, but "
                "could not summarize it:\n\n"
                f"{best_match.text}"
            )
        else:
            return {
                "answer": (
                    NO_RELEVANT_DOCUMENTS
                    if mode == "document"
                    else "I could not generate a reliable answer from the authorized sources."
                ),
                "mode": mode,
                "sources": [],
                "live_source": None,
            }
    return {
        "answer": answer,
        "mode": mode,
        "sources": [
            {
                "type": "document",
                "name": item.document_name,
                "reference": item.id,
                "similarity": item.similarity,
                "preview": item.text[:300],
            }
            for item in document_results
        ],
        "live_source": (
            {
                "type": "live_api",
                "name": _live_source_name(live_context["source"]),
            }
            if live_context is not None
            else None
        ),
    }

