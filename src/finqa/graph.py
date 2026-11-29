"""The LangGraph pipeline.

    classify ─┬─ numeric ─> plan ─> compute ─> write_numeric ─> check_numeric ─> finalize
              │                                     ^               │ rejected (retry)
              │                                     └───────────────┘
              ├─ text ────> retrieve ─> write_text ─> check_text ─> finalize   (same retry loop)
              ├─ ambiguous ───────────> clarify ─────────────────> finalize
              └─ out_of_scope ────────> refuse ──────────────────> finalize

Numbers never come from the LLM: `compute` calculates them from XBRL facts and
`check_numeric` rejects any number the LLM typed itself.
"""
from __future__ import annotations

import operator
import re
from typing import Annotated, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from . import prompts
from .checker import check_numeric_draft, check_text_draft, render_numeric
from .companies import Company
from .metrics import DERIVED, FactStore, NotAvailable, Value, all_metric_names, compute
from .retrieval import VectorIndex
from .xbrl import METRICS

ADVICE_QUESTION = re.compile(
    r"\b(should i (buy|sell|hold|invest|short)|buy or sell|(good|bad|great) (investment|buy|stock to)|"
    r"worth (buying|investing)|price target|undervalued|overvalued|recommend(ed)? (buying|selling|the stock))\b"
    r"|買うべき|売るべき|買い時|売り時|投資すべき|おすすめの銘柄|割安|割高",
    flags=re.I,
)
RECENT = re.compile(r"\b(most recent|latest|current|this year's|last year's)\b|最新|直近", flags=re.I)
TEXT_ITEMS = ["1", "1A", "7"]  # narrative Items searched for text questions
ITEM_NAMES = {"1": "Item 1, Business", "1A": "Item 1A, Risk Factors", "7": "Item 7, MD&A", "8": "Item 8, Financial Statements"}


# ------------------------------------------------------------------ schemas
class Route(BaseModel):
    category: Literal["numeric", "text", "ambiguous", "out_of_scope"]
    tickers: list[str] = Field(default_factory=list)
    fiscal_years: list[int] = Field(default_factory=list)
    clarifying_question: str | None = None
    reason: str | None = None


class CalcRequest(BaseModel):
    ticker: str
    metric: str
    fiscal_year: int | None = None
    operation: Literal["value", "growth", "change"] = "value"


class Plan(BaseModel):
    requests: list[CalcRequest] = Field(default_factory=list)
    clarifying_question: str | None = None
    interpretation: str | None = None  # how a loose word was read; printed before the answer


class State(TypedDict, total=False):
    question: str
    route: str
    reason: str
    tickers: list[str]
    fiscal_years: list[int]
    clarifying_question: str
    requests: list[dict]
    notes: list[str]
    interpretation: str
    values: list[dict]
    failures: list[str]
    passages: list[dict]
    draft: str
    check_errors: list[str]
    attempts: int
    kind: str  # answer | clarify | refuse
    answer: str
    used_fallback: bool
    trace: Annotated[list[dict], operator.add]


