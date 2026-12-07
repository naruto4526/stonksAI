"""The model call: one request per event, answered in Decision's JSON schema.

AnthropicModel uses Anthropic's SDK with structured outputs (output_config.format) and the effort
setting. Claude Haiku 5.5 and Sonnet 5.5 reject temperature, so answers aren't guaranteed to repeat
exactly; reproducibility comes from storing the exact input, model and output (NFR-6).
FakeModel answers without any API call, for tests and dry runs.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Callable, Protocol

from pydantic import ValidationError

from .pricing import MODELS, PRICES, cost_usd  # noqa: F401  (re-exported)
from .schema import Decision, api_schema

API_KEY_MISSING = "No ANTHROPIC_API_KEY: add it to .env, or pass --model fake for a dry run."


@dataclass
class ModelReply:
    model: str
    decision: Decision | None = None
    raw: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None
    stop_reason: str | None = None


class DecisionModel(Protocol):
    name: str

    def decide(self, system: str, user: str) -> ModelReply: ...


REFUSED = "the model refused"


def parse_reply(model: str, raw: str, input_tokens: int, output_tokens: int, stop_reason: str | None) -> ModelReply:
    reply = ModelReply(model, None, raw, input_tokens, output_tokens, None, stop_reason)
    if stop_reason == "refusal":  # a refusal overrides the schema; asking again won't help
        reply.error = f"{REFUSED}: {' '.join(raw.split())[:300]}" if raw.strip() else REFUSED
        return reply
    if stop_reason == "max_tokens":
        reply.error = "the answer was cut off (max_tokens)"
        return reply
    try:
        reply.decision = Decision.model_validate_json(raw)
    except ValidationError as exc:
        reply.error = f"invalid answer: {exc.errors()[0].get('msg', exc)}"[:500]
    return reply


class AnthropicModel:
    def __init__(self, model: str = MODELS["haiku"], effort: str | None = "medium", max_tokens: int = 16_000,
                 timeout: float = 120.0, api_key: str | None = None) -> None:
        import anthropic  # only needed for real calls

        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError(API_KEY_MISSING)
        self.name, self.effort, self.max_tokens = model, effort, max_tokens
        self._client = anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=2)
        self._schema = api_schema()

    def decide(self, system: str, user: str) -> ModelReply:
        output_config: dict = {"format": {"type": "json_schema", "schema": self._schema}}
        if self.effort:
            output_config["effort"] = self.effort
        try:
            response = self._client.messages.create(
                model=self.name,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                extra_body={"output_config": output_config},
            )
        except Exception as exc:  # network, rate limit, bad request: recorded, never raised
            return ModelReply(self.name, error=f"{type(exc).__name__}: {exc}"[:500])
        raw = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
        usage = response.usage
        return parse_reply(self.name, raw, usage.input_tokens, usage.output_tokens, response.stop_reason)


class FakeModel:
    """Answers from a function (or a fixed 'nothing here' decision) instead of an API.

    The function returns the answer as a dict or JSON text, or (text, stop_reason) to act out a
    refusal or a cut-off answer."""

    name = "fake"

    def __init__(self, answer: Callable[[str, str], str | dict] | None = None) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []

    def decide(self, system: str, user: str) -> ModelReply:
        self.calls.append((system, user))
        if self.answer is None:
            raw = json.dumps({
                "key_facts": [], "explanation": "Dry run: no model was called.", "relevant": False,
                "new_information": False, "event_type": "other", "direction": "none", "confidence": 0,
                "move_size": "none", "surprise_vs_last_quarter": "not_applicable",
                "surprise_vs_last_year": "not_applicable", "horizon": "intraday"})
        else:
            raw = self.answer(system, user)
        stop_reason = "end_turn"
        if isinstance(raw, tuple):
            raw, stop_reason = raw
        raw = raw if isinstance(raw, str) else json.dumps(raw)
        return parse_reply(self.name, raw, len(system + user) // 4, len(raw) // 4, stop_reason)
