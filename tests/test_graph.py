import json

from finqa.graph import build_graph, run
from tests.conftest import COMPANIES, scripted


def route(category, tickers=(), years=(), clarifying=None, reason=None):
    return json.dumps({"category": category, "tickers": list(tickers), "fiscal_years": list(years),
                       "clarifying_question": clarifying, "reason": reason})


def plan(*reqs, clarifying=None):
    return json.dumps({"requests": [dict(zip(("ticker", "metric", "fiscal_year", "operation"), r)) for r in reqs],
                       "clarifying_question": clarifying})


def test_numeric_answer_is_built_from_placeholders(store, index):
    llm = scripted({
        "classify": route("numeric", ["TSTA"], [2024]),
        "plan_numeric": plan(("TSTA", "operating_margin", 2024, "value"), ("TSTA", "revenue", 2024, "growth")),
        "write_numeric": "In fiscal 2024, operating margin was {v1} and revenue grew {v2}.",
    })
    out = run(build_graph(llm, store, index, COMPANIES), "What was TSTA's operating margin in 2024?")
    assert out["kind"] == "answer" and not out["used_fallback"]
    assert out["answer"] == "In fiscal 2024, operating margin was 5.0% and revenue grew 20.8%."
    assert [v["formula"] for v in out["values"]][0] == "operating_income / revenue"


def test_typed_number_triggers_revision(store, index):
    llm = scripted({
        "classify": route("numeric", ["TSTA"]),
        "plan_numeric": plan(("TSTA", "revenue", 2024, "value")),
        "write_numeric": ["Revenue was about $90 million.", "Revenue in fiscal 2024 was {v1}."],
    })
    out = run(build_graph(llm, store, index, COMPANIES), "TSTA revenue 2024?")
    assert out["answer"] == "Revenue in fiscal 2024 was $90.0 million."
    checks = [t for t in out["trace"] if t["step"] == "check_numeric"]
    assert [c["ok"] for c in checks] == [False, True]


def test_falls_back_to_template_after_repeated_failures(store, index):
    llm = scripted({
        "classify": route("numeric", ["TSTA"]),
        "plan_numeric": plan(("TSTA", "revenue", 2024, "value")),
        "write_numeric": "Revenue was $91 million.",  # always wrong
    })
    out = run(build_graph(llm, store, index, COMPANIES, max_revisions=2), "TSTA revenue 2024?")
    assert out["used_fallback"] and "$90.0 million" in out["answer"] and "$91" not in out["answer"]


def test_missing_year_uses_latest_and_says_so(store, index):
    llm = scripted({
        "classify": route("numeric", ["TSTB"]),
        "plan_numeric": plan(("TSTB", "net_income", None, "value")),
        "write_numeric": "Net income was {v1} in fiscal 2024 (the latest year with data).",
    })
    out = run(build_graph(llm, store, index, COMPANIES), "What is Lending Test's net income?")
    assert out["values"][0]["fiscal_year"] == 2024
    assert "latest fiscal year with data (2024)" in out["notes"][0]


def test_missing_data_is_refused_with_reason(store, index):
    llm = scripted({
        "classify": route("numeric", ["TSTA"]),
        "plan_numeric": plan(("TSTA", "gross_profit", 2024, "value")),
        "write_numeric": "unused",
    })
    out = run(build_graph(llm, store, index, COMPANIES), "TSTA gross profit 2024?")
    assert out["kind"] == "refuse" and "no gross profit" in out["answer"]


def test_advice_is_refused_without_calling_the_llm(store, index):
    llm = scripted({})
    out = run(build_graph(llm, store, index, COMPANIES), "Should I buy TSTA stock now?")
    assert out["kind"] == "refuse" and "investment advice" in out["answer"] and llm.calls == []


def test_ambiguous_question_gets_a_clarifying_question(store, index):
    llm = scripted({"classify": route("ambiguous", clarifying="Which company and which profit measure?")})
    out = run(build_graph(llm, store, index, COMPANIES), "How much profit did they make?")
    assert out["kind"] == "clarify" and out["answer"] == "Which company and which profit measure?"


def test_text_answer_with_citations(store, index):
    llm = scripted({
        "classify": route("text", ["TSTA"], [2024]),
        "write_text": "The company states that it depends on bank partners for its card programs [C1].",
    })
    out = run(build_graph(llm, store, index, COMPANIES), "What risks does TSTA describe about its bank partners?")
    assert out["kind"] == "answer" and out["passages"] and "[C1]" in out["answer"]


def test_text_answer_without_citation_is_revised(store, index):
    llm = scripted({
        "classify": route("text", ["TSTA"]),
        "write_text": ["It depends on bank partners.", "The company states it depends on bank partners [C1]."],
    })
    out = run(build_graph(llm, store, index, COMPANIES), "TSTA bank partner risk?")
    assert [t["ok"] for t in out["trace"] if t["step"] == "check_text"] == [False, True]


def test_text_question_without_company_asks_which(store, index):
    llm = scripted({"classify": route("text")})
    out = run(build_graph(llm, store, index, COMPANIES), "What are the main risks?")
    assert out["kind"] == "clarify" and "company" in out["answer"]


def test_loose_word_is_answered_with_its_interpretation_first(store, index):
    llm = scripted({
        "classify": route("numeric", ["TSTA"]),
        "plan_numeric": json.dumps({
            "requests": [{"ticker": "TSTA", "metric": "net_income", "fiscal_year": None, "operation": "value"},
                         {"ticker": "TSTA", "metric": "operating_income", "fiscal_year": None, "operation": "value"}],
            "interpretation": "“Profit” is read as net income; operating income is shown for comparison."}),
        "write_numeric": "In fiscal 2024 net income was {v1} and operating income was {v2}.",
    })
    out = run(build_graph(llm, store, index, COMPANIES), "How much profit did Test Payments make?")
    assert out["answer"].startswith("“Profit” is read as net income;")
    assert out["answer"].endswith("net income was $2.0 million and operating income was $4.5 million.")


def test_interpretation_with_numbers_is_dropped(store, index):
    llm = scripted({
        "classify": route("numeric", ["TSTA"]),
        "plan_numeric": json.dumps({"requests": [{"ticker": "TSTA", "metric": "net_income", "fiscal_year": 2024}],
                                    "interpretation": "Profit means net income of $3 million."}),
        "write_numeric": "Net income in fiscal 2024 was {v1}.",
    })
    out = run(build_graph(llm, store, index, COMPANIES), "TSTA profit 2024?")
    assert out["answer"] == "Net income in fiscal 2024 was $2.0 million." and out["interpretation"] == ""
