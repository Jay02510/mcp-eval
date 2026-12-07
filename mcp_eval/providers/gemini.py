"""Gemini through the google-genai SDK. Needs GEMINI_API_KEY.

Gemini 3 models think before answering. Thinking tokens are billed as output
but reported separately (`thoughts_token_count`), so they are counted here as
`thinking` and added to the output side of the cost. The model's own turn is
sent back unchanged, because it carries the "thought signatures" Gemini needs
to continue after a tool call. `run.temperature` is not sent: Google advises
keeping Gemini 3 models at their default temperature.
"""
from __future__ import annotations

import os
import re

from mcp_eval.mcp_client import Tool, ToolResult
from mcp_eval.providers.base import (Call, Provider, ProviderError, QuotaExhausted, RetryableError,
                                     Step, Usage)

RETRYABLE = {429, 500, 502, 503, 504}


def classify(code: int | None, message: str) -> ProviderError:
    """Gemini 429s come in two kinds: a per-minute limit ("Please retry in
    23.1s") worth waiting for, and a per-day limit ("requests per day",
    "retry in 7h43m") that ends the model's run for today."""
    text = message or ""
    if code == 429 and re.search(r"per day|retry in \d+h", text, re.I):
        return QuotaExhausted(f"daily quota used up: {text[:300]}")
    if code in RETRYABLE:
        m = re.search(r"retry in ([\d.]+)s", text)
        return RetryableError(f"HTTP {code}: {text[:300]}", wait=float(m.group(1)) if m else None)
    return ProviderError(f"HTTP {code}: {text[:300]}")


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, spec, run):
        super().__init__(spec, run)
        from google import genai
        from google.genai import errors, types
        self._types, self._errors = types, errors
        # The SDK's own retry uses long backoffs; keep it to one quick retry.
        self._api = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"), http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1)))
        self._config = None
        self._contents: list = []

    def start(self, system: str, tools: list[Tool]) -> None:
        t = self._types
        decls = [t.FunctionDeclaration(name=x.name, description=x.description,
                                       parameters_json_schema=x.input_schema) for x in tools]
        self._config = t.GenerateContentConfig(
            system_instruction=system or None,
            # No temperature: Google recommends leaving Gemini 3 models at the
            # default (1.0); lower values can make them loop. See DESIGN.md.
            # max_output_tokens includes thinking tokens on Gemini 3, so leave room.
            max_output_tokens=self.run.max_tokens * 4,
            tools=[t.Tool(function_declarations=decls)] if decls else None,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
        )
        self._contents = []

    def add_user(self, text: str) -> None:
        t = self._types
        self._contents.append(t.Content(role="user", parts=[t.Part.from_text(text=text)]))

    async def _step(self) -> Step:
        try:
            resp = await self._api.aio.models.generate_content(
                model=self.spec.model, contents=self._contents, config=self._config)
        except self._errors.APIError as e:
            raise classify(e.code, f"{e.status}: {e.message}") from e
        m = resp.usage_metadata
        usage = Usage(input=(m.prompt_token_count or 0) + (m.tool_use_prompt_token_count or 0),
                      output=m.candidates_token_count or 0, thinking=m.thoughts_token_count or 0,
                      cached=m.cached_content_token_count or 0) if m else Usage()
        cand = resp.candidates[0] if resp.candidates else None
        stop = str(cand.finish_reason) if cand else "no candidate"
        if cand and cand.content:
            self._contents.append(cand.content)
        calls = [Call(fc.id or f"call-{i}", fc.name, dict(fc.args or {}))
                 for i, fc in enumerate(resp.function_calls or [])]
        if calls:
            return Step(calls=calls, usage=usage, stop=stop)
        text = resp.text or ""
        if not text:
            raise ProviderError(f"empty reply (finish reason: {stop})")
        return Step(text=text, usage=usage, stop=stop)

    def add_results(self, results: list[tuple[Call, ToolResult]]) -> None:
        t = self._types
        parts = [t.Part.from_function_response(
            name=c.name, response={"error": r.text} if r.is_error else {"result": r.text})
            for c, r in results]
        self._contents.append(t.Content(role="user", parts=parts))
