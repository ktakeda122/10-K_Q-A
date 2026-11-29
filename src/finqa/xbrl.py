"""Turn SEC companyfacts JSON into one value per (metric, fiscal year), with a fixed selection rule.

Selection rule (shown to users, so keep it simple and stable):
  1. Only facts reported in annual reports (forms 10-K and 10-K/A).
  2. Duration metrics (revenue, income, cash flow) need a period of 340-390 days;
     balance-sheet metrics are point-in-time values at the fiscal year end.
  3. Fiscal year = calendar year of the period end date.
  4. Tags are tried in the catalog's order; the first tag with a value for that
     period wins.
  5. When several filings report the same period, the most recently filed value
     wins (it reflects later restatements and recasts).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

ANNUAL_FORMS = {"10-K", "10-K/A"}


@dataclass(frozen=True)
class MetricDef:
    name: str
    label: str
    tags: tuple[str, ...]
    kind: str  # "duration" or "instant"
    unit: str = "USD"  # "USD" or "USD/shares"


# Order of tags = priority. Small fintechs (payments, lenders, software) use
# different revenue tags, so revenue has the longest list.
METRICS: dict[str, MetricDef] = {
    m.name: m
    for m in [
        MetricDef(
            "revenue",
            "Revenue",
            (
                "Revenues",
                "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax",
                "RevenuesNetOfInterestExpense",
                "SalesRevenueNet",
                "InterestAndDividendIncomeOperating",
            ),
            "duration",
        ),
        MetricDef("gross_profit", "Gross profit", ("GrossProfit",), "duration"),
        MetricDef("operating_income", "Operating income (loss)", ("OperatingIncomeLoss",), "duration"),
        MetricDef(
            "net_income",
            "Net income (loss)",
            ("NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"),
            "duration",
        ),
        MetricDef(
            "rnd_expense",
            "Research and development expense",
            ("ResearchAndDevelopmentExpense", "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"),
            "duration",
        ),
        MetricDef(
            "sga_expense",
            "Selling, general and administrative expense",
            ("SellingGeneralAndAdministrativeExpense", "GeneralAndAdministrativeExpense"),
            "duration",
        ),
        MetricDef(
            "operating_cash_flow",
            "Net cash from operating activities",
            ("NetCashProvidedByUsedInOperatingActivities",
             "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"),
            "duration",
        ),
        MetricDef(
            "capex",
            "Capital expenditures",
            ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
            "duration",
        ),
        MetricDef("eps_diluted", "Diluted EPS", ("EarningsPerShareDiluted",), "duration", "USD/shares"),
        MetricDef("total_assets", "Total assets", ("Assets",), "instant"),
        MetricDef("total_liabilities", "Total liabilities", ("Liabilities",), "instant"),
        MetricDef(
            "stockholders_equity",
            "Stockholders' equity",
            ("StockholdersEquity",
             "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
            "instant",
        ),
        MetricDef(
            "cash",
            "Cash and cash equivalents",
            ("CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"),
            "instant",
        ),
        MetricDef("current_assets", "Current assets", ("AssetsCurrent",), "instant"),
        MetricDef("current_liabilities", "Current liabilities", ("LiabilitiesCurrent",), "instant"),
    ]
}


@dataclass(frozen=True)
class Fact:
    ticker: str
    metric: str
    fiscal_year: int
    value: float
    unit: str
    tag: str
    period_start: str | None
    period_end: str
    form: str
    accn: str
    filed: str
    n_candidates: int  # how many reported values competed for this period

    def to_dict(self) -> dict:
        return asdict(self)


def _days(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def _annual_rows(rows: list[dict], kind: str) -> list[dict]:
    keep = []
    for r in rows:
        if r.get("form") not in ANNUAL_FORMS or "end" not in r or "val" not in r:
            continue
        if kind == "duration":
            if not r.get("start") or not (340 <= _days(r["start"], r["end"]) <= 390):
                continue
        elif r.get("start"):
            continue
        keep.append(r)
    return keep


def select_facts(companyfacts: dict, ticker: str) -> list[Fact]:
    """Apply the selection rule to one company's companyfacts JSON."""
    gaap = companyfacts.get("facts", {}).get("us-gaap", {})
    out: list[Fact] = []
    for m in METRICS.values():
        chosen: dict[tuple, Fact] = {}  # (start, end) -> fact
        for tag in m.tags:  # priority order
            units = gaap.get(tag, {}).get("units", {})
            rows = _annual_rows(units.get(m.unit, []), m.kind)
            by_period: dict[tuple, list[dict]] = {}
            for r in rows:
                by_period.setdefault((r.get("start"), r["end"]), []).append(r)
            for period, cands in by_period.items():
                if period in chosen:
                    continue  # a higher-priority tag already covers this period
                best = max(cands, key=lambda r: (r.get("filed", ""), r.get("accn", "")))
                chosen[period] = Fact(
                    ticker=ticker,
                    metric=m.name,
                    fiscal_year=date.fromisoformat(best["end"]).year,
                    value=float(best["val"]),
                    unit=m.unit,
                    tag=tag,
                    period_start=best.get("start"),
                    period_end=best["end"],
                    form=best["form"],
                    accn=best.get("accn", ""),
                    filed=best.get("filed", ""),
                    n_candidates=len(cands),
                )
        # One value per fiscal year: if two periods end in the same calendar
        # year (a fiscal-year change), keep the later period end.
        per_year: dict[int, Fact] = {}
        for f in chosen.values():
            if f.fiscal_year not in per_year or f.period_end > per_year[f.fiscal_year].period_end:
                per_year[f.fiscal_year] = f
        out.extend(per_year.values())
    return sorted(out, key=lambda f: (f.metric, f.fiscal_year))
