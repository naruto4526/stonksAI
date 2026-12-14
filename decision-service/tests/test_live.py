"""Live decisions: the events-table queue, the live decider and the poll --decide / worker commands."""

import io
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path

from decision_service import holidays
from decision_service.cli import main
from decision_service.events import trading_session
from decision_service.models import Filing
from decision_service.store import Store
from decision_service.timeutil import IST, to_iso, utcnow

from .helpers import FIXTURES, FeedServer, cached_route, fixture
from .test_decide import AXIS, HAS_DEPS, HAS_PYPDF, THU, FakeClient, FlowFixture, answer


class HolidayTests(unittest.TestCase):
    def tearDown(self):
        holidays.clear_extra()

    def test_sessions_skip_holidays(self):
        def session(y, m, d, hh, mm):
            return trading_session(datetime(y, m, d, hh, mm, tzinfo=IST))

        self.assertEqual(session(2026, 12, 25, 11, 0), (date(2026, 12, 28), False))  # Christmas, a Friday
        self.assertEqual(session(2026, 12, 24, 18, 0), (date(2026, 12, 28), False))  # the evening before
        self.assertEqual(session(2026, 11, 23, 20, 0), (date(2026, 11, 25), False))  # 24 Nov: Guru Nanak Jayanti
        self.assertEqual(session(2026, 11, 25, 10, 0), (date(2026, 11, 25), True))

    def test_holidays_file_and_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nse_holidays.txt"
            path.write_text("# NSE 2027\n2027-01-26  Republic Day\n\n2027-03-22 Holi  # tentative\n", encoding="utf-8")
            self.assertTrue(holidays.is_trading_day(date(2027, 1, 26)))
            self.assertIn("2027", holidays.missing_year_warning(date(2026, 12, 11)))
            self.assertIn("No NSE holidays are listed for 2027", holidays.missing_year_warning(date(2027, 2, 1)))
            self.assertEqual(holidays.load_file(path), 2)
        self.assertFalse(holidays.is_trading_day(date(2027, 1, 26)))
        self.assertEqual(holidays.holiday(date(2027, 3, 22)), "Holi")
        self.assertIsNone(holidays.missing_year_warning(date(2026, 12, 11)))
        self.assertEqual(holidays.load_file(Path("no/such/file.txt")), 0)


