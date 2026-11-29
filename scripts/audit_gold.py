"""Check every numeric gold value against the raw XBRL facts, and pick what to verify by hand. No LLM calls.

    uv run python scripts/audit_gold.py            # writes eval/gold_audit.csv and prints a summary

The gold uses the same selection rule as the system, so it cannot catch a fault in that rule.
This script reads the raw companyfacts (cached by build_data.py, no download) and flags gold values
whose inputs come from different 10-Ks, were restated, could be another tag, or look large
(src/finqa/audit.py explains each flag). Then verify by hand, against the filing's own tables:
every flagged row, plus the few unflagged rows listed as a random control sample.
Columns verified_by_hand and note survive a re-run (matched by question id and ticker).
"""
import argparse
import csv
import json
import random
from collections import Counter

from _common import ROOT, companies, settings
from finqa.audit import audit_gold
from finqa.metrics import FactStore, format_value
from finqa.sec_client import FACTS_URL, SecClient

ap = argparse.ArgumentParser()
ap.add_argument("--control", type=int, default=5, help="unflagged rows to check by hand as a control")
ap.add_argument("--seed", type=int, default=5)
args = ap.parse_args()

store = FactStore.load(settings.facts_dir / "facts.jsonl")
client = SecClient(settings.sec_user_agent, settings.cache_dir)
ciks = {}
manifest = settings.filings_dir / "manifest.jsonl"
for ln in manifest.read_text().splitlines():
    if ln.strip():
        m = json.loads(ln)
        ciks[m["ticker"]] = m["cik"]
for c in companies:
    ciks.setdefault(c.ticker, c.cik)

companyfacts = {}
for t, cik in ciks.items():
    if not cik:
        continue
    url = FACTS_URL.format(cik=int(cik))
    if not client._cache_path(url).exists():
        print(f"{t}: companyfacts not in the cache; run scripts/build_data.py first")
        continue
    companyfacts[t] = client.get_json(url)

questions = [json.loads(ln) for ln in (ROOT / "eval" / "questions.jsonl").read_text().splitlines() if ln]
rows, counts, flagged_ids, clean_ids = [], Counter(), set(), set()
for q in questions:
    for g in q.get("gold", []):
        flags = audit_gold(store, companyfacts, g)
        counts.update({code for code, _ in flags})
        (flagged_ids if flags else clean_ids).add(q["id"])
        rows.append({"id": q["id"], "question": q["question"], "ticker": g["ticker"],
                     "gold": format_value(g["value"], g["unit"]),
                     "flags": " ".join(sorted({code for code, _ in flags})),
                     "detail": " | ".join(d for _, d in flags)})

clean_ids -= flagged_ids
control = sorted(random.Random(args.seed).sample(sorted(clean_ids), min(args.control, len(clean_ids))))
for r in rows:
    r["check_by_hand"] = "flagged" if r["flags"] else ("control" if r["id"] in control else "")

out = ROOT / "eval" / "gold_audit.csv"
# Keep what was written by hand: a re-run (after --refresh-gold, say) must not erase it.
kept = {}
if out.exists():
    with out.open(newline="") as fh:
        for r in csv.DictReader(fh):
            if r.get("verified_by_hand") or r.get("note"):
                kept[(r["id"], r["ticker"])] = (r.get("verified_by_hand", ""), r.get("note", ""))
with out.open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=["id", "ticker", "question", "gold", "flags", "check_by_hand",
                                       "detail", "verified_by_hand", "note"])
    w.writeheader()
    for r in rows:
        verdict, note = kept.get((r["id"], r["ticker"]), ("", ""))
        w.writerow({**r, "verified_by_hand": verdict, "note": note})

n_q = len({r["id"] for r in rows})
print(f"Audited {len(rows)} gold values in {n_q} questions -> {out} "
      f"(hand verdicts and notes kept for {len(kept)} rows)")
print(f"Flagged questions: {len(flagged_ids)}; by flag: {dict(counts)}")
print(f"Check by hand: the {len(flagged_ids)} flagged questions + {len(control)} control questions: "
      f"{', '.join(control)}")
for r in rows:
    if r["flags"]:
        print(f"\n{r['id']} {r['ticker']} gold {r['gold']} [{r['flags']}]\n  {r['detail']}")
