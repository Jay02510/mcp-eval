"""Command-line entry point. Commands are filled in phase by phase (PROGRESS.md)."""
import argparse
import sys
from collections import Counter

from mcp_eval.cases import CaseLoadError, load_config_cases

NOT_BUILT = {
    "record": "Call the real tools once and save their results as cassettes (Phase 2).",
    "run": "Run every case against every model, replaying cassettes (Phase 2).",
    "score": "Score the traces of a run (Phase 3).",
    "report": "Build the HTML report for a run (Phase 4).",
    "diff": "Compare two runs case by case (Phase 4).",
}


def cmd_validate(args) -> int:
    """Load and validate the cases of a config; print a summary."""
    try:
        cases = load_config_cases(args.config)
    except CaseLoadError as e:
        print(e, file=sys.stderr)
        return 1
    cats = Counter(c.category for c in cases)
    drafts = [c.id for c in cases if c.draft]
    print(f"{len(cases)} cases OK ({', '.join(f'{k} {v}' for k, v in sorted(cats.items()))})")
    if drafts:
        print(f"{len(drafts)} drafts awaiting review: {drafts}")
    return 0


def cmd_import_seoul(args) -> int:
    from mcp_eval.importer import import_seoul
    try:
        cases = import_seoul(args.cases_json, args.out, args.overlay)
    except CaseLoadError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"Imported {len(cases)} cases to {args.out}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="mcp-eval", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="Load and validate the cases of a config.")
    p.add_argument("config", help="e.g. configs/seoul-commute.yaml")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("import-seoul", help="Import seoul-commute-mcp/evals/cases.json to YAML.")
    p.add_argument("cases_json")
    p.add_argument("--out", default="cases/seoul-commute/imported.yaml")
    p.add_argument("--overlay", default="imports/seoul-commute-overlay.yaml",
                   help="YAML of extra fields (why, judge) per case id")
    p.set_defaults(func=cmd_import_seoul)

    for name, help_text in NOT_BUILT.items():
        sub.add_parser(name, help=help_text).add_argument("target", nargs="*")

    args = parser.parse_args(argv)
    if hasattr(args, "func"):
        return args.func(args)
    print(f"`{args.command}` is not built yet. See PROGRESS.md.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
