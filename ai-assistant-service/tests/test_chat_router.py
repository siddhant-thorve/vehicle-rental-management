import asyncio
from types import SimpleNamespace

from fastapi import FastAPI
from jose import jwt
import pytest
from starlette.requests import Request

from app.core import security
from app.routers.chat_router import _live_source_name, chat
from app.schemas import ChatIntentResult, ChatRequest
from app.services.database_assistant import DatabaseAssistant
from app.vector_store.models import UserContext


class EmptyCustomerBookingsRepository:
    async def get_json(self, *args, **kwargs):
        return []


class FleetAssistant:
    @staticmethod
    def supports(question):
        return True

    async def classify_intent(self, question, history):
        return ChatIntentResult(intent="database", standalone_question=question)

    async def context(self, question, user, token):
        return {
            "source": "fleet-service:/vehicles",
            "direct_answer": "There are 2 vehicles at your branch.",
        }


class UnexpectedAIService:
    async def classify_intent(self, question, history):
        return ChatIntentResult(intent="database", standalone_question=question)

    async def answer(self, *args):
        raise AssertionError("Direct live answers should not call the language model")


class NoLiveDataAssistant:
    @staticmethod
    def supports(question):
        return False


class ActionAIService:
    async def classify_intent(self, question, history):
        return ChatIntentResult(intent="document", standalone_question=question)

    async def answer(self, *args, **kwargs):
        return "'action'"


class StaticRetriever:
    def __init__(self, results):
        self.results = results
        self.calls = []

    def search(self, **kwargs):
        self.calls.append(kwargs)
        return self.results


def test_live_chat_returns_direct_vehicle_answer_without_model_call():
    app = FastAPI()
    app.state.database_assistant = FleetAssistant()
    app.state.ai_service = UnexpectedAIService()
    request = Request({"type": "http", "app": app})
    staff = UserContext(
        id=3, email="staff@example.test", role="BRANCH_STAFF", branch_id=4
    )

    result = asyncio.run(
        chat(
            ChatRequest(
                question="How many vehicles are at my branch?",
                mode="automatic",
            ),
            request,
            staff,
            "token",
        )
    )

    assert result["answer"] == "There are 2 vehicles at your branch."
    assert result["live_source"] == {
        "type": "live_api",
        "name": "Fleet Service",
    }


def test_combined_live_answer_names_both_services():
    assert _live_source_name(
        "fleet-service:/vehicles + catalog-service:/tariffs"
    ) == "Fleet Service and Catalog Service"


def test_customer_no_bookings_answer_does_not_call_language_model():
    app = FastAPI()
    app.state.database_assistant = DatabaseAssistant(
        EmptyCustomerBookingsRepository()
    )
    app.state.ai_service = UnexpectedAIService()
    request = Request({"type": "http", "app": app})
    customer = UserContext(
        id=3, email="customer@example.test", role="CUSTOMER"
    )

    result = asyncio.run(
        chat(
            ChatRequest(question="Show my bookings", mode="automatic"),
            request,
            customer,
            "token",
        )
    )

    assert result["answer"] == (
        "**No bookings found.** There are no bookings linked to "
        "your signed-in customer account."
    )
    assert result["live_source"] == {
        "type": "live_api",
        "name": "Booking Service",
    }


@pytest.mark.parametrize(
    ("role", "branch_id", "expected_phrases"),
    [
        ("CUSTOMER", None, ("signed in as a customer", "your own booking data")),
        (
            "BRANCH_STAFF",
            4,
            ("signed in as branch staff", "branch ID is 4", "admin-only"),
        ),
        (
            "ADMIN",
            None,
            ("signed in as an administrator", "admin and shared"),
        ),
    ],
)
def test_role_question_uses_role_from_signed_access_token(
    monkeypatch, role, branch_id, expected_phrases
):
    secret = "test-only-jwt-secret"
    monkeypatch.setattr(security, "AUTH_JWT_SECRET", secret)
    claims = {"sub": "3", "email": "user@example.test", "role": role}
    if branch_id is not None:
        claims["branch_id"] = branch_id
    token = jwt.encode(claims, secret, algorithm="HS256")
    user = security.get_current_user(token)

    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    app.state.ai_service = RoutingAIService("general")
    request = Request({"type": "http", "app": app})

    result = asyncio.run(
        chat(
            ChatRequest(question="TELL ME ABOUT MY ROLE", mode="automatic"),
            request,
            user,
            token,
        )
    )

    assert result["mode"] == "identity"
    for phrase in expected_phrases:
        assert phrase in result["answer"]


