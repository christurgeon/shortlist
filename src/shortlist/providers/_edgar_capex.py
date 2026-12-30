"""Capital spending from the investing section of an edgartools cash-flow statement.

Tags alone cannot give capex: filers split it over rows, invent tags, and repeat rows. So
the rows count only when the whole section adds up to its printed total. A year that stays
unclear gives a reason instead of a number. Pure; imports pandas only."""
from __future__ import annotations

import itertools
import re
from typing import Any, Optional, cast

import pandas as pd

_TOTAL = re.compile(r"^(?:us-gaap_NetCashProvidedByUsedIn|ifrs-full_CashFlowsFromUsedIn)"
                    r"InvestingActivities(?!\w*Discontinued)\w*$")

# Matched against the tag without its prefix, or the label. Order matters: see `_kind`.
_NOT_SPENDING = re.compile(
    r"^Proceeds?(?!FromPayments)|^Disposal|^SaleOf|HeldForSale|Discontinued|Insurance|Decommissioning"
    r"|RestrictedCash|Securit|Deposit|Loan|Receivable|JointVenture|Affiliate|TaxCredit|LowIncomeHousing"
    r"|Grant|Foreclosed|CustomerAdvances")
_PROPERTY = re.compile(
    r"CapitalExpenditure|CapitalImprovement|CapitalAccrual|Propert(?:y|ies)(?:Plant|And|Equip)"
    r"|ProductiveAssets|OilAndGas|Equipment|FixedAsset|Premises|Mining|MineDevelopment|Mineral"
    r"|RealProperty|Vessel|Aircraft|NuclearFuel|ConstructionIn|Buildings|WaterSystems"
    r"|CostOfConstruction|Land(?![a-z])|InterestPaidCapitalized")
_NOT_PHYSICAL = re.compile(r"Software|Intangible|IntellectualProperty|Research|License|Business")
_MIXED = re.compile(r"OtherProductiveAssets|Transfer")
_REAL_ESTATE = re.compile(r"real ?estate", re.I)
_PROPERTY_LABEL = re.compile(
    r"^(?:capital expenditures?\b(?! on software)|renewals? and replacements?"
    r"|(?:purchases?|additions?|payments?)\b[\w ]{0,25}\b(?:property|fixed assets|premises|plant)\b"
    r"(?! rights))", re.I)
_ACQUISITION_LABEL = re.compile(r"^(?:payments? for )?(?:asset )?acquisitions?(?:, net\b.*)?$", re.I)
# Buying producing wells, land or facilities is growth, like a business purchase. A label that
# also names equipment or construction is only another name for normal spending.
_GROWTH_LABEL = re.compile(
    r"^(?!.*\b(?:equipment|construction|expenditures?|improvements?|plant|premises|fixed assets|PP&E)\b)"
    r".*\bacquisitions?\b", re.I)
# Label words that settle a tag which names more than one type of asset.
_PHYSICAL_WORD = re.compile(
    r"\b(?:propert(?:y|ies)|equipment|plants?|premises|fixed assets|PP&E|tangible"
    r"|capital(?! expenditures? on software))\b", re.I)
_INTANGIBLE_WORD = re.compile(r"\b(?:software|intangibles?)\b", re.I)
_PROPERTY_HINT = re.compile(
    r"\b(?:power|plants?|facilit\w+|infrastructure|land|construction|propert\w+|equipment|projects?"
    r"|capital expenditures?|fleet|rental|leases?|leased|towers?|satellites?|networks?|wells?|drilling"
    r"|vehicles?|vessels?|ships?|removal|mines?|mineral|timber\w*|aircraft|stores?|build\w*)\b", re.I)
_FINANCIAL = re.compile(
    r"\b(?:invest\w*|securit\w+|financial|loans?|lending|receivables?|business\w*|acquisitions?"
    r"|partnerships?|equity|trusts?|funds?|crypto\w*|digital|cash|deposits?|bonds?|stock|royalt\w+"
    r"|patents?|contingent|treasury|derivatives?|hedg\w+|working capital|branch\w*|compensation"
    r"|settlements?|advances?|notes?|insurance|tax|other)\b", re.I)

# An unclear outflow below this share of operating cash flow does not block the number.
_MATERIAL = 0.10


def _kind(concept: str, label: str) -> str:
    """"property", "other", or "unclear". A row that no pattern knows is "unclear"."""
    # A name such as `ProductiveAssetsExcludingSoftware` is not about software.
    name = re.sub(r"Excluding\w*", "", concept.partition("_")[2])
    if _ACQUISITION_LABEL.search(label):
        return "other"
    if _PROPERTY_LABEL.search(label):
        return "property"
    if _NOT_SPENDING.search(name):
        return "other"
    if _REAL_ESTATE.search(f"{name} {label}"):
        return "unclear"        # upkeep and growth purchases are not separable
    physical = _PHYSICAL_WORD.search(label)
    if _INTANGIBLE_WORD.search(label) and not physical:
        return "other"
    if _MIXED.search(name):
        return "property" if physical and "Transfer" not in name else "unclear"
    if _PROPERTY.search(name):
        return "unclear" if "Business" in name or _GROWTH_LABEL.search(label) else "property"
    if _NOT_PHYSICAL.search(name):
        return "other"
    words = f"{re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', name)} {label}"
    return "other" if _FINANCIAL.search(words) and not _PROPERTY_HINT.search(words) else "unclear"


