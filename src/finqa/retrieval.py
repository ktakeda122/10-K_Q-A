"""Chunking, embeddings and a FAISS index that can be narrowed to companies, years and Items."""
from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from itertools import zip_longest
from dataclasses import asdict, dataclass
from pathlib import Path

import faiss
import numpy as np

CHUNK_WORDS = 380  # about 500 tokens of English filing text
OVERLAP_WORDS = 60


@dataclass
class Chunk:
    chunk_id: str  # e.g. PAYS-2024-7-03
    ticker: str
    fiscal_year: int
    item: str
    accn: str
    filed: str
    url: str
    text: str

    def to_dict(self) -> dict:
        return asdict(self)


def chunk_section(text: str, *, ticker: str, fiscal_year: int, item: str, accn: str,
                  filed: str, url: str) -> list[Chunk]:
    words = text.split()
    chunks, start, n = [], 0, 0
    while start < len(words):
        piece = " ".join(words[start: start + CHUNK_WORDS])
        chunks.append(Chunk(f"{ticker}-{fiscal_year}-{item}-{n:02d}", ticker, fiscal_year, item,
                            accn, filed, url, piece))
        n += 1
        if start + CHUNK_WORDS >= len(words):
            break
        start += CHUNK_WORDS - OVERLAP_WORDS
    return chunks


# ---------------------------------------------------------------- embeddings
class Embedder:
    name = "base"

    def embed(self, texts: list[str]) -> np.ndarray:
        raise NotImplementedError

    @staticmethod
    def _normalize(x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype="float32")
        norms = np.linalg.norm(x, axis=1, keepdims=True)
        return x / np.maximum(norms, 1e-12)


class LocalEmbedder(Embedder):
    """sentence-transformers on this machine: free, no API calls."""

    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # optional extra: uv sync --extra local

        self.name = model_name
        self.model = SentenceTransformer(model_name)

    def embed(self, texts: list[str]) -> np.ndarray:
        return self._normalize(self.model.encode(texts, batch_size=64, show_progress_bar=len(texts) > 200))


class OpenAIEmbedder(Embedder):
    def __init__(self, model_name: str, api_key: str):
        from langchain_openai import OpenAIEmbeddings

        self.name = model_name
        self.client = OpenAIEmbeddings(model=model_name, api_key=api_key)

    def embed(self, texts: list[str]) -> np.ndarray:
        out = []
        for i in range(0, len(texts), 256):
            out.extend(self.client.embed_documents(texts[i: i + 256]))
        return self._normalize(np.array(out))


class HashEmbedder(Embedder):
    """Bag-of-words hashing. Only for tests and offline smoke runs: no semantics."""

    name = "hash-384"

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), 384), dtype="float32")
        for i, t in enumerate(texts):
            for w in re.findall(r"[a-z0-9]+", t.lower()):
                h = int(hashlib.md5(w.encode()).hexdigest(), 16)
                out[i, h % 384] += 1.0
        return self._normalize(out)


def make_embedder(settings) -> Embedder:
    if settings.embeddings == "openai":
        return OpenAIEmbedder(settings.openai_embedding_model, settings.openai_api_key)
    if settings.embeddings == "hash":
        return HashEmbedder()
    return LocalEmbedder(settings.local_embedding_model)


# ---------------------------------------------------------------- keywords
WORD = re.compile(r"[a-z0-9]+")
STOPWORDS = set("""a an and are as at be by does do did for from has have how in is it its of on or our say says
the their this that to was were what which with about fiscal 10 k
management explain explains describe describes discuss discusses mention mentions""".split())
# Question words that rarely appear in the passage that answers them: "the change in revenue" is
# written "revenue increased"; "competition" is often "we compete with" or "our competitors".
EXPANSIONS = {
    "change": ["increase", "decrease", "grew", "growth", "decline", "rose", "fell"],
    "changed": ["increased", "decreased", "grew", "declined"],
    "competition": ["compete", "competitor"],
}


def stem(w: str) -> str:
    """A deliberately small stemmer: increase/increased/increases/increasing -> increas."""
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    if len(w) > 6 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 5 and w.endswith("ed"):
        w = w[:-2]
    if len(w) > 4 and w.endswith("e"):
        w = w[:-1]
    return w


def keyword_tokens(text: str, expand: bool = False) -> list[str]:
    out = []
    for w in WORD.findall(text.lower()):
        if w in STOPWORDS or len(w) < 2:
            continue
        out.append(stem(w))
        if expand:
            out += [stem(x) for x in EXPANSIONS.get(w, [])]
    return out


class BM25:
    """Okapi BM25. It reads every word of a chunk, while small embedding models truncate long
    chunks (all-MiniLM-L6-v2 stops at 256 word pieces).

    IDF is computed over the chunks being searched (one company and year, say), not the whole
    collection: inside Enova's 10-K, "Enova" and "2025" are in almost every chunk and should count
    for little, while "competition" is rare there and should decide the ranking."""

    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tf = [Counter(keyword_tokens(t)) for t in texts]
        self.len = [sum(c.values()) for c in self.tf]

    def scores(self, query: str, ids: list[int], drop: set[str] = frozenset()) -> list[float]:
        terms = set(keyword_tokens(query, expand=True)) - drop
        n = len(ids)
        avg = sum(self.len[i] for i in ids) / max(1, n)
        idf = {}
        for w in terms:
            d = sum(1 for i in ids if w in self.tf[i])
            idf[w] = math.log(1 + (n - d + 0.5) / (d + 0.5)) if d else 0.0
        out = []
        for i in ids:
            tf, dl, s = self.tf[i], self.len[i], 0.0
            for w in terms:
                f = tf.get(w)
                if f:
                    s += idf[w] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / avg))
            out.append(s)
        return out

    def doc_freq(self, query: str, ids: list[int], drop: set[str] = frozenset()) -> dict[str, int]:
        terms = [w for w in dict.fromkeys(keyword_tokens(query, expand=True)) if w not in drop]
        return {w: sum(1 for i in ids if w in self.tf[i]) for w in terms}


