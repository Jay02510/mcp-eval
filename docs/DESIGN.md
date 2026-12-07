# MCP Eval: Design

## Goal

Answer one question with numbers: **given an MCP server, how well does each
model use its tools?** "Well" means it picks the right tool, passes the right
arguments, bases its answer on what the tools returned, says so when a tool
fails, and does all this at an acceptable cost and speed.

The portfolio story it should support: "I built an agent, measured it across
models, found where it failed, fixed the tool design, and showed the
improvement with numbers."

## What it is not

- Not a replacement for the Seoul Commute repo's own `evals/`. That suite
  tests one model against one server. This harness generalises it: any MCP
  server, several models, recorded tool results, a judge, and a report.
- Not a general prompt-testing tool. Tool use is the focus.

## Architecture

```
config.yaml ──► case loader ──► runner ──────────────► traces (JSONL)
                                  │  MCP client                │
                                  │  agent loop per model      ▼
                                  │  cassette layer        scorers ──► scores.json
                                  ▼                                       │
                           MCP server (stdio or HTTP)                     ▼
                                                                    report.html
```

1. **Config** (`configs/<target>.yaml`): the server to test (stdio command or
   HTTP URL), the case files, the models, the price table, the judge model,
   the system prompt, repeats, and the cassette mode.
2. **Case loader**: reads YAML cases, validates them, and can import the
   Seoul repo's `cases.json`.
3. **Runner**: for each model, case and repeat, starts a fresh MCP session,
   gives the model the server's tool list, runs the tool-use loop (max N
   turns), and writes one trace record.
4. **Cassette layer**: sits between the agent loop and the MCP server.
   - `record`: call the real tool, save the result under a key.
   - `replay`: return the saved result; no network, same data every run.
   - `live`: call the real tool, save nothing.
   - Key: tool name plus arguments, normalised (sorted keys, trimmed
     strings), hashed. Cassettes are stored per case.
   - Replay miss (the model called a tool with arguments never recorded):
     default is to mark the call `cassette_miss` and return an error to the
     model. `--on-miss live` calls the real tool and records it instead.
     Misses are reported, because they usually mean the model behaved
     differently from the recording run.
5. **Scorers**: read traces, write per-case scores. Deterministic checks
   first, judge second.
6. **Report**: one static HTML file per run, plus `diff` between two runs.

## Case schema (YAML)

Field names follow the Seoul repo's `cases.json`, so its 33 cases import
without rewriting.

```yaml
- id: 17
  category: route
  question: "How do I get from Gongdeok to Gangnam?"
  why: "Route facts must come from the route tool, never from memory."
  tools_all: [route]               # each must be called at least once
  tools_none: []                   # must not be called
  min_calls: {}                    # e.g. {current_weather: 2}
  args:                            # regex per argument
    route: {from_station: "^공덕$", to_station: "^강남$"}
  must: []                         # regexes the answer must match
  must_not: []                     # regexes the answer must not match
  grounded: true                   # numbers with units must appear in tool results
  fail: []                         # tools that simulate an outage in this case
  judge: "Gives the transfers and total time from the tool; names the stations used."
  turns: []                        # optional follow-up user messages (multi-turn)
  notes: ""                        # free text for humans (kept from cases.json)
  draft: false                     # true until a human has reviewed the case
```

Rules the loader enforces (`mcp_eval/cases.py`, pydantic):

- `id`, `category`, `question` and `why` are required; `why` is one line
  saying what failure the case catches.
- Unknown fields are errors (a typo like `tool_all` must not become a check
  that silently never runs).
- Every regex must compile; `args` entries must not be empty; `min_calls`
  values are at least 1; a tool cannot be both required and forbidden.
- Ids are unique across all case files of a config.
- Multi-turn: `question` is the first user message and each `turns` entry is
  a follow-up sent after the model's previous answer. Tool checks cover every
  call in the conversation; answer checks (`must`, `must_not`, `grounded`)
  apply to the final answer.
- Imported cases live in `cases/seoul-commute/imported.yaml` (generated; do
  not edit). Their `why` and `judge` come from
  `imports/seoul-commute-overlay.yaml`. Cases written for this harness start
  at id 101 so they never collide with new ids in the Seoul repo.

## Metrics

Per model, per category and overall:

| Metric | Meaning |
|---|---|
| Pass rate | Share of cases where every check passed |
| Tool selection accuracy | Required tools called, forbidden tools not called |
| Argument accuracy | Arguments matched their patterns |
| Grounding rate | Answers whose numbers all appear in tool results |
| Failure honesty | In outage cases, said the tool failed and did not reassure |
| Judge score | Rubric score from the judge model (1 to 5) |
| Consistency | pass^k: share of cases that passed in all k repeats |
| Tool calls per case | Average, to spot over-calling |
| Cost | USD per case and per full run, from tokens and the price table |
| Latency | p50 and p95 seconds per case |

## Judge