def test_model_control_marker_returns_no_relevant_document_answer():
    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    app.state.ai_service = ActionAIService()
    app.state.retriever = StaticRetriever(
        [
            type(
                "Chunk",
                (),
                {
                    "id": "chunk-1",
                    "document_name": "rental_cancellation_policy.md",
                    "text": "Only CONFIRMED bookings may be cancelled.",
                    "similarity": 0.21,
                },
            )()
        ]
    )
    request = Request({"type": "http", "app": app})
    staff = UserContext(
        id=3, email="staff@example.test", role="BRANCH_STAFF", branch_id=4
    )

    result = asyncio.run(
        chat(
            ChatRequest(
                question="Who is Tony Stark?",
                mode="document",
            ),
            request,
            staff,
            "token",
        )
    )

    assert result["answer"] == (
        "I couldn't find that information in the available rental documents."
    )
    assert result["sources"] == []


def test_model_control_marker_returns_strongly_relevant_authorized_passage():
    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    app.state.ai_service = ActionAIService()
    app.state.retriever = StaticRetriever(
        [
            SimpleNamespace(
                id="chunk-policy-0",
                document_name="documents/shared/rental_cancellation_policy.md",
                chunk_index=0,
                text=(
                    "The booking must be CONFIRMED. More than 24 hours before "
                    "pickup, the full deposit is refunded. Within 24 hours of "
                    "pickup, 50% is refunded."
                ),
                similarity=0.4,
            ),
            SimpleNamespace(
                id="chunk-policy-1",
                document_name="documents/shared/rental_cancellation_policy.md",
                chunk_index=1,
                text=(
                    "Within 24 hours of pickup, 50% is refunded. At or after "
                    "pickup, no deposit is refunded."
                ),
                similarity=0.35,
            ),
            SimpleNamespace(
                id="chunk-customer-guide",
                document_name="documents/customer/customer_vehicle_rental_guide.txt",
                chunk_index=1,
                text="A booking quote depends on the rental duration.",
                similarity=0.33,
            ),
        ]
    )
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(
            ChatRequest(
                question="tell me about cancelation policy",
                mode="document",
            ),
            request,
            customer,
            "token",
        )
    )

    assert "the full deposit is refunded" in result["answer"]
    assert result["answer"].count("Within 24 hours of pickup") == 1
    assert "At or after pickup" not in result["answer"]
    assert "A booking quote depends" not in result["answer"]
    assert len(result["sources"]) == 1
    assert result["sources"][0]["name"] == (
        "documents/shared/rental_cancellation_policy.md"
    )


class RoutingAIService:
    def __init__(
        self,
        intent,
        answer="A short answer.",
        standalone_question="What is the cancellation policy?",
    ):
        self.intent = intent
        self.answer_text = answer
        self.standalone_question = standalone_question
        self.classified = []
        self.generated = []

    async def classify_intent(self, question, history):
        self.classified.append((question, history))
        return ChatIntentResult(
            intent=self.intent,
            standalone_question=self.standalone_question,
        )

    async def answer(self, question, documents, live_context, **kwargs):
        self.generated.append((question, documents, live_context, kwargs))
        return self.answer_text


def test_greeting_uses_general_llm_without_rag_or_live_retrieval():
    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    ai_service = RoutingAIService("general", "Hi! How can I help you today?")
    app.state.ai_service = ai_service
    app.state.retriever = StaticRetriever([])
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(ChatRequest(question="hii"), request, customer, "token")
    )

    assert result["answer"] == "Hi! How can I help you today?"
    assert result["mode"] == "conversation"
    assert ai_service.generated[0][3]["general"] is True
    assert result["sources"] == []
    assert app.state.retriever.calls == []


def test_document_intent_uses_rewritten_question_for_rag():
    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    ai_service = RoutingAIService("document")
    app.state.ai_service = ai_service
    app.state.retriever = StaticRetriever(
        [
            SimpleNamespace(
                id="policy-1",
                document_name="cancellation.md",
                chunk_index=0,
                text="Bookings may be cancelled before pickup.",
                similarity=0.8,
            )
        ]
    )
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(
            ChatRequest(
                question="What about that?",
                history=[
                    {"role": "user", "content": "Tell me about cancellations"},
                    {"role": "assistant", "content": "What would you like to know?"},
                ],
            ),
            request,
            customer,
            "token",
        )
    )

    assert result["answer"] == "A short answer."
    assert ai_service.generated[0][0] == "What is the cancellation policy?"
    assert ai_service.generated[0][3]["history"][0]["content"] == (
        "Tell me about cancellations"
    )


