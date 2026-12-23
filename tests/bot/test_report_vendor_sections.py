"""The order of the vendor-data sections, and the keys of the stored brief record."""
import json
from datetime import date

from shortlist.bot.report.html import HtmlBuilder
from shortlist.bot.report.sections import Detail, _Research
from shortlist.bot.report.viewmodel import AssessmentVM, LeaderVM, MetricsVM, ReportVM
from shortlist.research import consensus, industry, news, peers, report, transcript
from shortlist.research.models import NewsItem, PeerTable, QualitativeAssessment

NEWS = news.NewsSection([NewsItem("2026-10-15", "Benzinga", "Acme sued")], news.SHOWN, "t")
OTHERS = {"consensus": consensus.ConsensusSection("not_shown", "Reason C."),
          "transcript": transcript.TranscriptSection("not_shown", "Reason T.")}
PEERS = PeerTable("not_shown", "Reason P.")


def _in_order(text: str, *marks: str) -> bool:
    at = [text.find(m) for m in marks]
    return -1 not in at and at == sorted(at)


def _assessment() -> QualitativeAssessment:
    return QualitativeAssessment(ticker="X", as_of="t", filing_accession="acc", model="m",
                                 filing_date="2026-02-19", news=NEWS, peer_table=PEERS, **OTHERS)


def test_vendor_sections_keep_their_order_in_html_and_text():
    a = AssessmentVM(call_stance="HOLD", industry=industry.IndustrySection("not_shown", "Reason I."),
                     news=NEWS, peers=PEERS, **OTHERS)
    ld = LeaderVM(ticker="X", name=None, composite=70, subscores={}, masked=set(), gates=[],
                  flags=[], confidence=0.8, thin=False, scored=True, coverage_note=None,
                  metrics=MetricsVM(), assessment=a)
    vm = ReportVM(session=date(2026, 10, 16), leaders=[ld], notes=[])
    assert _in_order(_Research().render_html(vm, HtmlBuilder()), industry.HEADING, news.HEADING,
                     consensus.HEADING, transcript.HEADING, peers.HEADING)
    rendered = _Research().render_text(vm, Detail.FULL)
    rendered = rendered if isinstance(rendered, str) else "\n".join(rendered)
    blocks = ["\n".join(m.text_lines(s)) for m, s in (
        (industry, a.industry), (consensus, a.consensus), (transcript, a.transcript),
        (peers, a.peers))]
    blocks.insert(1, news.HEADING)
    assert _in_order(rendered, *[b for b in blocks if b])


def test_vendor_sections_keep_their_order_in_markdown():
    assert _in_order(report.to_markdown(_assessment()), news.HEADING, consensus.HEADING,
                     transcript.HEADING, peers.HEADING)


def test_the_record_keeps_news_as_flat_keys_only(tmp_path):
    path = report.write(_assessment(), tmp_path)
    record = json.loads(path.with_suffix(".json").read_text())
    assert [k for k in record if k.startswith("news")] == [
        "news_items", "news_status", "news_as_of", "news_from", "news_truncated"]
