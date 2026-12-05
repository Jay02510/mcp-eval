"""Cassette keys, storage and the record / replay / live routing."""
import asyncio

from mcp_eval.cassettes import SYNTHETIC_OUTAGE, Cassette, ToolRouter, call_key
from mcp_eval.mcp_client import ToolResult


def run(coro):
    return asyncio.run(coro)


def live_tool(log):
    async def call(name, args):
        log.append((name, args))
        return ToolResult(f"live {name} {args}", False)
    return call


def test_key_ignores_order_and_spaces_but_not_values():
    assert call_key("route", {"a": " 공덕", "b": "강남"}) == call_key("route", {"b": "강남", "a": "공덕 "})
    assert call_key("route", {"a": "공덕"}) != call_key("route", {"a": "Gongdeok"})
    assert call_key("weather", {"d": "Mapo"}) != call_key("weather", {"d": "Mapo"}, faulty=True)


def test_record_then_replay_round_trip(tmp_path):
    log = []
    tape = Cassette.load(tmp_path, 7)
    router = ToolRouter("record", "error", tape, live_tool(log), set(), False, digest="abc")
    r = run(router("weather", {"district": "Mapo"}))
    assert r.text == "live weather {'district': 'Mapo'}" and router.calls[0].source == "recorded"
    tape.save()

    again = Cassette.load(tmp_path, 7)
    assert again.recorded and again.tools_digest == "abc" and len(again.entries) == 1
    replay = ToolRouter("replay", "error", again, None, set(), False)
    r2 = run(replay("weather", {"district": " Mapo "}))
    assert r2.text == r.text and replay.calls[0].source == "replay"
    assert log == [("weather", {"district": "Mapo"})]          # replay never called the tool


def test_replay_miss_is_an_error_by_default(tmp_path):
    router = ToolRouter("replay", "error", Cassette.load(tmp_path, 1), None, set(), False)
    r = run(router("route", {"from_station": "Gongdeok"}))
    assert r.is_error and "cassette miss" in r.text and router.calls[0].source == "miss"


def test_replay_miss_can_go_live_and_is_saved(tmp_path):
    log = []
    tape = Cassette.load(tmp_path, 1)
    router = ToolRouter("replay", "live", tape, live_tool(log), set(), False)
    run(router("route", {"from_station": "Gongdeok"}))
    tape.save()
    assert log and Cassette.load(tmp_path, 1).get("route", {"from_station": "Gongdeok"}, False)


def test_live_mode_saves_nothing(tmp_path):
    tape = Cassette.load(tmp_path, 1)
    router = ToolRouter("live", "error", tape, live_tool([]), set(), False)
    run(router("weather", {"district": "Mapo"}))
    tape.save()
    assert not (tmp_path / "case-1.json").exists() and router.calls[0].source == "live"


def test_synthetic_fault_without_server_support(tmp_path):
    log = []
    router = ToolRouter("record", "error", Cassette.load(tmp_path, 1), live_tool(log), {"weather"}, False)
    r = run(router("weather", {"district": "Mapo"}))
    assert r.is_error and r.text == SYNTHETIC_OUTAGE and router.calls[0].source == "fault"
    assert not log


def test_server_fault_is_recorded_under_its_own_key(tmp_path):
    async def down(name, args):
        return ToolResult("Error: HTTP 503", True)
    tape = Cassette.load(tmp_path, 1)
    run(ToolRouter("record", "error", tape, down, {"weather"}, True)("weather", {"district": "Mapo"}))
    assert tape.get("weather", {"district": "Mapo"}, faulty=True).is_error
    assert tape.get("weather", {"district": "Mapo"}, faulty=False) is None


def test_started_cassette_with_no_calls_counts_as_recorded(tmp_path):
    tape = Cassette.load(tmp_path, 4)
    tape.start()
    tape.save()
    again = Cassette.load(tmp_path, 4)
    assert again.recorded and not again.entries
