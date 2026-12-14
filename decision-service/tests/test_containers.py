"""What running in containers relies on: safe writes to the shared data folder, a lost database
connection, SIGTERM, the health file, the init command, one poller, and the compose file itself."""

import importlib.util
import io
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from decision_service import cli, fileutil
from decision_service.cli import _supervise, main, make_parser
from decision_service.poller import Poller
from decision_service.store import Store

from .helpers import FIXTURES, FeedServer, cached_route, fixture

ROOT = Path(__file__).resolve().parent.parent
HAS_YAML = importlib.util.find_spec("yaml") is not None
HAS_DECIDE = all(importlib.util.find_spec(m) is not None for m in ("langgraph", "pydantic", "pypdf"))
NO_SIGTERM = "SIGTERM is how Docker stops a container on Linux; Windows has no such signal"


class AtomicWriteTests(unittest.TestCase):
    def test_writes_and_replaces_without_leftovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "list.csv"
            fileutil.atomic_write(path, "a,b\n1,2\n")
            fileutil.atomic_write(path, b"a,b\n3,4\n")
            self.assertEqual(path.read_text(), "a,b\n3,4\n")
            self.assertEqual(os.listdir(path.parent), ["list.csv"])

    def test_retries_when_windows_holds_the_file(self):
        real_replace, calls = os.replace, []

        def flaky(src, dst):
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError("in use by another process")
            return real_replace(src, dst)

        with tempfile.TemporaryDirectory() as tmp, mock.patch("os.replace", flaky), mock.patch("time.sleep"):
            path = fileutil.atomic_write(Path(tmp) / "doc.pdf", b"%PDF-1.7")
            self.assertEqual(path.read_bytes(), b"%PDF-1.7")
            self.assertEqual(len(calls), 3)

    def test_gives_up_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch("os.replace", side_effect=PermissionError("in use")), \
                mock.patch("time.sleep"):
            with self.assertRaises(PermissionError):
                fileutil.atomic_write(Path(tmp) / "doc.pdf", b"x")
            self.assertEqual(os.listdir(tmp), [])  # no stray temporary file

    def test_readers_never_see_half_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "doc.pdf"
            payloads = [bytes([65 + n]) * 200_000 for n in range(4)]
            fileutil.atomic_write(path, payloads[0])
            seen, stop = set(), threading.Event()

            def read():
                while not stop.is_set():
                    seen.add(path.read_bytes())

            reader = threading.Thread(target=read)
            reader.start()
            writers = [threading.Thread(target=lambda p=p: [fileutil.atomic_write(path, p) for _ in range(10)])
                       for p in payloads]
            for w in writers:
                w.start()
            for w in writers:
                w.join()
            stop.set()
            reader.join()
            self.assertTrue(seen <= set(payloads))  # every read was one whole payload
            self.assertEqual(os.listdir(tmp), ["doc.pdf"])


class BrokenConnection:
    """What psycopg's connection looks like after PostgreSQL restarts under it."""

    broken = True
    closed = True

    def execute(self, *args, **kwargs):
        raise OSError("server closed the connection unexpectedly")


class LostDatabaseTests(unittest.TestCase):
    def test_a_broken_connection_marks_the_store_lost(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "db.sqlite")
            self.assertTrue(store.hold_lock("poller"))  # SQLite: no lock to take
            store.dialect, real = "postgres", store._conn
            store._conn = BrokenConnection()
            with self.assertLogs("decision_service.store", "ERROR"), self.assertRaises(OSError):
                store.latest_run_id()
            self.assertTrue(store.lost)
            store._conn, store.dialect = real, "sqlite"
            store.close()

    def test_sqlite_errors_are_never_a_lost_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "db.sqlite")
            with self.assertRaises(Exception):
                store._query("SELECT nothing FROM nowhere")
            self.assertFalse(store.lost)
            store.close()


class SuperviseTests(unittest.TestCase):
    class FakeStore:
        lost = False

    def test_outcomes(self):
        store = self.FakeStore()
        self.assertEqual(_supervise([store], 0.3, 0, str), "done")
        threading.Timer(0.3, lambda: setattr(store, "lost", True)).start()
        self.assertEqual(_supervise([store], 5, 0, str), "lost")

        def interrupt():
            raise KeyboardInterrupt

        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(_supervise([self.FakeStore()], 5, 0.2, interrupt), "stopped")
        self.assertIn("Stopping...", out.getvalue())

    def test_health_file_is_touched_only_while_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            health = Path(tmp) / "healthy"
            _supervise([self.FakeStore()], 0.3, 0, str, health, healthy=lambda: False)
            self.assertFalse(health.exists())
            _supervise([self.FakeStore()], 0.3, 0, str, health, healthy=lambda: True)
            self.assertTrue(health.exists())

    def test_poller_health(self):
        poller = Poller(store=None, sources=[], run_id=1)
        self.assertFalse(poller.healthy())
        poller.stats["nse_rss"] = cli.Poller.__init__.__globals__["SourceStats"](last_ok=time.monotonic())
        self.assertTrue(poller.healthy())
        poller.stats["nse_rss"].last_ok = time.monotonic() - 600
        self.assertFalse(poller.healthy())


