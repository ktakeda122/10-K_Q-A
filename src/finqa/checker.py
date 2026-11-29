"""Deterministic checks on what the LLM wrote. No model is involved here.

Numeric answers: the LLM must write every computed number as a placeholder
like {v1}. The checker rejects any other numeral (except fiscal years and the
digits inside company names, tickers and form names), then fills the
placeholders with the computed values. So the guarantee is:
    every number in a numeric answer was computed in code from SEC XBRL data.

Text answers: every [C#] citation must point at a retrieved passage, at least
one citation is required, and every number in the answer must appear in the
passages it cites.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

PLACEHOLDER = re.compile(r"\{(v\d+)(:abs)?\}")  # {v1}, or {v1:abs} for "a loss of {v1:abs}"
CITATION = re.compile(r"\[(C\d+)\]")
NUMBER = re.compile(r"(?<![\w.])[-−]?\$?\d[\d,]*(?:\.\d+)?%?")
FORM_NAMES = re.compile(r"\b10-?[KQ](?:/A)?\b|\b8-K\b|\bItem\s+\d+[A-C]?\b", flags=re.I)
ADVICE = re.compile(
    r"\b(you should (?:buy|sell|hold|invest)|we recommend (?:buying|selling)|strong buy|"
    r"price target|is a (?:good|bad|great) (?:investment|buy))\b",
    flags=re.I,
)


@dataclass
class CheckResult:
    ok: bool
    errors: list[str] = field(default_factory=list)


def _mask(text: str, protected: list[str]) -> str:
    """Blank out names and form references so their digits are not read as numbers."""
    out = FORM_NAMES.sub(" ", text)
    for p in sorted(protected, key=len, reverse=True):
        if p:
            out = re.sub(re.escape(p), " ", out, flags=re.I)
    return out


def numbers_in(text: str, protected: list[str] | None = None) -> list[str]:
    return NUMBER.findall(_mask(text, protected or []))


def _norm(n: str) -> str:
    return n.replace("−", "-").replace("$", "").replace(",", "").rstrip("%").lstrip("+")


def check_numeric_draft(draft: str, value_ids: set[str], allowed_years: set[int],
                        protected: list[str]) -> CheckResult:
    errors = []
    used = {m.group(1) for m in PLACEHOLDER.finditer(draft)}
    unknown = used - value_ids
    if unknown:
        errors.append(f"Unknown placeholders {sorted(unknown)}: use only {sorted(value_ids)}.")
    if not used:
        errors.append("The answer uses no placeholder: write each computed number as its placeholder, e.g. {v1}.")
    stray = []
    for n in numbers_in(PLACEHOLDER.sub(" ", draft), protected):
        if re.fullmatch(r"(19|20)\d\d", _norm(n)) and int(_norm(n)) in allowed_years:
            continue
        stray.append(n)
    if stray:
        errors.append(
            f"Numbers typed directly {stray}: every number must come from a placeholder "
            "(fiscal years are the only exception)."
        )
    if ADVICE.search(draft):
        errors.append("The answer reads as investment advice: state facts only, with no buy/sell/hold view.")
    return CheckResult(not errors, errors)


def render_numeric(draft: str, displays: dict[str, str]) -> str:
    def fill(m):
        shown = displays[m.group(1)]
        return shown.lstrip("-") if m.group(2) else shown
    return PLACEHOLDER.sub(fill, draft)


def check_text_draft(draft: str, passages: dict[str, str], protected: list[str]) -> CheckResult:
    errors = []
    cited = CITATION.findall(draft)
    if not cited:
        errors.append("Cite the passages you used, e.g. [C1], after each claim.")
    unknown = sorted(set(cited) - set(passages))
    if unknown:
        errors.append(f"Citations {unknown} do not match any retrieved passage ({sorted(passages)}).")
    cited_text = " ".join(passages[c] for c in set(cited) if c in passages)
    cited_numbers = {_norm(n) for n in numbers_in(cited_text)}
    missing = [n for n in numbers_in(CITATION.sub(" ", draft), protected) if _norm(n) not in cited_numbers]
    if missing:
        errors.append(f"Numbers {missing} do not appear in the passages you cited.")
    if ADVICE.search(draft):
        errors.append("The answer reads as investment advice: state facts only, with no buy/sell/hold view.")
    return CheckResult(not errors, errors)
