"""Test cases: the schema, the YAML loader and validation (docs/DESIGN.md).

A case file is a YAML list of cases. Field names follow the Seoul repo's
`evals/cases.json`, so those cases import without rewriting
(`mcp_eval.importer`). Loading is strict: unknown fields, bad regexes,
duplicate ids and contradictory checks are errors, reported with the file and
case they came from, so a typo never turns into a check that silently passes.
"""
from __future__ import annotations

import glob
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class Case(BaseModel):
    """One question plus the checks that decide whether the model handled it.

    Multi-turn cases: `question` is the first user message and each entry of
    `turns` is a follow-up user message, sent after the model's previous answer.
    Tool checks (`tools_all`, `tools_none`, `min_calls`, `args`) cover every tool
    call in the conversation; answer checks (`must`, `must_not`, `grounded`)
    apply to the final answer.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int = Field(ge=1)
    category: str = Field(min_length=1)
    question: str = Field(min_length=1)
    why: str = Field(min_length=1, description="One line: the failure this case catches.")
    tools_all: list[str] = []          # each must be called at least once
    tools_none: list[str] = []         # must not be called
    min_calls: dict[str, int] = {}     # {"current_weather": 2}
    args: dict[str, dict[str, str]] = {}   # {"route": {"from_station": "^공덕$"}}
    must: list[str] = []               # regexes the final answer must match
    must_not: list[str] = []           # regexes the final answer must not match
    grounded: bool = False             # numbers with units must appear in tool results
    fail: list[str] = []               # tools that simulate an outage in this case
    judge: str = ""                    # case-specific rubric for the judge model
    turns: list[str] = []              # follow-up user messages (multi-turn)
    notes: str = ""                    # free text for humans (kept from the Seoul set)
    draft: bool = False                # written but not yet reviewed by a human

    @field_validator("category", "question", "why")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("must", "must_not")
    @classmethod
    def _answer_regexes_compile(cls, v: list[str]) -> list[str]:
        for rx in v:
            _compile(rx)
        return v

    @field_validator("args")
    @classmethod
    def _arg_regexes_compile(cls, v: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
        for tool, wanted in v.items():
            if not wanted:
                raise ValueError(f"args for {tool!r} is empty")
            for arg, rx in wanted.items():
                _compile(rx, f"{tool}.{arg}")
        return v

    @field_validator("min_calls")
    @classmethod
    def _positive_counts(cls, v: dict[str, int]) -> dict[str, int]:
        for tool, n in v.items():
            if n < 1:
                raise ValueError(f"min_calls for {tool!r} must be at least 1, got {n}")
        return v

    @field_validator("turns")
    @classmethod
    def _turns_not_blank(cls, v: list[str]) -> list[str]:
        if any(not t.strip() for t in v):
            raise ValueError("a follow-up turn is blank")
        return v

    @model_validator(mode="after")
    def _consistent(self) -> "Case":
        none = set(self.tools_none)
        required = set(self.tools_all) | set(self.min_calls) | set(self.args)
        clash = sorted(required & none)
        if clash:
            raise ValueError(f"tools both required and forbidden: {clash}")
        return self

    def tools_mentioned(self) -> set[str]:
        """Every tool name the case refers to, for checking against a server."""
        return (set(self.tools_all) | set(self.tools_none) | set(self.min_calls)
                | set(self.args) | set(self.fail))


def _compile(rx: str, where: str = "") -> None:
    try:
        re.compile(rx)
    except re.error as e:
        raise ValueError(f"bad regex {rx!r}{' in ' + where if where else ''}: {e}") from None


class CaseLoadError(Exception):
    """One or more case files are invalid. `errors` lists every problem found."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__(f"{len(errors)} problem(s) in case files:\n" + "\n".join(f"- {e}" for e in errors))


def _describe(err: ValidationError) -> str:
    parts = []
    for e in err.errors():
        loc = ".".join(str(x) for x in e["loc"]) or "case"
        parts.append(f"{loc}: {e['msg']}")
    return "; ".join(parts)


