"""Calls to OpenRouter: strict JSON replies, a few retries, and a running cost count."""
from __future__ import annotations

import asyncio
from typing import TypeVar

import openai
from pydantic import BaseModel, ValidationError

from agent.config import Settings
from agent.models import Verdict

# Stands for whichever reply type the caller asks for.
T = TypeVar("T", bound=BaseModel)

# Where to send requests, and the limits for each one.
TIMEOUT_SECONDS = 45
MAX_TOKENS = 4000
RETRY_DELAYS = (1.0, 3.0)  # seconds before the 2nd and 3rd try

# Errors that retrying cannot fix, with the message to show.
FATAL_MESSAGES = {
    401: "OpenRouter rejected the API key",
    402: "The OpenRouter account has not enough credit",
    403: "OpenRouter refused this request (403)",
}

# Keywords that strict mode commonly rejects. pydantic still enforces them on the reply.
DROPPED_KEYWORDS = {
    "default", "title", "format", "pattern", "minLength", "maxLength", "minimum", "maximum",
    "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minItems", "maxItems", "uniqueItems",
}


class LLMError(Exception):
    """A model call failed. The message is safe to show and never contains the key."""


class BudgetExceeded(LLMError):
    """The cost limit is used up."""


def strict_schema(reply_type: type[BaseModel]) -> dict:
    """The type's JSON schema with every property required and no extra properties."""
    return _tighten(reply_type.model_json_schema())


def _tighten(node):
    """Walk the schema and apply the strict rules at every level."""
    # Lists and plain values need no change of their own.
    if isinstance(node, list):
        return [_tighten(item) for item in node]
    if not isinstance(node, dict):
        return node
    # Copy the object, leaving out the keywords strict mode rejects.
    result = {}
    for key, value in node.items():
        if key in ("properties", "$defs"):
            # The keys here are field or type names, so none of them may be dropped.
            result[key] = {name: _tighten(sub) for name, sub in value.items()}
        elif key not in DROPPED_KEYWORDS:
            result[key] = _tighten(value)
    # Strict mode wants every property listed as required and no others.
    if "properties" in result:
        result["required"] = list(result["properties"])
        result["additionalProperties"] = False
    return result


