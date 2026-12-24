import zipfile
from datetime import date
from pathlib import Path

import httpx
import pytest

from shortlist.edgar import dera
from shortlist.edgar.dera import dera_zip_url, load_index, parse_dera_tsvs, quarters_back
from shortlist.edgar.insider import parse_form4_xml

FIX = Path(__file__).parent / "fixtures" / "form4"
SAMPLE = FIX / "dera_2025q1_sample"


def _dera():
    with (SAMPLE / "SUBMISSION.tsv").open() as s, \
         (SAMPLE / "REPORTINGOWNER.tsv").open() as o, \
         (SAMPLE / "NONDERIV_TRANS.tsv").open() as t:
        return parse_dera_tsvs(s, o, t)


def test_dera_url_shape():
    assert dera_zip_url("2025q1").endswith(
        "/insider-transactions-data-sets/2025q1_form345.zip")


def test_dera_url_uses_the_new_folder_from_2026q2():
    assert "/structureddata/" in dera_zip_url("2026q1")
    assert "/datastandardsinnovation/" in dera_zip_url("2026q2")


def test_parses_dera_ddmonyyyy_dates_and_flags():
    buys = [t for t in _dera() if t.code == "P"]
    assert len(buys) == 1
    t = buys[0]
    assert t.date == date(2025, 3, 27)      # from "27-MAR-2025", NOT ISO
    assert t.plan_10b5_1 is False           # AFF10B5ONE is "0"
    assert "director" in t.roles            # from "Director" comma-joined string


def test_live_and_history_agree_on_the_same_filing():
    """THE guard: one real filing, both paths, same record.

    The encodings genuinely differ -- DERA has 27-MAR-2025 / '0' / 'Director', the XML
    has 2025-03-27 / '0' or 'false' / <isDirector> -- so this is not trivially true. It
    is the defence against live-vs-history definitional drift, the failure mode that
    broke the accruals leg.

    Exact equality on the CATEGORICAL fields: those are what drift corrupts (wrong
    column, wrong encoding, wrong sign). PRICE is compared with a tolerance because
    **DERA rounds TRANS_PRICEPERSHARE to 2dp while the XML carries full precision** --
    24.57 vs 24.5686 on this very filing (live-verified 2026-07-26).

    Do NOT "tighten" this to `==`: it will be permanently red. And do NOT normalise the
    XML down to 2dp to make it pass -- that discards real precision from the live path
    to satisfy a test. The rounding is immaterial to a $100k floor.
    """
    xml_t = [t for t in parse_form4_xml(
        (FIX / "oklo_0001104659-25-030072.xml").read_text(errors="replace"))
        if t.code == "P"][0]
    dera_t = [t for t in _dera() if t.code == "P"][0]

    for field in ("owner_cik", "ticker", "date", "code", "roles", "title", "plan_10b5_1"):
        assert getattr(xml_t, field) == getattr(dera_t, field), field
    # issuer_cik: both sides already come formatted zero-padded to 10 digits on this
    # fixture, but canonicalize with .strip().zfill(10) on both sides anyway -- the
    # same defensive join-key normalization build_trade_month_index/classify_tier use
    # for owner_cik -- so this guard doesn't silently pass if a future fixture (or a
    # real filing) supplies an unpadded CIK on one side only.
    assert xml_t.issuer_cik.strip().zfill(10) == dera_t.issuer_cik.strip().zfill(10)
    assert xml_t.shares == dera_t.shares
    assert abs(xml_t.price - dera_t.price) < 0.01          # DERA 2dp rounding only
    assert abs(xml_t.value - dera_t.value) / dera_t.value < 1e-3


def test_quarters_back_walks_backwards_from_the_previous_quarter():
    assert quarters_back(date(2026, 7, 26), 3) == ["2026q2", "2026q1", "2025q4"]


