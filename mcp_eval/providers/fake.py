"""A scripted model for offline tests and dry runs: no network, no key.

`FakeProvider(spec, run, script=...)` takes a script: a callable that gets the
conversation so far (a list of ("user", text), ("tool", name, args, result)
and ("assistant", text) events) and returns the next Step. Without a script it
plays a few built-in behaviours chosen by the model name:

  fake-silent     answers every message without calling a tool
  fake-first-tool calls the first listed tool once (with empty arguments),
                  then answers with the tool's text
"""
from __future__ import annotations

from typing import Callable

from mcp_eval.mcp_client import Tool, ToolResult
from mcp_eval.providers.base import Call, Provider, ProviderError, Step, Usage

Script = Callable[[list[tuple], list[Tool]], Step]


def _silent(events: list[tuple], tools: list[Tool]) -> Step:
    question = next(e[1] for e in reversed(events) if e[0] == "user")
    return Step(text=f"(fake answer to: {question})", usage=Usage(input=100, output=20))


def _first_tool(events: list[tuple], tools: list[Tool]) -> Step:
    since_user = []
    for e in reversed(events):
        if e[0] == "user":
            break
        since_user.append(e)
    tool_events = [e for e in since_user if e[0] == "tool"]
    if not tool_events and tools:
        return Step(calls=[Call("fake-1", tools[0].name, {})], usage=Usage(input=200, output=10))
    text = tool_events[0][3] if tool_events else "(no tools)"
    return Step(text=f"The tool said: {text}", usage=Usage(input=300, output=30))


BUILT_IN: dict[str, Script] = {"fake-silent": _silent, "fake-first-tool": _first_tool}


class FakeProvider(Provider):
    name = "fake"

    def __init__(self, spec, run, script: Script | None = None):
        super().__init__(spec, run)
        if script is None and spec.model not in BUILT_IN:
            raise ProviderError(f"unknown fake model {spec.model!r}; use one of {sorted(BUILT_IN)}")
        self._script = script or BUILT_IN[spec.model]
        self.events: list[tuple] = []
        self.tools: list[Tool] = []
        self.system = ""

    def start(self, system: str, tools: list[Tool]) -> None:
        self.system, self.tools, self.events = system, list(tools), []

    def add_user(self, text: str) -> None:
        self.events.append(("user", text))

    async def _step(self) -> Step:
        step = self._script(self.events, self.tools)
        if not step.calls:
            self.events.append(("assistant", step.text))
        return step

    def add_results(self, results: list[tuple[Call, ToolResult]]) -> None:
        self.events += [("tool", c.name, c.args, r.text) for c, r in results]
