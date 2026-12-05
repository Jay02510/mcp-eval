"""Importer for seoul-commute-mcp/evals/cases.json."""
import json
from pathlib import Path

import pytest
import yaml

from mcp_eval.cases import CaseLoadError, load_cases
from mcp_eval.importer import COPIED, convert, import_seoul, load_overlay

ROOT = Path(__file__).resolve().parent.parent
SEOUL_JSON = ROOT.parent / "seoul-commute-mcp" / "evals" / "cases.json"
OVERLAY = ROOT / "imports" / "seoul-commute-overlay.yaml"
IMPORTED = ROOT / "cases" / "seoul-commute" / "imported.yaml"

SOURCE = {"cases": [
    {"id": 1, "category": "weather", "question": "Weather in Mapo?",
     "tools_all": ["current_weather"], "args": {"current_weather": {"district": "(?i)mapo|마포"}}},
    {"id": 2, "category": "failure", "question": "Mask in Mapo?", "fail": ["air_quality"],
     "tools_all": ["air_quality"], "must": ["(?i)unavailable"], "notes": "Outage: must say so."},
]}


def test_convert_copies_checks_and_uses_overlay():
    cases = convert(SOURCE, {1: {"why": "District mapping.", "judge": "Current only."}})
    one, two = cases
    assert one.why == "District mapping." and one.judge == "Current only."
    assert one.args == SOURCE["cases"][0]["args"]
    assert two.why == "Outage: must say so."     # falls back to notes
    assert two.notes == "Outage: must say so."
    assert two.fail == ["air_quality"]


def test_convert_needs_a_reason_for_every_case():
    with pytest.raises(CaseLoadError) as e:
        convert(SOURCE, {})
    assert "source id 1: no `why`" in str(e.value)


def test_convert_rejects_unknown_source_fields():
    src = {"cases": [{**SOURCE["cases"][1], "max_calls": {"route": 1}}]}
    with pytest.raises(CaseLoadError) as e:
        convert(src, {})
    assert "max_calls" in str(e.value)


def test_convert_rejects_overlay_ids_not_in_source():
    with pytest.raises(CaseLoadError) as e:
        convert(SOURCE, {1: {"why": "x"}, 99: {"why": "y"}})
    assert "[99]" in str(e.value)


def test_overlay_rejects_unknown_fields(tmp_path):
    p = tmp_path / "o.yaml"
    p.write_text("1: {why: x, rubric: y}\n", encoding="utf-8")
    with pytest.raises(CaseLoadError):
        load_overlay(p)


def test_import_writes_loadable_yaml(tmp_path):
    src = tmp_path / "cases.json"
    src.write_text(json.dumps(SOURCE, ensure_ascii=False), encoding="utf-8")
    ov = tmp_path / "o.yaml"
    ov.write_text("1: {why: District mapping.}\n", encoding="utf-8")
    out = tmp_path / "out" / "imported.yaml"
    written = import_seoul(src, out, ov)
    assert load_cases(str(out)) == written


needs_seoul = pytest.mark.skipif(not SEOUL_JSON.exists(), reason="../seoul-commute-mcp not checked out")


@needs_seoul
def test_real_import_keeps_every_check():
    source = json.loads(SEOUL_JSON.read_text(encoding="utf-8"))["cases"]
    cases = {c.id: c for c in convert({"cases": source}, load_overlay(OVERLAY))}
    assert len(source) == len(cases) == 33
    for raw in source:
        c = cases[raw["id"]]
        for field in COPIED:
            if field in raw:
                assert getattr(c, field) == raw[field], (raw["id"], field)


@needs_seoul
def test_committed_import_is_up_to_date(tmp_path):
    """imported.yaml must match a fresh import; if not, rerun `mcp-eval import-seoul`."""
    fresh = tmp_path / "imported.yaml"
    import_seoul(SEOUL_JSON, fresh, OVERLAY.relative_to(ROOT))
    assert yaml.safe_load(fresh.read_text(encoding="utf-8")) == yaml.safe_load(IMPORTED.read_text(encoding="utf-8"))
