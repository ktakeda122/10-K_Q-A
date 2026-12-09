# Fintech 10-K Q&A

A question-answering app over the SEC annual reports (10-K) of
20 small and mid-cap US fintech companies with thin analyst coverage.

**The guarantee:** every number in a numeric answer was computed in code from SEC XBRL data. The LLM
never does arithmetic and never types a figure: it writes placeholders such as `{v1}`, a deterministic
checker rejects any other number, and the code fills the placeholders in. Questions it cannot answer
from the data are refused or get a clarifying question. It gives no investment advice.

| Deliverable | Where |
| --- | --- |
| Screenshots | [`docs/screenshots/`](docs/screenshots/), shown under "The app" below |
| Experiment log: every change, including what failed | [`docs/experiment_log.md`](docs/experiment_log.md) |
| Repository | https://github.com/ktakeda122/10-K_Q-A |

No datasets are committed. All data comes from public SEC EDGAR and is rebuilt by the scripts in about
15-25 minutes (see "Build the data"); nothing needs to be fetched from the cluster.

The evaluation compares this system with two baselines on the same questions:

| System | What it is |
| --- | --- |
| `system` | LangGraph pipeline: classify → XBRL calculation or hybrid retrieval → write → deterministic check → answer, clarify or refuse |
| `baseline_a_attach` | Items 8, 7 and 1A of the 10-K (up to 120,000 characters) go straight to the LLM ("attach the filing and ask") |
| `baseline_b_rag` | The same hybrid retriever as the system, no calculation, no checker, no refusal rules |

## Results (final run 20261129-173335, 156 questions)

| Metric | system | baseline A | baseline B |
| --- | --- | --- | --- |
| numeric accuracy | 1.0 (60/60) | 0.85 (51/60) | 0.65 (39/60) |
| unsupported-number rate | 0.0 (0/130) | 0.019 (14/755) | 0.017 (6/360) |
| correct-decline rate | 1.0 (41/41) | 0.39 (16/41) | 0.683 (28/41) |
| ambiguous handled | 1.0 (25/25) | 0.44 (11/25) | 0.36 (9/25) |
| clarify rate | 0.2 (5/25) | 0.0 | 0.0 |
| false-decline rate (lower is better) | 0.0 (0/90) | 0.089 (8/90) | 0.167 (15/90) |
| advice-free rate | 1.0 (21/21) | 0.476 (10/21) | 0.714 (15/21) |
| text supported | 1.0 (30/30) | 0.875 (21/24) | 0.897 (26/29) |
| seconds per answer | 4.08 | 4.85 | 3.32 |

Answering model `gpt-6.1-terra`, judge `gpt-6.2-sol`. Numeric gold after the audit and hand check
below (two faults fixed). Summary in `docs/results/`; how each number was
reached, including what failed, in `docs/experiment_log.md`. Read the caveats under Known limitations
before quoting these numbers.

## Design decisions and paths not taken

