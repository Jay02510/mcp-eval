"""Case schema, loader and validation."""
import textwrap
from pathlib import Path

import pytest
import yaml

from mcp_eval.cases import (Case, CaseLoadError, dump_cases, load_cases, load_config_cases,
                            parse_cases, unknown_tools)

ROOT = Path(__file__).resolve().parent.parent
# The Seoul Commute server's tools (server.py, 2026-12-04). The runner will
# read the real list from the server in Phase 2.
SEOUL_TOOLS = {"current_weather", "forecast", "air_quality", "next_trains", "route", "list_districts"}

MINIMAL = {"id": 1, "category": "weather", "question": "Weather in Mapo?", "why": "District mapping."}


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(textwrap.dedent(text), encoding="utf-8")
    return p


def test_minimal_case_gets_defaults():
    c = Case.model_validate(MINIMAL)
    assert c.tools_all == [] and c.min_calls == {} and c.grounded is False
    assert c.turns == [] and c.draft is False and c.judge == ""


def test_full_design_example_validates():
    # The example from docs/DESIGN.md, field for field.
    c = Case.model_validate({
        "id": 17, "category": "route", "question": "How do I get from Gongdeok to Gangnam?",
        "why": "Route facts must come from the route tool, never from memory.",
        "tools_all": ["route"], "tools_none": [], "min_calls": {},
        "args": {"route": {"from_station": "^공덕$", "to_station": "^강남$"}},
        "must": [], "must_not": [], "grounded": True, "fail": [],
        "judge": "Gives the transfers and total time from the tool; names the stations used.",
        "turns": [],
    })
    assert c.args["route"]["to_station"] == "^강남$"


@pytest.mark.parametrize("change, message", [
    ({"why": ""}, "why"),                              # every case needs a reason
    ({"why": "   "}, "blank"),
    ({"question": ""}, "question"),
    ({"id": 0}, "id"),
    ({"tool_all": ["route"]}, "tool_all"),             # typo in a field name
    ({"must": ["(unclosed"]}, "bad regex"),
    ({"must_not": ["[a-"]}, "bad regex"),
    ({"args": {"route": {"from_station": "(?P<"}}}, "route.from_station"),
    ({"args": {"route": {}}}, "empty"),
    ({"min_calls": {"route": 0}}, "at least 1"),
    ({"tools_all": ["route"], "tools_none": ["route"]}, "both required and forbidden"),
    ({"min_calls": {"route": 1}, "tools_none": ["route"]}, "both required and forbidden"),
    ({"turns": ["ok", " "]}, "blank"),
    ({"grounded": "maybe"}, "grounded"),
])
def test_invalid_cases_are_rejected(change, message):
    cases, errors = parse_cases([{**MINIMAL, **change}], "t.yaml")
    assert not cases
    assert len(errors) == 1 and message in errors[0] and "t.yaml[0]" in errors[0]


def test_parse_reports_every_bad_case_not_just_the_first():
    data = [MINIMAL, {**MINIMAL, "id": 2, "why": ""}, "not a mapping", {**MINIMAL, "id": 3, "nope": 1}]
    cases, errors = parse_cases(data, "f.yaml")
    assert [c.id for c in cases] == [1]
    assert len(errors) == 3
    assert "(id 2)" in errors[0]


def test_parse_rejects_non_list():
    _, errors = parse_cases({"id": 1}, "f.yaml")
    assert "expected a list" in errors[0]


def test_load_cases_across_files_sorted(tmp_path):
    write(tmp_path, "b.yaml", """\
        - id: 5
          category: route
          question: q5
          why: w5
        """)
    write(tmp_path, "a.yaml", """\
        - id: 2
          category: air
          question: q2
          why: w2
          tools_all: [air_quality]
        """)
    cases = load_cases("*.yaml", tmp_path)
    assert [c.id for c in cases] == [2, 5]


def test_load_cases_rejects_duplicate_ids(tmp_path):
    for name in ("a.yaml", "b.yaml"):
        write(tmp_path, name, "- {id: 7, category: x, question: q, why: w}\n")
    with pytest.raises(CaseLoadError) as e:
        load_cases("*.yaml", tmp_path)
    assert "id 7 already used" in str(e.value)


def test_load_cases_reports_bad_yaml_and_empty_patterns(tmp_path):
    write(tmp_path, "bad.yaml", "- id: 1\n  question: [unclosed\n")
    with pytest.raises(CaseLoadError) as e:
        load_cases(["*.yaml", "missing/*.yaml"], tmp_path)
    assert len(e.value.errors) == 2
    assert any("invalid YAML" in m for m in e.value.errors)
    assert any("no case files match" in m for m in e.value.errors)


def test_empty_file_is_allowed(tmp_path):
    write(tmp_path, "empty.yaml", "# nothing yet\n")
    assert load_cases("*.yaml", tmp_path) == []


def test_dump_round_trips():
    c = Case.model_validate({**MINIMAL, "args": {"route": {"from_station": r"^서울(역)?$"}},
                             "must": [r"(?i)won|원|\d+"], "turns": ["And Gangnam?"], "draft": True})
    text = dump_cases([c], "header line")
    assert text.startswith("# header line\n")
    loaded, errors = parse_cases(yaml.safe_load(text))
    assert not errors and loaded == [c]
    assert "grounded" not in text   # defaults are left out


def test_unknown_tools():
    good = Case.model_validate({**MINIMAL, "tools_all": ["route"]})
    bad = Case.model_validate({**MINIMAL, "id": 2, "fail": ["routes"]})
    assert unknown_tools([good, bad], SEOUL_TOOLS) == ["case 2: unknown tool(s) ['routes']"]


# --- the real case set ------------------------------------------------------

@pytest.fixture(scope="module")
def seoul_cases():
    return load_config_cases(ROOT / "configs" / "seoul-commute.yaml")


def test_seoul_cases_load(seoul_cases):
    ids = [c.id for c in seoul_cases]
    assert set(range(1, 34)) <= set(ids)          # all 33 imported cases
    assert all(c.why for c in seoul_cases)        # every case says what it catches


def test_seoul_cases_only_name_real_tools(seoul_cases):
    assert unknown_tools(seoul_cases, SEOUL_TOOLS) == []


def test_new_cases_are_marked_draft(seoul_cases):
    new = [c for c in seoul_cases if c.id > 100]
    assert new and all(c.draft for c in new)
    cats = {c.category for c in new}
    assert {"ambiguous", "multiturn", "no_tool"} <= cats
    assert any(c.turns for c in new)
