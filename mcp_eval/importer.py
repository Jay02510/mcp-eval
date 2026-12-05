"""Import the Seoul Commute repo's `evals/cases.json` into the YAML case format.

    uv run mcp-eval import-seoul ../seoul-commute-mcp/evals/cases.json \
        --overlay imports/seoul-commute-overlay.yaml \
        --out cases/seoul-commute/imported.yaml

The check fields (tools_all, min_calls, args, must, must_not, grounded, fail)
are copied unchanged, so the imported cases test exactly what the Seoul suite
tests. `notes` is kept as is. The source file has no `why` or `judge`, so
those come from an overlay file keyed by case id; if a case has no `why` in
the overlay, its `notes` is used, and if it has neither the import fails
(every case needs a reason). Re-running the import overwrites the output, so
edit the overlay, not the generated file.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from mcp_eval.cases import Case, CaseLoadError, dump_cases, parse_cases

# Fields copied straight from cases.json. Anything else in a source case is an
# error, so a new check type added to the Seoul repo is noticed, not dropped.
COPIED = ("id", "category", "question", "tools_all", "tools_none", "min_calls", "args",
          "must", "must_not", "grounded", "fail", "turns", "notes")
OVERLAY_FIELDS = ("why", "judge")


def load_overlay(path: Path | str | None) -> dict[int, dict]:
    if path is None:
        return {}
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise CaseLoadError([f"{path}: expected a mapping of case id to fields"])
    errors, out = [], {}
    for key, fields in data.items():
        if not isinstance(key, int) or not isinstance(fields, dict):
            errors.append(f"{path}: entry {key!r} must be `<id>: {{why: ..., judge: ...}}`")
            continue
        extra = set(fields) - set(OVERLAY_FIELDS)
        if extra:
            errors.append(f"{path}: id {key}: unknown overlay field(s) {sorted(extra)}")
        out[key] = fields
    if errors:
        raise CaseLoadError(errors)
    return out


def convert(source: dict, overlay: dict[int, dict] | None = None) -> list[Case]:
    """cases.json content (with a top-level "cases" list) to validated Cases."""
    overlay = overlay or {}
    raw_cases = source.get("cases") if isinstance(source, dict) else None
    if not isinstance(raw_cases, list):
        raise CaseLoadError(['source: expected {"cases": [...]}'])
    errors, rows = [], []
    for raw in raw_cases:
        cid = raw.get("id")
        unknown = set(raw) - set(COPIED)
        if unknown:
            errors.append(f"source id {cid}: unknown field(s) {sorted(unknown)}; "
                          "extend the importer and the schema first")
            continue
        row = {k: raw[k] for k in COPIED if k in raw}
        extra = overlay.get(cid, {})
        row["why"] = extra.get("why") or raw.get("notes") or ""
        if extra.get("judge"):
            row["judge"] = extra["judge"]
        if not row["why"].strip():
            errors.append(f"source id {cid}: no `why` in the overlay and no `notes` to fall back on")
            continue
        rows.append(row)
    unused = sorted(set(overlay) - {r.get("id") for r in raw_cases})
    if unused:
        errors.append(f"overlay ids not in the source: {unused}")
    cases, errs = parse_cases(rows, "import")
    errors += errs
    if errors:
        raise CaseLoadError(errors)
    return cases


def import_seoul(cases_json: Path | str, out: Path | str, overlay: Path | str | None = None) -> list[Case]:
    cases_json = Path(cases_json)
    source = json.loads(cases_json.read_text(encoding="utf-8"))
    cases = convert(source, load_overlay(overlay))
    header = (f"Imported from seoul-commute-mcp/evals/cases.json ({len(cases)} cases)\n"
              "by `mcp-eval import-seoul`. Do not edit by hand: re-running the import\n"
              "overwrites this file. Change `why` and `judge` in the overlay\n"
              f"({Path(overlay).as_posix() if overlay else 'none given'}) and the checks in the Seoul repo.")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(dump_cases(cases, header), encoding="utf-8")
    return cases
