"""Company size from AMFI's average market cap list."""

import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

from decision_service import companysize as cs
from decision_service.cli import main
from decision_service.http import FetchResult

HAS_PYPDF = importlib.util.find_spec("pypdf") is not None

# Lines as pypdf reads them from the 30 Jun 2026 list, including the PDF's glued columns
LINES = {
    "plain": "1 Reliance Industries Ltd INE002A01018 RELIANCE 18,73,294.72   RELIANCE 18,73,278.83  - 18,73,286.78  Large Cap",
    "name_glued": "70 Cholamandalam Investment and Finance Company LtdINE121A01024 CHOLAFIN 1,36,937.14    CHOLAFIN 1,36,586.97    - 1,36,762.06    Large Cap",
    "symbol_glued": "573 Cello World Limited INE0LMW01024CELLO 9,558.08          CELLO 9,556.76          - 9,557.42          Small Cap",
    "symbol_with_amp": "14 Mahindra & Mahindra Ltd. INE101A01026 M&M 4,06,921.44     M&M 4,06,923.77    - 4,06,922.61    Large Cap",
    "bse_only": "5425 ANTARIKSH INDUSTRIES LIMITED INE825M01017 ANTARIKSH 0.04                 - - 0.04                 Small Cap",
    "msei_only": "5423 Sree Maruthi Marine Industries Limited INE150W01019 - - - - SMMIL 0.06               0.06                 Small Cap",
}


class ParseTests(unittest.TestCase):
    def test_isin_check_digit(self):
        for good in ("INE002A01018", "INE121A01024", "INE0LMW01024", "INE419M01035"):
            self.assertTrue(cs.isin_ok(good), good)
        for bad in ("INE002A01019", "INTERNATIONA", "INE002A0101"):
            self.assertFalse(cs.isin_ok(bad), bad)

    def test_lines(self):
        expect = {
            "plain": (1, "INE002A01018", "RELIANCE", "Reliance Industries Ltd", 1873286.78, "Large"),
            "name_glued": (70, "INE121A01024", "CHOLAFIN", "Cholamandalam Investment and Finance Company Ltd", 136762.06, "Large"),
            "symbol_glued": (573, "INE0LMW01024", "CELLO", "Cello World Limited", 9557.42, "Small"),
            "symbol_with_amp": (14, "INE101A01026", "M&M", "Mahindra & Mahindra Ltd.", 406922.61, "Large"),
            "bse_only": (5425, "INE825M01017", "", "ANTARIKSH INDUSTRIES LIMITED", 0.04, "Small"),
            "msei_only": (5423, "INE150W01019", "", "Sree Maruthi Marine Industries Limited", 0.06, "Small"),
        }
        for name, line in LINES.items():
            with self.subTest(name):
                row = cs.parse_line(line)
                self.assertEqual(tuple(row[k] for k in cs.COLUMNS), expect[name])
        self.assertIsNone(cs.parse_line("Sr. No. Company name ISIN BSE Symbol"))
        self.assertEqual(cs.missing_ranks(cs.parse_text("\n".join(LINES.values())))[:3], [2, 3, 4])

    def test_names_dates_and_numbers(self):
        self.assertEqual(cs.as_of_from_name("amfi_avg_mcap_30jun2026.pdf"), date(2026, 6, 30))
        self.assertEqual(cs.as_of_from_name("AverageMarketCapitalization31Dec2026.pdf"), date(2026, 12, 31))
        self.assertIsNone(cs.as_of_from_name("amfi.pdf"))
        self.assertEqual([cs.indian(n) for n in (5, 1234, 123456, 1873286.78)], ["5", "1,234", "1,23,456", "18,73,287"])

    def test_sizes_by_isin_then_symbol(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "market_cap_2026-06-30.csv"
            path.write_text("rank,isin,nse_symbol,company,avg_market_cap_cr,category\n"
                            "190,INE702C01027,APLAPOLLO,APL Apollo Tubes Ltd,55067.2,Mid\n"
                            "419,INE419M01027,TDPOWERSYS,TD Power Systems Ltd,15203.05,Small\n", encoding="utf-8")
            (Path(tmp) / "market_cap_2025-12-31.csv").write_text("rank,isin,nse_symbol,company,avg_market_cap_cr,category\n")
            sizes = cs.CompanySizes.load_dir(tmp)
        self.assertEqual(sizes.source.name, "market_cap_2026-06-30.csv")  # the newest list
        self.assertEqual(sizes.describe("INE702C01027"),
                         "average market cap Rs 55,067 crore over Jan-Jun 2026 (AMFI), mid cap, rank 190 of 2 listed companies")
        self.assertIsNotNone(sizes.describe("INE419M01035", "TDPOWERSYS"))  # new ISIN after a split: found by symbol
        self.assertIsNone(sizes.describe("INE000000000", "NOPE"))
        self.assertEqual(len(cs.CompanySizes.load_dir("no/such/folder")), 0)

    def test_download_refuses_a_page_that_is_not_a_pdf(self):
        class Client:
            def __init__(self, body):
                self.body, self.urls = body, []

            def get(self, url):
                self.urls.append(url)
                return FetchResult(url=url, status=200, body=self.body)

        with tempfile.TemporaryDirectory() as tmp:
            client = Client(b"%PDF-1.7 ...")
            path = cs.download(date(2026, 12, 31), client, tmp)
            self.assertEqual(client.urls, ["https://portal.amfiindia.com/spages/AverageMarketCapitalization31Dec2026.pdf"])
            self.assertEqual(path.name, "AverageMarketCapitalization31Dec2026.pdf")
            with self.assertRaises(RuntimeError):
                cs.download(date(2026, 12, 31), Client(b"<html>not yet</html>"), tmp)


@unittest.skipUnless(HAS_PYPDF, "needs pypdf")
class ImportTests(unittest.TestCase):
    def test_import_command(self):
        from .test_documents import make_pdf

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "amfi_avg_mcap_30jun2026.pdf"
            pdf.write_bytes(make_pdf([LINES["plain"], LINES["symbol_glued"]]))
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["companysize", "--pdf", str(pdf), "--out", str(Path(tmp) / "amfi"),
                             "--universe", str(Path(tmp) / "none.txt")])
            self.assertEqual(code, 0)
            self.assertIn("Read 2 companies", out.getvalue())
            sizes = cs.CompanySizes.load_dir(Path(tmp) / "amfi")
            self.assertEqual(sizes.by_isin["INE0LMW01024"].rank, 573)
            self.assertEqual(sizes.by_symbol["RELIANCE"].category, "Large")


if __name__ == "__main__":
    unittest.main()
