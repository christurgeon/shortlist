"""Total debt from a balance sheet: every borrowing row, without counting a total and its parts.

Finance leases count, because many filers print them in one row with their loans. Operating leases,
repurchase agreements and customer deposits do not. Evidence: docs/audits/2026-12-31-total-debt.md."""
from __future__ import annotations

import re
from typing import Any, Optional

import pandas as pd

_DEBT = re.compile(
    r"Debt|Borrowing|Notes?(?:And\w*)?Payable|LongTermNotes|SeniorNotes|SubordinatedNotes|ConvertibleNotes|SurplusNotes"
    r"|MediumtermNotes|Loans?(?:And\w*)?Payable|TermLoan|BankLoan|LoansFromBank|NotesAndLoans|WorkingCapitalLoan"
    r"|Lines?OfCredit|CommercialPaper|Bonds?(?:Payable|Current|Noncurrent|$)|Debenture|TariffBonds"
    r"|FederalHomeLoanBank|(?:Finance|Capital)Lease\w*(?:Liabilit|Obligation)|FinancingObligation")
_NOT_DEBT = re.compile(
    r"Abstract|OtherThan|Capitalization|ByBorrowers|Unamortized\w*Costs?Net$|FaceAmount|FairValueAdjust|Royalty"
    r"|OperatingAndFinance|Derivative|Reserve|Interest(?!Bearing|Entit)|Fee|Accrued|Receivable|Repurchase|SecuritiesLoaned"
    r"|SecuritiesBorrowed|Collateral|DebtSecurities|Investment(?!Borrow)|Collections?|ConsolidatedTrusts")


# These IFRS tags also hold derivatives and payables, so only the label shows a borrowing.
_GENERAL_LIABILITY = re.compile(r"^ifrs-full_(?:Other)?(?:Current|Noncurrent)FinancialLiabilities$")
_LOAN_LABEL = re.compile(r"^\s*(?:bank (?:loans|borrowings)|financial debt)\b", re.I)


def _is_debt(concept: str, label: str = "") -> bool:
    if _GENERAL_LIABILITY.match(concept):
        return bool(_LOAN_LABEL.match(label))
    name = concept.split("_", 1)[-1]
    return bool(_DEBT.search(name)) and not _NOT_DEBT.search(name)


def _number(value: Any) -> Optional[float]:
    return None if value is None or pd.isna(value) else float(value)


def _adds_up(parts: list[float], total: float) -> bool:
    return abs(sum(parts) - total) <= max(abs(total) * 1e-4, 1.0)


def _printed_totals(values: list[float]) -> set[int]:
    """The positions whose value is the sum of the rows directly before or after them."""
    out: set[int] = set()
    for i, total in enumerate(values):
        for step in (-1, 1):
            parts: list[float] = []
            j = i + step
            while total and 0 <= j < len(values) and j not in out:
                parts.append(values[j])
                # Two loans can have the same amount, so one equal row is not a total.
                if values[j] and sum(map(bool, parts)) > 1 and _adds_up(parts, total):
                    out.add(i)
                    break
                j += step
            if i in out:
                break
    return out


def debt_series(df: pd.DataFrame, cols: list[tuple[str, str]]) -> list[float]:
    """Total debt per balance date, newest first. [] when no borrowing row has a value, or when a
    date has none. Needs the `concept` and `parent_concept` columns."""
    if not cols:
        return []
    rows = df.to_dict("records")
    start = next((i + 1 for i, r in enumerate(rows) if r["concept"] == "us-gaap_Assets"
                  and r.get("dimension") is not True), 0)
    parent = {str(r["concept"]): str(r.get("parent_concept")) for r in rows}
    found: dict[str, dict] = {}
    for r in rows[start:]:
        concept = str(r["concept"])
        if (r.get("dimension") is not True and _is_debt(concept, str(r.get("label"))) and concept not in found
                and any(_number(r.get(c)) is not None for _, c in cols)):
            found[concept] = r

    def inside_a_total(concept: str) -> bool:
        seen = {concept}
        up = parent.get(concept)
        while up is not None and up not in seen:
            if up in found and _number(found[up].get(cols[0][1])) is not None:
                return True
            seen.add(up)
            up = parent.get(up)
        return False

    kept = [r for c, r in found.items() if not inside_a_total(c)]
    totals = _printed_totals([_number(r.get(cols[0][1])) or 0.0 for r in kept])
    kept = [r for i, r in enumerate(kept) if i not in totals]
    out = []
    for _, col in cols:
        present = [v for r in kept if (v := _number(r.get(col))) is not None]
        if not present:
            return []
        out.append(sum(present))
    return out