def _sample_zip(tmp_path: Path) -> Path:
    """Zip the committed sample TSVs into a one-quarter DERA-shaped ZIP."""
    p = tmp_path / "2025q1_form345.zip"
    with zipfile.ZipFile(p, "w") as z:
        for name in ("SUBMISSION.tsv", "REPORTINGOWNER.tsv", "NONDERIV_TRANS.tsv"):
            z.write(SAMPLE / name, arcname=name)
    return p


def test_load_index_round_trips_through_its_json_cache(tmp_path, monkeypatch):
    """Second call must hit the cache and skip re-parsing the ZIP (the expensive step).

    `ensure_quarters` is still called every time (a cheap existence check per quarter that
    picks the cache key), but `_index_from_zip` -- the actual TSV parse -- must NOT run
    twice."""
    zip_path = _sample_zip(tmp_path)
    parse_calls = []
    real_index_from_zip = dera._index_from_zip

    def spy_index_from_zip(path):
        parse_calls.append(path)
        return real_index_from_zip(path)

    monkeypatch.setattr("shortlist.edgar.dera.ensure_quarters",
                        lambda quarters, cache_dir, identity="x": [zip_path])
    monkeypatch.setattr("shortlist.edgar.dera._index_from_zip", spy_index_from_zip)

    cache_dir = str(tmp_path / "cache")
    first, n_missing = load_index(cache_dir, ["2025q1"], "ua")
    assert len(parse_calls) == 1
    assert first == {"0002021774": {(2025, 3)}}
    assert n_missing == 0

    second, n_missing2 = load_index(cache_dir, ["2025q1"], "ua")
    assert second == first
    assert n_missing2 == 0
    assert len(parse_calls) == 1  # cache hit -- ZIP not re-parsed
    assert (Path(cache_dir) / "index-2025q1.json").exists()


def test_load_index_never_caches_a_partial_result_and_retries_next_call(tmp_path, monkeypatch):
    """When fewer quarters contribute than requested (a download blip, or a quarter not yet
    published), the thinner index must not be served under the full key, or a partial
    cache would never be retried."""
    calls = []

    def fake_ensure_quarters(quarters, cache_dir, identity="x"):
        calls.append(list(quarters))
        return []   # every requested quarter "failed" (blip, or unpublished)

    monkeypatch.setattr("shortlist.edgar.dera.ensure_quarters", fake_ensure_quarters)
    cache_dir = str(tmp_path / "cache")

    first, n_missing = load_index(cache_dir, ["2025q1", "2025q2"], "ua")
    assert first == {}
    assert n_missing == 2
    assert list(Path(cache_dir).glob("index-*.json")) == []   # nothing written

    second, n_missing2 = load_index(cache_dir, ["2025q1", "2025q2"], "ua")
    assert n_missing2 == 2
    assert len(calls) == 2   # retried on the second call -- NOT short-circuited by a cache


def test_load_index_unlinks_a_corrupt_cache_and_rebuilds(tmp_path, monkeypatch):
    """A truncated/corrupt cache file must not be re-served forever -- a decode failure
    unlinks it and falls through to a normal rebuild."""
    import json as _json

    zip_path = _sample_zip(tmp_path)
    calls = []

    def fake_ensure_quarters(quarters, cache_dir, identity="x"):
        calls.append(list(quarters))
        return [zip_path]

    monkeypatch.setattr("shortlist.edgar.dera.ensure_quarters", fake_ensure_quarters)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    corrupt = cache_dir / "index-2025q1.json"
    corrupt.write_text("{not valid json")

    idx, n_missing = load_index(str(cache_dir), ["2025q1"], "ua")
    assert n_missing == 0
    assert idx == {"0002021774": {(2025, 3)}}
    assert len(calls) == 1
    _json.loads(corrupt.read_text())   # rebuilt cache is valid JSON, not the corrupt text


# --- final-review fast-follow: the dera.py safety paths had no tests ------------------
# The cache gate, ZIP validation and per-quarter parse isolation were verified by hand but
# pinned by nothing. All three are silent-failure guards, so a regression would not surface.

