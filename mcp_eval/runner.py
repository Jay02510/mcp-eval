"""Run every selected case against every selected model and write traces.

Output, one folder per run: results/<config name>/<run id>/
  run.json      what was run (config snapshot, tool list and digest, mode,
                case ids) and, at the end, totals per model
  traces.jsonl  one line per (model, case, repeat): messages, answers, every
                tool call with its source, tokens, cost and timing

Traces are appended as each case finishes, so a run that stops halfway (cost
ceiling, Ctrl-C, network) keeps what it finished. Scoring is a separate step
(Phase 3) that reads the traces.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from mcp_eval.agent import converse
from mcp_eval.cases import Case, load_config_cases, unknown_tools
from mcp_eval.cassettes import Cassette, ToolRouter
from mcp_eval.config import Config, ModelSpec, missing_keys
from mcp_eval.mcp_client import Tool, connect, server_target, tools_digest
from mcp_eval.providers.base import Provider, make_provider

ProviderFactory = Callable[[ModelSpec], Provider]
TargetFactory = Callable[[Config, dict[str, str]], Any]


GIVE_UP_AFTER = 3   # consecutive cases a model fails without answering


class RunError(RuntimeError):
    """The run can't start (missing key, unknown tool, bad selection)."""


@dataclass
class RunOptions:
    mode: str | None = None              # overrides config run.cassette_mode
    on_miss: str | None = None
    models: list[str] = field(default_factory=list)    # model names; empty = all
    only: set[int] = field(default_factory=set)
    category: str = ""
    skip_drafts: bool = False
    repeats: int | None = None
    out_root: Path | None = None         # default: <repo>/results/<config name>
    quiet: bool = False


def fmt_now(config: Config, when: datetime) -> str:
    local = when.astimezone(ZoneInfo(config.timezone))
    return f"{local:%Y-%m-%d %H:%M (%a)}"


def select_cases(config: Config, opts: RunOptions) -> list[Case]:
    cases = load_config_cases(config.source)
    picked = [c for c in cases
              if (not opts.only or c.id in opts.only)
              and (not opts.category or c.category == opts.category)
              and not (opts.skip_drafts and c.draft)]
    if opts.only - {c.id for c in cases}:
        raise RunError(f"no such case id(s): {sorted(opts.only - {c.id for c in cases})}")
    if not picked:
        raise RunError("no cases selected")
    return picked


def select_models(config: Config, names: list[str]) -> list[ModelSpec]:
    if not names:
        return list(config.models)
    known = {m.model: m for m in config.models}
    bad = [n for n in names if n not in known]
    if bad:
        raise RunError(f"model(s) not in the config: {bad}; known: {sorted(known)}")
    return [known[n] for n in names]


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(p) - 1]


