# Progress log

## Status (2026-11-28, project created)

- [~] Phase 0: Setup
  - [x] Project folder, docs (CLAUDE.md, PROGRESS.md, BUILD_GUIDE.md, docs/DESIGN.md), pyproject.toml, .gitignore, .env.example
  - [ ] `git init`, first commit, GitHub repo `Jay02510/mcp-eval`
  - [ ] `uv sync` works; `uv run pytest` runs (no tests yet)
  - [ ] API keys in `.env` for the models in `configs/seoul-commute.yaml`
  - [ ] Confirm the final model list and a cost ceiling per full run
- [ ] Phase 1: Test set
  - [ ] Case schema in YAML (see docs/DESIGN.md), with a loader and validation
  - [ ] Importer for `../seoul-commute-mcp/evals/cases.json` (33 cases)
  - [ ] Add cases the old set lacks: ambiguous station names, multi-turn follow-ups, "no tool needed"
  - [ ] Write a short reason for every case (what failure it catches)
- [ ] Phase 2: Runner
  - [ ] MCP client: connect over stdio (local) and Streamable HTTP (Cloud Run), list tools
  - [ ] One agent loop with a provider adapter per model family (Anthropic, OpenAI, Google)
  - [ ] Trace every case to JSONL: messages, tool calls, arguments, tool results, tokens, latency
  - [ ] Cassettes: `record`, `replay`, `live` modes; replay miss handling
  - [ ] Fault injection (simulated tool outage), reusing `EVAL_FAIL` from the Seoul server
  - [ ] Repeats per case (`--repeats 3`) to measure consistency
- [ ] Phase 3: Scorers
  - [ ] Deterministic: tool selection, arguments, call counts, must / must-not phrases
  - [ ] Grounding check (numbers in the answer must appear in tool results), ported from `grade.py`
  - [ ] LLM-as-judge with a written rubric, judge from a different model family than the one tested
  - [ ] Hand-label 20 answers; measure judge agreement (percent agreement and Cohen's kappa)
  - [ ] Cost per run from token counts and a price table in the config
- [ ] Phase 4: Report
  - [ ] Single-file static HTML: model x metric table, per-category scores, failures with full traces
  - [ ] `diff` command: what changed between two runs, case by case
- [ ] Phase 5: The experiment (portfolio story)
  - [ ] Baseline run across all models
  - [ ] Group failures into patterns
  - [ ] Fix tool descriptions / schemas in the Seoul server; rerun; measure the change
  - [ ] Case study in README with real numbers and charts
- [ ] Phase 6: Package (optional)
  - [ ] `pip install` with a `mcp-eval` command
  - [ ] GitHub Action: run the eval on every PR in a target repo
  - [ ] Agensi listing
