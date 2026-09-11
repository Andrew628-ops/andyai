"""Validate chat history and translate provider streams into a small public API."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .config import Settings


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=16_000)

    @field_validator("content")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Messages cannot be blank.")
        return value


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[Message] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def validate_history(self) -> "ChatRequest":
        if self.messages[-1].role != "user":
            raise ValueError("The final message must be from the user.")
        if any(
            message.role != ("user" if index % 2 == 0 else "assistant")
            for index, message in enumerate(self.messages)
        ):
            raise ValueError("Messages must alternate, starting with the user.")
        if sum(len(message.content) for message in self.messages) > 60_000:
            raise ValueError("Conversation context is too long. Start a new chat.")
        return self


def event(event_type: str, **payload: object) -> str:
    return f"data: {json.dumps({'type': event_type, **payload}, ensure_ascii=False)}\n\n"


async def read_events(response: httpx.Response) -> AsyncIterator[dict]:
    """SSE records can span multiple data lines and arbitrary network chunks."""
    data: list[str] = []
    async for line in response.aiter_lines():
        if not line:
            if data:
                value = "\n".join(data)
                data.clear()
                if value == "[DONE]":
                    return
                parsed = json.loads(value)
                if not isinstance(parsed, dict):
                    raise ValueError("Invalid provider event")
                yield parsed
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    if data:
        value = "\n".join(data)
        if value != "[DONE]":
            parsed = json.loads(value)
            if not isinstance(parsed, dict):
                raise ValueError("Invalid provider event")
            yield parsed


def provider_error(status: int, settings: Settings) -> str:
    if status in (401, 403):
        return "The AI connection was rejected. Check the server's API key and model access."
    if status == 429:
        if settings.provider == "groq":
            return "Groq's request or token limit was reached. Wait for the limit to reset, or try a shorter conversation."
        return "The AI provider's rate or billing limit was reached. Check your account, then try again."
    if status in (400, 404, 422):
        return "The AI provider could not accept this request. Check the configured model or start a new chat."
    return "The AI provider is temporarily unavailable. Please try again."


def stream_error(item: dict, settings: Settings) -> str:
    response = item.get("response")
    error = response.get("error") if isinstance(response, dict) else item.get("error")
    error = error if isinstance(error, dict) else item
    if settings.provider == "groq":
        if error.get("code") in ("rate_limit_exceeded", "insufficient_quota", "credit_balance_exhausted") or error.get("type") == "insufficient_quota":
            return provider_error(429, settings)
        return "Groq could not finish this reply. Please try again."
    if error.get("code") == "credit_balance_exhausted":
        return "Your OpenAI API credits are exhausted. Add credits in OpenAI billing, then try again."
    if error.get("code") == "insufficient_quota" or error.get("type") == "insufficient_quota":
        return "Your OpenAI API quota has been reached. Check your credits and spending limit in OpenAI billing."
    return "The model could not finish this reply. Please try again."


async def stream_reply(
    client: httpx.AsyncClient, settings: Settings, request: ChatRequest
) -> AsyncIterator[str]:
    try:
        # Bound the entire response, including providers that send only keepalives.
        async with asyncio.timeout(120):
            async with client.stream(
                "POST",
                settings.responses_url,
                headers={"Authorization": f"Bearer {settings.api_key}"},
                json={
                    "model": settings.model,
                    "instructions": settings.system_prompt,
                    "input": [message.model_dump() for message in request.messages],
                    "stream": True,
                    "store": False,
                    "max_output_tokens": settings.max_output_tokens,
                },
            ) as response:
                if response.status_code != 200:
                    yield event("error", message=provider_error(response.status_code, settings))
                    return
                has_text = False
                async for item in read_events(response):
                    kind = item.get("type")
                    if kind in ("response.output_text.delta", "response.refusal.delta"):
                        delta = item.get("delta", "")
                        if not isinstance(delta, str):
                            raise ValueError("Invalid text delta")
                        if delta:
                            has_text = True
                            yield event("delta", text=delta)
                    elif kind == "response.completed":
                        if has_text:
                            yield event("done")
                        else:
                            yield event("error", message="The model returned no text. Please try again.")
                        return
                    elif kind == "response.incomplete":
                        yield event(
                            "error",
                            message="The reply ended before it was complete. Try a shorter request.",
                        )
                        return
                    elif kind in ("response.failed", "error"):
                        yield event("error", message=stream_error(item, settings))
                        return
                yield event("error", message="The AI connection closed before the reply finished. Please try again.")
    except (httpx.TimeoutException, TimeoutError):
        yield event("error", message="The reply took too long. Please try again.")
    except httpx.RequestError:
        yield event("error", message="Could not reach the AI provider. Check your connection and try again.")
    except (ValueError, UnicodeError):
        yield event("error", message="The AI provider returned an unreadable reply. Please try again.")
