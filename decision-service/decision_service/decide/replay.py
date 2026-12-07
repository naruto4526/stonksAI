"""Run the decision flow over recorded events, as of when each was first seen (FR-25), and summarise."""

from __future__ import annotations

import json
import time
from collections import Counter
from typing import Callable

from ..report import percentile
from .graph import Deps, build_graph, run_event
from .pricing import cost_usd
from .prompt import PROMPT_VERSION


def _in_time_order(event) -> tuple:
    return (event["first_seen_at"] or "", event["news_time"] or "", event["id"])


def select_events(store, universe: set[str] | None, limit: int | None, event_ids: list[int] | None = None) -> list:
    """The newest non-routine events in the universe (or exactly the events asked for), returned
    oldest first, so they are decided in the order they happened: when one story arrives as
    several filings, the first one is the one that acts."""
    if event_ids:
        return sorted((e for e in (store.get_event(i) for i in event_ids) if e is not None), key=_in_time_order)
    events = [e for e in store.events() if e["status"] != "routine"
              and (universe is None or e["company_id"] in universe)]
    events.sort(key=lambda e: (e["news_time"] or "", e["id"]), reverse=True)
    return sorted(events[:limit] if limit else events, key=_in_time_order)


def _line(number: int, total: int, event, result: dict) -> str:
    head = f"[{number:>3}/{total}] #{event['id']:<6} {(event['nse_symbol'] or event['company'] or '')[:12]:<12} {event['event_type'][:14]:<14}"
    if "existing" in result:
        return f"{head} already decided (decision #{result['existing']['id']}); --again redoes it"
    reply = result.get("reply")
    if reply is None:
        return f"{head} skipped: {result.get('skip_reason')}"
    if reply.get("error") and not reply.get("decision"):
        return f"{head} MODEL ERROR: {reply['error'][:120]}"
    d = reply["decision"]
    verdict = f"{d['direction']:<4} {d['confidence']:>3}% {d['move_size']:<6}" if d["relevant"] else "not relevant    "
    return (f"{head} {verdict} -> {result.get('action', 'none'):<4} | {reply['input_tokens']:,} in / "
            f"{reply['output_tokens']:,} out tokens, {result.get('seconds', 0):.1f} s")


def run(deps: Deps, events: list, mode: str = "replay", again: bool = False,
        log: Callable[[str], None] = print, results: list | None = None, max_cost: float | None = None) -> list[dict]:
    """Decide each event; pass `results` to keep what was done if interrupted.
    Stops before the next event once max_cost US dollars have been spent."""
    graph = build_graph(deps)
    results = [] if results is None else results
    spent = 0.0
    for number, event in enumerate(events, 1):
        if max_cost is not None and spent >= max_cost:
            log(f"Stopped: ${spent:.4f} spent, the limit is ${max_cost:g} (--max-cost).")
            break
        started = time.perf_counter()
        as_of = event["first_seen_at"] if mode == "replay" else None
        result = run_event(deps, graph, event["id"], mode, as_of=as_of, again=again)
        result["seconds"] = time.perf_counter() - started
        results.append(result)
        reply = result.get("reply")
        if reply:
            spent += cost_usd(reply["model"], reply["input_tokens"], reply["output_tokens"]) or 0.0
        log(_line(number, len(events), event, result))
    return results


def summarize(store, model: str, mode: str = "replay") -> str:
    """Everything this model and prompt version has decided so far, in a few lines."""
    rows = [r for r in store.decisions(mode=mode, model=model) if r["prompt_version"] == PROMPT_VERSION]
    if not rows:
        return f"No {mode} decisions yet for {model} with prompt {PROMPT_VERSION}."
    decided = [r for r in rows if r["direction"] is not None]
    skipped = [r for r in rows if r["skip_reason"]]
    errors = [r for r in rows if r["error"] and r["direction"] is None]
    reasons = Counter((r["skip_reason"] or "").split(":")[0] for r in skipped)
    lines = [
        f"DECISIONS ({mode}, {model}, prompt {PROMPT_VERSION}): {len(rows)} events",
        f"  skipped {len(skipped)} ({', '.join(f'{k} {v}' for k, v in reasons.most_common())}); "
        f"decided {len(decided)}; model errors {len(errors)}",
    ]
    if decided:
        relevant = [r for r in decided if r["relevant"]]
        lines.append(f"  relevant {len(relevant)} of {len(decided)}; new information "
                     f"{sum(1 for r in decided if r['new_information'])}")
        directions = Counter(r["direction"] for r in relevant)
        lines.append(f"  direction (relevant only): up {directions['up']}, down {directions['down']}, none {directions['none']}")
        actions = Counter(r["action"] for r in rows)
        lines.append(f"  actions: buy {actions['buy']}, sell {actions['sell']}, none {actions['none']}")
        by_type = Counter((r["event_type"], r["direction"]) for r in relevant)
        if by_type:
            lines.append("  relevant by the model's type: " + ", ".join(
                f"{t} {d} {n}" for (t, d), n in sorted(by_type.items(), key=lambda kv: -kv[1])[:10]))
        tokens_in = [r["input_tokens"] for r in decided if r["input_tokens"]]
        tokens_out = [r["output_tokens"] for r in decided if r["output_tokens"]]
        cost = sum(r["cost_usd"] or 0 for r in rows)
        if tokens_in:
            lines.append(f"  tokens per decision: input median {percentile(tokens_in, 50):,.0f} (max {max(tokens_in):,}), "
                         f"output median {percentile(tokens_out, 50):,.0f}; total cost ${cost:.4f}")
        from ..timeutil import from_iso
        seconds = [(from_iso(r["llm_finished_at"]) - from_iso(r["llm_started_at"])).total_seconds()
                   for r in decided if r["llm_started_at"] and r["llm_finished_at"]]
        if seconds:
            lines.append(f"  model time per decision: median {percentile(seconds, 50):.1f} s, "
                         f"90% under {percentile(seconds, 90):.1f} s, max {max(seconds):.1f} s")
    return "\n".join(lines)


def format_decision(row, event) -> str:
    """One decision in full, for reading by eye."""
    facts = json.loads(row["key_facts"]) if row["key_facts"] else []
    company = (event["company"] if event else "") or ""
    head = f"#{row['id']} event #{row['event_id']} {company[:40]} ({event['nse_symbol'] if event else '-'})"
    if row["skip_reason"]:
        return f"{head}\n  skipped: {row['skip_reason']}"
    if row["direction"] is None:
        return f"{head}\n  model error: {row['error']}"
    lines = [
        head,
        f"  {row['event_type']}: relevant {bool(row['relevant'])}, new {bool(row['new_information'])}, "
        f"{row['direction']} {row['confidence']}% {row['move_size']} over {row['horizon']}; "
        f"surprise q/q {row['surprise_vs_last_quarter']}, y/y {row['surprise_vs_last_year']}",
        f"  action: {row['action']} ({row['action_reason']})",
        *[f"  - {fact}" for fact in facts],
        f"  {row['reasoning']}",
    ]
    return "\n".join(lines)
