"""The gate: checks that need no LLM, run before any document is fetched.

An event passes when its company is in the universe (the Nifty 500), it has an NSE symbol, it
isn't routine, and there is still time to act on it:
- seen on its session day between 09:15 and 15:00 IST: a trade can start today;
- seen before 09:15 on its session day, or before its session day (evening, weekend): at the open;
- seen at or after 15:00 on its session day, or after the session: too late, skipped.
Stocks outside the EQ series (BE/BZ trade-for-trade, SME) still get a decision, marked as not
tradable intraday. Holidays roll the session forward (holidays.py).

With max_lag set (live decisions), news that could be traded today is skipped as stale when the
decision comes more than max_lag after it could first be traded: after the filing, or after the
open for a filing made before it. By then the price has usually moved.

With ignore_timing (for trying the model outside market hours), the timing checks (too late,
session over, stale) don't skip: the event goes on to the model, and timing_note says what the
check would have said. The rules then never act on it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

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
    timing_note: str | None = None  # with ignore_timing: the timing check that would have skipped it

    def as_dict(self) -> dict:
        return {"ok": self.ok, "reason": self.reason, "entry": self.entry, "series": self.series,
                "tradable_intraday": self.tradable_intraday, "timing_note": self.timing_note}


def check(event, series: str | None, universe: set[str] | None, as_of: datetime,
          max_lag: timedelta | None = None, ignore_timing: bool = False) -> GateResult:
    """event: an events row. series: the stock's NSE series. as_of: when the decision is being made."""
    if universe is not None and event["company_id"] not in universe:
        return GateResult(False, "not in the universe (Nifty 500)")
    if not event["nse_symbol"]:
        return GateResult(False, "no NSE symbol")
    if event["status"] == "routine" or event["event_type"] == "routine":
        return GateResult(False, "routine filing")

    session = date.fromisoformat(event["session_date"])
    local = as_of.astimezone(IST)
    late = None
    if session < local.date():
        late = f"too late: its session ({session:%d %b}) had already closed"
    elif session == local.date() and local.time() >= LAST_ENTRY:
        late = "too late: seen after 15:00 on its session day"
    if late and not ignore_timing:
        return GateResult(False, late)
    entry = "today" if session <= local.date() and local.time() >= MARKET_OPEN else "next_open"
    if not late and entry == "today" and max_lag is not None and event["news_time"]:
        opened = datetime.combine(session, MARKET_OPEN, tzinfo=IST)
        tradable_from = max(datetime.fromisoformat(event["news_time"]).astimezone(IST), opened)
        lag = local - tradable_from
        if lag > max_lag:
            late = (f"stale: {int(lag.total_seconds() // 60)} min after it could first be traded "
                    f"(limit {int(max_lag.total_seconds() // 60)} min)")
            if not ignore_timing:
                return GateResult(False, late)
    return GateResult(True, None, entry, series, tradable_intraday=series == "EQ", timing_note=late)
