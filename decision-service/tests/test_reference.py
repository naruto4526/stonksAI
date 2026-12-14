"""The universe and holidays tables: reference data `init` writes for the trading service."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from decision_service import holidays as holidays_mod
from decision_service.cli import main, write_reference_data
from decision_service.store import Store

from .helpers import FIXTURES

UNIVERSE = """# Nifty 500 (a few)
INE238A01034 INE118H01025
INE2RWX01016
INE999Z01099
"""  # Axis Bank (EQ), BSE (EQ), Vedant Poly Fabs (ST, an SME), and an ISIN no list knows


class ReferenceStoreTests(unittest.TestCase):
    """Run on SQLite here, and on PostgreSQL by test_postgres through use_store."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.use_store(Store(Path(self.tmp.name) / "db.sqlite"), Path(self.tmp.name))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()
        holidays_mod.clear_extra()

    def use_store(self, store, directory: Path, target=None):
        self.store = store
        self.directory = Path(directory)
        self.universe_file = self.directory / "universe.txt"
        self.universe_file.write_text(UNIVERSE, encoding="utf-8")
        self.holidays_file = self.directory / "holidays.txt"
        self.holidays_file.write_text("2027-01-26  Republic Day\n# 2027-03-22 not yet confirmed\n", encoding="utf-8")

    def test_both_tables_are_replaced_and_none_leaves_one_alone(self):
        self.store.replace_reference(
            [{"isin": "INE238A01034", "nse_symbol": "AXISBANK", "series": "EQ", "company": "Axis Bank Limited"}],
            [{"day": "2026-12-25", "name": "Christmas"}])
        self.store.replace_reference(
            [{"isin": "INE118H01025", "nse_symbol": "BSE", "series": "EQ", "company": "BSE Limited"},
             {"isin": "INE596F01018", "nse_symbol": "PTCIL", "series": None, "company": None}],
            None)
        self.assertEqual([r["nse_symbol"] for r in self.store.universe()], ["BSE", "PTCIL"])
        self.assertEqual([(r["day"], r["name"]) for r in self.store.holidays()], [("2026-12-25", "Christmas")])
        self.assertTrue(self.store.universe()[0]["updated_at"])
        self.assertEqual((self.store.count("universe"), self.store.count("holidays")), (2, 1))
        self.store.replace_reference(None, [])
        self.assertEqual((self.store.count("universe"), self.store.count("holidays")), (2, 0))

    def test_written_from_the_deciders_files(self):
        lines = write_reference_data(self.store, self.universe_file, FIXTURES, self.holidays_file)
        rows = {r["isin"]: r for r in self.store.universe()}
        self.assertEqual(set(rows), {"INE238A01034", "INE118H01025", "INE2RWX01016"})
        self.assertEqual((rows["INE238A01034"]["nse_symbol"], rows["INE238A01034"]["series"]), ("AXISBANK", "EQ"))
        self.assertEqual((rows["INE2RWX01016"]["nse_symbol"], rows["INE2RWX01016"]["series"]), ("VPFL", "ST"))
        self.assertEqual(rows["INE118H01025"]["company"], "BSE Limited")
        days = {r["day"]: r["name"] for r in self.store.holidays()}
        self.assertEqual(days["2026-12-25"], "Christmas")      # built in
        self.assertEqual(days["2027-01-26"], "Republic Day")   # from the file
        self.assertNotIn("2027-03-22", days)                   # commented out
        self.assertIn("Universe: 3 stocks", lines[0])
        self.assertIn("1 without an NSE symbol, left out: INE999Z01099", lines[0])
        self.assertTrue(any(line.startswith("Holidays: ") and "2026, 2027" in line for line in lines))

    def test_a_missing_universe_file_leaves_the_table_as_it_was(self):
        write_reference_data(self.store, self.universe_file, FIXTURES, self.holidays_file)
        lines = write_reference_data(self.store, self.directory / "missing.txt", FIXTURES, self.holidays_file)
        self.assertEqual(self.store.count("universe"), 3)
        self.assertIn("left as it was", lines[0])
        lines = write_reference_data(self.store, self.universe_file, self.directory / "no-lists", self.holidays_file)
        self.assertEqual(self.store.count("universe"), 3)
        self.assertIn("no security lists", lines[0])


class InitCommandTests(unittest.TestCase):
    def test_init_writes_the_reference_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            universe = Path(tmp) / "universe.txt"
            universe.write_text(UNIVERSE, encoding="utf-8")
            db = str(Path(tmp) / "db.sqlite")
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["init", "--db", db, "--wait", "0s", "--universe", str(universe), "--securities-dir",
                             str(FIXTURES), "--holidays", str(Path(tmp) / "none.txt")])
            holidays_mod.clear_extra()
            self.assertEqual(code, 0)
            self.assertIn("Database ready", out.getvalue())
            self.assertIn("Universe: 3 stocks", out.getvalue())
            store = Store(db)
            try:
                self.assertEqual(store.count("universe"), 3)
                self.assertGreater(store.count("holidays"), 10)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
