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
```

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
