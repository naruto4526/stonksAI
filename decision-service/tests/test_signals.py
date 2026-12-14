"""The signals table, which the trading service reads (see trading-service/README.md), and the .env lookup."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from decision_service import store as store_module
from decision_service.cli import load_env_file
from decision_service.store import Store, copy_database

NEWS = "2026-12-10T03:58:00+00:00"  # 09:28 in India
FINISHED = "2026-12-10T03:59:05+00:00"


def decision_fields(event_id: int, **overrides) -> dict:
    fields = dict(event_id=event_id, mode="live", model="fake", prompt_version="v1", as_of="2026-12-10T03:59:00+00:00",
                  entry="today", series="EQ", tradable_intraday=1, direction="up", confidence=80, move_size="medium",
                  horizon="intraday", action="buy", action_reason="up at 80% confidence, entry today",
                  started_at="2026-12-10T03:59:00+00:00", finished_at=FINISHED)
    fields.update(overrides)
    return fields


class SignalStoreTests(unittest.TestCase):
    """Run on SQLite here, and on PostgreSQL by test_postgres through use_store."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.use_store(Store(Path(self.tmp.name) / "db.sqlite"), Path(self.tmp.name))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def use_store(self, store, directory: Path, target=None):
        self.store = store
        self.run_id = store.start_run(["nse_rss"])
        self.event_id = self.add_event("AXISBANK")

    def add_event(self, symbol: str, session_date: str = "2026-12-10") -> int:
        return self.store.create_event(company_id=f"INE-{symbol}", isin=f"INE-{symbol}", nse_symbol=symbol,
                                       company=symbol.title(), event_type="results", session_date=session_date,
                                       in_market_hours=1, news_time=NEWS, first_run_id=self.run_id)

    def test_live_buys_and_sells_get_a_signal(self):
        buy_id = self.store.save_decision(**decision_fields(self.event_id))
        later = self.add_event("TCS", session_date="2026-12-11")
        sell_id = self.store.save_decision(**decision_fields(later, action="sell", direction="down", entry="next_open"))
        signals = self.store.signals()
        self.assertEqual([s["decision_id"] for s in signals], [buy_id, sell_id])
        buy = signals[0]
        self.assertEqual(
            {k: buy[k] for k in ("event_id", "isin", "nse_symbol", "action", "entry", "session_date", "confidence",
                                 "move_size", "horizon", "news_time", "decided_at")},
            {"event_id": self.event_id, "isin": "INE-AXISBANK", "nse_symbol": "AXISBANK", "action": "buy",
             "entry": "today", "session_date": "2026-12-10", "confidence": 80, "move_size": "medium",
             "horizon": "intraday", "news_time": NEWS, "decided_at": FINISHED})
        self.assertTrue(buy["created_at"])
        self.assertEqual((signals[1]["action"], signals[1]["entry"], signals[1]["session_date"]),
                         ("sell", "next_open", "2026-12-11"))
        self.assertEqual([s["decision_id"] for s in self.store.signals(since=buy["created_at"])], [buy_id, sell_id])
        self.assertEqual(self.store.signals(since="2999-01-01T00:00:00+00:00"), [])
        self.assertEqual(self.store.count("signals"), 2)

    def test_no_signal_without_a_trade_or_outside_live_mode(self):
        self.store.save_decision(**decision_fields(self.event_id, action="none", direction="neutral"))
        self.store.save_decision(**decision_fields(self.event_id, mode="replay"))
        self.store.save_decision(**decision_fields(self.event_id, model="other", action=None))
        self.store.save_decision(**decision_fields(999_999, model="third"))  # no such event: nothing to send
        self.assertEqual(len(self.store.decisions()), 4)
        self.assertEqual(self.store.signals(), [])

    def test_unfinished_decision_uses_the_save_time(self):
        self.store.save_decision(**decision_fields(self.event_id, finished_at=None))
        signal = self.store.signals()[0]
        self.assertEqual(signal["decided_at"], signal["created_at"])

    def test_deleting_decisions_deletes_their_signals(self):
        first = self.store.save_decision(**decision_fields(self.event_id))
        second = self.store.save_decision(**decision_fields(self.event_id, model="other"))
        self.store.delete_decision(first)
        self.assertEqual([s["decision_id"] for s in self.store.signals()], [second])
        self.assertEqual(self.store.delete_decisions_for_runs(self.run_id), 1)
        self.assertEqual(self.store.signals(), [])

    def test_copies_include_signals(self):
        decision_id = self.store.save_decision(**decision_fields(self.event_id))
        target = Store(":memory:")
        try:
            counts = copy_database(self.store, target)
            self.assertEqual((counts["decisions"], counts["signals"]), (1, 1))
            self.assertEqual(target.signals()[0]["decision_id"], decision_id)
        finally:
            target.close()

    def test_sqlite_saves_signal_and_decision_together(self):
        """On SQLite only (test_postgres leaves out tests named sqlite): the PostgreSQL stand-in used in
        some test setups has no real transactions."""
        with mock.patch.object(store_module, "SIGNAL_INSERT", "INSERT INTO no_such_table SELECT ?, ?, ?"):
            with self.assertRaises(Exception):
                self.store.save_decision(**decision_fields(self.event_id))
        self.assertEqual(self.store.decisions(), [])  # the decision was rolled back with the failed signal
        self.store.save_decision(**decision_fields(self.event_id))
        self.assertEqual(len(self.store.signals()), 1)


class EnvFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.child = self.root / "decision-service"
        self.child.mkdir()
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def test_finds_the_repository_root_env_from_the_service_folder(self):
        (self.root / ".env").write_text("STONKS_TEST_ROOT=root\n", encoding="utf-8")
        os.chdir(self.child)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("STONKS_TEST_ROOT", None)
            load_env_file()
            self.assertEqual(os.environ.get("STONKS_TEST_ROOT"), "root")

    def test_a_local_env_wins_and_settings_already_set_are_kept(self):
        (self.root / ".env").write_text("STONKS_TEST_A=root\nSTONKS_TEST_B=root\n", encoding="utf-8")
        (self.child / ".env").write_text("STONKS_TEST_A=local\n# a comment\nSTONKS_TEST_C='quoted'\n", encoding="utf-8")
        os.chdir(self.child)
        with mock.patch.dict(os.environ, {"STONKS_TEST_C": "already set"}, clear=False):
            for key in ("STONKS_TEST_A", "STONKS_TEST_B"):
                os.environ.pop(key, None)
            load_env_file()
            self.assertEqual(os.environ.get("STONKS_TEST_A"), "local")
            self.assertIsNone(os.environ.get("STONKS_TEST_B"))  # the root file isn't read as well
            self.assertEqual(os.environ.get("STONKS_TEST_C"), "already set")

    def test_no_env_anywhere_is_fine(self):
        os.chdir(self.child)
        load_env_file()
        load_env_file(self.root / "missing.env")


if __name__ == "__main__":
    unittest.main()
