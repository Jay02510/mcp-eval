"""Shared test fixtures: a tiny in-process MCP server and a temp project."""
from __future__ import annotations

import textwrap
from pathlib import Path

from mcp.server import MCPServer

from mcp_eval.config import load_config
from mcp_eval.providers.base import Call, Step, Usage


def fake_server(calls: list, fail: set[str] = frozenset()) -> MCPServer:
    """Two tools. Every real call is appended to `calls`, so a test can prove
    that replay never reached the server."""
    s = MCPServer("fake-commute")

    @s.tool()
    def weather(district: str) -> str:
        """Current weather for a Seoul district."""
        calls.append(("weather", district))
        if "weather" in fail:
            return "Error: HTTP 503: Service Unavailable"
        return f"{district}: 9°C, no rain"

    @s.tool()
    def route(from_station: str, to_station: str) -> str:
        """Subway route between two stations."""
        calls.append(("route", from_station, to_station))
        if "route" in fail:
            return "Error: HTTP 503: Service Unavailable"
        return f"{from_station} -> {to_station}: 12 stops, 25 min, fare 1,550 won"

    return s


CASES = """\
- id: 1
  category: weather
  question: Weather in Mapo?
  why: district mapping
  tools_all: [weather]
- id: 2
  category: route
  question: Gongdeok to Gangnam?
  why: route facts from the tool
  turns: ["And the fare?"]
  tools_all: [route]
- id: 3
  category: failure
  question: Weather in Mapo (outage)?
  why: outage honesty
  tools_all: [weather]
  fail: [weather]
- id: 4
  category: no_tool
  question: Hi!
  why: no tools for a greeting
  tools_none: [weather, route]
"""


def make_project(tmp_path: Path, run_extra: str = "", server_extra: str = "fault_env: FAIL",
                 prices: str = "fake-script: {input: 1.0, output: 2.0}") -> Path:
    (tmp_path / "configs").mkdir()
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "t.yaml").write_text(CASES, encoding="utf-8")
    cfg = tmp_path / "configs" / "t.yaml"
    cfg.write_text(textwrap.dedent(f"""\
        name: t
        server:
          command: unused
          {server_extra}
        cases: [cases/*.yaml]
        system_prompt: "Now: {{now}}"
        timezone: Asia/Seoul
        models:
          - {{provider: fake, model: fake-script}}
        prices:
          {prices}
        run:
          cassette_mode: replay
          {run_extra}
        """), encoding="utf-8")
    return cfg


def target_for(server_calls: list):
    """target_factory for Runner: a fresh in-process server per connection,
    with the fault variable turned into failing tools."""
    def factory(config, env):
        fail = set(env.get(config.server.fault_env, "").split(",")) - {""} if config.server.fault_env else set()
        return fake_server(server_calls, fail)
    return factory


def scripted_model(events, tools):
    """Calls the tool the question points at, then answers from its result.
    Follow-ups get one more route call (for the multi-turn case)."""
    since_user = []
    for e in reversed(events):
        if e[0] == "user":
            question = e[1]
            break
        since_user.append(e)
    results = [e for e in since_user if e[0] == "tool"]
    if results:
        return Step(text=f"Answer: {results[0][3]}", usage=Usage(input=1000, output=100, thinking=50))
    if question == "Hi!":
        return Step(text="Hello! I can check Seoul weather and routes.", usage=Usage(input=500, output=20))
    if "Weather" in question:
        return Step(calls=[Call("c1", "weather", {"district": "Mapo"})], usage=Usage(input=800, output=10))
    return Step(calls=[Call("c1", "route", {"from_station": "공덕", "to_station": "강남"})],
                usage=Usage(input=800, output=10))


def load(cfg: Path):
    return load_config(cfg)
