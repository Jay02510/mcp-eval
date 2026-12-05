"""Claude through the Anthropic Messages API. Needs ANTHROPIC_API_KEY."""
from __future__ import annotations

from mcp_eval.mcp_client import Tool, ToolResult
from mcp_eval.providers.base import Call, Provider, ProviderError, RetryableError, Step, Usage


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, spec, run):
        super().__init__(spec, run)
        import anthropic
        self._sdk = anthropic
        self._api = anthropic.AsyncAnthropic(max_retries=0)  # we retry ourselves
        self._system = ""
        self._tools: list[dict] = []
        self._messages: list[dict] = []

    def start(self, system: str, tools: list[Tool]) -> None:
        self._system = system
        self._tools = [{"name": t.name, "description": t.description, "input_schema": t.input_schema}
                       for t in tools]
        self._messages = []

    def add_user(self, text: str) -> None:
        self._messages.append({"role": "user", "content": text})

    async def _step(self) -> Step:
        sdk = self._sdk
        try:
            resp = await self._api.messages.create(
                model=self.spec.model, max_tokens=self.run.max_tokens, system=self._system,
                tools=self._tools, messages=self._messages, temperature=self.run.temperature)
        except (sdk.RateLimitError, sdk.InternalServerError, sdk.APIConnectionError) as e:
            raise RetryableError(f"{type(e).__name__}: {e}") from e
        except sdk.APIStatusError as e:
            if e.status_code in (429, 500, 502, 503, 504, 529):
                raise RetryableError(f"HTTP {e.status_code}: {e}") from e
            raise ProviderError(f"HTTP {e.status_code}: {e}") from e
        u = resp.usage
        cached = (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0)
        usage = Usage(input=u.input_tokens + cached, output=u.output_tokens, cached=cached)
        calls = [Call(b.id, b.name, dict(b.input or {})) for b in resp.content if b.type == "tool_use"]
        text = "".join(b.text for b in resp.content if b.type == "text")
        if calls:
            # The SDK accepts its own content blocks back (as the Seoul runner does).
            self._messages.append({"role": "assistant", "content": resp.content})
        else:
            self._messages.append({"role": "assistant", "content": text or "(empty)"})
        return Step(text=text if not calls else "", calls=calls, usage=usage, stop=str(resp.stop_reason))

    def add_results(self, results: list[tuple[Call, ToolResult]]) -> None:
        self._messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": c.id, "content": r.text, "is_error": r.is_error}
            for c, r in results]})
