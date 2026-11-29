"""Streamlit UI.  Run:  uv run streamlit run app/streamlit_app.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from finqa import prompts  # noqa: E402
from finqa.companies import load_companies  # noqa: E402
from finqa.config import get_settings  # noqa: E402
from finqa.graph import ITEM_NAMES, build_graph, run  # noqa: E402
from finqa.llm import make_llm  # noqa: E402
from finqa.metrics import FactStore  # noqa: E402
from finqa.retrieval import VectorIndex, make_embedder  # noqa: E402

st.set_page_config(page_title="Fintech 10-K Q&A", layout="wide")


@st.cache_resource
def load():
    s = get_settings()
    companies = load_companies(s.companies_csv)
    store = FactStore.load(s.facts_dir / "facts.jsonl")
    index = VectorIndex.load(s.index_dir, make_embedder(s), s.retrieval) if (s.index_dir / "meta.json").exists() else None
    llm = make_llm(s)
    return s, companies, store, index, llm, build_graph(llm, store, index, companies)


try:
    settings, companies, store, index, llm, graph = load()
except Exception as err:  # setup problems are shown, not hidden
    st.error(f"Setup problem: {err}")
    st.stop()

by_ticker = {c.ticker: c for c in companies}

with st.sidebar:
    st.header("Coverage")
    st.caption(f"Model: {llm.model_name}")
    cov = pd.DataFrame(
        [{"ticker": c.ticker, "company": c.name, "segment": c.segment,
          "fiscal years": f"{min(store.years(c.ticker))}-{max(store.years(c.ticker))}" if store.years(c.ticker) else "no data"}
         for c in companies]
    )
    st.dataframe(cov, hide_index=True, width="stretch")
    if index is None:
        st.warning("The text index is missing: run scripts/build_index.py. Numeric questions still work.")
    show_trace = st.toggle("Show processing steps", value=False)

st.title("Fintech 10-K Q&A")
st.info(prompts.DISCLAIMER)
st.caption(
    "Ask about the annual reports of the companies listed on the left, e.g. "
    "*What was Paysign's operating margin in fiscal 2024?* or *What risks does Usio describe about its bank partners?*"
)

if "history" not in st.session_state:
    st.session_state.history = []


def filing_folder(ticker: str, accn: str) -> str:
    cik = by_ticker[ticker].cik if ticker in by_ticker else None
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{accn.replace('-', '')}/" if cik else ""


def show(result: dict) -> None:
    badge = {"answer": "", "clarify": "Clarifying question", "refuse": "Not answered"}[result["kind"]]
    if badge:
        st.caption(badge)
    st.markdown(result["answer"])
    for note in result.get("notes", []):
        st.caption(f"Assumption: {note}")
    if result.get("used_fallback"):
        st.caption("The model's wording failed the number check, so this answer was written from a fixed template.")
    if result["values"]:
        with st.expander("How the numbers were computed", expanded=True):
            rows = []
            for v in result["values"]:
                for inp in v["inputs"]:
                    rows.append({
                        "value": f"{{{v['id']}}} {v['ticker']} {v['label']} FY{v['fiscal_year']}",
                        "result": v["display"], "formula": v["formula"],
                        "input": f"{inp['metric']} = {inp['value']:,.2f} {inp['unit']}",
                        "XBRL tag": inp["tag"], "period": f"{inp['period_start'] or ''} to {inp['period_end']}",
                        "filing": f"{inp['form']} filed {inp['filed']}",
                        "link": filing_folder(inp["ticker"], inp["accn"]),
                    })
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                         column_config={"link": st.column_config.LinkColumn("SEC filing")})
            st.caption("Selection rule: annual 10-K facts only; fiscal year = calendar year of the period end; "
                       "when a period is reported more than once, the latest filing wins.")
    if result["passages"]:
        with st.expander("Sources"):
            for p in result["passages"]:
                st.markdown(f"**[{p['cid']}]** {p['ticker']} 10-K fiscal {p['fiscal_year']}, "
                            f"{ITEM_NAMES.get(p['item'], p['item'])} · [filing]({p['url']})")
                st.caption(p["text"][:600] + ("…" if len(p["text"]) > 600 else ""))
    if show_trace:
        with st.expander("Processing steps"):
            st.json(result["trace"])


for past in st.session_state.history:
    with st.chat_message("user"):
        st.markdown(past["question"])
    with st.chat_message("assistant"):
        show(past)

if q := st.chat_input("Ask about a covered company's 10-K"):
    with st.chat_message("user"):
        st.markdown(q)
    with st.chat_message("assistant"):
        with st.spinner("Working..."):
            result = run(graph, q)
        show(result)
    st.session_state.history.append(result)
