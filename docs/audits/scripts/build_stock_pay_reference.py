"""Print `STOCK_PAY_REF` of research/capital_allocation.py: stock-based compensation (SBC) as a
share of free cash flow (FCF) for large US filers, from SEC XBRL frames.

    uv run python docs/audits/scripts/build_stock_pay_reference.py 2025

Filter: revenue of $1B or more; SBC tagged and not negative; capital spending tagged; FCF > 0.
Run on 2026-12-26 for 2025: 1,158 filers, 1,015 with FCF > 0, quartiles 6.3% / 11.6% / 25.2%.
"""
from __future__ import annotations

import os
import sys
from statistics import quantiles

import httpx

from shortlist.edgar.sec_throttle import sec_throttle
from shortlist.env import load_env


def frame(tag: str, year: int) -> dict[int, float]:
    sec_throttle()()
    r = httpx.get(f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD/CY{year}.json",
                  headers={"User-Agent": os.environ["SEC_IDENTITY"]}, timeout=60)
    r.raise_for_status()
    return {d["cik"]: d["val"] for d in r.json()["data"]}


def main(year: int) -> None:
    load_env()
    ocf = frame("NetCashProvidedByUsedInOperatingActivities", year)
    pay = frame("ShareBasedCompensation", year)
    capex = {**frame("PaymentsToAcquireProductiveAssets", year),
             **frame("PaymentsToAcquirePropertyPlantAndEquipment", year)}
    revenue = {**frame("RevenueFromContractWithCustomerExcludingAssessedTax", year),
               **frame("Revenues", year)}
    pop = [c for c in ocf if revenue.get(c, 0) >= 1e9 and pay.get(c, -1) >= 0 and c in capex]
    ratios = [pay[c] / (ocf[c] - capex[c]) for c in pop if ocf[c] > capex[c]]
    q = quantiles(ratios, n=4)
    print(f"{len(pop):,} filers, {len(ratios):,} with FCF > 0, quartiles "
          + " / ".join(f"{x:.1%}" for x in q))


if __name__ == "__main__":
    main(int(sys.argv[1]))
