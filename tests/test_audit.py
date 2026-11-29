"""The gold audit flags a growth rate that mixes a restated year with an unrestated one."""
from finqa.audit import audit_gold
from finqa.metrics import FactStore
from finqa.xbrl import select_facts


def row(start, end, val, accn, filed):
    return {"start": start, "end": end, "val": val, "accn": accn, "form": "10-K", "filed": filed}


Y = {y: (f"{y}-01-01", f"{y}-12-31") for y in range(2021, 2026)}
REVENUE = [  # a divested business moves to discontinued operations in the FY2025 10-K
    row(*Y[2022], 235e6, "A", "2023-03-01"), row(*Y[2021], 234e6, "A", "2023-03-01"),
    row(*Y[2023], 157e6, "B", "2024-03-01"), row(*Y[2022], 235e6, "B", "2024-03-01"),
    row(*Y[2024], 162e6, "C", "2025-03-01"), row(*Y[2023], 157e6, "C", "2025-03-01"),
    row(*Y[2022], 235e6, "C", "2025-03-01"),
    row(*Y[2025], 124e6, "D", "2026-03-01"), row(*Y[2024], 110e6, "D", "2026-03-01"),
    row(*Y[2023], 110e6, "D", "2026-03-01"),
]
NET_INCOME = [row(*Y[2025], -7e6, "D", "2026-03-01"), row(*Y[2024], -9e6, "D", "2026-03-01")]
CONTRACT = [row(*Y[2025], 100e6, "D", "2026-03-01")]
CF = {"facts": {"us-gaap": {
    "Revenues": {"units": {"USD": REVENUE}},
    "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": CONTRACT}},
    "NetIncomeLoss": {"units": {"USD": NET_INCOME}},
}}}


def gold(metric, fy, operation="value"):
    return {"ticker": "T", "metric": metric, "fiscal_year": fy, "operation": operation}


def test_growth_compares_both_years_within_one_filing():
    from finqa.metrics import compute
    store = FactStore(select_facts(CF, "T"))
    v = compute(store, "g", "T", "revenue", 2023, "growth")
    assert round(v.value, 4) == -0.3319                     # 157 / 235 - 1, both from filing C
    assert {i["accn"] for i in v.inputs} == {"C"}
    assert compute(store, "g", "T", "revenue", 2023, "value").value == 110e6   # the latest value stays


def test_audit_flags():
    from dataclasses import replace
    store = FactStore(select_facts(CF, "T"))
    assert {c for c, _ in audit_gold(store, {"T": CF}, gold("revenue", 2023, "growth"))} == {"restated"}
    # the old rule (no per-filing values kept): the growth mixes filings D and C, and the audit says so
    old = FactStore([replace(f, reported=()) for f in select_facts(CF, "T")])
    flags = dict(audit_gold(old, {"T": CF}, gold("revenue", 2023, "growth")))
    assert "mixed-filings" in flags and "restated" in flags and "large" in flags
    assert "B: -0.3319" in flags["mixed-filings"]
    assert {c for c, _ in audit_gold(store, {"T": CF}, gold("revenue", 2025))} == {"other-tag"}
    assert audit_gold(store, {"T": CF}, gold("net_income", 2025)) == []
    assert audit_gold(store, {"T": CF}, gold("net_income", 2020))[0][0] == "not-computable"


def test_tag_override_and_csv(tmp_path):
    from finqa.xbrl import load_tag_overrides
    facts = select_facts(CF, "T", {"revenue": ("RevenueFromContractWithCustomerExcludingAssessedTax",)})
    rev = {f.fiscal_year: f for f in facts if f.metric == "revenue"}
    assert rev[2025].value == 100e6 and rev[2024].tag == "Revenues"   # falls back where the override has no value
    p = tmp_path / "o.csv"
    p.write_text("ticker,metric,tag\nopfi,revenue,InterestAndDividendIncomeOperating\n")
    assert load_tag_overrides(p) == {"OPFI": {"revenue": ("InterestAndDividendIncomeOperating",)}}
    assert load_tag_overrides(tmp_path / "missing.csv") == {}
