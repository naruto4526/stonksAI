"""The decision step: gate, rules, prompt, schema, document choice and the whole flow with a fake model.

Skipped when LangGraph or Pydantic isn't installed (py -m pip install langgraph pydantic anthropic).
"""

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path

from decision_service.events import EventTracker
from decision_service.http import FetchResult
from decision_service.models import Filing
from decision_service.securities import SecurityMaster
from decision_service.store import Store
from decision_service.timeutil import IST, to_iso

from .helpers import FIXTURES

HAS_DEPS = all(importlib.util.find_spec(m) is not None for m in ("langgraph", "pydantic"))
HAS_PYPDF = importlib.util.find_spec("pypdf") is not None
AXIS = "INE238A01034"
THU = datetime(2026, 11, 19, 10, 0, tzinfo=IST)


def master() -> SecurityMaster:
    m = SecurityMaster()
    for name in ("nse_equity_l.csv", "nse_sme_equity_l.csv", "bse_scrips.csv"):
        m.load_file(FIXTURES / name)
    return m


def answer(**changes) -> dict:
    base = {
        "key_facts": ["Revenue up 12% y/y to Rs 4,663 crore", "Net profit up 18% y/y"],
        "explanation": "Strong growth on both lines, well ahead of the last few quarters.",
        "relevant": True, "new_information": True, "event_type": "results", "direction": "up",
        "confidence": 80, "move_size": "medium", "surprise_vs_last_quarter": "better",
        "surprise_vs_last_year": "better", "horizon": "days",
    }
    return {**base, **changes}


def event_row(**changes) -> dict:
    base = {"id": 1, "company_id": AXIS, "isin": AXIS, "nse_symbol": "AXISBANK", "bse_code": "532215",
            "company": "Axis Bank Limited", "event_type": "results", "status": "new",
            "session_date": "2026-11-19", "news_time": to_iso(THU), "in_market_hours": 1}
    return {**base, **changes}


class FakeClient:
    """Serves fixed bodies by URL and counts requests, like HttpClient.get."""

    def __init__(self, bodies: dict[str, tuple[int, bytes]]):
        self.bodies, self.requests = bodies, []

    def get(self, url, headers=None):
        self.requests.append(url)
        status, body = self.bodies.get(url, (404, b"not found"))
        return FetchResult(url=url, status=status, body=body, elapsed_ms=5.0,
                           headers={"content-type": "application/pdf" if status == 200 else "text/html"})


@unittest.skipUnless(HAS_DEPS, "needs langgraph and pydantic")
class SchemaTests(unittest.TestCase):
    def test_api_schema_has_only_supported_keywords(self):
        from decision_service.decide.schema import api_schema

        schema = api_schema()
        text = json.dumps(schema)
        for word in ("$ref", "$defs", "minimum", "maximum", "maxItems", '"title"'):
            self.assertNotIn(word, text)
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["required"], list(schema["properties"]))
        self.assertEqual(list(schema["properties"])[:2], ["key_facts", "explanation"])  # facts before the verdict
        self.assertNotIn("reasoning", schema["properties"])  # a "reasoning" field can be refused
        self.assertEqual(set(schema["properties"]["direction"]["enum"]), {"up", "down", "none"})

    def test_long_answers_are_trimmed_and_unknown_fields_rejected(self):
        from pydantic import ValidationError

        from decision_service.decide.schema import Decision

        d = Decision.model_validate(answer(key_facts=[f"fact {i}" for i in range(8)], explanation="x" * 3000))
        self.assertEqual(len(d.key_facts), 5)
        self.assertEqual(len(d.explanation), 1500)
        with self.assertRaises(ValidationError):
            Decision.model_validate(answer(price_target=900))
        with self.assertRaises(ValidationError):
            Decision.model_validate(answer(confidence=140))
        with self.assertRaises(ValidationError):
            Decision.model_validate(answer(direction="sideways"))

    def test_enum_values_in_any_case(self):
        from decision_service.decide.schema import Decision

        d = Decision.model_validate(answer(direction="Up", move_size=" MEDIUM", event_type="Results",
                                           surprise_vs_last_quarter="In_Line", horizon="DAYS"))
        self.assertEqual((d.direction.value, d.move_size.value, d.event_type.value), ("up", "medium", "results"))
        self.assertEqual((d.surprise_vs_last_quarter.value, d.horizon.value), ("in_line", "days"))


