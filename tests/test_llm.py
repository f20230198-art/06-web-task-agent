"""LLM tests: the real AsyncOpenAI client over a mock transport. No network."""
import asyncio
import json

import httpx2
import openai
import pytest

from agent import llm as llm_module
from agent.config import Settings
from agent.llm import LLM, BudgetExceeded, LLMError, strict_schema
from agent.models import Action, FinishLine, Verdict

# A made-up key, a good reply and a short message used by the tests.
KEY = "sk-or-test-SECRET123"
GOOD = json.dumps({"reason": "ok", "achieved": True})
MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    """Remove the pauses between retries so tests run fast."""
    monkeypatch.setattr(llm_module, "RETRY_DELAYS", (0, 0))


def completion(content=GOOD, finish="stop", cost=0.01):
    """A normal OpenRouter reply."""
    return httpx2.Response(200, json={
        "id": "x", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "cost": cost},
    })


def error(status, message="nope"):
    """An OpenRouter error reply."""
    return httpx2.Response(status, json={"error": {"code": status, "message": message}})


def make(*replies, **settings):
    """An LLM whose requests get the given replies in order; the last one repeats."""
    seen = []

    def handler(request):
        """Record the request and send back the next prepared reply."""
        seen.append(json.loads(request.content))
        reply = replies[min(len(seen), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = openai.AsyncOpenAI(
        api_key=KEY, base_url="https://openrouter.ai/api/v1", max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )
    return LLM(Settings(openrouter_api_key=KEY, **settings), client), seen


async def test_request_shape_and_cost():
    """The request asks for strict JSON, and the cost is counted."""
    llm, seen = make(completion())
    verdict = await llm.ask(MESSAGES, Verdict)
    assert verdict.achieved and llm.cost_usd == 0.01
    body = seen[0]
    assert body["model"] == "anthropic/claude-sonnet-5.6"
    assert body["provider"] == {"require_parameters": True}
    assert body["max_tokens"] > 0
    schema = body["response_format"]["json_schema"]
    assert body["response_format"]["type"] == "json_schema" and schema["strict"] is True
    assert schema["schema"] == strict_schema(Verdict)


def test_default_client_settings():
    """The real client has no retries of its own and a time limit."""
    llm = LLM(Settings(openrouter_api_key=KEY))
    assert llm.client.max_retries == 0 and llm.client.timeout == 45
    assert str(llm.client.base_url).startswith("https://openrouter.ai/api/v1")


def test_missing_key():
    """A clear error when there is no key."""
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        LLM(Settings())


@pytest.mark.parametrize("model", [Action, FinishLine, Verdict])
def test_strict_schema(model):
    """Every field is required and nothing extra is allowed."""
    schema = strict_schema(model)
    assert set(schema["required"]) == set(model.model_fields) == set(schema["properties"])
    assert schema["additionalProperties"] is False
    for word in ('"default"', '"title"', '"format"', '"maxLength"'):
        assert word not in json.dumps(schema)


@pytest.mark.parametrize("bad", ["{not json", '{"reason": "x"}', "", None])
async def test_bad_reply_then_recovery(bad):
    """A bad reply is explained to the model, then retried."""
    llm, seen = make(completion(bad), completion())
    assert (await llm.ask(MESSAGES, Verdict)).achieved
    assert len(seen) == 2
    assert "could not be used" in seen[1]["messages"][-1]["content"]
    assert llm.cost_usd == pytest.approx(0.02)
    assert len(MESSAGES) == 1


async def test_cut_off_reply_is_retried():
    """A reply that ran out of room is retried."""
    llm, seen = make(completion(finish="length"), completion())
    await llm.ask(MESSAGES, Verdict)
    assert "cut off" in seen[1]["messages"][-1]["content"]


@pytest.mark.parametrize("failure", [
    error(429), error(500), error(503), httpx2.ReadTimeout("slow"), httpx2.ConnectError("down"),
    httpx2.Response(200, content=b"{broken", headers={"content-type": "application/json"}),
    httpx2.Response(200, text="<html>gateway</html>"),
])
async def test_retries_exhausted(failure):
    """Temporary failures stop after three tries."""
    llm, seen = make(failure)
    with pytest.raises(LLMError, match="after 3 tries"):
        await llm.ask(MESSAGES, Verdict)
    assert len(seen) == 3


@pytest.mark.parametrize("status, text", [
    (401, "rejected the API key"), (402, "credit"), (403, "refused"), (400, "error 400"),
])
async def test_fatal_errors_are_not_retried_and_hide_the_key(status, text):
    """Errors like a wrong key fail at once without showing it."""
    llm, seen = make(error(status, f"bad key {KEY}"))
    with pytest.raises(LLMError, match=text) as caught:
        await llm.ask(MESSAGES, Verdict)
    assert len(seen) == 1
    assert KEY not in str(caught.value) and "SECRET" not in repr(caught.value)


async def test_error_inside_200():
    """An error hidden in a successful response is noticed."""
    body = httpx2.Response(200, json={"error": {"code": 502, "message": f"upstream {KEY}"}})
    llm, seen = make(body, completion())
    assert (await llm.ask(MESSAGES, Verdict)).achieved and len(seen) == 2

    llm, _ = make(body)
    with pytest.raises(LLMError, match="502") as caught:
        await llm.ask(MESSAGES, Verdict)
    assert KEY not in str(caught.value)

    llm, seen = make(httpx2.Response(200, json={"error": {"code": 401, "message": "no"}}))
    with pytest.raises(LLMError, match="rejected the API key"):
        await llm.ask(MESSAGES, Verdict)
    assert len(seen) == 1


async def test_budget_stops_next_call():
    """No new call once the money is used up."""
    llm, seen = make(completion(cost=0.6))
    await llm.ask(MESSAGES, Verdict)
    with pytest.raises(BudgetExceeded):
        await llm.ask(MESSAGES, Verdict)
    assert len(seen) == 1


async def test_budget_counts_retries():
    """Retries count towards the budget too."""
    llm, seen = make(completion("junk", cost=0.3), max_cost_usd=0.5)
    with pytest.raises(BudgetExceeded):
        await llm.ask(MESSAGES, Verdict)
    assert len(seen) == 2 and llm.cost_usd == pytest.approx(0.6)


async def test_hard_time_limit(monkeypatch):
    """A request that never answers is given up."""
    monkeypatch.setattr(llm_module, "TIMEOUT_SECONDS", 0.05)

    async def never_answers(request):
        """A server that takes too long."""
        await asyncio.sleep(5)

    client = openai.AsyncOpenAI(
        api_key=KEY, base_url="https://openrouter.ai/api/v1", max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(never_answers)),
    )
    with pytest.raises(LLMError, match="timed out"):
        await LLM(Settings(openrouter_api_key=KEY), client).ask(MESSAGES, Verdict)
