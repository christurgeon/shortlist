# 2026-12-31 — depreciation and amortization: add a separate amortization row

## Cause

The extractor reads one row of the `DepreciationExpense` bucket from the cash-flow statement. Many filers print the amortization of
intangible assets in a second row, which it left out. ABBV: 762 read, 7,377 left out ($M). TMO 1,050 and 1,730. ROP 40 and 858. A second script
found 146 of 1,019 us-gaap filers that were low by 5% or more.

`_beneish` reads its own depreciation on purpose (see Design). The backtest extractor `_xbrl_facts.py` reads one tag of a list, so it is
low for the same filers when they do not tag a total.

## Design

`dep_amort` is the chosen row plus each distinct row without a dimension that has the same calculation parent and is amortization of intangible
assets. This list was frozen before the sample:

- the tag `AmortizationOfIntangibleAssets`, unless the label names a market lease, a lease, an unfavorable item or a contract;
- the label is only "Amortization" or "Amortization expense", under `AdjustmentForAmortization`, `AmortizationOfDeferredCharges`,
  `OtherAmortizationOfDeferredCharges` or a company tag that names no regulatory asset or liability;
- the label starts with amortization of (acquired, other, ...) intangibles, or "(acquired) intangibles amortization", under the same tags, unless a company tag names a
  market item, a regulatory asset or a liability.

The last rule accepts mixed rows: right-of-use assets, deferred or customer cost and inventory step-up (AVGO ACEL COKE CSW DXPE JJSF),
"other" (PRGS SLAB) and impairment (TTWO AON ABCL). Without the row, the value is much too low; with it, it can be somewhat too high. The
frames do not show the size of the part that does not belong.
Left out: amortization of debt cost, leases, contract and commission cost, cloud software, content, inventory step-up, nuclear fuel, regulatory assets and
investments.

Veto: a row is rejected if the children of the parent add up to its printed value without the row and not with it. A blank older year of an
added row counts as zero. A negative row is not added. On the saved filings, neither rule changed a value.

`_beneish` does not change: its depreciation index compares depreciation with property.

Used by EBITDA, and through it by net debt / EBITDA (`over_leveraged` gate, macro flag) and `/deep`.

## Design review

A separate agent simulated the rule on all 1,019 filers.

- The first design refused a chosen row that names amortization. That blocked 52 good corrections (ROP, AMD, GPN, FISV, HD) and prevented no double
  count. **Taken:** the condition is gone, and the sum of the section is a veto.
- Beneish must not change. **Taken.**
- Calculation weights are not reliable (G, AM and AGCO have -1 on rows that add). **Taken:** not used for the added value.
- 8 filers have no proof by sum (BRSL CFFN DHR LYV TSN PPL TRS SCI). **Accepted:** their rows name intangible amortization.

## Pass limit

Set before the sample: 50 companies whose `dep_amort` changes (about 168 expected), seed 20270104. At least 90% correct, and no value worse
than before. The newest year must be within 1% of the value of both readers. The author and the reviewer had already seen many of these rows; the
readers had not. A gate result is never a reason to change the list.

## Old and new values

`scripts/value_diff.py diff`, 1,127 companies, `3cd4dd1` against this change:

| Field | Changed |
|---|---|
| `dep_amort` | 167 higher, none lower, gone or added |
| `ebitda` | 130 of the same companies, never lower; 3 change from negative to positive |

166 are us-gaap filers. PKX files IFRS and prints the same two kinds of rows. The simulation had 168: it also counted BOOT and STAA,
which have only a very small value in an older year. In 158 sections the rows add up to the printed total with the new row.

Net debt / EBITDA crosses 4.0, from filing values only: CSW 4.5 to 3.6, DLX 5.5 to 3.8, JBTM 6.2 to 3.8, LGN 6.4 to 3.4, MLAB 5.2 to 3.0, OXM 4.3
to 3.1, PFGC 4.7 to 3.95, TTWO 15.6 to 1.2. SYNA had negative EBITDA and now has 4.8. With all conditions of the `over_leveraged` gate, CSW DLX
JBTM LGN MLAB stop failing it, and SYNA starts.

## Independent check

Two readers worked out depreciation and amortization for 50 random changed companies from the cash-flow rows, without our values. **Both agree
with the new value in 48 of 50 cases (96%, limit: 90%). No value is worse than before.** The readers were AI agents.

- WLY: the readers disagree about "product development assets". One of them has our value (127.4), the other 143.5.
- AGYS: both say 10.2, we have 9.6, and had 3.8. "Amortization of developed technology acquired" is not in the frozen list.

## Code review

No double count and no wrong newest value in the 167.

- The record did not name the rows with impairment, and gave a wrong reason for mixed rows. **Corrected** in Design.
- The record named a use that does not exist (EV/EBITDA). **Corrected.**
- Two parts of the veto had no test. **Corrected** with two tests.
- A company tag that names debt or content would pass under the label "Amortization". No saved filer has one. **Not changed:** the list is
  frozen, and a block on the word would wrongly refuse ACIW and BRO.

## Limits

- An impairment in a mixed row makes EBITDA too high for that year (TTWO, AON, ABCL). ABCL 2024 looks like mostly impairment.
- Still too low: COR (495 beside 584, mixed with interest), J (139 beside 92, labelled only "Intangible assets"), IRM and AGYS.
- PPL's "Amortization" (104 beside 1,312) can include regulatory amounts.
- A bank's servicing rights (MTB) and cemetery property (SCI) are not included.
- The backtest extractor is still low for filers without a tagged total.
- Briefs and snapshots that were stored before this change keep the old values.