def _reconcile(values: list[float], outflow: list[bool], total: float) -> Optional[list[float]]:
    """The values that add up to `total`: as given, without one repeated row, or with
    each outflow made negative. None when none of these does."""
    tolerance = max(abs(total) * 0.005, min(2e6, abs(total) * 0.03))

    def adds_up(v: list[float]) -> bool:
        return abs(sum(v) - total) <= tolerance

    if adds_up(values):
        return values
    for i, j in itertools.combinations(range(len(values)), 2):
        if values[i] and values[i] == values[j]:
            once = [*values[:i], 0.0, *values[i + 1:]]
            if adds_up(once):
                return once
    signed = [-abs(v) if out else v for v, out in zip(values, outflow, strict=True)]
    return signed if adds_up(signed) else None


def _number(value: Any) -> Optional[float]:
    return None if value is None or pd.isna(value) else float(value)


def _year(section: pd.DataFrame, totals: pd.DataFrame, kinds: list[str], col: str,
          ocf: float, fallback: Optional[float]) -> tuple[Optional[float], Optional[str]]:
    """(capex as a negative number, None) or (None, reason) for one fiscal year.
    (None, None) when the statement has no capex."""
    raw = [_number(v) or 0.0 for v in section[col]]
    outflow = [w == -1 and "Proceeds" not in str(c)
               for c, w in zip(section["concept"], section["weight"], strict=True)]
    printed = [float(t) for t in totals[col] if pd.notna(t)]
    proven = next((v for t in printed if (v := _reconcile(raw, outflow, t)) is not None), None)
    values = raw if proven is None else proven
    names = [f"{c} ({label!s}): {v / 1e6:,.0f}M" for c, label, v in
             zip(section["concept"], section["label"], values, strict=True)]

    unclear = [n for n, k, v in zip(names, kinds, values, strict=True)
               if k == "unclear" and v < 0 and abs(v) > _MATERIAL * abs(ocf)]
    if unclear:
        return None, f"cannot tell if this is capital spending: {'; '.join(unclear)}"
    # A blank property row is missing data, not zero spending.
    if proven is not None and any(k == "property" and pd.notna(v)
                                  for k, v in zip(kinds, section[col], strict=True)):
        amount = sum(v for v, k in zip(values, kinds, strict=True) if k == "property")
        return (amount, None) if amount <= 0 else (None, "capital spending is a net inflow")
    spent = [n for n, k, v in zip(names, kinds, values, strict=True) if k == "property" and v]
    if len(spent) > 1:
        return None, f"the investing rows do not add up to the total: {'; '.join(spent)}"
    if fallback is not None and fallback > 0:
        return None, "the capital spending row is positive"
    return fallback, None


def capex_series(df: pd.DataFrame, cols: list[tuple[str, str]], ocf: list[float],
                 fallback: Optional[pd.Series]) -> tuple[list[float], Optional[str]]:
    """(capex per fiscal year, newest first, as negative numbers; reason).

    The series stops before the first unclear year, and `reason` says why; it is None when
    all years are clear. `ocf` is on `cols`. `fallback` is the single row to use where the
    section has no usable total."""
    single = [None if fallback is None else _number(fallback.get(c)) for _, c in cols]
    section = totals = df.iloc[0:0]
    if {"concept", "label", "weight", "parent_concept"} <= set(df.columns):
        tags = [str(c) for c in df["concept"]]
        breakdown = [d is True for d in df["dimension"]] if "dimension" in df.columns else [False] * len(df)
        is_total = [bool(_TOTAL.match(t)) and not b for t, b in zip(tags, breakdown, strict=True)]
        in_section = [bool(_TOTAL.match(str(p))) and not b and not _TOTAL.match(t)
                      for p, t, b in zip(df["parent_concept"], tags, breakdown, strict=True)]
        totals = cast(pd.DataFrame, df[pd.Series(is_total, index=df.index)])
        section = cast(pd.DataFrame, df[pd.Series(in_section, index=df.index)])
    if section.empty:
        full = [v for v in single if v is not None]
        if len(full) < len(cols):
            return [], None
        return (full, None) if all(v <= 0 for v in full) else ([], "the capital spending row is positive")

    kinds = [_kind(str(c), str(label)) for c, label in zip(section["concept"], section["label"], strict=True)]
    out: list[float] = []
    for (end, col), flow, one in zip(cols, ocf, single, strict=True):
        amount, reason = _year(section, totals, kinds, col, flow, one)
        if amount is None:
            return out, reason and f"{end}: {reason}"
        out.append(amount)
    return out, None
