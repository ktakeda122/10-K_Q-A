"""The fixed set of companies the app covers (config/companies.csv)."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from .sec_client import TICKERS_URL, SecClient


@dataclass(frozen=True)
class Company:
    ticker: str
    name: str
    segment: str
    cik: int | None = None


def load_companies(path: Path) -> list[Company]:
    with path.open(newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("ticker") and not r["ticker"].startswith("#")]
    return [
        Company(
            ticker=r["ticker"].strip().upper(),
            name=r["name"].strip(),
            segment=r.get("segment", "").strip(),
            cik=int(r["cik"]) if r.get("cik", "").strip() else None,
        )
        for r in rows
    ]


def resolve_ciks(client: SecClient, companies: list[Company]) -> list[Company]:
    """Fill in missing CIKs from the SEC ticker list. Unknown tickers keep cik=None."""
    table = client.get_json(TICKERS_URL, use_cache=False)
    by_ticker = {row["ticker"].upper(): int(row["cik_str"]) for row in table.values()}
    return [
        c if c.cik else Company(c.ticker, c.name, c.segment, by_ticker.get(c.ticker))
        for c in companies
    ]
