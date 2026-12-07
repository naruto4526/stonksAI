"""What the model reads: the system prompt (a versioned file) and one message per event."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

from ..timeutil import IST

PROMPT_NAME = "decision_v1"
SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_NAME}.md").read_text(encoding="utf-8")
# The version names the file and its content, so an edited prompt is never mistaken for the old one
PROMPT_VERSION = f"{PROMPT_NAME}-{hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()[:8]}"
MAX_DOCUMENT_CHARS = 60_000  # about 17,000 tokens; the largest filing in the document test was 38,000 characters


@dataclass
class EventContext:
    company: str
    nse_symbol: str | None
    isin: str | None
    bse_code: str | None
    series: str | None
    keyword_type: str
    subject: str | None
    headline: str | None
    news_time: datetime | None
    in_market_hours: bool
    entry: str  # "today" or "next_open"
    session_date: date
    document_kind: str
    document_pages: int | None
    document_text: str
    document_scanned: bool = False
    decided_at: datetime | None = None
    company_size: str | None = None
    recent: list[str] = field(default_factory=list)


def _when(moment: datetime | None) -> str:
    return moment.astimezone(IST).strftime("%a %d %b %Y %H:%M IST") if moment else "unknown"


def market_phase(moment: datetime) -> str:
    """Where a moment falls against NSE's 09:15-15:30 session (exchange holidays aren't modelled)."""
    local = moment.astimezone(IST)
    if local.weekday() >= 5:
        return "on a weekend"
    if local.time() < time(9, 15):
        return "before the market opened"
    if local.time() < time(15, 30):
        return "during market hours"
    return "after the market closed"


def _gap(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours < 48 else f"{hours // 24} days"


def timing_lines(ctx: "EventContext") -> list[str]:
    """When it was filed, and separately when we decide and when a trade could start."""
    filed = f"Filed: {_when(ctx.news_time)}" + (f", {market_phase(ctx.news_time)}" if ctx.news_time else "")
    start = ("now, in today's session" if ctx.entry == "today"
             else f"at the open on {ctx.session_date:%a %d %b %Y}")
    if ctx.decided_at is None:
        return [filed, f"A trade would start {start}."]
    deciding = f"Deciding at: {_when(ctx.decided_at)}"
    if ctx.news_time is not None:
        lag = (ctx.decided_at - ctx.news_time).total_seconds()
        if lag >= 60:
            deciding += f", {_gap(lag)} after it was filed"
            if ctx.entry == "today" and market_phase(ctx.news_time) != "after the market closed" and lag >= 15 * 60:
                deciding += " (the price may already reflect it)"
    return [filed, f"{deciding}. A trade would start {start}."]


def user_message(ctx: EventContext) -> str:
    text = ctx.document_text
    truncated = len(text) > MAX_DOCUMENT_CHARS
    if truncated:
        text = text[:MAX_DOCUMENT_CHARS]
    pages = f"{ctx.document_pages} pages, " if ctx.document_pages else ""
    lines = [
        f"Company: {ctx.company}",
        f"Identifiers: NSE {ctx.nse_symbol or '-'} ({ctx.series or 'series unknown'}), BSE {ctx.bse_code or '-'}, ISIN {ctx.isin or '-'}",
        f"Company size: {ctx.company_size or 'not given'}",
        f"Exchange subject: {ctx.subject or '-'}",
        f"Headline: {ctx.headline or '-'}",
        f"Our keyword label: {ctx.keyword_type}",
        *timing_lines(ctx),
        "Other filings by this company in the last 5 days:",
        *([f"- {line}" for line in ctx.recent] or ["- none"]),
        "",
        f"Document: {ctx.document_kind}, {pages}{len(ctx.document_text):,} characters"
        + (f"; cut to the first {MAX_DOCUMENT_CHARS:,}" if truncated else "")
        + ("; most pages look scanned, so only part of the filing could be read" if ctx.document_scanned else ""),
        "<document>",
        text,
        "</document>",
    ]
    return "\n".join(lines)
