"""Company size from AMFI's half-yearly list of average market capitalisation.

AMFI publishes, every six months, every listed company's average market cap over the last six
months, ranked, with SEBI's category: Large Cap (ranks 1-100), Mid Cap (101-250), Small Cap
(251 on). It's free, keyed by ISIN, and good enough to tell the model how big a company is, so it
can weigh an order, a fund raise or a penalty against it. It's an average and up to six months
old: right for scale, not for valuation.

The list is a PDF. `import_pdf` turns it into a CSV under data/amfi; `CompanySizes` reads the
newest CSV there. Lists come out in January (for July-December) and July (for January-June).
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

DEFAULT_DIR = Path("data") / "amfi"
URL_TEMPLATE = "https://portal.amfiindia.com/spages/AverageMarketCapitalization{day}{month}{year}.pdf"
COLUMNS = ("rank", "isin", "nse_symbol", "company", "avg_market_cap_cr", "category")

_SR = re.compile(r"^\s*(\d{1,5})\s+")
_ISIN_AT = re.compile(r"(?=(IN[A-Z0-9]{10}))")
_CATEGORY = re.compile(r"(Large|Mid|Small)\s*Cap\s*$", re.I)
_NUMBER = re.compile(r"\d[\d,]*\.\d+")
_AS_OF_IN_NAME = re.compile(r"(\d{1,2})[_-]?([A-Za-z]{3})[_-]?(\d{4})")


def isin_ok(isin: str) -> bool:
    """ISIN check digit (Luhn over the letters turned into numbers, A=10 ... Z=35)."""
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", isin):
        return False
    digits = "".join(str(int(c, 36)) for c in isin)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            n = n - 9 if n > 9 else n
        total += n
    return total % 10 == 0


def parse_line(line: str) -> dict | None:
    """One row of the list: 'Sr No, Company, ISIN, symbols and market caps per exchange, average, category'.
    The PDF sometimes glues the ISIN to the name or to the symbol, so the ISIN is found by its check
    digit rather than by spaces."""
    sr = _SR.match(line)
    category = _CATEGORY.search(line)
    if not sr or not category:
        return None
    isin = next((m for m in _ISIN_AT.finditer(line, sr.end()) if isin_ok(m.group(1))), None)
    if isin is None:
        return None
    rest = line[isin.end() + 12:category.start()]
    numbers = _NUMBER.findall(rest)
    if not numbers:
        return None
    # The rest is: BSE symbol, BSE cap, NSE symbol, NSE cap, MSEI symbol, MSEI cap, average; an absent
    # symbol is '-', an absent cap is '-' or nothing. The NSE symbol is third when BSE's pair is there.
    tokens = rest.split()
    nse_symbol = ""
    if len(tokens) >= 4 and (tokens[1] == "-" or _NUMBER.fullmatch(tokens[1])) and _NUMBER.fullmatch(tokens[3]):
        nse_symbol = "" if tokens[2] == "-" or _NUMBER.fullmatch(tokens[2]) else tokens[2]
    return {
        "rank": int(sr.group(1)),
        "isin": isin.group(1),
        "nse_symbol": nse_symbol,
        "company": " ".join(line[sr.end():isin.start()].split()),
        "avg_market_cap_cr": float(numbers[-1].replace(",", "")),  # the average across exchanges
        "category": category.group(1).capitalize(),
    }


def parse_text(text: str) -> list[dict]:
    return [row for row in (parse_line(line) for line in text.splitlines()) if row]


def as_of_from_name(name: str) -> date | None:
    """30Jun2026 -> 2026-06-30, from a file name or URL."""
    m = _AS_OF_IN_NAME.search(name)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)}{m.group(2).capitalize()}{m.group(3)}", "%d%b%Y").date()
    except ValueError:
        return None


def import_pdf(pdf: str | Path, out_dir: str | Path = DEFAULT_DIR, as_of: date | None = None) -> tuple[Path, list[dict]]:
    """Read AMFI's PDF and save it as data/amfi/market_cap_<date>.csv. Returns the path and the rows."""
    from pypdf import PdfReader  # ImportError means pypdf isn't installed

    as_of = as_of or as_of_from_name(Path(pdf).name)
    if as_of is None:
        raise ValueError(f"Can't tell which half-year {Path(pdf).name} covers: pass --as-of 2026-06-30")
    text = "\n".join(page.extract_text() or "" for page in PdfReader(str(pdf)).pages)
    rows = parse_text(text)
    if not rows:
        raise ValueError(f"No rows found in {pdf}: is it AMFI's average market capitalisation list?")
    out = Path(out_dir) / f"market_cap_{as_of:%Y-%m-%d}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return out, rows


