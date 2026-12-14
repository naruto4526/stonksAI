"""NSE trading holidays (equity segment), so the trading session skips days the market is shut.

2026 is from NSE circular NSE/FAOP/71777 (12 Dec 2025), plus 15 Jan 2026 added for the cash
market by NSE/CMTR/72260 (12 Jan 2026). NSE publishes each year's list by circular in December.
Until a year is added here, put its dates in data/securities/nse_holidays.txt, one per line:

    2027-01-26  Republic Day

Weekends are never trading days and needn't be listed. Muhurat trading (a one-hour Diwali
evening session) isn't modelled.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

HOLIDAYS_FILE = Path("data") / "securities" / "nse_holidays.txt"

NSE_HOLIDAYS = {
    date(2026, 1, 15): "Municipal Corporation elections in Maharashtra",
    date(2026, 1, 26): "Republic Day",
    date(2026, 3, 3): "Holi",
    date(2026, 3, 26): "Shri Ram Navami",
    date(2026, 3, 31): "Shri Mahavir Jayanti",
    date(2026, 4, 3): "Good Friday",
    date(2026, 4, 14): "Dr. Baba Saheb Ambedkar Jayanti",
    date(2026, 5, 1): "Maharashtra Day",
    date(2026, 5, 28): "Bakri Id",
    date(2026, 6, 26): "Muharram",
    date(2026, 9, 14): "Ganesh Chaturthi",
    date(2026, 10, 2): "Mahatma Gandhi Jayanti",
    date(2026, 10, 20): "Dussehra",
    date(2026, 11, 10): "Diwali Balipratipada",
    date(2026, 11, 24): "Prakash Gurpurb Sri Guru Nanak Dev",
    date(2026, 12, 25): "Christmas",
}
_extra: dict[date, str] = {}
_LINE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})\s*(.*?)\s*$")


def load_file(path: str | Path = HOLIDAYS_FILE) -> int:
    """Add the dates in a holidays file (YYYY-MM-DD, then an optional name; # starts a comment)."""
    path = Path(path)
    if not path.exists():
        return 0
    added = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0]
        m = _LINE.match(line)
        if m:
            _extra[date.fromisoformat(m.group(1))] = m.group(2) or "holiday"
            added += 1
    return added


def clear_extra() -> None:
    _extra.clear()


def all_holidays() -> dict[date, str]:
    """Every holiday known: the built-in list plus the file's dates, by date."""
    return dict(sorted({**NSE_HOLIDAYS, **_extra}.items()))


def holiday(day: date) -> str | None:
    """The holiday's name if the market is shut that weekday."""
    return NSE_HOLIDAYS.get(day) or _extra.get(day)


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and holiday(day) is None


def years_covered() -> set[int]:
    return {d.year for d in NSE_HOLIDAYS} | {d.year for d in _extra}


def missing_year_warning(today: date) -> str | None:
    """A warning when this year (or next year, from December) has no holidays listed."""
    years = years_covered()
    if today.year not in years:
        return (f"No NSE holidays are listed for {today.year}, so holidays will look like trading days. "
                f"Add NSE's {today.year} list to {HOLIDAYS_FILE}.")
    if today.month == 12 and today.year + 1 not in years:
        return (f"NSE's {today.year + 1} holiday list isn't in yet; add it to {HOLIDAYS_FILE} once NSE "
                "publishes its circular (usually in December).")
    return None
