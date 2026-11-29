"""Builds small SEC-shaped fixtures (companyfacts JSON and a 10-K HTML) for offline tests."""
import json
from pathlib import Path

HERE = Path(__file__).parent


def fy(year, val, form="10-K", filed=None, accn=None, start=True):
    row = {"end": f"{year}-12-31", "val": val, "form": form,
           "filed": filed or f"{year + 1}-03-01", "accn": accn or f"0000000000-{year + 1 - 2000:02d}-000001", "fy": year, "fp": "FY"}
    if start:
        row["start"] = f"{year}-01-01"
    return row


facts_a = {"cik": 1, "entityName": "Test Payments Inc.", "facts": {"us-gaap": {
    # Revenue moves from the old tag to the ASC 606 tag in 2022.
    "Revenues": {"units": {"USD": [fy(2020, 40_000_000), fy(2021, 50_000_000)]}},
    "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
        fy(2022, 60_000_000),
        fy(2023, 75_000_000),
        # 2023 reported again in the 2024 10-K, restated: the later filing must win
        fy(2023, 74_500_000, filed="2025-03-01", accn="0000000000-25-000001"),
        fy(2024, 90_000_000, filed="2025-03-01", accn="0000000000-25-000001"),
        # a quarter: must be ignored
        {"start": "2024-07-01", "end": "2024-09-30", "val": 23_000_000, "form": "10-Q", "filed": "2024-11-01", "accn": "q"},
    ]}},
    "OperatingIncomeLoss": {"units": {"USD": [fy(2023, -3_000_000), fy(2024, 4_500_000, filed="2025-03-01")]}},
    "NetIncomeLoss": {"units": {"USD": [fy(2023, -5_000_000), fy(2024, 2_000_000, filed="2025-03-01")]}},
    "ResearchAndDevelopmentExpense": {"units": {"USD": [fy(2024, 9_000_000, filed="2025-03-01")]}},
    "Assets": {"units": {"USD": [fy(2023, 300_000_000, start=False), fy(2024, 320_000_000, filed="2025-03-01", start=False)]}},
    "EarningsPerShareDiluted": {"units": {"USD/shares": [fy(2024, 0.08, filed="2025-03-01")]}},
}}}

facts_b = {"cik": 2, "entityName": "Lending Test Corp.", "facts": {"us-gaap": {
    "Revenues": {"units": {"USD": [fy(2023, 500_000_000), fy(2024, 610_000_000, filed="2025-02-20")]}},
    "NetIncomeLoss": {"units": {"USD": [fy(2023, 40_000_000), fy(2024, 55_000_000, filed="2025-02-20")]}},
    "OperatingIncomeLoss": {"units": {"USD": [fy(2024, 80_000_000, filed="2025-02-20")]}},
}}}

TOC = """<p>TABLE OF CONTENTS</p><p>Item 1A. Risk Factors 12</p><p>Item 1B. Unresolved Staff Comments 30</p>
<p>Item 7. Management's Discussion and Analysis of Financial Condition 35</p><p>Item 7A. Quantitative 50</p>
<p>Item 8. Financial Statements and Supplementary Data 52</p><p>Item 9. Changes in and Disagreements 90</p>"""
RISK = " ".join(["Our business depends on bank partners that sponsor our prepaid card programs."] * 20
               + ["A loss of our largest bank partner would materially harm revenue."] * 10
               + ["Regulation of interchange fees could reduce our margins."] * 15)
MDA = " ".join(["Revenue increased because of growth in plasma and pharma card programs."] * 15
              + ["We expect continued investment in our platform in 2025."] * 10
              + ["Gross margin was 57.3 percent in 2024."] * 2)
HTML = f"""<html><body><ix:header>hidden xbrl</ix:header>{TOC}
<h2>Item 1A. Risk Factors</h2><p>{RISK}</p>
<h2>Item 1B. Unresolved Staff Comments</h2><p>None.</p>
<h2>Item 7. Management&#8217;s Discussion and Analysis of Financial Condition and Results of Operations</h2><p>{MDA}</p>
<h2>Item 7A. Quantitative and Qualitative Disclosures</h2><p>Not applicable.</p>
<h2>Item 8. Financial Statements and Supplementary Data</h2><p>{'Consolidated balance sheets. ' * 60}</p>
<h2>Item 9. Changes in and Disagreements with Accountants</h2><p>None.</p></body></html>"""

(HERE / "companyfacts_TSTA.json").write_text(json.dumps(facts_a))
(HERE / "companyfacts_TSTB.json").write_text(json.dumps(facts_b))
(HERE / "tenk_TSTA_2024.html").write_text(HTML)
print("fixtures written")