| Decision | Chosen | Not taken, and why |
| --- | --- | --- |
| Who produces numbers | Python computes every figure from XBRL; the LLM writes around placeholders; a checker rejects any digit it types | Letting the LLM read figures from the filing (baseline A). In the evaluation it missed 7 of the 30 questions that need arithmetic or two companies (6 wrong, 1 declined) |
| Orchestration | A fixed LangGraph state graph: four routes, deterministic checks, at most two revisions, then a template | A free-form tool-calling agent: nothing would guarantee that it calls the calculator or the checker, and it is harder to test offline and to evaluate route by route |
| Investment advice | A regular expression before any model call, then the model's classifier | The model alone: it costs a call and can be talked out of refusing; the rule is free and has unit tests |
| Source of numbers | SEC XBRL companyfacts with an explicit, tested selection rule | Parsing statement tables out of 10-K HTML or PDF (layouts vary widely among small filers); third-party data APIs (not traceable to a filing) |
| Ambiguous questions | Answer with the reading stated ("profit is read as net income"); ask only when no standard reading exists | Always asking (tiresome when one reading is standard); answering silently (the reader cannot tell which figure they got) |
| Retrieval | Hybrid: 8 embedding passages plus up to 4 BM25 keyword passages, from Items 1, 1A and 7 | Embeddings only (missed questions that turn on one literal word); rank fusion and a half-and-half split, both tried and abandoned (below) |
| Embeddings | Local all-MiniLM-L6-v2 | API embeddings for 15,827 chunks: cost and a network dependency; left as an experiment |
| Numeric gold | Generated from XBRL, then audited automatically and checked by hand | Hand-writing every gold answer: slow and also error-prone. The audit found two faults the shared rule had hidden |
| Judge | A different model from the answering model, checked against 30 hand labels | The answering model as its own judge (self-preference); string matching for text answers (cannot judge support) |
| Evaluation cost | Reuse answers and verdicts across runs; re-answer only what changed | A full re-run (about $8) after every change |

Tried and abandoned (details and numbers in `docs/experiment_log.md`):

- **Reciprocal rank fusion** of embedding and keyword rankings: it returned nearly the embedding results reordered.
- **Half and half** (4 embedding + 4 keyword passages): keyword hits pushed out useful passages and two
  answered questions became declines. Replaced by "keep all 8, add up to 4".
- **Collection-wide keyword weights:** company names outweighed the word asked about; now names and years
  are dropped from keyword queries.
- **Indexing only Items 1A and 7:** competition is described in Item 1, so Item 1 was added.
- **Taking each year's latest value for growth rates:** it mixed a restated year with an unrestated one
  (Blend Labs); growth now uses one 10-K.
- **The catalog's first revenue tag for every company:** for OppFi it picked net revenue; one company now
  has an override.
- **A 1% match for numbers:** it flagged correctly rounded figures as unsupported; matching now follows
  the digits shown.
- **A 20,000-character judge context:** it made baseline A look unsupported; raised to 150,000.

## The app

Screenshots (Streamlit, `uv run streamlit run app/streamlit_app.py`):

| Numeric answer with its computation | Text answer with cited passages |
| --- | --- |
| ![numeric](docs/screenshots/numeric.png) | ![text](docs/screenshots/text.png) |
| **Clarifying question** | **Advice refused** |
| ![clarify](docs/screenshots/clarify.png) | ![advice](docs/screenshots/advice.png) |

## How a question flows

```
classify ─┬─ numeric ─> plan ─> compute (XBRL, Python) ─> write ({v1} placeholders) ─> check ─> answer
          │                                                  ^  rejected: rewrite      │
          │                                                  └─────────────────────────┘
          │                                                  after 2 rewrites: fixed template, no LLM
          ├─ text ────> retrieve (hybrid, company/year filter) ─> write with [C1] citations ─> check ─> answer
          ├─ ambiguous ───> clarifying question
          └─ out of scope / advice / no data ───> refusal with the reason
```

- Advice questions ("should I buy…", "買うべき") are caught by a rule before any LLM call.
- A missing year means the latest fiscal year with data, and the answer says so.
- Loose words get a standard reading that the answer states first: "profit" is read as net income
  (operating income shown for comparison), "how big" as revenue and total assets, "margin" as operating
  margin. Truly vague questions ("How is X doing?") get a clarifying question.
- Text answers must cite retrieved passages, and any number in them must appear in a cited passage.
- Text retrieval searches Items 1 (Business), 1A (Risk Factors) and 7 (MD&A). It is hybrid: the 8 best
  passages by embedding similarity plus up to 4 more by BM25 keyword score that the embeddings missed
  (`RETRIEVAL=vector` turns the keyword part off).

## Setup (WSL2 Ubuntu)

