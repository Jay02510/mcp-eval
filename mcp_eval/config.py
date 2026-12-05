"""Target config: which server to test, with which cases, models and prices.

A config is one YAML file in `configs/`. Paths inside it (case globs, the
server's working directory, the cassette folder) are relative to the repo
root, taken as the config folder's parent. Loading is strict, like the case
loader: an unknown key is an error, so a typo never silently falls back to a
default.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PROVIDERS = ("anthropic", "gemini", "fake")
API_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ServerConfig(Strict):
    transport: Literal["stdio", "http"] = "stdio"
    command: str = ""
    args: list[str] = []
    cwd: str = ""                          # relative to the repo root
    env: dict[str, str] = {}               # extra environment for the server process
    env_from_dotenv: list[str] = []        # names copied from our .env into the server's env
    url: str = ""
    # Name of the server's own fault-injection variable (Seoul: EVAL_FAIL).
    # When set, a case's `fail` tools are passed to the server this way, so the
    # server's real outage text is recorded. When empty, the harness answers
    # those calls itself with a generic outage error.
    fault_env: str = ""

    @model_validator(mode="after")
    def _transport_fields(self) -> "ServerConfig":
        if self.transport == "stdio" and not self.command:
            raise ValueError("stdio server needs `command`")
        if self.transport == "http" and not self.url:
            raise ValueError("http server needs `url`")
        return self


class ModelSpec(Strict):
    provider: Literal["anthropic", "gemini", "fake"]
    model: str = Field(min_length=1)

    @property
    def label(self) -> str:
        return self.model


class Price(Strict):
    """USD per million tokens. Thinking tokens are billed as output."""
    input: float | None = None
    output: float | None = None
    # Optional higher tier for long prompts (Claude Haiku 5.5: over 100K input
    # tokens in one request, every rate is 5x). Applied per model call.
    long_threshold: int | None = None
    long_input: float | None = None
    long_output: float | None = None

    @property
    def known(self) -> bool:
        return self.input is not None and self.output is not None


class RunConfig(Strict):
    cassette_mode: Literal["record", "replay", "live"] = "replay"
    on_miss: Literal["error", "live"] = "error"
    repeats: int = Field(1, ge=1)
    max_turns: int = Field(8, ge=1)        # model calls per user message
    max_tokens: int = Field(1024, ge=1)    # visible answer budget per model call
    temperature: float = 0
    delay_seconds: float = Field(0, ge=0)
    cost_ceiling_usd: float | None = Field(None, gt=0)
    model_timeout_seconds: float = Field(90, gt=0)
    tool_timeout_seconds: float = Field(60, gt=0)


class Config(Strict):
    name: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")
    server: ServerConfig
    cases: list[str] = Field(min_length=1)
    system_prompt: str = ""                # may contain {now}
    timezone: str = "UTC"                  # for {now}, e.g. Asia/Seoul
    models: list[ModelSpec] = Field(min_length=1)
    prices: dict[str, Price] = {}
    judge: list[ModelSpec] = []
    run: RunConfig = RunConfig()
    cassette_dir: str = ""                 # default: cassettes/<name>

    # Set by load_config, not by the YAML.
    root: Path = Path(".")
    source: Path = Path(".")

    @model_validator(mode="after")
    def _unique_models(self) -> "Config":
        labels = [m.label for m in self.models]
        if len(labels) != len(set(labels)):
            raise ValueError(f"model listed twice: {labels}")
        return self

    @property
    def cassette_path(self) -> Path:
        return self.root / (self.cassette_dir or f"cassettes/{self.name}")

    def price(self, model: str) -> Price:
        return self.prices.get(model, Price())

    def missing_prices(self) -> list[str]:
        return [m.model for m in self.models if m.provider != "fake" and not self.price(m.model).known]


class ConfigError(Exception):
    pass


def load_config(path: Path | str) -> Config:
    path = Path(path).resolve()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"{path}: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping")
    try:
        return Config.model_validate({**data, "root": path.parent.parent, "source": path})
    except ValidationError as e:
        msgs = [f"{'.'.join(str(x) for x in err['loc']) or 'config'}: {err['msg']}" for err in e.errors()]
        raise ConfigError(f"{path}:\n" + "\n".join(f"- {m}" for m in msgs)) from None


def missing_keys(models: list[ModelSpec]) -> list[str]:
    """API key variables the given models need but the environment lacks."""
    need = {API_KEY_ENV[m.provider] for m in models if m.provider in API_KEY_ENV}
    return sorted(k for k in need if not os.environ.get(k, "").strip())
