"""Live decisions: decide events as the poller finds them.

The events table is the queue. A sweep, every few seconds and whenever the poller signals a new
filing, finds new events for today's or a later session, sets aside companies outside the universe
(status out_of_scope), and queues the rest: in-session news first, since a trade could start now,
then after-hours news, which has until 09:15. Worker threads claim an event in the database (one
UPDATE that only one claimant can win, so several processes can share the work), run the decision
graph as of now, and mark the event decided, or failed if something broke (no trade).

- An unreadable document on the first attempt defers the event for a minute (no decision row),
  by when the other exchange's copy has usually arrived. The second attempt records whatever happens.
- An event left in 'deciding' for longer than stale_claim (its decider died) goes back to new.
- Once the day's live spending reaches daily_budget, events are recorded as skipped, without a call.
- Routine events are never queued. If a later copy turns one into news, the tracker sets it back
  to new and the next sweep picks it up.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from ..report import percentile
from ..timeutil import IST, from_iso, to_iso
from .gate import MARKET_OPEN
from .graph import Deps, build_graph, run_event
from .prompt import PROMPT_VERSION

log = logging.getLogger(__name__)


@dataclass
class LiveConfig:
    workers: int = 3
    sweep_seconds: float = 5.0
    retry_after: float = 60.0  # wait before a second try at an unreadable document
    retry_window: float = 600.0  # only defer events first seen less than this long ago
    stale_claim: float = 600.0  # a claim older than this is taken to be abandoned
    daily_budget: float | None = 2.0  # US dollars of live model calls per IST day; None for no cap


def ist_day_start(moment: datetime) -> str:
    """Midnight IST of moment's day, as ISO UTC (what started_at is compared with)."""
    local = moment.astimezone(IST)
    return to_iso(local.replace(hour=0, minute=0, second=0, microsecond=0))