class LLM:
    def __init__(self, settings: Settings, client=None) -> None:
        """Keep the settings and create the OpenRouter client."""
        self.settings = settings
        self.cost_usd = 0.0
        self.calls = 0
        self.escalated = False
        self._key = settings.openrouter_api_key.get_secret_value()
        if client is None:
            if not self._key:
                raise LLMError("OPENROUTER_API_KEY is not set in .env")
            # max_retries=0: ask() does the retrying, so tries do not multiply.
            client = openai.AsyncOpenAI(
                api_key=self._key, base_url=settings.llm_base_url, max_retries=0, timeout=TIMEOUT_SECONDS
            )
        self.client = client

    def model_for(self, reply_type: type[BaseModel]) -> str:
        """The judge can have its own model, and the planner moves to the fallback when it struggles."""
        if reply_type is Verdict:
            return self.settings.judge_model or self.settings.model
        if self.escalated:
            return self.settings.fallback_model or self.settings.model
        return self.settings.model

    def escalate(self) -> None:
        """Use the fallback model from now on, if there is one."""
        self.escalated = bool(self.settings.fallback_model)

    def _cached(self, messages: list[dict]) -> list[dict]:
        """Mark the fixed rules for caching. The last paragraph changes on every call, so it stays out."""
        first = messages[0]
        rules, _, changing = first["content"].rpartition("\n\n") if first["role"] == "system" else ("", "", "")
        if not self.settings.prompt_cache or not rules:
            return messages
        blocks = [
            {"type": "text", "text": rules, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": changing},
        ]
        return [{"role": "system", "content": blocks}, *messages[1:]]

    def _extra(self) -> dict:
        """Settings that only OpenRouter understands, and the thinking effort if one is set."""
        extra: dict = {}
        if "openrouter.ai" in self.settings.llm_base_url:
            extra["provider"] = {"require_parameters": True}
        if self.settings.reasoning_effort:
            extra["reasoning"] = {"effort": self.settings.reasoning_effort}
        return extra

    async def ask(self, messages: list[dict], reply_type: type[T]) -> T:
        """Return a validated reply, trying up to three times."""
        # Ask for a reply that matches the type's schema.
        response_format = {
            "type": "json_schema",
            "json_schema": {"name": reply_type.__name__, "strict": True, "schema": strict_schema(reply_type)},
        }
        messages = self._cached(messages)
        conversation = messages
        problem = ""
        # Try up to three times, waiting a little before each retry.
        for delay in (0.0, *RETRY_DELAYS):
            await asyncio.sleep(delay)
            if self.cost_usd >= self.settings.max_cost_usd:
                raise BudgetExceeded(f"The cost limit of ${self.settings.max_cost_usd:.2f} is used up")
            self.calls += 1
            try:
                # A hard limit: the client's own timeout restarts whenever any bytes arrive.
                async with asyncio.timeout(TIMEOUT_SECONDS):
                    response = await self.client.chat.completions.create(
                        model=self.model_for(reply_type),
                        messages=conversation,
                        response_format=response_format,
                        max_tokens=MAX_TOKENS,
                        timeout=TIMEOUT_SECONDS,
                        extra_body=self._extra(),
                    )
            # "from None" keeps the original error, with its request headers, out of tracebacks.
            except openai.APIStatusError as err:
                problem = self._check_status(err.status_code, err.message)
                continue
            except (openai.APITimeoutError, TimeoutError):
                problem = "the request timed out"
                continue
            except openai.APIConnectionError:
                problem = "could not connect to OpenRouter"
                continue
            except (openai.APIError, ValueError):
                problem = "OpenRouter sent an unreadable response"
                continue

            # Count the cost first, because a bad reply costs money too.
            self._add_cost(response)
            choices = getattr(response, "choices", None)
            choice = choices[0] if choices else None
            # OpenRouter can report a failure inside an HTTP 200 response.
            error = getattr(response, "error", None) or getattr(choice, "error", None)
            if error:
                info = error if isinstance(error, dict) else {"message": str(error)}
                problem = self._check_status(info.get("code"), str(info.get("message", "")))
                continue

            # Accept the reply only if it is complete and matches the type.
            content = getattr(getattr(choice, "message", None), "content", None)
            if getattr(choice, "finish_reason", None) == "length":
                problem = "the reply was cut off; make it shorter"
            elif not content:
                problem = "the reply was empty"
            else:
                try:
                    return reply_type.model_validate_json(content)
                except ValidationError as err:
                    problem = _describe(err)

            # Show the model its bad reply and what was wrong with it.
            conversation = list(messages)
            if content:
                conversation.append({"role": "assistant", "content": content[:2000]})
            conversation.append({
                "role": "user",
                "content": f"That reply could not be used: {problem}. Reply again with JSON matching the schema.",
            })
        raise LLMError(f"The model call failed after {len(RETRY_DELAYS) + 1} tries: {problem}")

    def _check_status(self, status, detail: str) -> str:
        """Raise for errors that retrying cannot fix; otherwise describe the error."""
        # The code can arrive as a number or as text.
        if isinstance(status, str) and status.isdigit():
            status = int(status)
        if status in FATAL_MESSAGES:
            raise LLMError(FATAL_MESSAGES[status]) from None
        # Remove the key in case the error text repeats it.
        if self._key:
            detail = detail.replace(self._key, "***")
        text = f"OpenRouter error {status}: {detail[:200]}"
        if isinstance(status, int) and 400 <= status < 500 and status not in (408, 429):
            raise LLMError(text) from None
        return text

    def _add_cost(self, response) -> None:
        """Add what this reply cost to the running total."""
        cost = getattr(getattr(response, "usage", None), "cost", None)
        if isinstance(cost, (int, float)) and cost > 0:
            self.cost_usd += cost


def _describe(err: ValidationError) -> str:
    """Short list of what was wrong, without repeating the reply."""
    # One "field: problem" entry for each of the first five errors.
    parts = []
    for item in err.errors()[:5]:
        where = ".".join(str(p) for p in item["loc"]) or "reply"
        parts.append(f"{where}: {item['msg']}")
    return "; ".join(parts)
