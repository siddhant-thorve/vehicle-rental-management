import asyncio

import pytest
from fastapi import HTTPException

import app.services.ai_service as ai_service_module
from app.services.ai_service import AIService


def test_response_api_text_is_extracted():
    assert AIService._answer_from_response(
        {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {"type": "output_text", "text": "A grounded answer."}
                    ],
                }
            ]
        }
    ) == "A grounded answer."
    assert AIService._answer_from_response(
        {"output_text": "Direct response text."}
    ) == "Direct response text."


def test_answer_sends_responses_api_request(monkeypatch):
    class Response:
        status_code = 200
        is_error = False

        @staticmethod
        def json():
            return {"output_text": "Rental policies answer."}

    class AsyncClient:
        def __init__(self, timeout):
            assert timeout == 45.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, json, headers):
            assert url == "https://example.test/v1/responses"
            assert json["model"] == "openai.gpt-4o"
            assert [item["role"] for item in json["input"]] == ["system", "user"]
            assert headers == {
                "Authorization": "Bearer test-key",
                "Content-Type": "application/json",
            }
            return Response()

    monkeypatch.setattr(ai_service_module, "CAPGEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        ai_service_module, "CAPGEMINI_BASE_URL", "https://example.test/v1/responses"
    )
    monkeypatch.setattr(ai_service_module, "CAPGEMINI_MODEL_NAME", "openai.gpt-4o")
    monkeypatch.setattr(ai_service_module.httpx, "AsyncClient", AsyncClient)

    answer = asyncio.run(AIService().answer("Question", [], None))

    assert answer == "Rental policies answer."


def test_intent_classifier_parses_json_from_existing_responses_endpoint(monkeypatch):
    class Response:
        status_code = 200
        is_error = False

        @staticmethod
        def json():
            return {
                "output_text": (
                    '{"intent":"document",'
                    '"standalone_question":"What is the cancellation policy?"}'
                )
            }

    class AsyncClient:
        def __init__(self, timeout):
            assert timeout == 45.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, json, headers):
            assert json["input"][0]["role"] == "system"
            assert "standalone_question" in json["input"][0]["content"]
            return Response()

    monkeypatch.setattr(ai_service_module, "CAPGEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ai_service_module.httpx, "AsyncClient", AsyncClient)

    result = asyncio.run(AIService().classify_intent("What about that?", []))

    assert result.intent == "document"
    assert result.standalone_question == "What is the cancellation policy?"


def test_general_answer_uses_conversation_prompt_and_recent_history(monkeypatch):
    class Response:
        status_code = 200
        is_error = False

        @staticmethod
        def json():
            return {"output_text": "You're welcome!"}

    class AsyncClient:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, json, headers):
            messages = json["input"]
            assert messages[0]["role"] == "system"
            assert "friendly, professional" in messages[0]["content"]
            assert "not programming or unrelated requests" in messages[0]["content"]
            assert [item["role"] for item in messages] == [
                "system",
                "user",
                "assistant",
                "user",
            ]
            assert messages[1]["content"] == "Thanks for helping."
            assert messages[-1]["content"] == "thanks"
            return Response()

    monkeypatch.setattr(ai_service_module, "CAPGEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ai_service_module.httpx, "AsyncClient", AsyncClient)

    answer = asyncio.run(
        AIService().answer(
            "thanks",
            [],
            None,
            history=[
                {"role": "user", "content": "Thanks for helping."},
                {"role": "assistant", "content": "You're welcome."},
            ],
            general=True,
        )
    )

    assert answer == "You're welcome!"


def test_intent_classifier_rejects_malformed_result(monkeypatch):
    class Response:
        status_code = 200
        is_error = False

        @staticmethod
        def json():
            return {"output_text": "not json"}

    class AsyncClient:
        def __init__(self, timeout):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr(ai_service_module, "CAPGEMINI_API_KEY", "test-key")
    monkeypatch.setattr(ai_service_module.httpx, "AsyncClient", AsyncClient)

    with pytest.raises(HTTPException) as error:
        asyncio.run(AIService().classify_intent("hello"))

    assert error.value.status_code == 502
