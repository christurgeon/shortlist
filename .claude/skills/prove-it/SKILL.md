---
name: prove-it
description: >
  Use when a number that shortlist reads from a company filing is wrong or missing, when correcting an entry
  from `shortlist-gaps`, or when changing the files that read or combine filing values (`_edgar_*.py`,
  `_xbrl_facts.py`, `_gaap_tags.py`, `data/bridge.py`, `data/sources/edgar.py`), also when the correction looks
  like one line, is urgent, or was confirmed by another agent.
---

# prove-it: correct a filing value, with proof

A correction that is right for one company can be wrong for fifty others, and nothing in the product shows it. So each
step leaves proof in one record, and the next step starts only when that proof exists. CI refuses a pull request that
changes these files without a complete record.

**The size of the diff does not change the steps.** It changes only how long they take.

## The record

Create `docs/audits/YYYY-MM-DD-<name>.md` in the worktree at step 1, and fill each section as you finish its step. Use
these exact headings. `scripts/check_fix_record.py` reads them.

| Heading | What it must contain |
|---|---|
| `## Cause` | The rows that show it, the number of affected companies, the other places with the same cause |
| `## Design` | The rule, the cases that must stay missing, who uses the value |
| `## Design review` | Each finding of the reviewer and what you did with it |
| `## Pass limit` | The limits and the sample seed, committed before you see a sample |
| `## Old and new values` | The counts from `value_diff.py`, and the reason for each value that is gone, lower or has a new sign |
| `## Independent check` | The score of both readers against the limit, also when it failed |
| `## Code review` | Each finding and what you did with it |
| `## Limits` | What is still wrong or not known |

## Steps

1. **Cause.** `scripts/worktree.sh new fix/<name>`. Read `docs/audits/README.md` for a settled verdict. Reproduce the
   fault on the saved filings (`~/.local/share/shortlist/study-frames`, 1,127 companies). A cause that somebody gives
   you is a claim: check it on the rows. Look for the same fault in other fields, in `_beneish`, and in the backtest
   extractor `_xbrl_facts.py`.
2. **Design.** Prefer a missing value to a wrong one. Find a check that does not use the row that you chose, for
   example a printed total. List what the change does to scores and gates.
3. **Design review.** Give the design and the saved filings to a new agent (`model: "opus"`). Ask it to find companies
   that the rule makes wrong. Correct the design.
4. **Pass limit.** Write it in the record and commit it. Default: 50 changed companies, or all if there are fewer; at
   least 90% correct, **and** no value that is worse than before. Both conditions must hold.
   With fewer than 10 companies, all must be correct. A value is correct if the newest year is within 1% of the
   reader's value. You already saw some rows in step 1: say so in the record.
5. **Test, then code.** See each new test fail first. Use rows from real filings, and include a case that must stay
   missing.
6. **Old and new values.** `uv run python scripts/value_diff.py diff`. Read every value that is gone, lower or has a
   new sign, and every change in a field that you did not want to change. The tool reads `extract_financials` only. For
   `_xbrl_facts.py`, `data/bridge.py` or a gate result, write a small comparison of old and new for the same companies.
7. **Independent check.** `uv run python scripts/value_diff.py sample --field F --seed N --out DIR`. Give `cases.txt`
   to two new agents. They work out the value from the rows, and do not get `key.json` or your answer. A case is
   correct only if both readers agree with the new value. Do this for each field that the change corrects, but not for
   a field that is only computed from it. If the limit fails, go back to step 2 and use a new seed. Never change the
   limit or drop cases after you see a result.
8. **Code review.** A new agent reviews the full diff and tries to break it. Correct each real finding with a test,
   then do step 6 again.
9. **Ship.** Finish the record, add its row to `docs/audits/README.md`, then use the `ship-it` skill.
10. **Live check.** Wait for `/opt/shortlist` to have the merge commit. `deploy/README.md` gives the hours when the
   update timer does not run. Read one corrected company with the installed
    code, and check that the bot is active. Only then say that it is live.

This skill is the user's request for the agents in steps 3, 7 and 8. Do not wait for the user between steps. **Stop and ask only if** `ship-it` tells you to stop, a number needs a new definition (for example "sales"
of a bank), the change needs the pre-registered test in `CLAUDE.md` → Design premise, or the limit fails twice.
A score or gate result that moves only because its input is now correct does not need the pre-registered test. List it.

At the end, tell the user in simple words: what was wrong, for how many companies, the score against the limit, what
changes in their results, and what is still wrong.

## If the values do not change

For a refactor or a comment, run step 6. If it reports 0 changed companies, put this line in a commit message:
`Values-unchanged: <reason>`. CI accepts it in place of a record.

## Reasons that are not accepted

| Reason | Answer |
|---|---|
| "The diff is a few lines, so it needs no reviewer" | The number of companies it changes is the risk, not the number of lines |
| "The pull request text is enough evidence" | The next agent looks in `docs/audits/`, and CI looks for the record |
| "I read the changes myself" | You know the answer that you want. The readers must not |
| "I compared six similar companies" | The tool compares all of them in minutes |
| "Another agent confirmed the cause" | Check it on the rows |
| "The user wants it today" | The steps take less time than a second correction. Say when it will be live |
