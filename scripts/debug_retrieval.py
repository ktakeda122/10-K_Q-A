"""Compare what vector and hybrid retrieval return for some evaluation questions. No LLM calls.

    uv run python scripts/debug_retrieval.py tex-022 tex-027
    uv run python scripts/debug_retrieval.py --question "What does Enova say about competition?" --tickers ENVA

For each question: how many of the searched chunks contain each query word, then the top
passages (fiscal year, Item, opening words) under each mode, with the filters the system uses.
"""
import argparse
import json

from _common import ROOT, companies, settings
from finqa.baselines import mentioned_years
from finqa.graph import TEXT_ITEMS
from finqa.retrieval import VectorIndex, make_embedder

ap = argparse.ArgumentParser()
ap.add_argument("ids", nargs="*", help="question ids from eval/questions.jsonl")
ap.add_argument("--question")
ap.add_argument("--tickers", nargs="*", default=[])
ap.add_argument("-k", type=int, default=8)
args = ap.parse_args()

questions = {q["id"]: q for q in map(json.loads, (ROOT / "eval" / "questions.jsonl").read_text().splitlines()) if q}
todo = [questions[i] for i in args.ids]
if args.question:
    todo.append({"id": "ad-hoc", "question": args.question, "tickers": args.tickers})

index = VectorIndex.load(settings.index_dir, make_embedder(settings), "vector")
index.set_company_names(companies)
for q in todo:
    print("=" * 90)
    print(q["id"], q.get("tickers"), q["question"])
    filters = dict(tickers=q.get("tickers") or None, years=mentioned_years(q["question"]) or None, items=TEXT_ITEMS)
    n, df = index.keyword_doc_freq(q["question"], **filters)
    print(f"  chunks searched: {n}; chunks containing each keyword (name and year words dropped, synonyms added): {df}")
    for mode in ("vector", "keyword", "hybrid"):
        index.mode = mode
        hits = index.search(q["question"], k=args.k, **filters)
        print(f"  --- {mode}")
        for c, s in hits:
            print(f"  {s:7.4f} FY{c.fiscal_year} Item {c.item:2}: {c.text[:110]!r}")
