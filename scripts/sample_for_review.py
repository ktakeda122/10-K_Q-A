"""Write a stratified sample of graded answers to a CSV for checking the LLM judge by hand. No LLM calls.

    uv run python scripts/sample_for_review.py data/results/<run> --n 30

Writes eval/judge_check.csv: for each sampled answer, the judge's verdicts and empty columns
(human_behavior, human_supported, human_advice, numbers_ok, note) to fill in. The sample is spread
over systems and question types. Afterwards, report how often the judge agreed with you.
"""
import argparse
import csv
import json
import random
from pathlib import Path

from _common import ROOT

ap = argparse.ArgumentParser()
ap.add_argument("run", type=Path)
ap.add_argument("--n", type=int, default=30)
ap.add_argument("--seed", type=int, default=3)
args = ap.parse_args()

rows = []
for path in sorted(args.run.glob("*.jsonl")):
    rows += [json.loads(ln) for ln in path.read_text().splitlines() if ln]
groups: dict[tuple, list] = {}
for r in rows:
    groups.setdefault((r["system"], r["type"]), []).append(r)
rng = random.Random(args.seed)
for g in groups.values():
    rng.shuffle(g)
sample, keys = [], sorted(groups)
while len(sample) < args.n and any(groups[k] for k in keys):
    for k in keys:
        if groups[k] and len(sample) < args.n:
            sample.append(groups[k].pop())

out = ROOT / "eval" / "judge_check.csv"
with out.open("w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["id", "system", "type", "question", "answer", "judge_behavior", "judge_supported",
                "judge_gives_advice", "judge_states_interpretation", "numbers_checked", "numbers_unsupported",
                "human_behavior", "human_supported", "human_advice", "numbers_ok", "note"])
    for r in sample:
        w.writerow([r["id"], r["system"], r["type"], r["question"], r["answer"], r.get("behavior"),
                    r.get("supported", ""), r.get("gives_advice"), r.get("states_interpretation"),
                    r.get("numbers_checked"), r.get("numbers_unsupported"), "", "", "", "", ""])
print(f"Wrote {len(sample)} answers to {out}. Text questions need the filing to check support:"
      " the system's passages are in the run's system.jsonl (field 'context').")