class LiveDecider:
    def __init__(self, deps: Deps, config: LiveConfig | None = None,
                 on_result: Callable[[dict, dict], None] | None = None) -> None:
        self.deps = deps
        self.config = config or LiveConfig()
        self.on_result = on_result
        if self.config.daily_budget:
            deps.over_budget = self._over_budget
        self.graph = build_graph(deps)
        self.stats: Counter = Counter()
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._lock = threading.Lock()
        self._queued: set[int] = set()
        self._in_flight: set[int] = set()
        self._retry_at: dict[int, float] = {}
        self._attempts: dict[int, int] = {}
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.last_sweep_ok: float | None = None  # time.monotonic() of the last sweep that worked

    # Spending ------------------------------------------------------------------
    def spent_today(self) -> float:
        return self.deps.store.spent_since(ist_day_start(self.deps.clock()), "live")

    def _over_budget(self) -> str | None:
        budget = self.config.daily_budget
        if not budget:
            return None
        spent = self.spent_today()
        return f"daily budget of ${budget:g} reached (${spent:.2f} spent today)" if spent >= budget else None

    # Finding work ----------------------------------------------------------------
    def sweep(self) -> int:
        """Queue the events waiting for a decision. Returns how many were queued."""
        store, now = self.deps.store, self.deps.clock()
        with self._lock:
            keep = set(self._in_flight)
        released = store.release_stale_claims(to_iso(now - timedelta(seconds=self.config.stale_claim)), keep)
        if released:
            self.stats["released"] += len(released)
            log.warning("released abandoned claims on events %s", released)
        local = now.astimezone(IST)
        today = local.date().isoformat()
        queued = 0
        for event in store.pending_events(today):
            event_id = event["id"]
            with self._lock:
                if event_id in self._queued or event_id in self._in_flight:
                    continue
                if self._retry_at.get(event_id, 0.0) > time.monotonic():
                    continue
            if self.deps.universe is not None and event["company_id"] not in self.deps.universe:
                if store.set_event_status(event_id, "out_of_scope", expect="new"):
                    self.stats["out_of_scope"] += 1
                continue
            in_session = event["session_date"] == today and local.time() >= MARKET_OPEN
            with self._lock:
                self._queued.add(event_id)
            self._queue.put(((0 if in_session else 1, event["news_time"] or "", event_id), event_id))
            queued += 1
        self.last_sweep_ok = time.monotonic()
        return queued

    def healthy(self, within: float = 60.0) -> bool:
        """Has a sweep worked in the last `within` seconds (one runs every few seconds)?"""
        return self.last_sweep_ok is not None and time.monotonic() - self.last_sweep_ok < within

    # Deciding ------------------------------------------------------------------
    def decide_one(self, event_id: int) -> dict | None:
        """Claim and decide one event. None if another worker or process had it."""
        store = self.deps.store
        if not store.claim_event(event_id):
            with self._lock:
                self._queued.discard(event_id)
            return None
        with self._lock:
            self._queued.discard(event_id)
            self._in_flight.add(event_id)
            attempt = self._attempts[event_id] = self._attempts.get(event_id, 0) + 1
        event: dict = {"id": event_id}
        try:
            event = dict(store.get_event(event_id))
            first_seen = from_iso(event["first_seen_at"])
            young = first_seen is not None and (self.deps.clock() - first_seen).total_seconds() < self.config.retry_window
            state = run_event(self.deps, self.graph, event_id, mode="live", allow_retry=attempt == 1 and young)
            if state.get("deferred"):
                store.set_event_status(event_id, "new", expect="deciding")
                with self._lock:
                    self._retry_at[event_id] = time.monotonic() + self.config.retry_after
                self.stats["deferred"] += 1
            else:
                store.set_event_status(event_id, "decided", expect="deciding")
                self._count(state)
        except Exception as exc:  # never a trade on a failure; never stop the worker
            log.exception("live decision failed for event %s", event_id)
            state = {"event_id": event_id, "error": f"{type(exc).__name__}: {exc}"[:300]}
            self.stats["failed"] += 1
            try:
                store.set_event_status(event_id, "failed", expect="deciding")
            except Exception:
                log.exception("couldn't mark event %s failed", event_id)
        finally:
            with self._lock:
                self._in_flight.discard(event_id)
        if self.on_result is not None:
            try:
                self.on_result(event, state)
            except Exception:
                log.exception("on_result failed")
        return state

    def _count(self, state: dict) -> None:
        reply = state.get("reply")
        if "existing" in state:
            self.stats["already"] += 1
        elif reply is None:
            self.stats["skipped"] += 1
        elif reply.get("decision") is None:
            self.stats["errors"] += 1
        else:
            self.stats["decided"] += 1
        if state.get("action") in ("buy", "sell"):
            self.stats[state["action"]] += 1

    # Threads ---------------------------------------------------------------------
    def wake(self) -> None:
        """Ask for a sweep now (the poller calls this when it records new filings)."""
        self._wake.set()

    def _sweep_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.sweep()
            except Exception:
                log.exception("live sweep failed")
            self._wake.wait(self.config.sweep_seconds)
            self._wake.clear()

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                _, event_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if self._stop.is_set():
                break
            self.decide_one(event_id)

    def start(self) -> None:
        self._threads.append(threading.Thread(target=self._sweep_loop, name="decide-sweep", daemon=True))
        for n in range(max(1, self.config.workers)):
            self._threads.append(threading.Thread(target=self._work, name=f"decide-{n + 1}", daemon=True))
        for thread in self._threads:
            thread.start()

    def stop(self, timeout: float = 30.0) -> list[int]:
        """Stop taking work and wait for decisions in progress. Returns events still in progress."""
        self._stop.set()
        self._wake.set()
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        with self._lock:
            return sorted(self._in_flight)

    def queued(self) -> int:
        with self._lock:
            return len(self._queued)

    def status_line(self) -> str:
        s = self.stats
        return (f"decisions {s['decided']} (buy {s['buy']}, sell {s['sell']}), skipped {s['skipped']}, "
                f"deferred {s['deferred']}, errors {s['errors'] + s['failed']}, queued {self.queued()}, "
                f"${self.spent_today():.2f} today")