def parse_cases(data: Any, source: str = "<data>") -> tuple[list[Case], list[str]]:
    """Validate already-parsed YAML (a list of mappings). Returns (cases, errors)."""
    if data is None:
        return [], []
    if not isinstance(data, list):
        return [], [f"{source}: expected a list of cases, got {type(data).__name__}"]
    cases, errors = [], []
    for i, raw in enumerate(data):
        label = f"{source}[{i}]" + (f" (id {raw.get('id')})" if isinstance(raw, dict) and "id" in raw else "")
        if not isinstance(raw, dict):
            errors.append(f"{label}: expected a mapping, got {type(raw).__name__}")
            continue
        try:
            cases.append(Case.model_validate(raw))
        except ValidationError as e:
            errors.append(f"{label}: {_describe(e)}")
    return cases, errors


def expand(patterns: list[str], base: Path | str = ".") -> list[Path]:
    """Glob patterns (relative to `base`) to a sorted, de-duplicated file list."""
    base = Path(base)
    files: dict[Path, None] = {}
    for pat in patterns:
        full = pat if Path(pat).is_absolute() else str(base / pat)
        for f in sorted(glob.glob(full)):
            files[Path(f)] = None
    return list(files)


def load_cases(patterns: list[str] | str, base: Path | str = ".") -> list[Case]:
    """Load and validate every case in the files matching `patterns`.

    Raises CaseLoadError listing every problem (not just the first), including
    patterns that match nothing and ids used more than once.
    """
    if isinstance(patterns, str):
        patterns = [patterns]
    errors: list[str] = []
    cases: list[Case] = []
    seen: dict[int, str] = {}
    for pat in patterns:
        if not expand([pat], base):
            errors.append(f"no case files match {pat!r}")
    for path in expand(patterns, base):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            errors.append(f"{path}: invalid YAML: {e}")
            continue
        found, errs = parse_cases(data, str(path))
        errors += errs
        for c in found:
            if c.id in seen:
                errors.append(f"{path}: id {c.id} already used in {seen[c.id]}")
            else:
                seen[c.id] = str(path)
                cases.append(c)
    if errors:
        raise CaseLoadError(errors)
    return sorted(cases, key=lambda c: c.id)


def load_config_cases(config_path: Path | str) -> list[Case]:
    """Load the cases listed under `cases:` in a target config. Globs are
    relative to the repo root, taken as the config folder's parent."""
    config_path = Path(config_path)
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    patterns = config.get("cases") or []
    if not patterns:
        raise CaseLoadError([f"{config_path}: no `cases:` patterns"])
    return load_cases(patterns, config_path.resolve().parent.parent)


def unknown_tools(cases: list[Case], tool_names: set[str]) -> list[str]:
    """Problems for cases that name tools the server does not have. Run this
    once the runner has listed the server's tools (Phase 2)."""
    return [f"case {c.id}: unknown tool(s) {sorted(c.tools_mentioned() - tool_names)}"
            for c in cases if c.tools_mentioned() - tool_names]


# Field order for writing cases back to YAML: the order in docs/DESIGN.md.
FIELD_ORDER = list(Case.model_fields)


def to_yaml_dict(case: Case) -> dict:
    """A case as a plain dict in schema order, leaving out empty/default fields."""
    out = {}
    for name in FIELD_ORDER:
        value = getattr(case, name)
        if name in ("id", "category", "question", "why") or value not in ("", [], {}, False):
            out[name] = value
    return out


def dump_cases(cases: list[Case], header: str = "") -> str:
    """YAML text for a case file: block style per case, short lists inline."""
    body = yaml.safe_dump([to_yaml_dict(c) for c in cases], allow_unicode=True,
                          sort_keys=False, default_flow_style=None, width=4096)
    # A blank line between cases, for readability.
    body = re.sub(r"\n(?=- id: )", "\n\n", body)
    head = "".join(f"# {line}\n".replace("# \n", "#\n") for line in header.splitlines())
    return head + ("\n" if head else "") + body
