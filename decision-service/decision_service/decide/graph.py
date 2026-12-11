"""The decision flow for one event, as a fixed LangGraph graph (a workflow, not an agent: Decision 3.1).

    load -> gate --skip--------------------------------------> record
              \\-> document --unreadable------------------------> record
                     \\-> decide (one model call) -> rules -----> record

Every event ends with one decisions row: a skip with its reason, a model error, or a verdict with
the action the fixed rules chose. The one exception is a live first attempt whose document can't
be read yet: it ends with no row ("deferred"), so the live decider can try again a minute later,
when the other exchange's copy has usually arrived. Nothing here places orders.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, TypedDict

from ..companysize import CompanySizes
from ..http import HttpClient
from ..securities import SecurityMaster
from ..timeutil import IST, from_iso, to_iso, utcnow
from . import document as document_mod
from .gate import GateResult, check
from .model import DecisionModel
from .pricing import cost_usd
from .prompt import PROMPT_VERSION, SYSTEM_PROMPT, EventContext, user_message
from .rules import RuleConfig, apply
from .schema import Decision


class State(TypedDict, total=False):
    event_id: int
    mode: str  # "replay" (recorded events, as of when they were first seen) or "live"
    as_of: str  # when the decision is made, ISO-8601 UTC
    event: dict
    copies: list
    gate: dict
    document: dict
    reply: dict
    action: str
    action_reason: str
    skip_reason: str
    times: dict
    decision_id: int
    allow_retry: bool  # live first attempts: an unreadable document defers instead of recording a skip
    deferred: bool


@dataclass
class Deps:
    store: Any
    model: DecisionModel
    securities: SecurityMaster
    universe: set[str] | None
    client: HttpClient
    out_dir: Path | str = Path("data") / "documents"
    rules: RuleConfig = field(default_factory=RuleConfig)
    clock: Callable[[], datetime] = utcnow
    recent_days: int = 5
    sizes: CompanySizes | None = None  # AMFI's average market caps; None leaves "Company size: not given"
    max_lag: timedelta | None = None  # live: skip news that could be traded today but is older than this
    over_budget: Callable[[], str | None] | None = None  # live: a reason when the day's spending cap is reached
    ignore_timing: bool = False  # decide late and stale news too, without acting on it (gate.py)


def _recent_lines(deps: Deps, event: dict) -> list[str]:
    """The company's other events in the days before this one (never after it: no look-ahead)."""
    news = from_iso(event["news_time"])
    if news is None:
        return []
    since = to_iso(news - timedelta(days=deps.recent_days))
    rows = deps.store.company_events(event["company_id"], since, event["news_time"], exclude_id=event["id"])
    lines = []
    for row in rows[-10:]:
        copies = deps.store.event_copies(row["id"])
        text = next((c["subject"] or c["headline"] for c in copies if c["subject"] or c["headline"]), "")
        when = from_iso(row["news_time"]).astimezone(IST).strftime("%d %b %H:%M")
        lines.append(f"{when} IST, {row['event_type']}: {' '.join((text or '').split())[:160]}")
    return lines


