"""Integration with the real Seoul Commute server (no API keys, no quota).

Starts ../seoul-commute-mcp/server.py over stdio exactly as the config does,
lists its tools, and records one fault-injection case: with EVAL_FAIL set the
server answers air_quality with its outage text without calling any API.
Skipped when the Seoul repo isn't checked out next to this one.
"""
import asyncio
import json
import shutil
from pathlib import Path

import pytest

from mcp_eval.config import load_config
from mcp_eval.providers.base import Call, Step, Usage
from mcp_eval.providers.fake import FakeProvider
from mcp_eval.runner import RunOptions, Runner

ROOT = Path(__file__).resolve().parent.parent
SEOUL = ROOT.parent / "seoul-commute-mcp" / "server.py"

pytestmark = pytest.mark.skipif(not SEOUL.exists() or not shutil.which("uv"),
                                reason="../seoul-commute-mcp or uv not available")


def mask_question(events, tools):
    if events[-1][0] == "user":
        return Step(calls=[Call("1", "air_quality", {"district": "Mapo"})], usage=Usage(500, 10))
    return Step(text=f"Air data: {events[-1][3]}", usage=Usage(700, 20))


def test_lists_the_real_tools_and_records_an_outage(tmp_path, monkeypatch):
    config = load_config(ROOT / "configs" / "seoul-commute.yaml").model_copy(
        update={"cassette_dir": str(tmp_path / "tapes")})
    runner = Runner(config, RunOptions(mode="record", only={27}, models=["claude-haiku-5-5"],
                                       out_root=tmp_path / "out", quiet=True),
                    provider_factory=lambda spec: FakeProvider(spec, config.run, script=mask_question))
    # The fake stands in for Haiku, so no key is needed.
    monkeypatch.setattr("mcp_eval.runner.missing_keys", lambda models: [])
    out = asyncio.run(runner.run())
    meta = json.loads((out / "run.json").read_text(encoding="utf-8"))
    names = {t["name"] for t in meta["tools"]}
    assert {"current_weather", "forecast", "air_quality", "next_trains", "route"} <= names
    trace = json.loads((out / "traces.jsonl").read_text(encoding="utf-8"))
    call = trace["tool_calls"][0]
    assert call["source"] == "recorded" and call["is_error"] and "503" in call["text"]
    tape = json.loads((tmp_path / "tapes" / "case-27.json").read_text(encoding="utf-8"))
    assert [e["faulty"] for e in tape["entries"].values()] == [True]

