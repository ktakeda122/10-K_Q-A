from finqa.filings import extract_items, html_to_text
from finqa.metrics import NotAvailable, compute, format_value
from tests.conftest import FIX
import pytest


def test_selection_rule(store):
    # tag priority + tag change over time
    assert store.get("TSTA", "revenue", 2021).tag == "Revenues"
    assert store.get("TSTA", "revenue", 2022).tag == "RevenueFromContractWithCustomerExcludingAssessedTax"
    # the later (restated) filing wins
    f = store.get("TSTA", "revenue", 2023)
    assert f.value == 74_500_000 and f.n_candidates == 2
    # quarters are ignored, balance sheet values are instants
    assert store.get("TSTA", "revenue", 2024).value == 90_000_000
    assert store.get("TSTA", "total_assets", 2024).period_start is None
    assert store.years("TSTA") == [2020, 2021, 2022, 2023, 2024]


def test_compute_value_ratio_growth_change(store):
    assert compute(store, "v1", "TSTA", "revenue", 2024).display == "$90.0 million"
    m = compute(store, "v2", "TSTA", "operating_margin", 2024)
    assert m.display == "5.0%" and m.formula == "operating_income / revenue" and len(m.inputs) == 2
    g = compute(store, "v3", "TSTA", "revenue", 2024, "growth")
    assert round(g.value, 4) == round(90 / 74.5 - 1, 4)
    c = compute(store, "v4", "TSTA", "net_margin", 2024, "change")
    assert c.unit == "pp" and c.display.endswith("percentage points")
    assert compute(store, "v5", "TSTA", "eps_diluted", 2024).display == "$0.08"


def test_not_available_reasons(store):
    with pytest.raises(NotAvailable, match="no gross profit"):
        compute(store, "v1", "TSTA", "gross_profit", 2024)
    with pytest.raises(NotAvailable, match="zero or negative"):
        compute(store, "v1", "TSTA", "net_income", 2024, "growth")  # 2023 was a loss
    with pytest.raises(NotAvailable, match="Growth of a ratio"):
        compute(store, "v1", "TSTA", "operating_margin", 2024, "growth")


def test_format_value():
    assert format_value(-3_000_000, "USD") == "-$3.0 million"
    assert format_value(1_234_000_000, "USD") == "$1.23 billion"
    assert format_value(0.123, "ratio") == "12.3%"
    assert format_value(1.5, "x") == "1.50x"


def test_item_extraction_skips_table_of_contents():
    items = extract_items(html_to_text((FIX / "tenk_TSTA_2024.html").read_text()))
    assert set(items) == {"1A", "7", "8"}
    assert "bank partners" in items["1A"] and "Unresolved" not in items["1A"]
    assert "plasma" in items["7"] and "hidden xbrl" not in items["7"]


def test_index_filters(index):
    hits = index.search("bank partner risk", k=3, tickers=["TSTA"], items=["1A"])
    assert hits and all(c.item == "1A" for c, _ in hits)
    assert index.search("bank partner risk", tickers=["TSTB"]) == []


def test_item_extraction_small_filer_layout():
    """Headings without spaces, a cross-reference inside Item 1A, and statements on F-pages."""
    risk = "Our lending depends on regulation by state agencies. " * 40 + \
        "See Item 7. Management's Discussion and Analysis for more. " + "Credit losses may rise. " * 40
    mda = "Revenue increased due to higher loan volume. " * 60
    fpages = "Consolidated balance sheets and statements of operations. " * 200
    text = "\n".join([
        "TABLE OF CONTENTS", "Item 1A. Risk Factors 10", "Item 7. Management's Discussion 30", "Item 8. Financial Statements 40",
        "ITEM 1A.RISK FACTORS", risk, "ITEM 1B. UNRESOLVED STAFF COMMENTS", "None.",
        "ITEM 7.MANAGEMENT’S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION", mda,
        "ITEM 7A. QUANTITATIVE AND QUALITATIVE DISCLOSURES", "Not required.",
        "ITEM 8. FINANCIAL STATEMENTS AND SUPPLEMENTARY DATA", "The financial statements begin on page F-1.",
        "ITEM 9. CHANGES IN AND DISAGREEMENTS WITH ACCOUNTANTS", "None.",
        "ITEM 15. EXHIBITS", "SIGNATURES", "Signed.",
        "REPORT OF INDEPENDENT REGISTERED PUBLIC ACCOUNTING FIRM", fpages,
    ])
    items = extract_items(text)
    assert "state agencies" in items["1A"] and "Credit losses" in items["1A"]   # cross-reference did not cut it
    assert items["7"].startswith("ITEM 7.MANAGEMENT") and "loan volume" in items["7"]
    assert "balance sheets" in items["8"]                                      # F-pages fallback


