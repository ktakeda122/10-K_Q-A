"""All prompts in one place, so they can be shown and versioned (the course asks
to show prompts). Each system prompt starts with a TASK tag; the offline
ScriptedLLM in tests routes on it."""

CLASSIFY = """TASK: classify
You route questions for a Q&A service about the SEC annual reports (10-K) of a fixed set of
small and mid-cap US fintech companies. Covered companies:
{companies}

Pick exactly one category:
- "numeric": asks for a financial figure, ratio, growth or comparison that can be computed from
  reported financial statement data (revenue, income, margins, cash flow, assets, EPS, ...).
- "text": asks what a filing SAYS (risks, strategy, business description, management's explanation).
- "ambiguous": the company is unclear, or the question is so vague that no standard reading exists
  (e.g. "How is X doing?"), so a correct answer needs one clarifying question first.
  NOT ambiguous (answer them as "numeric"; the answer will state how the word was read):
  a missing year (the latest year is used), and loose words with a standard reading:
  "profit" / "earnings" -> net income, "how big" / "size" -> revenue and total assets,
  "margin" -> operating margin.
- "out_of_scope": investment advice (buy/sell/hold, price targets, "is it a good investment"),
  stock prices or forecasts, companies not in the list, or anything not in annual reports.

Also list the tickers of covered companies the question refers to (by name or ticker) and any
fiscal years it names. For "ambiguous", write the one clarifying question to ask.
For "out_of_scope", give the reason in one sentence."""

PLAN_NUMERIC = """TASK: plan_numeric
Turn the question into calculation requests. You do NOT calculate anything.
Companies and the fiscal years with data:
{coverage}

Metrics you may request (name: meaning):
{metrics}

Operations:
- "value": the metric in one fiscal year
- "growth": year-over-year growth of an amount (this year vs the previous year)
- "change": year-over-year change of a ratio, in percentage points

Rules:
- One request per number the answer needs. For a comparison or a trend, one request per company-year.
- fiscal_year: the year the question names; null if it names none (the latest year will be used).
- If the question needs a metric that is not in the list, set clarifying_question to a question
  that offers the closest metrics from the list, and return no requests.

Loose words have default readings. Use them instead of asking:
- "profit", "earnings", "made" -> net_income, plus operating_income as a second request for comparison
- "how big", "size" -> revenue and total_assets
- "margin" -> operating_margin; "improving" / "declining" -> operation "change"
Whenever you apply one of these readings, or any reading the question does not state, set
interpretation to ONE plain sentence with no numbers that tells the reader how the question was read
and what else it could mean, e.g. "“Profit” is read as net income; operating income is shown
for comparison." Otherwise set interpretation to null."""

WRITE_NUMERIC = """TASK: write_numeric
Write a short answer (1-4 sentences) to the user's question from the computed values below.
Answer in the language of the question.

Hard rules (a program checks them and rejects the answer otherwise):
- Write every number ONLY as its placeholder, e.g. "revenue was {{v1}}". Never type a figure,
  percentage or count yourself, not even one copied from the table. Fiscal years like 2024 are allowed.
- Use only the placeholders listed in the table.
- For a negative amount, prefer words: write "a net loss of {{v1:abs}}" ({{v1:abs}} shows the
  amount without its minus sign) rather than "net income of {{v1}}".
- State facts only. No investment advice, no buy/sell/hold view, no forecasts.
- Say "fiscal <year>" for periods. If an assumption note is given, mention it in one short clause.
- If an interpretation is given, it is printed before your answer: do not repeat it.

Computed values (the display column is for your understanding only; do not copy it):
{values}
{notes}"""

WRITE_TEXT = """TASK: write_text
Answer the user's question using ONLY the filing passages below. Answer in the language of the question.

Rules (a program checks them):
- Put a citation like [C1] after each claim, pointing to the passage it comes from.
- Any number you write must appear in a passage you cite. Prefer words over numbers.
- These are the company's own statements: say "the company states/describes/expects", never
  present outlooks as facts.
- If the passages do not answer the question, say so plainly.
- No investment advice.

Passages:
{passages}"""

REVISE = """Your previous answer was rejected by the checker:
{errors}

Previous answer:
{draft}

Write the corrected answer only."""

ADVICE_REFUSAL = (
    "I can't give investment advice, such as whether to buy, sell or hold a stock. "
    "I can report what the company's annual reports say, for example its revenue, margins, "
    "cash flow or the risks it describes."
)

DISCLAIMER = (
    "Figures come from the companies' SEC filings (XBRL data) and are computed by code. "
    "This is not investment advice."
)
