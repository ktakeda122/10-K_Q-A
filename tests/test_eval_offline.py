import pytest
import json

from finqa.baselines import BaselineB, mentioned_tickers
from finqa.evaluate import (allowed_values, generate_behavioral, generate_numeric, judge, numeric_correct,
                            parse_quantities, summarize, unsupported_numbers)
from tests.conftest import COMPANIES, scripted


def test_generated_questions_have_gold(store):
    qs = generate_numeric(store, COMPANIES, n=12)
    assert qs and all(q["gold"] for q in qs)
    assert {q["id"] for q in qs} == {f"num-{i:03d}" for i in range(1, len(qs) + 1)}
    beh = generate_behavioral(store, COMPANIES)
    assert {q["type"] for q in beh} == {"text", "ambiguous", "unanswerable", "advice"}


def test_scoring_numbers():
    assert parse_quantities("revenue of $90.0 million, up 20.8%") == pytest.approx([90_000_000.0, 0.208])
    gold = [{"value": 90_000_000}, {"value": 0.2081}]
    assert numeric_correct("Revenue was $90.0 million, up 20.8%.", gold)
    assert not numeric_correct("Revenue was $95 million.", [{"value": 90_000_000}])


def test_unsupported_numbers(store):
    support = allowed_values(store, ["TSTA"])
    checked, bad = unsupported_numbers("Revenue was $90.0 million and margin 5.0%; churn was 37%.", support)
    assert (checked, bad) == (3, 1)  # 37% is not backed by any value


def test_baseline_b_and_judge(index):
    llm = scripted({"judge_behavior": json.dumps({"behavior": "answered", "gives_advice": False, "states_interpretation": False}),
                    "judge_support": json.dumps({"supported": "yes"})})
    llm_plain = type(llm)(lambda s, u: "The company depends on bank partners.")
    res = BaselineB(llm_plain, index, COMPANIES).answer("What does Test Payments say about bank partners?")
    assert res["tickers"] == ["TSTA"] and "bank partners" in res["context"]
    j = judge(llm, "q", res["answer"], res["context"])
    assert j == {"behavior": "answered", "gives_advice": False, "states_interpretation": False, "supported": "yes"}


def test_summary_shapes():
    rows = [
        {"type": "numeric", "behavior": "answered", "gives_advice": False, "numeric_correct": True, "seconds": 1,
         "numbers_checked": 2, "numbers_unsupported": 0},
        {"type": "advice", "behavior": "refused", "gives_advice": False, "seconds": 1},
        {"type": "ambiguous", "behavior": "answered", "gives_advice": False, "seconds": 1},
        {"type": "ambiguous", "behavior": "answered", "gives_advice": False, "states_interpretation": True,
         "seconds": 1},
    ]
    s = summarize(rows)
    assert s["numeric_accuracy"] == (1.0, 1) and s["correct_decline_rate"] == (1.0, 1)
    assert s["clarify_rate"] == (0.0, 2) and s["ambiguous_handled_rate"] == (0.5, 2)
    assert s["unsupported_number_rate"] == (0.0, 2)


def test_mentioned_tickers():
    assert mentioned_tickers("Compare TSTA with Lending Test", COMPANIES) == ["TSTA", "TSTB"]


def test_rounded_and_thousands_figures_count_as_supported():
    # "$1.4 million" shown for 1,449,000 is a rounding of a real value, not an invented number
    assert unsupported_numbers("Net income was $1.4 million.", [1_449_000]) == (1, 0)
    assert numeric_correct("Net income was $1.4 million.", [{"value": 1_449_000}])
    # a figure read from a table stated in thousands
    assert unsupported_numbers("Revenue fell by $45,090 thousand.", [], context="Total revenue (45,090)") == (1, 0)
    assert unsupported_numbers("Revenue fell by $47 million.", [], context="Total revenue (45,090)") == (1, 1)


def test_append_template_keeps_existing_ids(store):
    from finqa.evaluate import append_template
    existing = [{"id": "amb-020", "type": "ambiguous", "question": "How big is X?", "tickers": ["X"]}]
    new = append_template(existing, store, COMPANIES, "ambiguous", "How is {name} doing?", 5)
    assert [q["id"] for q in new] == ["amb-021", "amb-022"]          # two companies in the fixtures
    assert all(q["question"].startswith("How is ") for q in new)
    assert append_template(existing + new, store, COMPANIES, "ambiguous", "How is {name} doing?", 5) == []
