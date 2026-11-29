"""Run the evaluation set through the system and the two baselines, then score.

    uv run python scripts/run_eval.py                                # all systems, all questions
    uv run python scripts/run_eval.py --systems system --limit 10    # quick check
    uv run python scripts/run_eval.py --reuse data/results/<run> \\
        --rerun system:text system:unanswerable baseline_b_rag       # pay only for what changed

--reuse takes the answers and judge verdicts of an earlier run and calls the LLMs only for
  (a) questions that are new or whose wording changed, and
  (b) the parts named by --rerun: "<system>" for all its questions, "<system>:<type>" for one type.
Deterministic scores (numbers checked, unsupported numbers, numeric correctness) are always
recomputed with the current code, so a fix to the scoring costs nothing. Use --rerun for every part
whose code, prompts, index or model changed since the reused run; the summary lists what was reused.

Results go to data/results/<timestamp>/: one JSONL per system and summary.md. The judge model is
JUDGE_MODEL (defaults to LLM_MODEL). Questions are run grouped by company, so consecutive calls share
the same filing text at the start of the prompt (cheaper where the provider caches prompts).
"""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from _common import ROOT, companies, settings
from finqa.baselines import BaselineA, BaselineB
from finqa.evaluate import allowed_values, judge, numeric_correct, summarize, unsupported_numbers
from finqa.graph import build_graph, run
from finqa.llm import make_llm
from finqa.metrics import FactStore
from finqa.retrieval import VectorIndex, make_embedder

ALL_SYSTEMS = ["system", "baseline_a_attach", "baseline_b_rag"]
JUDGE_FIELDS = ("behavior", "gives_advice", "states_interpretation", "supported")

ap = argparse.ArgumentParser()
ap.add_argument("--systems", nargs="+", default=ALL_SYSTEMS)
ap.add_argument("--limit", type=int, default=0, help="only the first N questions")
ap.add_argument("--types", nargs="*", help="only these question types")
ap.add_argument("--reuse", type=Path, help="earlier run directory whose answers and verdicts to reuse")
ap.add_argument("--rerun", nargs="*", default=[], help='"<system>" or "<system>:<type>" to recompute')
args = ap.parse_args()

questions = [json.loads(ln) for ln in (ROOT / "eval" / "questions.jsonl").read_text().splitlines() if ln]
if args.types:
    questions = [q for q in questions if q["type"] in args.types]
if args.limit:
    questions = questions[: args.limit]
questions.sort(key=lambda q: (",".join(q.get("tickers", [])), q["type"], q["id"]))  # group by company

store = FactStore.load(settings.facts_dir / "facts.jsonl")
index = VectorIndex.load(settings.index_dir, make_embedder(settings), settings.retrieval)
llm = make_llm(settings)
judge_llm = make_llm(settings, settings.judge_model)
graph = build_graph(llm, store, index, companies)
baseline_a = BaselineA(llm, settings.filings_dir, companies)
systems = {
    "system": lambda q: run(graph, q),
    "baseline_a_attach": baseline_a.answer,
    "baseline_b_rag": BaselineB(llm, index, companies).answer,
}


def load_previous(name: str) -> dict:
    if not args.reuse:
        return {}
    path = args.reuse / f"{name}.jsonl"
    if not path.exists():
        return {}
    return {r["id"]: r for r in map(json.loads, path.read_text().splitlines()) if r}


def must_rerun(name: str, q: dict, prev: dict | None) -> bool:
    if prev is None or prev.get("question") != q["question"]:
        return True
    return name in args.rerun or f"{name}:{q['type']}" in args.rerun


def score(row: dict, q: dict, context: str) -> dict:
    """Deterministic scores, recomputed on every run."""
    checked, bad = unsupported_numbers(row["answer"], allowed_values(store, q.get("tickers", [])), context)
    row.update(numbers_checked=checked, numbers_unsupported=bad)
    if q["type"] == "numeric":
        row["numeric_correct"] = row["behavior"] == "answered" and numeric_correct(row["answer"], q["gold"])
    return row


def usage_delta(before: dict, after: dict) -> dict:
    return {k: after[k] - before.get(k, 0) for k in after}


out_dir = settings.results_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
out_dir.mkdir(parents=True, exist_ok=True)
summaries, notes = {}, []
for name in args.systems:
    previous = load_previous(name)
    rows, reused = [], 0
    u0, j0 = dict(getattr(llm, "usage", {})), dict(getattr(judge_llm, "usage", {}))
    with (out_dir / f"{name}.jsonl").open("w") as fh:
        for i, q in enumerate(questions, 1):
            prev = previous.get(q["id"])
            if not must_rerun(name, q, prev):
                reused += 1
                row = {**q, **{k: prev[k] for k in prev if k not in q}}  # current gold, earlier answer
                # Older runs did not save the context; baseline A's can be rebuilt without an LLM call.
                context = prev.get("context")
                if context is None:
                    context = baseline_a.context_for(q["question"]) if name == "baseline_a_attach" else ""
                row = score(row, q, context)
                tag = "reused"
            else:
                t0 = time.time()
                res = systems[name](q["question"])
                secs = time.time() - t0
                context = res.get("context") or "\n".join(p["text"] for p in res.get("passages", []))
                row = {**q, "system": name, "answer": res["answer"], "seconds": round(secs, 2),
                       **judge(judge_llm, q["question"], res["answer"], context if q["type"] == "text" else None)}
                if name == "system":
                    row.update(kind=res["kind"], used_fallback=res["used_fallback"], trace=res["trace"])
                if name != "baseline_a_attach":  # baseline A's context is rebuilt on reuse
                    row["context"] = context
                row = score(row, q, context)
                tag = "new"
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            rows.append(row)
            print(f"[{name}] {i}/{len(questions)} {q['id']} -> {row['behavior']} ({tag})", flush=True)
    summaries[name] = summarize(rows)
    notes.append(f"- {name}: {len(rows) - reused} run, {reused} reused from "
                 f"{args.reuse.name if args.reuse else '-'}; LLM {usage_delta(u0, getattr(llm, 'usage', {}))}; "
                 f"judge {usage_delta(j0, getattr(judge_llm, 'usage', {}))}")

metrics = list(next(iter(summaries.values())))
lines = ["| metric | " + " | ".join(summaries) + " |", "|---|" + "---|" * len(summaries)]
for m in metrics:
    cells = [f"{summaries[s][m][0]} (n={summaries[s][m][1]})" for s in summaries]
    lines.append(f"| {m} | " + " | ".join(cells) + " |")
report = "\n".join([f"# Evaluation {out_dir.name}", f"Model: {llm.model_name}; judge: {judge_llm.model_name}",
                    f"Questions: {len(questions)}; reran: {' '.join(args.rerun) or '-'}",
                    "Calls and tokens per system:", *notes, "", *lines])
(out_dir / "summary.md").write_text(report + "\n")
print("\n" + report)