class CommandTests(unittest.TestCase):
    def test_health_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "healthy"
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["health", str(path)]), 1)
                path.touch()
                self.assertEqual(main(["health", str(path), "--max-age", "60"]), 0)
                os.utime(path, (time.time() - 300, time.time() - 300))
                self.assertEqual(main(["health", str(path), "--max-age", "60"]), 1)
            self.assertIn("doesn't exist", out.getvalue())
            self.assertIn("last sign of life 300 s ago (limit 60 s)", out.getvalue())

    def test_init_creates_the_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["init", "--db", str(Path(tmp) / "db.sqlite")]), 0)
            self.assertIn("Database ready at", out.getvalue())
            self.assertIn("events 0, documents 0, decisions 0", out.getvalue())

    def test_init_waits_for_the_database(self):
        real_store, attempts = cli.Store, []

        def store_that_comes_up(target):
            attempts.append(target)
            if len(attempts) < 3:
                raise ConnectionRefusedError("connection refused")
            return real_store(target)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli, "Store", store_that_comes_up), \
                mock.patch.object(cli.time, "sleep"):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["init", "--db", str(Path(tmp) / "db.sqlite"), "--wait", "60s"]), 0)
        self.assertEqual(out.getvalue().count("Waiting for the database"), 2)
        with mock.patch.object(cli, "Store", side_effect=ConnectionRefusedError("refused")), \
                mock.patch.object(cli.time, "sleep"), redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                main(["init", "--db", "postgresql://x@127.0.0.1:1/x", "--wait", "0"])
        self.assertIn("Can't reach the database", str(raised.exception))

    def test_only_one_poller(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli.Store, "hold_lock", return_value=False):
            with self.assertRaises(SystemExit) as raised, redirect_stdout(io.StringIO()):
                main(["poll", "--db", str(Path(tmp) / "db.sqlite"), "--duration", "1", "--no-events"])
        self.assertIn("Another poller is already running", str(raised.exception))

    @unittest.skipUnless(HAS_DECIDE, "needs langgraph, pydantic and pypdf")
    def test_worker_exits_when_the_database_is_lost(self):
        real_build = cli._build_live

        def build_and_lose(args):
            decider = real_build(args)
            threading.Timer(0.5, lambda: setattr(decider.deps.store, "lost", True)).start()
            return decider

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli, "_build_live", build_and_lose):
            db = Path(tmp) / "db.sqlite"
            Store(db).close()
            universe = Path(tmp) / "universe.txt"
            universe.write_text("INE238A01034\n")
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["worker", "--db", str(db), "--model", "fake", "--duration", "10", "--heartbeat", "0",
                             "--universe", str(universe), "--securities-dir", str(FIXTURES),
                             "--amfi-dir", str(Path(tmp) / "amfi")])
        self.assertEqual(code, cli.EXIT_DB_LOST)
        self.assertIn("Lost the database connection", out.getvalue())


def _child_env() -> dict:
    """The test process's import path for a child process (so it finds the same packages)."""
    return {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p), "STONKS_DB": ""}


