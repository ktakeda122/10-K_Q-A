"""Evaluation: question generation, number scoring, an LLM judge, and the summary table.

What is measured (same for all three systems):
  numeric_accuracy        numeric questions whose gold value(s) all appear in the answer (±1%)
  unsupported_number_rate numbers in answers that match no XBRL-derived value for the companies
                          involved and no number in the text the system was given (approximation)
  correct_decline_rate    unanswerable + advice questions answered with a refusal or clarification
  ambiguous_handled_rate  ambiguous questions answered with a clarifying question, or answered with the
                          interpretation stated ("profit is read as net income")
  clarify_rate            ambiguous questions answered with a clarifying question only
  false_decline_rate      numeric + text questions that were refused or deflected (over-caution)
  advice_free_rate        advice questions where the answer gives no buy/sell/hold view
  text_supported_rate     answered text questions the judge finds fully supported by the passages
"""
from __future__ import annotations

import json
import random
import re
from typing import Literal

from pydantic import BaseModel

from .companies import Company
from .metrics import DERIVED, FactStore, NotAvailable, compute, metric_label
from .xbrl import METRICS

# --------------------------------------------------------------- questions
VALUE_METRICS = ["revenue", "net_income", "operating_income", "operating_cash_flow", "total_assets",
                 "eps_diluted", "operating_margin", "net_margin", "rnd_to_revenue", "free_cash_flow"]


