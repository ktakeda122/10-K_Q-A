"""Find a company's 10-K filings, download them, and cut out the Items we search.

Item boundaries in 10-K HTML are messy (a table of contents repeats every
heading), so each Item is taken as the LONGEST span from its heading to the
next Item's heading. That skips the short table-of-contents spans.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

import warnings

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from .sec_client import ARCHIVE_URL, SUBMISSIONS_URL, SecClient

SEP = r"\s*[\.:\-\u2013\u2014]?\s*"
ITEMS = {
    # item: (start pattern, end pattern). Lenient on punctuation and on the title's wording,
    # because small filers format headings in many ways (e.g. "ITEM 7.MANAGEMENT\u2019S ...").
    # Item 1 (Business) holds competition, products and customers, which MD&A rarely covers.
    # Titles vary: "Business", "Our Business" (MFIN), "Description of Business", "The Business".
    "1": (rf"item\s*1{SEP}(?:(?:description\s+of|our|the)\s+)*business",
          rf"item\s*1a{SEP}risk|item\s*2{SEP}(?:description\s+of\s+)?propert"),
    "1A": (rf"item\s*1a{SEP}risk\s+factors",
           rf"item\s*1b\b|item\s*1c\b|item\s*2{SEP}(?:description\s+of\s+)?propert"),
    "7": (rf"item\s*7{SEP}management",
          rf"item\s*7a\b|item\s*8{SEP}(?:consolidated\s+)?financial"),
    "8": (rf"item\s*8{SEP}(?:consolidated\s+)?financial\s+statements",
          rf"item\s*9{SEP}changes|item\s*9a\b"),
}
# Many small filers write "Item 8 ... see page F-1" and put the statements after Item 15.
AUDITOR_REPORT = r"report\s+of\s+independent\s+registered\s+public\s+accounting\s+firm"
FPAGES_END = r"signatures\b|exhibit\s+index\b"
MIN_ITEM_CHARS = 500
# At the start of a line, any Item heading ends the previous Item.
ANY_ITEM = r"item\s*\d{1,2}[a-c]?\b"
ITEM_TITLES = {"1": "Business", "1A": "Risk Factors", "7": "Management's Discussion and Analysis", "8": "Financial Statements"}


@dataclass
class FilingRef:
    ticker: str
    cik: int
    form: str
    accn: str
    filed: str
    report_date: str
    primary_doc: str

    @property
    def fiscal_year(self) -> int:
        return int(self.report_date[:4])

    @property
    def url(self) -> str:
        return ARCHIVE_URL.format(cik=self.cik, acc_nodash=self.accn.replace("-", ""), doc=self.primary_doc)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["fiscal_year"] = self.fiscal_year
        d["url"] = self.url
        return d


def list_annual_filings(client: SecClient, ticker: str, cik: int, years: int = 5) -> list[FilingRef]:
    """The most recent `years` original 10-K filings (amendments are skipped:
    they often hold only Part III and no financial statements)."""
    sub = client.get_json(SUBMISSIONS_URL.format(cik=cik), use_cache=False)
    recent = sub["filings"]["recent"]
    refs = []
    for form, accn, filed, rdate, doc in zip(
        recent["form"], recent["accessionNumber"], recent["filingDate"],
        recent["reportDate"], recent["primaryDocument"],
    ):
        if form == "10-K" and rdate and doc:
            refs.append(FilingRef(ticker, cik, form, accn, filed, rdate, doc))
    refs.sort(key=lambda r: r.report_date, reverse=True)
    return refs[:years]


BLOCK_TAGS = ["p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table",
              "section", "ul", "ol", "hr", "title"]
CELL_TAGS = ["td", "th"]


def html_to_text(html: str) -> str:
    """Plain text with one line per block element.

    Inline elements (span, font, b) are joined WITHOUT a separator: filers often style
    a heading in pieces ("I" + "TEM 1A", "Risk Fa" + "ctors"), and a newline between
    the pieces would break the words. Table cells are separated by a space, so
    "Item 7." and "Management's Discussion" in two cells stay on one line."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)  # inline XBRL is XHTML
        soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for tag in soup.find_all(["ix:header"]):  # inline-XBRL hidden header
        tag.decompose()
    for tag in soup.find_all(CELL_TAGS):
        tag.append(" ")
    for tag in soup.find_all(BLOCK_TAGS):
        tag.append("\n")
    text = soup.get_text("")
    text = text.replace("\xa0", " ").replace("\u200b", "")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    out, blank = [], False
    for ln in lines:
        if ln:
            out.append(ln)
            blank = False
        elif not blank:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _line(pat: str) -> str:
    """Anchor a heading pattern to the start of a line, where real headings sit."""
    return rf"(?im)^[ \t]*(?:{pat})"


def _longest_span(text: str, start_pat: str, end_pat: str, flags=re.I) -> str:
    """Longest span from a start heading to the next end heading.
    The longest one skips table-of-contents lines, which are short."""
    best, open_ended = "", ""
    for s in re.finditer(start_pat, text, flags=flags):
        e = re.search(end_pat, text[s.end():], flags=flags)
        if e:
            span = text[s.start(): s.end() + e.start()]
            if len(span) > len(best):
                best = span
        elif not open_ended:
            # No closing heading after this one: a last resort, capped so a stray
            # mention near the end cannot swallow the exhibits.
            open_ended = text[s.start(): s.start() + 200_000]
    return best or open_ended


def extract_items(text: str) -> dict[str, str]:
    """Return {item: text} for the Items found. Missing Items are left out.

    Headings are first looked for at the start of a line (so cross-references such
    as "see Item 7, Management's Discussion" inside other Items are ignored), then
    anywhere as a fallback."""
    found = {}
    for item, (start_pat, end_pat) in ITEMS.items():
        span = _longest_span(text, _line(start_pat), _line(ANY_ITEM), flags=0)
        if not re.search(_line(start_pat), text):
            # No heading at a line start at all (unusual layout): look anywhere instead.
            span = _longest_span(text, start_pat, end_pat)
        if len(span) >= MIN_ITEM_CHARS:
            found[item] = span.strip()
    if len(found.get("8", "")) < 5_000:
        # Statements placed after Item 15 ("F-pages"): from the auditor's report to the signatures.
        span = _longest_span(text, _line(AUDITOR_REPORT), _line(FPAGES_END), flags=0)
        if len(span) > len(found.get("8", "")):
            found["8"] = span[:400_000].strip()
    return found
