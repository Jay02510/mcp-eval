# MCP Eval: Build Guide

A step-by-step record of how this project was built, written so it can be
replicated from scratch on a new machine.

**How this file is maintained:** every time a step is completed, it is added
here with (1) what we did, (2) the exact commands, (3) why, and (4) any
gotchas. New terms go in the Glossary. Changes are logged in the Changelog at
the bottom. `PROGRESS.md` is the short checklist; this file is the long
explanation; `docs/DESIGN.md` holds the design and the decisions.

---

## Glossary

| Term | Meaning |
|---|---|
| **Eval (evaluation)** | A repeatable test of a model's behaviour: fixed questions, automatic checks, a score you can compare between runs. |
| **Test case** | One question plus the checks that decide whether the answer and tool calls were right. |
| **Trace** | The full record of one case: every message, tool call, argument, tool result, token count and timing. |
| **Cassette** | A saved set of tool results. In replay mode the harness answers tool calls from the cassette instead of calling the real API, so runs are identical and use no quota. |
| **Fault injection** | Making a tool fail on purpose to check that the model says the data is unavailable instead of guessing. |
| **Grounding** | An answer is grounded when its facts (here, numbers with units) can be found in the tool results, not invented. |
| **LLM-as-judge** | Using a second model, with a written rubric, to score answers that simple pattern checks can't. |
| **Cohen's kappa** | A measure of agreement between two raters (here, the judge and a human) that corrects for agreement by chance. 1 is perfect, 0 is chance level. |
| **pass^k** | The share of cases that pass in all k repeated runs. Shows consistency, not just average accuracy. |
| **Overlay** | A small YAML file of extra fields (here `why` and `judge`) keyed by case id, merged into imported cases so the generated file can be rebuilt without losing them. |
| **Draft case** | A case marked `draft: true`: written but not yet reviewed by a human. It loads and runs like any other case. |
| **Multi-turn case** | A case with follow-up user messages (`turns`), testing whether the model keeps context and still calls tools for the follow-up. |
| **p50 / p95** | Median and 95th-percentile latency: the typical case and the slow tail. |

---

## Step 0: Project setup  *(done except API keys and model list)*

**What we did:** created the project folder next to `seoul-commute-mcp`, with
the planning documents, `pyproject.toml`, `.gitignore`, `.env.example`, an
example config and three example cases.

**Layout:**
```
mcp-eval/
  CLAUDE.md            instructions for Claude
  PROGRESS.md          checklist
  BUILD_GUIDE.md       this file
  docs/DESIGN.md       design, metrics, decisions
  configs/             one YAML per target server
  cases/<target>/      test cases in YAML
  mcp_eval/            the package (runner, cassettes, scorers, report)
  cassettes/           recorded tool results (committed, so runs are reproducible)
  results/             run outputs (not committed, except chosen baselines)
  tests/               pytest
```

**Done since (2026-12-04):** the GitHub repo `Jay02510/mcp-eval` exists with
the first commit. `uv sync` and `uv run pytest` now work:

```bash
cd ~/Projects/mcp-eval
uv sync            # creates .venv, installs mcp-eval itself plus dependencies
uv run pytest      # 38 tests
```

**Gotcha:** `pyproject.toml` had `[project.scripts]` but no `[build-system]`,
so uv treated the project as a plain virtual project, did not install the
package and `uv run mcp-eval` failed with "Failed to spawn: mcp-eval". Adding
a hatchling `[build-system]` (and `packages = ["mcp_eval"]`) fixed it.

**Still to do (needs Jason):**
```bash
cp .env.example .env    # then add the API keys
```
and settle the model list and the cost ceiling in `configs/seoul-commute.yaml`.

**Why:** the same three-document setup as the Seoul project, so any session can
resume by reading them.

---

## Step 1: Test set  *(built; new cases await review)*

**What we did:**

1. **Case schema and loader** (`mcp_eval/cases.py`). A pydantic model `Case`
   with the fields from `docs/DESIGN.md`, plus `notes` and `draft`. Loading is
   strict and reports every problem at once, with file and case: unknown
   fields, missing `why`, regexes that do not compile, empty `args`,
   `min_calls` below 1, a tool both required and forbidden, duplicate ids
   across files, YAML syntax errors and glob patterns that match nothing.
   `unknown_tools()` checks case tool names against a server's tool list
   (the runner will call it in Phase 2 once it has listed the tools).
2. **Importer** (`mcp_eval/importer.py`). Copies the check fields of
   `../seoul-commute-mcp/evals/cases.json` unchanged and adds `why` and
   `judge` from `imports/seoul-commute-overlay.yaml`. A source field the
   importer does not know is an error, so a new check type in the Seoul repo
   gets noticed instead of dropped.
3. **Imported set**: 33 cases in `cases/seoul-commute/imported.yaml`
   (generated; edit the overlay, not this file). `examples.yaml` was removed:
   its three cases are part of the import, and their `why` and `judge` lines
   moved to the overlay.
4. **New cases** in `cases/seoul-commute/drafts.yaml`, ids 101 and up, all
   `draft: true`: 5 ambiguous names (two 신촌 stations, 양평 in Seoul or
   Gyeonggi, 동대문 vs 동대문역사문화공원, "Mapo" as a district not a station,
   "Seoul" as a whole city), 6 multi-turn follow-ups, 4 "no tool needed".
5. **CLI**: `mcp-eval validate <config>` and `mcp-eval import-seoul`.

**Commands:**
```bash
uv run mcp-eval import-seoul ../seoul-commute-mcp/evals/cases.json
#   defaults: --overlay imports/seoul-commute-overlay.yaml
#             --out cases/seoul-commute/imported.yaml
uv run mcp-eval validate configs/seoul-commute.yaml
#   48 cases OK (...); 15 drafts awaiting review: [101, ...]
uv run pytest
```

**Why:** the runner and scorers in Phases 2 and 3 can trust that every case
is well-formed, and the 33 tested Seoul cases carry over exactly, so results
here can be compared with the Seoul repo's own runs.

**Gotchas:**
- The Seoul `cases.json` header says "30-question eval set" but holds 33
  cases; the importer counts what is there.
- Station arguments: the Seoul grader translates English station names to
  Korean before matching `args` regexes (`_as_server_sees` in `grade.py`).
  The imported regexes assume that (e.g. `^공덕$`), so the Phase 3 scorer must
  do the same, or a model passing "Gongdeok" will fail wrongly.
- `test_committed_import_is_up_to_date` fails when the overlay or the Seoul
  cases change without re-running the import. That is on purpose: re-run
  `mcp-eval import-seoul`.
- Tests that read the Seoul repo are skipped when `../seoul-commute-mcp` is not
  checked out next to this one.

---

## Next steps

Review the drafts, settle the model list and cost ceiling, add API keys; then
Phase 2: the runner (MCP client, agent loop, traces, cassettes).

---

## Changelog

- 2026-11-28: Project created: docs, pyproject, config and example cases.
- 2026-12-04: Phase 0 `uv sync`/pytest fixed (added `[build-system]`, pydantic). Phase 1: case schema, loader, validation, Seoul importer with overlay, 33 imported cases, 15 draft cases, `validate` and `import-seoul` commands, 38 tests. Removed `examples.yaml` (its cases are in the import). No runs exist yet, so nothing becomes incomparable.
- 2026-12-05: Model prices filled in `configs/seoul-commute.yaml` (Haiku 5.5 0.10/0.50, Gemini 3.8 Flash 0.75/3.75 until 2026-12-31, then 1.50/7.50). Gemini thinking tokens count as output.
