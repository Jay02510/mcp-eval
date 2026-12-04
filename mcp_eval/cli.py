"""Command-line entry point. Commands are filled in phase by phase (PROGRESS.md)."""
import argparse
import sys

COMMANDS = {
    "record": "Call the real tools once and save their results as cassettes (Phase 2).",
    "run": "Run every case against every model, replaying cassettes (Phase 2).",
    "score": "Score the traces of a run (Phase 3).",
    "report": "Build the HTML report for a run (Phase 4).",
    "diff": "Compare two runs case by case (Phase 4).",
}


def main() -> int:
    parser = argparse.ArgumentParser(prog="mcp-eval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in COMMANDS.items():
        sub.add_parser(name, help=help_text).add_argument("target", nargs="*")
    args = parser.parse_args()
    print(f"`{args.command}` is not built yet. See PROGRESS.md.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
