"""docs/audits/2027-01-02-group-as-member.md. The numbers are from the 2025 annual report of Deutsche Bank, in EUR m."""
from types import SimpleNamespace

import pandas as pd
import pytest

from shortlist.providers._edgar_group import with_group_values

GROUP, PARENT = "db:ConsolidatedBankEntityMember", "db:DeutscheBankAGMember"
ENTITY, YEAR, DAY = "dei:LegalEntityAxis", ("2025-01-01", "2025-12-31"), (None, "2025-12-31")
NET_INCOME, CAPEX = "ifrs-full_ProfitLossAttributableToOwnersOfParent", "ifrs-full_PurchaseOfPropertyPlantAndEquipment"
ASSETS, EQUITY, TOTAL = "ifrs-full_Assets", "ifrs-full_Equity", "ifrs-full_EquityAndLiabilities"

BALANCE = [(ASSETS, {}, DAY, 1440000.0), (ASSETS, {ENTITY: PARENT}, DAY, 1345738.0), (EQUITY, {}, DAY, 82285.0),
           (EQUITY, {ENTITY: GROUP}, DAY, 82285.0), (EQUITY, {ENTITY: PARENT}, DAY, 69838.0),
           (TOTAL, {ENTITY: GROUP}, DAY, 1439873.0), (TOTAL, {ENTITY: PARENT}, DAY, 1345738.0)]
FLOWS = [(NET_INCOME, {ENTITY: GROUP}, YEAR, 6606.0), (NET_INCOME, {ENTITY: PARENT}, YEAR, 7438.0),
         (CAPEX, {ENTITY: GROUP}, YEAR, 443.0), (CAPEX, {ENTITY: PARENT}, YEAR, 298.0)]


def _read(facts):
    """Net income, capital spending and the balance sheet total after the change. 14,044, -741 and 2,785,611 before it."""
    contexts = {str(i): SimpleNamespace(dimensions=dims, period={"startDate": start, "endDate": end} if start else {"instant": end})
                for i, (_, dims, (start, end), _) in enumerate(facts)}
    def find(concept):
        return {i: {"fact": SimpleNamespace(context_ref=str(i), numeric_value=f[3])} for i, f in enumerate(facts) if f[0] == concept}
    def frame(column, *rows):
        return pd.DataFrame([{"concept": c, column: v, "dimension": dim, "preferred_sign": sign} for c, v, dim, sign in rows])
    frames = (frame("2025-12-31 (FY)", (NET_INCOME, 14044.0, False, 1), (NET_INCOME, 7438.0, True, 1)),
              frame("2025-12-31 (FY)", (CAPEX, -741.0, False, -1)),
              frame("2025-12-31", (ASSETS, 1440000.0, False, 1), (TOTAL, 2785611.0, False, 1)))
    income, cash, balance = with_group_values(SimpleNamespace(contexts=contexts, _find_facts_for_element=find), frames)
    assert income.iloc[1, 1] == 7438.0      # a member row stays
    assert balance.iloc[0, 1] == 1440000.0  # a real total stays
    return income.iloc[0, 1], cash.iloc[0, 1], balance.iloc[1, 1]


UNCHANGED = (14044.0, -741.0, 2785611.0)


def test_the_group_replaces_the_sum_with_the_sign_of_the_row():
    assert _read(BALANCE + FLOWS) == (6606.0, -443.0, 1439873.0)


@pytest.mark.parametrize("facts", [
    pytest.param([*BALANCE, *FLOWS, (TOTAL, {}, DAY, 1439873.0)], id="UAL, SPG: the filer has its own total"),
    pytest.param([f for f in BALANCE if f[:2] != (EQUITY, {ENTITY: GROUP})] + FLOWS, id="only the total assets fit"),
    pytest.param([(c, d, p, v * 0.99 if (c, d) == (TOTAL, {ENTITY: GROUP}) else v) for c, d, p, v in BALANCE] + FLOWS, id="1% away"),
    pytest.param([*BALANCE, *FLOWS, (TOTAL, {ENTITY: "x:TwinMember"}, DAY, 1439873.0), (EQUITY, {ENTITY: "x:TwinMember"}, DAY, 82285.0)],
                 id="two members fit"),
    pytest.param([(c, {"x:SegmentAxis": d[ENTITY]} if d else {}, p, v) for c, d, p, v in BALANCE] + FLOWS, id="another axis"),
    pytest.param(FLOWS, id="no balance sheet"),
])
def test_no_change_without_proof(facts):
    assert _read(facts) == UNCHANGED


@pytest.mark.parametrize("extra", [
    pytest.param((NET_INCOME, {}, YEAR, 9999.0), id="a fact without a dimension"),
    pytest.param((NET_INCOME, {ENTITY: GROUP}, YEAR, 5000.0), id="two values of the group"),
])
def test_a_row_that_is_not_clear_stays(extra):
    assert _read([*BALANCE, *FLOWS, extra]) == (14044.0, -443.0, 1439873.0)


def test_a_quarter_and_a_second_dimension_are_not_the_year_of_the_group():
    quarter = (NET_INCOME, {ENTITY: GROUP}, ("2025-10-01", "2025-12-31"), 1500.0)
    segment = (NET_INCOME, {ENTITY: GROUP, "x:SegmentAxis": "x:PrivateBankMember"}, YEAR, 2000.0)
    assert _read([*BALANCE, *FLOWS, quarter, segment])[0] == 6606.0
