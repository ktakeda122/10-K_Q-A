import json
import re
from pathlib import Path

import pytest

from finqa.companies import Company
from finqa.filings import extract_items, html_to_text
from finqa.llm import ScriptedLLM
from finqa.metrics import FactStore
from finqa.retrieval import HashEmbedder, VectorIndex, chunk_section
from finqa.xbrl import select_facts

FIX = Path(__file__).parent / "fixtures"

COMPANIES = [
    Company("TSTA", "Test Payments Inc.", "payments", 1),
    Company("TSTB", "Lending Test Corp.", "consumer lending", 2),
]


@pytest.fixture
def facts():
    out = []
    for t in ("TSTA", "TSTB"):
        out += select_facts(json.loads((FIX / f"companyfacts_{t}.json").read_text()), t)
    return out


@pytest.fixture
def store(facts):
    return FactStore(facts)


@pytest.fixture
def index():
    text = html_to_text((FIX / "tenk_TSTA_2024.html").read_text())
    chunks = []
    for item, body in extract_items(text).items():
        chunks += chunk_section(body, ticker="TSTA", fiscal_year=2024, item=item, accn="acc", filed="2025-03-01",
                                url="https://example.test/10k")
    return VectorIndex.build(chunks, HashEmbedder())


def scripted(responses: dict):
    """A ScriptedLLM that answers by TASK tag. A value may be a list: one reply per call."""
    queues = {k: (list(v) if isinstance(v, list) else None) for k, v in responses.items()}

    def respond(system, user):
        task = re.search(r"TASK: (\w+)", system).group(1)
        if queues.get(task) is not None:
            return queues[task].pop(0)
        return responses[task]

    return ScriptedLLM(respond)
