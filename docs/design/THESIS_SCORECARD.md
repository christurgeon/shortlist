# Thesis check: design

Status: **draft for the owner's approval. Not built.** Dated 2026-12-27. Three independent reviews (statistics,
investor, SEC data) changed the first draft.

## Goal

After a `/deep` decision, tell the owner when new results can prove the reason wrong. Nothing does this now:
`shortlist-calls` measures only the return. The feature does not change the decision, its prompt, its guards or its
pre-registered test (`docs/audits/2026-12-25-deep-decision-prereg.md`).

## Part 1: a message on the release day (build this)

1. A job on a timer reads the SEC filing index of each open name. An open name has a shown decision in the last 12 months, or is
   a holding of the owner. Only the newest decision of a name counts.
2. A new 8-K with item 2.02 (earnings results), filed after the decision, starts one message. If none comes, the 10-Q or
   10-K starts it. A foreign filer without these forms gets no message, and `/checks` says so.
3. The message has the stance, the reason, the `exit_if` items, the price change since the decision and the link to the release.
4. The owner answers for each item: `/check UBER 1 yes`, `no` or `unclear`. "Yes" means that the exit event happened.
5. A "yes" gets the reply "The thesis has a break. Run /deep UBER to review it." It never says "sell".
6. `/checks` lists the names with no answer.

**Cost.** One SEC index request for each name and run. No AI call, and no FMP, Finnhub or Alpha Vantage request.

**Records.** One append-only file: accession, date, item text, answer. A message is sent once for each accession.

**No score.** The owner's answers are not evidence of skill, because the owner knows the price. Do not print a "percent
right". A list of past breaks is permitted.

**Facts:** 13 names have a shown decision, with three `exit_if` items each. About 5 of the 39 items have a part that SEC data can
check. The others need guidance, consensus, a company KPI or an event, so a person must read them.

**Reuse:** the filing index and the item 2.02 rule in `forecast/target.py`, and `bot/notify.py`.

## Part 2: automatic claims with a score (do not build now)

Code can check claims such as "revenue growth is at least 12%". The reviews show what a fair version needs, and that an answer
takes about two years at an assumed 100 decisions a year. Start only if the owner uses Part 1 and wants a measurement.

- **Code sets the threshold,** near a 50% chance. The model selects only the metric and the direction. Easy claims came true
  92% of the time in a replay of 267 issuers.
- **A control:** the same model answers without the thesis, from the same metrics, consensus and guidance. The thesis must beat
  the control and the simple baseline.
- **Each claim says if it supports or opposes owning the stock.** A wrong claim on an AVOID can be good news.
- **Proposed pass:** a Brier score (squared error of a probability) at least 3% better than both, each with t ≥ 2, over 8
  filing quarters and 200 decisions. **Clear fail:** t ≤ 0 against either.
- **No return test.** A 10-point return gap needs about 300 names. Report it only.
- **Data rules.** Lock the tag for each company, because two revenue tags disagree by more than 1% in 205 of 653 quarters that
  have both. Take the year-ago value from the same filing. Do not subtract to get Q4 EPS: it misses by more than $0.01 in 76
  of 455 cases. Use the full year. A split gives `cannot_tell`.
- **A claim must be about a period with no published result.** The index of 8-K releases decides this, not the 10-Q.

## Tests for Part 1

One message for each accession. No message for a release before the decision. The newest decision wins. A failed SEC request sends
nothing and tries again on the next run. An unknown ticker or item number gives a usage reply.
