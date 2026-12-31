"""Values that a filing's statements seem to show, but that `extract_financials` did not return.

Each check needs a clue in the same filing, because most missing values are truly not reported.
Operating income, interest expense, debt flows and current assets have no check on purpose:
docs/audits/2026-12-31-read-gaps.md."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

import pandas as pd

from ._edgar_facts import EdgarFinancials, _fy_columns, _instant_columns

_MAX_ROWS = 5
_DEBT_MARGIN = 1.01

Row = tuple[str, str, float]            # (label, concept, newest value)


def _tag(concept: str) -> str:
    """The concept without its `us-gaap_` or company prefix."""
    return concept.split("_", 1)[-1]


@dataclass(frozen=True)
class Gap:
    item: str
    reason: str
    rows: tuple[Row, ...] = ()


@dataclass(frozen=True)
class _Check:
    """A missing `field` is a gap when a row of `part` matches by label or by tag."""
    item: str
    field: str
    part: str
    label: str
    not_label: str
    tag: str
    not_tag: str

    def rows(self, parts: dict[str, list[Row]]) -> tuple[Row, ...]:
        def hit(text: str, yes: str, no: str, flags: int) -> bool:
            return bool(re.search(yes, text, flags)) and not (no and re.search(no, text, flags))
        return tuple(r for r in parts[self.part] if hit(r[0], self.label, self.not_label, re.I)
                     or hit(_tag(r[1]), self.tag, self.not_tag, 0))


# Parts: the income statement, three sections of the cash-flow statement, the balance sheet, and
# its rows below total assets.
_DEBT = _Check(
    "total_debt", "total_debt", "liabilities",
    r"\bdebt\b|borrowings?|notes payable|loans? payable|senior notes|convertible notes|credit facilit"
    r"|mortgages? payable|\bbonds\b",
    "receivable|securities|invest|allowance|issuance cost|retirement",
    "Debt|Borrowings|NotesPayable|LoansPayable|LineOfCredit|LinesOfCredit|SeniorNotes|ConvertibleNotes",
    "Securities|Receivable|Issuance|Accrued|Retirement")
_CHECKS = (
    _Check("revenue", "revenue", "income",
           r"^(total )?(net )?(operating )?(revenues?|sales)\b|total (net )?revenue", "other|cost|interest",
           r"^(Revenues?($|Net|From)|SalesRevenue)", "NotFrom"),
    _Check("diluted_eps", "diluted_eps", "income", "diluted", "shares|weighted",
           "Dilut", "WeightedAverage|SharesOutstanding"),
    _Check("dep_amort", "dep_amort", "operating", "depreciation|depletion", "accumulated",
           "Depreciation|Depletion", "Accumulated"),
    _Check("stock_comp", "stock_comp", "operating",
           r"(stock|share|equity|unit)s?[- ]based|(stock|equity|share) compensation|restricted stock|stock options",
           "withh|tax|proceeds", "ShareBased|StockBased|EquityBased|StockCompensation", "Tax|Withh|Proceeds"),
    _Check("repurchases", "repurchases", "financing",
           r"(repurchas|purchas|retire|acqui|buyback|cancel|redempt|redeem)\w*.*(stock|shares|units|equity)",
           "tax|withh|proceeds|controlling|employee|issuance|early exercise",
           r"(Repurchase|Purchase|Redemption|Retirement|Cancellation).*(Stock|Equity|Shares|Units)|TreasuryStock",
           "Tax|Withh|Proceeds|ontrolling|Employee|EarlyExercis"),
    _Check("dividends_paid", "dividends_paid", "financing",
           r"dividend|distributions?\b.*(share|stock|unit|partner|member|common)",
           "noncontrolling|non-controlling|minority|equivalent|received|payable",
           "Dividend|PaymentsOfDistributions|PaymentsOfCapitalDistribution",
           "Minority|Noncontrolling|Receiv|Payable"),
    _Check("cash", "cash_and_equivalents", "balance", r"^(total )?cash\b",
           "restricted cash$|surrender|collateral", "^Cash", "Surrender|Collateral"),
    _Check("inventory", "inventory", "balance", "inventor|merchandise|materials and supplies", "",
           "Inventor", "WriteDown"),
    _DEBT,
)
# Every company has these, so a missing value is a gap without a matching row.
_CORE = (("net_income", "income"), ("operating_cash_flow", "operating"),
         ("total_assets", "balance"), ("total_equity", "balance"))


def _rows(df: pd.DataFrame, cols: list[tuple[str, str]]) -> list[tuple[bool, Row]]:
    """(is a heading, row) for each heading and each row with a newest value that is not zero."""
    out = []
    for r in df.to_dict("records") if cols else []:
        if r.get("dimension") is True:
            continue
        concept = str(r.get("concept"))
        label = r["label"] if isinstance(r.get("label"), str) else ""
        value: Any = r.get(cols[0][1])
        if "Abstract" in concept:
            out.append((True, (label, concept, 0.0)))
        elif value is not None and not pd.isna(value) and float(value):
            out.append((False, (label, concept, float(value))))
    return out


def _parts(income: pd.DataFrame, cash: pd.DataFrame, balance: pd.DataFrame) -> dict[str, list[Row]]:
    """The rows of each part. A statement without a year column has no key."""
    parts: dict[str, list[Row]] = {}
    if cols := _fy_columns(income):
        parts["income"] = [r for heading, r in _rows(income, cols) if not heading]
    if cols := _fy_columns(cash):
        parts |= {"operating": [], "investing": [], "financing": []}
        section = "operating"
        for heading, row in _rows(cash, cols):
            if heading:
                text = f"{row[0]} {row[1]}".lower()
                section = "investing" if "invest" in text else "financing" if "financ" in text else section
            else:
                parts[section].append(row)
    if cols := _instant_columns(balance):
        rows = [r for heading, r in _rows(balance, cols) if not heading]
        parts["balance"] = rows
        start = next((i + 1 for i, r in enumerate(rows) if _tag(r[1]) == "Assets"), 0)
        parts["liabilities"] = rows[start:]
    return parts


def _is_ifrs(*frames: pd.DataFrame) -> bool:
    tags = [str(c) for f in frames if "concept" in f.columns for c in f["concept"]]
    return sum(t.startswith("ifrs-full_") for t in tags) > sum(t.startswith("us-gaap_") for t in tags)


def _missing(value: Optional[Any]) -> bool:
    return value is None or value == []


def statement_gaps(ef: EdgarFinancials, income_df: pd.DataFrame, cashflow_df: pd.DataFrame,
                   balance_df: pd.DataFrame) -> tuple[list[Gap], set[str]]:
    """(gaps, items whose check had its inputs). An item that is in neither says nothing: its
    statement or a value that it needs is absent."""
    if _is_ifrs(income_df, cashflow_df, balance_df):
        return [Gap("taxonomy", "the statements use IFRS tags, and the extractor reads us-gaap tags")], {"taxonomy"}
    parts = _parts(income_df, cashflow_df, balance_df)
    checked = {"taxonomy"}
    gaps: list[Gap] = []
    for item, part in _CORE:
        if part in parts:
            checked.add(item)
            if _missing(getattr(ef, item)):
                gaps.append(Gap(item, "every company reports this value"))
    for check in _CHECKS:
        if check.part in parts:
            checked.add(check.item)
            if _missing(getattr(ef, check.field)) and (rows := check.rows(parts)):
                gaps.append(Gap(check.item, "no value, but a row has a matching name", rows[:_MAX_ROWS]))
    if ef.operating_cash_flow:
        checked.add("free_cash_flow")
        if not ef.free_cash_flow and ef.capex_gap:
            gaps.append(Gap("free_cash_flow", ef.capex_gap))
    if ef.total_debt and _DEBT.part in parts:
        checked.add("debt_too_low")
        larger = [r for r in _DEBT.rows(parts) if r[2] > ef.total_debt[0] * _DEBT_MARGIN]
        if larger:
            gaps.append(Gap("debt_too_low", f"total debt is {ef.total_debt[0]:,.0f}, but one row is larger",
                            tuple(larger[:_MAX_ROWS])))
    return gaps, checked
