"""Chunk the downloaded 10-K Items and build the FAISS index.

    uv run python scripts/build_index.py

Embeddings come from EMBEDDINGS in .env (local sentence-transformers, or openai).
"""
import json

from _common import settings
from finqa.retrieval import VectorIndex, chunk_section, make_embedder

manifest = [json.loads(ln) for ln in (settings.filings_dir / "manifest.jsonl").read_text().splitlines() if ln]
chunks = []
for m in manifest:
    path = settings.filings_dir / m["ticker"] / f"{m['fiscal_year']}_items.json"
    if not path.exists():
        continue
    for item, text in json.loads(path.read_text()).items():
        chunks += chunk_section(text, ticker=m["ticker"], fiscal_year=m["fiscal_year"], item=item,
                                accn=m["accn"], filed=m["filed"], url=m["url"])
print(f"{len(chunks)} chunks from {len(manifest)} filings; embedding with {settings.embeddings} ...")
index = VectorIndex.build(chunks, make_embedder(settings))
index.save(settings.index_dir)
print(f"Saved the index to {settings.index_dir}")