def _zip_at(path, members=("SUBMISSION.tsv", "REPORTINGOWNER.tsv", "NONDERIV_TRANS.tsv")):
    import zipfile
    src = Path(__file__).parent / "fixtures" / "form4" / "dera_2025q1_sample"
    with zipfile.ZipFile(path, "w") as z:
        for m in members:
            z.write(src / m, m)
    return path


def test_partial_success_caches_under_the_contributed_quarters(tmp_path, monkeypatch):
    """The gate that regressed: requiring EVERY quarter meant the cache never wrote, because
    DERA publishes ~a quarter in arrears, so the index rebuilt nightly at ~288 MB."""
    from shortlist.edgar import dera
    monkeypatch.setattr(dera, "ensure_quarters",
                        lambda qs, cd, identity=None: [_zip_at(tmp_path / "2025q1_form345.zip")])
    idx, missing = dera.load_index(str(tmp_path), ["2025q1", "2025q2"], "ua")
    assert idx and missing == 1
    assert (tmp_path / "index-2025q1.json").exists(), "partial success must still cache"
    assert not (tmp_path / "index-2025q1-2025q2.json").exists(), "key must use CONTRIBUTED only"


def test_total_failure_never_caches_and_retries(tmp_path, monkeypatch):
    """An empty index persisted once would be served forever, silently classifying every
    insider UNCLASSIFIED."""
    from shortlist.edgar import dera
    calls = []
    monkeypatch.setattr(dera, "ensure_quarters",
                        lambda qs, cd, identity=None: calls.append(1) or [])
    idx, missing = dera.load_index(str(tmp_path), ["2025q1", "2025q2"], "ua")
    assert idx == {} and missing == 2
    assert list(tmp_path.glob("index-*.json")) == []
    dera.load_index(str(tmp_path), ["2025q1", "2025q2"], "ua")
    assert len(calls) == 2, "a failed build must retry, never short-circuit on a cache"


def _serve(monkeypatch, handler):
    """Route `httpx.stream` through a MockTransport."""
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(httpx, "stream", client.stream)


def test_download_streams_the_exact_bytes(tmp_path, monkeypatch):
    body = _zip_at(tmp_path / "source.zip").read_bytes()
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, content=iter([body[:100], body[100:]]))

    _serve(monkeypatch, handler)
    cache = tmp_path / "cache"
    got = dera.ensure_quarters(["2025q1"], str(cache), "  Name me@x.com\n")
    assert got == [cache / "2025q1_form345.zip"]
    assert got[0].read_bytes() == body
    assert list(cache.iterdir()) == got
    assert str(seen[0].url) == dera_zip_url("2025q1")
    assert seen[0].headers["User-Agent"] == "Name me@x.com"


def test_download_follows_a_redirect(tmp_path, monkeypatch):
    body = _zip_at(tmp_path / "source.zip").read_bytes()

    def handler(request):
        if request.url.path == "/moved.zip":
            return httpx.Response(200, content=body)
        return httpx.Response(302, headers={"Location": "/moved.zip"})

    _serve(monkeypatch, handler)
    got = dera.ensure_quarters(["2025q1"], str(tmp_path / "cache"), "ua")
    assert [p.read_bytes() for p in got] == [body]


def test_a_line_break_in_the_identity_cannot_put_the_email_in_a_warning(tmp_path, monkeypatch):
    seen = []

    def handler(request):
        seen.append(request.headers["User-Agent"])
        return httpx.Response(404)

    _serve(monkeypatch, handler)
    with pytest.warns(UserWarning) as caught:
        assert dera.ensure_quarters(["2025q1"], str(tmp_path), "A Name\nme@x.com\r\n") == []
    assert seen == ["A Name me@x.com"]
    assert not any("me@x.com" in str(w.message) for w in caught)


