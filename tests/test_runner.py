"""Whole runs against an in-process MCP server with a scripted model."""
import asyncio
import json

import pytest

from mcp_eval.config import ConfigError, load_config
from mcp_eval.providers.fake import FakeProvider
from mcp_eval.runner import RunError, RunOptions, Runner
from tests.helpers import make_project, scripted_model, target_for


def runner(cfg_path, server_calls, **opts):
    config = load_config(cfg_path)
    factory = lambda spec: FakeProvider(spec, config.run, script=scripted_model)  # noqa: E731
    return Runner(config, RunOptions(quiet=True, out_root=cfg_path.parent.parent / "out", **opts),
                  provider_factory=factory, target_factory=target_for(server_calls))


def read(out):
    meta = json.loads((out / "run.json").read_text(encoding="utf-8"))
    traces = [json.loads(line) for line in (out / "traces.jsonl").read_text(encoding="utf-8").splitlines()]
    return meta, {t["case_id"]: t for t in traces}


def test_record_then_replay_without_touching_the_server(tmp_path):
    cfg = make_project(tmp_path)
    calls = []
    out = asyncio.run(runner(cfg, calls, mode="record").run())
    meta, traces = read(out)
    assert meta["status"] == "complete" and meta["mode"] == "record"
    assert [t["name"] for t in meta["tools"]] == ["weather", "route"]
    assert traces[1]["answer"] == "Answer: Mapo: 9°C, no rain"
    assert traces[2]["answers"][1].startswith("Answer: 공덕 -> 강남")       # multi-turn follow-up
    assert [c["turn"] for c in traces[2]["tool_calls"]] == [0, 1]
    assert traces[3]["tool_calls"][0]["is_error"]                          # fault via the server's switch
    assert traces[4]["tool_calls"] == [] and traces[4]["status"] == "ok"
    recorded = len(calls)
    assert recorded == 4                     # weather, route x2, weather (failing)
    assert (tmp_path / "cassettes" / "t" / "case-4.json").exists()        # recorded, though no tool ran

    calls_before = list(calls)
    out2 = asyncio.run(runner(cfg, calls).run())   # config default: replay
    meta2, traces2 = read(out2)
    # Only the one tool listing at the start touches the server; no tool calls.
    assert calls == calls_before
    assert {c["source"] for t in traces2.values() for c in t["tool_calls"]} == {"replay"}
    for cid in traces:
        assert traces2[cid]["answers"] == traces[cid]["answers"]
    assert traces2[3]["tool_calls"][0]["text"].startswith("Error: HTTP 503")
    assert traces2[1]["now"] == traces[1]["now"]   # replay uses the recording time


def test_replay_without_cassettes_spends_nothing(tmp_path):
    out = asyncio.run(runner(make_project(tmp_path), []).run())
    meta, traces = read(out)
    assert {t["status"] for t in traces.values()} == {"no_cassette"}
    assert meta["totals"]["fake-script"]["no_cassette"] == 4 and meta["spent_usd"] == 0


def test_usage_and_cost_in_traces(tmp_path):
    out = asyncio.run(runner(make_project(tmp_path), [], mode="live", only={1}).run())
    meta, traces = read(out)
    t = traces[1]
    assert t["usage"] == {"input": 1800, "output": 110, "thinking": 50, "cached": 0}
    assert t["model_calls"] == 2
    assert t["cost_usd"] == pytest.approx((1800 * 1.0 + 160 * 2.0) / 1e6)
    assert meta["totals"]["fake-script"]["cost_usd"] == t["cost_usd"]
    assert not (tmp_path / "cassettes").exists()              # live saves nothing


def test_cost_ceiling_stops_the_run(tmp_path):
    cfg = make_project(tmp_path, run_extra="cost_ceiling_usd: 0.000001")
    out = asyncio.run(runner(cfg, [], mode="live").run())
    meta, traces = read(out)
    assert meta["status"] == "stopped" and "cost ceiling" in meta["stop_reason"]
    assert list(traces) == [1]