@unittest.skipUnless(HAS_DEPS, "needs langgraph and pydantic")
class GateTests(unittest.TestCase):
    def check(self, as_of, series="EQ", universe=frozenset({AXIS}), **event):
        from decision_service.decide.gate import check

        return check(event_row(**event), series, set(universe) if universe is not None else None, as_of)

    def test_timing(self):
        cases = [
            (THU.replace(hour=10), True, "today"),
            (THU.replace(hour=14, minute=59), True, "today"),
            (THU.replace(hour=15, minute=0), False, None),  # too late to open an intraday position
            (THU.replace(hour=8, minute=30), True, "next_open"),  # before the open on its own session day
            (THU - timedelta(hours=14), True, "next_open"),  # the evening before
            (THU + timedelta(days=1), False, None),  # its session is over
        ]
        for as_of, ok, entry in cases:
            with self.subTest(as_of=as_of):
                result = self.check(as_of)
                self.assertEqual(result.ok, ok, result.reason)
                self.assertEqual(result.entry, entry)

    def test_ignore_timing(self):
        from datetime import timedelta as td

        from decision_service.decide.gate import check

        def gate(as_of, **kwargs):
            return check(event_row(), "EQ", {AXIS}, as_of, **kwargs)

        late = THU.replace(hour=15, minute=10)
        self.assertFalse(gate(late).ok)
        result = gate(late, ignore_timing=True)
        self.assertTrue(result.ok)
        self.assertEqual((result.entry, result.timing_note), ("today", "too late: seen after 15:00 on its session day"))
        over = gate(THU + timedelta(days=1), ignore_timing=True)
        self.assertEqual(over.timing_note, "too late: its session (19 Nov) had already closed")
        stale = gate(THU.replace(hour=11), max_lag=td(minutes=30), ignore_timing=True)
        self.assertEqual(stale.timing_note, "stale: 60 min after it could first be traded (limit 30 min)")
        self.assertIsNone(gate(THU.replace(hour=10, minute=5), max_lag=td(minutes=30), ignore_timing=True).timing_note)

    def test_universe_symbol_and_routine(self):
        self.assertIn("universe", self.check(THU, company_id="INE000000001").reason)
        self.assertTrue(self.check(THU, universe=None, company_id="INE000000001").ok)
        self.assertEqual(self.check(THU, nse_symbol=None).reason, "no NSE symbol")
        self.assertEqual(self.check(THU, status="routine").reason, "routine filing")

    def test_series(self):
        self.assertTrue(self.check(THU, series="EQ").tradable_intraday)
        be = self.check(THU, series="BE")
        self.assertTrue(be.ok)  # still decided, for the record
        self.assertFalse(be.tradable_intraday)


