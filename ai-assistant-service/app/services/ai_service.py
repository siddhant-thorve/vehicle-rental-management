import json
import logging

import httpx
from fastapi import HTTPException

from app.core.config import (
    CAPGEMINI_API_KEY,
    CAPGEMINI_BASE_URL,
    CAPGEMINI_MODEL_NAME,
)
from app.rag.prompt_builder import (
    build_general_messages,
    build_intent_messages,
    build_messages,
)
from app.schemas import ChatIntentResult


logger = logging.getLogger(__name__)


class AIService:
    @staticmethod
    def _answer_from_response(payload: object) -> str:
        if not isinstance(payload, dict):
            raise ValueError("Response is not a JSON object")
        output_text = payload.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return output_text.strip()
        output = payload.get("output")
        if isinstance(output, list):
            text_parts = []
            for item in output:
                if not isinstance(item, dict):
                    continue
                content = item.get("content")
                if not isinstance(content, list):
                    continue
                for part in content:
                    if (
                        isinstance(part, dict)
                        and part.get("type") in {"output_text", "text"}
                        and isinstance(part.get("text"), str)
                        and part["text"].strip()
                    ):
                        text_parts.append(part["text"].strip())
            if text_parts:
                return "\n".join(text_parts)
        choices = payload.get("choices")
        if isinstance(choices, list) and choices:
            choice = choices[0]
            if isinstance(choice, dict):
                message = choice.get("message")
                if isinstance(message, dict) and isinstance(message.get("content"), str):
                    return message["content"].strip()
                if isinstance(choice.get("text"), str):
                    return choice["text"].strip()
        for key in ("answer", "output", "text", "content", "response"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        raise ValueError("Response does not contain a supported text field")

    async def answer(
        self,
        question: str,
        documents: list,
        live_context: dict | None,
        history: list[dict[str, str]] | None = None,
        general: bool = False,
    ) -> str:
        messages = (
            build_general_messages(question, history)
            if general
            else build_messages(question, documents, live_context, history)
        )
        return await self._invoke(messages)

    async def classify_intent(
        self, question: str, history: list[dict[str, str]] | None = None
    ) -> ChatIntentResult:
        raw_result = await self._invoke(build_intent_messages(question, history))
        try:
            result = ChatIntentResult.model_validate(json.loads(raw_result))
        except (json.JSONDecodeError, ValueError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Capgemini returned an invalid chat intent",
            ) from exc
        return result

    async def _invoke(self, messages: list[dict[str, str]]) -> str:
        if not CAPGEMINI_API_KEY:
            raise HTTPException(
                status_code=503,
                detail="Capgemini API is not configured in the backend environment",
            )
        payload = {
            "model": CAPGEMINI_MODEL_NAME,
            "input": messages,
        }
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                response = await client.post(
                    CAPGEMINI_BASE_URL,
                    json=payload,
                    headers={
                        "Authorization": f"Bearer {CAPGEMINI_API_KEY}",
                        "Content-Type": "application/json",
                    },
                )
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=504, detail="Capgemini API request timed out"
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("Capgemini API request failed: %s", type(exc).__name__)
            raise HTTPException(
                status_code=502, detail="Capgemini API could not be reached"
            ) from exc

        if response.status_code in {401, 403}:
            raise HTTPException(
                status_code=502,
                detail="Capgemini rejected the configured API credentials",
            )
        if response.is_error:
            logger.warning("Capgemini returned HTTP %s", response.status_code)
            raise HTTPException(
                status_code=502, detail="Capgemini could not generate an answer"
            )
        try:
            answer = self._answer_from_response(response.json())
        except (ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=502,
                detail="Capgemini returned an unsupported response format",
            ) from exc
        if not answer:
            raise HTTPException(
                status_code=502, detail="Capgemini returned an empty answer"
            )
        return answer

