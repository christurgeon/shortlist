"""Does the decision change less often when the prompt asks for the estimate first?

Rules: docs/audits/2026-12-29-estimate-first-prereg.md. Run from a checkout with `.env`:
    probe_decision_prompt_order.py build BRIEFS_ROOT WORK.pkl   # vendor requests, no model call
    probe_decision_prompt_order.py run WORK.pkl OUT.jsonl       # model calls; can be resumed
    probe_decision_prompt_order.py report OUT.jsonl
It writes nothing to the scored records.
"""
import copy
import glob
import hashlib
import json
import pickle
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path
from statistics import median
from threading import Lock

import yaml

from shortlist.research import claude_cli, decision, industry, reverse_dcf, trade_plan

NAMES = ("INTU", "NFLX", "MELI", "NVDA", "LULU", "TXT")
ARMS, REPEATS, MAX_CALLS, WORKERS = ("old", "new"), 4, 56, 3
PROMPTS = Path(__file__).parents[1] / "raw-2026-12-29-estimate-first"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def build(root: str, out: str) -> None:
    from shortlist.env import load_env
    from shortlist.screen import research_chain, run_harness
    load_env()
    config = yaml.safe_load(Path("config.yaml").read_text())
    cards = {c.ticker: c for c in run_harness(list(NAMES), research_chain(config["harness_sources"], config), config)}
    items = {}
    for t in NAMES:
        briefs = [p for p in glob.glob(f"{root}/{t}/*.json") if not p.endswith((".industry.json", ".decision.json"))]
        path = max(briefs, key=lambda p: json.loads(Path(p).read_text()).get("as_of", ""))
        rec = json.loads(Path(path).read_text())
        side = Path(path).with_suffix(".industry.json")
        sector = industry.from_record(json.loads(side.read_text())) if side.exists() else None
        evidence = decision.collect(rec, sector, decision._quant(cards[t], config))
        m = cards[t].metrics
        base = reverse_dcf.fcf_base(reverse_dcf.fcf_column(m.financial_series), config["research"]["reverse_dcf"])
        print(t, rec["as_of"][:10], "evidence", len(evidence), sorted({e.source for e in evidence}), "price", m.price,
              "FCF base", base and base.run_rate, "gates", cards[t].gates, _sha(repr(evidence)))
        items[t] = (cards[t], rec, evidence)
    Path(out).write_bytes(pickle.dumps((config, items)))


def run(work: str, out: str) -> None:
    config, items = pickle.loads(Path(work).read_bytes())
    config["research"]["decision"]["max_attempts"] = 1      # each retry counts against MAX_CALLS
    prompts = {a: (PROMPTS / f"prompt-{a}.txt").read_text() for a in ARMS}
    rows = [json.loads(x) for x in Path(out).read_text().splitlines()] if Path(out).exists() else []
    lock, calls = Lock(), len(rows)

    def one(job: tuple) -> None:
        nonlocal calls
        rep, name, arm = job
        while True:
            with lock:
                if calls >= MAX_CALLS or claude_cli.blocked():
                    return
                calls += 1

            def runner(*, prompt, system, model, timeout_s):
                today = system.split("Today is ")[1][:10]
                return claude_cli.run(prompt=prompt, system=prompts[arm].replace("{today}", today),
                                      model=model, timeout_s=timeout_s)

            card, rec, evidence = items[name]
            s = decision.decide(copy.deepcopy(card), rec, evidence, config, runner=runner)
            plan = s.call.plan if s.call else None
            row = {"rep": rep, "name": name, "arm": arm, "prompt": _sha(prompts[arm]), "cost": s.cost_usd,
                   "usable": bool(plan and plan.base.value), "why": s.text or (plan.not_shown if plan else "")}
            if s.call and plan:
                buy = s.value_clamped or s.call.stance in decision._BUYS
                old_rule = plan.not_shown == trade_plan.TOTAL_NOT_POSITIVE or bool(
                    plan.base.value and plan.price > plan.base.value)
                row |= {"buy_before": buy, "final_old_rule": buy and not old_rule,
                        "final_new_rule": s.call.stance in decision._BUYS, "stance": s.call.stance,
                        "conviction": s.call.conviction, "growth": plan.base.growth, "price": plan.price,
                        "ratio": plan.base.value and plan.base.value / plan.price}
            with lock, open(out, "a") as f:
                f.write(json.dumps(row) + "\n")
                print(row, flush=True)
            if row["usable"]:
                return

    done = {(r["rep"], r["name"], r["arm"]) for r in rows if r["usable"]}
    jobs = [(i, n, a) for i in range(REPEATS) for n in NAMES for a in (ARMS if i % 2 else ARMS[::-1])]
    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(one, [j for j in jobs if j not in done]))
    print("calls", calls, "blocked", claude_cli.blocked())


def report(out: str) -> None:
    rows = [json.loads(x) for x in Path(out).read_text().splitlines()]
    good = [r for r in rows if r["usable"]]

    def disagree(arm: str, key: str) -> tuple[int, int]:
        pairs = [a[key] != b[key] for n in NAMES
                 for a, b in combinations([r for r in good if r["arm"] == arm and r["name"] == n], 2)]
        return sum(pairs), len(pairs)

    def share(x: tuple[int, int]) -> float:
        return x[0] / x[1] if x[1] else 1.0

    lost, qualify = [], []
    for n in NAMES:
        got = {a: [r for r in good if r["arm"] == a and r["name"] == n] for a in ARMS}
        for a in ARMS:
            print(n, a, "buys before rules", sum(r["buy_before"] for r in got[a]), "after new rule",
                  sum(r["final_new_rule"] for r in got[a]), "of", len(got[a]), "| base/price",
                  [round(r["ratio"], 2) for r in got[a]])
        old, new = got["old"], got["new"]
        if old and sum(r["buy_before"] for r in old) * 2 > len(old) and median(r["ratio"] for r in old) >= 1.25:
            qualify.append(n)
            if sum(r["buy_before"] for r in new) * 2 <= len(new):
                lost.append(n)
    a_old, a_new = disagree("old", "buy_before"), disagree("new", "buy_before")
    b_old, b_new = disagree("old", "final_old_rule"), disagree("new", "final_new_rule")
    print("(for information) old prompt with the new rule:", disagree("old", "final_new_rule"))
    print("(a)", a_old, a_new, share(a_new) <= share(a_old))
    print("(b)", b_old, b_new, share(b_new) < share(b_old) or share(b_new) == share(b_old) == 0)
    print("(c)", len(good), "usable;", len(rows), "calls; cost", round(sum(r["cost"] for r in rows), 2), len(good) >= 46)
    print("(d) qualify", qualify, "lost", lost, len(lost) <= 1 if qualify else "UNINFORMATIVE")


if __name__ == "__main__":
    {"build": build, "run": run, "report": report}[sys.argv[1]](*sys.argv[2:])