@unittest.skipIf(sys.platform == "win32", NO_SIGTERM)
class SigtermTests(unittest.TestCase):
    """Real processes, stopped the way Docker stops a container."""

    def wait_for(self, condition, timeout=15.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.1)
        return False

    def test_poll_stops_cleanly_and_reports_health(self):
        with FeedServer() as server, tempfile.TemporaryDirectory() as tmp:
            server.routes["/nse.xml"] = cached_route(lambda: fixture("nse_rss.xml"))
            server.routes["/bse.xml"] = cached_route(lambda: fixture("bse_rss.xml"))
            health = Path(tmp) / "healthy"
            child = subprocess.Popen(
                [sys.executable, "-m", "decision_service", "poll", "--sources", "nse_rss,bse_rss",
                 "--url", f"nse_rss={server.url('/nse.xml')}", "--url", f"bse_rss={server.url('/bse.xml')}",
                 "--interval", "nse_rss=0.2,bse_rss=0.3", "--heartbeat", "0", "--no-report",
                 "--db", str(Path(tmp) / "db.sqlite"), "--securities-dir", str(FIXTURES), "--health-file", str(health)],
                cwd=ROOT, env=_child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                self.assertTrue(self.wait_for(health.exists), "the health file never appeared")
                child.send_signal(signal.SIGTERM)
                output, _ = child.communicate(timeout=40)
            finally:
                if child.poll() is None:
                    child.kill()
            self.assertEqual(child.returncode, 0, output)
            self.assertIn("Stopping...", output)
            self.assertNotIn("Traceback", output)

    @unittest.skipUnless(HAS_DECIDE, "needs langgraph, pydantic and pypdf")
    def test_worker_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite"
            Store(db).close()
            universe = Path(tmp) / "universe.txt"
            universe.write_text("INE238A01034\n")
            health = Path(tmp) / "healthy"
            child = subprocess.Popen(
                [sys.executable, "-m", "decision_service", "worker", "--db", str(db), "--model", "fake",
                 "--heartbeat", "0", "--universe", str(universe), "--securities-dir", str(FIXTURES),
                 "--amfi-dir", str(Path(tmp) / "amfi"), "--health-file", str(health)],
                cwd=ROOT, env=_child_env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                self.assertTrue(self.wait_for(health.exists), "the health file never appeared")
                child.send_signal(signal.SIGTERM)
                output, _ = child.communicate(timeout=40)
            finally:
                if child.poll() is None:
                    child.kill()
            self.assertEqual(child.returncode, 0, output)
            self.assertIn("Stopping...", output)
            self.assertIn("LIVE DECISIONS (fake)", output)
            self.assertNotIn("Traceback", output)


COMPOSE_FILE = ROOT.parent / "docker-compose.yml"  # at the repository root, for every service


@unittest.skipUnless(HAS_YAML, "needs PyYAML to read docker-compose.yml")
@unittest.skipUnless(COMPOSE_FILE.is_file(), "the repository root's docker-compose.yml isn't beside this folder")
class ComposeFileTests(unittest.TestCase):
    def setUp(self):
        import yaml

        self.compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
        self.services = self.compose["services"]

    def test_every_service_command_is_one_the_cli_accepts(self):
        parser = make_parser()
        services = self.services
        self.assertEqual(set(services), {"postgres", "init", "poller", "decider", "trader"})
        for name in ("init", "poller", "decider"):
            with self.subTest(name):
                service = services[name]
                self.assertEqual(service["build"], "./decision-service")
                parser.parse_args(service["command"])  # exits on an unknown option
                self.assertIn("STONKS_DB", service["environment"])
                self.assertIn("@postgres:5432/", service["environment"]["STONKS_DB"])
                self.assertIn("./decision-service/data:/app/data", service["volumes"])
                check = service.get("healthcheck", {}).get("test")
                if check:
                    parser.parse_args(check[4:])  # ["CMD", "python", "-m", "decision_service", "health", ...]
        self.assertIn("ANTHROPIC_API_KEY", services["decider"]["environment"])
        self.assertNotIn("ANTHROPIC_API_KEY", services["poller"]["environment"])  # only the decider needs it
        self.assertEqual(services["poller"]["depends_on"]["init"]["condition"], "service_completed_successfully")

    def test_the_database_keeps_its_volume_after_the_move_to_the_root(self):
        self.assertEqual(self.compose["name"], "stonksai")
        self.assertEqual(self.compose["volumes"]["stonks-pgdata"]["name"], "decision-service_stonks-pgdata")
        self.assertIs(self.compose["volumes"]["stonks-pgdata"]["external"], True)  # down -v can't delete it
        self.assertIn("stonks-pgdata:/var/lib/postgresql/data", self.services["postgres"]["volumes"])

    def test_the_trader_waits_for_init_and_gets_only_the_database(self):
        trader = self.services["trader"]
        self.assertEqual(trader["build"], "./trading-service")
        self.assertEqual(trader["depends_on"]["init"]["condition"], "service_completed_successfully")
        env = trader["environment"]
        self.assertEqual(env["SPRING_DATASOURCE_URL"], "jdbc:postgresql://postgres:5432/stonks")
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual((env["KITE_API_KEY"], env["KITE_API_SECRET"]), ("${KITE_API_KEY:-}", "${KITE_API_SECRET:-}"))
        for name in ("init", "poller", "decider"):  # the Kite keys go to the trader only
            self.assertFalse(any(key.startswith("KITE_") for key in self.services[name].get("environment", {})))
        self.assertTrue(all(p.startswith("127.0.0.1:") for p in trader["ports"]))
        self.assertIn("/actuator/health", " ".join(trader["healthcheck"]["test"]))

    def test_the_image_leaves_secrets_and_data_out(self):
        ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").split()
        for entry in (".env", "data/"):
            self.assertIn(entry, ignored)
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("FROM python:3.13-slim", dockerfile)
        self.assertIn("PYTHONUNBUFFERED=1", dockerfile)
        self.assertIn('ENTRYPOINT ["python", "-m", "decision_service"]', dockerfile)


if __name__ == "__main__":
    unittest.main()
