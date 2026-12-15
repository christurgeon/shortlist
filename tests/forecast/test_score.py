"""The registered statistic on synthetic records."""
import random
from datetime import date

import pytest

from shortlist.forecast import rules, score

GROUP_KEYS = ["2027-03", "2027-06", "2027-09", "2027-12", "2028-03", "2028-06", "2028-09", "2028-12"]


def _pair(t, key, *, forecast, reported, consensus=2.0, price=50.0, est=None, low=None,
          high=None, status="scored", exhibit=None):
    rec = {"target": {"ticker": t, "key": key},
           "forecast": {"eps": forecast, "guidance_low": low, "guidance_high": high},
           "consensus": {"average": consensus}, "price": {"close": price},
           "made_at": "2027-01-01T00:00:00+00:00"}
    st = {"status": status, "reported_eps": reported,
          "estimated_eps_at_report": est if est is not None else consensus,
          "exhibit_match": exhibit}
    return rec, st


def _panel(fn, n=30, keys=GROUP_KEYS, seed=1):
    rng = random.Random(seed)
    out = []
    for key in keys:
        for i in range(n):
            out.append(fn(f"T{i:02d}", key, rng))
    return out


def _informative(t, key, rng):
    c = rng.uniform(1, 4)
    signal = rng.gauss(0, 0.1)
    return _pair(t, key, forecast=c + signal, reported=c + signal + rng.gauss(0, 0.02),
                 consensus=c, price=rng.uniform(30, 300))


def _noise(t, key, rng):
    c = rng.uniform(1, 4)
    return _pair(t, key, forecast=c + rng.gauss(0, 0.1), reported=c + rng.gauss(0, 0.1),
                 consensus=c, price=rng.uniform(30, 300))


def test_a_planted_relation_passes():
    rep = score.score(_panel(_informative), final=True, today=date(2029, 5, 1))
    assert rep.verdict == "pass" and len(rep.groups) == 8 and rep.mean_b > 0.8


def test_noise_does_not_pass():
    rep = score.score(_panel(_noise, seed=3), final=True, today=date(2029, 5, 1))
    assert rep.verdict in ("fail", "inconclusive")


def test_a_constant_percentage_bias_is_not_skill():
    def biased(t, key, rng):
        c = rng.uniform(0.5, 6)
        return _pair(t, key, forecast=c * 1.03 + rng.gauss(0, 0.01), reported=c * 1.04 + rng.gauss(0, 0.01),
                     consensus=c, price=rng.uniform(20, 400))
    rep = score.score(_panel(biased, seed=5), final=True, today=date(2029, 5, 1))
    assert abs(rep.mean_b) < 0.3 and rep.verdict != "pass"


def test_copying_guidance_is_not_skill():
    def guided(t, key, rng):
        c = rng.uniform(1, 4)
        g = c + rng.gauss(0, 0.1)
        return _pair(t, key, forecast=g + rng.gauss(0, 0.01), reported=g + rng.gauss(0, 0.02),
                     consensus=c,
                     price=50.0, low=g, high=g)
    rep = score.score(_panel(guided, seed=7), final=True, today=date(2029, 5, 1))
    assert all(gr.model == "full" for gr in rep.groups)
    assert abs(rep.mean_b) < 0.35 and rep.verdict != "pass"


@pytest.mark.parametrize("guided, model", [(0, "reduced"), (1, "reduced"), (4, "reduced"), (5, "full")])
def test_few_guided_names_use_the_reduced_model(guided, model):
    def fn(t, key, rng):
        rec, st = _informative(t, key, rng)
        if int(t[1:]) < guided:
            rec["forecast"].update(guidance_low=1.0, guidance_high=1.0)
        return rec, st
    rep = score.score(_panel(fn, keys=GROUP_KEYS[:1]), final=False, today=date(2027, 6, 1))
    assert rep.groups[0].model == model


def test_small_groups_are_dropped_and_too_few_groups_is_not_enough_data():
    pairs = _panel(_informative, keys=GROUP_KEYS[:5]) + _panel(_informative, n=10, keys=GROUP_KEYS[5:])
    rep = score.score(pairs, final=True, today=date(2029, 5, 1))
    assert len(rep.groups) == 5 and rep.dropped_groups == ["2028Q2", "2028Q3", "2028Q4"]
    assert rep.verdict == "not_enough_data"


def test_interim_is_always_interim():
    assert score.score(_panel(_informative), final=False, today=date(2028, 1, 1)).verdict == "interim"


def test_final_refuses_early_or_with_pending_records():
    with pytest.raises(score.NotFinal):
        score.score(_panel(_informative), final=True, today=date(2029, 4, 30))
    pairs = _panel(_informative) + [(_pair("ZZ", "2028-12", forecast=1, reported=1)[0], None)]
    with pytest.raises(score.NotFinal):
        score.score(pairs, final=True, today=date(2029, 5, 1))
    rep = score.score(pairs, final=True, today=rules.FINAL_BY)
    assert rep.excluded["missing"] == 1


def test_exclusions_and_duplicates_are_counted():
    pairs = _panel(_informative, keys=GROUP_KEYS[:1])
    pairs.append(_pair("T00", "2027-01", forecast=2, reported=2))
    pairs.append(_pair("X1", "2027-03", forecast=2, reported=2, status="split"))
    rep = score.score(pairs, final=False, today=date(2027, 6, 1))
    assert rep.excluded["duplicate"] == 1 and rep.excluded["split"] == 1
    assert rep.excluded_by_name["X1"] == {"split": 1}


