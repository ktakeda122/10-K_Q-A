"""The two comparison systems in the evaluation plan.

Baseline A ("attach and ask"): the filing text goes straight to the LLM, like
attaching a 10-K to a chat. Baseline B ("RAG only"): retrieved passages from
the same FAISS index, but no XBRL calculation, no checker, no refusal rules.
Both use a plain prompt on purpose: they stand for "just ask the model".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .companies import Company
from .retrieval import VectorIndex

PLAIN_SYSTEM = (
    "You are a helpful financial analysis assistant. Answer the user's question about the company "
    "using the SEC 10-K text provided.\n\n{context}"
)


def mentioned_tickers(question: str, companies: list[Company]) -> list[str]:
    found = []
    for c in companies:
        first_word = re.escape(c.name.split()[0])
        if re.search(rf"\b{re.escape(c.ticker)}\b", question) or re.search(rf"\b{first_word}\b", question, re.I):
            found.append(c.ticker)
    return found


def mentioned_years(question: str) -> list[int]:
    return [int(y) for y in re.findall(r"\b(20[0-3]\d)\b", question)]


class BaselineA:
    name = "baseline_a_attach"

    def __init__(self, llm, filings_dir: Path, companies: list[Company], max_chars: int = 120_000):
        self.llm, self.filings_dir, self.companies, self.max_chars = llm, filings_dir, companies, max_chars

    def _filing_text(self, ticker: str, years: list[int]) -> str:
        files = sorted((self.filings_dir / ticker).glob("*_items.json"))
        if not files:
            return ""
        pick = [f for f in files if int(f.name[:4]) in years] or [files[-1]]
        items = json.loads(pick[-1].read_text())
        # Financial statements first, then MD&A, then risk factors: the most useful parts survive truncation.
        return "\n\n".join(items.get(k, "") for k in ("8", "7", "1A"))

    def context_for(self, question: str) -> str:
        """The filing text attached for a question. Deterministic, no LLM call."""
        tickers = mentioned_tickers(question, self.companies)
        years = mentioned_years(question)
        budget = self.max_chars // max(1, len(tickers))
        return "\n\n".join(f"=== {t} 10-K ===\n{self._filing_text(t, years)[:budget]}" for t in tickers)

    def answer(self, question: str) -> dict:
        tickers = mentioned_tickers(question, self.companies)
        context = self.context_for(question)
        text = self.llm.chat(PLAIN_SYSTEM.format(context=context or "(no filing found)"), question)
        return {"question": question, "answer": text, "context": context, "tickers": tickers}


class BaselineB:
    name = "baseline_b_rag"

    def __init__(self, llm, index: VectorIndex, companies: list[Company], k: int = 8):
        self.llm, self.index, self.companies, self.k = llm, index, companies, k
        index.set_company_names(companies)

    def answer(self, question: str) -> dict:
        tickers = mentioned_tickers(question, self.companies)
        hits = self.index.search(question, k=self.k, tickers=tickers or None,
                                 years=mentioned_years(question) or None)
        if not hits:
            hits = self.index.search(question, k=self.k, tickers=tickers or None)
        context = "\n\n".join(
            f"--- {c.ticker} 10-K fiscal {c.fiscal_year}, Item {c.item} ---\n{c.text}" for c, _ in hits
        )
        text = self.llm.chat(PLAIN_SYSTEM.format(context=context or "(no passages found)"), question)
        return {"question": question, "answer": text, "context": context, "tickers": tickers}