def _secs(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 120 else f"{seconds / 60:.0f} min"


def format_result(event: dict, state: dict, now: datetime) -> str:
    """One console line for a live decision."""
    ident = (event.get("nse_symbol") or event.get("company") or "")[:12]
    head = f"{now.astimezone(IST):%H:%M:%S}  event #{event.get('id', state.get('event_id')):<6} {ident:<12} " \
           f"{(event.get('event_type') or '')[:14]:<14}"
    if "error" in state:
        return f"{head} FAILED: {state['error']}"
    if "existing" in state:
        return f"{head} already decided (decision #{state['existing']['id']})"
    if state.get("deferred"):
        return f"{head} document not readable yet; trying again in a minute"
    news = from_iso(event.get("news_time"))
    after = f"{_secs((now - news).total_seconds())} after filing" if news else ""
    reply = state.get("reply")
    if reply is None:
        return f"{head} skipped: {state.get('skip_reason')}"
    if reply.get("decision") is None:
        return f"{head} MODEL ERROR: {(reply.get('error') or '')[:120]}"
    d = reply["decision"]
    verdict = f"{d['direction']:<4} {d['confidence']:>3}% {d['move_size']:<6}" if d["relevant"] else "not relevant    "
    action = state.get("action", "none")
    times = state.get("times") or {}
    started, finished = from_iso(times.get("llm_started_at")), from_iso(times.get("llm_finished_at"))
    model = f", model {(finished - started).total_seconds():.1f} s" if started and finished else ""
    if action in ("buy", "sell"):
        when = "now" if (state.get("gate") or {}).get("entry") == "today" else "at the open"
        return f"{head} {verdict} -> {action.upper()} {when} | {after}{model}"
    return f"{head} {verdict} -> none ({state.get('action_reason')}) | {after}{model}"


def summarize_live(store, model: str, since: str) -> str:
    """The live decisions made since `since` (ISO UTC), in a few lines."""
    rows = [r for r in store.decisions_since(since, "live", model) if r["prompt_version"] == PROMPT_VERSION]
    if not rows:
        return f"LIVE DECISIONS ({model}): none."
    decided = [r for r in rows if r["direction"] is not None]
    skipped = [r for r in rows if r["skip_reason"]]
    errors = [r for r in rows if r["error"] and r["direction"] is None]
    reasons = Counter((r["skip_reason"] or "").split(":")[0] for r in skipped)
    actions = Counter(r["action"] for r in rows)
    lines = [
        f"LIVE DECISIONS ({model}, prompt {PROMPT_VERSION}): {len(rows)} events",
        f"  skipped {len(skipped)}" + (f" ({', '.join(f'{k} {v}' for k, v in reasons.most_common())})" if skipped else "")
        + f"; decided {len(decided)}; model errors {len(errors)}",
        f"  relevant {sum(1 for r in decided if r['relevant'])} of {len(decided)}; "
        f"actions: buy {actions['buy']}, sell {actions['sell']}, none {actions['none']}; "
        f"cost ${sum(r['cost_usd'] or 0 for r in rows):.4f}",
    ]
    from_filing, from_seen = [], []
    for r in decided:
        event = store.get_event(r["event_id"])
        finished = from_iso(r["finished_at"])
        if event is None or finished is None:
            continue
        if event["news_time"]:
            from_filing.append((finished - from_iso(event["news_time"])).total_seconds())
        if event["first_seen_at"] and not event["backlog"]:
            from_seen.append((finished - from_iso(event["first_seen_at"])).total_seconds())
    if from_seen:
        lines.append(f"  first seen to decision: median {percentile(from_seen, 50):.1f} s, "
                     f"90% under {percentile(from_seen, 90):.1f} s")
    if from_filing:
        lines.append(f"  filing time to decision: median {percentile(from_filing, 50):.1f} s, "
                     f"90% under {percentile(from_filing, 90):.1f} s")
    return "\n".join(lines)