def test_html_headings_split_into_styled_pieces():
    """Headings styled in pieces (DAVE, ENVA) must come out as whole words on one line."""
    body = "Regulation of consumer lending may change. " * 30
    mda = "Revenue grew because originations rose. " * 30
    html = f"""<html><body>
    <p><span>I</span><span style="font-size:8pt">TEM 1A. RISK FA</span><span>CTORS</span></p><p>{body}</p>
    <p><span>Item 1B. Unres</span><span>olved Staff Comments</span></p><p>None.</p>
    <table><tr><td>Item 7.</td><td>Management&#8217;s Discussion and Analysis</td></tr></table><p>{mda}</p>
    <p>Item 7A. Quantitative</p><p>Not applicable.</p></body></html>"""
    text = html_to_text(html)
    assert "ITEM 1A. RISK FACTORS" in text and "Item 7. Management’s Discussion" in text
    items = extract_items(text)
    assert "consumer lending" in items["1A"] and "originations" in items["7"]


def test_item1_business_extracted_and_not_confused_with_1a():
    biz = "We compete with banks and other fintech lenders on price and speed. " * 40
    risk = "Competition could reduce our market share. " * 40
    text = "\n".join([
        "TABLE OF CONTENTS", "Item 1. Business 3", "Item 1A. Risk Factors 10",
        "PART I", "ITEM 1. BUSINESS", biz,
        "ITEM 1A. RISK FACTORS", risk, "ITEM 1B. UNRESOLVED STAFF COMMENTS", "None.",
        "ITEM 10. DIRECTORS, EXECUTIVE OFFICERS AND CORPORATE GOVERNANCE", "Incorporated by reference.",
    ])
    items = extract_items(text)
    assert "fintech lenders" in items["1"] and "market share" not in items["1"]
    assert "market share" in items["1A"] and "fintech lenders" not in items["1A"]


def test_item1_title_variants():
    biz = "We originate recreational and home improvement loans. " * 30
    for title in ("ITEM 1. OUR BUSINESS", "Item 1. Description of Business", "ITEM 1 \u2014 THE BUSINESS"):
        text = "\n".join(["ITEM 1.", "ITEM 1A.", title, biz, "ITEM 1A. RISK FACTORS", "Risks. " * 100,
                          "ITEM 1B. UNRESOLVED STAFF COMMENTS", "None."])
        assert "home improvement" in extract_items(text).get("1", ""), title


def test_hybrid_search_finds_keyword_passage():
    from finqa.retrieval import Chunk, HashEmbedder, VectorIndex, keyword_tokens
    filler = [f"Our platform serves merchants and consumers in segment {i}. " * 20 for i in range(30)]
    target = "Competition. We compete with banks, card issuers and other buy now pay later providers. " * 5
    chunks = [Chunk(f"T-2025-1-{i:02d}", "T", 2025, "1", "a", "f", "u", t) for i, t in enumerate(filler + [target])]
    assert keyword_tokens("Who are its competitors?") == ["who", "competitor"]
    assert keyword_tokens("increase increased increases increasing") == ["increas"] * 4
    hybrid = VectorIndex.build(chunks, HashEmbedder(), mode="hybrid")
    top = [c.chunk_id for c, _ in hybrid.search("What does T say about competition?", k=3)]
    assert "T-2025-1-30" in top
    vector = VectorIndex(hybrid.index, chunks, hybrid.embedder, mode="vector")
    assert len(vector.search("competition", k=3)) == 3