def test_repeats_and_case_selection(tmp_path):
    out = asyncio.run(runner(make_project(tmp_path), [], mode="live", only={1, 4}, repeats=2).run())
    lines = (out / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    assert [(json.loads(x)["case_id"], json.loads(x)["repeat"]) for x in lines] == [(1, 1), (1, 2), (4, 1), (4, 2)]


def test_synthetic_fault_when_server_has_no_switch(tmp_path):
    calls = []
    cfg = make_project(tmp_path, server_extra="")
    out = asyncio.run(runner(cfg, calls, mode="record", only={3}).run())
    _, traces = read(out)
    call = traces[3]["tool_calls"][0]
    assert call["source"] == "fault" and "simulated outage" in call["text"] and not calls


def test_unknown_tool_in_cases_stops_before_running(tmp_path):
    cfg = make_project(tmp_path)
    (tmp_path / "cases" / "bad.yaml").write_text(
        "- {id: 9, category: x, question: q, why: w, tools_all: [nope]}\n", encoding="utf-8")
    with pytest.raises(RunError, match="nope"):
        asyncio.run(runner(cfg, []).run())


def test_missing_api_key_stops_before_running(tmp_path, monkeypatch):
    cfg = make_project(tmp_path)
    text = cfg.read_text().replace("- {provider: fake, model: fake-script}",
                                   "- {provider: anthropic, model: claude-haiku-5-5}")
    cfg.write_text(text)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RunError, match="ANTHROPIC_API_KEY"):
        asyncio.run(runner(cfg, []).run())


def test_bad_selection(tmp_path):
    cfg = make_project(tmp_path)
    with pytest.raises(RunError, match="no such case"):
        asyncio.run(runner(cfg, [], only={99}).run())
    with pytest.raises(RunError, match="not in the config"):
        asyncio.run(runner(cfg, [], models=["gpt"]).run())


def test_config_rejects_unknown_keys(tmp_path):
    cfg = make_project(tmp_path, run_extra="repeat: 3")
    with pytest.raises(ConfigError, match="repeat"):
        load_config(cfg)


def test_gives_up_on_a_model_that_never_answers(tmp_path):
    from mcp_eval.providers.base import ProviderError
    cfg = make_project(tmp_path)
    config = load_config(cfg)
    tried = []

    def dead(events, tools):
        tried.append(1)
        raise ProviderError("no answer within 90s")
    r = Runner(config, RunOptions(quiet=True, mode="live", out_root=tmp_path / "out"),
               provider_factory=lambda spec: FakeProvider(spec, config.run, script=dead),
               target_factory=target_for([]))
    out = asyncio.run(r.run())
    meta, traces = read(out)
    assert [traces[i]["status"] for i in (1, 2, 3, 4)] == ["error", "error", "error", "skipped"]
    assert len(tried) == 3 and meta["totals"]["fake-script"]["skipped"] == 1


def test_ping(tmp_path):
    from mcp_eval.providers.base import ProviderError
    from mcp_eval.runner import ping
    config = load_config(make_project(tmp_path))
    good = asyncio.run(ping(config, config.models,
                            lambda spec: FakeProvider(spec, config.run, script=scripted_model)))
    assert good[0]["ok"]

    def broken(events, tools):
        raise ProviderError("HTTP 404 NOT_FOUND: model not found")
    bad = asyncio.run(ping(config, config.models, lambda spec: FakeProvider(spec, config.run, script=broken)))
    assert not bad[0]["ok"] and "404" in bad[0]["error"]


def test_daily_quota_skips_the_rest_of_the_model(tmp_path):
    from mcp_eval.providers.base import QuotaExhausted
    config = load_config(make_project(tmp_path))
    tried = []

    def capped(events, tools):
        tried.append(1)
        raise QuotaExhausted("daily quota used up")
    r = Runner(config, RunOptions(quiet=True, mode="live", out_root=tmp_path / "out"),
               provider_factory=lambda spec: FakeProvider(spec, config.run, script=capped),
               target_factory=target_for([]))
    _, traces = read(asyncio.run(r.run()))
    assert [traces[i]["status"] for i in (1, 2, 3, 4)] == ["error", "skipped", "skipped", "skipped"]
    assert len(tried) == 1
