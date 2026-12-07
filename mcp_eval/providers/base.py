"""What every model adapter provides, and the shared retry and usage types.

An adapter keeps the conversation in its provider's own message format. The
agent loop (`mcp_eval.agent`) drives it the same way for every provider:

    p.start(system, tools)
    p.add_user("question")
    step = await p.step()            # one model call
    if step.calls: p.add_results([...]); step again
    else: step.text is the answer
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from mcp_eval.config import ModelSpec, Price, RunConfig
from mcp_eval.mcp_client import Tool, ToolResult


class ProviderError(RuntimeError):
    """The model API failed in a way retrying didn't fix."""


class RetryableError(ProviderError):
    """Rate limit, overload or a server hiccup: worth another try.
    `wait` is the provider's own "retry in N seconds" hint, if it gave one."""

    def __init__(self, message: str, wait: float | None = None):
        super().__init__(message)
        self.wait = wait


class QuotaExhausted(ProviderError):
    """A daily (or longer) quota is used up: retrying today won't help, and the
    runner skips the model's remaining cases."""


MAX_WAIT = 65   # longest provider-suggested pause we sit through (seconds)


@dataclass
class Usage:
    input: int = 0          # prompt tokens, incl. cached ones
    output: int = 0         # visible output tokens
    thinking: int = 0       # reasoning tokens (billed as output)
    cached: int = 0         # part of `input` served from cache

    def __add__(self, o: "Usage") -> "Usage":
        return Usage(self.input + o.input, self.output + o.output,
                     self.thinking + o.thinking, self.cached + o.cached)

    def cost(self, price: Price) -> float | None:
        """USD for ONE model call (the long-prompt tier applies per call).
        None when the price is unknown."""
        if not price.known:
            return None
        rate_in, rate_out = price.input, price.output
        if price.long_threshold and self.input > price.long_threshold:
            rate_in = price.long_input if price.long_input is not None else rate_in
            rate_out = price.long_output if price.long_output is not None else rate_out
        return (self.input * rate_in + (self.output + self.thinking) * rate_out) / 1_000_000


@dataclass
class Call:
    id: str
    name: str
    args: dict


@dataclass
class Step:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    stop: str = ""


class Provider:
    name = "base"

    def __init__(self, spec: ModelSpec, run: RunConfig):
        self.spec, self.run = spec, run

    def start(self, system: str, tools: list[Tool]) -> None:
        raise NotImplementedError

    def add_user(self, text: str) -> None:
        raise NotImplementedError

    async def _step(self) -> Step:
        raise NotImplementedError

    def add_results(self, results: list[tuple[Call, ToolResult]]) -> None:
        raise NotImplementedError

    async def step(self) -> Step:
        """One model call, with a timeout and two short retries on rate limits
        and overloads. A timeout is not retried: a model that sat silent for
        the whole timeout rarely answers the next time either, and three
        timeouts in a row made one case take five minutes."""
        delays = [5, 20]
        for attempt in range(len(delays) + 1):
            try:
                return await asyncio.wait_for(self._step(), self.run.model_timeout_seconds)
            except TimeoutError:
                raise ProviderError(f"no answer within {self.run.model_timeout_seconds:g}s") from None
            except RetryableError as e:
                if attempt == len(delays):
                    raise
                # Per-minute limits say how long to wait; honour that (plus a
                # second) when it is short, else use our own pause.
                wait = e.wait + 1 if e.wait is not None and e.wait <= MAX_WAIT else delays[attempt]
                await asyncio.sleep(max(wait, delays[attempt]))
        raise AssertionError("unreachable")


def make_provider(spec: ModelSpec, run: RunConfig, **kwargs: Any) -> Provider:
    if spec.provider == "anthropic":
        from mcp_eval.providers.anthropic import AnthropicProvider
        return AnthropicProvider(spec, run)
    if spec.provider == "gemini":
        from mcp_eval.providers.gemini import GeminiProvider
        return GeminiProvider(spec, run)
    if spec.provider == "fake":
        from mcp_eval.providers.fake import FakeProvider
        return FakeProvider(spec, run, **kwargs)
    raise ProviderError(f"unknown provider {spec.provider!r}")
