import pytest

from shortlist._util import fiscal_year
from shortlist.data.models import Statements, _merge_statements
from shortlist.data.sources.fmp import _normalize_fmp

JNJ_ENDS = ["2025-12-28", "2024-12-29", "2023-12-31", "2023-01-01", "2022-01-02"]


@pytest.mark.parametrize("end, year", [
    ("2023-12-31", 2023),
    ("2023-01-01", 2022),
    ("2026-01-03", 2025),
    ("2026-01-07", 2025),
    ("2026-01-08", 2026),
    ("2026-01-31", 2026),   # a January year end keeps its calendar year
    ("2025-02-01", 2025),
    ("2025-10-02", 2025),
    ("2025-12-28 00:00:00", 2025),
    ("", None),
    (None, None),
    ("n/a", None),
])
def test_fiscal_year(end, year):
    assert fiscal_year(end) == year


def test_a_52_53_week_filer_keeps_its_fmp_backfill():
    fmp = _normalize_fmp("JNJ", {"income": [
        {"date": d, "revenue": 100.0, "grossProfit": 60.0 + i} for i, d in enumerate(JNJ_ENDS)
    ]}).statements
    assert fmp.fiscal_years == [2025, 2024, 2023, 2022, 2021]

    edgar = Statements(fiscal_years=[fiscal_year(d) for d in JNJ_ENDS[:3]],
                       fiscal_period_end=JNJ_ENDS[:3], revenue=[100.0, 100.0, 100.0])
    merged, used = _merge_statements([("edgar", edgar), ("fmp", fmp)])
    assert merged.gross_profit == [60.0, 61.0, 62.0]
    assert used == ["edgar", "fmp"]


def test_edgar_statements_use_the_shared_label(monkeypatch):
    import shortlist.providers._edgar_facts as facts
    from shortlist.data.sources.edgar import EdgarSource

    monkeypatch.setattr(facts, "extract_financials", lambda *a, **k: facts.EdgarFinancials(
        fiscal_period_end=["2026-01-03", "2024-12-28"], revenue=[2.0, 1.0],
        diluted_shares=[1.0, 1.0]))

    class Frame:
        def to_dataframe(self):
            return None

    class Fin:
        def get_shares_outstanding_diluted(self):
            return None

        income_statement = cash_flow_statement = balance_sheet = lambda self: Frame()

    snap = EdgarSource.__new__(EdgarSource)._build_financials_snapshot("HNI", Fin())
    assert snap.statements.fiscal_years == [2025, 2024]
