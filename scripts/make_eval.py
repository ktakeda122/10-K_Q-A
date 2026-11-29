"""Create the evaluation set from the downloaded data.

    uv run python scripts/make_eval.py          # writes eval/questions.jsonl and eval/gold_check.csv
    uv run python scripts/make_eval.py --append-template ambiguous "How is {name} doing?" --n 5
                                                # adds questions, keeps the existing ones (and their ids)
    uv run python scripts/make_eval.py --refresh-gold
                                                # recomputes the gold of the existing numeric questions
                                                # after a change to the data or the selection rule

Numeric questions get gold values from XBRL. Check a sample of them against the
filings' own tables by hand (eval/gold_check.csv, column verified_by_hand) and
edit the template questions so they read naturally: the file is yours to curate.
"""
import argparse
import csv
import json

from _common import ROOT, companies, settings  # noqa: F401
from finqa.evaluate import append_template, generate_behavioral, generate_numeric
from finqa.metrics import FactStore, compute, format_value

ap = argparse.ArgumentParser()
ap.add_argument("--numeric", type=int, default=60)
ap.add_argument("--force", action="store_true", help="overwrite an existing eval/questions.jsonl")
ap.add_argument("--append-template", nargs=2, metavar=("TYPE", "TEMPLATE"),
                help="add questions from one template to the existing set instead of regenerating it")
ap.add_argument("--n", type=int, default=5, help="how many questions --append-template adds")
ap.add_argument("--refresh-gold", action="store_true",
                help="recompute gold values of the existing questions (same questions and ids)")
args = ap.parse_args()


def write_gold_check(qs, store):
    with (ROOT / "eval" / "gold_check.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "question", "gold", "tag(s)", "filing accn", "filed", "verified_by_hand", "note"])
        for q in qs:
            for g in q.get("gold", []):
                v = compute(store, "g", g["ticker"], g["metric"], g["fiscal_year"], g["operation"])
                w.writerow([q["id"], q["question"], format_value(g["value"], g["unit"]),
                            " + ".join(sorted({i["tag"] for i in v.inputs})),
                            " ".join(sorted({i["accn"] for i in v.inputs})),
                            " ".join(sorted({i["filed"] for i in v.inputs})), "", ""])


out = ROOT / "eval" / "questions.jsonl"
if args.refresh_gold:
    store = FactStore.load(settings.facts_dir / "facts.jsonl")
    qs = [json.loads(ln) for ln in out.read_text().splitlines() if ln]
    changed = []
    for q in qs:
        for g in q.get("gold", []):
            v = compute(store, "g", g["ticker"], g["metric"], g["fiscal_year"], g["operation"])
            if abs(v.value - g["value"]) > 1e-9 * max(1.0, abs(g["value"])):
                changed.append(f"{q['id']} {g['ticker']}: {format_value(g['value'], g['unit'])} -> "
                               f"{format_value(v.value, v.unit)}")
            g["value"], g["unit"] = v.value, v.unit
    out.write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in qs) + "\n")
    write_gold_check(qs, store)
    print(f"Gold refreshed for {len(qs)} questions; {len(changed)} values changed:")
    print("\n".join("  " + c for c in changed) or "  none")
    raise SystemExit
if args.append_template:
    kind, tpl = args.append_template
    store = FactStore.load(settings.facts_dir / "facts.jsonl")
    old = [json.loads(ln) for ln in out.read_text().splitlines() if ln]
    new = append_template(old, store, companies, kind, tpl, args.n)
    out.write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in old + new) + "\n")
    print(f"Added {len(new)} {kind} questions ({', '.join(q['id'] for q in new)}); total {len(old) + len(new)}")
    raise SystemExit
if out.exists() and not args.force:
    raise SystemExit(f"{out} exists (you may have edited it). Use --force to overwrite.")
store = FactStore.load(settings.facts_dir / "facts.jsonl")
qs = generate_numeric(store, companies, n=args.numeric) + generate_behavioral(store, companies)
out.parent.mkdir(exist_ok=True)
out.write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in qs) + "\n")

write_gold_check(qs, store)
counts = {}
for q in qs:
    counts[q["type"]] = counts.get(q["type"], 0) + 1
print(f"Wrote {len(qs)} questions to {out}: {counts}")