class Runner:
    def __init__(self, config: Config, opts: RunOptions,
                 provider_factory: ProviderFactory | None = None,
                 target_factory: TargetFactory | None = None):
        self.config, self.opts = config, opts
        self.mode = opts.mode or config.run.cassette_mode
        self.on_miss = opts.on_miss or config.run.on_miss
        self.repeats = opts.repeats or config.run.repeats
        self.provider_factory = provider_factory or (lambda spec: make_provider(spec, config.run))
        self.target_factory = target_factory or (lambda cfg, env: server_target(cfg, env))
        self.tools: list[Tool] = []
        self.digest = ""
        self.spent = 0.0
        self.stopped = ""

    def log(self, msg: str) -> None:
        if not self.opts.quiet:
            print(msg, file=sys.stderr, flush=True)

    # ------------------------------------------------------------------ setup

    async def prepare(self, cases: list[Case], models: list[ModelSpec]) -> None:
        if self.mode not in ("record", "replay", "live"):
            raise RunError(f"unknown mode {self.mode!r}")
        missing = missing_keys(models)
        if missing:
            raise RunError(f"missing API key(s) in .env: {', '.join(missing)}")
        async with connect(self.target_factory(self.config, {}), self.config.run.tool_timeout_seconds) as conn:
            self.tools = conn.tools
        self.digest = tools_digest(self.tools)
        problems = unknown_tools(cases, {t.name for t in self.tools})
        if problems:
            raise RunError("cases name tools the server does not have:\n" + "\n".join(problems))

    # ------------------------------------------------------------------ one case

    def fault_env(self, case: Case) -> dict[str, str]:
        var = self.config.server.fault_env
        return {var: ",".join(case.fail)} if case.fail and var else {}

    async def run_case(self, spec: ModelSpec, case: Case, repeat: int) -> dict:
        cfg = self.config
        cassette = Cassette.load(cfg.cassette_path, case.id)
        base = {"model": spec.model, "provider": spec.provider, "case_id": case.id,
                "category": case.category, "repeat": repeat, "draft": case.draft,
                "messages": [case.question, *case.turns]}
        if self.mode == "record" and not cassette.recorded_at:
            cassette.start()   # saved even if the model calls no tool, so replay knows it was recorded
        if self.mode == "replay" and not cassette.recorded and self.on_miss == "error":
            # No recording yet: don't spend money on a run that can only miss.
            return {**base, "status": "no_cassette", "error": f"no cassette at {cassette.path.name}; "
                    "run `mcp-eval record` first", "tool_calls": [], "answers": [], "answer": "",
                    "usage": asdict(_zero()), "model_calls": 0, "cost_usd": 0.0,
                    "seconds": 0.0, "seconds_model": 0.0}
        when = (datetime.fromisoformat(cassette.recorded_at)
                if self.mode == "replay" and cassette.recorded_at else datetime.now(timezone.utc))
        system = cfg.system_prompt.replace("{now}", fmt_now(cfg, when))
        need_live = self.mode in ("record", "live") or self.on_miss == "live"
        started = time.monotonic()
        provider = self.provider_factory(spec)
        router: ToolRouter | None = None
        try:
            if need_live:
                async with connect(self.target_factory(cfg, self.fault_env(case)),
                                   cfg.run.tool_timeout_seconds) as conn:
                    router = self._router(cassette, case, conn.call)
                    conv = await converse(provider, system, self.tools, base["messages"], router,
                                          cfg.run.max_turns)
            else:
                router = self._router(cassette, case, None)
                conv = await converse(provider, system, self.tools, base["messages"], router,
                                      cfg.run.max_turns)
        except Exception as e:  # server failed to start, SDK bug...: record and go on
            return {**base, "status": "error", "error": f"{type(e).__name__}: {e}",
                    "tool_calls": [asdict(c) for c in (router.calls if router else [])],
                    "answers": [], "answer": "", "usage": asdict(_zero()), "model_calls": 0,
                    "cost_usd": 0.0, "seconds": round(time.monotonic() - started, 2), "seconds_model": 0.0}
        finally:
            cassette.save()
        price = cfg.price(spec.model)
        costs = [u.cost(price) for u in conv.usages]
        cost = None if any(c is None for c in costs) else round(sum(costs), 6)
        if cost:
            self.spent += cost
        return {**base, "status": "error" if conv.error else "ok", "error": conv.error,
                "quota_exhausted": conv.quota_exhausted,
                "answers": conv.answers, "answer": conv.answer,
                "tool_calls": [asdict(c) for c in router.calls],
                "misses": sum(c.source == "miss" for c in router.calls),
                "usage": asdict(conv.usage), "model_calls": len(conv.usages), "cost_usd": cost,
                "seconds": round(time.monotonic() - started, 2),
                "seconds_model": round(conv.seconds_model, 2),
                "now": fmt_now(cfg, when), "cassette_recorded_at": cassette.recorded_at,
                "tools_digest": self.digest,
                # The server's tools changed since this cassette was recorded
                # (expected after a tool-description fix in Phase 5).
                "tools_changed": bool(cassette.tools_digest) and cassette.tools_digest != self.digest}

    def skipped(self, spec: ModelSpec, case: Case, repeat: int, reason: str) -> dict:
        return {"model": spec.model, "provider": spec.provider, "case_id": case.id,
                "category": case.category, "repeat": repeat, "draft": case.draft,
                "messages": [case.question, *case.turns], "status": "skipped", "error": reason,
                "tool_calls": [], "answers": [], "answer": "", "usage": asdict(_zero()),
                "model_calls": 0, "cost_usd": 0.0, "seconds": 0.0, "seconds_model": 0.0}

    def _router(self, cassette: Cassette, case: Case, live) -> ToolRouter:
        return ToolRouter(self.mode, self.on_miss, cassette, live, set(case.fail),
                          server_injects_faults=bool(self.config.server.fault_env), digest=self.digest)

    # ------------------------------------------------------------------ whole run

    async def run(self) -> Path:
        cfg, opts = self.config, self.opts
        cases = select_cases(cfg, opts)
        models = select_models(cfg, opts.models)
        await self.prepare(cases, models)
        run_id = datetime.now(ZoneInfo(cfg.timezone)).strftime("%Y-%m-%d_%H%M%S")
        base_dir = opts.out_root or cfg.root / "results" / cfg.name
        out, n = base_dir / run_id, 1
        while out.exists():           # two runs in the same second
            n += 1
            out = base_dir / f"{run_id}-{n}"
        run_id = out.name
        out.mkdir(parents=True)
        meta = {"run_id": run_id, "config": str(cfg.source.relative_to(cfg.root)) if cfg.source.is_relative_to(cfg.root) else str(cfg.source),
                "config_snapshot": cfg.model_dump(mode="json", exclude={"root", "source"}),
                "mode": self.mode, "on_miss": self.on_miss, "repeats": self.repeats,
                "models": [m.model for m in models], "case_ids": [c.id for c in cases],
                "tools_digest": self.digest, "tools": [asdict(t) for t in self.tools],
                "started": datetime.now(timezone.utc).isoformat(timespec="seconds"), "status": "running"}
        (out / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        self.log(f"run {run_id}: {len(models)} model(s) x {len(cases)} case(s) x {self.repeats}, "
                 f"mode={self.mode}, tools={self.digest} -> {out}")
        if cfg.missing_prices():
            self.log(f"warning: no price for {cfg.missing_prices()}; cost shows as unknown "
                     "and the cost ceiling can't see it")
        traces: list[dict] = []
        total = len(models) * len(cases) * self.repeats
        n = 0
        with (out / "traces.jsonl").open("a", encoding="utf-8") as f:
            for spec in models:
                failed_in_a_row, gave_up = 0, ""
                for case in cases:
                    for repeat in range(1, self.repeats + 1):
                        if self.stopped:
                            break
                        n += 1
                        if gave_up:
                            t = self.skipped(spec, case, repeat, gave_up)
                        else:
                            t = await self.run_case(spec, case, repeat)
                            # A model that never answers (bad name, no access,
                            # outage) would fail every case slowly: give up on it.
                            unreachable = t["status"] == "error" and t["model_calls"] == 0 and not t["tool_calls"]
                            failed_in_a_row = failed_in_a_row + 1 if unreachable else 0
                            if t.get("quota_exhausted"):
                                gave_up = f"skipped: {spec.model} daily quota used up ({t['error'][:160]})"
                                self.log(gave_up)
                            elif failed_in_a_row >= GIVE_UP_AFTER:
                                gave_up = (f"skipped: {spec.model} failed {GIVE_UP_AFTER} cases in a row "
                                           f"without answering (last: {t['error'][:120]})")
                                self.log(gave_up)
                        traces.append(t)
                        f.write(json.dumps(t, ensure_ascii=False) + "\n")
                        f.flush()
                        self.log(_progress(n, total, t))
                        ceiling = cfg.run.cost_ceiling_usd
                        if ceiling and self.spent >= ceiling:
                            self.stopped = f"cost ceiling ${ceiling:.2f} reached (spent ${self.spent:.4f})"
                            self.log(f"stopping: {self.stopped}")
                        if cfg.run.delay_seconds and t["model_calls"] and n < total:
                            await asyncio.sleep(cfg.run.delay_seconds)
        meta.update(status="stopped" if self.stopped else "complete", stop_reason=self.stopped,
                    finished=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    spent_usd=round(self.spent, 6), totals=summarize(traces))
        (out / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        self.log(f"done: {out}")
        return out


def _zero():
    from mcp_eval.providers.base import Usage
    return Usage()


def _progress(n: int, total: int, t: dict) -> str:
    tools = ",".join(c["name"] + ("*" if c["source"] in ("miss", "fault") else "")
                     for c in t["tool_calls"]) or "-"
    cost = "?" if t["cost_usd"] is None else f"${t['cost_usd']:.4f}"
    tail = f" {t['error'][:80]}" if t["error"] else ""
    return (f"[{n}/{total}] {t['model']} case {t['case_id']} r{t['repeat']}: {t['status']} "
            f"tools={tools} {cost} {t['seconds']}s{tail}")


def summarize(traces: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for model in dict.fromkeys(t["model"] for t in traces):
        ts = [t for t in traces if t["model"] == model]
        ran = [t for t in ts if t["status"] in ("ok", "error")]
        secs = [t["seconds"] for t in ran]
        costs = [t["cost_usd"] for t in ran]
        out[model] = {
            "traces": len(ts),
            "ok": sum(t["status"] == "ok" for t in ts),
            "errors": sum(t["status"] == "error" for t in ts),
            "no_cassette": sum(t["status"] == "no_cassette" for t in ts),
            "skipped": sum(t["status"] == "skipped" for t in ts),
            "tool_calls": sum(len(t["tool_calls"]) for t in ts),
            "cassette_misses": sum(t.get("misses", 0) for t in ts),
            "input_tokens": sum(t["usage"]["input"] for t in ts),
            "output_tokens": sum(t["usage"]["output"] for t in ts),
            "thinking_tokens": sum(t["usage"]["thinking"] for t in ts),
            "cost_usd": None if any(c is None for c in costs) else round(sum(costs), 6),
            "seconds_p50": percentile(secs, 50),
            "seconds_p95": percentile(secs, 95),
        }
    return out


async def ping(config: Config, models: list[ModelSpec],
               factory: ProviderFactory | None = None) -> list[dict]:
    """One tiny request per model, no tools: checks the key, the model name
    and that the API answers, before a run spends time on it."""
    factory = factory or (lambda spec: make_provider(spec, config.run))
    out = []
    for spec in models:
        started = time.monotonic()
        try:
            p = factory(spec)
            p.start("Reply with the single word OK.", [])
            p.add_user("Ping.")
            step = await p.step()
            out.append({"model": spec.model, "ok": True, "text": step.text.strip()[:60],
                        "usage": asdict(step.usage), "seconds": round(time.monotonic() - started, 2)})
        except Exception as e:  # report every kind of failure, keep going
            out.append({"model": spec.model, "ok": False, "error": f"{type(e).__name__}: {e}"[:300],
                        "seconds": round(time.monotonic() - started, 2)})
    return out
