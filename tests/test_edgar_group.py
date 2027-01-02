"""docs/audits/2027-01-02-group-as-member.md. The numbers are from the 2025 annual report of Deutsche Bank, in EUR m."""
from types import SimpleNamespace

import pandas as pd
import pytest

pytest.importorskip("edgar")
from edgar.xbrl import XBRL  # noqa: E402

from shortlist.data.sources.edgar import EdgarSource  # noqa: E402
from shortlist.providers._edgar_group import with_group_values  # noqa: E402

GROUP, PARENT = "db:ConsolidatedBankEntityMember", "db:DeutscheBankAGMember"
ENTITY, YEAR, DAY = "dei:LegalEntityAxis", ("2025-01-01", "2025-12-31"), (None, "2025-12-31")
NET_INCOME, CAPEX = "ifrs-full_ProfitLossAttributableToOwnersOfParent", "ifrs-full_PurchaseOfPropertyPlantAndEquipment"
ASSETS, EQUITY, TOTAL = "ifrs-full_Assets", "ifrs-full_Equity", "ifrs-full_EquityAndLiabilities"

CASH, BEFORE, DAY_BEFORE = "ifrs-full_CashAndCashEquivalents", ("2024-01-01", "2024-12-31"), (None, "2024-12-31")
US = {ASSETS: "us-gaap_Assets", EQUITY: "us-gaap_StockholdersEquity", TOTAL: "us-gaap_LiabilitiesAndStockholdersEquity"}

BALANCE = [(ASSETS, {}, DAY, 1440000.0), (ASSETS, {ENTITY: PARENT}, DAY, 1345738.0), (EQUITY, {}, DAY, 82285.0),
           (EQUITY, {ENTITY: GROUP}, DAY, 82285.0), (EQUITY, {ENTITY: PARENT}, DAY, 69838.0),
           (TOTAL, {ENTITY: GROUP}, DAY, 1439873.0), (TOTAL, {ENTITY: PARENT}, DAY, 1345738.0)]
FLOWS = [(NET_INCOME, {ENTITY: GROUP}, YEAR, 6606.0), (NET_INCOME, {ENTITY: PARENT}, YEAR, 7438.0),
         (NET_INCOME, {ENTITY: GROUP}, BEFORE, 4342.0), (NET_INCOME, {ENTITY: PARENT}, BEFORE, 5644.0),
         (CAPEX, {ENTITY: GROUP}, YEAR, 443.0), (CAPEX, {ENTITY: PARENT}, YEAR, 298.0),
         (CASH, {ENTITY: GROUP}, DAY, 138277.0), (CASH, {ENTITY: GROUP}, DAY_BEFORE, 130666.0)]
MISSING = None


def _statements(facts):
    """An edgartools XBRL with these facts, and the frames that edgartools makes: each total adds the two members."""
    contexts = {str(i): SimpleNamespace(dimensions=dims, period={"startDate": start, "endDate": end} if start else {"instant": end})
                for i, (_, dims, (start, end), _) in enumerate(facts)}
    def find(concept):
        return {i: {"fact": SimpleNamespace(context_ref=str(i), numeric_value=f[3])} for i, f in enumerate(facts) if f[0] == concept}
    def frame(columns, *rows):
        return pd.DataFrame([{"concept": c, "label": label, "level": 1, "standard_concept": "NetIncome" if c == NET_INCOME else None, "abstract": False, "dimension": dim,
                              "preferred_sign": sign, **dict(zip(columns, values, strict=True))} for c, label, values, dim, sign in rows])
    years = ("2025-12-31 (FY)", "2024-12-31 (FY)")
    return SimpleNamespace(contexts=contexts, _find_facts_for_element=find), (
        frame(years, (NET_INCOME, "Profit", (14044.0, 9986.0), False, 1), (NET_INCOME, "Deutsche Bank AG", (7438.0, 5644.0), True, 1)),
        frame(years, (CAPEX, "Property", (-741.0, None), False, -1), (CASH, "Cash at beginning of period", (235274.0, None), False, 1),
              (CASH, "Cash at end of period", (250113.0, None), False, 1)),
        frame(("2025-12-31",), (ASSETS, "Total assets", (1440000.0,), False, 1), (TOTAL, "Total", (2785611.0,), False, 1)))


def _read(facts):
    """Net income of two years, capital spending and the balance sheet total after the change."""
    (income, cash, balance) = with_group_values(*_statements(facts))
    assert income.iloc[1]["2025-12-31 (FY)"] == 7438.0        # a member row stays
    assert balance.iloc[0]["2025-12-31"] == 1440000.0         # a real total stays
    assert pd.isna(cash.iloc[0]["2024-12-31 (FY)"])           # a blank cell stays blank
    out = (income.iloc[0]["2025-12-31 (FY)"], income.iloc[0]["2024-12-31 (FY)"], cash.iloc[0]["2025-12-31 (FY)"], balance.iloc[1]["2025-12-31"])
    return tuple(MISSING if pd.isna(v) else v for v in out)


