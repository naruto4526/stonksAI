"""The store on PostgreSQL.

Runs when STONKS_TEST_DB, or else STONKS_DB (both also read from .env), is a postgresql:// URL
and psycopg is installed; skipped otherwise. Also skipped, with the reason, when that server
doesn't answer within 5 seconds (Docker Desktop or the container not running). Each test
creates its own schema and drops it afterwards, so the real tables are never touched.
"""

import importlib.util
import io
import json
import os
import secrets
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from urllib.parse import quote

from decision_service.cli import load_env_file, main
from decision_service.events import EventTracker, rebuild_events
from decision_service.report import build_report
from decision_service.sources import SOURCES
from decision_service.store import SIGNAL_CHANNEL, Store, copy_database, describe_target, is_postgres_url
from decision_service.timeutil import utcnow

from .helpers import fixture
from .test_events import master

for _env in (Path(__file__).resolve().parents[1] / ".env", Path(__file__).resolve().parents[2] / ".env"):
    load_env_file(_env)  # decision-service/.env, then the repository root's
URL = os.environ.get("STONKS_TEST_DB") or os.environ.get("STONKS_DB") or ""

try:
    import psycopg
except ImportError:
    psycopg = None


def in_schema(url: str, schema: str) -> str:
    return f"{url}{'&' if '?' in url else '?'}options={quote('-csearch_path=' + schema)}"


def record_fixture_run(store: Store) -> int:
    """A run with the NSE and BSE feed fixtures recorded and grouped into events, as the poller does."""
    run = store.start_run(["nse_rss", "bse_rss"])
    tracker = EventTracker(store, master(), run)
    filings = SOURCES["nse_rss"]().parse(fixture("nse_rss.xml")).filings + SOURCES["bse_rss"]().parse(fixture("bse_rss.xml")).filings
    now = utcnow()
    store.record_sightings(run, filings, now, backlog=False)
    links = []
    for f in sorted(filings, key=lambda f: f.published_at or now):
        o = tracker.process(f, now)
        links.append((f.source, f.source_id, o.event_id, o.company_id, o.event_type))
    store.set_sighting_events(run, links)
    return run


@unittest.skipUnless(is_postgres_url(URL) and psycopg is not None,
                     "set STONKS_TEST_DB to a postgresql:// URL and install psycopg to test PostgreSQL")
class PostgresStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Check once that the server answers, instead of every test waiting out a timeout
        try:
            probe = psycopg.connect(URL, autocommit=True, connect_timeout=5)
            probe.execute("SELECT 1")
            probe.close()
        except Exception as exc:
            raise unittest.SkipTest(
                f"PostgreSQL at {describe_target(URL)} isn't answering ({type(exc).__name__}). "
                "Start Docker Desktop and run: docker compose up -d") from None

    def setUp(self):
        self.schema = "test_" + secrets.token_hex(4)
        self.admin = psycopg.connect(URL, autocommit=True, connect_timeout=10)
        self.admin.execute(f"CREATE SCHEMA {self.schema}")
        self.url = in_schema(URL, self.schema)
        self.store = Store(self.url)

    def tearDown(self):
        self.store.close()
        self.admin.execute(f"DROP SCHEMA {self.schema} CASCADE")
        self.admin.close()

    def test_schema_is_created_once_and_reopens(self):
        self.assertEqual(self.store.dialect, "postgres")
        self.assertIn("type_exchange", self.store.column_names("events"))
        self.assertIn("event_id", self.store.column_names("sightings"))
        Store(self.url).close()  # a second open finds everything in place

    def test_runs_and_duplicate_sightings(self):
        self.assertEqual(self.store.start_run(["nse_rss"]), 1)
        self.assertEqual(self.store.start_run(["nse_rss"]), 2)
        filings = SOURCES["nse_rss"]().parse(fixture("nse_rss.xml")).filings
        first = self.store.record_sightings(2, filings, utcnow(), backlog=True)
        self.assertEqual(first, len({f.source_id for f in filings}))
        self.assertEqual(self.store.record_sightings(2, filings, utcnow(), backlog=True), 0)  # ON CONFLICT DO NOTHING
        rows = self.store.sightings(2)
        self.assertEqual(len(rows), first)
        self.assertEqual(rows[0]["backlog"], 1)
        self.assertEqual(self.store.latest_run_id(), 2)

    def test_events_rebuild_and_report(self):
        run = record_fixture_run(self.store)
        events = self.store.events()
        self.assertTrue(events)
        linked = [s for s in self.store.sightings(run) if s["event_id"] is not None]
        self.assertEqual(len(linked), len(self.store.sightings(run)))
        some = linked[0]
        self.assertEqual(self.store.linked_event(some["exchange"], some["source_id"])["id"], some["event_id"])
        self.assertEqual(rebuild_events(self.store, master()), len(linked))
        self.assertEqual(len(self.store.events()), len(events))
        self.assertIn("events", build_report(self.store, run))

    def test_copy_from_sqlite_keeps_ids_and_numbering(self):
        with tempfile.TemporaryDirectory() as tmp:
            sqlite = Store(Path(tmp) / "old.sqlite")
            sqlite.start_run(["nse_rss"])
            record_fixture_run(sqlite)
            counts = copy_database(sqlite, self.store)
            for table, n in counts.items():
                self.assertEqual(n, sqlite.count(table), table)
            self.assertEqual(self.store.start_run(["nse_rss"]), 3)  # numbering carries on after the copied ids
            with self.assertRaises(ValueError):
                copy_database(sqlite, self.store)  # not into a filled database...
            self.assertEqual(copy_database(sqlite, self.store, replace=True)["runs"], 2)  # ...unless asked
            sqlite.close()

    def test_cli_on_postgres(self):
        run = record_fixture_run(self.store)
        out = io.StringIO()
        with redirect_stdout(out):
            main(["events", "--db", self.url, "--rebuild", "--include-routine"])
            main(["report", "--db", self.url, "--run", str(run)])
        text = out.getvalue()
        self.assertIn("Rebuilt events for all runs", text)
        self.assertIn("PER SOURCE", text)

    def test_documents_and_decisions(self):
        record_fixture_run(self.store)
        event = self.store.events()[0]
        doc_id = self.store.save_document(event_id=event["id"], exchange="NSE", kind="pdf", text="Revenue \u20b9 4,663.27",
                                          chars=20, scanned=0, fetched_at="2026-11-19T04:30:00+00:00", fetch_ms=12.5)
        self.assertEqual(self.store.document_for_event(event["id"])["text"], "Revenue \u20b9 4,663.27")
        fields = dict(event_id=event["id"], mode="replay", model="fake", prompt_version="v1", direction="up",
                      confidence=80, relevant=1, key_facts=json.dumps(["Revenue up 12%"]), cost_usd=0.0015,
                      document_id=doc_id, action="buy", started_at="2026-11-19T04:31:00+00:00")
        decision_id = self.store.save_decision(**fields)
        row = self.store.find_decision(event["id"], "replay", "fake", "v1")
        self.assertEqual((row["id"], row["confidence"], row["cost_usd"], row["action"]), (decision_id, 80, 0.0015, "buy"))
        with self.assertRaises(Exception):
            self.store.save_decision(**fields)  # one decision per event, mode, model and prompt
        self.store.delete_decision(decision_id)
        self.assertIsNone(self.store.find_decision(event["id"], "replay", "fake", "v1"))
        with self.assertRaises(ValueError):
            self.store.save_decision(**fields, price_target=900)

    def run_fixture_tests(self, cls, minimum: int):
        """Each test of a FlowFixture class, on its own fresh PostgreSQL schema."""
        names = [n for n in dir(cls) if n.startswith("test_") and "command" not in n and "sqlite" not in n]
        self.assertGreaterEqual(len(names), minimum)
        for name in names:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                schema = "test_" + secrets.token_hex(4)
                self.admin.execute(f"CREATE SCHEMA {schema}")
                target = in_schema(URL, schema)
                store = Store(target)
                try:
                    case = cls(name)
                    case.use_store(store, Path(tmp), target)
                    getattr(case, name)()
                finally:
                    store.close()
                    self.admin.execute(f"DROP SCHEMA {schema} CASCADE")

    def test_signals_on_postgres(self):
        """The signals tests from test_signals."""
        from .test_signals import SignalStoreTests

        self.run_fixture_tests(SignalStoreTests, 5)

    def test_reference_tables_on_postgres(self):
        """The universe and holidays tests from test_reference."""
        from .test_reference import ReferenceStoreTests

        self.run_fixture_tests(ReferenceStoreTests, 3)

    def test_signal_notify_arrives_after_the_commit(self):
        """The trading service is woken by NOTIFY stonks_signals, carrying the decision id."""
        from .test_signals import decision_fields

        listener = psycopg.connect(self.url, autocommit=True, connect_timeout=10)
        try:
            if not hasattr(listener, "notifies"):
                self.skipTest("this psycopg can't LISTEN")
            listener.execute(f"LISTEN {SIGNAL_CHANNEL}")
            event_id = self.store.create_event(company_id="INE-AXIS", nse_symbol="AXISBANK", event_type="results",
                                               session_date="2026-12-10", news_time="2026-12-10T03:58:00+00:00")
            self.store.save_decision(**decision_fields(event_id, mode="replay"))  # no signal, no NOTIFY
            decision_id = self.store.save_decision(**decision_fields(event_id))
            received = list(listener.notifies(timeout=5, stop_after=1))
            self.assertEqual([(n.channel, n.payload) for n in received], [(SIGNAL_CHANNEL, str(decision_id))])
        finally:
            listener.close()

    @unittest.skipUnless(all(importlib.util.find_spec(m) for m in ("langgraph", "pydantic", "pypdf")),
                         "needs langgraph, pydantic and pypdf")
    def test_decision_flow_on_postgres(self):
        """The decision-flow tests from test_decide."""
        from .test_decide import FlowTests

        self.run_fixture_tests(FlowTests, 4)

    @unittest.skipUnless(all(importlib.util.find_spec(m) for m in ("langgraph", "pydantic", "pypdf")),
                         "needs langgraph, pydantic and pypdf")
    def test_live_decider_on_postgres(self):
        """The live-decider tests from test_live: claims, the race between two connections, retries, budget."""
        from .test_live import LiveDeciderTests

        self.run_fixture_tests(LiveDeciderTests, 8)


if __name__ == "__main__":
    unittest.main()
