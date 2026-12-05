"""Connection to the MCP server under test.

One connection per case: a fresh server process (stdio) or session (HTTP), so
no state leaks from one case into the next and a case's fault injection
(`fail`) only affects that case. Tool results are flattened to text, as the
models see them.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator

from mcp import Client, StdioServerParameters

from mcp_eval.config import Config


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool


def flatten(result: Any) -> ToolResult:
    """CallToolResult -> text. A result whose text starts with "Error" counts
    as an error even if the server did not set is_error (the Seoul server
    returns outages as plain text)."""
    parts = [getattr(c, "text", "") for c in (result.content or [])]
    text = "\n".join(p for p in parts if p) or "(empty result)"
    return ToolResult(text, bool(result.is_error) or text.lstrip().startswith("Error"))


def tools_digest(tools: list[Tool]) -> str:
    """Short hash of the tool list (names, descriptions, schemas). Two runs
    with the same digest gave the models exactly the same tools."""
    blob = json.dumps([[t.name, t.description, t.input_schema] for t in tools],
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


class Connection:
    """A live MCP session. `target` is anything mcp.Client accepts: stdio
    parameters, a URL, or an in-process server (tests)."""

    def __init__(self, client: Client, tool_timeout: float):
        self._client = client
        self._timeout = tool_timeout
        self.tools: list[Tool] = []

    async def _list(self) -> None:
        listed = (await self._client.list_tools()).tools
        self.tools = [Tool(t.name, t.description or "", dict(t.input_schema or {})) for t in listed]

    async def call(self, name: str, args: dict) -> ToolResult:
        try:
            result = await asyncio.wait_for(self._client.call_tool(name, args), self._timeout)
        except TimeoutError:
            return ToolResult(f"Error: tool {name} did not answer within {self._timeout:g}s", True)
        except Exception as e:  # protocol error, unknown tool...: the model sees it
            return ToolResult(f"Error: {type(e).__name__}: {e}", True)
        return flatten(result)


def server_target(config: Config, extra_env: dict[str, str] | None = None):
    s = config.server
    if s.transport == "http":
        return s.url
    env = dict(s.env)
    for name in s.env_from_dotenv:
        if os.environ.get(name):
            env[name] = os.environ[name]
    env.update(extra_env or {})
    cwd = str((config.root / s.cwd).resolve()) if s.cwd else str(config.root)
    return StdioServerParameters(command=s.command, args=list(s.args), cwd=cwd, env=env or None)


def unwrap(e: BaseException) -> BaseException:
    """First real error inside (nested) ExceptionGroups."""
    while isinstance(e, BaseExceptionGroup) and e.exceptions:
        e = e.exceptions[0]
    return e


@asynccontextmanager
async def connect(target: Any, tool_timeout: float = 60) -> AsyncIterator[Connection]:
    """Open a session and list the tools. Errors raised inside the block keep
    their own type; only failures of the connection itself are unwrapped."""
    inner: BaseException | None = None
    try:
        async with Client(target) as client:
            conn = Connection(client, tool_timeout)
            await conn._list()
            try:
                yield conn
            except BaseException as e:  # noqa: BLE001  (re-raised below, unwrapped)
                inner = e
    except BaseExceptionGroup as eg:
        raise (inner or unwrap(eg)) from None
    if inner is not None:
        raise inner