def build_graph(deps: Deps):
    from langgraph.graph import END, START, StateGraph

    def load(state: State) -> State:
        event = deps.store.get_event(state["event_id"])
        if event is None:
            raise ValueError(f"no event {state['event_id']}")
        return {
            "event": dict(event),
            "copies": [dict(c) for c in deps.store.event_copies(state["event_id"])],
            "as_of": state.get("as_of") or to_iso(deps.clock()),
            "times": {"started_at": to_iso(deps.clock())},
        }

    def gate(state: State) -> State:
        event = state["event"]
        security = deps.securities.by_isin.get(event["isin"] or event["company_id"])
        result = check(event, security.series if security else None, deps.universe, from_iso(state["as_of"]),
                       max_lag=deps.max_lag, ignore_timing=deps.ignore_timing)
        update: State = {"gate": result.as_dict()}
        if not result.ok:
            update["skip_reason"] = result.reason
        elif deps.over_budget is not None:
            reason = deps.over_budget()
            if reason:
                update["gate"] = {**result.as_dict(), "ok": False, "reason": reason}
                update["skip_reason"] = reason
        return update

    def document(state: State) -> State:
        doc = document_mod.get_document(deps.store, state["event_id"], deps.client, deps.out_dir)
        times = {**state["times"], "document_ready_at": to_iso(deps.clock())}
        if "error" in doc:
            if state.get("allow_retry"):
                return {"document": doc, "times": times, "deferred": True}
            return {"document": doc, "times": times, "skip_reason": f"document unreadable: {doc['error']}"[:500]}
        return {"document": doc, "times": times}

    def decide(state: State) -> State:
        event, doc, gate_info = state["event"], state["document"], state["gate"]
        best = next((c for c in state["copies"] if c["subject"]), None) or (state["copies"] or [{}])[0]
        context = EventContext(
            company=event["company"] or "", nse_symbol=event["nse_symbol"], isin=event["isin"],
            bse_code=event["bse_code"], series=gate_info["series"], keyword_type=event["event_type"],
            subject=best.get("subject"), headline=best.get("headline"), news_time=from_iso(event["news_time"]),
            in_market_hours=bool(event["in_market_hours"]), entry=gate_info["entry"],
            session_date=datetime.fromisoformat(event["session_date"]).date(), document_kind=doc["kind"],
            document_pages=doc.get("pages"), document_text=doc["text"], document_scanned=bool(doc.get("scanned")),
            decided_at=from_iso(state["as_of"]),
            company_size=deps.sizes.describe(event["isin"], event["nse_symbol"]) if deps.sizes else None,
            recent=_recent_lines(deps, event),
        )
        message = user_message(context)
        times = {**state["times"], "llm_started_at": to_iso(deps.clock())}
        reply = deps.model.decide(SYSTEM_PROMPT, message)
        if reply.decision is None and reply.error and reply.error.startswith(("invalid answer", "the answer was cut")):
            first = reply  # one retry on a malformed answer, then no trade (NFR-5)
            reply = deps.model.decide(SYSTEM_PROMPT, message)
            reply.input_tokens += first.input_tokens
            reply.output_tokens += first.output_tokens
        times["llm_finished_at"] = to_iso(deps.clock())
        return {
            "times": times,
            "reply": {
                "model": reply.model, "raw": reply.raw, "error": reply.error,
                "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
                "decision": reply.decision.model_dump(mode="json") if reply.decision else None,
            },
        }

    def earlier_action(state: State) -> dict | None:
        """A buy or sell on the same company and session decided before this one (by time, not by id)."""
        event = state["event"]
        mine = (state["as_of"], event["news_time"] or "", event["id"])
        for row in deps.store.session_actions(event["company_id"], event["session_date"], state["mode"],
                                              deps.model.name, PROMPT_VERSION):
            if row["event_id"] != event["id"] and (row["as_of"], row["news_time"] or "", row["event_id"]) < mine:
                return dict(row)
        return None

    def rules(state: State) -> State:
        answer = state["reply"].get("decision")
        decision = Decision.model_validate(answer) if answer else None
        action, reason = apply(decision, GateResult(**state["gate"]), deps.rules, earlier_action(state))
        if decision is None and state["reply"].get("error"):
            reason = f"model error: {state['reply']['error']}"[:500]
        return {"action": action, "action_reason": reason}

    def record(state: State) -> State:
        gate_info = state.get("gate") or {}
        reply = state.get("reply") or {}
        answer = reply.get("decision") or {}
        times = state.get("times") or {}
        tokens_in, tokens_out = reply.get("input_tokens") or 0, reply.get("output_tokens") or 0

        def flag(name):
            return int(answer[name]) if name in answer else None

        decision_id = deps.store.save_decision(
            event_id=state["event_id"], mode=state["mode"], model=deps.model.name, prompt_version=PROMPT_VERSION,
            as_of=state["as_of"], entry=gate_info.get("entry"), series=gate_info.get("series"),
            tradable_intraday=int(bool(gate_info.get("tradable_intraday"))), skip_reason=state.get("skip_reason"),
            document_id=(state.get("document") or {}).get("id"), relevant=flag("relevant"),
            new_information=flag("new_information"), event_type=answer.get("event_type"),
            direction=answer.get("direction"), confidence=answer.get("confidence"), move_size=answer.get("move_size"),
            surprise_vs_last_quarter=answer.get("surprise_vs_last_quarter"),
            surprise_vs_last_year=answer.get("surprise_vs_last_year"), horizon=answer.get("horizon"),
            key_facts=json.dumps(answer["key_facts"], ensure_ascii=False) if answer else None,
            reasoning=answer.get("explanation"), raw_output=reply.get("raw") or None, error=reply.get("error"),
            input_tokens=tokens_in or None, output_tokens=tokens_out or None,
            cost_usd=cost_usd(reply["model"], tokens_in, tokens_out) if reply else None,
            action=state.get("action") or "none", action_reason=state.get("action_reason") or state.get("skip_reason"),
            started_at=times.get("started_at") or to_iso(deps.clock()), document_ready_at=times.get("document_ready_at"),
            llm_started_at=times.get("llm_started_at"), llm_finished_at=times.get("llm_finished_at"),
            finished_at=to_iso(deps.clock()),
        )
        return {"decision_id": decision_id}

    graph = StateGraph(State)
    for name, node in (("load", load), ("gate", gate), ("document", document), ("decide", decide),
                       ("rules", rules), ("record", record)):
        graph.add_node(name, node)
    graph.add_edge(START, "load")
    graph.add_edge("load", "gate")
    graph.add_conditional_edges("gate", lambda s: "document" if s["gate"]["ok"] else "record",
                                {"document": "document", "record": "record"})
    graph.add_conditional_edges(
        "document", lambda s: "end" if s.get("deferred") else "record" if s.get("skip_reason") else "decide",
        {"decide": "decide", "record": "record", "end": END})
    graph.add_edge("decide", "rules")
    graph.add_edge("rules", "record")
    graph.add_edge("record", END)
    return graph.compile()


def run_event(deps: Deps, graph, event_id: int, mode: str = "replay", as_of: str | None = None,
              again: bool = False, allow_retry: bool = False) -> dict:
    """Decide one event, unless this model and prompt already decided it (again=True redoes it).
    as_of None means now (deps.clock). allow_retry: see the module docstring."""
    existing = deps.store.find_decision(event_id, mode, deps.model.name, PROMPT_VERSION)
    if existing is not None:
        if not again:
            return {"event_id": event_id, "existing": dict(existing)}
        deps.store.delete_decision(existing["id"])
    start: State = {"event_id": event_id, "mode": mode}
    if as_of:
        start["as_of"] = as_of
    if allow_retry:
        start["allow_retry"] = True
    return dict(graph.invoke(start))
