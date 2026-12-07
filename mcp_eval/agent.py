"""The tool-use loop: one conversation between a model and the tools.

For each user message (the case's question, then each follow-up in `turns`)
the model may call tools any number of times, up to `max_turns` model calls,
before it must answer. Every model call's usage is kept so cost can be priced
per call (the long-prompt tier is per call).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from mcp_eval.cassettes import ToolRouter
from mcp_eval.mcp_client import Tool
from mcp_eval.providers.base import Provider, ProviderError, QuotaExhausted, Usage


class AgentError(RuntimeError):
    pass


@dataclass
class Conversation:
    answers: list[str] = field(default_factory=list)       # one per user message
    usages: list[Usage] = field(default_factory=list)      # one per model call
    seconds_model: float = 0.0
    error: str = ""
    quota_exhausted: bool = False

    @property
    def answer(self) -> str:
        return self.answers[-1] if self.answers else ""

    @property
    def usage(self) -> Usage:
        total = Usage()
        for u in self.usages:
            total = total + u
        return total


async def converse(provider: Provider, system: str, tools: list[Tool], messages: list[str],
                   router: ToolRouter, max_turns: int) -> Conversation:
    """Run the conversation. Never raises for model or tool failures: they end
    the conversation and are recorded in `error`, with everything that
    happened before them kept."""
    conv = Conversation()
    provider.start(system, tools)
    try:
        for i, message in enumerate(messages):
            router.turn = i
            provider.add_user(message)
            for _ in range(max_turns):
                started = time.monotonic()
                step = await provider.step()
                conv.seconds_model += time.monotonic() - started
                conv.usages.append(step.usage)
                if not step.calls:
                    conv.answers.append(step.text.strip())
                    break
                results = [(c, await router(c.name, c.args)) for c in step.calls]
                provider.add_results(results)
            else:
                raise AgentError(f"no answer to message {i + 1} after {max_turns} model calls")
    except (ProviderError, AgentError) as e:
        conv.error = f"{type(e).__name__}: {e}"
        conv.quota_exhausted = isinstance(e, QuotaExhausted)
    return conv
