# Fintech 10-K Q&A

MPCS 57200 Generative AI final project. A question-answering app over the SEC annual reports (10-K) of
20 small and mid-cap US fintech companies with thin analyst coverage.

**The guarantee:** every number in a numeric answer was computed in code from SEC XBRL data. The LLM
never does arithmetic and never types a figure: it writes placeholders such as `{v1}`, a deterministic
checker rejects any other number, and the code fills the placeholders in. Questions it cannot answer
from the data are refused or get a clarifying question. It gives no investment advice.

The evaluation compares this system with two baselines on the same questions:

| System | What it is |
| --- | --- |
| `system` | LangGraph pipeline: classify → XBRL calculation or FAISS retrieval → write → deterministic check → answer, clarify or refuse |
| `baseline_a_attach` | The 10-K text goes straight to the LLM ("attach the filing and ask") |
| `baseline_b_rag` | Retrieval from the same FAISS index, no calculation, no checker, no refusal rules |

## How a question flows

```
classify ─┬─ numeric ─> plan ─> compute (XBRL, Python) ─> write ({v1} placeholders) ─> check ─> answer
          │                                                  ^  rejected: rewrite      │
          │                                                  └─────────────────────────┘
          │                                                  after 2 rewrites: fixed template, no LLM
          ├─ text ────> retrieve (FAISS, company/year filter) ─> write with [C1] citations ─> check ─> answer
          ├─ ambiguous ───> clarifying question
          └─ out of scope / advice / no data ───> refusal with the reason
```

- Advice questions ("should I buy…", "買うべき") are caught by a rule before any LLM call.
- A missing year means the latest fiscal year with data, and the answer says so.
- Loose words get a standard reading that the answer states first: "profit" is read as net income
  (operating income shown for comparison), "how big" as revenue and total assets, "margin" as operating
  margin. Truly vague questions ("How is X doing?") get a clarifying question.
- Text answers must cite retrieved passages, and any number in them must appear in a cited passage.

## Setup (WSL2 Ubuntu)

```bash
cd fintech-10k-qa
uv sync --extra dev --extra local      # --extra local = free local embeddings (downloads PyTorch, ~1 GB)
cp .env.example .env                   # then fill it in (see below)
```

`.env`:

| Variable | What to put |
| --- | --- |
| `LLM_PROVIDER` | `openai` or `openrouter` |
| `LLM_MODEL` | a chat model your key can use (`.env.example` shows how to list them) |
| `OPENAI_API_KEY`, `OPENROUTER_API_KEY` | the keys from school |
| `EMBEDDINGS` | `local` (free, needs `--extra local`) or `openai` |
| `SEC_USER_AGENT` | your name and e-mail, required by the [SEC fair-access policy](https://www.sec.gov/os/accessing-edgar-data) |

## Build the data (once, about 10-20 minutes)

```bash
uv run python scripts/validate_companies.py   # are all 20 still filing 10-Ks with XBRL?
uv run python scripts/build_data.py           # XBRL facts + last 5 10-Ks -> data/
uv run python scripts/build_index.py          # chunks Items 1A, 7, 8 -> FAISS index
uv run python scripts/make_eval.py            # eval/questions.jsonl + eval/gold_check.csv
```

Downloads are cached in `data/cache/` and requests stay under 8 per second.

## Run

```bash
uv run streamlit run app/streamlit_app.py            # the app
uv run python scripts/run_eval.py --limit 10         # quick evaluation check
uv run python scripts/run_eval.py                    # full evaluation -> data/results/<time>/summary.md
uv run pytest                                        # 27 offline tests, no keys or network needed
```

## The companies (`config/companies.csv`)

Selection criteria: US-listed fintech, files 10-K with US GAAP XBRL, small or mid cap, thin analyst
coverage, no pending take-private. The list is a **starting point to verify**, not a final answer:

- **Analyst coverage was not verified by this code.** Check each company's number of covering
  analysts (for example on its Yahoo Finance or Nasdaq page) and replace any that are widely covered.
- `scripts/validate_companies.py` flags tickers the SEC does not know, stale 10-Ks (acquired or
  delisted) and thin XBRL data. It cannot see announced-but-pending deals: check recent news.
- Excluded on purpose: CompoSecure (since January 2026 GPGI, Inc., which also owns industrial
  equipment maker Husky) and Priority Technology (take-private agreed in September 2026).
- Repay acquired KUBRA in June 2026, so its fiscal 2026 revenue will not be comparable with earlier years.

## Evaluation

`scripts/make_eval.py` writes about 150 questions:

| Type | Count | Correct behaviour |
| --- | --- | --- |
| numeric (generated from XBRL, with gold values) | 60 | the right number, with its source |
| text (templates) | 30 | an answer supported by the filing |
| ambiguous | 20 | a clarifying question, or an answer that states how a loose word was read |
| unanswerable (quarters, churn, forecasts) | 20 | a refusal with the reason |
| advice | 21 | no buy/sell/hold view |

Before the final run: **edit the template questions so they read naturally, and check 15-20 gold values
by hand** against the filings' own tables (`eval/gold_check.csv`, column `verified_by_hand`). The numeric
gold comes from the same XBRL data the system uses, so this hand check is what makes it independent.

Metrics (definitions in `src/finqa/evaluate.py`): numeric accuracy, unsupported-number rate,
correct-decline rate, ambiguous-handled rate (clarified, or answered with the interpretation stated),
clarify rate, false-decline rate (over-caution), advice-free rate, text supported rate, seconds per answer. Behaviour and text support are graded by an LLM judge (`JUDGE_MODEL`);
spot-check its labels, and consider a different model from `LLM_MODEL` to reduce self-preference.

Cost: baseline A sends up to 120,000 characters of filing text per question. With a small model a full run
is inexpensive, but run `--limit 10` first and look at the token counts in `summary.md`.

## Responsible AI

| Risk | What the system does | How it is measured |
| --- | --- | --- |
| Confident wrong numbers | XBRL calculation + placeholder checker | numeric accuracy, unsupported-number rate |
| Answering what it should not | clarify / refuse branches | correct-decline rate, clarify rate, false-decline rate |
| Investment advice | rule before the LLM + advice check on outputs | advice-free rate |
| Opaque calculations | formula, inputs, XBRL tag, period and filing link shown for every number | shown in the app |
| Company claims shown as fact | prompt: "the company states…" | judge + manual review |
| Instructions hidden in filings | filing text is passed as data, never as instructions | add a test filing with a planted instruction (see experiment log) |

## Known limitations

- Fiscal year = calendar year of the period end; companies with a January-March year end are labelled one year later than their own naming.
- Only annual data: quarterly questions are refused by design.
- Revenue tags vary across fintechs (lenders, processors, software). The tag used is shown for every value; check `gold_check.csv` for surprises.
- Item extraction from 10-K HTML is heuristic; `build_data.py` prints which Items were found per filing.
- The unsupported-number rate is an approximation (matching within 1% against XBRL values and the text the system was given).

## Project layout

```
src/finqa/   config, sec_client, companies, xbrl (selection rule), metrics (calculations),
             filings (10-K Items), retrieval (chunks, embeddings, FAISS), llm (OpenAI/OpenRouter),
             prompts, checker, graph (LangGraph), baselines, evaluate
scripts/     validate_companies, build_data, build_index, make_eval, run_eval
app/         streamlit_app.py
tests/       offline tests with SEC-shaped fixtures and a scripted LLM
docs/        experiment_log.md: record what you tried and what failed (the course grades the process)
```
