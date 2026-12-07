"""The gate: checks that need no LLM, run before any document is fetched.

An event passes when its company is in the universe (the Nifty 500), it has an NSE symbol, it
isn't routine, and there is still time to act on it:
- seen on its session day between 09:15 and 15:00 IST: a trade can start today;
- seen before 09:15 on its session day, or before its session day (evening, weekend): at the open;
- seen at or after 15:00 on its session day, or after the session: too late, skipped.
Stocks outside the EQ series (BE/BZ trade-for-trade, SME) still get a decision, marked as not
tradable intraday. Exchange holidays aren't modelled yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time

from ..timeutil import IST

MARKET_OPEN = time(9, 15)
LAST_ENTRY = time(15, 0)  # too late to open an intraday position after this


@dataclass
class GateResult:
    ok: bool
    reason: str | None = None
    entry: str | None = None  # "today" or "next_open"
    series: str | None = None
    tradable_intraday: bool = False

    def as_dict(self) -> dict:
        return {"ok": self.ok, "reason": self.reason, "entry": self.entry, "series": self.series,
                "tradable_intraday": self.tradable_intraday}


def check(event, series: str | None, universe: set[str] | None, as_of: datetime) -> GateResult:
    """event: an events row. series: the stock's NSE series. as_of: when the decision is being made."""
    if universe is not None and event["company_id"] not in universe:
        return GateResult(False, "not in the universe (Nifty 500)")
    if not event["nse_symbol"]:
        return GateResult(False, "no NSE symbol")
    if event["status"] == "routine" or event["event_type"] == "routine":
        return GateResult(False, "routine filing")

    session = date.fromisoformat(event["session_date"])
    local = as_of.astimezone(IST)
    if session < local.date():
        return GateResult(False, f"too late: its session ({session:%d %b}) had already closed")
    if session == local.date() and local.time() >= LAST_ENTRY:
        return GateResult(False, "too late: seen after 15:00 on its session day")
    entry = "today" if session == local.date() and local.time() >= MARKET_OPEN else "next_open"
    return GateResult(True, None, entry, series, tradable_intraday=series == "EQ")
