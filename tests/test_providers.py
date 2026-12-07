"""Anthropic and Gemini adapters, with the SDK call replaced by a canned
reply built from the SDK's own types (no network, no key)."""
import asyncio

import pytest

from mcp_eval.config import ModelSpec, RunConfig
from mcp_eval.mcp_client import Tool, ToolResult
from mcp_eval.providers.base import ProviderError, RetryableError

TOOLS = [Tool("route", "Route.", {"type": "object", "properties": {"from_station": {"type": "string"}}})]
RUN = RunConfig(max_tokens=100, temperature=0)


# ---------------------------------------------------------------- Anthropic

def anthropic_provider(monkeypatch, replies):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    from anthropic.types import Message

    from mcp_eval.providers.anthropic import AnthropicProvider
    p = AnthropicProvider(ModelSpec(provider="anthropic", model="claude-haiku-5-5"), RUN)
    sent = []

    async def create(**kwargs):
        sent.append({**kwargs, "messages": list(kwargs["messages"])})   # snapshot
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Message.model_validate(reply)
    monkeypatch.setattr(p._api.messages, "create", create)
    return p, sent


def msg(content, stop, inp=50, out=10):
    return {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": 5,
                      "cache_creation_input_tokens": 0}}


def test_anthropic_tool_call_then_answer(monkeypatch):
    p, sent = anthropic_provider(monkeypatch, [
        msg([{"type": "text", "text": "Let me check."},
             {"type": "tool_use", "id": "tu1", "name": "route", "input": {"from_station": "공덕"}}], "tool_use"),
        msg([{"type": "text", "text": "12 stops."}], "end_turn"),
    ])
    p.start("sys", TOOLS)
    p.add_user("Gongdeok to Gangnam?")
    s1 = asyncio.run(p.step())
    assert [(c.id, c.name, c.args) for c in s1.calls] == [("tu1", "route", {"from_station": "공덕"})]
    assert s1.text == "" and s1.usage.input == 55 and s1.usage.cached == 5
    p.add_results([(s1.calls[0], ToolResult("12 stops", False))])
    s2 = asyncio.run(p.step())
    assert s2.text == "12 stops." and not s2.calls
    second = sent[1]
    assert second["tools"][0]["input_schema"]["properties"]
    assert second["temperature"] == 0 and second["max_tokens"] == 100 and second["system"] == "sys"
    assert second["messages"][2]["content"][0] == {"type": "tool_result", "tool_use_id": "tu1",
                                                   "content": "12 stops", "is_error": False}


def test_anthropic_errors(monkeypatch):
    import anthropic
    import httpx
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    overloaded = anthropic.APIStatusError("overloaded", response=httpx.Response(529, request=req), body=None)
    bad = anthropic.BadRequestError("bad", response=httpx.Response(400, request=req), body=None)
    p, _ = anthropic_provider(monkeypatch, [overloaded, bad])
    p.start("", TOOLS)
    p.add_user("q")
    with pytest.raises(RetryableError):
        asyncio.run(p._step())
    with pytest.raises(ProviderError) as e:
        asyncio.run(p._step())
    assert not isinstance(e.value, RetryableError)


# ---------------------------------------------------------------- Gemini

def gemini_provider(monkeypatch, replies):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    from google.genai import types

    from mcp_eval.providers.gemini import GeminiProvider
    p = GeminiProvider(ModelSpec(provider="gemini", model="gemini-3.8-flash"), RUN)
    sent = []

    async def generate_content(**kwargs):
        sent.append({**kwargs, "contents": list(kwargs["contents"])})   # snapshot: the list keeps growing
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return types.GenerateContentResponse.model_validate(reply)
    monkeypatch.setattr(p._api.aio.models, "generate_content", generate_content)
    return p, sent


def gem(parts, prompt=40, out=8, thoughts=30):
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finish_reason": "STOP"}],
            "usage_metadata": {"prompt_token_count": prompt, "candidates_token_count": out,
                               "thoughts_token_count": thoughts}}


def test_gemini_tool_call_then_answer_counts_thinking(monkeypatch):
    p, sent = gemini_provider(monkeypatch, [
        gem([{"function_call": {"name": "route", "args": {"from_station": "공덕"}}}]),
        gem([{"text": "12 stops."}], thoughts=0),
    ])
    p.start("sys", TOOLS)
    p.add_user("Gongdeok to Gangnam?")
    s1 = asyncio.run(p.step())
    assert [(c.name, c.args) for c in s1.calls] == [("route", {"from_station": "공덕"})]
    assert (s1.usage.input, s1.usage.output, s1.usage.thinking) == (40, 8, 30)
    p.add_results([(s1.calls[0], ToolResult("Error: down", True))])
    s2 = asyncio.run(p.step())
    assert s2.text == "12 stops."
    contents = sent[1]["contents"]
    assert [c.role for c in contents] == ["user", "model", "user"]      # model turn sent back unchanged
    assert contents[2].parts[0].function_response.response == {"error": "Error: down"}
    cfg = sent[0]["config"]
    assert cfg.temperature is None and cfg.max_output_tokens == 400   # Gemini 3: default temperature
    assert cfg.automatic_function_calling.disable


def test_gemini_errors(monkeypatch):
    from google.genai import errors
    busy = errors.APIError(503, {"error": {"code": 503, "message": "busy", "status": "UNAVAILABLE"}})
    p, _ = gemini_provider(monkeypatch, [busy, gem([], thoughts=5)])
    p.start("", TOOLS)
    p.add_user("q")
    with pytest.raises(RetryableError):
        asyncio.run(p._step())
    with pytest.raises(ProviderError, match="empty reply"):
        asyncio.run(p._step())


def test_gemini_429_kinds():
    from mcp_eval.providers.base import QuotaExhausted
    from mcp_eval.providers.gemini import classify
    minute = classify(429, "RESOURCE_EXHAUSTED: ... requests per minute limit exceeded ... Please retry in 23.138s.")
    assert isinstance(minute, RetryableError) and minute.wait == pytest.approx(23.138)
    day = classify(429, "RESOURCE_EXHAUSTED: ... requests per day limit exceeded ... Please retry in 7h43m19.8s.")
    assert isinstance(day, QuotaExhausted)
    assert type(classify(400, "INVALID_ARGUMENT")) is ProviderError
