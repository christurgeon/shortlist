"""Builders for the report view models. Each call returns new containers."""
from datetime import date

from shortlist.bot.report.viewmodel import LeaderVM, MetricsVM, ReportVM


def leader_vm(**overrides) -> LeaderVM:
    fields = dict(ticker="X", name=None, composite=70.0, subscores={}, masked=set(), gates=[],
                  flags=[], confidence=0.8, thin=False, scored=True, coverage_note=None,
                  metrics=MetricsVM(), assessment=None)
    return LeaderVM(**(fields | overrides))


def report_vm(leaders: list[LeaderVM], session: date = date(2026, 6, 4), **overrides) -> ReportVM:
    return ReportVM(session=session, leaders=leaders, **overrides)
