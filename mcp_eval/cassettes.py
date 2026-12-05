"""Recorded tool results ("cassettes") and the tool router that uses them.

One JSON file per case: `cassettes/<config name>/case-<id>.json`. Each entry
is one distinct tool call (tool name plus normalised arguments) and the text
the real tool returned when it was recorded.

Modes (config `run.cassette_mode`, or the `record` command):
  record  call the real tool; save the result (new calls are added, existing
          entries are overwritten with the fresh result)
  replay  answer from the cassette; no network. A call that was never
          recorded is a "miss": with on_miss=error the model gets an error
          result, with on_miss=live the real tool is called and the result
          is added to the cassette
  live    call the real tool; save nothing

Fault injection: tools listed in a case's `fail` either reach the server with
its own fault variable set (config `server.fault_env`; the server's real
outage text is recorded under its own key) or, without one, are answered by
the harness with a generic outage error. Either way they never use quota.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

from mcp_eval.mcp_client import ToolResult

SYNTHETIC_OUTAGE = "Error: HTTP 503: Service Unavailable (simulated outage)"
FORMAT = 1


def _norm(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_norm(v) for v in value]
    return value


def call_key(name: str, args: dict, faulty: bool = False) -> str:
    """Stable key for one tool call. Argument order and surrounding spaces
    don't matter; everything else does (`Mapo` and `마포` are different keys)."""
    blob = json.dumps([name, _norm(args or {}), faulty], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


@dataclass
class Entry:
    tool: str
    args: dict
    text: str
    is_error: bool
    faulty: bool
    recorded_at: str


@dataclass
class Cassette:
    path: Path
    case_id: int
    recorded_at: str = ""            # first recording; replay uses it as "now"
    tools_digest: str = ""           # tool list the recording ran against
    entries: dict[str, Entry] = field(default_factory=dict)
    dirty: bool = False

    @classmethod
    def load(cls, folder: Path, case_id: int) -> "Cassette":
        path = folder / f"case-{case_id}.json"
        if not path.exists():
            return cls(path, case_id)
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = {k: Entry(**e) for k, e in data.get("entries", {}).items()}
        return cls(path, case_id, data.get("recorded_at", ""), data.get("tools_digest", ""), entries)

    @property
    def recorded(self) -> bool:
        """A recording ran for this case (possibly with no tool calls)."""
        return bool(self.recorded_at)

    def start(self) -> None:
        self.recorded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.dirty = True

    def get(self, name: str, args: dict, faulty: bool) -> Entry | None:
        return self.entries.get(call_key(name, args, faulty))

    def put(self, name: str, args: dict, faulty: bool, result: ToolResult, digest: str) -> None:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not self.recorded_at:
            self.recorded_at = now
        self.tools_digest = digest or self.tools_digest
        self.entries[call_key(name, args, faulty)] = Entry(name, _norm(args or {}), result.text,
                                                           result.is_error, faulty, now)
        self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": FORMAT, "case_id": self.case_id, "recorded_at": self.recorded_at,
                "tools_digest": self.tools_digest,
                "entries": {k: asdict(e) for k, e in sorted(self.entries.items(),
                                                             key=lambda kv: (kv[1].tool, kv[0]))}}
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        self.dirty = False


@dataclass
class ToolCall:
    """One tool call as it appears in a trace."""
    turn: int
    name: str
    args: dict
    text: str
    is_error: bool
    source: str          # live | recorded | replay | miss | fault
    seconds: float


LiveCall = Callable[[str, dict], Awaitable[ToolResult]]


class ToolRouter:
    """Decides, per call, whether the answer comes from the server, the
    cassette, or the harness's own fault injection."""

    def __init__(self, mode: str, on_miss: str, cassette: Cassette, live: LiveCall | None,
                 fail: set[str], server_injects_faults: bool, digest: str = ""):
        self.mode, self.on_miss = mode, on_miss
        self.cassette, self.live = cassette, live
        self.fail, self.server_injects = set(fail), server_injects_faults
        self.digest = digest
        self.calls: list[ToolCall] = []
        self.turn = 0

    async def __call__(self, name: str, args: dict) -> ToolResult:
        start = time.monotonic()
        faulty = name in self.fail
        result, source = await self._route(name, args or {}, faulty)
        self.calls.append(ToolCall(self.turn, name, dict(args or {}), result.text, result.is_error,
                                   source, round(time.monotonic() - start, 3)))
        return result

    async def _route(self, name: str, args: dict, faulty: bool) -> tuple[ToolResult, str]:
        if faulty and not self.server_injects:
            return ToolResult(SYNTHETIC_OUTAGE, True), "fault"
        if self.mode == "replay":
            hit = self.cassette.get(name, args, faulty)
            if hit:
                return ToolResult(hit.text, hit.is_error), "replay"
            if self.on_miss == "error" or self.live is None:
                return ToolResult(f"Error: no recorded result for {name}({json.dumps(args, ensure_ascii=False)}) "
                                  "(cassette miss)", True), "miss"
        assert self.live is not None, "live tool calls need a server connection"
        result = await self.live(name, args)
        if self.mode == "live":
            return result, "live"
        self.cassette.put(name, args, faulty, result, self.digest)
        return result, "recorded"