UNCHANGED = (14044.0, 9986.0, -741.0, 2785611.0)


def _scaled(factor):
    return [(c, d, p, v * factor if (c, d) == (TOTAL, {ENTITY: GROUP}) else v) for c, d, p, v in BALANCE] + FLOWS


def test_the_group_replaces_the_sum_with_the_sign_of_the_row():
    assert _read(BALANCE + FLOWS) == (6606.0, 4342.0, -443.0, 1439873.0)


@pytest.mark.parametrize("axis", ["srt:ConsolidatedEntitiesAxis", "ifrs-full:ConsolidatedAndSeparateFinancialStatementsAxis"])
def test_the_other_entity_axes(axis):
    assert _read([(c, {axis: d[ENTITY]} if d else {}, p, v) for c, d, p, v in BALANCE + FLOWS]) == (6606.0, 4342.0, -443.0, 1439873.0)


def test_a_us_filer():
    # The frame keeps the IFRS name of the total, so that cell has no fact here.
    assert _read([(US.get(c, c), d, p, v) for c, d, p, v in BALANCE] + FLOWS) == (6606.0, 4342.0, -443.0, 2785611.0)


def test_the_limit_is_a_tenth_of_a_percent():
    assert _read(_scaled(0.9995))[0] == 6606.0
    assert _read(_scaled(0.9985)) == UNCHANGED


@pytest.mark.parametrize("facts", [
    pytest.param([*BALANCE, *FLOWS, (TOTAL, {}, DAY, 1439873.0)], id="UAL, SPG: the filer has its own total"),
    pytest.param([f for f in BALANCE if f[:2] != (EQUITY, {ENTITY: GROUP})] + FLOWS, id="only the total assets fit"),
    pytest.param([*BALANCE, *FLOWS, (TOTAL, {ENTITY: "x:TwinMember"}, DAY, 1439873.0), (EQUITY, {ENTITY: "x:TwinMember"}, DAY, 82285.0)],
                 id="two members fit"),
    pytest.param([(c, {"x:SegmentAxis": d[ENTITY]} if d else {}, p, v) for c, d, p, v in BALANCE] + FLOWS, id="another axis"),
    pytest.param(FLOWS, id="no balance sheet"),
])
def test_no_change_without_proof(facts):
    assert _read(facts) == UNCHANGED


def test_a_fact_without_a_dimension_stays():
    assert _read([*BALANCE, *FLOWS, (NET_INCOME, {}, YEAR, 9999.0)])[0] == 14044.0


@pytest.mark.parametrize("facts", [
    pytest.param([*BALANCE, *FLOWS, (NET_INCOME, {ENTITY: GROUP}, YEAR, 5000.0)], id="two values of the group"),
    pytest.param(BALANCE + FLOWS[1:], id="only the parent has a value"),
])
def test_a_sum_stays_missing_if_the_value_of_the_group_is_not_clear(facts):
    assert _read(facts) == (MISSING, 4342.0, -443.0, 1439873.0)


def test_cash_at_the_beginning_of_the_year_is_not_the_cash_at_its_end():
    cash = with_group_values(*_statements(BALANCE + FLOWS))[1]
    assert pd.isna(cash.iloc[1]["2025-12-31 (FY)"]) and cash.iloc[2]["2025-12-31 (FY)"] == 138277.0


def test_a_quarter_and_a_second_dimension_are_not_the_year_of_the_group():
    quarter = (NET_INCOME, {ENTITY: GROUP}, ("2025-10-01", "2025-12-31"), 1500.0)
    segment = (NET_INCOME, {ENTITY: GROUP, "x:SegmentAxis": "x:PrivateBankMember"}, YEAR, 2000.0)
    assert _read([*BALANCE, *FLOWS, quarter, segment])[0] == 6606.0


def test_the_edgar_source_uses_the_group():
    xb, frames = _statements(BALANCE + FLOWS)
    def statement(frame):
        return lambda: SimpleNamespace(to_dataframe=lambda: frame)
    fin = SimpleNamespace(xb=xb, income_statement=statement(frames[0]), cash_flow_statement=statement(frames[1]),
                          balance_sheet=statement(frames[2]), get_shares_outstanding_diluted=lambda: None)
    errors = []
    snapshot = EdgarSource(identity="t@example.com")._build_financials_snapshot("DB", fin, errors)
    assert snapshot.statements is not None and snapshot.statements.net_income == [6606.0, 4342.0], errors


def test_edgartools_still_has_the_method_that_finds_the_facts():
    assert callable(XBRL._find_facts_for_element)
