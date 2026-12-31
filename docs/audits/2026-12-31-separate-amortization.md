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

The last rule accepts six mixed rows (AVGO ACEL COKE CSW DXPE JJSF), because the part that does not belong is smaller than the omission.
Left out: amortization of debt cost, leases, contract and commission cost, cloud software, content, inventory step-up, nuclear fuel, regulatory assets and
investments.

Veto: a row is rejected if the children of the parent add up to its printed value without the row and not with it. A blank older year of an
added row counts as zero. A negative row is not added.

`_beneish` does not change: its depreciation index compares depreciation with property.

Used by EBITDA, and through it by net debt / EBITDA (`over_leveraged` gate, macro flag), EV/EBITDA fallbacks and `/deep`.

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

