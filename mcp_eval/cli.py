"""Command-line entry point. Commands are filled in phase by phase (PROGRESS.md)."""
import argparse
import sys
from collections import Counter

from mcp_eval.cases import CaseLoadError, load_config_cases

NOT_BUILT = {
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


def parse_ids(text: str) -> set[int]:
    """'11-14,20' -> {11, 12, 13, 14, 20}."""
    ids: set[int] = set()
    for part in (p.strip() for p in (text or "").split(",")):
        if not part:
            continue
        if "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
            ids.update(range(min(a, b), max(a, b) + 1))
        else:
            ids.add(int(part))
    return ids


def _run(args, mode: str | None) -> int:
    import asyncio
    from pathlib import Path

    from dotenv import load_dotenv

    from mcp_eval.config import ConfigError, load_config
    from mcp_eval.runner import RunError, RunOptions, Runner

    try:
        config = load_config(args.config)
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 1
    load_dotenv(config.root / ".env")
    opts = RunOptions(mode=mode or args.mode, on_miss=args.on_miss, models=args.model or [],
                      only=parse_ids(args.only), category=args.category or "",
                      skip_drafts=args.skip_drafts, repeats=args.repeats,
                      out_root=Path(args.out) if args.out else None)
    try:
        out = asyncio.run(Runner(config, opts).run())
    except (RunError, CaseLoadError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped (traces so far are kept)", file=sys.stderr)
        return 130
    print(out)
    return 0


def cmd_ping(args) -> int:
    import asyncio

    from dotenv import load_dotenv

    from mcp_eval.config import ConfigError, ModelSpec, load_config, missing_keys
    from mcp_eval.runner import RunError, ping, select_models

    try:
        config = load_config(args.config)
        load_dotenv(config.root / ".env")
        models = select_models(config, args.model or [])
        # --try provider:model checks a model that is not in the config yet.
        for item in args.try_model or []:
            provider, _, name = item.partition(":")
            models.append(ModelSpec(provider=provider, model=name))
    except (ConfigError, RunError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    missing = missing_keys(models)
    if missing:
        print(f"error: missing API key(s) in .env: {', '.join(missing)}", file=sys.stderr)
        return 1
    results = asyncio.run(ping(config, models))
    for r in results:
        if r["ok"]:
            u = r["usage"]
            print(f"OK    {r['model']}: {r['seconds']}s, said {r['text']!r} "
                  f"(in {u['input']}, out {u['output']}, thinking {u['thinking']} tokens)")
        else:
            print(f"FAIL  {r['model']}: {r['seconds']}s, {r['error']}")
    return 0 if all(r["ok"] for r in results) else 1


def _add_run_args(p, with_mode: bool) -> None:
    p.add_argument("config", help="e.g. configs/seoul-commute.yaml")
    p.add_argument("--model", action="append", help="model name from the config (repeatable)")
    p.add_argument("--only", help="case ids, e.g. 11-14,20")
    p.add_argument("--category", help="only this case category")
    p.add_argument("--skip-drafts", action="store_true", help="leave out cases marked draft")
    p.add_argument("--repeats", type=int, help="override run.repeats")
    p.add_argument("--on-miss", choices=["error", "live"], help="override run.on_miss")
    p.add_argument("--out", help="results folder (default results/<config name>)")
    if with_mode:
        p.add_argument("--mode", choices=["record", "replay", "live"], help="override run.cassette_mode")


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

    p = sub.add_parser("ping", help="Send one tiny request to each model: checks keys, names and access.")
    p.add_argument("config")
    p.add_argument("--model", action="append", help="model name from the config (repeatable)")
    p.add_argument("--try", dest="try_model", action="append", metavar="PROVIDER:MODEL",
                   help="also try a model not in the config, e.g. gemini:gemini-3.5-flash")
    p.set_defaults(func=cmd_ping)

    p = sub.add_parser("record", help="Call the real tools and save their results as cassettes.")
    _add_run_args(p, with_mode=False)
    p.set_defaults(func=lambda a: _run(a, "record"))

    p = sub.add_parser("run", help="Run cases against models (default: replay cassettes) and write traces.")
    _add_run_args(p, with_mode=True)
    p.set_defaults(func=lambda a: _run(a, None))

    for name, help_text in NOT_BUILT.items():
        sub.add_parser(name, help=help_text).add_argument("target", nargs="*")

    args = parser.parse_args(argv)
    if hasattr(args, "func"):
        return args.func(args)
    print(f"`{args.command}` is not built yet. See PROGRESS.md.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