class QueueTests(unittest.TestCase):
    """events.status as the queue, on its own (no LLM packages needed)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "db.sqlite")
        self.event_id = self.store.create_event(
            company_id=AXIS, isin=AXIS, nse_symbol="AXISBANK", company="Axis Bank Limited", event_type="results",
            status="new", session_date="2026-11-19", news_time=to_iso(THU), first_seen_at=to_iso(THU),
            first_source="nse_rss", first_run_id=1, copies=1, sources="nse_rss", exchanges="NSE", in_market_hours=1,
            backlog=0)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_only_one_claim_wins(self):
        other = Store(Path(self.tmp.name) / "db.sqlite")  # a second process, in effect
        try:
            self.assertTrue(self.store.claim_event(self.event_id))
            self.assertFalse(other.claim_event(self.event_id))
            self.assertFalse(self.store.claim_event(self.event_id))
            self.assertEqual(self.store.get_event(self.event_id)["status"], "deciding")
        finally:
            other.close()
        self.assertEqual(self.store.pending_events("2026-11-19"), [])

    def test_pending_events_and_abandoned_claims(self):
        self.assertEqual([e["id"] for e in self.store.pending_events("2026-11-19")], [self.event_id])
        self.assertEqual(self.store.pending_events("2026-11-20"), [])  # its session is over
        self.store.claim_event(self.event_id)
        later = to_iso(utcnow() + timedelta(minutes=1))
        self.assertEqual(self.store.release_stale_claims(later, keep={self.event_id}), [])  # still ours
        self.assertEqual(self.store.release_stale_claims(later), [self.event_id])
        self.assertEqual(self.store.get_event(self.event_id)["status"], "new")
        self.assertFalse(self.store.set_event_status(self.event_id, "decided", expect="deciding"))

    def test_rebuild_refuses_to_orphan_decisions(self):
        self.store.save_decision(event_id=self.event_id, mode="live", model="fake", prompt_version="v", action="none",
                                 started_at=to_iso(THU), cost_usd=0.002)
        self.assertEqual(self.store.decisions_for_runs(1), 1)
        self.assertEqual(self.store.spent_since(to_iso(THU - timedelta(hours=1))), 0.002)
        db = str(Path(self.tmp.name) / "db.sqlite")
        with self.assertRaises(SystemExit) as raised, redirect_stdout(io.StringIO()):
            main(["events", "--rebuild", "--db", db])
        self.assertIn("1 decisions refer to events", str(raised.exception))
        out = io.StringIO()
        with redirect_stdout(out):
            main(["events", "--rebuild", "--force", "--db", db, "--securities-dir", str(FIXTURES)])
        self.assertIn("Deleted 1 decisions", out.getvalue())


@unittest.skipUnless(HAS_DEPS and HAS_PYPDF, "needs langgraph, pydantic and pypdf")
class LiveDeciderTests(FlowFixture, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.use_store(Store(Path(self.tmp.name) / "db.sqlite"), Path(self.tmp.name))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def decider(self, model=None, client=None, store=None, clock=THU + timedelta(minutes=1), **config):
        from decision_service.decide.live import LiveConfig, LiveDecider
        from decision_service.decide.model import FakeModel

        deps = self.deps(model or FakeModel(lambda s, u: answer()), client or FakeClient({self.NSE_URL: (200, self.pdf)}))
        deps.clock = lambda: clock
        if store is not None:
            deps.store = store
        results = []
        decider = LiveDecider(deps, LiveConfig(**{"workers": 2, "sweep_seconds": 0.05, **config}),
                              on_result=lambda event, state: results.append((event, state)))
        return decider, results

    def wait_for(self, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.02)
        return False

    def test_decides_in_the_background(self):
        event_id = self.results_event()
        decider, results = self.decider()
        decider.start()
        decider.wake()
        try:
            self.assertTrue(self.wait_for(lambda: self.store.get_event(event_id)["status"] == "decided"))
        finally:
            self.assertEqual(decider.stop(), [])
        row = self.store.decisions()[0]
        self.assertEqual((row["mode"], row["action"], row["entry"]), ("live", "buy", "today"))
        signal = self.store.signals()[0]  # what the trading service picks up
        self.assertEqual((signal["decision_id"], signal["event_id"], signal["action"], signal["entry"]),
                         (row["id"], event_id, "buy", "today"))
        self.assertEqual(signal["nse_symbol"], self.store.get_event(event_id)["nse_symbol"])
        self.assertEqual(decider.stats["buy"], 1)
        self.assertEqual(len(decider.deps.model.calls), 1)
        event, state = results[0]
        from decision_service.decide.live import format_result, summarize_live

        line = format_result(event, state, THU + timedelta(minutes=1))
        self.assertIn("-> BUY now | 60 s after filing", line)
        summary = summarize_live(self.store, "fake", to_iso(THU))
        self.assertIn("actions: buy 1, sell 0, none 0", summary)
        self.assertIn("filing time to decision: median 60.0 s", summary)

    def test_two_deciders_never_decide_the_same_event(self):
        event_id = self.results_event()
        second_store = Store(self.target)  # a second connection, as a second process would have
        try:
            first, _ = self.decider()
            second, _ = self.decider(store=second_store)
            outcomes = []
            threads = [threading.Thread(target=lambda d=d: outcomes.append(d.decide_one(event_id))) for d in (first, second)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            second_store.close()
        self.assertEqual(sum(1 for o in outcomes if o is None), 1)
        self.assertEqual(len(self.store.decisions()), 1)
        self.assertEqual(len(first.deps.model.calls) + len(second.deps.model.calls), 1)

    def test_out_of_universe_and_routine_events_are_not_decided(self):
        event_id = self.results_event()
        other = Filing(source="nse_rss", exchange="NSE", source_id="OTHER.pdf", company="Some Other Company Limited",
                       published_at=THU, subject="Financial Result Updates", attachment_url="https://x/OTHER.pdf")
        other_id = self.see(other, THU)
        decider, _ = self.decider()
        self.store.set_event_status(event_id, "routine")
        self.assertEqual(decider.sweep(), 0)
        self.assertEqual(self.store.get_event(other_id)["status"], "out_of_scope")
        # A later copy turns the routine event into news: the tracker sets it back to new
        self.store.set_event_status(event_id, "new")
        self.assertEqual(decider.sweep(), 1)
        self.assertEqual(decider.sweep(), 0)  # already queued

    def test_in_session_news_goes_first(self):
        evening = self.results_event(THU.replace(hour=17), "_evening")  # for tomorrow's session
        morning = self.results_event(THU.replace(hour=10, minute=30), "_morning")  # tradable now
        decider, _ = self.decider(clock=THU.replace(hour=10, minute=31))
        self.assertEqual(decider.sweep(), 2)
        self.assertEqual([decider._queue.get()[1] for _ in range(2)], [morning, evening])

    def test_unreadable_document_waits_for_the_other_copy(self):
        nse_url, bse_url = self.urls("_late")
        nse = Filing(source="nse_rss", exchange="NSE", source_id="AXIS_RESULTS_late.pdf", company="Axis Bank Limited",
                     published_at=THU, subject="Financial Result Updates", attachment_url=nse_url)
        event_id = self.see(nse, THU)
        client = FakeClient({nse_url: (404, b"")})
        decider, results = self.decider(client=client, retry_after=0)
        decider.sweep()
        state = decider.decide_one(event_id)
        self.assertTrue(state["deferred"])
        self.assertEqual(self.store.get_event(event_id)["status"], "new")
        self.assertEqual(self.store.decisions(), [])
        # The BSE copy arrives with a readable file; the second try uses it
        bse = Filing(source="bse_rss", exchange="BSE", source_id="axis-results_late.pdf", company="AXIS BANK LTD.",
                     published_at=THU + timedelta(seconds=40), symbol="532215", attachment_url=bse_url)
        self.assertEqual(self.see(bse, THU + timedelta(seconds=40)), event_id)
        client.bodies[bse_url] = (200, self.pdf)
        self.assertEqual(decider.sweep(), 1)
        state = decider.decide_one(event_id)
        self.assertEqual(state["action"], "buy")
        self.assertEqual(self.store.document_for_event(event_id)["exchange"], "BSE")
        self.assertEqual(decider.stats["deferred"], 1)

    def test_second_unreadable_attempt_is_recorded(self):
        event_id = self.results_event()
        decider, _ = self.decider(client=FakeClient({}), retry_after=0)
        decider.sweep()
        self.assertTrue(decider.decide_one(event_id)["deferred"])
        decider.sweep()
        state = decider.decide_one(event_id)
        self.assertIn("document unreadable", state["skip_reason"])
        self.assertEqual(self.store.get_event(event_id)["status"], "decided")

    def test_daily_budget(self):
        from decision_service.decide.model import FakeModel

        event_id = self.results_event()
        self.store.save_decision(event_id=999, mode="live", model="fake", prompt_version="v", action="none",
                                 started_at=to_iso(THU), cost_usd=0.01)
        model = FakeModel(lambda s, u: answer())
        decider, _ = self.decider(model=model, daily_budget=0.005)
        state = decider.decide_one(event_id)
        self.assertEqual(state["skip_reason"], "daily budget of $0.005 reached ($0.01 spent today)")
        self.assertEqual(model.calls, [])

    def test_ignore_timing_runs_the_model_after_15_00(self):
        from decision_service.decide.model import FakeModel
        from decision_service.decide.prompt import PROMPT_VERSION

        event_id = self.results_event()
        model = FakeModel(lambda s, u: answer())
        decider, _ = self.decider(model=model, clock=THU.replace(hour=15, minute=10))
        decider.deps.ignore_timing = True
        state = decider.decide_one(event_id)
        self.assertEqual(len(model.calls), 1)
        self.assertIn("A trade would start now, in today's session.", model.calls[0][1])
        self.assertEqual(state["action"], "none")
        self.assertEqual(state["action_reason"], "would buy (up at 80% confidence, entry today), but too late: "
                                                 "seen after 15:00 on its session day (timing check off)")
        self.assertEqual(self.store.session_actions(AXIS, "2026-11-19", "live", "fake", PROMPT_VERSION), [])

    def test_without_ignore_timing_late_news_is_skipped(self):
        from decision_service.decide.model import FakeModel

        event_id = self.results_event()
        model = FakeModel(lambda s, u: answer())
        decider, _ = self.decider(model=model, clock=THU.replace(hour=15, minute=10))
        self.assertEqual(decider.decide_one(event_id)["skip_reason"], "too late: seen after 15:00 on its session day")
        self.assertEqual(model.calls, [])

    def test_stale_news_is_skipped(self):
        event_id = self.results_event()
        decider, _ = self.decider(clock=THU + timedelta(minutes=45))
        decider.deps.max_lag = timedelta(minutes=30)
        state = decider.decide_one(event_id)
        self.assertEqual(state["skip_reason"], "stale: 45 min after it could first be traded (limit 30 min)")

    def test_pre_open_filing_counts_from_the_open(self):
        from decision_service.decide.gate import check

        event = {"company_id": AXIS, "nse_symbol": "AXISBANK", "status": "new", "event_type": "agreement",
                 "session_date": "2026-11-23", "news_time": "2026-11-23T02:19:41+00:00"}  # 07:49 IST
        late = datetime(2026, 11, 23, 11, 21, tzinfo=IST)
        self.assertEqual(check(event, "EQ", None, late, timedelta(minutes=30)).reason,
                         "stale: 126 min after it could first be traded (limit 30 min)")
        self.assertTrue(check(event, "EQ", None, datetime(2026, 11, 23, 9, 40, tzinfo=IST), timedelta(minutes=30)).ok)
        self.assertTrue(check(event, "EQ", None, late).ok)  # replay: no limit unless asked

    def test_abandoned_claim_is_released(self):
        event_id = self.results_event()
        self.store.claim_event(event_id)
        self.store._run("UPDATE events SET updated_at = ? WHERE id = ?", (to_iso(THU - timedelta(hours=1)), event_id))
        decider, _ = self.decider()
        self.assertEqual(decider.sweep(), 1)
        self.assertEqual(decider.stats["released"], 1)

    def test_a_failure_means_no_trade(self):
        from decision_service.decide.model import FakeModel

        def broken(system, user):
            raise RuntimeError("connection reset")

        event_id = self.results_event()
        decider, results = self.decider(model=FakeModel(broken))
        with self.assertLogs("decision_service.decide.live", "ERROR") as logged:
            state = decider.decide_one(event_id)
        self.assertIn(f"live decision failed for event {event_id}", logged.output[0])
        self.assertIn("RuntimeError: connection reset", state["error"])
        self.assertEqual(self.store.get_event(event_id)["status"], "failed")
        self.assertEqual(decider.stats["failed"], 1)
        self.assertEqual(results[0][1], state)


@unittest.skipUnless(HAS_DEPS and HAS_PYPDF, "needs langgraph, pydantic and pypdf")
class LiveCommandTests(unittest.TestCase):
    def test_poll_decide_end_to_end(self):
        from .test_documents import make_pdf

        pdf = make_pdf(["Axis Bank Limited: audited financial results for the quarter, with revenue from operations "
                        "of Rs 35,000 crore and net profit of Rs 7,100 crore, both higher than a year earlier."])
        calls = {"nse": 0}
        base_nse = fixture("nse_rss.xml")
        with FeedServer() as server, tempfile.TemporaryDirectory() as tmp:
            def nse_body():
                calls["nse"] += 1
                if calls["nse"] == 1:
                    return base_nse
                if not hasattr(nse_body, "frozen"):
                    published = (utcnow() - timedelta(seconds=2)).astimezone(IST).strftime("%d-%b-%Y %H:%M:%S")
                    item = ("<item><title>Axis Bank Limited</title>"
                            f"<link>{server.url('/AXISBANK_results.pdf')}</link>"
                            "<description>Axis Bank Limited has submitted results |SUBJECT: Financial Result Updates"
                            f"</description><pubDate>{published}</pubDate></item>").encode()
                    nse_body.frozen = base_nse.replace(b"<item>", item + b"<item>", 1)
                return nse_body.frozen

            server.routes["/nse.xml"] = cached_route(nse_body)
            server.routes["/bse.xml"] = cached_route(lambda: fixture("bse_rss.xml"))
            server.routes["/AXISBANK_results.pdf"] = lambda handler: (200, {"Content-Type": "application/pdf"}, pdf)
            universe = Path(tmp) / "universe.txt"
            universe.write_text(AXIS + "\n")
            db = str(Path(tmp) / "runs.sqlite")
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                code = main([
                    "poll", "--sources", "nse_rss,bse_rss",
                    "--url", f"nse_rss={server.url('/nse.xml')}", "--url", f"bse_rss={server.url('/bse.xml')}",
                    "--interval", "nse_rss=0.2,bse_rss=0.3", "--duration", "3", "--heartbeat", "1", "--db", db,
                    "--securities-dir", str(FIXTURES), "--decide", "--decide-model", "fake",
                    "--universe", str(universe), "--documents-dir", str(Path(tmp) / "docs"),
                    "--amfi-dir", str(Path(tmp) / "amfi"),
                ])
            self.assertEqual(code, 0)
            text = out.getvalue()
            self.assertIn("Deciding live with fake", text)
            self.assertRegex(text, r"event #\d+ +AXISBANK +results +(not relevant|skipped: too late)")
            self.assertIn("decisions ", text)  # in the heartbeat
            self.assertIn("LIVE DECISIONS (fake", text)
            store = Store(db)
            try:
                rows = store.decisions(mode="live")
                self.assertEqual(len(rows), 1)
                event = store.get_event(rows[0]["event_id"])
                self.assertEqual((event["nse_symbol"], event["status"]), ("AXISBANK", "decided"))
            finally:
                store.close()

    def test_worker_and_decisions_commands(self):
        from decision_service.events import EventTracker
        from decision_service.securities import SecurityMaster

        from .test_documents import make_pdf

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite"
            store = Store(db)
            master = SecurityMaster.load_dir(FIXTURES)
            tracker = EventTracker(store, master, run_id=store.start_run(["nse_rss"]))
            url = "https://nsearchives.nseindia.com/corporate/AXIS_WORKER.pdf"
            now = utcnow()
            filing = Filing(source="nse_rss", exchange="NSE", source_id="AXIS_WORKER.pdf", company="Axis Bank Limited",
                            published_at=now, subject="Financial Result Updates", attachment_url=url)
            store.record_sightings(tracker.run_id, [filing], now, backlog=False)
            outcome = tracker.process(filing, now)
            event_id = outcome.event_id
            store.set_sighting_events(tracker.run_id, [(filing.source, filing.source_id, event_id,
                                                        outcome.company_id, outcome.event_type)])
            store.close()
            from decision_service.documents import cache_path
            from decision_service.models import attachment_key

            cached = cache_path(Path(tmp) / "docs", "NSE", attachment_key(url))  # no network needed
            cached.parent.mkdir(parents=True)
            cached.write_bytes(make_pdf(["Axis Bank Limited results for the quarter: revenue and profit both rose "
                                         "against the same quarter last year and the previous quarter, in rupees crore."]))
            universe = Path(tmp) / "universe.txt"
            universe.write_text(AXIS + "\n")
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["worker", "--db", str(db), "--model", "fake", "--duration", "2", "--heartbeat", "0",
                             "--universe", str(universe), "--securities-dir", str(FIXTURES),
                             "--documents-dir", str(Path(tmp) / "docs"), "--amfi-dir", str(Path(tmp) / "amfi")])
            self.assertEqual(code, 0)
            self.assertRegex(out.getvalue(), rf"event #{event_id} +AXISBANK +results +(not relevant|skipped)")
            self.assertIn("LIVE DECISIONS (fake", out.getvalue())
            out = io.StringIO()
            with redirect_stdout(out):
                main(["decisions", "--db", str(db), "--model", "fake", "--mode", "live", "--skipped"])
            self.assertIn(f"event #{event_id} Axis Bank Limited", out.getvalue())


if __name__ == "__main__":
    unittest.main()
