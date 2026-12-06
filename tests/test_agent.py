"""The tool-use loop, usage and cost."""
import asyncio

import pytest

from mcp_eval.agent import converse
from mcp_eval.cassettes import Cassette, ToolRouter
from mcp_eval.config import ModelSpec, Price, RunConfig
from mcp_eval.mcp_client import Tool, ToolResult
from mcp_eval.providers.base import Call, ProviderError, RetryableError, Step, Usage
from mcp_eval.providers.fake import FakeProvider

TOOLS = [Tool("weather", "Weather.", {"type": "object"})]
RUN = RunConfig(model_timeout_seconds=5)


def provider(script):
    return FakeProvider(ModelSpec(provider="fake", model="scripted"), RUN, script=script)


def router(tmp_path, results=None):
    async def live(name, args):
        return ToolResult((results or {}).get(name, f"{name} ok"), False)
    return ToolRouter("live", "error", Cassette.load(tmp_path, 1), live, set(), False)


def test_tool_call_then_answer(tmp_path):
    def script(events, tools):
        if events[-1][0] == "user":
            return Step(calls=[Call("1", "weather", {"district": "Mapo"})], usage=Usage(10, 1))
        return Step(text=f"It is {events[-1][3]}", usage=Usage(20, 5, thinking=3))
    r = router(tmp_path, {"weather": "9°C"})
    conv = asyncio.run(converse(provider(script), "sys", TOOLS, ["Weather?"], r, max_turns=4))
    assert conv.answer == "It is 9°C" and not conv.error
    assert [c.name for c in r.calls] == ["weather"]
    assert conv.usage == Usage(30, 6, thinking=3) and len(conv.usages) == 2


def test_multi_turn_keeps_turn_numbers(tmp_path):
    def script(events, tools):
        if events[-1][0] == "user":
            return Step(calls=[Call("1", "weather", {})])
        return Step(text="done")
    r = router(tmp_path)
    conv = asyncio.run(converse(provider(script), "", TOOLS, ["one", "two"], r, max_turns=3))
    assert conv.answers == ["done", "done"]
    assert [c.turn for c in r.calls] == [0, 1]


def test_too_many_model_calls_is_recorded_not_raised(tmp_path):
    def loop(events, tools):
        return Step(calls=[Call("1", "weather", {})])
    r = router(tmp_path)
    conv = asyncio.run(converse(provider(loop), "", TOOLS, ["q"], r, max_turns=3))
    assert "after 3 model calls" in conv.error and len(r.calls) == 3 and conv.answer == ""


def test_provider_error_ends_conversation(tmp_path):
    def broken(events, tools):
        raise ProviderError("HTTP 400: bad request")
    conv = asyncio.run(converse(provider(broken), "", TOOLS, ["q"], router(tmp_path), max_turns=3))
    assert "HTTP 400" in conv.error


def test_retryable_error_is_retried(tmp_path, monkeypatch):
    async def no_sleep(_):
        return None
    monkeypatch.setattr("mcp_eval.providers.base.asyncio.sleep", no_sleep)
    attempts = []

    def flaky(events, tools):
        attempts.append(1)
        if len(attempts) < 3:
            raise RetryableError("429")
        return Step(text="ok")
    conv = asyncio.run(converse(provider(flaky), "", TOOLS, ["q"], router(tmp_path), max_turns=2))
    assert conv.answer == "ok" and len(attempts) == 3


def test_cost_counts_thinking_as_output():
    price = Price(input=1.0, output=2.0)
    assert Usage(input=1_000_000, output=0, thinking=500_000).cost(price) == pytest.approx(2.0)


def test_cost_long_prompt_tier_is_per_call():
    price = Price(input=0.10, output=0.50, long_threshold=100_000, long_input=0.50, long_output=2.50)
    assert Usage(input=100_000, output=0).cost(price) == pytest.approx(0.01)
    assert Usage(input=100_001, output=0).cost(price) == pytest.approx(100_001 * 0.50 / 1e6)


def test_unknown_price_gives_no_cost():
    assert Usage(10, 10).cost(Price()) is None


def test_built_in_fake_models():
    from mcp_eval.providers.fake import BUILT_IN
    assert {"fake-silent", "fake-first-tool"} <= set(BUILT_IN)
    with pytest.raises(ProviderError):
        FakeProvider(ModelSpec(provider="fake", model="nope"), RUN)


def test_timeout_is_not_retried(tmp_path):
    import asyncio as aio
    calls = []

    class Slow(FakeProvider):
        async def _step(self):
            calls.append(1)
            await aio.sleep(1)
    p = Slow(ModelSpec(provider="fake", model="scripted"), RunConfig(model_timeout_seconds=0.05),
             script=lambda e, t: Step(text="x"))
    conv = asyncio.run(converse(p, "", TOOLS, ["q"], router(tmp_path), max_turns=2))
    assert "no answer within" in conv.error and len(calls) == 1