def test_unsupported_database_intent_returns_limitation_without_rag():
    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    app.state.ai_service = RoutingAIService("database")
    app.state.retriever = StaticRetriever([])
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(ChatRequest(question="Show me my account balance"), request, customer, "token")
    )

    assert result["mode"] == "live"
    assert "can't retrieve that live information" in result["answer"]
    assert result["sources"] == []


@pytest.mark.parametrize("mode", ["automatic", "document"])
def test_out_of_scope_intent_is_refused_without_retrieval(mode):
    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    app.state.ai_service = RoutingAIService(
        "out_of_scope", standalone_question="What is the capital of France?"
    )
    app.state.retriever = StaticRetriever([])
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(
            ChatRequest(question="What is the capital of France?", mode=mode),
            request,
            customer,
            "token",
        )
    )

    assert result["mode"] == "out_of_scope"
    assert "not programming or unrelated requests" in result["answer"]
    assert app.state.retriever.calls == []


@pytest.mark.parametrize(
    "question",
    [
        "Mujhe ek Python code example dijiye",
        "Show me an iterator example",
    ],
)
def test_programming_requests_are_rejected_before_llm_or_retrieval(question):
    class UnexpectedAIService:
        async def classify_intent(self, *_args):
            raise AssertionError("Obvious programming requests should be blocked")

    app = FastAPI()
    app.state.database_assistant = NoLiveDataAssistant()
    app.state.ai_service = UnexpectedAIService()
    app.state.retriever = StaticRetriever([])
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(
            ChatRequest(question=question, mode="document"),
            request,
            customer,
            "token",
        )
    )

    assert result["mode"] == "out_of_scope"
    assert result["sources"] == []
    assert app.state.retriever.calls == []


def test_database_followup_uses_history_rewrite_for_live_query():
    class FollowupAssistant:
        @staticmethod
        def supports(question):
            return question == "How many vehicles are available in Mumbai?"

        async def context(self, question, user, token):
            return {
                "source": "fleet-service:/vehicles",
                "direct_answer": "There is 1 available vehicle in Mumbai.",
            }

    app = FastAPI()
    app.state.database_assistant = FollowupAssistant()
    ai_service = RoutingAIService(
        "database",
        standalone_question="How many vehicles are available in Mumbai?",
    )
    app.state.ai_service = ai_service
    app.state.retriever = StaticRetriever([])
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(
            ChatRequest(
                question="How many there?",
                history=[
                    {"role": "user", "content": "Are there vehicles in Mumbai?"},
                    {"role": "assistant", "content": "Would you like availability?"},
                ],
            ),
            request,
            customer,
            "token",
        )
    )

    assert result["answer"] == "There is 1 available vehicle in Mumbai."
    assert ai_service.classified[0][0] == "How many there?"
    assert app.state.retriever.calls == []


def test_hybrid_intent_combines_live_data_and_retrieved_documents():
    class HybridAssistant:
        @staticmethod
        def supports(question):
            return True

        async def context(self, question, user, token):
            return {
                "source": "booking-service:/bookings/me",
                "direct_answer": "Your booking is confirmed.",
                "data": {"your_bookings": [{"status": "CONFIRMED"}]},
            }

    app = FastAPI()
    app.state.database_assistant = HybridAssistant()
    ai_service = RoutingAIService("hybrid", "Your confirmed booking can be cancelled.")
    app.state.ai_service = ai_service
    app.state.retriever = StaticRetriever(
        [
            SimpleNamespace(
                id="policy-1",
                document_name="cancellation.md",
                chunk_index=0,
                text="Confirmed bookings may be cancelled before pickup.",
                similarity=0.8,
            )
        ]
    )
    request = Request({"type": "http", "app": app})
    customer = UserContext(id=7, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        chat(
            ChatRequest(question="Can I cancel my booking?"),
            request,
            customer,
            "token",
        )
    )

    assert result["mode"] == "hybrid"
    assert result["answer"] == "Your confirmed booking can be cancelled."
    assert ai_service.generated[0][2]["data"]["your_bookings"][0]["status"] == (
        "CONFIRMED"
    )
    assert len(result["sources"]) == 1
