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
| **Cassette miss** | In replay mode, a tool call that was never recorded (the model asked for different arguments than in the recording run). By default the model gets an error for it and the trace marks it `miss`. |
| **Tools digest** | A short hash of the server's tool list (names, descriptions, schemas). Same digest means the models saw exactly the same tools; it changes when a tool description is edited. |
| **Fault variable** | An environment variable the server under test reads to fake an outage (Seoul: `EVAL_FAIL`). The harness sets it per case from the case's `fail` list. |
| **Trace** | One JSON line per (model, case, repeat) in `traces.jsonl`: the conversation, every tool call with where its answer came from, tokens, cost and timing. |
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

## Step 2: Runner  *(built; smoke test with real models pending)*

**What we did:**

1. **Config loader** (`mcp_eval/config.py`). The YAML config is now strictly
   validated (pydantic, unknown keys are errors). New server fields: `cwd`
   (the server's folder, relative to this repo), `env`, `env_from_dotenv`
   (keys copied from our `.env`), `fault_env` (the server's outage switch).
   New top-level `timezone` for `{now}` in the system prompt. Prices may have
   a long-prompt tier (`long_threshold`, `long_input`, `long_output`) for
   Claude Haiku 5.5's 100K rule.
2. **MCP connection** (`mcp_eval/mcp_client.py`). One fresh server process per
   case (stdio), or a session per case over HTTP. Results are flattened to
   text; a result starting with "Error" counts as an error even when the
   server didn't flag it (the Seoul server returns outages as text).
3. **Cassettes and the tool router** (`mcp_eval/cassettes.py`). One JSON file
   per case in `cassettes/<config name>/`. The router decides per call:
   replay from the cassette, call the real tool (record/live), or answer with
   an outage. Every call in the trace says which (`source`: replay, recorded,
   live, miss, fault).
4. **Model adapters** (`mcp_eval/providers/`). Anthropic and Gemini, plus a
   scripted fake for tests. Each keeps the conversation in its own format;
   the shared base adds a timeout and two short retries on rate limits and
   overloads. Gemini's thinking tokens are counted and billed as output.
5. **Agent loop** (`mcp_eval/agent.py`). Up to `max_turns` model calls per
   user message, then the next follow-up from `turns`. Model and agent errors
   end the conversation but keep everything before them.
6. **Runner** (`mcp_eval/runner.py`) and the `record` and `run` commands.
   Lists the server's tools once per run (and refuses to start if a case names
   a tool the server lacks, or a model's API key is missing), then runs every
   model x case x repeat and appends one trace per line to
   `results/<config name>/<run id>/traces.jsonl`. `run.json` holds the config
   snapshot, the tool list and its digest, and totals per model at the end.
   The run stops when the cost ceiling is reached.

**Commands:**
```bash
# Record real tool results (uses data.go.kr quota). Start small:
uv run mcp-eval record configs/seoul-commute.yaml --model gemini-3.8-flash --only 1,11,17,23,27

# Replay them against the models (no tool quota used):
uv run mcp-eval run configs/seoul-commute.yaml --only 1,11,17,23,27

# Useful options for both: --model NAME (repeatable), --only 11-21,27,
# --category route, --skip-drafts, --repeats 3, --on-miss live, --out DIR
# `run` also takes --mode record|replay|live.
uv run pytest
```

**How record and replay fit together:**
- Record with each model you plan to test, so each model's own way of
  calling the tools is on tape. Models phrase arguments differently
  (`Gongdeok` or `공덕`, `Mapo` or `마포구`) and the cassette key is exact.
- A replay call that was never recorded is a miss. Default: the model gets an
  error and the trace marks `miss`; `--on-miss live` calls the real tool and
  adds the result to the cassette instead.
- In replay, `{now}` in the system prompt is the time the cassette was first
  recorded, so "is it raining now?" matches the recorded data.
- Replay still starts the server once per run, to list its tools. That uses
  no API quota, and it means a changed tool description (Phase 5) reaches the
  models without re-recording. Traces flag `tools_changed` when the tools
  differ from those at recording time.
- A case with no recording is skipped as `no_cassette` (it costs nothing),
  unless `--on-miss live`.

**Why:** reproducible, quota-free runs are the point of the design: every
model gets the same data, and a rerun after a fix differs only in what the
fix changed.

**Tests:** 72 in total. New ones run whole record and replay cycles against a
small in-process MCP server with a scripted model (proving replay never calls
a tool), check cost with thinking tokens and the long-prompt tier, the cost
ceiling, repeats, both fault paths, and the Anthropic and Gemini adapters
against canned SDK replies. One integration test starts the real Seoul server
(no keys needed): it lists the six tools and records case 27's outage via
`EVAL_FAIL`.

**Gotchas:**
- The Seoul server reads its keys from its own `.env` (it runs with its folder
  as working directory); `env_from_dotenv` also passes ours.
- The server's log goes to `../seoul-commute-mcp/logs/mcp-server.log`
  (`SERVER_LOG`), otherwise its INFO lines mix into the progress output.
- Two runs started in the same second get `-2` added to the run id.
- `pytest` runs with `-q` from pyproject, so the summary line is hidden; use
  `uv run pytest -o addopts=""` to see the count.

**First real run (2026-12-06): Gemini never answered.** `record` with
`gemini-3.8-flash` failed case after case with "no answer within 90s", and
each case took about five minutes (three 90-second timeouts plus retry
pauses). Changes:
- The Gemini adapter no longer sends `temperature`. Google recommends leaving
  Gemini 3 models at the default (1.0) because lower values can make them
  loop; the config's `temperature: 0` now only applies to Claude.
- A timeout is no longer retried (rate limits and overloads still get two
  short retries), so a silent model costs one timeout per case, not three.
- After 3 cases in a row where a model never answered, the runner skips that
  model's remaining cases (`status: skipped`) instead of waiting on each.
- New command `mcp-eval ping` sends one tiny request per model and reports
  the time, tokens or the exact error. `--try provider:model` checks a model
  that is not in the config. Run it before a long run:
  ```bash
  uv run mcp-eval ping configs/seoul-commute.yaml --try gemini:gemini-3.5-flash
  ```
- Worth knowing: the Seoul repo's `.env` sets `GEMINI_MODEL` to
  `gemini-3.5-flash, gemini-3.7-flash, gemini-3.1-flash-lite`, so the briefing
  never used 3.8 Flash with this key. If `ping` shows 3.8 Flash failing and
  3.5 Flash working, switch the config's model (and its price) to the one
  that answers.


**Smoke test (2026-12-07), 5 cases with gemini-3.5-flash:**
- The harness worked end to end. `record` saved 5 cassettes; `run` replayed
  them with every tool call marked `replay` and **0 misses**, so no tool quota
  was used the second time.
- Cases 1, 11 and 17 answered in both runs, with numbers taken from the tool
  results (10.1°C; 32 min, 2 transfers, 1,650 won). Case 23 answered in the
  recording run, then failed in replay. Case 27 failed in both runs. Every
  failure was the same: HTTP 429 from Gemini.
- Cause: the key is on Gemini's **free tier**. The 429 messages give its
  limits: **5 requests per minute and 20 per day**. One full run needs about
  120 model calls, so the free tier can't run this eval.
  (The quota message names `gemini-3.6-flash`, though we asked for 3.5 Flash;
  Google appears to count the two together.)
- Small things seen: in replay, case 17 called `route` once where the
  recording called it twice (normal sampling variation, which is why repeats
  exist). In case 27, Gemini retried `air_quality` with `마포구` after `Mapo`
  failed, then checked the weather, all before the 429.
- Fixes: a per-minute 429 now waits as long as Gemini asks ("retry in 23s",
  up to 65 s). A per-day 429 (`QuotaExhausted`) skips the model's remaining
  cases at once instead of failing each one.
- Needed before the full run: turn on billing for the Gemini key (paid tier).
  Costs are already computed at paid-tier prices.

---

## Next steps

1. Put `GEMINI_API_KEY`, `DATA_GO_KR_KEY` and `SEOUL_API_KEY` in `.env`.
2. Smoke test: record 5 cases with Gemini, replay them, read the traces.
3. Review the 15 draft cases, then record the full set with each model.
4. Add the Anthropic key before Phase 3 (the judge needs a second model family).
5. Phase 3: scorers.

---

## Changelog

- 2026-11-28: Project created: docs, pyproject, config and example cases.
- 2026-12-04: Phase 0 `uv sync`/pytest fixed (added `[build-system]`, pydantic). Phase 1: case schema, loader, validation, Seoul importer with overlay, 33 imported cases, 15 draft cases, `validate` and `import-seoul` commands, 38 tests. Removed `examples.yaml` (its cases are in the import). No runs exist yet, so nothing becomes incomparable.
- 2026-12-05: Model prices filled in `configs/seoul-commute.yaml` (Haiku 5.5 0.10/0.50, Gemini 3.8 Flash 0.75/3.75 until 2026-12-31, then 1.50/7.50). Gemini thinking tokens count as output.
- 2026-12-05: Phase 2 runner: config loader, MCP connection, cassettes (record/replay/live, miss handling), fault injection via `fault_env`, Anthropic and Gemini adapters, agent loop with multi-turn, traces, cost and cost ceiling, `record` and `run` commands; 72 tests. Config gained `cwd`, `env`, `env_from_dotenv`, `fault_env`, `timezone`, `max_tokens` and Haiku's long-prompt price tier. No runs existed before, so nothing becomes incomparable.
- 2026-12-06: After the first real run hung on Gemini: no temperature sent to Gemini, no retry after a timeout, a model is skipped after 3 unanswered cases in a row, new `ping` command; 75 tests. The only earlier run has no answers, so nothing becomes incomparable.
- 2026-12-07: `ping` result: gemini-3.8-flash took 78 s for a one-word reply, gemini-3.5-flash 1.2 s. Config switched to gemini-3.5-flash (1.50 / 9.00 per 1M tokens); cost ceiling raised to $3.00 since 3.5 Flash costs about twice as much.
- 2026-12-07: Smoke test: harness works (0 replay misses), but Gemini's free tier (5/min, 20/day) stopped it. Per-minute 429s now wait the time Gemini gives; a daily quota skips the model's remaining cases. 77 tests.
