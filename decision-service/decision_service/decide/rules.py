"""Fixed rules that turn a decision into an action (FR-10): the LLM judges, the rules decide."""

from __future__ import annotations

from dataclasses import dataclass

from .gate import GateResult
from .schema import Decision, Direction


@dataclass
class RuleConfig:
    min_confidence: int = 70
    allow_short: bool = True  # paper mode records both directions; the doc's open question decides live


def apply(decision: Decision | None, gate: GateResult, config: RuleConfig, earlier: dict | None = None) -> tuple[str, str]:
    """Returns (action, reason). action is buy, sell or none.

    earlier: a buy or sell already taken on the same company in the same session (a decisions row).
    One story often arrives as several filings (an agreement, an open offer, a presentation), so
    only the first that qualifies acts.

    An event that only got this far because the timing check was off (gate.timing_note) never
    acts: the reason says what it would have done.
    """
    action, reason = _apply(decision, gate, config, earlier)
    if gate.timing_note and action in ("buy", "sell"):
        return "none", f"would {action} ({reason}), but {gate.timing_note} (timing check off)"
    if gate.timing_note:
        return "none", f"{reason}; also {gate.timing_note} (timing check off)"
    return action, reason


def _apply(decision: Decision | None, gate: GateResult, config: RuleConfig, earlier: dict | None) -> tuple[str, str]:
    if decision is None:
        return "none", "no valid decision"
    if not decision.relevant:
        return "none", "not relevant"
    if not decision.new_information:
        return "none", "not new information"
    if decision.direction == Direction.none:
        return "none", "no direction"
    if decision.confidence < config.min_confidence:
        return "none", f"confidence {decision.confidence} is below {config.min_confidence}"
    if decision.direction == Direction.down and not config.allow_short:
        return "none", "down, and shorts are off"
    if not gate.tradable_intraday:
        return "none", f"{gate.series or 'unknown'} series can't be traded intraday"
    action = "buy" if decision.direction == Direction.up else "sell"
    if earlier is not None:
        return "none", (f"{action} skipped: already a {earlier['action']} on this company this session "
                        f"(decision #{earlier['id']}, event #{earlier['event_id']})")
    when = "today" if gate.entry == "today" else "at the next open"
    return action, f"{decision.direction.value} at {decision.confidence}% confidence, entry {when}"
