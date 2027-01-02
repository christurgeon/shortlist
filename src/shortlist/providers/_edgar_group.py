"""The values of the group, for a filer that reports its group statements as one member of an entity axis.

edgartools then adds the group and the parent company. Its member rows cannot repair that: two members with the same
label become one row. So this module reads the facts. See docs/audits/2027-01-02-group-as-member.md."""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Iterator, Optional

import pandas as pd

_ENTITY_AXES = {"LegalEntityAxis", "ConsolidatedEntitiesAxis", "ConsolidatedAndSeparateFinancialStatementsAxis"}
_BALANCE_TOTALS = ("ifrs-full_EquityAndLiabilities", "us-gaap_LiabilitiesAndStockholdersEquity")
_ASSETS = ("ifrs-full_Assets", "us-gaap_Assets")
_EQUITY = ("ifrs-full_Equity", "us-gaap_StockholdersEquity",
           "us-gaap_StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _facts(xb: Any, concept: str, end: str) -> Iterator[tuple[Optional[str], float]]:
    """(member, value) of each fact for the year or the balance date `end`. The member is None without a dimension.
    Leaves out facts with two dimensions, and facts on an axis that does not name an entity."""
    for wrapped in xb._find_facts_for_element(concept).values():
        fact = wrapped["fact"]
        context = xb.contexts.get(fact.context_ref)
        if context is None or fact.numeric_value is None:
            continue
        period = context.period
        if (period.get("endDate") or period.get("instant")) != end:
            continue
        start = period.get("startDate")
        if start and not 340 <= (date.fromisoformat(end) - date.fromisoformat(start)).days <= 380:
            continue
        dimensions = list((context.dimensions or {}).items())
        if not dimensions:
            yield None, float(fact.numeric_value)
        elif len(dimensions) == 1 and re.split("[:_]", dimensions[0][0])[-1] in _ENTITY_AXES:
            yield dimensions[0][1], float(fact.numeric_value)


def _group_member(xb: Any, end: str) -> Optional[str]:
    """The member with the same total assets and equity as the filer, if the filer gives no balance sheet total of its own."""
    def read(concepts: tuple[str, ...]) -> list[tuple[Optional[str], float]]:
        return [f for c in concepts for f in _facts(xb, c, end)]
    totals, assets, equity = read(_BALANCE_TOTALS), read(_ASSETS), read(_EQUITY)
    if any(member is None for member, _ in totals):
        return None

    def matches(facts: list[tuple[Optional[str], float]], own: list[tuple[Optional[str], float]]) -> set[Optional[str]]:
        printed = [v for member, v in own if member is None]
        return {m for m, v in facts if m is not None and any(abs(v - p) <= 0.001 * abs(p) for p in printed)}
    found = matches(totals, assets) & matches(equity, equity)
    return found.pop() if len(found) == 1 else None


def with_group_values(xb: Any, frames: tuple[pd.DataFrame, ...]) -> tuple[pd.DataFrame, ...]:
    """The statement frames (the balance sheet is the last one), with the value of the group in each cell for which the
    filer gives only values of members, or no value if that is not clear. The same frames if no member is the group."""
    ends = [m.group() for c in frames[-1].columns if (m := _DATE.match(str(c)))]
    if not ends or (group := _group_member(xb, ends[0])) is None:
        return frames
    out = []
    for frame in frames:
        frame = frame.copy()
        cells = [(c, m.group()) for c in frame.columns if (m := _DATE.match(str(c)))]
        for i in frame.index:
            if bool(frame.at[i, "dimension"]):
                continue
            sign = -1 if frame.at[i, "preferred_sign"] == -1 else 1
            opening = "beginning" in str(frame.at[i, "label"]).lower()   # a balance of the day before the year
            for column, end in cells:
                if pd.isna(frame.at[i, column]):
                    continue
                facts = list(_facts(xb, str(frame.at[i, "concept"]), end))
                if not facts or any(member is None for member, _ in facts):
                    continue
                values = {v for member, v in facts if member == group}
                frame.at[i, column] = sign * values.pop() if len(values) == 1 and not opening else float("nan")
        out.append(frame)
    return tuple(out)
