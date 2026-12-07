"""The model's answer for one event (FR-8), and the JSON schema the API holds it to.

Fields come in the order the model writes them: the facts and a short explanation first, then
the verdict, so the verdict follows from what it has just written down. The field is called
"explanation", not "reasoning": Anthropic warns that a field asking for the model's reasoning
can be refused (reasoning_extraction). It's stored in the decisions table's reasoning column.
"""

from __future__ import annotations

import copy
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EventType(str, Enum):
    results = "results"
    order_win = "order_win"
    agreement = "agreement"
    merger_acquisition = "merger_acquisition"
    fund_raise = "fund_raise"
    capital_return = "capital_return"
    credit_rating = "credit_rating"
    legal_regulatory = "legal_regulatory"
    management = "management"
    shareholding = "shareholding"
    update = "update"
    routine = "routine"
    other = "other"


class Direction(str, Enum):
    up = "up"
    down = "down"
    none = "none"


class MoveSize(str, Enum):
    none = "none"
    small = "small"
    medium = "medium"
    large = "large"


class Surprise(str, Enum):
    better = "better"
    in_line = "in_line"
    worse = "worse"
    not_applicable = "not_applicable"


class Horizon(str, Enum):
    intraday = "intraday"
    days = "days"
    weeks = "weeks"


MAX_FACTS = 5
MAX_EXPLANATION_CHARS = 1500
ENUM_FIELDS = ("event_type", "direction", "move_size", "surprise_vs_last_quarter", "surprise_vs_last_year", "horizon")


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key_facts: list[str] = Field(
        description="Up to 5 facts from the document that matter for the share price, each with its figures.")
    explanation: str = Field(
        description="A short explanation, at most 5 sentences: what the filing says, whether it is new, how big "
                    "it is for this company, and why it should or should not move the price.")
    relevant: bool = Field(
        description="True if the filing could move the share price; false for procedural, routine or immaterial filings.")
    new_information: bool = Field(
        description="True if this is news; false if it repeats, corrects or schedules something already announced.")
    event_type: EventType = Field(description="What kind of filing this is.")
    direction: Direction = Field(description="Which way the price should move: up, down, or none.")
    confidence: int = Field(ge=0, le=100, description="0-100: how sure you are of the direction. Below 50 is a guess.")
    move_size: MoveSize = Field(
        description="Likely size of the move over the horizon: none, small (under 1%), medium (1-3%), large (over 3%).")
    surprise_vs_last_quarter: Surprise = Field(
        description="Results only: revenue and profit against the previous quarter. Otherwise not_applicable.")
    surprise_vs_last_year: Surprise = Field(
        description="Results only: revenue and profit against the same quarter last year. Otherwise not_applicable.")
    horizon: Horizon = Field(description="Over what period the move should play out: intraday, days (2-5 trading days) or weeks.")

    @field_validator("key_facts", mode="before")
    @classmethod
    def _at_most_five(cls, value):
        return list(value)[:MAX_FACTS] if isinstance(value, (list, tuple)) else value

    @field_validator("explanation", mode="before")
    @classmethod
    def _not_too_long(cls, value):
        return value[:MAX_EXPLANATION_CHARS] if isinstance(value, str) else value

    @field_validator(*ENUM_FIELDS, mode="before")
    @classmethod
    def _any_case(cls, value):
        # Structured outputs don't guarantee the case of enum values: "Up" is read as "up"
        return value.strip().lower() if isinstance(value, str) else value


# JSON-schema keywords the structured-outputs feature doesn't accept; Pydantic enforces them instead.
_UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength",
                "minItems", "maxItems", "title", "default"}


def _inline(node, defs):
    if isinstance(node, dict):
        if "$ref" in node:
            target = copy.deepcopy(defs[node["$ref"].rsplit("/", 1)[-1]])
            extra = {k: v for k, v in node.items() if k != "$ref"}
            return _inline({**target, **extra}, defs)
        return {k: _inline(v, defs) for k, v in node.items() if k not in _UNSUPPORTED and k != "$defs"}
    if isinstance(node, list):
        return [_inline(v, defs) for v in node]
    return node


def api_schema() -> dict:
    """Decision's schema with references inlined and only keywords the API accepts."""
    schema = Decision.model_json_schema()
    out = _inline(schema, schema.get("$defs", {}))
    out["additionalProperties"] = False
    out["required"] = list(out["properties"])
    return out
