"""Check every company in config/companies.csv against EDGAR before building data.

    uv run python scripts/validate_companies.py

Flags tickers the SEC does not know, companies whose latest 10-K is older than
15 months (acquired, delisted or late), and companies with little XBRL data.
Analyst coverage is NOT checked here: confirm it yourself (see README).
"""
from datetime import date

from _common import companies, settings
from finqa.companies import resolve_ciks
from finqa.filings import list_annual_filings
from finqa.sec_client import FACTS_URL, SecClient
from finqa.xbrl import select_facts

client = SecClient(settings.sec_user_agent, settings.cache_dir)
print(f"{'ticker':7} {'latest 10-K':>11} {'rev yrs':>8}  status")
for c in resolve_ciks(client, companies):
    if not c.cik:
        print(f"{c.ticker:7} {'':>11} {'':>8}  NOT FOUND in the SEC ticker list")
        continue
    refs = list_annual_filings(client, c.ticker, c.cik, years=5)
    latest = refs[0].filed if refs else ""
    facts = select_facts(client.get_json(FACTS_URL.format(cik=c.cik)), c.ticker)
    rev_years = sorted({f.fiscal_year for f in facts if f.metric == "revenue"})
    problems = []
    if not refs:
        problems.append("no 10-K filings")
    elif (date.today() - date.fromisoformat(latest)).days > 460:
        problems.append("latest 10-K older than 15 months")
    if len(rev_years) < 3:
        problems.append("fewer than 3 years of revenue in XBRL")
    print(f"{c.ticker:7} {latest:>11} {len(rev_years):>8}  {'; '.join(problems) or 'ok'}")
