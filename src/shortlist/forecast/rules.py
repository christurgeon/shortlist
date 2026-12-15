"""Constants fixed by `docs/audits/2026-12-15-hidden-forecast-prereg.md`. Changing one during
the test needs a dated amendment to that file first. Nothing here is read from config."""
from datetime import date

MODEL = "claude-opus-5-5"
SCHEMA = 1

MIN_LEAD_DAYS = 14
MIN_DAYS_AFTER_RELEASE = 10
MAX_RELEASE_AGE_DAYS = 120
SPLIT_TOLERANCE = 0.05
SCALE_REPORT = 0.25
MIN_GROUP = 20
MIN_GROUPS = 6
MIN_GUIDED = 5
MIN_FIRM_GROUPS = 3
SETTLE_DUE_DAYS = 30
SETTLE_GIVE_UP_DAYS = 120
REFRESH_AFTER_DAYS = 7
MAX_ATTEMPTS = 5

FIRST_TARGET_MONTH = "2027-01"
LAST_TARGET_MONTH = "2028-12"
FINAL_AFTER = date(2029, 4, 30)
FINAL_BY = date(2029, 7, 31)

PRICE_BAND = (0.5, 2.0)
MIN_PRICE_DAYS = 200
SPLIT_LOOKBACK_DAYS = 365

MDA_CHARS = 60_000
RELEASE_CHARS = 30_000
RELEASE_ITEMS = ("2.02",)

# One-sided Student t critical values at 0.05, by degrees of freedom (groups - 1).
T_CRIT_ONE_SIDED_05 = {5: 2.015, 6: 1.943, 7: 1.895}
