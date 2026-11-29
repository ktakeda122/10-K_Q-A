"""Automatic checks of the numeric gold against the raw XBRL companyfacts.

The gold is computed with the same selection rule the system uses, so it cannot catch a fault in
that rule. These checks look at the raw facts instead and flag gold values that a human should
compare with the filing's own tables:

  mixed-filings   no single 10-K reproduces the gold value: its inputs come from different filings,
                  and at least one of them was restated (growth across a divestiture, say)
  restated        an input was reported with different values in different 10-Ks
  other-tag       another tag for the same metric, in the same filing and period, has a different value
                  (which line is "revenue" for this company?)
  low-priority    the value comes from a fallback tag near the end of the catalog's list
  large           a ratio or growth rate above 40% in size: plausible, but worth a look

No network: companyfacts are read from the SEC cache written by build_data.py.
"""
from __future__ import annotations

from dataclasses import replace

from .metrics import FactStore, NotAvailable, compute
from .xbrl import METRICS, Fact, _annual_rows

RESTATED_TOL = 0.005  # 0.5% between two filings' values for the same period
OTHER_TAG_TOL = 0.01
LARGE = 0.40


def _rows(cf: dict, fact: dict) -> list[dict]:
    m = METRICS[fact["metric"]]
    units = cf.get("facts", {}).get("us-gaap", {}).get(fact["tag"], {}).get("units", {})
    return _annual_rows(units.get(m.unit, []), m.kind)


def _same_period(r: dict, fact: dict) -> bool:
    return r.get("start") == fact["period_start"] and r["end"] == fact["period_end"]


def values_by_filing(cf: dict, fact: dict) -> dict[str, float]:
    """{accession: value} for every 10-K that reports this fact's tag and period."""
    out: dict[str, float] = {}
    for r in _rows(cf, fact):
        if _same_period(r, fact):
            out.setdefault(r.get("accn", ""), float(r["val"]))
    return out


def _differs(a: float, b: float, tol: float) -> bool:
    return abs(a - b) > tol * max(abs(a), abs(b), 1e-9)


def audit_gold(store: FactStore, companyfacts: dict[str, dict], gold: dict) -> list[tuple[str, str]]:
    """Flags for one gold entry: [(code, detail), ...]; empty = nothing suspicious found."""
    try:
        v = compute(store, "g", gold["ticker"], gold["metric"], gold["fiscal_year"], gold["operation"])
    except NotAvailable as err:
        return [("not-computable", str(err))]
    cf = companyfacts.get(gold["ticker"], {})
    flags: list[tuple[str, str]] = []

    per_input = [values_by_filing(cf, i) for i in v.inputs]
    for i, vals in zip(v.inputs, per_input):
        if len(vals) > 1 and _differs(max(vals.values()), min(vals.values()), RESTATED_TOL):
            listed = ", ".join(f"{a}: {x:,.0f}" for a, x in sorted(vals.items()))
            flags.append(("restated", f"{i['metric']} FY{i['fiscal_year']} ({i['tag']}) by filing: {listed}"))

    # Can one filing reproduce the gold value? Recompute from each filing that reports every input.
    if len({i["accn"] for i in v.inputs}) > 1:
        common = set.intersection(*(set(vals) for vals in per_input)) if per_input else set()
        same_filing = {}
        for accn in sorted(common):
            patched = [replace(Fact(**i), value=vals[accn], accn=accn) for i, vals in zip(v.inputs, per_input)]
            try:
                same_filing[accn] = compute(FactStore(patched), "g", gold["ticker"], gold["metric"],
                                            gold["fiscal_year"], gold["operation"]).value
            except NotAvailable:
                continue
        tol = 0.005 if v.unit in ("ratio", "pp", "x") else RESTATED_TOL * abs(v.value)
        if not any(abs(x - v.value) <= tol for x in same_filing.values()):
            if same_filing:
                alts = ", ".join(f"{a}: {x:.4g}" for a, x in same_filing.items())
                flags.append(("mixed-filings", f"gold {v.value:.4g} uses inputs from different 10-Ks; "
                                               f"same-filing values: {alts}"))
            else:
                flags.append(("mixed-filings", f"gold {v.value:.4g} uses inputs from different 10-Ks, and no "
                                               "single 10-K reports all of them"))

    for i in v.inputs:
        m = METRICS[i["metric"]]
        if len(m.tags) > 1 and m.tags.index(i["tag"]) >= 3:
            flags.append(("low-priority", f"{i['metric']} FY{i['fiscal_year']} from fallback tag {i['tag']}"))
        for tag in m.tags:
            if tag == i["tag"]:
                continue
            other = values_by_filing(cf, {**i, "tag": tag}).get(i["accn"])
            if other is not None and _differs(other, i["value"], OTHER_TAG_TOL):
                flags.append(("other-tag", f"{i['metric']} FY{i['fiscal_year']}: {i['tag']} = {i['value']:,.0f}, "
                                           f"but {tag} = {other:,.0f} in the same filing"))

    if v.unit in ("ratio", "pp") and abs(v.value) > LARGE:
        flags.append(("large", f"{v.value * 100:.1f}%"))
    return flags
