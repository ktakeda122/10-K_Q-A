"""Deterministic financial calculations. The LLM never does arithmetic: it only
asks for (company, metric, fiscal year, operation) and this module answers."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .xbrl import METRICS, Fact


@dataclass(frozen=True)
class DerivedDef:
    name: str
    label: str
    formula: str  # shown to the user
    inputs: tuple[str, ...]
    unit: str  # "ratio" (shown as %), "x" (multiple), or "USD"


DERIVED: dict[str, DerivedDef] = {
    d.name: d
    for d in [
        DerivedDef("gross_margin", "Gross margin", "gross_profit / revenue", ("gross_profit", "revenue"), "ratio"),
        DerivedDef("operating_margin", "Operating margin", "operating_income / revenue",
                   ("operating_income", "revenue"), "ratio"),
        DerivedDef("net_margin", "Net margin", "net_income / revenue", ("net_income", "revenue"), "ratio"),
        DerivedDef("rnd_to_revenue", "R&D as a share of revenue", "rnd_expense / revenue",
                   ("rnd_expense", "revenue"), "ratio"),
        DerivedDef("sga_to_revenue", "SG&A as a share of revenue", "sga_expense / revenue",
                   ("sga_expense", "revenue"), "ratio"),
        DerivedDef("free_cash_flow", "Free cash flow", "operating_cash_flow - capex",
                   ("operating_cash_flow", "capex"), "USD"),
        DerivedDef("current_ratio", "Current ratio", "current_assets / current_liabilities",
                   ("current_assets", "current_liabilities"), "x"),
        DerivedDef("liabilities_to_equity", "Liabilities to equity",
                   "total_liabilities / stockholders_equity",
                   ("total_liabilities", "stockholders_equity"), "x"),
    ]
}

OPERATIONS = ("value", "growth", "change")
# value  : the metric in one fiscal year
# growth : (this year / previous year) - 1, for amounts
# change : this year - previous year, for ratios (shown in percentage points)


def all_metric_names() -> list[str]:
    return list(METRICS) + list(DERIVED)


def metric_label(name: str) -> str:
    if name in METRICS:
        return METRICS[name].label
    return DERIVED[name].label


class NotAvailable(Exception):
    """The data needed for an answer is missing; the reason is shown to the user."""


class FactStore:
    def __init__(self, facts: list[Fact]):
        self._facts = {(f.ticker, f.metric, f.fiscal_year): f for f in facts}

    @classmethod
    def load(cls, path: Path) -> "FactStore":
        facts = []
        if path.exists():
            for line in path.read_text().splitlines():
                if line.strip():
                    facts.append(Fact(**json.loads(line)))
        return cls(facts)

    def get(self, ticker: str, metric: str, fy: int) -> Fact | None:
        return self._facts.get((ticker, metric, fy))

    def tickers(self) -> list[str]:
        return sorted({k[0] for k in self._facts})

    def years(self, ticker: str) -> list[int]:
        return sorted({k[2] for k in self._facts if k[0] == ticker})

    def all_values(self, ticker: str) -> list[float]:
        return [f.value for k, f in self._facts.items() if k[0] == ticker]


@dataclass
class Value:
    id: str
    ticker: str
    metric: str
    label: str
    fiscal_year: int
    operation: str
    value: float
    unit: str  # USD, USD/shares, ratio, x, pp
    formula: str
    inputs: list[dict] = field(default_factory=list)

    @property
    def display(self) -> str:
        return format_value(self.value, self.unit)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["display"] = self.display
        return d


def format_value(v: float, unit: str) -> str:
    if unit == "USD":
        sign = "-" if v < 0 else ""
        a = abs(v)
        if a >= 1e9:
            return f"{sign}${a / 1e9:,.2f} billion"
        if a >= 1e6:
            return f"{sign}${a / 1e6:,.1f} million"
        return f"{sign}${a:,.0f}"
    if unit == "USD/shares":
        return f"-${abs(v):.2f}" if v < 0 else f"${v:.2f}"
    if unit == "ratio":
        return f"{v * 100:.1f}%"
    if unit == "pp":
        return f"{v * 100:+.1f} percentage points"
    if unit == "x":
        return f"{v:.2f}x"
    return f"{v:,.4g}"


def _same_filing(ticker: str, metric: str, fy: int, inputs: list[dict]):
    """Both years as reported in ONE 10-K: the most recent filing that reports every input.
    None when the inputs already share a filing, or no single filing reports them all."""
    facts = [Fact(**i) for i in inputs]
    if len({f.accn for f in facts}) <= 1 or not all(f.reported for f in facts):
        return None
    common = set.intersection(*({a for a, _, _ in f.reported} for f in facts))
    if not common:
        return None
    filed = {a: d for f in facts for a, d, _ in f.reported}
    best = max(common, key=lambda a: (filed.get(a, ""), a))
    patched = [replace(f, value=next(v for a, _, v in f.reported if a == best), accn=best, filed=filed[best])
               for f in facts]
    s = FactStore(patched)
    return _base(s, ticker, metric, fy), _base(s, ticker, metric, fy - 1)


def _base(store: FactStore, ticker: str, metric: str, fy: int) -> tuple[float, str, str, list[dict]]:
    """Return (value, unit, formula, inputs) for one metric-year."""
    if metric in METRICS:
        f = store.get(ticker, metric, fy)
        if f is None:
            raise NotAvailable(
                f"{ticker} reports no {METRICS[metric].label.lower()} for fiscal {fy} in its XBRL data."
            )
        return f.value, f.unit, metric, [f.to_dict()]
    if metric in DERIVED:
        d = DERIVED[metric]
        vals, inputs = [], []
        for name in d.inputs:
            v, _, _, inp = _base(store, ticker, name, fy)
            vals.append(v)
            inputs.extend(inp)
        a, b = vals
        if d.unit == "USD":
            return a - b, "USD", d.formula, inputs
        if b == 0:
            raise NotAvailable(f"{d.label} is undefined for {ticker} in fiscal {fy}: the denominator is zero.")
        return a / b, d.unit, d.formula, inputs
    raise NotAvailable(f"Unknown metric: {metric}")


def compute(store: FactStore, value_id: str, ticker: str, metric: str, fy: int, operation: str = "value") -> Value:
    label = metric_label(metric) if metric in all_metric_names() else metric
    if operation == "value":
        v, unit, formula, inputs = _base(store, ticker, metric, fy)
        return Value(value_id, ticker, metric, label, fy, operation, v, unit, formula, inputs)
    v1, unit, formula, in1 = _base(store, ticker, metric, fy)
    v0, _, _, in0 = _base(store, ticker, metric, fy - 1)
    same = _same_filing(ticker, metric, fy, in1 + in0)
    if same:
        (v1, unit, formula, in1), (v0, _, _, in0) = same
    if operation == "growth":
        if unit in ("ratio", "x"):
            raise NotAvailable(f"Growth of a ratio is not meaningful; ask for the change in {label.lower()}.")
        if v0 <= 0:
            raise NotAvailable(
                f"Growth is not meaningful for {ticker}: {label.lower()} in fiscal {fy - 1} was zero or negative."
            )
        return Value(value_id, ticker, metric, f"{label} growth", fy, operation, v1 / v0 - 1, "ratio",
                     f"{formula}[{fy}] / {formula}[{fy - 1}] - 1", in1 + in0)
    if operation == "change":
        out_unit = "pp" if unit == "ratio" else unit
        return Value(value_id, ticker, metric, f"Change in {label.lower()}", fy, operation, v1 - v0, out_unit,
                     f"{formula}[{fy}] - {formula}[{fy - 1}]", in1 + in0)
    raise NotAvailable(f"Unknown operation: {operation}")
