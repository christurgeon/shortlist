"""Pure transform: edgartools statement DataFrames -> normalized annual series.

Dependency-isolated leaf (sibling of _form4.py). Imports pandas but not edgar/httpx,
so it is unit-testable with synthetic DataFrames.

UNITS: values pass through verbatim. edgartools returns absolute USD for most
issuers but not all, and a per-issuer scale drift passes through uncaught
(docs/audits/2026-07-31-edgar-concept-match.md). Exception: `absolute_shares` corrects diluted_shares.
All series are newest-first, matching the Statements convention."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional, cast

import pandas as pd

from ..stats import (
    _FY_MAX_DAYS,
    _FY_MIN_DAYS,
    _consecutive_ends,
    accruals,
    asset_growth,
    beneish_indices,
)
from ._edgar_amort import separate_amortization
from ._edgar_capex import capex_series
from ._edgar_debt import debt_series
from ._gaap_tags import (
    COGS_TAGS,
    CONTINUING_INCOME_TAG,
    CURRENT_ASSETS_TAG,
    CURRENT_LIABILITIES_TAG,
    DEP_AMORT_TAGS,
    DILUTED_SHARES_TAG,
    GROSS_PROFIT_TAG,
    INVENTORY_BALANCE_TAG,
    LIABILITIES_TAG,
    LONG_TERM_DEBT_NONCURRENT_TAGS,
    PPE_NET_TAGS,
    RECEIVABLES_TAGS,
    RETAINED_EARNINGS_TAG,
    SGA_PART_TAGS,
    SGA_TAG,
    STOCK_COMP_TAG,
    combine_family,
    magnitude_sum,
    related,
)

# Financing tag sets are single-sourced in _gaap_tags.py (shared with _xbrl_facts.py). Edit them there.
from ._gaap_tags import (
    DEBT_ISSUANCE_TAGS as _DEBT_ISSUANCE_TAGS,
)
from ._gaap_tags import (
    DEBT_REPAYMENT_TAGS as _DEBT_REPAYMENT_TAGS,
)
from ._gaap_tags import (
    DIVIDEND_TAGS as _DIVIDEND_TAGS,
)
from ._gaap_tags import (
    REPURCHASE_TAGS as _REPURCHASE_TAGS,
)

_FY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s*\(FY\)$")
_INSTANT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")


@dataclass
class EdgarFinancials:
    fiscal_period_end: list[str] = field(default_factory=list)   # ISO dates, newest first
    revenue: list[float] = field(default_factory=list)
    net_income: list[float] = field(default_factory=list)
    operating_cash_flow: list[float] = field(default_factory=list)
    free_cash_flow: list[float] = field(default_factory=list)
    diluted_eps: list[float] = field(default_factory=list)
    diluted_shares: list[float] = field(default_factory=list)   # weighted-avg, newest-first
    operating_income: list[float] = field(default_factory=list)
    dep_amort: list[float] = field(default_factory=list)
    interest_expense: list[float] = field(default_factory=list)
    ebitda: list[float] = field(default_factory=list)   # operating_income + D&A, date-aligned
    total_debt: list[float] = field(default_factory=list)
    # The FMP-equity backfill (docs/design/STATEMENTS_MERGE.md) cannot fire on the
    # FMP-gated path, which is where a computed ROIC is needed.
    total_equity: list[float] = field(default_factory=list)
    cash_and_equivalents: list[float] = field(default_factory=list)
    total_assets: list[float] = field(default_factory=list)   # instant total assets, newest-first
    # Newest-first, /deep context only. The all-or-nothing `_series` contract makes
    # index-0 pairing with the income-statement spine safe: a gap yields [].
    inventory: list[float] = field(default_factory=list)
    stock_comp: list[float] = field(default_factory=list)   # /deep context only, on the cash-flow years
    # Computed here because each input series needs its own statement dates
    # (NI on income, CFO on cash-flow, Assets on balance-sheet instants).
    asset_growth: Optional[float] = None
    accruals: Optional[float] = None
    # Latest-FY dollar legs; the bridge divides by market_cap. shareholder_yield() takes abs().
    dividends_paid: Optional[float] = None        # latest FY, outflow magnitude
    repurchases: Optional[float] = None           # latest FY, outflow magnitude (common+preferred)
    debt_repayments: Optional[float] = None       # latest FY, outflow magnitude
    debt_issuance: Optional[float] = None          # latest FY, inflow magnitude
    # Altman Z inputs (see Statements). When set, `total_assets[0]` is at `balance_sheet_end`.
    balance_sheet_end: Optional[str] = None
    current_assets: Optional[float] = None
    current_liabilities: Optional[float] = None
    total_liabilities: Optional[float] = None
    retained_earnings: Optional[float] = None
    # stats.beneish_indices over the two newest fiscal years, or None.
    beneish_indices: Optional[dict] = None
    # Why free_cash_flow stops early or is empty, when the filing shows capex that is unclear.
    capex_gap: Optional[str] = None


# pandas types `df[key]` as a union of frame, series and array. These three state the real
# type once; they do not change what pandas returns.
def _column(df: pd.DataFrame, name: str) -> pd.Series:
    return cast(pd.Series, df[name])


def _where(df: pd.DataFrame, mask: pd.Series) -> pd.DataFrame:
    return cast(pd.DataFrame, df[mask])


def _levels(df: pd.DataFrame) -> pd.Series:
    """The `level` column as numbers, NaN where it is not one."""
    return cast(pd.Series, pd.to_numeric(df["level"], errors="coerce"))


_MAX_YEAR_DAYS = 400     # a year of 53 weeks, and a small change of the year end


def _matching_columns(df: pd.DataFrame, pattern: re.Pattern) -> list[tuple[str, str]]:
    """[(iso_date, column_name)] for columns whose name matches `pattern`, newest-first, without the ones
    that are not a year of the statement. The newest one always stays, so that no older year shows as the newest."""
    cols = sorted(((m.group(1), c) for c in df.columns if (m := pattern.match(str(c)))),
                  key=lambda t: t[0], reverse=True)
    if not cols:
        return []
    # An opening balance or one event fills few rows, and would empty every all-or-nothing `_series`.
    rows = _where(df, _column(df, "dimension") != True) if "dimension" in df.columns else df    # noqa: E712
    filled = {c: int(_column(rows, c).notna().sum()) for _, c in cols}
    fullest = max(filled.values())
    if not fullest:
        return []
    full = [cols[0], *(t for t in cols[1:] if filled[t[1]] and 2 * filled[t[1]] >= fullest)]
    for newer, older in zip(full, full[1:], strict=False):
        # An empty column here stands for a real year, and no year may be skipped.
        if (date.fromisoformat(newer[0]) - date.fromisoformat(older[0])).days > _MAX_YEAR_DAYS:
            return [t for t in cols if t[0] >= full[-1][0]]
    return full


def _fy_columns(df: pd.DataFrame) -> list[tuple[str, str]]:
    """[(iso_date, column_name)] for FY columns, sorted newest-first."""
    return _matching_columns(df, _FY_RE)


def _instant_columns(df: pd.DataFrame) -> list[tuple[str, str]]:
    """[(iso_date, column_name)] for balance-sheet INSTANT columns (plain ISO dates,
    no '(FY)' suffix — edgartools labels balance-sheet periods that way), newest-first."""
    return _matching_columns(df, _INSTANT_RE)


def _value(row: pd.Series, col: str) -> Optional[float]:
    v = row.get(col)
    return None if v is None or pd.isna(v) else float(v)


def _sum_rows(rows: list[Optional[pd.Series]], cols: list[tuple[str, str]]) -> list[float]:
    """Per column, the sum of the `rows` that have a value. Returns [] when any column
    has none (don't half-fill, matching _series)."""
    tagged = [r for r in rows if r is not None]
    if not tagged or not cols:
        return []
    out = []
    for _, col in cols:
        present = [v for r in tagged for v in [_value(r, col)] if v is not None]
        if not present:
            return []
        out.append(sum(present))
    return out


def _row_by_standard_concept(df: pd.DataFrame, concept: str) -> Optional[pd.Series]:
    if "standard_concept" not in df.columns:
        return None
    hit = _where(df, _column(df, "standard_concept") == concept)
    if hit.empty:
        return None
    # standard_concept is a lossy bucket. Two failure modes:
    #   1. Non-cash supplemental notes (e.g. unpaid capex accruals tagged as
    #      CapitalExpenses) make FCF exceed OCF. They sit under a Noncash/Disclosure
    #      parent abstract, so drop them first.
    #   2. Nested child line items (e.g. working-capital children tagged as operating
    #      cash flow) hide the real subtotal. Prefer the minimum level.
    if "parent_abstract_concept" in hit.columns:
        pac = _column(hit, "parent_abstract_concept").astype(str).str.lower()
        cash_flow = _where(hit, ~pac.str.contains("noncash|disclosure|supplemental", regex=True))
        if not cash_flow.empty:
            hit = cash_flow
    if "level" in hit.columns:
        lvl = _levels(hit)
        if lvl.notna().any():
            # Positional, not `.loc[lvl.idxmin()]`: on a duplicated index `.loc` returns a
            # DataFrame, which breaks `_series()` and silently drops the ticker's whole
            # statements payload.
            return hit.iloc[int((lvl.to_numpy() == lvl.min()).nonzero()[0][0])]
    return hit.iloc[0]


_NET_INCOME_LABEL = re.compile(r"net (?:income|loss|earnings|income \(loss\)|\(loss\) income)", re.I)
_MINORITY_TOTAL = ("ifrs-full_ProfitLossAttributableToNoncontrollingInterests", "us-gaap_NetIncomeLossAttributableToNoncontrollingInterest")
_MINORITY_PROFIT = re.compile(
    r"(?:(?:ProfitLoss|us-gaap_NetIncomeLoss)\w*AttributableTo\w*(?<!And)NoncontrollingInterests?"
    r"|us-gaap_IncomeLossFromContinuingOperationsAttributableToNoncontrollingEntity"
    r"|(?:Noncontrolling|Minority)InterestInNetIncomeLoss\w*(?<!Abstract))$")


def _row_profit_of_the_parent(df: pd.DataFrame) -> Optional[pd.Series]:
    """A total profit under another tag, less the printed part of the minority owners. A year in which that part
    is blank stays blank. None when the filing prints no such total."""
    if not {"concept", "label"} <= set(df.columns):
        return None
    flat = _where(df, _column(df, "dimension") != True) if "dimension" in df.columns else df    # noqa: E712
    concept = _column(flat, "concept").astype(str)
    total = _where(flat, concept.isin(("ifrs-full_ProfitLoss", "us-gaap_ProfitLoss")))
    if total.empty and not concept.str.contains("DiscontinuedOperation").any():
        named = _column(flat, "label").astype(str).str.strip().map(lambda x: bool(_NET_INCOME_LABEL.fullmatch(x)))
        total = _where(flat, concept.str.startswith("us-gaap_IncomeLossFromContinuingOperations") & named)
    if total.empty:
        return None
    row = total.iloc[0].copy()
    sign = -1 if row.get("preferred_sign") == -1 else 1
    parts = _where(flat, concept.isin(_MINORITY_TOTAL))
    if parts.empty:
        parts = _where(flat, concept.str.contains(_MINORITY_PROFIT))
    for _, part in parts.drop_duplicates("concept").iterrows():
        part_sign = -1 if part.get("preferred_sign") == -1 else 1
        for _, col in _fy_columns(df):
            whole, minority = _value(row, col), _value(part, col)
            row[col] = None if whole is None or minority is None else whole - sign * part_sign * minority
    return row


def _with_right_signs(income_df: pd.DataFrame, cashflow_df: pd.DataFrame) -> pd.DataFrame:
    """The income statement, with the rows turned that a filer stores with the opposite sign (a loss as a positive
    number). `preferred_sign` alone does not show it, so the cash-flow statement must have the opposite sign."""
    cols, cash_cols = _fy_columns(income_df), _fy_columns(cashflow_df)
    row = _row_net_income(income_df) if cols and "preferred_sign" in income_df.columns else None
    if row is None or not cash_cols or row.get("preferred_sign") != -1 or cols[0][0] != cash_cols[0][0]:
        return income_df
    start = _rows_by_concept(cashflow_df, ("us-gaap_NetIncomeLoss", "us-gaap_ProfitLoss", "ifrs-full_ProfitLoss"))
    profit, cash_profit = _value(row, cols[0][1]), _value(start[0], cash_cols[0][1]) if start else None
    if not profit or not cash_profit or profit * cash_profit > 0:
        return income_df
    turned, names = income_df.copy(), [c for _, c in cols]
    mark = turned["preferred_sign"] == -1
    turned.loc[mark, names] = -turned.loc[mark, names].apply(pd.to_numeric, errors="coerce")
    turned.loc[mark, "preferred_sign"] = 1
    return turned


def _row_net_income(df: pd.DataFrame) -> Optional[pd.Series]:
    """Net-income row, in preference order: raw `us-gaap_NetIncomeLoss` (stable where the bucket name drifts
    across edgartools releases); the "NetIncome" or "NetIncomeLoss" bucket; the share of the common holders;
    and a total profit less the part of the minority owners."""
    if "concept" in df.columns:
        tagged = _column(df, "concept").astype(str) == "us-gaap_NetIncomeLoss"
        hit = _where(df, tagged & (_column(df, "dimension") != True) if "dimension" in df.columns else tagged)    # noqa: E712
        if not hit.empty:
            return hit.iloc[0]
        df = _where(df, _column(df, "concept").astype(str) != "us-gaap_IncomeLossAttributableToParent")  # often before tax
    for sc in ("NetIncome", "NetIncomeLoss"):
        row = _row_by_standard_concept(df, sc)
        if row is not None:
            return row
    rows = _rows_by_concept(df, ("us-gaap_NetIncomeLossAvailableToCommonStockholdersBasic",))
    return rows[0] if rows else _row_profit_of_the_parent(df)


def _overlap_groups(facts: dict[str, float], face: list[tuple[str, float]]
                   ) -> list[tuple[dict[str, float], list[float]]]:
    """Connected groups of unparented facts and face lines, linked only through a fact
    (`related`): ({tag: value} facts, [face values]). A face line no fact relates to is
    its own group with no facts."""
    tags = list(facts)
    group = list(range(len(tags)))

    def root(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    for i, a in enumerate(tags):
        for j in range(i):
            if related(a, tags[j]):
                group[root(i)] = root(j)
    hits = [[i for i, u in enumerate(tags) if related(t, u)] for t, _ in face]
    for ix in hits:
        for i in ix[1:]:
            group[root(i)] = root(ix[0])
    out: dict[int, tuple[dict[str, float], list[float]]] = {}
    for i, t in enumerate(tags):
        out.setdefault(root(i), ({}, []))[0][t] = facts[t]
    loose = []
    for (_, v), ix in zip(face, hits, strict=True):
        if ix:
            out[root(ix[0])][1].append(v)
        else:
            loose.append(({}, [v]))
    return [*out.values(), *loose]


def _concept_family_latest(df: pd.DataFrame, suffixes: tuple[str, ...],
                           cols: list[tuple[str, str]]) -> Optional[float]:
    """Latest-FY value of a us-gaap concept family on the cash-flow statement. Matches
    the raw `concept` column, not `standard_concept`, which mislabels financing rows.

    Dimensional rows are excluded, and so are rows whose `parent_concept` is another
    member with a value (components of the filer's own subtotal). Lines with a known
    calc parent add as magnitudes; rows without one (no `parent_concept` column, or a
    null value) are combined by `combine_family` as possibly overlapping facts. Where
    such facts overlap parented lines, that group counts once, by the larger of the two.

    Returns None when no member is tagged, or when `df` lacks the latest column (`cols` can
    come from the income statement). The value is verbatim and signed as edgartools presents
    it (outflows negative)."""
    if "concept" not in df.columns or not cols:
        return None
    _, latest_col = cols[0]                          # cols are newest-first
    if latest_col not in df.columns:
        return None
    rows = df.copy()
    if "dimension" in rows.columns:
        rows = _where(rows, _column(rows, "dimension") != True)      # noqa: E712 — drop dimensional breakdowns
    members = {f"us-gaap_{s}" for s in suffixes}
    hit = _where(rows, _column(rows, "concept").astype(str).isin(members)
                 & _column(rows, latest_col).notna())
    if hit.empty:
        return None
    if "parent_concept" in hit.columns:
        present = set(_column(hit, "concept").astype(str))
        hit = _where(hit, ~_column(hit, "parent_concept").astype(str).isin(present))
        unparented = _column(hit, "parent_concept").isna()
    else:
        unparented = pd.Series(True, index=hit.index)
    values: dict[str, float] = {}
    for c, v in zip(hit.loc[unparented, "concept"].astype(str), hit.loc[unparented, latest_col],
                    strict=True):
        tag = c.removeprefix("us-gaap_")
        values[tag] = values.get(tag, 0.0) + float(v)
    face = [(c.removeprefix("us-gaap_"), float(v)) for c, v in
            zip(hit.loc[~unparented, "concept"].astype(str), hit.loc[~unparented, latest_col],
                strict=True)]
    parts = []
    for facts, lines in _overlap_groups(values, face):
        combined = combine_family(facts)
        if combined is None:
            parts.extend(lines)
            continue
        # Face lines add to each other; unparented facts that overlap them may repeat or
        # aggregate them, so the group counts once, by the larger reading.
        parts.append(max(magnitude_sum(lines), combined, key=abs) if lines else combined)
    return magnitude_sum(parts)


def _row_diluted_eps(df: pd.DataFrame) -> Optional[pd.Series]:
    if "label" not in df.columns:
        return None
    for _, r in df.iterrows():
        lbl = str(r.get("label", "")).lower()
        if "diluted" in lbl and "per share" in lbl and "undiluted" not in lbl and "WeightedAverage" not in str(r.get("concept", "")):
            return r
    return None


def _row_diluted_shares(df: pd.DataFrame) -> Optional[pd.Series]:
    """Weighted-average diluted share-count row, distinct from the per-share EPS row.
    Requires the plural "shares". Do not exclude "per share": that would drop
    legitimate "shares used in computing ... per share" count rows. Returns the first
    canonical (weighted / used in computation / outstanding) row, else the first
    diluted-shares row seen. A concept without "WeightedAverage" is not accepted: it is mostly an
    amount per share or an amount of money."""
    if "label" not in df.columns:
        return None
    fallback = None
    for _, r in df.iterrows():
        lbl = str(r.get("label", "")).lower()
        if "diluted" not in lbl or "shares" not in lbl or "undiluted" in lbl:
            continue
        concept = r.get("concept")
        if isinstance(concept, str) and concept and "WeightedAverage" not in concept:
            continue
        if "weighted" in lbl or "used in comput" in lbl or "outstanding" in lbl:
            return r
        if fallback is None:
            fallback = r
    return fallback


def _end_map(row: Optional[pd.Series],
             cols: list[tuple[str, str]]) -> dict[str, float]:
    """{iso_end: float} for the columns this row populates. Tolerates gaps, unlike
    _series. Aligns NI/CFO/Assets by their own statement dates."""
    if row is None:
        return {}
    out: dict[str, float] = {}
    for iso, col in cols:
        v = row.get(col)
        if v is not None and not pd.isna(v):
            out[iso] = float(v)
    return out


def _series(row: Optional[pd.Series], fy_cols: list[tuple[str, str]]) -> list[float]:
    if row is None:
        return []
    out = []
    for _, col in fy_cols:
        v = row.get(col)
        if v is None or pd.isna(v):
            return []  # incomplete series -> treat as absent (don't half-fill)
        out.append(float(v))
    return out


# Match on raw `concept`, not `label` (filer presentation text varies and extracts
# empty for some issuers) and not `standard_concept` (bucket names drift across
# edgartools releases: docs/audits/2026-07-12-accruals-leg-disable.md).
_DILUTED_SHARES_CONCEPTS = (f"us-gaap_{DILUTED_SHARES_TAG}",)
_DILUTED_EPS_CONCEPTS = ("us-gaap_EarningsPerShareDiluted",)


def _rows_by_concept(df: pd.DataFrame, concepts: tuple[str, ...]) -> list[pd.Series]:
    """Non-dimensional rows whose raw `concept` exactly equals one of `concepts`.
    Matching the raw tag, not `label`, is what separates rows that filers label
    identically (for example basic and continuing-ops diluted EPS).

    Returns only rows at the minimum `level`, as `_row_by_standard_concept` does.
    Deeper children are dropped, not kept as later candidates. A sparse min-level
    total falls through to the label scan, which is level-blind
    (`_row_diluted_eps`/`_row_diluted_shares` ignore `level`) and so can return a
    deeper child. This function does not guard against that.

    Indexing is positional (`.iloc` + a boolean mask). `.loc` on a duplicated index
    returns a cartesian expansion with inverted order, which reintroduces the
    child-first bug the min-level rule prevents."""
    if "concept" not in df.columns:
        return []
    rows = df
    if "dimension" in rows.columns:
        rows = _where(rows, _column(rows, "dimension") != True)      # noqa: E712 — drop breakdowns
    col = _column(rows, "concept").astype(str)
    out: list[pd.Series] = []
    for c in concepts:
        hit = _where(rows, col == c)
        if hit.empty:
            continue
        if "level" in hit.columns:
            lvl = _levels(hit)
            if lvl.notna().any():
                hit = hit.iloc[(lvl.to_numpy() == lvl.min()).nonzero()[0]]
        out.extend(hit.iloc[i] for i in range(len(hit)))
    return out


# Totals that edgartools' bucket misses: it also tags reconciling lines and components
# with the same standard_concept, sometimes shallower than the total, or leaves the
# total unbucketed. Raw tags in priority order.
_OCF_TOTAL = "us-gaap_NetCashProvidedByUsedInOperatingActivities"
# Continuing operations first: capex is continuing-only, so FCF must be too. Accruals
# keeps the total because net income includes discontinued operations.
_OPERATING_CASH_FLOW_CONCEPTS = (
    "us-gaap_NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", _OCF_TOTAL)
_CLASS_AXES = ("us-gaap:StatementClassOfStockAxis", "ifrs-full:ClassesOfShareCapitalAxis")
_CLASS_EPS_CONCEPTS = (*_DILUTED_EPS_CONCEPTS, "ifrs-full_DilutedEarningsLossPerShare")
_CLASS_SHARES_CONCEPTS = (*_DILUTED_SHARES_CONCEPTS, "ifrs-full_AdjustedWeightedAverageShares")
_COMMON_MEMBERS = ("us-gaap_CommonStockMember", "us-gaap_CommonClassAMember")
_COMMON_LABEL = re.compile(r"\s*(class a |common (stock|shares))(?!.*(class b|preferred))|\s*class a\s*$", re.I)


def _class_members(df: pd.DataFrame, fy_cols: list[tuple[str, str]]) -> list[pd.Series]:
    """The share-class rows of diluted EPS when the row without a dimension is their sum in some year, or the value of the
    common stock with the opposite sign, else []. edgartools makes that sum when a filer reports no total."""
    if "dimension_axis" not in df.columns or not fy_cols:
        return []
    totals = next((t for row in _rows_by_concept(df, _CLASS_EPS_CONCEPTS) if fy_cols[0][0] in (t := _end_map(row, fy_cols))), {})
    hit = _where(df, _column(df, "concept").isin(_CLASS_EPS_CONCEPTS) & _column(df, "dimension_axis").isin(_CLASS_AXES)
                 & _column(df, fy_cols[0][1]).notna())
    members = [hit.iloc[i] for i in range(len(hit))]
    for end, total in totals.items():
        by_member = [(m.get("dimension_member"), v) for m in members if (v := _end_map(m, fy_cols).get(end))]
        values = [v for _, v in by_member]
        if len(values) > 1 and total not in values and abs(sum(values) - total) <= 0.011:
            return members
        if total and any(name in _COMMON_MEMBERS and v == -total for name, v in by_member):
            return members
    return []


def _is_per_share(eps: list[float], net_income: list[float]) -> bool:
    """False if an EPS of 1,000 or more means a handful of shares: a wrong unit, or the few shares before a listing.
    A real EPS can be very large (Berkshire Hathaway A)."""
    return not any(abs(e) >= 1000 and abs(ni / e) < 10_000 for e, ni in zip(eps, net_income, strict=False))


def _shares_of_all_classes(df: pd.DataFrame, fy_cols: list[tuple[str, str]], fin: EdgarFinancials) -> list[float]:
    """`fin.diluted_shares`, or the one class count or sum of the classes that agrees with net income / EPS in every year, if
    the present count does not: it can hold a class twice, or only one class. No change if that is not clear."""
    def agrees(shares: list[float], rounding: float = 0.0) -> bool:
        return len(shares) == len(fin.net_income) == len(fin.diluted_eps) and all(
            abs(n * e - ni) <= 0.03 * abs(ni) + rounding * n for n, e, ni in zip(shares, fin.diluted_eps, fin.net_income, strict=True))
    # EPS has two decimals, so an EPS of some cents is not exact enough to refuse the present count.
    if "dimension_axis" not in df.columns or not fin.diluted_shares or agrees(fin.diluted_shares, rounding=0.005):
        return fin.diluted_shares
    by_class = _column(df, "dimension_axis").isin(_CLASS_AXES)
    # A class without earnings stands for partnership units, which the count of the other class leaves out.
    if (_column(_where(df, by_class & _column(df, "concept").isin(_CLASS_EPS_CONCEPTS)), fy_cols[0][1]) == 0).any():
        return fin.diluted_shares
    hit = _where(df, by_class & _column(df, "concept").isin(_CLASS_SHARES_CONCEPTS))
    classes = [v for _, row in hit.drop_duplicates("dimension_member").iterrows() if (v := _series(row, fy_cols))]
    found = {tuple(v) for v in [*classes, [sum(year) for year in zip(*classes, strict=True)]] if agrees(v)}
    return list(found.pop()) if len(found) == 1 else fin.diluted_shares


def _common_class(members: list[pd.Series], fy_cols: list[tuple[str, str]]) -> Optional[pd.Series]:
    """Common stock or Class A, whichever ticker was asked for: the frames do not name the ticker's class.
    Any class when all have the same values."""
    for row in members:
        if row.get("dimension_member") in _COMMON_MEMBERS:
            return row
    for row in members:
        if _COMMON_LABEL.match(str(row.get("label", ""))):
            return row
    return members[0] if len({tuple(_end_map(r, fy_cols).items()) for r in members}) == 1 else None


_REVENUE_CONCEPTS = ("us-gaap_Revenues", "us-gaap_RevenuesNetOfInterestExpense")
_BANK_REVENUE_PARTS = ("us-gaap_InterestIncomeExpenseNet", "us-gaap_NoninterestIncome")


def _row_by_concept_or_bucket(df: pd.DataFrame, concepts: tuple[str, ...], bucket: str,
                              fy_cols: list[tuple[str, str]]) -> Optional[pd.Series]:
    """First non-dimensional raw-concept row with a complete series. None when a raw row
    exists but none is complete. The `standard_concept` bucket row only when the filer
    tags none of `concepts`: its min-level pick is the path that reads the wrong line."""
    rows = _rows_by_concept(df, concepts)
    for row in rows:
        if _series(row, fy_cols):
            return row
    return None if rows else _row_by_standard_concept(df, bucket)


def _revenue(df: pd.DataFrame, fy_cols: list[tuple[str, str]]) -> list[float]:
    """Revenue, newest first, or []. A bank without a tagged total gets net interest income plus noninterest income,
    because its bucket row, if it has one, is only one kind of fee."""
    series = _series(_row_by_concept_or_bucket(df, _REVENUE_CONCEPTS, "Revenue", fy_cols), fy_cols)
    parts = [_rows_by_concept(df, (tag,)) for tag in _BANK_REVENUE_PARTS]
    if _rows_by_concept(df, _REVENUE_CONCEPTS) or not all(parts):
        return series
    interest, other = (_series(rows[0], fy_cols) for rows in parts)
    total = [i + o for i, o in zip(interest, other, strict=True)] if interest and other else []
    # A large loss on securities can make the sum negative, which is no base for growth or a margin.
    return total if all(t > 0 for t in total) else []


_ONE_TIME_DEBT_COST = re.compile("Extinguishment|AmortizationOfFinancingCosts")
_INTEREST_EXPENSE_LABEL = re.compile(r"(total |net )?interest expense(, net)?( \(notes? [^)]*\))?", re.I)


_NET_INTEREST = re.compile("InterestIncomeExpense|InterestRevenueExpense")


def _tagged_value(row: pd.Series, fy_cols: list[tuple[str, str]]) -> Optional[float]:
    """The newest value with the sign of the tag, not of the printed page, or None when the sign is not known."""
    value, sign = _value(row, fy_cols[0][1]), row.get("preferred_sign")
    return value * sign if value is not None and sign in (1, -1) else None


def _interest_row_is_refused(row: pd.Series, fy_cols: list[tuple[str, str]]) -> bool:
    concept = str(row["concept"])
    if _ONE_TIME_DEBT_COST.search(concept):
        return True
    return _NET_INTEREST.search(concept) is not None and (_tagged_value(row, fy_cols) or 0.0) > 0


def _row_interest_expense(df: pd.DataFrame, fy_cols: list[tuple[str, str]]) -> Optional[pd.Series]:
    """The yearly interest cost, or None. The bucket also holds parts, losses on repaid debt and net interest income. In
    order: a printed total, the bucket, a row with the plain label under any tag, and a net tag that shows a cost."""
    if not fy_cols or not {"concept", "label"} <= set(df.columns):
        return _row_by_standard_concept(df, "InterestExpense")
    df = _where(df, pd.Series([not _interest_row_is_refused(r, fy_cols) for _, r in df.iterrows()], index=df.index, dtype=bool))
    flat = _where(df, _column(df, "dimension") != True) if "dimension" in df.columns else df    # noqa: E712
    rows = [(str(r["label"]).strip().lower(), r) for _, r in flat.iterrows() if _value(r, fy_cols[0][1]) is not None]
    for label, row in rows:
        if label == "total interest expense" or str(row["concept"]) == "us-gaap_InterestExpenseOperating":
            return row
    if (bucket := _row_by_standard_concept(df, "InterestExpense")) is not None:
        return bucket
    for label, row in rows:
        if _INTEREST_EXPENSE_LABEL.fullmatch(label):
            return row
    for label, row in rows:
        if str(row["concept"]) == "us-gaap_InterestIncomeExpenseNet" and "other" not in label and (_tagged_value(row, fy_cols) or 0.0) < 0:
            return row
    return None


def _row_total_assets(df: pd.DataFrame) -> Optional[pd.Series]:
    """The tagged total, which can have gaps, or None. The `Assets` bucket also holds subtotals, so it
    serves only a frame without raw tags."""
    if "concept" not in df.columns:
        return _row_by_standard_concept(df, "Assets")
    return next(iter(_rows_by_concept(df, ("us-gaap_Assets", "ifrs-full_Assets"))), None)


def _series_by_concept_or_label(df: pd.DataFrame, concepts: tuple[str, ...],
                                label_picker: Callable[[pd.DataFrame], Optional[pd.Series]],
                                fy_cols: list[tuple[str, str]]) -> list[float]:
    """Value-aware pick. A concept row wins only if it yields a complete series;
    otherwise fall through to the next candidate, then the label scan. Keying on
    row presence would let a sparse concept row shadow a working label row."""
    for row in _rows_by_concept(df, concepts):
        series = _series(row, fy_cols)
        if series:
            return series
    return _series(label_picker(df), fy_cols)


# Equity is a concept family: some filers carry only `StockholdersEquity`, some only the
# NCI-inclusive tag, some both. `standard_concept` cannot express it.
#
# Parent-only first, deliberately: FMP supplies parent-only equity and EDGAR outranks FMP
# in `_merge_statements`. Preferring the NCI-inclusive tag would make one field mean two
# things by winning source and would pre-empt the FMP backfill
# (docs/design/STATEMENTS_MERGE.md). The NCI-inclusive tag is the fallback.
#
# Not a sum: a filer reporting both variants would double-count.
_EQUITY_CONCEPTS = (
    "us-gaap_StockholdersEquity",
    "us-gaap_StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
)


_CASH_CONCEPTS = ("us-gaap_CashAndCashEquivalentsAtCarryingValue", "us-gaap_Cash")
_PLAIN_CASH = re.compile(r"(total )?cash,?( and( cash)?| cash) equivalents\b", re.I)
_NOT_PLAIN_CASH = re.compile(r"(?<!un)restricted|segregated|variable interest entities$|marketable sec|investments", re.I)
_NOT_BUCKET_CASH = re.compile(r"(?<!un)restricted|segregated|marketable|due from", re.I)
_CASH_PART = "us-gaap_CashAndDueFromBanks"


_RESTRICTED = re.compile(r"\brestricted", re.I)


def _row_cash(df: pd.DataFrame, cols: list[tuple[str, str]]) -> Optional[pd.Series]:
    """Cash and equivalents, or None. The bucket also holds securities, deposits and a bank's cash on hand, so without
    a standard tag the label decides. An IFRS filer keeps the bucket."""
    bucket = _row_by_concept_or_bucket(df, _CASH_CONCEPTS, "CashAndMarketableSecurities", cols)
    if not {"concept", "label"} <= set(df.columns) or _rows_by_concept(df, _CASH_CONCEPTS):
        return bucket
    if _column(df, "concept").astype(str).str.startswith("ifrs-full_").any():
        return bucket

    def label(row: pd.Series) -> str:
        return " ".join(str(row["label"]).split())

    rows = _where(df, _column(df, "dimension") != True) if "dimension" in df.columns else df    # noqa: E712
    plain = [row for _, row in rows.iterrows()
             if _PLAIN_CASH.match(label(row)) and not _NOT_PLAIN_CASH.search(label(row)) and _series(row, cols)]
    plain = [row for row in plain if label(row).lower().startswith("total")] or plain
    above = dict(zip(rows.index[1:], rows["label"], strict=False))
    if any(_RESTRICTED.search(str(above.get(row.name))) for row in plain):
        return None     # the total includes restricted cash
    plain = [row for row in plain if str(row["concept"]) != _CASH_PART] or plain
    if plain:
        return plain[0] if len({tuple(_series(row, cols)) for row in plain}) == 1 else None
    if bucket is None or str(bucket["concept"]) == _CASH_PART:
        return None
    name = label(bucket).lower()
    return bucket if name.startswith("cash") and not _NOT_BUCKET_CASH.search(name) else None

# Company-extension tags (e.g. `de_LongTermDebtAndFinanceLeasesNoncurrent`,
# `ufpt_PaymentsToAcquirePropertyAndEquipmentNet`) get no standard_concept, so the
# bucket misses them. The patterns match the local name in any non-us-gaap namespace and
# exclude names for adjustments (issuance costs, fair value) or capex accruals.
_EXTENSION_LONG_TERM_DEBT = re.compile(
    r"^(?!us-gaap_)[A-Za-z0-9-]+_"
    r"(?!\w*(?:Unamortized|IssuanceCost|Discount|Premium|FairValue|RelatedPart))"
    r"LongTermDebt\w*Noncurrent$")
_EXTENSION_CAPEX = re.compile(
    r"^(?!us-gaap_)[A-Za-z0-9-]+_"
    r"(?!\w*(?:AccountsPayable|Accrued|Incurred|Unpaid|NotYetPaid))"
    r"PaymentsToAcquireProperty(?:PlantAnd|And)Equipment\w*$")

_CAPITAL_IMPROVEMENTS = re.compile(r"^us-gaap_PaymentsForCapitalImprovements$")
# A payment for physical property under any other tag. Beside one, `_CAPITAL_IMPROVEMENTS` is
# only a part of capex (real estate, timber), or not capex at all. Software is not listed:
# FCF ignores a separate software row for every filer.
_OTHER_PROPERTY_PAYMENT = re.compile(
    r"^(?!us-gaap_PaymentsForCapitalImprovements$)[A-Za-z0-9-]+_"
    r"(?!Proceeds|\w*(?:ProceedsFromSale|Noncash|NonCash|AccountsPayable|Accrued|Incurred|Unpaid"
    r"|NotYetPaid|IntellectualProperty))"
    r"\w*(?:Propert(?:y|ies)|RealEstate|Equipment|Timberland|Construction|ProductiveAssets"
    r"|CapitalExpenditure|Improvement|CapitalDevelopment|Land(?![a-z])|Building|Vessel|Aircraft"
    r"|Mining|Furniture)")


def _extension_rows(df: pd.DataFrame, extension: re.Pattern) -> pd.DataFrame:
    """Non-dimensional, non-supplemental rows whose raw `concept` matches `extension`."""
    if "concept" not in df.columns:
        return df.iloc[0:0]
    hit = _where(df, _column(df, "concept").astype(str).str.match(extension))
    if "dimension" in hit.columns:
        hit = _where(hit, _column(hit, "dimension") != True)      # noqa: E712 — drop breakdowns
    if "parent_abstract_concept" in hit.columns:
        pac = _column(hit, "parent_abstract_concept").astype(str).str.lower()
        hit = _where(hit, ~pac.str.contains("noncash|disclosure|supplemental", regex=True))
    return hit


def _row_by_bucket_or_extension(df: pd.DataFrame, bucket: str,
                                extension: re.Pattern) -> Optional[pd.Series]:
    """The `bucket` row; else the single `_extension_rows` match. None when the bucket
    is absent and the extension match is not unique."""
    row = _row_by_standard_concept(df, bucket)
    if row is not None:
        return row
    hit = _extension_rows(df, extension)
    return hit.iloc[0] if len(hit) == 1 else None


def _row_capex(df: pd.DataFrame) -> Optional[pd.Series]:
    """The fallback for `capex_series`, a single payment row: the bucket or extension row, else `_CAPITAL_IMPROVEMENTS` when
    it is the statement's only payment for property. None when capex is absent or split."""
    if "concept" in df.columns:
        # The bucket also holds this positive noncash accrual, which would make FCF exceed OCF.
        df = df.loc[df["concept"].astype(str) != "us-gaap_CapitalExpendituresIncurredButNotYetPaid"]
    row = _row_by_bucket_or_extension(df, "CapitalExpenses", _EXTENSION_CAPEX)
    if row is not None:
        return row
    hit = _extension_rows(df, _CAPITAL_IMPROVEMENTS)
    if len(hit) != 1:
        return None
    if "parent_abstract_concept" in df.columns:
        # Operating and financing rows can also name property. A row that shares the parent
        # always counts, because edgartools can nest investing rows under another section.
        parents = df["parent_abstract_concept"].astype(str)
        same = parents == str(hit["parent_abstract_concept"].iloc[0])
        df = df.loc[same | ~parents.str.contains("Operating|Financing|Reconcile")]
    return hit.iloc[0] if _extension_rows(df, _OTHER_PROPERTY_PAYMENT).empty else None


def _total_equity_series(df: pd.DataFrame, cols: list[tuple[str, str]]) -> list[float]:
    """Total equity, newest-first, aligned to the balance sheet's instant columns.

    Uses `_rows_by_concept`: exact `concept` equality (so
    `us-gaap_LiabilitiesAndStockholdersEquity`, which equals total assets, never
    matches), no dimensional rows, and the minimum level (a nested child would read
    equity far too small and ROIC far too large).

    A sparse row does not shadow a later concept with a complete series. There is no
    label-scan fallback, so an exhausted family yields [].

    Consumed by the computed ROIC in `bridge.py`
    (docs/audits/2026-08-10-roic-proxy-and-edgar-equity-design.md)."""
    for row in _rows_by_concept(df, _EQUITY_CONCEPTS):
        series = _series(row, cols)
        if series:
            return series
    return []


def _instant_value(df: pd.DataFrame, concept: str, col: str) -> Optional[float]:
    """The value of raw `concept` in `col` across its non-dimensional min-level rows.
    None when absent, or when those rows disagree."""
    vals = {float(v) for r in _rows_by_concept(df, (concept,))
            if (v := r.get(col)) is not None and not pd.isna(v)}
    return vals.pop() if len(vals) == 1 else None


def _altman_balance(df: pd.DataFrame, col: str,
                    total_assets: Optional[float]) -> Optional[tuple[float, float, float, float]]:
    """(current assets, current liabilities, total liabilities, retained earnings) at one
    instant, or None if any is missing. When the filer presents no `Liabilities` row, total
    liabilities is assets minus equity (NCI-inclusive first), which counts mezzanine equity
    as a liability."""
    ca = _instant_value(df, f"us-gaap_{CURRENT_ASSETS_TAG}", col)
    cl = _instant_value(df, f"us-gaap_{CURRENT_LIABILITIES_TAG}", col)
    re_ = _instant_value(df, f"us-gaap_{RETAINED_EARNINGS_TAG}", col)
    tl_concept = f"us-gaap_{LIABILITIES_TAG}"
    tl = _instant_value(df, tl_concept, col)
    if tl is None and total_assets is not None and not _rows_by_concept(df, (tl_concept,)):
        for concept in reversed(_EQUITY_CONCEPTS):
            eq = _instant_value(df, concept, col)
            if eq is not None:
                tl = total_assets - eq
                break
    if total_assets is None or ca is None or cl is None or tl is None or re_ is None:
        return None
    return ca, cl, tl, re_


_Pair = tuple[float, float]


def _concept_pair(df: pd.DataFrame, concepts: tuple[str, ...],
                  cols: tuple[str, str]) -> Optional[_Pair]:
    """(latest, prior) from the first raw concept in `concepts` that has a value in both
    columns. One concept covers both years, so a ratio never mixes two definitions."""
    for c in concepts:
        a, b = (_instant_value(df, f"us-gaap_{c}", col) for col in cols)
        if a is not None and b is not None:
            return a, b
    return None


def _cell(row: Optional[pd.Series], col: str) -> Optional[float]:
    return _value(row, col) if row is not None else None


def _row_pair(row: Optional[pd.Series], cols: tuple[str, str]) -> Optional[_Pair]:
    a, b = (_cell(row, col) for col in cols)
    return (a, b) if a is not None and b is not None else None


def _abs_pair(p: Optional[_Pair]) -> Optional[_Pair]:
    """Expense magnitudes: edgartools negates some filers' expense rows."""
    return (abs(p[0]), abs(p[1])) if p is not None else None


def _beneish(income_df: pd.DataFrame, cashflow_df: pd.DataFrame, balance_df: pd.DataFrame,
             inc_fy: list[tuple[str, str]], cf_fy: list[tuple[str, str]],
             bal_inst: list[tuple[str, str]], long_term_row: Optional[pd.Series]
             ) -> Optional[dict]:
    """Beneish indices for the two newest income-statement fiscal years. None unless the
    balance sheet and cash-flow statement carry the same two ends, about a year apart,
    and every input resolves."""
    if len(inc_fy) < 2:
        return None
    ends = (inc_fy[0][0], inc_fy[1][0])
    if _consecutive_ends(dict.fromkeys(ends, 0.0)) != ends:
        return None
    inc, cf, bal = dict(inc_fy), dict(cf_fy), dict(bal_inst)
    if not all(e in cf and e in bal for e in ends):
        return None
    ic, cc, bc = ((m[ends[0]], m[ends[1]]) for m in (inc, cf, bal))
    # Rows are picked on the two years M uses, so a gap in an older year does not abstain.
    inc2, cf2 = [(e, inc[e]) for e in ends], [(e, cf[e]) for e in ends]

    sales = _row_pair(_row_by_concept_or_bucket(income_df, _REVENUE_CONCEPTS, "Revenue", inc2), ic)
    gross = _concept_pair(income_df, (GROSS_PROFIT_TAG,), ic)
    if gross is None and sales is not None:
        cogs = _abs_pair(_concept_pair(income_df, COGS_TAGS, ic))
        gross = (sales[0] - cogs[0], sales[1] - cogs[1]) if cogs else None
    sga = _abs_pair(_concept_pair(income_df, (SGA_TAG,), ic))
    if sga is None:
        parts = [p for t in SGA_PART_TAGS if (p := _concept_pair(income_df, (t,), ic)) is not None]
        if len(parts) == len(SGA_PART_TAGS):
            sga = (abs(magnitude_sum([p[0] for p in parts])), abs(magnitude_sum([p[1] for p in parts])))
    dep = _abs_pair(_concept_pair(cashflow_df, DEP_AMORT_TAGS, cc)
                    or _row_pair(_row_by_standard_concept(cashflow_df, "DepreciationExpense"), cc))
    ltd = (_concept_pair(balance_df, LONG_TERM_DEBT_NONCURRENT_TAGS, bc)
           or _row_pair(long_term_row, bc))
    pairs = {
        "sales": sales, "gross_profit": gross, "sga": sga, "depreciation": dep,
        "long_term_debt": ltd,
        "receivables": _concept_pair(balance_df, RECEIVABLES_TAGS, bc),
        "current_assets": _concept_pair(balance_df, (CURRENT_ASSETS_TAG,), bc),
        "current_liabilities": _concept_pair(balance_df, (CURRENT_LIABILITIES_TAG,), bc),
        "ppe": _concept_pair(balance_df, PPE_NET_TAGS, bc),
        "total_assets": _row_pair(_row_total_assets(balance_df), bc),
    }
    found = {k: p for k, p in pairs.items() if p is not None}
    if len(found) < len(pairs):
        return None
    cur: dict[str, Optional[float]] = {k: p[0] for k, p in found.items()}
    prior = {k: p[1] for k, p in found.items()}

    # TATA: continuing operations on both sides when the filer tags both, else the totals.
    ni = _instant_value(income_df, f"us-gaap_{CONTINUING_INCOME_TAG}", ic[0])
    cfo = _instant_value(cashflow_df, _OPERATING_CASH_FLOW_CONCEPTS[0], cc[0])
    if ni is None or cfo is None:
        ni = _cell(_row_net_income(income_df), ic[0])
        cfo = _cell(_row_by_concept_or_bucket(
            cashflow_df, (_OCF_TOTAL,), "NetCashFromOperatingActivities", cf2), cc[0])
    cur["net_income"], cur["cfo"] = ni, cfo
    return beneish_indices(cur, prior)


def extract_financials(
    income_df: pd.DataFrame,
    cashflow_df: pd.DataFrame,
    balance_df: pd.DataFrame,
    shares_diluted: Optional[float],
) -> EdgarFinancials:
    """Build annual series from the two statement DataFrames. Missing rows yield
    empty lists (never partial). EPS prefers the filed diluted-EPS row; if absent,
    falls back to net_income/shares_diluted; if neither, stays empty.

    fiscal_period_end comes from the income statement's FY columns, the same basis as
    revenue/net_income/diluted_eps/diluted_shares. Cash-flow series use the cash-flow
    statement's own FY columns and can differ in length, so callers must not assume
    they align index-for-index with fiscal_period_end."""
    income_df = _with_right_signs(income_df, cashflow_df)
    cf_fy = _fy_columns(cashflow_df) or _fy_columns(income_df)
    inc_fy = _fy_columns(income_df)
    fin = EdgarFinancials(fiscal_period_end=[d for d, _ in (inc_fy or cf_fy)])

    ocf_row = _row_by_concept_or_bucket(
        cashflow_df, _OPERATING_CASH_FLOW_CONCEPTS, "NetCashFromOperatingActivities", cf_fy)
    fin.operating_cash_flow = _series(ocf_row, cf_fy)
    if fin.operating_cash_flow:
        capex, fin.capex_gap = capex_series(
            cashflow_df, cf_fy, fin.operating_cash_flow, _row_capex(cashflow_df))
        # Shorter than OCF when an older year is unclear; index 0 is the newest year in both.
        fin.free_cash_flow = [ocf + cx for ocf, cx in zip(fin.operating_cash_flow, capex, strict=False)]

    pay = next((v for row in _rows_by_concept(cashflow_df, (f"us-gaap_{STOCK_COMP_TAG}",))
                if (v := _series(row, cf_fy))), [])
    fin.stock_comp = pay if all(v >= 0 for v in pay) else []

    fin.revenue = _revenue(income_df, inc_fy)
    fin.net_income = _series(_row_net_income(income_df), inc_fy)

    if classes := _class_members(income_df, inc_fy):
        # No fallback: the label scan finds the sum again, and net income / shares mixes the classes.
        eps = _series(_common_class(classes, inc_fy), inc_fy)
    else:
        eps = _series_by_concept_or_label(income_df, _DILUTED_EPS_CONCEPTS, _row_diluted_eps, inc_fy)
        if not eps and fin.net_income and shares_diluted:
            eps = [ni / shares_diluted for ni in fin.net_income]
    fin.diluted_eps = eps if _is_per_share(eps, fin.net_income) else []
    fin.diluted_shares = absolute_shares(_series_by_concept_or_label(
        income_df, _DILUTED_SHARES_CONCEPTS, _row_diluted_shares, inc_fy), fin.net_income, fin.diluted_eps)
    fin.diluted_shares = _shares_of_all_classes(income_df, inc_fy, fin)
    fin.diluted_eps = _eps_with_sign_of_profit(fin.diluted_eps, fin.net_income, fin.diluted_shares)

    # The standard_concept names below are edgartools' own buckets, not raw us-gaap
    # (tests/test_edgar_leverage_live.py).
    #   - D&A is on the cash-flow statement, not the income statement.
    #   - Interest expense is often netted into other income and may be [], which
    #     leaves interest_coverage None.
    fin.operating_income = _series(_row_by_standard_concept(income_df, "OperatingIncomeLoss"), inc_fy)
    depreciation = _row_by_standard_concept(cashflow_df, "DepreciationExpense")
    fin.dep_amort = [d + a for d, a in zip(_series(depreciation, cf_fy),
                                           separate_amortization(cashflow_df, depreciation, cf_fy), strict=False)]
    fin.interest_expense = _series(_row_interest_expense(income_df, inc_fy), inc_fy)

    # EBITDA = operating income + D&A, combined only at matching fiscal ends: the two
    # statements' FY dates can differ (see the docstring).
    _oi_by = dict(zip([d for d, _ in inc_fy], fin.operating_income, strict=False))
    _da_by = dict(zip([d for d, _ in cf_fy], fin.dep_amort, strict=False))
    fin.ebitda = [_oi_by[d] + _da_by[d]
                  for d in sorted(set(_oi_by) & set(_da_by), reverse=True)]

    bal_inst = _instant_columns(balance_df)
    # `debt_series` needs the calculation tree; without it, one row per bucket is the safe reading.
    # A missing component counts as none, because [] reads as zero debt downstream when
    # FMP cannot backfill. Several extension rows may be a total and its parts, so the
    # largest is taken rather than their sum: a lower bound.
    long_term = _row_by_bucket_or_extension(balance_df, "LongTermDebt", _EXTENSION_LONG_TERM_DEBT)
    if long_term is None and bal_inst:
        ext = _extension_rows(balance_df, _EXTENSION_LONG_TERM_DEBT)
        if len(ext) > 1:
            long_term = ext.iloc[int(ext[bal_inst[0][1]].abs().fillna(0.0).to_numpy().argmax())]
    fin.total_debt = debt_series(balance_df, bal_inst) if {"concept", "parent_concept"} <= set(balance_df.columns) else _sum_rows(
        [long_term, *(_row_by_standard_concept(balance_df, c)
                      for c in ("CurrentPortionOfLongTermDebt", "ShortTermDebt"))],
        bal_inst)
    fin.total_equity = _total_equity_series(balance_df, bal_inst)
    # Cash only, comparable to FMP's `cashAndCashEquivalents`. The bucket also holds
    # securities and cash-plus-investments subtotals, so it is the fallback only.
    fin.cash_and_equivalents = _series(_row_cash(balance_df, bal_inst), bal_inst)

    # Match the raw concept, never standard_concept: some inventory rows have a NaN
    # bucket and edgartools buckets InventoryWriteDown as "RestructuringExpenseBenefit".
    # Abstain unless exactly one non-dimensional row exists.
    _inv_rows = _rows_by_concept(balance_df, (f"us-gaap_{INVENTORY_BALANCE_TAG}",))
    if len(_inv_rows) == 1:
        fin.inventory = _series(_inv_rows[0], bal_inst)

    # asset_growth and accruals align NI/CFO/Assets by their own statement dates (the
    # spines can differ in length). CFO is as reported, with no sign flip.
    assets_by_end = _end_map(_row_total_assets(balance_df), bal_inst)
    ni_by_end = _end_map(_row_net_income(income_df), inc_fy)
    cfo_by_end = _end_map(_row_by_concept_or_bucket(
        cashflow_df, (_OCF_TOTAL,), "NetCashFromOperatingActivities", cf_fy), cf_fy)
    fin.total_assets = [assets_by_end[e] for e in sorted(assets_by_end, reverse=True)]
    fin.asset_growth = asset_growth(assets_by_end)
    if bal_inst:
        end, col = bal_inst[0]
        altman = _altman_balance(balance_df, col, assets_by_end.get(end))
        if altman is not None:
            fin.balance_sheet_end = end
            (fin.current_assets, fin.current_liabilities,
             fin.total_liabilities, fin.retained_earnings) = altman
    fin.accruals = accruals(ni_by_end, cfo_by_end, assets_by_end)
    fin.beneish_indices = _beneish(income_df, cashflow_df, balance_df, inc_fy, cf_fy,
                                   bal_inst, long_term)

    # Read from the raw `concept` column; standard_concept mislabels these rows.
    fin.dividends_paid = _concept_family_latest(cashflow_df, _DIVIDEND_TAGS, cf_fy)
    fin.repurchases = _concept_family_latest(cashflow_df, _REPURCHASE_TAGS, cf_fy)
    fin.debt_repayments = _concept_family_latest(cashflow_df, _DEBT_REPAYMENT_TAGS, cf_fy)
    fin.debt_issuance = _concept_family_latest(cashflow_df, _DEBT_ISSUANCE_TAGS, cf_fy)
    return fin


# --- companyconcept diluted-shares fallback ---------------------------------
# Recovers diluted_shares for issuers whose income-statement view has no share-count
# tag. Fallback only: EdgarSource calls it when statement extraction returned [].
# See docs/design/PLAN_EDGAR_ROOT_CAUSE_B.md for the evidence behind each guard below.


def _eps_with_sign_of_profit(eps: list[float], net_income: list[float], shares: list[float]) -> list[float]:
    """EPS with the sign of net income in each year where EPS times the shares is net income with the opposite sign.
    Another amount can have a real reason for its sign, such as preferred dividends."""
    if not len(eps) == len(net_income) == len(shares):
        return eps
    return [-e if e * ni < 0 and abs(e * n + ni) <= 0.03 * abs(ni) else e for e, ni, n in zip(eps, net_income, shares, strict=True)]


def absolute_shares(shares: list[float], net_income: list[float], eps: list[float]) -> list[float]:
    """`shares` times 1,000 or 1,000,000 when the filer tagged them in that unit, else unchanged. Net income / EPS must
    show the same unit in every year where it is positive."""
    implied = [(n, ni / e) for n, ni, e in zip(shares, net_income, eps, strict=False) if e and ni / e > 0]
    for unit in (1e3, 1e6):
        if implied and all(0.5 < n * unit / count < 2 for n, count in implied):
            return [n * unit for n in shares]
    return shares


def diluted_shares_from_concept(payload: dict, fiscal_period_end: list[str]) -> list[float]:
    """Weighted-average diluted share counts from an SEC `companyconcept` payload,
    re-indexed onto `fiscal_period_end`. Fallback only: the statement view wins when
    it has the row.

    Guards (docs/design/PLAN_EDGAR_ROOT_CAUSE_B.md):
      - Annual only: a 10-K payload also carries quarterly durations, so a fact counts
        only when end-start is ~1 year.
      - Restatements: the same `end` recurs across filings. The latest `filed` wins.
        `filed` is ISO, so string order is chronological.
      - All-or-nothing: any spine year without a fact gives [], never a partial series,
        so `cagr` cannot span a hole. An extra or partial `inc_fy` column therefore
        yields [].
      - form == "10-K" only: 8-K recast rows can be filed after the 10-K and would win
        the dedup. 10-K/A rows are dropped too. Both drops are deliberate.
      - Tag echo: a payload whose `tag` is present and not `DILUTED_SHARES_TAG`
        abstains, because its rows may belong to another concept.
    Never raises: malformed input (including a non-list `units.shares`) yields []."""
    payload = payload or {}
    try:
        tag = payload.get("tag")
        if tag is not None and tag != DILUTED_SHARES_TAG:
            return []
        rows = (payload.get("units") or {}).get("shares") or []
    except AttributeError:
        return []
    if not isinstance(rows, list):
        return []
    best: dict[str, tuple[str, float]] = {}
    for r in rows:
        try:
            if r.get("form") != "10-K":
                continue
            start, end = r.get("start"), r.get("end")
            if not start or not end:
                continue
            days = (date.fromisoformat(end) - date.fromisoformat(start)).days
            if not (_FY_MIN_DAYS <= days <= _FY_MAX_DAYS):
                continue
            filed = str(r.get("filed") or "")
            val = float(r["val"])
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
        prev = best.get(end)
        if prev is None or filed >= prev[0]:
            best[end] = (filed, val)
    if not fiscal_period_end:
        return []
    if any(e not in best for e in fiscal_period_end):
        return []
    return [best[e][1] for e in fiscal_period_end]