def test_a_firm_effect_makes_a_pass_inconclusive():
    def firm(t, key, rng):
        c = 2.0
        habit = (int(t[1:]) - 15) / 100
        e = rng.gauss(0, 0.001)
        return _pair(t, key, forecast=c + habit + e, reported=c + habit - e, consensus=c,
                     price=50.0)
    rep = score.score(_panel(firm, seed=9), final=True, today=date(2029, 5, 1))
    assert rep.mean_b > 0 and rep.firm_mean_b <= 0 and rep.verdict == "inconclusive"


def test_ranks_average_ties():
    assert score.ranks([3.0, 1.0, 3.0, 2.0]) == [3.5, 1.0, 3.5, 2.0]


def test_an_exactly_collinear_group_is_dropped_not_crashed():
    def collinear(t, key, rng):
        c = rng.uniform(0.5, 6)
        return _pair(t, key, forecast=c * 1.03, reported=c * 1.04, consensus=c, price=50.0)
    rep = score.score(_panel(collinear, keys=GROUP_KEYS[:1]), final=False, today=date(2027, 6, 1))
    assert rep.groups == [] and rep.dropped_groups == ["2027Q1"]


def test_a_fixed_dollar_bias_is_not_skill():
    def additive(t, key, rng):
        c = rng.uniform(0.5, 6)
        return _pair(t, key, forecast=c + 0.03 + rng.gauss(0, 0.01),
                     reported=c + 0.05 + rng.gauss(0, 0.01), consensus=c,
                     price=rng.uniform(20, 400))
    rep = score.score(_panel(additive, seed=11), final=True, today=date(2029, 5, 1))
    assert abs(rep.mean_b) < 0.3 and rep.verdict != "pass"


def test_gross_errors_and_fat_tails_do_not_pass():
    def gross(t, key, rng):
        c = rng.uniform(0.5, 6)
        f = c * 4 if int(t[1:]) < 2 else c + rng.gauss(0, 0.1)
        tail = rng.gauss(0, 0.05) / max(abs(rng.gauss(0, 1)), 0.2)
        return _pair(t, key, forecast=f, reported=c + tail, consensus=c, price=rng.uniform(20, 400))
    verdicts = [score.score(_panel(gross, seed=s), final=True, today=date(2029, 5, 1)).verdict
                for s in range(20)]
    assert verdicts.count("pass") <= 2


def test_the_cli_final_runs_once(tmp_path, monkeypatch, capsys):
    import json

    import yaml

    from shortlist.forecast import cli
    from shortlist.forecast import score as score_mod
    cfg = tmp_path / "c.yaml"
    cfg.write_text(yaml.safe_dump({"forecast": {"output_root": str(tmp_path / "f")}}))
    assert cli.main(["--config", str(cfg), "score"]) == 0
    assert "INTERIM" in capsys.readouterr().out
    assert cli.main(["--config", str(cfg), "score", "--final"]) == 1

    real = score_mod.score
    monkeypatch.setattr(score_mod, "score", lambda p, final, today, unreadable: real(
        p, final=final, today=date(2029, 5, 1), unreadable=unreadable))
    assert cli.main(["--config", str(cfg), "score", "--final"]) == 0
    saved = json.loads((tmp_path / "f" / "final.json").read_text())
    assert saved["verdict"] == "not_enough_data" and saved["record_sha256"] == []
    assert cli.main(["--config", str(cfg), "score", "--final"]) == 1


def test_the_firm_check_uses_the_registered_group_floor():
    def rotating(t, key, rng):
        name = t if int(t[1:]) < 10 else f"{t}-{key}"      # only 10 names recur
        return _informative(name, key, rng)
    rep = score.score(_panel(rotating), final=True, today=date(2029, 5, 1))
    assert rep.firm_mean_b is None and rep.verdict in ("inconclusive", "fail")


def test_a_duplicate_is_decided_before_exclusions():
    pairs = _panel(_informative, keys=GROUP_KEYS[:1])
    pairs.append(_pair("X1", "2027-01", forecast=2, reported=2, status="split"))
    pairs.append(_pair("X1", "2027-03", forecast=2, reported=2))
    rep = score.score(pairs, final=False, today=date(2027, 6, 1))
    assert rep.excluded == {"split": 1, "duplicate": 1}
    assert rep.groups[0].n == 30


def test_secondaries_count_scale_flags_and_give_a_sign_test():
    pairs = _panel(_informative)
    pairs[0][1]["scale_flag"] = True
    rep = score.score(pairs, final=False, today=date(2028, 1, 1))
    assert rep.secondary["scale_flag_count"] == 1
    assert 0 <= rep.secondary["sign_test_p_vs_consensus"] <= 1


def test_dropped_groups_say_why():
    pairs = _panel(_informative, keys=GROUP_KEYS[:1], n=10)
    rep = score.score(pairs, final=False, today=date(2027, 6, 1))
    assert rep.dropped_groups == ["2027Q1"] and rep.drop_reasons == {"2027Q1": "fewer than 20"}


def test_final_refuses_with_unreadable_records():
    with pytest.raises(score.NotFinal):
        score.score(_panel(_informative), final=True, today=date(2029, 5, 1), unreadable=1)
