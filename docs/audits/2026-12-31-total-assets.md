# 2026-12-31 — total assets: read the total row, not a subtotal

## Cause

edgartools gives several balance-sheet rows the standard concept `Assets`, for example held-to-maturity securities. The
extractor took the first one at the lowest level. For 32 of 1,019 us-gaap filers that is a subtotal (JPM 270,134 for
4,424,900; HBNC 0.0 for 6,436.6; $M). A second script confirmed the count. All 1,019 have a `us-gaap_Assets` row.

The same choice was in `_beneish`. The backtest extractor `_xbrl_facts.py` reads the `Assets` tag and does not have the
fault. Cash has the same fault in its own bucket and gets its own change.

## Design

Read the non-dimensional `us-gaap_Assets` row, by date, with gaps allowed. For an IFRS filer, read
`ifrs-full_Assets`. Without either row the value is missing; the bucket serves only a frame without raw tags. Use one function in `extract_financials` and `_beneish`.

Check that does not use the chosen row: `LiabilitiesAndStockholdersEquity` must have the same size. It holds for 31 of the
32; CGBD prints no such total.

Used by `asset_growth` and `accruals` (both score legs are off, and masked for financials), the Altman and Beneish flags,
the Beneish values in the `/deep` prompt, the `/ideas` filter (which rejects a name with either flag), and stored
snapshots. `total_liabilities` uses it when a filer has no such row. No gate in `check_gates` reads it.

## Design review

A separate agent simulated the rule on all 1,019 filers and found no company that it makes wrong or empty.

- CCI has the row for 2 of 4 dates. A rule that needs a complete series would empty it. **Taken:** gaps are allowed.
- CODI has two rows with equal values. **No action:** the first one is correct.
- SLN prints liabilities plus equity as a negative number. **Taken:** the check compares sizes.

## Pass limit

Set before the sample: all companies whose total assets change (32 expected), seed 20270102. At least 90% correct, and no
value worse than before. The newest year must be within 1% of the value of both readers. The author and the reviewer had
already seen the values of these companies; the readers had not.

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies (1,019 us-gaap, 108 IFRS), `23ba17c` against this change:

| Field | Changed |
|---|---|
| `total_assets` | 32 higher, none lower, gone or added |
| `accruals` | the same 32, all closer to zero, because they are divided by the correct total |
| `asset_growth` | the same 32: 17 change sign, 12 are nearer to zero, 3 are larger |

ABCB AUB BCSF CCBG CGBD EWSB FBNC FFIN FIBK FITB FRBP GBCI HAPN HBNC JPM KEY MCHB OBDC ORRF PFS PGC PNC SBSI SCHW SMBK STT UBSI UCB
WABC WAFD WFC WSFS. The signs changed because the old growth was that of a securities portfolio. `total_liabilities`,
the other Altman inputs and the Beneish indices do not change for any company.

## Independent check

Two readers worked out total assets for all 32 from the balance-sheet rows, without our values. The second one started
from the liabilities side and the sum of the asset rows. **Both agree with the new value in 32 of 32 cases (limit: 90%). No
value is worse than before.** The readers were AI agents.

## Code review

- The bucket could still give a subtotal to a filer without a usable total row. No saved filer has the case.
  **Corrected** with two tests: the value is now missing.
- The list of uses was not complete. **Corrected** above.
- Several rows at the lowest level: the first one is used, and if it is empty the value is missing. No saved filer has
  such rows, so this did not change.

## Limits

- Snapshots and briefs that were stored before this change keep the old values.
- AAPG has no total assets value, before and after.
- The live scores do not move, because both score legs that use the value are off.