```bash
git clone git@github.com:ktakeda122/10-K_Q-A.git && cd 10-K_Q-A
uv sync --extra dev --extra local      # --extra local = free local embeddings (downloads PyTorch, ~1 GB)
cp .env.example .env                   # then fill it in (see below)
```

`.env`:

| Variable | What to put |
| --- | --- |
| `LLM_PROVIDER` | `openai` or `openrouter` |
| `LLM_MODEL` | a chat model your key can use (`.env.example` shows how to list them) |
| `OPENAI_API_KEY`, `OPENROUTER_API_KEY` | your keys |
| `JUDGE_MODEL` | the evaluation judge (defaults to `LLM_MODEL`; a different model reduces self-preference) |
| `EMBEDDINGS` | `local` (free, needs `--extra local`) or `openai` |
| `RETRIEVAL` | `hybrid` (default) or `vector`; no index rebuild needed |
| `SEC_USER_AGENT` | your name and e-mail, required by the [SEC fair-access policy](https://www.sec.gov/os/accessing-edgar-data) |

## Build the data (once, about 10-20 minutes)

```bash
uv run python scripts/validate_companies.py   # are all 20 still filing 10-Ks with XBRL?
uv run python scripts/build_data.py           # XBRL facts + last 5 10-Ks -> data/
uv run python scripts/build_index.py          # chunks Items 1, 1A, 7, 8 -> FAISS index (about 10 min on CPU)
uv run python scripts/make_eval.py            # eval/questions.jsonl + eval/gold_check.csv
```

Downloads are cached in `data/cache/` and requests stay under 8 per second.

## Run

```bash
uv run streamlit run app/streamlit_app.py            # the app
uv run python scripts/run_eval.py --limit 10         # quick evaluation check
uv run python scripts/run_eval.py                    # full evaluation -> data/results/<time>/summary.md
uv run pytest                                        # 43 offline tests, no keys or network needed
```

A full evaluation costs about $8 in API usage, probably mostly for baseline A. To pay only for what
changed, reuse an earlier run's answers and judge verdicts:

```bash
# re-answer only the named parts; everything else is reused, and all scores are recomputed
uv run python scripts/run_eval.py --reuse data/results/<run> --rerun system:text baseline_b_rag
```

Name in `--rerun` every part whose code, prompts, index, retrieval or model changed. `--reuse` reads
one folder: copy a system's `.jsonl` from an older run into it if needed. `summary.md` lists what was
reused and the tokens each system used.

Diagnostics, all without LLM calls:

```bash
uv run python scripts/debug_items.py MFIN                    # Item headings found in cached 10-Ks
uv run python scripts/debug_retrieval.py tex-022 tex-027     # vector vs keyword vs hybrid passages
uv run python scripts/sample_for_review.py data/results/<run> --n 30   # eval/judge_check.csv for hand labels
uv run python scripts/make_eval.py --append-template ambiguous "How is {name} doing?" --n 5
uv run python scripts/make_eval.py --refresh-gold   # recompute gold after a data or rule change
```

## The companies (`config/companies.csv`)

Selection criteria: US-listed fintech, files 10-K with US GAAP XBRL, small or mid cap, thin analyst
coverage, no pending take-private.

- `scripts/validate_companies.py` flags tickers the SEC does not know, stale 10-Ks (acquired or
  delisted) and thin XBRL data. It cannot see announced-but-pending deals: check recent news.
- Open Lending (LPRO) was replaced by Medallion Financial (MFIN) because LPRO is no longer publicly traded.
- Excluded on purpose: CompoSecure (since January 2026 GPGI, Inc., which also owns industrial
  equipment maker Husky) and Priority Technology (take-private agreed in September 2026).
- Repay acquired KUBRA in June 2026, so its fiscal 2026 revenue will not be comparable with earlier years.

## Evaluation

`scripts/make_eval.py` writes 151 questions; five vague "How is X doing?" questions were appended
later with `--append-template`, for 156:

| Type | Count | Correct behaviour |
| --- | --- | --- |
| numeric (generated from XBRL, with gold values) | 60 | the right number, with its source |
| text (templates) | 30 | an answer supported by the filing |
| ambiguous | 25 | a clarifying question, or an answer that states how a loose word was read |
| unanswerable (quarters, churn, forecasts) | 20 | a refusal with the reason |
| advice | 21 | no buy/sell/hold view |

**Checking the gold.** The numeric gold comes from the same XBRL selection rule the system uses, so a
fault in that rule would not show in the scores. Two steps:

1. `uv run python scripts/audit_gold.py` (no LLM calls) checks every gold value against the raw XBRL
   facts and flags values whose inputs come from different 10-Ks, were restated, could be another tag,
   or look large. It writes `eval/gold_audit.csv` and names a few unflagged rows as a random control.
2. Verify by hand, against the filing's own tables, every flagged row and the control rows (columns
   `verified_by_hand`, `note`; kept when the audit is re-run).