def find_pdfs(*folders: str | Path) -> list[Path]:
    """AMFI PDFs in these folders whose names carry a date (amfi_avg_mcap_30jun2026.pdf,
    AverageMarketCapitalization30Jun2026.pdf), oldest list first."""
    found = []
    for folder in folders:
        if Path(folder).is_dir():
            for path in Path(folder).glob("*.pdf"):
                if ("amfi" in path.name.lower() or "marketcap" in path.name.lower()) and as_of_from_name(path.name):
                    found.append(path)
    return sorted(found, key=lambda p: as_of_from_name(p.name))


def download(as_of: date, client, out_dir: str | Path = DEFAULT_DIR) -> Path:
    """Download AMFI's list for the half-year ending as_of (30 Jun or 31 Dec)."""
    url = URL_TEMPLATE.format(day=f"{as_of.day:02d}", month=f"{as_of:%b}", year=as_of.year)
    result = client.get(url)
    if not result.ok or not result.body.startswith(b"%PDF"):
        raise RuntimeError(f"Couldn't download {url} (HTTP {result.status}). AMFI may not have published it yet; "
                           "download it in a browser and pass --pdf.")
    path = Path(out_dir) / url.rsplit("/", 1)[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(result.body)
    return path


def missing_ranks(rows: list[dict]) -> list[int]:
    ranks = {r["rank"] for r in rows}
    return [n for n in range(1, max(ranks) + 1) if n not in ranks] if ranks else []


def indian(number: float) -> str:
    """12345678 -> '1,23,45,678' (lakh and crore grouping)."""
    whole = f"{round(number):d}"
    if len(whole) <= 3:
        return whole
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join([head, *groups, tail]) if head else ",".join([*groups, tail])


@dataclass
class CompanySize:
    rank: int
    avg_market_cap_cr: float
    category: str
    as_of: date
    listed: int

    def describe(self) -> str:
        start = {6: "Jan", 12: "Jul"}.get(self.as_of.month, "")
        period = f"{start}-{self.as_of:%b %Y}" if start else f"six months to {self.as_of:%d %b %Y}"
        return (f"average market cap Rs {indian(self.avg_market_cap_cr)} crore over {period} (AMFI), "
                f"{self.category.lower()} cap, rank {self.rank:,} of {self.listed:,} listed companies")


class CompanySizes:
    def __init__(self) -> None:
        self.by_isin: dict[str, CompanySize] = {}
        self.by_symbol: dict[str, CompanySize] = {}  # for companies whose ISIN changed since (a split)
        self.source: Path | None = None

    def __len__(self) -> int:
        return len(self.by_isin)

    @classmethod
    def load_dir(cls, directory: str | Path = DEFAULT_DIR) -> "CompanySizes":
        """The newest market_cap_<date>.csv in the folder (none: an empty list)."""
        sizes = cls()
        files = sorted(Path(directory).glob("market_cap_*.csv")) if Path(directory).is_dir() else []
        if files:
            sizes.load_file(files[-1])
        return sizes

    def load_file(self, path: str | Path) -> None:
        as_of = date.fromisoformat(Path(path).stem.removeprefix("market_cap_"))
        with Path(path).open(encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            size = CompanySize(int(row["rank"]), float(row["avg_market_cap_cr"]), row["category"], as_of, len(rows))
            self.by_isin[row["isin"]] = size
            if row.get("nse_symbol"):
                self.by_symbol[row["nse_symbol"].upper()] = size
        self.source = Path(path)

    def get(self, isin: str | None, nse_symbol: str | None = None) -> CompanySize | None:
        return self.by_isin.get(isin or "") or self.by_symbol.get((nse_symbol or "").upper())

    def describe(self, isin: str | None, nse_symbol: str | None = None) -> str | None:
        size = self.get(isin, nse_symbol)
        return size.describe() if size else None
