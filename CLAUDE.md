# Instructions for Claude

- Start every session by reading `CLAUDE.md`, `PROGRESS.md`, `BUILD_GUIDE.md`
  and `docs/DESIGN.md`.
- After completing any step, update `BUILD_GUIDE.md`: what was done, exact
  commands, why, gotchas; add new terms to the Glossary; add a Changelog line.
- Also tick the matching item in `PROGRESS.md`.
- Write all project files in normal prose (not caveman style).
- Design changes go in the Decisions table in `docs/DESIGN.md`, with the date
  and the reason.

## Project context

- MCP Eval is a harness that tests how well different models use the tools of
  an MCP server: right tool, right arguments, answers grounded in tool results,
  plus cost and latency per model.
- The first target is the Seoul Commute MCP at `../seoul-commute-mcp`. Its
  `evals/` folder (33 cases, `grade.py`, `run.py`) is the starting point: reuse
  its case format and check types; do not change that repo from here unless
  asked (the tool-description fixes in Phase 5 are the exception, and they get
  logged in that repo's BUILD_GUIDE too).
- Python 3.11+, managed with `uv`. Run things with `uv run ...`.
- Never commit `.env` or API keys.
- Protect API quotas: data.go.kr and the Seoul subway API have daily limits
  (subway: 1,000 calls/day). Default to replaying recorded tool results
  (cassettes); only use live mode when recording or when asked.
- Every run must be reproducible from its config file and cassette set. If a
  change makes old results incomparable, say so in the Changelog.