# --------------------------------------------------------------------- index
class VectorIndex:
    """mode "vector": embeddings only. "keyword": BM25 only. "hybrid": the k vector passages plus up
    to k // 2 keyword passages that vector search did not return, placed in turn. So hybrid returns
    a superset of vector search (up to 1.5 k passages). Two earlier designs lost passages; see
    docs/experiment_log.md (RRF, then half-and-half). Hybrid scores are 1/rank."""

    def __init__(self, index: faiss.Index, chunks: list[Chunk], embedder: Embedder, mode: str = "hybrid"):
        if mode not in ("vector", "keyword", "hybrid"):
            raise ValueError(f"RETRIEVAL must be vector, keyword or hybrid, not {mode!r}.")
        self.index = index
        self.chunks = chunks
        self.embedder = embedder
        self.mode = mode
        self._bm25: BM25 | None = None
        self.name_terms: dict[str, set[str]] = {}

    def set_company_names(self, companies) -> None:
        """Words of each company's name and its ticker. When a search is already limited to some
        companies, these words say nothing about which passage answers, so the keyword search drops
        them (otherwise executive bios full of "Enova International" win)."""
        self.name_terms = {c.ticker: {stem(w) for w in WORD.findall(f"{c.name} {c.ticker}".lower())}
                           for c in companies}

    def _drop_terms(self, tickers, years) -> set[str]:
        drop: set[str] = set()
        for t in tickers or []:
            drop |= self.name_terms.get(t, {t.lower()})
        drop |= {str(y) for y in years or []}
        return drop

    @classmethod
    def build(cls, chunks: list[Chunk], embedder: Embedder, mode: str = "hybrid") -> "VectorIndex":
        vecs = embedder.embed([c.text for c in chunks])
        index = faiss.IndexFlatIP(vecs.shape[1])  # inner product on unit vectors = cosine
        index.add(vecs)
        return cls(index, chunks, embedder, mode)

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self.index, str(directory / "faiss.index"))
        with (directory / "chunks.jsonl").open("w") as fh:
            for c in self.chunks:
                fh.write(json.dumps(c.to_dict()) + "\n")
        (directory / "meta.json").write_text(json.dumps({"embedder": self.embedder.name, "n": len(self.chunks)}))

    @classmethod
    def load(cls, directory: Path, embedder: Embedder, mode: str = "hybrid") -> "VectorIndex":
        meta = json.loads((directory / "meta.json").read_text())
        if meta["embedder"] != embedder.name:
            raise ValueError(
                f"The index was built with {meta['embedder']} but EMBEDDINGS gives {embedder.name}. "
                "Rebuild it with scripts/build_index.py or change EMBEDDINGS."
            )
        index = faiss.read_index(str(directory / "faiss.index"))
        chunks = [Chunk(**json.loads(ln)) for ln in (directory / "chunks.jsonl").read_text().splitlines() if ln]
        return cls(index, chunks, embedder, mode)

    def search(self, query: str, k: int = 6, tickers: list[str] | None = None,
               years: list[int] | None = None, items: list[str] | None = None) -> list[tuple[Chunk, float]]:
        allowed = [
            i for i, c in enumerate(self.chunks)
            if (not tickers or c.ticker in tickers)
            and (not years or c.fiscal_year in years)
            and (not items or c.item in items)
        ]
        if not allowed:
            return []
        q = self.embedder.embed([query])
        params = faiss.SearchParameters(sel=faiss.IDSelectorBatch(np.array(allowed, dtype="int64")))
        if self.mode == "vector":
            scores, ids = self.index.search(q, min(k, len(allowed)), params=params)
            return [(self.chunks[i], float(s)) for s, i in zip(scores[0], ids[0]) if i >= 0]

        if self._bm25 is None:
            self._bm25 = BM25([c.text for c in self.chunks])
        kw = self._bm25.scores(query, allowed, self._drop_terms(tickers, years))
        keyword_rank = [allowed[j] for j in sorted(range(len(allowed)), key=lambda j: -kw[j]) if kw[j] > 0][:k]
        if self.mode == "keyword":
            return [(self.chunks[i], round(kw[allowed.index(i)], 3)) for i in keyword_rank]
        _, ids = self.index.search(q, min(k, len(allowed)), params=params)
        vector_rank = [int(i) for i in ids[0] if i >= 0]
        # All k vector passages are kept, so hybrid never loses a passage vector search found;
        # up to k // 2 keyword passages are added, placed in turn with the vector ones.
        extra = [i for i in keyword_rank if i not in vector_rank][: k // 2]
        picked = [i for pair in zip_longest(vector_rank, extra) for i in pair if i is not None]
        return [(self.chunks[i], round(1 / (r + 1), 3)) for r, i in enumerate(picked)]

    def keyword_doc_freq(self, query: str, tickers=None, years=None, items=None) -> tuple[int, dict[str, int]]:
        """How many of the searched chunks contain each query word (for debugging)."""
        allowed = [i for i, c in enumerate(self.chunks)
                   if (not tickers or c.ticker in tickers) and (not years or c.fiscal_year in years)
                   and (not items or c.item in items)]
        if self._bm25 is None:
            self._bm25 = BM25([c.text for c in self.chunks])
        return len(allowed), self._bm25.doc_freq(query, allowed, self._drop_terms(tickers, years))
