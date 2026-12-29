# 2026-12-29 — pre-registration: does "estimate first" make the `/deep` decision steadier?

Status: **measured on 2026-12-29: rule (a) failed, so the old prompt stays.** The author wrote these rules, both prompts and the
script before the first run. The result is at the end.

## The question

The final decision (`research/decision.py`) can change between BUY and HOLD on identical evidence. The old prompt asks
for the stance first and the growth plan last. The new prompt asks for the plan first, then a comparison with the growth that the
price needs, then the stance. This test measures stability only. It says nothing about returns.

## Method, fixed before the run

- **Prompts.** `raw-2026-12-29-estimate-first/prompt-old.txt` and `prompt-new.txt`. Script:
  `scripts/probe_decision_prompt_order.py`.
- **Names.** INTU, NFLX, MELI (the screening call was BUY), NVDA, LULU, TXT (HOLD). Not SNDK, IT or UBER, which showed the
  problem. The screening call is not an answer key.
- **Evidence.** Built once from the newest saved brief and one live screen, then frozen for both prompts.
  First 12 characters of the SHA-256 of each evidence list: INTU `8ffb267db9c0`, NFLX `21009f2d312f`, MELI `254a527d2ef9`,
  NVDA `33cab0e3f866`, LULU `d958f53a9648`, TXT `40f99a3427e8`. Prompts: old `3c958158c025`, new `8c1479b6ebda`.
- **Runs.** 4 repeats for each name and prompt: 48 answers, at most 56 model calls with retries. The scored records do not change.
- **Usable.** An accepted answer with a computed base value.
- **Disagreement.** The share of repeat pairs, inside a name and a prompt, where one is a buy and the other is not. "Before the
  value rules" is after the gate guards.

## Pass rules, all required

- (a) Before the value rules, the new prompt disagrees no more than the old prompt.
- (b) The new prompt with the new value rule disagrees less than the old prompt with the old rule, or both are zero.
- (c) At least 46 of 48 answers are usable.
- (d) A name qualifies when most old-prompt answers are a buy before the value rules and their median base value is at least 1.25 times
  the price. Each qualifying name keeps a buy majority with the new prompt, with at most one exception. If no name qualifies, the
  result is "uninformative".

If all pass, the new prompt is released. If one fails, or the result is uninformative, the old prompt stays. One run, and no
correction of the prompt after it. The safety gap (amendment of 2026-12-29 in `2026-12-25-deep-decision-prereg.md`) does not depend on
this test. Six names can show only a large effect.

## Result (one run, 48 calls, $2.86)

| Rule | Old prompt | New prompt | Pass |
|---|---|---|---|
| (a) disagreement before the value rules | 3 of 36 pairs | 4 of 36 pairs | **no** |
| (b) old prompt and old rule, against new prompt and new rule | 4 of 36 | 0 of 36 | yes |
| (c) usable answers | 24 of 24 | 24 of 24 | yes |
| (d) qualifying names that keep a buy majority | INTU | INTU | yes |

- **The new prompt is not released.** All the disagreement came from NVDA (3 of 4 buys with the old prompt, 2 of 4 with the new one).
  The difference of one pair is noise, but the rule needs no more disagreement, and there is no sign of a large gain.
- **The new prompt changed a call.** MELI was HOLD 4 of 4 with the old prompt and BUY 4 of 4 with the new one, because the
  base growth rose (median base value 1.10 against 1.81 times the price). A prompt order is thus not neutral.
- **For information, not a rule of this test:** the old prompt with the new value rule had 0 of 36 disagreements. The value rule
  explains rule (b), not the prompt.

Answers: `raw-2026-12-29-estimate-first/results.jsonl`. Six names cannot show a small effect.