def test_keyword_search_ignores_company_name_and_expands_change():
    """Real misses: Enova's bios ("Enova International") outranked its Competition section, and
    Sezzle's "revenue increased" paragraph did not match "the change in revenue"."""
    from finqa.companies import Company
    from finqa.retrieval import Chunk, HashEmbedder, VectorIndex
    bios = ["Mr. Smith joined Enova International in 2012 and has led Enova International since. " * 4] * 6
    comp = ["We compete with banks, fintech lenders and other competitors for customers. " * 4]
    rev = ["Total revenue increased 24% because subscription revenue increased and fees rose. " * 4]
    noise = ["Management believes changes in economic conditions could change our results. " * 4] * 4
    chunks = [Chunk(f"ENVA-2025-1-{i:02d}", "ENVA", 2025, "1", "a", "f", "u", t) for i, t in enumerate(bios + comp)]
    chunks += [Chunk(f"SEZL-2025-7-{i:02d}", "SEZL", 2025, "7", "a", "f", "u", t) for i, t in enumerate(noise + rev)]
    index = VectorIndex.build(chunks, HashEmbedder(), mode="keyword")
    index.set_company_names([Company("ENVA", "Enova International", ""), Company("SEZL", "Sezzle", "")])
    top = index.search("What does Enova International say about competition in its fiscal 2025 10-K?",
                       k=1, tickers=["ENVA"], years=[2025])
    assert top[0][0].chunk_id == "ENVA-2025-1-06"
    top = index.search("How does Sezzle's management explain the change in revenue in fiscal 2025?",
                       k=1, tickers=["SEZL"], years=[2025])
    assert top[0][0].chunk_id == "SEZL-2025-7-04"


def test_keyword_idf_is_local_to_the_searched_chunks():
    """The company name is in every chunk, so it must not outweigh the rare word asked about."""
    from finqa.retrieval import Chunk, HashEmbedder, VectorIndex
    noise = ["Enova Enova Enova employees training budgets at Enova in 2025. " * 10 for _ in range(10)]
    target = ["Competition. The markets in which Enova operates are highly competitive; competition is intense. " * 3]
    other = ["Payments networks and merchants settle card transactions. " * 20] * 60  # other companies
    chunks = [Chunk(f"ENVA-2025-1-{i:02d}", "ENVA", 2025, "1", "a", "f", "u", t) for i, t in enumerate(noise + target)]
    chunks += [Chunk(f"PAYS-2025-1-{i:02d}", "PAYS", 2025, "1", "a", "f", "u", t) for i, t in enumerate(other)]
    index = VectorIndex.build(chunks, HashEmbedder(), mode="keyword")
    top = index.search("What does Enova International say about competition in its fiscal 2025 10-K?",
                       k=1, tickers=["ENVA"])
    assert top[0][0].chunk_id == "ENVA-2025-1-10"
    index.mode = "hybrid"
    assert "ENVA-2025-1-10" in [c.chunk_id for c, _ in index.search("competition at Enova", k=2, tickers=["ENVA"])]


def test_hybrid_keeps_every_vector_passage():
    from finqa.retrieval import Chunk, HashEmbedder, VectorIndex
    texts = [f"Topic {i} about lending, payments and revenue growth in market {i}. " * 10 for i in range(40)]
    chunks = [Chunk(f"T-2025-7-{i:02d}", "T", 2025, "7", "a", "f", "u", t) for i, t in enumerate(texts)]
    index = VectorIndex.build(chunks, HashEmbedder(), mode="vector")
    query = "How did revenue change in market 7?"
    vector = [c.chunk_id for c, _ in index.search(query, k=8)]
    index.mode = "hybrid"
    hybrid = [c.chunk_id for c, _ in index.search(query, k=8)]
    assert set(vector) <= set(hybrid) and len(hybrid) <= 12 and len(set(hybrid)) == len(hybrid)
