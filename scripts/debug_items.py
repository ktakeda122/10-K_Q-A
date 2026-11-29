"""Show how Item extraction went for some companies, from the cached 10-K HTML (no new downloads).

    uv run python scripts/debug_items.py ENVA DAVE SIEB

For each filing: which Items were found and their sizes, and every line that looks
like an Item heading, so a heading the patterns miss can be spotted.
"""
import json
import re
import sys

from _common import settings
from finqa.filings import extract_items, html_to_text
from finqa.sec_client import SecClient

tickers = {t.upper() for t in sys.argv[1:]}
client = SecClient(settings.sec_user_agent, settings.cache_dir)
manifest = [json.loads(ln) for ln in (settings.filings_dir / "manifest.jsonl").read_text().splitlines() if ln]
seen = {m["ticker"] for m in manifest}
for t in sorted(tickers - seen):
    print(f"{t}: no 10-K in data/filings/manifest.jsonl (check the build_data.py output for this ticker)")
for m in manifest:
    if m["ticker"] not in tickers:
        continue
    path = client._cache_path(m["url"])
    if not path.exists():
        print(f"{m['ticker']} FY{m['fiscal_year']}: HTML not in the cache ({m['url']})")
        continue
    text = html_to_text(path.read_bytes().decode("utf-8", errors="replace"))
    items = extract_items(text)
    print(f"\n{m['ticker']} FY{m['fiscal_year']} {m['url']}")
    print("  found:", {k: len(v) for k, v in items.items()}, "| text length:", len(text))
    for ln in text.splitlines():
        if re.match(r"\s*item\s*\d{1,2}[a-c]?\b", ln, flags=re.I) and len(ln) < 120:
            print("   ", ln)
