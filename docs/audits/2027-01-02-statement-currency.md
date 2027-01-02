# 2027-01-02 — statements in another currency were used as dollars

## Cause

`Statements` has no currency. The bridge divides its amounts by a dollar price or market value, and the comments there say "absolute USD". 76 of 1,127 saved filers report in another
currency (EUR 20, CNY 15, CAD 13, BRL 8, and others). Live on 2027-01-02, with FMP gated:

| Company | Currency | P/E shown | Free cash flow yield shown | Value score |
|---|---|---|---|---|
| NVO | DKK | 1.7 | 33% | 100 |
| KT | KRW | 0.0025 | 15,675% | 100 |
| HMC | JPY | -0.33 | 1,136% | 100 |
| DRD | ZAR | 4.5 | 112% | 83 |

NVO had a composite of 83.8, first of the six companies in that run. MUFG had a shareholder yield of 754%. The Finnhub source already leaves such a market value empty, because no source of exchange rates exists.

## Design

1. `Statements.statement_currency`: EDGAR takes the most common ISO 4217 currency in the units of the income statement rows (all periods). On the 76 filers this is right also where a few rows are
   in dollars (RDY 191 to 18, TLK 378 to 31). FMP takes `reportedCurrency`. Not known stays None.
2. The merge keeps the currency of the statements that win. It does not fill from statements with a different known currency.
3. If the currency is known and is not USD, the bridge computes no `fcf_yield`, `ebit_ev_yield`, `shareholder_yield`, `altman_z`, `pe_ttm` (and its median), `pe_12m` or split ratio.
   A ratio that the vendor supplies stays. Ratios inside the statements (margins, growth, coverage, debt to EBITDA) stay.
4. `/deep` computes no implied growth from a foreign cash flow, and names the currency of the amounts.
5. None stays as today, so that a failure to read the unit does not remove the ratios of a domestic company.

Not in this change: an exchange rate; P/E for a share that stands for several ordinary shares (BABA 8 to 1); two currencies in one series (RDY, TLK).

Check that does not use the units: the currency that the text of the annual report states.

## Design review

"Build after changes". The author measured the mixed filings again and agreed with each finding.

- RDY and TLK print the newest year partly in dollars for convenience, so their sales growth reads as -89% and -99%. **Changed:** if a second currency has more than 10% of the newest year,
  EDGAR supplies no statements, and the reason is an error of the source. Measured: RDY 26%, TLK 25%, all others 6% or less.
- Item 4 missed the report, the chat, the trade plan, the base-rate size class, government contracts as a share of sales, and "$" labels. **Changed:** one helper, `reverse_dcf.usd_market_cap`, and
  one field, `StockMetrics.foreign_currency`, which each of these reads.
- The reason for the missing value would be false ("recovered from EDGAR"). **Changed:** the coverage note names the currency.
- `currency` must not count as a data field, and the merge must skip a donor in another currency. **Changed.**
- `pe_vs_history` is dropped too. The currency cancels there, but exchange-rate moves do not, and it would set the whole value score alone.
- Shares that stand for several ordinary shares: a separate change.

## Pass limit

Set before any sample. `value_diff.py` does not read the currency, so the check is on the currency itself: 50 companies, seed 20270111, 30 of the 76 and 20 other filers of Forms 20-F and 40-F.
Two readers get only text from the annual report. At least 90% must be correct (both readers agree with us), and no company that reports in dollars may get another
currency. The author had already seen the currency list; the readers had not.

## Old and new values

`value_diff.py` does not read the currency: no extracted value changes. Live results for the same companies with the code before and after this change:

| Company | Composite | Value | Flag that stops |
|---|---|---|---|
| NVO | 83.8 to 77.6 | 100 to missing | falling_knife |
| KT | 66.1 to 53.1 | 100 to missing | value_trap |
| HMC | 56.7 to 43.3 | 100 to missing | value_trap |
| DRD | 74.4 to 71.6 | 83.4 to missing | |
| SPOT | 44.5 to 50.2 | 26.1 to missing | |
| BABA, MUFG, ITUB | no change | no change | |

Both flags need a value score, and that score was false. RDY and TLK now give no EDGAR statements. In `/deep`, a BUY on a foreign company without a computed trade plan becomes HOLD, as the existing rule
says for a missing plan. No leg, weight or band changes, so no pre-registered test is necessary.

## Independent check

Two readers took the currency from text of the annual reports. **Both agree with 48 of 50 (96%, limit 90%), and no company that reports in dollars got another currency.** The two others:

- RDY: both readers say INR. The code gives no currency on purpose, because the newest year is partly in dollars.
- BVN: the text did not let one reader decide. The other agrees (USD).

CP was read from an old report (2014), because its newest annual reports are of Form 10-K. The readers were AI agents.

## Code review

"Ship after fixes". All corrected, and 20 of 20 deliberate breaks make a test fail:

- No test covered the line that carries the currency from the filing, nor most consumers.
- The printed note and the FMP note still gave a false reason, and the advice to run again was lost.
- The merge could drop a currency that only the second source knows.
- A change of currency between years was not seen, and the unit had to be lower case.

## Limits

- No exchange rate: the price ratios of these companies are missing, not converted.
- One vendor ratio can still set the value score alone. We did not check how the vendor converts.
- A filing whose units cannot be read counts as dollars, with a line in the log.
- A share that stands for several ordinary shares still gives a wrong P/E for a company that reports in dollars.
- The list of 76 companies comes from IFRS filers and a search by currency for US GAAP filers. Others can exist; the rule does not use the list.
