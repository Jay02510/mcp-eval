# MCP Eval

A harness for testing how well language models use the tools of an MCP server.

For each test question it records which tools the model called, with which
arguments, what the tools returned and what the model answered. It then scores
the run (right tool, right arguments, numbers grounded in tool results, answer
quality) and compares models on accuracy, cost and latency in one HTML report.

First target: [Seoul Commute MCP](https://github.com/Jay02510/seoul-commute-mcp).

**Status:** Phase 2 (runner) built and tested offline: `record` and `run` work against the real Seoul server; scoring (Phase 3) is next. See `PROGRESS.md` for the checklist and `docs/DESIGN.md` for the design.

## Usage

```bash
uv sync
uv run mcp-eval validate configs/seoul-commute.yaml   # check the cases
uv run mcp-eval record configs/seoul-commute.yaml     # call real tools, save results (cassettes)
uv run mcp-eval run configs/seoul-commute.yaml        # replay them against every model, write traces
# planned: score, report, diff (Phases 3 and 4)
```
