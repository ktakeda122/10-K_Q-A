"""One small interface over OpenAI and OpenRouter chat models (via LangChain).

Structured outputs are requested as JSON and validated with pydantic here,
instead of relying on provider-specific JSON modes, so every model on
OpenRouter works the same way. One retry is made with the validation error.
"""
from __future__ import annotations

import json
import re
from typing import Callable, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class LLM:
    model_name = "base"

    def chat(self, system: str, user: str) -> str:
        raise NotImplementedError

    def structured(self, system: str, user: str, schema: type[T]) -> T:
        instructions = (
            f"{system}\n\nReply with ONE JSON object and nothing else. "
            f"It must match this JSON schema:\n{json.dumps(schema.model_json_schema())}"
        )
        reply = self.chat(instructions, user)
        try:
            return schema.model_validate_json(_json_block(reply))
        except (ValidationError, ValueError) as err:
            retry = (
                f"{user}\n\nYour previous reply was not valid: {str(err)[:500]}\n"
                "Reply again with only the corrected JSON object."
            )
            return schema.model_validate_json(_json_block(self.chat(instructions, retry)))


def _json_block(text: str) -> str:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    if m:
        return m.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in the reply")
    return text[start: end + 1]


class ChatLLM(LLM):
    """OpenAI or OpenRouter through langchain_openai.ChatOpenAI."""

    def __init__(self, provider: str, model: str, openai_api_key: str = "", openrouter_api_key: str = ""):
        from langchain_openai import ChatOpenAI

        if not model:
            raise ValueError("Set LLM_MODEL in .env (see .env.example for how to list available models).")
        if provider == "openrouter":
            if not openrouter_api_key:
                raise ValueError("LLM_PROVIDER=openrouter needs OPENROUTER_API_KEY in .env.")
            self.client = ChatOpenAI(model=model, api_key=openrouter_api_key, base_url=OPENROUTER_BASE_URL,
                                     temperature=0)
        elif provider == "openai":
            if not openai_api_key:
                raise ValueError("LLM_PROVIDER=openai needs OPENAI_API_KEY in .env.")
            self.client = ChatOpenAI(model=model, api_key=openai_api_key, temperature=0)
        else:
            raise ValueError(f"LLM_PROVIDER must be openai or openrouter, not {provider!r}.")
        self.model_name = f"{provider}:{model}"
        self.usage = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "calls": 0}

    def chat(self, system: str, user: str) -> str:
        from langchain_core.messages import HumanMessage, SystemMessage

        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        try:
            msg = self.client.invoke(messages)
        except Exception as err:  # some reasoning models accept only their default temperature
            if "temperature" not in str(err).lower() or self.client.temperature is None:
                raise
            self.client = self.client.model_copy(update={"temperature": None})
            msg = self.client.invoke(messages)
        meta = getattr(msg, "usage_metadata", None) or {}
        self.usage["input_tokens"] += meta.get("input_tokens", 0)
        self.usage["cached_input_tokens"] += (meta.get("input_token_details") or {}).get("cache_read", 0) or 0
        self.usage["output_tokens"] += meta.get("output_tokens", 0)
        self.usage["calls"] += 1
        return msg.content if isinstance(msg.content, str) else str(msg.content)


class ScriptedLLM(LLM):
    """Offline stand-in for tests and demos: `respond(system, user)` decides the reply."""

    model_name = "scripted"

    def __init__(self, respond: Callable[[str, str], str]):
        self.respond = respond
        self.calls: list[tuple[str, str]] = []

    def chat(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.respond(system, user)


def make_llm(settings, model: str | None = None) -> ChatLLM:
    return ChatLLM(settings.llm_provider, model or settings.llm_model,
                   settings.openai_api_key, settings.openrouter_api_key)
