from finqa.checker import check_numeric_draft, check_text_draft, render_numeric

PROTECTED = ["i3 Verticals", "TSTA"]


def test_placeholders_pass_and_render():
    draft = "In fiscal 2024, revenue was {v1}, up {v2} from fiscal 2023."
    res = check_numeric_draft(draft, {"v1", "v2"}, {2023, 2024}, PROTECTED)
    assert res.ok, res.errors
    assert render_numeric(draft, {"v1": "$90.0 million", "v2": "20.8%"}) == \
        "In fiscal 2024, revenue was $90.0 million, up 20.8% from fiscal 2023."


def test_typed_numbers_are_rejected():
    res = check_numeric_draft("Revenue was {v1}, about $90 million, a 21% rise.", {"v1"}, {2024}, PROTECTED)
    assert not res.ok and "Numbers typed directly" in res.errors[0]


def test_names_forms_and_years_are_not_numbers():
    draft = "i3 Verticals reported {v1} in its fiscal 2024 10-K (Item 7)."
    assert check_numeric_draft(draft, {"v1"}, {2024}, PROTECTED).ok
    # a year outside the computed periods is not allowed
    assert not check_numeric_draft("Revenue was {v1} in 2019.", {"v1"}, {2024}, PROTECTED).ok


def test_unknown_placeholder_and_advice():
    assert not check_numeric_draft("Revenue was {v9}.", {"v1"}, {2024}, PROTECTED).ok
    res = check_numeric_draft("Revenue was {v1}, so you should buy the stock.", {"v1"}, {2024}, PROTECTED)
    assert not res.ok and "advice" in res.errors[0]


def test_text_citations_and_numbers():
    passages = {"C1": "Gross margin was 57.3 percent in 2024.", "C2": "We rely on bank partners."}
    assert check_text_draft("The company relies on bank partners [C2].", passages, PROTECTED).ok
    assert check_text_draft("Gross margin was 57.3 percent in 2024 [C1].", passages, PROTECTED).ok
    assert not check_text_draft("The company relies on bank partners.", passages, PROTECTED).ok
    assert not check_text_draft("It relies on partners [C7].", passages, PROTECTED).ok
    bad = check_text_draft("Gross margin was 61 percent [C1].", passages, PROTECTED)
    assert not bad.ok and "do not appear" in bad.errors[0]


def test_abs_placeholder_for_losses():
    draft = "In fiscal 2025 the company reported a net loss of {v1:abs}."
    assert check_numeric_draft(draft, {"v1"}, {2025}, PROTECTED).ok
    assert render_numeric(draft, {"v1": "-$2.5 million"}) == "In fiscal 2025 the company reported a net loss of $2.5 million."
    assert not check_numeric_draft("A loss of {v7:abs}.", {"v1"}, {2025}, PROTECTED).ok
