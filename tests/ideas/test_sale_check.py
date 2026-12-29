import json

import pytest
from shortlist.ideas import settings
from shortlist.ideas.sale_check import SaleCheckError, being_sold
from shortlist.research.claude_cli import CliResult

HEADLINES = {"AAA": ["A grows", "Big Co to acquire A"], "BBB": ["B buys C"], "NONE": []}
NAMES = {"AAA": "A Inc", "BBB": "B Inc", "NONE": "N Inc"}


def _row(ticker, sold=False, headline=None):
    return {"ticker": ticker, "being_sold": sold, "headline": headline}


def _ask(*answers):
    """The result, and the questions that the model got."""
    asked, left = [], list(answers)
    def runner(prompt, system, model, timeout_s):
        asked.append(json.loads(prompt))
        x = left.pop(0)
        return x if isinstance(x, CliResult) else CliResult(text=json.dumps({"companies": x}))
    return being_sold(HEADLINES, NAMES, settings({}), runner), asked


def test_the_answer_names_the_headline_and_a_stock_without_news_is_not_asked():
    got, asked = _ask([_row("AAA", True, 2), _row("BBB")])
    assert got == {"AAA": "Big Co to acquire A"} and [x["ticker"] for x in asked[0]] == ["AAA", "BBB"]


def test_no_headlines_need_no_call():
    assert being_sold({"AAA": []}, NAMES, settings({}), runner=None) == {}


@pytest.mark.parametrize("bad", [
    [_row("AAA")], [_row("AAA"), _row("BBB"), _row("CCC")], [_row("AAA"), _row("AAA")], ["AAA", "BBB"], None,
    [_row("AAA", True, 3), _row("BBB")], [_row("AAA", True), _row("BBB")], [_row("AAA", "no"), _row("BBB")]])
def test_an_unclear_answer_is_asked_again_and_then_refused(bad):
    good = [_row("AAA"), _row("BBB")]
    assert _ask(bad, good)[0] == {}
    with pytest.raises(SaleCheckError):
        _ask(bad, bad)


def test_a_final_error_is_not_tried_again():
    with pytest.raises(SaleCheckError, match="limit"):
        _ask(CliResult(error="limit"))
