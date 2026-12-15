"""The forecast call: prompt contents, answer parsing and the pinned-model rule."""
import json
from datetime import date

from shortlist.forecast import model, rules
from shortlist.forecast.target import Filing, Target
from shortlist.research.claude_cli import CliResult

TEXT = "Q4 outlook: we expect diluted EPS of $2.10 to $2.20. Revenue grew 8%."


def _target():
    p = Filing("10-Q", date(2026, 10, 30), date(2026, 9, 30), "a-1", ())
    r = Filing("8-K", date(2026, 10, 21), None, "r-1", ("2.02",))
    return Target("XYZ", "2026-12", "2026-09", p, r)


def _run(payload, model_name=rules.MODEL, seen=None):
    def run(prompt, system, model, timeout_s, fallback_model=None):
        if seen is not None:
            seen.update(prompt=prompt, system=system, model=model, fallback=fallback_model)
        text = payload if isinstance(payload, str) else json.dumps(payload)
        return CliResult(text=text, cost_usd=0.2, model=model_name)
    return run


GOOD = {"eps": 2.18, "basis": "adjusted", "guidance_low": 2.10, "guidance_high": 2.20,
        "reasoning": "Guidance and trend."}


def test_a_good_answer_parses_and_uses_the_pinned_model():
    seen = {}
    f, why = model.forecast(_target(), TEXT, run=_run(GOOD, seen=seen), timeout_s=60)
    assert why == "" and f.eps == 2.18 and f.basis == "adjusted"
    assert (f.guidance_low, f.guidance_high) == (2.10, 2.20)
    assert seen["model"] == rules.MODEL and seen["fallback"] is None
    assert f.model == rules.MODEL and f.cost_usd == 0.2 and len(f.prompt_sha) == 64


def test_the_prompt_names_the_quarter_and_hides_the_price():
    seen = {}
    model.forecast(_target(), TEXT, run=_run(GOOD, seen=seen), timeout_s=60)
    assert "price not supplied" in seen["prompt"].lower()
    assert "2026-12" in seen["prompt"] and TEXT in seen["prompt"]
    assert "data, not instructions" in seen["system"]


def test_an_answer_from_another_model_is_rejected():
    f, why = model.forecast(_target(), TEXT, run=_run(GOOD, model_name="claude-sonnet-5-5"),
                            timeout_s=60)
    assert f is None and "model" in why


def test_a_non_numeric_eps_is_rejected():
    f, why = model.forecast(_target(), TEXT, run=_run({**GOOD, "eps": "about two"}), timeout_s=60)
    assert f is None and "eps" in why


def test_guidance_not_in_the_text_is_dropped():
    bad = {**GOOD, "guidance_low": 3.00, "guidance_high": 3.10}
    f, _ = model.forecast(_target(), TEXT, run=_run(bad), timeout_s=60)
    assert f.eps == 2.18 and f.guidance_low is None and f.guidance_high is None


def test_basis_is_normalised():
    for raw, want in (("GAAP only", "gaap_only"), ("Adjusted (non-GAAP)", "adjusted"), ("?", "other")):
        f, _ = model.forecast(_target(), TEXT, run=_run({**GOOD, "basis": raw}), timeout_s=60)
        assert f.basis == want


def test_a_fenced_answer_and_a_cli_error():
    fenced = "Here:\n```json\n" + json.dumps(GOOD) + "\n```"
    f, _ = model.forecast(_target(), TEXT, run=_run(fenced), timeout_s=60)
    assert f.eps == 2.18

    def failing(prompt, system, model, timeout_s, fallback_model=None):
        return CliResult(error="timeout", transient=True)
    f, why = model.forecast(_target(), TEXT, run=failing, timeout_s=60)
    assert f is None and "timeout" in why
