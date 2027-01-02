import pandas as pd
import pytest

from shortlist.providers._edgar_debt import _is_debt
from shortlist.providers._edgar_facts import extract_financials

_COLS = ("2025-12-31", "2024-12-31")
_LTD = "us-gaap_LongTermDebtNoncurrent"


def _row(concept, label, now, before=None, *, parent="us-gaap_Liabilities", dimension=False, bucket=None):
    return {"concept": concept, "label": label, "standard_concept": bucket, "level": 3, "abstract": False,
            "dimension": dimension, "parent_concept": parent, "parent_abstract_concept": None,
            _COLS[0]: now, _COLS[1]: now if before is None else before}


def _debt(*rows):
    balance = pd.DataFrame([_row("us-gaap_Assets", "Total assets", 9e10, parent=None), *rows])
    return extract_financials(pd.DataFrame(), pd.DataFrame(), balance, shares_diluted=None).total_debt


def test_every_kind_of_debt_is_added():
    """Equinix: three rows share one bucket, and the small finance lease comes first."""
    assert _debt(
        _row("us-gaap_FinanceLeaseLiabilityCurrent", "Finance leases, current", 168e6, bucket="ShortTermDebt"),
        _row("us-gaap_LoansPayableCurrent", "Loans payable, current", 17e6, bucket="ShortTermDebt"),
        _row("us-gaap_SeniorNotesCurrent", "Senior notes, current", 1299e6, 1000e6, bucket="ShortTermDebt"),
        _row("us-gaap_FinanceLeaseLiabilityNoncurrent", "Finance leases", 2187e6, bucket="LongTermDebt"),
        _row("us-gaap_LongTermLoansPayable", "Loans payable", 686e6, bucket="LongTermDebt"),
        _row("us-gaap_SeniorLongTermNotes", "Senior notes", 16910e6, bucket="LongTermDebt"),
    ) == [21267e6, 20968e6]


def test_convertible_debt_and_company_tags_count():
    assert _debt(_row("us-gaap_ConvertibleDebtNoncurrent", "Convertible notes", 754e6),
                 _row("mir_LongTermDebtExcludingCurrentMaturitiesAndLongTermConvertibleDebt", "Debt", 443e6),
                 _row("us-gaap_LongTermDebtCurrent", "Debt, current", 2e6)) == [1199e6, 1199e6]


def test_a_general_ifrs_tag_counts_only_with_the_label_of_a_loan():
    """Grupo Aeroportuario del Sureste, MXN millions: most of its debt is "Bank loans" under a general tag."""
    assert _debt(_row("ifrs-full_OtherCurrentFinancialLiabilities", "Bank loans", 220.4),
                 _row("ifrs-full_ShorttermBorrowings", "Short term debt", 405.5),
                 _row("ifrs-full_OtherNoncurrentFinancialLiabilities", "Bank loans", 18396.3),
                 _row("ifrs-full_LongtermBorrowings", "Long-term debt", 8464.4))[0] == pytest.approx(27486.6)
    assert _debt(_row("ifrs-full_CurrentFinancialLiabilities", "  Financial debt (Note 5)", 261.7))[0] == 261.7
    assert _debt(_row("ifrs-full_OtherCurrentFinancialLiabilities", "Other financial liabilities", 50.0),
                 _row("ifrs-full_LongtermBorrowings", "Long-term debt", 100.0))[0] == 100.0


def test_the_parts_of_a_printed_total_do_not_count_again():
    """ONE Gas: the tree names the total. First Financial: only the sum shows it."""
    assert _debt(_row("us-gaap_OtherLongTermDebtNoncurrent", "Other", 2133e6, parent=_LTD),
                 _row("ogs_SecuritizedUtilityTariffBondsNoncurrent", "Tariff bonds", 223e6, parent=_LTD),
                 _row(_LTD, "Long-term debt", 2356e6)) == [2356e6, 2356e6]
    assert _debt(_row("us-gaap_ShortTermBorrowings", "Short-term", 675e6),
                 _row("us-gaap_LongTermDebt", "Long-term", 514e6),
                 _row("us-gaap_DebtAndCapitalLeaseObligations", "Total borrowed funds", 1189e6)
                 ) == [1189e6, 1189e6]


def test_two_loans_with_the_same_amount_both_count():
    assert _debt(_row("us-gaap_ShortTermBorrowings", "Short-term", 50e6),
                 _row("us-gaap_LongTermLoansPayable", "Long-term", 50e6)) == [100e6, 100e6]


def test_segments_and_assets_do_not_count():
    balance = pd.DataFrame([
        _row("xyz_NotesPayableHeldAsAsset", "Notes", 7e9, parent="us-gaap_Assets"),
        _row("us-gaap_Assets", "Total assets", 9e10, parent=None),
        _row(_LTD, "Debt", 300e6), _row(_LTD, "Debt - Segment A", 200e6, dimension=True)])
    fin = extract_financials(pd.DataFrame(), pd.DataFrame(), balance, shares_diluted=None)
    assert fin.total_debt == [300e6, 300e6]


def test_a_blank_row_in_one_year_is_no_debt_of_that_kind():
    rows = [_row(_LTD, "Debt", 300e6), _row("us-gaap_ConvertibleDebtNoncurrent", "Notes", 100e6)]
    rows[1][_COLS[1]] = None
    assert _debt(*rows) == [400e6, 300e6]


def test_no_debt_row_gives_no_series():
    assert _debt(_row("us-gaap_AccountsPayableCurrent", "Payables", 5e6)) == []


@pytest.mark.parametrize("concept", [
    "us-gaap_CapitalizationLongtermDebtAndEquity", "us-gaap_LiabilitiesOtherThanLongtermDebtNoncurrent",
    "us-gaap_AdvancePaymentsByBorrowersForTaxesAndInsurance", "us-gaap_SecuritiesLoaned",
    "us-gaap_DebtInstrumentUnamortizedDiscountPremiumAndDebtIssuanceCostsNet",
    "us-gaap_DebtInstrumentFaceAmount", "onc_LongTermDebtRoyaltyLiabilityNoncurrent",
    "vly_OperatingAndFinanceLeaseLiability", "cnp_IndexedDebtSecuritiesDerivative",
    "pg_ReserveForEsopDebtRetirement", "cgbd_InterestPayableAndLineOfCreditFacilityCommitmentFeePayable",
    "us-gaap_OperatingLeaseLiabilityNoncurrent", "us-gaap_AccountsPayableCurrent"])
def test_not_debt(concept):
    assert not _is_debt(concept)


@pytest.mark.parametrize("concept", [
    "us-gaap_SecuredDebt", "us-gaap_SubordinatedDebt", "us-gaap_LineOfCredit", "us-gaap_CommercialPaper",
    "us-gaap_OtherBorrowings", "us-gaap_NotesPayable", "bax_LongTermDebtAndLeaseObligationExcludingCurrentMaturities",
    "kmx_NonRecourseDebtNonCurrent", "es_RateReductionBonds", "smci_LineOfCreditAndTermLoansCurrentMaturities",
    "us-gaap_AdvancesFromFederalHomeLoanBanks", "us-gaap_JuniorSubordinatedNotes", "xyz_MortgageNotesPayable",
    "cno_BorrowingsRelatedToVariableInterestEntities"])
def test_debt(concept):
    assert _is_debt(concept)
