# Thesis check: design

Status: **on hold. Not built, and not a work item.** Dated 2026-12-28. The owner did not think that Part 1 is worth the work
now, and will look at the problem again from a different angle. Three independent reviews (statistics, investor, SEC data)
changed the first draft. Their findings are the reason to keep this document.

## Goal

After a `/deep` decision, help the owner see when new results prove the reason wrong. `shortlist-calls` measures only the
return. The feature does not change the decision, its prompt, its guards or its pre-registered test
(`docs/audits/2026-12-25-deep-decision-prereg.md`).

## Part 1: a better earnings reminder (the smallest version)

The bot has a "Remind me after earnings" button (`docs/TELEGRAM.md`, Saved jobs and reminders). Its message comes the day after
an expected date, which companies can move, and it does not show the old decision. Make two edits:

1. **Show the decision.** Add the stance, its date and the `exit_if` items of the newest shown decision. With no shown
   decision, send the present text.
2. **Check that the results are out.** Before the message, read the SEC filing index for an 8-K with item 2.02 (earnings
   results), or a 10-Q or 10-K, filed after the owner set the reminder. If there is none, wait and check again each day. After
   a few days, send a message that says that no results were found. The reminder must therefore also save the day that it was set.

The message never says "sell". It keeps the "Full research" button.

**Cost.** One SEC index request for each due reminder and day. No AI call, and no FMP, Finnhub or Alpha Vantage request.

**Why a person reads the items:** in the 13 names with a shown decision, SEC data can check a part of about 5 of the 39
`exit_if` items. The others need guidance, consensus, a company KPI (key performance indicator) or an event.

**Reuse:** the filing index and the item 2.02 rule in `forecast/target.py`, `from_record` in `research/decision.py`, and
`reminder_message` in `bot/chat.py`.

**Not now:** saved answers (`/check UBER 1 yes`) and automatic reminders for every researched name. Add them only if the owner
uses the better reminder and asks for more. Saved answers are not evidence of skill, because the owner knows the price. Do not
print a "percent right".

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

The newest shown decision wins. A name with no shown decision gets the present text. A release from before the reminder was set
does not count. With no new filing, the bot waits, then says that it found none. A failed SEC request is not "no filing": the
bot tries again and does not lose the reminder. Each reminder sends one message.
