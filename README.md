# MCP Eval

A harness for testing how well language models use the tools of an MCP server.

For each test question it records which tools the model called, with which
arguments, what the tools returned and what the model answered. It then scores
the run (right tool, right arguments, numbers grounded in tool results, answer
quality) and compares models on accuracy, cost and latency in one HTML report.

First target: [Seoul Commute MCP](https://github.com/Jay02510/seoul-commute-mcp).

**Status:** Phase 1 (test set) built: 33 imported Seoul cases plus 15 draft cases; `uv run mcp-eval validate configs/seoul-commute.yaml` checks them. See `PROGRESS.md` for the checklist and `docs/DESIGN.md`
for the design.

## Planned usage

```bash
uv sync
uv run mcp-eval record configs/seoul-commute.yaml   # call real tools once, save results
uv run mcp-eval run configs/seoul-commute.yaml      # replay saved results, test every model
uv run mcp-eval report results/<run-id>             # build the HTML report
uv run mcp-eval diff results/<run-a> results/<run-b>
```