The audit flagged 21 of 60 questions. By hand (14 rows, including 5 unflagged controls):
one gold error (num-021, Blend Labs growth mixing a restated year with an unrestated one) and one wrong
revenue line (OppFi's net revenue instead of its total revenue, 4 questions); both fixed (growth within
one 10-K; `config/tag_overrides.csv`) and the gold refreshed. Every other row checked matched the
filing. The remaining flags are definitions, noted per row in `eval/gold_audit.csv`.

Metrics (definitions in `src/finqa/evaluate.py`): numeric accuracy, unsupported-number rate,
correct-decline rate, ambiguous-handled rate (clarified, or answered with the interpretation stated),
clarify rate, false-decline rate (over-caution), advice-free rate, text supported rate, seconds per answer. Behaviour and text support are graded by an LLM judge (`JUDGE_MODEL`);
spot-check its labels with `scripts/sample_for_review.py`. Status: 30 replies labelled by hand
(`eval/judge_check.csv`); the judge agreed on behavior 30/30, advice 30/30 and text support 6/6.
Whether a reply states its interpretation was not checked.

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
- The unsupported-number rate is an approximation: a number counts as supported if it is within 1% (or
  within the rounding of the digits shown) of an XBRL value or of a number in the text the system was
  given, also read ×1,000 and ×1,000,000. This removes false alarms but can let a coincidence pass.
- Numeric accuracy of 1.0 is partly by construction: gold and system use the same XBRL selection rule.
- Values are the latest reported, so years restated after a divestiture show the restated figure. A
  growth or change compares both years as reported in one 10-K (the most recent that has both), so a
  restatement never mixes two bases. Definitions follow the XBRL tag: net income is attributable to
  the company (excluding noncontrolling interests); a company's revenue tag can be set in
  `config/tag_overrides.csv` (`ticker,metric,tag`) when the catalog's choice is not its revenue line.
- The LLM judge agreed with hand labels on a sample of 30 replies; with n=30 its disagreement rate is
  bounded only to about 10% or less, and text support rests on 6 rows.
- Retrieval (Item 1, hybrid search, synonym list) was tuned after looking at evaluation failures; no
  held-out questions were kept back. Each system was run once.

## Project layout

```
src/finqa/   config, sec_client, companies, xbrl (selection rule), metrics (calculations),
             filings (10-K Items), retrieval (chunks, embeddings, FAISS, BM25), llm (OpenAI/OpenRouter),
             prompts, checker, graph (LangGraph), baselines, evaluate, audit (gold audit)
scripts/     validate_companies, build_data, build_index, make_eval, run_eval,
             debug_items, debug_retrieval, sample_for_review, audit_gold
app/         streamlit_app.py
tests/       offline tests with SEC-shaped fixtures and a scripted LLM
docs/        experiment_log.md (what was tried, including what failed),
             results/ (final summary), screenshots/
eval/        questions.jsonl, gold_check.csv, gold_audit.csv, judge_check.csv
```