def build_graph(llm, store: FactStore, index: VectorIndex | None, companies: list[Company],
                max_revisions: int = 2):
    by_ticker = {c.ticker: c for c in companies}
    if index is not None:
        index.set_company_names(companies)
    covered = [c for c in companies if c.ticker in store.tickers()] or companies
    protected = [c.name for c in companies] + [c.ticker for c in companies]
    company_lines = "\n".join(f"- {c.ticker}: {c.name} ({c.segment})" for c in covered)
    metric_lines = "\n".join(
        [f"- {m.name}: {m.label}" for m in METRICS.values()]
        + [f"- {d.name}: {d.label} = {d.formula}" for d in DERIVED.values()]
    )

    # ----------------------------------------------------------- nodes
    def classify(state: State) -> State:
        q = state["question"]
        if ADVICE_QUESTION.search(q):
            return {"route": "out_of_scope", "reason": "advice",
                    "trace": [{"step": "classify", "rule": "advice pattern", "route": "out_of_scope"}]}
        r = llm.structured(prompts.CLASSIFY.format(companies=company_lines), q, Route)
        tickers = [t.upper() for t in r.tickers if t.upper() in by_ticker]
        route = r.category
        if route == "text" and not tickers:
            route, r.clarifying_question = "ambiguous", "Which company's filing should I look in?"
        return {
            "route": route, "reason": r.reason or "", "tickers": tickers, "fiscal_years": r.fiscal_years,
            "clarifying_question": r.clarifying_question or "",
            "trace": [{"step": "classify", "route": route, "tickers": tickers, "fiscal_years": r.fiscal_years,
                       "reason": r.reason}],
        }

    def plan(state: State) -> State:
        coverage = "\n".join(
            f"- {c.ticker} ({c.name}): fiscal years {store.years(c.ticker)}" for c in covered
        )
        p = llm.structured(prompts.PLAN_NUMERIC.format(coverage=coverage, metrics=metric_lines),
                           state["question"], Plan)
        trace = {"step": "plan", "requests": [r.model_dump() for r in p.requests],
                 "clarifying_question": p.clarifying_question}
        if p.clarifying_question or not p.requests:
            return {"route": "ambiguous",
                    "clarifying_question": p.clarifying_question
                    or "Which metric and company do you mean?", "trace": [trace]}
        notes, reqs, failures = [], [], []
        for r in p.requests:
            t = r.ticker.upper()
            if t not in by_ticker:
                failures.append(f"{r.ticker} is not one of the covered companies.")
                continue
            if r.metric not in all_metric_names():
                failures.append(f"{r.metric} is not a supported metric.")
                continue
            fy = r.fiscal_year
            if fy is None:
                years = store.years(t)
                if not years:
                    failures.append(f"No XBRL data is loaded for {t}.")
                    continue
                fy = max(years)
                notes.append(f"No year was given, so the latest fiscal year with data ({fy}) is used for {t}.")
            reqs.append({"ticker": t, "metric": r.metric, "fiscal_year": fy, "operation": r.operation})
        trace["notes"] = sorted(set(notes))
        interp = (p.interpretation or "").strip()
        if re.search(r"\d", interp):  # the interpretation must not carry numbers past the checker
            interp = ""
        trace["interpretation"] = interp
        return {"requests": reqs, "notes": sorted(set(notes)), "failures": failures, "interpretation": interp,
                "trace": [trace]}

    def compute_values(state: State) -> State:
        values, failures = [], list(state.get("failures", []))
        for i, r in enumerate(state.get("requests", []), start=1):
            try:
                v = compute(store, f"v{i}", r["ticker"], r["metric"], r["fiscal_year"], r["operation"])
                values.append(v.to_dict())
            except NotAvailable as err:
                failures.append(str(err))
        return {"values": values, "failures": failures, "attempts": 0,
                "trace": [{"step": "compute", "values": [{k: v[k] for k in ("id", "ticker", "label",
                           "fiscal_year", "display", "formula")} for v in values], "failures": failures}]}

    def write_numeric(state: State) -> State:
        table = "\n".join(
            f"{{{v['id']}}} | {v['ticker']} | {v['label']} | fiscal {v['fiscal_year']} | display: {v['display']}"
            + (" | NEGATIVE" if v["value"] < 0 else "")
            for v in state["values"]
        )
        notes = state.get("notes", []) + [f"Not available: {f}" for f in state.get("failures", [])]
        if state.get("interpretation"):
            notes.append(f"Interpretation (already shown to the reader): {state['interpretation']}")
        system = prompts.WRITE_NUMERIC.format(values=table, notes="\n".join(notes))
        user = state["question"]
        if state.get("check_errors"):
            user = state["question"] + "\n\n" + prompts.REVISE.format(
                errors="\n".join(state["check_errors"]), draft=state["draft"])
        draft = llm.chat(system, user).strip()
        return {"draft": draft, "attempts": state.get("attempts", 0) + 1,
                "trace": [{"step": "write_numeric", "attempt": state.get("attempts", 0) + 1, "draft": draft}]}

    def check_numeric(state: State) -> State:
        values = state["values"]
        years = {v["fiscal_year"] for v in values} | {
            v["fiscal_year"] - 1 for v in values if v["operation"] != "value"}
        res = check_numeric_draft(state["draft"], {v["id"] for v in values}, years, protected)
        out: State = {"check_errors": res.errors,
                      "trace": [{"step": "check_numeric", "ok": res.ok, "errors": res.errors}]}
        lead = (state.get("interpretation", "") + " ") if state.get("interpretation") else ""
        if res.ok:
            out.update(kind="answer",
                       answer=lead + render_numeric(state["draft"], {v["id"]: v["display"] for v in values}),
                       used_fallback=False)
        elif state["attempts"] > max_revisions:
            out.update(kind="answer", answer=lead + _template_answer(values, state.get("notes", []),
                                                                     state.get("failures", [])),
                       used_fallback=True)
        return out

    def retrieve(state: State) -> State:
        if index is None:
            return {"route": "out_of_scope", "reason": "The filing text index has not been built yet.",
                    "trace": [{"step": "retrieve", "hits": 0}]}
        years = state.get("fiscal_years") or None
        if not years and RECENT.search(state["question"]):
            # "most recent 10-K": search only each company's latest indexed filing
            years = sorted({max((c.fiscal_year for c in index.chunks if c.ticker == t), default=0)
                            for t in state["tickers"]} - {0}) or None
        hits = index.search(state["question"], k=8, tickers=state["tickers"], years=years, items=TEXT_ITEMS)
        if not hits and years:
            hits = index.search(state["question"], k=8, tickers=state["tickers"], items=TEXT_ITEMS)
        passages = [
            {"cid": f"C{i}", "score": round(s, 3), **c.to_dict()} for i, (c, s) in enumerate(hits, start=1)
        ]
        out: State = {"passages": passages, "attempts": 0,
                      "trace": [{"step": "retrieve", "hits": [(p["cid"], p["chunk_id"], p["score"]) for p in passages]}]}
        if not passages:
            out.update(route="out_of_scope", reason="No filing passages were found for that company and year.")
        return out

    def write_text(state: State) -> State:
        block = "\n\n".join(
            f"[{p['cid']}] {p['ticker']} 10-K, fiscal {p['fiscal_year']}, {ITEM_NAMES.get(p['item'], p['item'])}\n{p['text']}"
            for p in state["passages"]
        )
        user = state["question"]
        if state.get("check_errors"):
            user += "\n\n" + prompts.REVISE.format(errors="\n".join(state["check_errors"]), draft=state["draft"])
        draft = llm.chat(prompts.WRITE_TEXT.format(passages=block), user).strip()
        return {"draft": draft, "attempts": state.get("attempts", 0) + 1,
                "trace": [{"step": "write_text", "attempt": state.get("attempts", 0) + 1, "draft": draft}]}

    def check_text(state: State) -> State:
        res = check_text_draft(state["draft"], {p["cid"]: p["text"] for p in state["passages"]}, protected)
        out: State = {"check_errors": res.errors,
                      "trace": [{"step": "check_text", "ok": res.ok, "errors": res.errors}]}
        if res.ok:
            out.update(kind="answer", answer=state["draft"], used_fallback=False)
        elif state["attempts"] > max_revisions:
            heads = "; ".join(
                f"[{p['cid']}] {p['ticker']} fiscal {p['fiscal_year']}, {ITEM_NAMES.get(p['item'], p['item'])}"
                for p in state["passages"][:3])
            out.update(kind="answer", used_fallback=True,
                       answer="I could not write an answer that passes the citation check. "
                              f"The most relevant passages are {heads}.")
        return out

    def clarify(state: State) -> State:
        return {"kind": "clarify", "answer": state.get("clarifying_question") or "Could you say which company, "
                "metric and fiscal year you mean?", "trace": [{"step": "clarify"}]}

    def refuse(state: State) -> State:
        if state.get("reason") == "advice":
            text = prompts.ADVICE_REFUSAL
        elif state.get("route") == "numeric":  # every calculation failed
            text = "I can't answer that from the XBRL data: " + " ".join(state.get("failures", []))
        else:
            names = ", ".join(c.name for c in covered)
            text = (f"I can't answer that here. {state.get('reason') or ''} "
                    f"I answer questions about the annual reports of: {names}.").replace("  ", " ")
        return {"kind": "refuse", "answer": text.strip(), "trace": [{"step": "refuse", "reason": state.get("reason")}]}

    # ----------------------------------------------------------- edges
    def after_classify(state: State) -> str:
        return {"numeric": "plan", "text": "retrieve", "ambiguous": "clarify"}.get(state["route"], "refuse")

    def after_plan(state: State) -> str:
        if state["route"] == "ambiguous":
            return "clarify"
        return "compute" if state.get("requests") else "refuse"

    def after_compute(state: State) -> str:
        return "write_numeric" if state["values"] else "refuse"

    def after_check(state: State) -> str:
        return END if state.get("kind") else ("write_numeric" if state["route"] == "numeric" else "write_text")

    def after_retrieve(state: State) -> str:
        return "write_text" if state.get("passages") else "refuse"

    g = StateGraph(State)
    for name, fn in [("classify", classify), ("plan", plan), ("compute", compute_values),
                     ("write_numeric", write_numeric), ("check_numeric", check_numeric),
                     ("retrieve", retrieve), ("write_text", write_text), ("check_text", check_text),
                     ("clarify", clarify), ("refuse", refuse)]:
        g.add_node(name, fn)
    g.add_edge(START, "classify")
    g.add_conditional_edges("classify", after_classify, ["plan", "retrieve", "clarify", "refuse"])
    g.add_conditional_edges("plan", after_plan, ["compute", "clarify", "refuse"])
    g.add_conditional_edges("compute", after_compute, ["write_numeric", "refuse"])
    g.add_edge("write_numeric", "check_numeric")
    g.add_conditional_edges("check_numeric", after_check, ["write_numeric", END])
    g.add_conditional_edges("retrieve", after_retrieve, ["write_text", "refuse"])
    g.add_edge("write_text", "check_text")
    g.add_conditional_edges("check_text", after_check, ["write_text", END])
    g.add_edge("clarify", END)
    g.add_edge("refuse", END)
    return g.compile()


def _template_answer(values: list[dict], notes: list[str], failures: list[str]) -> str:
    """Used when the LLM keeps failing the check: plain sentences, no LLM."""
    lines = [f"{v['ticker']}: {v['label']} in fiscal {v['fiscal_year']} was {v['display']}." for v in values]
    return " ".join(notes + lines + [f"Not available: {f}" for f in failures])


def run(graph, question: str) -> dict:
    """Run one question and return everything the UI and the evaluation need."""
    state = graph.invoke({"question": question, "trace": []}, {"recursion_limit": 40})
    return {
        "question": question,
        "kind": state.get("kind", "refuse"),
        "answer": state.get("answer", ""),
        "route": state.get("route"),
        "values": state.get("values", []),
        "failures": state.get("failures", []),
        "notes": state.get("notes", []),
        "interpretation": state.get("interpretation", ""),
        "passages": state.get("passages", []),
        "used_fallback": state.get("used_fallback", False),
        "trace": state.get("trace", []),
    }
