"""CLI commands built so far."""
from pathlib import Path

from mcp_eval.cli import main

ROOT = Path(__file__).resolve().parent.parent


def test_validate_real_config(capsys):
    assert main(["validate", str(ROOT / "configs" / "seoul-commute.yaml")]) == 0
    out = capsys.readouterr().out
    assert "cases OK" in out and "drafts awaiting review" in out


def test_validate_bad_config(tmp_path, capsys):
    (tmp_path / "configs").mkdir()
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "x.yaml").write_text("- {id: 1, category: c, question: q, why: ''}\n")
    cfg = tmp_path / "configs" / "t.yaml"
    cfg.write_text("cases: [cases/*.yaml]\n")
    assert main(["validate", str(cfg)]) == 1
    assert "why" in capsys.readouterr().err


def test_unbuilt_command_says_so(capsys):
    assert main(["run"]) == 1
    assert "not built yet" in capsys.readouterr().err