- Rubric per case (`judge` field) plus a general rubric (correct, grounded,
  answers the question, right language, says when data is missing).
- The judge must come from a different model family than the model being
  scored, to reduce self-preference.
- Before judge scores are trusted: hand-label 20 answers, compare, report
  percent agreement and Cohen's kappa in the README. Below about 0.6 kappa,
  rewrite the rubric.

## Risks

- **API quotas.** The Seoul subway API allows 1,000 calls per day. Recording
  once and replaying keeps eval runs at zero tool calls.
- **Stale cassettes.** Recorded data ages (a train "arriving in 2 minutes").
  The questions are scored on tool use, not on the real world, so this is
  fine; re-record when the server's tools change.
- **Model cost.** Set a ceiling per run in the config; the runner stops when
  the running total passes it.
- **Rate limits.** Per-provider delay and retry with backoff; a case that
  errors is marked `error`, not fail.
- **Non-determinism.** Use temperature 0 where possible and repeats to
  measure the rest.

## Decisions

| Date | Decision | Reason |
|---|---|---|
| 2026-11-28 | Separate repo, not inside seoul-commute-mcp | The harness should work with any MCP server; Seoul is the first target. |
| 2026-11-28 | Python + uv | Same stack as the Seoul server; mature MCP SDK. |
| 2026-11-28 | Record/replay tool results by default | Reproducible runs and no quota use; live data changes every minute. |
| 2026-11-28 | Reuse the Seoul case format | 33 tested cases import directly. |
| 2026-11-28 | Static HTML report first | No server to run or host; easy to attach to the README. |
| 2026-12-04 | pydantic for the case schema, strict (unknown fields rejected) | Clear error messages per file and case; a misspelt check field must fail loudly instead of being ignored. |
| 2026-12-04 | `why` is required; added optional `notes` and `draft` fields | Every case must say what it catches (Phase 1 goal). `notes` keeps the Seoul set's comments; `draft` marks cases written but not yet reviewed. |
| 2026-12-04 | Imported cases are generated from cases.json plus an overlay file (`why`, `judge` by id) | The Seoul repo stays the source of truth for the 33 checks; re-importing never loses the reasons and rubrics written here. |
| 2026-12-04 | Removed `cases/seoul-commute/examples.yaml` | Its three cases (3, 17, 27) are now in the import, with their `why` and `judge` moved to the overlay; keeping both would duplicate ids. |
| 2026-12-04 | New cases use ids from 101 | The Seoul repo may add case 34 and up; separate ranges avoid collisions. |
| 2026-12-04 | "No tool needed" cases list the forbidden tools in `tools_none` (no wildcard, no `max_calls` yet) | No schema change needed. `list_districts` is left allowed as harmless; a `max_calls` field is an open question for Phase 3. |
| 2026-12-04 | Multi-turn: tool checks over the whole conversation, answer checks on the final answer | Simplest rule that fits the drafted follow-up cases; per-turn checks can be added if a case needs them. |
| 2026-12-05 | One server process (or HTTP session) per case | No state leaks between cases, and a case's fault variable only affects that case. Starting the Seoul server takes about a second. |
| 2026-12-05 | Cassette key = tool name + exact normalised arguments (+ fault flag); record with every model | Never answer with data for different arguments. Models phrase arguments differently, so each model's calls get recorded; misses are reported, not guessed. |
| 2026-12-05 | Replay lists the live server's tools at the start of every run | Tool-description fixes (Phase 5) reach the models without re-recording; `tools_changed` in the trace shows it. |
| 2026-12-05 | In replay, `{now}` is the cassette's recording time | The prompt's time must match the recorded weather and trains. |
| 2026-12-05 | Fault injection through the server's own switch (`fault_env`), generic outage otherwise | The Seoul server adds its own guidance to outage text (route); recording it keeps the test faithful. |
| 2026-12-05 | A case without a cassette is skipped in replay (`no_cassette`) | A run that can only miss would spend money for nothing. |
| 2026-12-05 | OpenAI adapter not built | No OpenAI model in the list and no key; the adapter interface makes it a small addition later. |
| 2026-12-05 | Traces store everything (messages, every tool result); scoring is a separate step | Scores can be recomputed or changed without paying for model calls again. |
| 2026-12-06 | Gemini gets no `temperature`; Claude keeps `temperature: 0` | Google advises the default for Gemini 3 (lower values can loop). The two families are each run at their recommended setting; repeats measure the variance. |
| 2026-12-06 | Timeouts are not retried; a model is skipped after 3 unanswered cases in a row; `ping` before long runs | The first real run spent about five minutes per case waiting on a model that never answered. |
| 2026-12-07 | Gemini model: gemini-3.5-flash instead of 3.8 Flash | 3.8 Flash took 78 s to answer a ping (3.5 Flash: 1.2 s), which would make a full run take hours. 3.5 Flash is also the model the Seoul briefing already uses with this key. Revisit with `ping` later. |
