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
| **p50 / p95** | Median and 95th-percentile latency: the typical case and the slow tail. |

---

## Step 0: Project setup  *(in progress)*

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

**Still to do on the Mac:**
```bash
cd ~/Projects/mcp-eval
git init
uv sync
cp .env.example .env    # then add the API keys
uv run pytest
```
Then create the GitHub repo and push.

**Why:** the same three-document setup as the Seoul project, so any session can
resume by reading them.

---

## Next steps

Phase 1: the case schema, loader and the importer for the Seoul cases.

---

## Changelog

- 2026-11-28: Project created: docs, pyproject, config and example cases.
