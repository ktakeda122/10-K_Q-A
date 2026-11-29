"""Download XBRL facts and the last N 10-K filings for every company in config/companies.csv.

    uv run python scripts/build_data.py            # all companies, 5 years
    uv run python scripts/build_data.py --years 3 --only PAYS USIO

Writes data/facts/facts.jsonl, data/filings/<TICKER>/<FY>_items.json and a manifest.
Respects the SEC fair-access policy (User-Agent from .env, <= 8 requests/second, cache).
"""
import argparse
import json

from _common import ROOT, companies, settings
from finqa.companies import resolve_ciks
from finqa.filings import extract_items, html_to_text, list_annual_filings
from finqa.sec_client import FACTS_URL, SecClient
from finqa.xbrl import load_tag_overrides, select_facts

ap = argparse.ArgumentParser()
ap.add_argument("--years", type=int, default=5)
ap.add_argument("--only", nargs="*", help="tickers to (re)build")
args = ap.parse_args()

client = SecClient(settings.sec_user_agent, settings.cache_dir)
cos = resolve_ciks(client, companies)
overrides = load_tag_overrides(ROOT / "config" / "tag_overrides.csv")
if args.only:
    cos = [c for c in cos if c.ticker in {t.upper() for t in args.only}]

settings.facts_dir.mkdir(parents=True, exist_ok=True)
facts_path = settings.facts_dir / "facts.jsonl"
existing = []
if args.only and facts_path.exists():  # keep other companies' facts
    keep = {c.ticker for c in cos}
    existing = [ln for ln in facts_path.read_text().splitlines() if json.loads(ln)["ticker"] not in keep]

lines, manifest = list(existing), []
print(f"{'ticker':7} {'cik':>8} {'fact yrs':>9} {'10-Ks':>6}  items found")
for c in cos:
    if not c.cik:
        print(f"{c.ticker:7} {'-':>8}  not found in the SEC ticker list: check the ticker")
        continue
    facts = select_facts(client.get_json(FACTS_URL.format(cik=c.cik), use_cache=False), c.ticker,
                         overrides.get(c.ticker))
    lines += [json.dumps(f.to_dict()) for f in facts]
    out_dir = settings.filings_dir / c.ticker
    out_dir.mkdir(parents=True, exist_ok=True)
    found = []
    for ref in list_annual_filings(client, c.ticker, c.cik, args.years):
        items = extract_items(html_to_text(client.get_text(ref.url)))
        (out_dir / f"{ref.fiscal_year}_items.json").write_text(json.dumps(items))
        manifest.append({**ref.to_dict(), "items": sorted(items)})
        found.append(f"{ref.fiscal_year}:{','.join(sorted(items)) or 'none'}")
    years = sorted({f.fiscal_year for f in facts})
    span = f"{years[0]}-{years[-1]}" if years else "none"
    print(f"{c.ticker:7} {c.cik:>8} {span:>9} {len(found):>6}  {' '.join(found)}")

facts_path.write_text("\n".join(lines) + "\n")
mpath = settings.filings_dir / "manifest.jsonl"
old = [ln for ln in mpath.read_text().splitlines() if ln] if (args.only and mpath.exists()) else []
old = [ln for ln in old if json.loads(ln)["ticker"] not in {c.ticker for c in cos}]
mpath.write_text("\n".join(old + [json.dumps(m) for m in manifest]) + "\n")
print(f"\nWrote {facts_path} and {mpath}")