@unittest.skipUnless(HAS_DEPS, "needs langgraph and pydantic")
class RuleTests(unittest.TestCase):
    def apply(self, series="EQ", entry="today", config=None, **changes):
        from decision_service.decide.gate import GateResult
        from decision_service.decide.rules import RuleConfig, apply
        from decision_service.decide.schema import Decision

        gate = GateResult(True, None, entry, series, series == "EQ")
        return apply(Decision.model_validate(answer(**changes)), gate, config or RuleConfig())

    def test_actions(self):
        from decision_service.decide.rules import RuleConfig

        self.assertEqual(self.apply()[0], "buy")
        self.assertEqual(self.apply(direction="down")[0], "sell")
        self.assertIn("next open", self.apply(entry="next_open")[1])
        for changes, reason in [
            ({"relevant": False}, "not relevant"),
            ({"new_information": False}, "not new information"),
            ({"direction": "none"}, "no direction"),
            ({"confidence": 69}, "confidence 69 is below 70"),
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(self.apply(**changes), ("none", reason))
        self.assertEqual(self.apply(direction="down", config=RuleConfig(allow_short=False))[0], "none")
        self.assertIn("BE series", self.apply(series="BE")[1])

    def test_a_lower_threshold_for_paper_trading(self):
        from decision_service.decide.rules import RuleConfig

        paper = RuleConfig(min_confidence=35)
        self.assertEqual(self.apply(confidence=35, config=paper), ("buy", "up at 35% confidence, entry today"))
        self.assertEqual(self.apply(confidence=34, config=paper), ("none", "confidence 34 is below 35"))
        self.assertEqual(self.apply(confidence=40, direction="down", config=paper)[0], "sell")
        self.assertEqual(self.apply(confidence=40, relevant=False, config=paper), ("none", "not relevant"))

    def test_late_decisions_never_act(self):
        from decision_service.decide.gate import GateResult
        from decision_service.decide.rules import RuleConfig, apply
        from decision_service.decide.schema import Decision

        note = "too late: seen after 15:00 on its session day"
        gate = GateResult(True, None, "today", "EQ", True, timing_note=note)
        self.assertEqual(apply(Decision.model_validate(answer()), gate, RuleConfig()),
                         ("none", f"would buy (up at 80% confidence, entry today), but {note} (timing check off)"))
        self.assertEqual(apply(Decision.model_validate(answer(relevant=False)), gate, RuleConfig()),
                         ("none", f"not relevant; also {note} (timing check off)"))

    def test_one_action_per_company_and_session(self):
        from decision_service.decide.gate import GateResult
        from decision_service.decide.rules import RuleConfig, apply
        from decision_service.decide.schema import Decision

        earlier = {"id": 7, "event_id": 70, "action": "buy"}
        gate = GateResult(True, None, "today", "EQ", True)
        action, reason = apply(Decision.model_validate(answer(direction="down")), gate, RuleConfig(), earlier)
        self.assertEqual(action, "none")
        self.assertEqual(reason, "sell skipped: already a buy on this company this session (decision #7, event #70)")
        # A verdict that wouldn't act anyway keeps its own reason
        self.assertEqual(apply(Decision.model_validate(answer(confidence=40)), gate, RuleConfig(), earlier)[1],
                         "confidence 40 is below 70")


@unittest.skipUnless(HAS_DEPS, "needs langgraph and pydantic")
class PromptAndModelTests(unittest.TestCase):
    def test_user_message(self):
        from decision_service.decide.prompt import MAX_DOCUMENT_CHARS, PROMPT_VERSION, EventContext, user_message

        ctx = EventContext(company="Axis Bank Limited", nse_symbol="AXISBANK", isin=AXIS, bse_code="532215",
                           series="EQ", keyword_type="results", subject="Financial Result Updates", headline=None,
                           news_time=THU, in_market_hours=True, entry="today", session_date=THU.date(),
                           document_kind="pdf", document_pages=3, document_text="Revenue 4,663.27",
                           recent=["18 Nov 17:00 IST, management: Appointment of CFO"])
        text = user_message(ctx)
        self.assertTrue(PROMPT_VERSION.startswith("decision_v1-"))
        self.assertIn("NSE AXISBANK (EQ)", text)
        self.assertIn("Thu 19 Nov 2026 10:00 IST, during market hours", text)
        self.assertIn("- 18 Nov 17:00 IST, management", text)
        self.assertIn("<document>\nRevenue 4,663.27\n</document>", text)
        ctx.document_text, ctx.entry = "y" * (MAX_DOCUMENT_CHARS + 10), "next_open"
        long = user_message(ctx)
        self.assertIn("cut to the first 60,000", long)
        self.assertIn("at the open on Thu 19 Nov 2026", long)

    def test_filing_time_and_decision_time_are_separate(self):
        from decision_service.decide.prompt import EventContext, timing_lines

        def lines(news, decided, entry, session):
            ctx = EventContext(company="APL Apollo Tubes Ltd", nse_symbol="APLAPOLLO", isin=None, bse_code=None,
                               series="EQ", keyword_type="agreement", subject=None, headline=None, news_time=news,
                               in_market_hours=False, entry=entry, session_date=session, document_kind="pdf",
                               document_pages=4, document_text="", decided_at=decided)
            return timing_lines(ctx)

        monday = datetime(2026, 11, 23, 7, 58, tzinfo=IST)
        # Filed before the open, first seen at 11:21 (the poller started late): not "during market hours"
        self.assertEqual(lines(monday, monday.replace(hour=11, minute=21), "today", monday.date()), [
            "Filed: Mon 23 Nov 2026 07:58 IST, before the market opened",
            "Deciding at: Mon 23 Nov 2026 11:21 IST, 3 h 23 min after it was filed (the price may already reflect it). "
            "A trade would start now, in today's session.",
        ])
        # Seen at once, before the open
        self.assertEqual(lines(monday, monday + timedelta(seconds=20), "next_open", monday.date())[1],
                         "Deciding at: Mon 23 Nov 2026 07:58 IST. A trade would start at the open on Mon 23 Nov 2026.")
        saturday = datetime(2026, 11, 21, 18, 5, tzinfo=IST)
        self.assertEqual(lines(saturday, saturday + timedelta(minutes=2), "next_open", date(2026, 11, 23)), [
            "Filed: Sat 21 Nov 2026 18:05 IST, on a weekend",
            "Deciding at: Sat 21 Nov 2026 18:07 IST, 2 min after it was filed. A trade would start at the open on Mon 23 Nov 2026.",
        ])
        evening = datetime(2026, 11, 19, 16, 40, tzinfo=IST)
        self.assertEqual(lines(evening, None, "next_open", date(2026, 11, 20))[0],
                         "Filed: Thu 19 Nov 2026 16:40 IST, after the market closed")

    def test_replies_and_cost(self):
        from decision_service.decide.model import parse_reply
        from decision_service.decide.pricing import cost_usd

        good = parse_reply("fake", json.dumps(answer()), 100, 50, "end_turn")
        self.assertIsNone(good.error)
        self.assertEqual(good.decision.direction.value, "up")
        self.assertIn("cut off", parse_reply("fake", "{", 100, 50, "max_tokens").error)
        self.assertTrue(parse_reply("fake", '{"relevant": true}', 1, 1, "end_turn").error.startswith("invalid answer"))
        refused = parse_reply("fake", "I can't help with that.", 100, 8, "refusal")
        self.assertIsNone(refused.decision)
        self.assertEqual(refused.error, "the model refused: I can't help with that.")
        capitals = parse_reply("fake", json.dumps(answer(direction="DOWN")), 100, 50, "end_turn")
        self.assertEqual(capitals.decision.direction.value, "down")
        self.assertEqual(cost_usd("claude-haiku-5-5", 10_000, 1_000), 0.0015)
        self.assertEqual(cost_usd("claude-haiku-5-5", 200_000, 0), 0.1)  # long prompts cost more
        self.assertEqual(cost_usd("claude-sonnet-5-5", 10_000, 1_000), 0.03)


@unittest.skipUnless(HAS_DEPS, "needs langgraph and pydantic")
class DocumentChoiceTests(unittest.TestCase):
    def test_pdf_first_and_nse_before_bse(self):
        from decision_service.decide.document import ranked_copies

        copies = [
            {"exchange": "NSE", "attachment_url": "https://x/a.xml"},
            {"exchange": "BSE", "attachment_url": "https://y/b.pdf"},
            {"exchange": "NSE", "attachment_url": "https://x/c.pdf"},
            {"exchange": "NSE", "attachment_url": "https://x/c.pdf"},  # the same file from another feed
            {"exchange": "BSE", "attachment_url": None},
        ]
        self.assertEqual([c["attachment_url"] for c in ranked_copies(copies)],
                         ["https://x/c.pdf", "https://y/b.pdf", "https://x/a.xml"])

    def test_xbrl_text(self):
        from decision_service import documents

        from .test_documents import XBRL

        text, info = documents.extract_text(XBRL, "xbrl")
        self.assertIn("RevenueFromOperations: 1000", text)
        self.assertIn("ProfitLossForPeriod: 200", text)
        self.assertEqual(info["chars"], len(text))


class FlowFixture:
    """A store with Axis Bank events and the pieces to decide them: a fake model and a fake web server.
    Shared by FlowTests here, the live tests and the PostgreSQL tests."""

    NSE_URL = "https://nsearchives.nseindia.com/corporate/AXIS_RESULTS.pdf"
    BSE_URL = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/axis-results.pdf"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.use_store(Store(Path(self.tmp.name) / "db.sqlite"), Path(self.tmp.name))

    def use_store(self, store, directory: Path, target=None):
        """Also called by the PostgreSQL tests, to run these same tests on a PostgreSQL store.
        target: what Store() opens to reach the same database (default: directory/db.sqlite)."""
        from .test_documents import make_pdf

        self.dir = directory
        self.store = store
        self.target = target or directory / "db.sqlite"
        self.securities = master()
        self.tracker = EventTracker(self.store, self.securities, run_id=self.store.start_run(["nse_rss", "bse_rss"]))
        self.make_pdf = make_pdf
        self.pdf = make_pdf(["Unaudited financial results for the quarter ended 30 September 2026, prepared under "
                             "Regulation 33 of the SEBI Listing Regulations and reviewed by the auditors",
                             "Revenue from Operations 4,663.27 4,302.81 8.38% ; Profit after tax 1,210.40 1,025.77 18.00% "
                             "; Earnings per share 3.92 3.32"])

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def see(self, filing: Filing, at: datetime) -> int:
        run_id = self.tracker.run_id
        self.store.record_sightings(run_id, [filing], at, backlog=False)
        outcome = self.tracker.process(filing, at)
        self.store.set_sighting_events(run_id, [(filing.source, filing.source_id, outcome.event_id,
                                                 outcome.company_id, outcome.event_type)])
        return outcome.event_id

    def urls(self, n: str = "") -> tuple[str, str]:
        return self.NSE_URL.replace(".pdf", f"{n}.pdf"), self.BSE_URL.replace(".pdf", f"{n}.pdf")

    def results_event(self, at=THU, n: str = "") -> int:
        nse_url, bse_url = self.urls(n)
        nse = Filing(source="nse_rss", exchange="NSE", source_id=nse_url.rsplit("/", 1)[1], company="Axis Bank Limited",
                     published_at=at, subject="Financial Result Updates", headline="Axis Bank has submitted results",
                     attachment_url=nse_url)
        bse = Filing(source="bse_rss", exchange="BSE", source_id=bse_url.rsplit("/", 1)[1], company="AXIS BANK LTD.",
                     published_at=at + timedelta(seconds=40), headline="Financial Results for Sep 2026",
                     symbol="532215", attachment_url=bse_url)
        event_id = self.see(nse, at)
        self.assertEqual(self.see(bse, at + timedelta(seconds=40)), event_id)
        return event_id

    def deps(self, model, client):
        from decision_service.decide.graph import Deps

        return Deps(store=self.store, model=model, securities=self.securities, universe={AXIS}, client=client,
                    out_dir=self.dir / "documents", clock=lambda: THU + timedelta(minutes=1))


@unittest.skipUnless(HAS_DEPS and HAS_PYPDF, "needs langgraph, pydantic and pypdf")
class FlowTests(FlowFixture, unittest.TestCase):
    """The whole graph on a real store, with a fake model and a fake web server."""

    def test_results_event_is_decided_and_recorded(self):
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel
        from decision_service.decide.prompt import PROMPT_VERSION

        event_id = self.results_event()
        model = FakeModel(lambda system, user: answer())
        client = FakeClient({self.NSE_URL: (404, b""), self.BSE_URL: (200, self.pdf)})  # NSE fails, BSE works
        deps = self.deps(model, client)
        graph = build_graph(deps)
        state = run_event(deps, graph, event_id, as_of=to_iso(THU))
        self.assertEqual(state["action"], "buy")
        self.assertEqual(len(model.calls), 1)
        system, user = model.calls[0]
        self.assertIn("Nifty 500", system)
        self.assertIn("Revenue from Operations 4,663.27", user)
        self.assertIn("NSE AXISBANK (EQ)", user)

        row = self.store.find_decision(event_id, "replay", "fake", PROMPT_VERSION)
        self.assertEqual((row["direction"], row["confidence"], row["action"], row["entry"]), ("up", 80, "buy", "today"))
        self.assertEqual(json.loads(row["key_facts"])[0], "Revenue up 12% y/y to Rs 4,663 crore")
        self.assertIsNone(row["skip_reason"])
        document = self.store.document_for_event(event_id)
        self.assertEqual((document["exchange"], document["kind"], document["pages"]), ("BSE", "pdf", 2))
        self.assertEqual(row["document_id"], document["id"])
        self.assertTrue((self.dir / "documents" / "bse" / "axis-results.pdf").exists())

        # Already decided: no second call. With again=True it's redone, reusing the stored document.
        fetched = len(client.requests)
        self.assertIn("existing", run_event(deps, graph, event_id))
        run_event(deps, graph, event_id, as_of=to_iso(THU), again=True)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(len(client.requests), fetched)
        self.assertEqual(len(self.store.decisions()), 1)

    def test_skips_are_recorded_without_a_model_call(self):
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel

        event_id = self.results_event()
        model = FakeModel(lambda s, u: answer())
        deps = self.deps(model, FakeClient({}))
        graph = build_graph(deps)
        late = run_event(deps, graph, event_id, as_of=to_iso(THU.replace(hour=15, minute=30)))
        self.assertIn("too late", late["skip_reason"])
        row = self.store.decisions()[0]
        self.assertEqual((row["action"], row["direction"]), ("none", None))
        self.assertIn("too late", row["action_reason"])

        unreadable = run_event(deps, graph, event_id, as_of=to_iso(THU), again=True)
        self.assertIn("document unreadable", unreadable["skip_reason"])
        self.assertIn("HTTP 404", unreadable["skip_reason"])
        self.assertEqual(model.calls, [])

    def test_scanned_copies(self):
        from decision_service.decide.document import get_document

        cover = "Please find enclosed the unaudited financial results for the quarter ended 30 September 2026. " * 3
        scanned = self.make_pdf([cover, "", "", ""])  # a typed cover letter, then pages of images
        event_id = self.results_event()
        client = FakeClient({self.NSE_URL: (200, scanned), self.BSE_URL: (200, self.pdf)})
        self.assertEqual(get_document(self.store, event_id, client, self.dir / "d1")["exchange"], "BSE")

        other = self.results_event(THU + timedelta(days=1), "_2")
        nse_url, bse_url = self.urls("_2")
        client = FakeClient({nse_url: (200, scanned), bse_url: (404, b"")})
        doc = get_document(self.store, other, client, self.dir / "d2")
        self.assertEqual((doc["exchange"], doc["scanned"]), ("NSE", 1))

        third = self.results_event(THU + timedelta(days=2), "_3")
        nse_url, bse_url = self.urls("_3")
        client = FakeClient({nse_url: (200, self.make_pdf(["Enclosed.", ""])), bse_url: (404, b"")})
        self.assertIn("looks scanned", get_document(self.store, third, client, self.dir / "d3")["error"])

    def test_malformed_answer_is_retried_once_then_no_trade(self):
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel

        event_id = self.results_event()
        replies = iter(['{"relevant": tru', json.dumps(answer(direction="down", confidence=90))])
        model = FakeModel(lambda s, u: next(replies))
        deps = self.deps(model, FakeClient({self.NSE_URL: (200, self.pdf)}))
        state = run_event(deps, build_graph(deps), event_id, as_of=to_iso(THU))
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(state["action"], "sell")

        model = FakeModel(lambda s, u: "not json")
        deps.model = model
        state = run_event(deps, build_graph(deps), event_id, as_of=to_iso(THU), again=True)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(state["action"], "none")
        self.assertTrue(state["action_reason"].startswith("model error: invalid answer"))
        row = self.store.decisions()[0]
        self.assertEqual(row["raw_output"], "not json")
        self.assertIsNone(row["direction"])

    def test_refusal_is_recorded_without_a_retry(self):
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel

        event_id = self.results_event()
        model = FakeModel(lambda s, u: ("I can't help with that.", "refusal"))
        deps = self.deps(model, FakeClient({self.NSE_URL: (200, self.pdf)}))
        state = run_event(deps, build_graph(deps), event_id, as_of=to_iso(THU))
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(state["action"], "none")
        self.assertEqual(state["action_reason"], "model error: the model refused: I can't help with that.")
        row = self.store.decisions()[0]
        self.assertEqual((row["raw_output"], row["direction"]), ("I can't help with that.", None))

    def test_explanation_is_stored(self):
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel

        event_id = self.results_event()
        deps = self.deps(FakeModel(lambda s, u: answer(direction="Up")), FakeClient({self.NSE_URL: (200, self.pdf)}))
        state = run_event(deps, build_graph(deps), event_id, as_of=to_iso(THU))
        self.assertEqual(state["action"], "buy")
        row = self.store.decisions()[0]
        self.assertEqual((row["direction"], row["reasoning"]), ("up", answer()["explanation"]))

    def test_one_story_in_several_filings_acts_once(self):
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel
        from decision_service.decide.replay import run, select_events

        first = self.results_event()
        offer_url = "https://nsearchives.nseindia.com/corporate/AXIS_OFFER.pdf"
        offer = Filing(source="nse_rss", exchange="NSE", source_id="AXIS_OFFER.pdf", company="Axis Bank Limited",
                       published_at=THU + timedelta(minutes=20), subject="Credit Rating",
                       headline="Rating upgraded to AAA", attachment_url=offer_url)
        second = self.see(offer, THU + timedelta(minutes=20))
        self.assertNotEqual(first, second)
        deps = self.deps(FakeModel(lambda s, u: answer()),
                         FakeClient({self.NSE_URL: (200, self.pdf), offer_url: (200, self.pdf)}))
        events = select_events(self.store, {AXIS}, None)
        self.assertEqual([e["id"] for e in events], [first, second])  # in the order they happened
        results = run(deps, events, log=lambda line: None)
        self.assertEqual([r["action"] for r in results], ["buy", "none"])
        self.assertTrue(results[1]["action_reason"].startswith("buy skipped: already a buy on this company this session"))
        # Another session is free to act again
        later = self.results_event(THU + timedelta(days=1), "_next")
        deps.client = FakeClient({self.urls("_next")[0]: (200, self.pdf)})
        state = run_event(deps, build_graph(deps), later, as_of=to_iso(THU + timedelta(days=1)))
        self.assertEqual(state["action"], "buy")

    def test_company_size_reaches_the_model(self):
        from decision_service.companysize import CompanySizes
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel

        event_id = self.results_event()
        sizes_dir = self.dir / "amfi"
        sizes_dir.mkdir()
        (sizes_dir / "market_cap_2026-06-30.csv").write_text(
            "rank,isin,nse_symbol,company,avg_market_cap_cr,category\n15,INE238A01034,AXISBANK,AXIS Bank Ltd.,405167.74,Large\n",
            encoding="utf-8")
        model = FakeModel(lambda s, u: answer())
        deps = self.deps(model, FakeClient({self.NSE_URL: (200, self.pdf)}))
        deps.sizes = CompanySizes.load_dir(sizes_dir)
        run_event(deps, build_graph(deps), event_id, as_of=to_iso(THU))
        self.assertIn("Company size: average market cap Rs 4,05,168 crore over Jan-Jun 2026 (AMFI), large cap, rank 15",
                      model.calls[0][1])

    def test_recent_filings_are_only_earlier_ones(self):
        from decision_service.decide.graph import build_graph, run_event
        from decision_service.decide.model import FakeModel

        earlier = Filing(source="nse_rss", exchange="NSE", source_id="AXIS_CFO.pdf", company="Axis Bank Limited",
                         published_at=THU - timedelta(days=1), subject="Change in Management",
                         headline="Appointment of Chief Financial Officer", attachment_url="https://x/AXIS_CFO.pdf")
        later = Filing(source="nse_rss", exchange="NSE", source_id="AXIS_ORDER.pdf", company="Axis Bank Limited",
                       published_at=THU + timedelta(hours=2), subject="Credit Rating",
                       headline="Rating upgraded", attachment_url="https://x/AXIS_ORDER.pdf")
        self.see(earlier, THU - timedelta(days=1))
        event_id = self.results_event()
        self.see(later, THU + timedelta(hours=2))
        model = FakeModel(lambda s, u: answer())
        deps = self.deps(model, FakeClient({self.NSE_URL: (200, self.pdf)}))
        run_event(deps, build_graph(deps), event_id, as_of=to_iso(THU))
        user = model.calls[0][1]
        self.assertIn("Change in Management", user)
        self.assertNotIn("Credit Rating", user)  # no look-ahead

    def test_replay_command_with_the_fake_model(self):
        from decision_service.cli import main

        self.results_event()
        self.store.close()
        from decision_service.documents import cache_path
        from decision_service.models import attachment_key

        cached = cache_path(self.dir / "documents", "NSE", attachment_key(self.NSE_URL))  # no network needed
        cached.parent.mkdir(parents=True)
        cached.write_bytes(self.pdf)
        universe = self.dir / "universe.txt"
        universe.write_text(AXIS + "\n")
        db = str(self.dir / "db.sqlite")
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["decide", "--db", db, "--model", "fake", "--universe", str(universe),
                         "--securities-dir", str(self.dir / "none"), "--out", str(self.dir / "documents")])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("Deciding 1 events", text)
        self.assertIn("DECISIONS (replay, fake", text)
        out = io.StringIO()
        with redirect_stdout(out):
            main(["decisions", "--db", db, "--model", "fake", "--skipped"])
        self.assertIn("event #1 Axis Bank Limited", out.getvalue())
        self.store = Store(db)


if __name__ == "__main__":
    unittest.main()
