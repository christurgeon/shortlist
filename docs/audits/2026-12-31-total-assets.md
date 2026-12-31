# 2026-12-31 — total assets: read the total row, not a subtotal

## Cause

edgartools gives several balance-sheet rows the standard concept `Assets`, for example held-to-maturity securities. The
extractor took the first one at the lowest level. For 32 of 1,019 us-gaap filers that is a subtotal (JPM 270,134 for
4,424,900; HBNC 0.0 for 6,436.6; $M). A second script confirmed the count. All 1,019 have a `us-gaap_Assets` row.

The same choice was in `_beneish`. The backtest extractor `_xbrl_facts.py` reads the `Assets` tag and does not have the
fault. Cash has the same fault in its own bucket and gets its own change.

## Design

Read the non-dimensional `us-gaap_Assets` row, by date, with gaps allowed. Use the bucket only when a filer has no such
row (IFRS filers). Use one function in `extract_financials` and `_beneish`.

Check that does not use the chosen row: `LiabilitiesAndStockholdersEquity` must have the same size. It holds for 31 of the
32; CGBD prints no such total.

Used by `asset_growth` and `accruals` (both score legs are off, and masked for financials), the Altman and Beneish flags,
and stored snapshots. No gate reads it.

## Design review

A separate agent simulated the rule on all 1,019 filers and found no company that it makes wrong or empty.

- CCI has the row for 2 of 4 dates. A rule that needs a complete series would empty it. **Taken:** gaps are allowed.
- CODI has two rows with equal values. **No action:** the first one is correct.
- SLN prints liabilities plus equity as a negative number. **Taken:** the check compares sizes.

## Pass limit

Set before the sample: all companies whose total assets change (32 expected), seed 20270102. At least 90% correct, and no
value worse than before. The newest year must be within 1% of the value of both readers. The author and the reviewer had
already seen the values of these companies; the readers had not.