def _broken_body():
    yield b"PK\x03\x04"
    raise httpx.ReadError("connection reset")


@pytest.mark.parametrize("respond", [
    lambda: httpx.Response(404),
    lambda: httpx.Response(200, content=_broken_body()),
], ids=["404", "mid-stream error"])
def test_a_failed_download_leaves_no_file(tmp_path, monkeypatch, respond):
    _serve(monkeypatch, lambda request: respond())
    with pytest.warns(UserWarning, match="2025q1 unavailable"):
        assert dera.ensure_quarters(["2025q1"], str(tmp_path), "ua") == []
    assert list(tmp_path.iterdir()) == []


def test_a_non_zip_response_is_not_cached(tmp_path, monkeypatch):
    """An SEC block page or edge-cache error body arrives as a 200. Cached, it would raise
    BadZipFile on every later run with no self-healing."""
    _serve(monkeypatch, lambda request: httpx.Response(
        200, content=b"<html>Request Rate Threshold Exceeded</html>"))
    got = dera.ensure_quarters(["2025q1"], str(tmp_path), "ua")
    assert got == []
    assert list(tmp_path.iterdir()) == [], "a non-ZIP payload must not be persisted"


def test_one_corrupt_archive_degrades_only_its_own_quarter(tmp_path, monkeypatch):
    """A valid ZIP missing the expected members must not take the whole index build down,
    and must unlink itself so the next run re-downloads."""
    import zipfile

    from shortlist.edgar import dera
    good = _zip_at(tmp_path / "2025q1_form345.zip")
    bad = tmp_path / "2025q2_form345.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("UNEXPECTED.tsv", "not what the parser wants")
    monkeypatch.setattr(dera, "ensure_quarters", lambda qs, cd, identity=None: [good, bad])
    idx, missing = dera.load_index(str(tmp_path), ["2025q1", "2025q2"], "ua")
    assert idx, "the good quarter must still contribute"
    assert missing == 1
    assert not bad.exists(), "the corrupt archive must unlink itself for retry"


def test_a_code_error_is_NOT_reported_as_a_missing_quarter(tmp_path, monkeypatch):
    """On 2026-08-05 a mid-run deploy left a torn import state and the labelled throttle call
    raised TypeError. `except Exception` reported it as "2026q2 unavailable" — a BUG wearing
    a data-gap costume, indistinguishable from SEC simply not having published the quarter.

    The run must still not crash (a daily run never dies on one quarter), but the message
    must not lie about what happened.
    """
    import warnings

    from shortlist.edgar import dera

    def _boom(*a, **k):
        raise TypeError("SecThrottle.__call__() takes 1 positional argument but 2 were given")

    monkeypatch.setattr(dera, "sec_throttle", lambda: _boom)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        out = dera.ensure_quarters(["2026q2"], str(tmp_path), "me@x.com")
    assert out == []                                   # still degrades, never raises
    msg = str(w[0].message)
    assert "unavailable" not in msg, f"a code error must not read as a data gap: {msg}"
    assert "TypeError" in msg or "code" in msg.lower()


def test_load_index_failed_cache_replace_raises_and_leaves_no_temp(tmp_path, monkeypatch):
    import os

    import pytest
    zip_path = _sample_zip(tmp_path)
    monkeypatch.setattr("shortlist.edgar.dera.ensure_quarters",
                        lambda quarters, cache_dir, identity="x": [zip_path])

    def boom(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", boom)
    cache_dir = tmp_path / "cache"
    with pytest.raises(OSError):
        load_index(str(cache_dir), ["2025q1"], "ua")
    assert not list(cache_dir.glob("*.tmp"))
    assert not list(cache_dir.glob("index-*.json"))


def test_the_sec_identity_has_no_default():
    import inspect

    from shortlist.edgar import dera
    for fn in (dera.ensure_quarters, dera.load_index):
        assert inspect.signature(fn).parameters["identity"].default is inspect.Parameter.empty