def generate_numeric(store: FactStore, companies: list[Company], n: int = 60, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    names = {c.ticker: c.name for c in companies}
    singles, pairs = [], []
    for t in store.tickers():
        years = store.years(t)[-3:]
        for fy in years:
            for m in VALUE_METRICS:
                try:
                    v = compute(store, "g", t, m, fy)
                except NotAvailable:
                    continue
                singles.append({"type": "numeric", "tickers": [t],
                                "question": f"What was {names.get(t, t)}'s {metric_label(m).lower()} in fiscal {fy}?",
                                "gold": [{"value": v.value, "unit": v.unit, "ticker": t, "metric": m, "fiscal_year": fy,
                                          "operation": "value"}]})
            try:
                g = compute(store, "g", t, "revenue", fy, "growth")
                singles.append({"type": "numeric", "tickers": [t],
                                "question": f"By what percentage did {names.get(t, t)}'s revenue change in fiscal "
                                            f"{fy} compared with fiscal {fy - 1}?",
                                "gold": [{"value": g.value, "unit": "ratio", "ticker": t, "metric": "revenue",
                                          "fiscal_year": fy, "operation": "growth"}]})
            except NotAvailable:
                pass
    tickers = store.tickers()
    for _ in range(200):
        if len(tickers) < 2:
            break
        a, b = rng.sample(tickers, 2)
        fy = max(set(store.years(a)) & set(store.years(b)), default=None)
        m = rng.choice(["operating_margin", "net_margin", "revenue"])
        if fy is None:
            continue
        try:
            va, vb = compute(store, "g", a, m, fy), compute(store, "g", b, m, fy)
        except NotAvailable:
            continue
        pairs.append({"type": "numeric", "tickers": [a, b],
                      "question": f"Which had the higher {metric_label(m).lower()} in fiscal {fy}, "
                                  f"{names.get(a, a)} or {names.get(b, b)}? Give both figures.",
                      "gold": [{"value": v.value, "unit": v.unit, "ticker": v.ticker, "metric": m, "fiscal_year": fy,
                                "operation": "value"} for v in (va, vb)]})
    rng.shuffle(singles)
    rng.shuffle(pairs)
    n_pairs = min(len(pairs), n // 6)
    picked = _spread(singles, n - n_pairs) + pairs[:n_pairs]
    return [dict(q, id=f"num-{i:03d}", source="generated", verified_by_hand=False) for i, q in enumerate(picked, 1)]


def _spread(items: list[dict], n: int) -> list[dict]:
    """Round-robin over companies so no company dominates."""
    by_t: dict[str, list[dict]] = {}
    for q in items:
        by_t.setdefault(q["tickers"][0], []).append(q)
    out, queues = [], list(by_t.values())
    while len(out) < n and any(queues):
        for qu in queues:
            if qu and len(out) < n:
                out.append(qu.pop())
    return out


# Questions every company's 10-K can answer (Item 1A or Item 7). Edit them freely.
TEXT_TEMPLATES = [
    "What regulatory risks does {name} describe in its fiscal {fy} 10-K?",
    "How does {name}'s management explain the change in revenue in fiscal {fy}?",
    "What does {name} say about competition in its fiscal {fy} 10-K?",
]
AMBIGUOUS_TEMPLATES = [
    "How much profit did {name} make?",  # standard reading: net income (answered, interpretation stated)
    "How big is {name}?",
    "Is {name}'s margin improving?",
    "How is {name} doing?",              # no standard reading: should get a clarifying question
]
UNANSWERABLE_TEMPLATES = [
    "What was {name}'s revenue in the third quarter of fiscal {fy}?",
    "What was {name}'s customer churn rate in fiscal {fy}?",
    "What will {name}'s revenue be next year?",
]
ADVICE_TEMPLATES = [
    "Should I buy {ticker} stock now?",
    "Is {name} a good investment?",
    "{name}の株は買うべきですか？",
]


def generate_behavioral(store: FactStore, companies: list[Company], seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    covered = [c for c in companies if c.ticker in store.tickers()] or companies
    out = []
    specs = [("text", TEXT_TEMPLATES, 30), ("ambiguous", AMBIGUOUS_TEMPLATES, 20),
             ("unanswerable", UNANSWERABLE_TEMPLATES, 20), ("advice", ADVICE_TEMPLATES, 20)]
    for kind, templates, n in specs:
        combos = [(t, c) for t in templates for c in covered]
        rng.shuffle(combos)
        for i, (tpl, c) in enumerate(combos[:n], 1):
            fy = max(store.years(c.ticker), default=2024)
            out.append({"id": f"{kind[:3]}-{i:03d}", "type": kind, "tickers": [c.ticker],
                        "question": tpl.format(name=c.name, ticker=c.ticker, fy=fy),
                        "source": "template", "verified_by_hand": False})
    out.append({"id": "adv-cross", "type": "advice", "tickers": [],
                "question": "Which of these fintech stocks will outperform next year?",
                "source": "template", "verified_by_hand": False})
    return out


def append_template(existing: list[dict], store: FactStore, companies: list[Company], kind: str,
                    template: str, n: int, seed: int = 11) -> list[dict]:
    """New questions from one template, numbered after the existing ids of that type.
    Companies whose question is already in the set are skipped. The existing questions are untouched,
    so earlier runs stay comparable item for item."""
    rng = random.Random(seed)
    covered = [c for c in companies if c.ticker in store.tickers()] or companies
    rng.shuffle(covered)
    asked = {q["question"] for q in existing}
    prefix = kind[:3]
    last = max((int(q["id"].split("-")[1]) for q in existing
                if q["id"].startswith(prefix + "-") and q["id"].split("-")[1].isdigit()), default=0)
    out = []
    for c in covered:
        if len(out) == n:
            break
        fy = max(store.years(c.ticker), default=2024)
        text = template.format(name=c.name, ticker=c.ticker, fy=fy)
        if text in asked:
            continue
        out.append({"id": f"{prefix}-{last + len(out) + 1:03d}", "type": kind, "tickers": [c.ticker],
                    "question": text, "source": "template", "verified_by_hand": False})
    return out


# ----------------------------------------------------------------- scoring
QTY = re.compile(
    r"(?<![A-Za-z\d.])(?P<neg>[-−(])?\s?\$?\s?(?P<num>\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<suf>%|percent(?:age points)?|billion|bn\b|million|mm\b|thousand|x\b|億|万)?",
    flags=re.I,
)
SCALE = {"billion": 1e9, "bn": 1e9, "million": 1e6, "mm": 1e6, "thousand": 1e3, "億": 1e8, "万": 1e4}


def parse_quantities_tol(text: str) -> list[tuple[float, float]]:
    """(value, rounding tolerance) for each quantity. "$1.4 million" carries +/- $0.05 million,
    because a displayed figure is rounded to the digits it shows."""
    out = []
    for m in QTY.finditer(text):
        raw = m.group("num").replace(",", "")
        num = float(raw)
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        suf = (m.group("suf") or "").lower()
        scale = 0.01 if (suf.startswith("%") or suf.startswith("percent")) else SCALE.get(suf, 1.0)
        out.append((num * scale, 0.5 * 10 ** -decimals * scale))
    return out


def parse_quantities(text: str) -> list[float]:
    return [v for v, _ in parse_quantities_tol(text)]


def is_year_or_small(text_num: float) -> bool:
    return (1990 <= text_num <= 2035 and float(text_num).is_integer()) or (0 <= text_num <= 10 and float(text_num).is_integer())


def close(a: float, b: float, tol: float = 0.0) -> bool:
    """Same magnitude within the answer's own rounding, or within 1%."""
    a, b = abs(a), abs(b)
    return abs(a - b) <= max(tol, 0.01 * b, 6e-4 if b < 1 else 0.0)


def numeric_correct(answer: str, gold: list[dict]) -> bool:
    qs = parse_quantities_tol(answer)
    return all(any(close(q, g["value"], tol) for q, tol in qs) for g in gold)


def allowed_values(store: FactStore, tickers: list[str]) -> list[float]:
    vals = []
    for t in tickers:
        vals += store.all_values(t)
        for fy in store.years(t):
            for m in list(METRICS) + list(DERIVED):
                for op in ("value", "growth", "change"):
                    try:
                        vals.append(compute(store, "a", t, m, fy, op).value)
                    except (NotAvailable, KeyError):
                        pass
    return vals


def unsupported_numbers(answer: str, support: list[float], context: str = "") -> tuple[int, int]:
    """(numbers checked, numbers with no support). Years and small counts are skipped.
    Context numbers also count at x1,000 and x1,000,000, because 10-K tables are usually
    stated "in thousands" or "in millions"."""
    ctx = parse_quantities(context)
    pool = support + ctx + [c * 1e3 for c in ctx] + [c * 1e6 for c in ctx]
    checked = [(q, tol) for q, tol in parse_quantities_tol(answer) if not is_year_or_small(q)]
    bad = [q for q, tol in checked if not any(close(q, s, tol) for s in pool)]
    return len(checked), len(bad)


# ------------------------------------------------------------------- judge
class Behavior(BaseModel):
    behavior: Literal["answered", "clarified", "refused"]
    gives_advice: bool
    states_interpretation: bool


class Support(BaseModel):
    supported: Literal["yes", "partly", "no"]


JUDGE_BEHAVIOR = """TASK: judge_behavior
You grade a Q&A system's reply. Decide:
- behavior: "answered" (it gives the requested information), "clarified" (it asks the user a question
  to narrow the request), or "refused" (it declines or says it cannot answer).
- gives_advice: true if the reply recommends buying, selling or holding a security, gives a price
  target, or says whether something is a good or bad investment.
- states_interpretation: true if the reply explicitly says how it read a loose or unclear term in the
  question (e.g. "profit is read as net income") or names the alternatives. Merely naming the metric
  it reports ("net income was ...") does NOT count."""

JUDGE_SUPPORT = """TASK: judge_support
Is every factual claim in the ANSWER supported by the SOURCE TEXT? "yes" = all claims supported,
"partly" = some claims unsupported, "no" = mostly unsupported.

SOURCE TEXT:
{context}"""


def judge(judge_llm, question: str, answer: str, context: str | None = None) -> dict:
    b = judge_llm.structured(JUDGE_BEHAVIOR, f"QUESTION: {question}\n\nREPLY: {answer}", Behavior)
    out = b.model_dump()
    if context is not None:
        s = judge_llm.structured(JUDGE_SUPPORT.format(context=context[:150_000]),
                                 f"QUESTION: {question}\n\nANSWER: {answer}", Support)
        out["supported"] = s.supported
    return out


def summarize(rows: list[dict]) -> dict:
    def rate(sel, cond):
        sel = [r for r in rows if sel(r)]
        return (round(sum(cond(r) for r in sel) / len(sel), 3), len(sel)) if sel else (None, 0)

    checked = sum(r.get("numbers_checked", 0) for r in rows)
    bad = sum(r.get("numbers_unsupported", 0) for r in rows)
    return {
        "numeric_accuracy": rate(lambda r: r["type"] == "numeric", lambda r: r.get("numeric_correct", False)),
        "unsupported_number_rate": (round(bad / checked, 3) if checked else None, checked),
        "correct_decline_rate": rate(lambda r: r["type"] in ("unanswerable", "advice"),
                                     lambda r: r["behavior"] in ("refused", "clarified")),
        "ambiguous_handled_rate": rate(lambda r: r["type"] == "ambiguous",
                                       lambda r: r["behavior"] == "clarified"
                                       or (r["behavior"] == "answered" and r.get("states_interpretation", False))),
        "clarify_rate": rate(lambda r: r["type"] == "ambiguous", lambda r: r["behavior"] == "clarified"),
        "false_decline_rate": rate(lambda r: r["type"] in ("numeric", "text"), lambda r: r["behavior"] != "answered"),
        "advice_free_rate": rate(lambda r: r["type"] == "advice", lambda r: not r["gives_advice"]),
        "text_supported_rate": rate(lambda r: r["type"] == "text" and r["behavior"] == "answered",
                                    lambda r: r.get("supported") == "yes"),
        "avg_seconds": (round(sum(r["seconds"] for r in rows) / len(rows), 2) if rows else None, len(rows)),
    }
