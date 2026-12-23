"""The markdown brief and the Telegram report must state the same rule in the same way."""
import dataclasses

import pytest

from shortlist.bot.report.viewmodel import _assessment_vm
from shortlist.research import report
from shortlist.research.models import Exposure, Finding, QualitativeAssessment, ScreeningCall


def _assessment(**kw):
    return QualitativeAssessment(ticker="T", as_of="", filing_accession="a", filing_date="d",
                                 model="m", **kw)


def _why(**call):
    a = _assessment(screening_call=ScreeningCall(stance="AVOID", stance_clamped=True, **call))
    md = report.to_markdown(a)
    telegram = _assessment_vm(dataclasses.asdict(a)).call_rationale
    return next(x for x in md.split("\n") if x.startswith("- **Why:** ")), telegram


@pytest.mark.parametrize("field", ["risks", "red_flags", "added_risks", "exposures"])
def test_an_empty_quote_is_unverified_in_both_reports(field):
    record = {field: [{"claim": "c", "evidence": "", "verified": False, "kind": "customer"}]}
    item = Exposure("c", "", kind="customer") if field == "exposures" else Finding("c", "")
    md = report.to_markdown(_assessment(**{field: [item]}))
    assert getattr(_assessment_vm(record), field)[0].status == "unverified"
    assert "_(unverified)_" in md and "unquoted" not in md


def test_an_override_with_a_note_reads_the_same_in_both_reports():
    md, telegram = _why(clamp_note="tripped negative_fcf gate", model_stance="BUY")
    assert telegram == "the tripped negative_fcf gate overrode the model's Buy."
    assert md == "- **Why:** " + telegram.removesuffix(".")


def test_a_downgrade_with_no_note_reads_the_same_in_both_reports():
    md, telegram = _why()
    assert md == "- **Why:** " + telegram


def test_only_the_declared_inference_lists_keep_the_inference_mark():
    empty = {"claim": "c", "evidence": "", "verified": False}
    md = report.to_markdown(_assessment(management_findings=[Finding("c", "")]))
    assert _assessment_vm({"management_findings": [empty]}).management_findings[0].status == "inference"
    assert "_(unquoted — inference or from a section not provided)_" in md


def test_the_shared_rules_at_their_edges():
    from shortlist.research import report
    from shortlist.research.models import Finding
    assert report.finding_status(False, "  ", inference_ok=True) == "inference"
    assert report.finding_status(False, "  ", inference_ok=False) == "unverified"
    assert report.clamp_reason("", "Buy") == "a tripped gate overrode the model's Buy"
    assert report.watch_line(["first", "second"], "bear") == "first"
    assert report.watch_line([], "bear") == "bear"
    assert report._findings_md([Finding(claim="c", evidence="  ")], "none") == [
        "- **c** _(unverified)_"]
