"""Daily cap on Google Maps spending.

Every Google call goes through `spend(sku, units)` first. Each SKU gets a daily allowance of
its fair share of Google's free monthly usage (free_monthly / 31) plus its share of the
daily budget (GOOGLE_DAILY_BUDGET_USD, default $0.50) at list price. Once a SKU's allowance
is used up, `spend` returns False and the app falls back to the free option (straight-line
estimates, OpenStreetMap address lookup and map) until midnight Pacific, when Google's
daily counters also reset.

So even with the free usage gone, Google can't bill more than about the budget per day.
The counter lives in memory: restarting the server resets it, so keep Google's own budget
alert on as a backstop.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")

# sku: (free units per month, US$ per 1,000 units, share of the daily budget)
SKUS = {
    "route_matrix": (10_000, 5.00, 0.40),   # Routes: Compute Route Matrix Essentials (per element)
    "routes": (10_000, 5.00, 0.25),         # Routes: Compute Routes Essentials (per request)
    "geocoding": (10_000, 5.00, 0.10),      # Geocoding (per request, incl. picked suggestions)
    "map_loads": (10_000, 7.00, 0.15),      # Maps JavaScript API dynamic map loads
    "autocomplete": (10_000, 2.83, 0.10),   # Places Autocomplete (New) requests (per keystroke batch)
}

_lock = threading.Lock()
_day = None
_used: dict[str, int] = {}


def daily_budget() -> float:
    try:
        return max(0.0, float(os.environ.get("GOOGLE_DAILY_BUDGET_USD", "0.50")))
    except ValueError:
        return 0.50


def allowance(sku: str) -> int:
    free_monthly, per_1000, share = SKUS[sku]
    return free_monthly // 31 + int(daily_budget() * share / per_1000 * 1000)


def _roll_day() -> None:
    global _day
    today = datetime.now(PACIFIC).date()
    if today != _day:
        _day = today
        _used.clear()


def spend(sku: str, units: int = 1) -> bool:
    """Reserve `units` of a SKU for today. False means: don't call Google, use the fallback."""
    with _lock:
        _roll_day()
        if _used.get(sku, 0) + units > allowance(sku):
            return False
        _used[sku] = _used.get(sku, 0) + units
        return True


def summary() -> dict:
    with _lock:
        _roll_day()
        return {"daily_budget_usd": daily_budget(),
                "used_today": {sku: f"{_used.get(sku, 0)}/{allowance(sku)}" for sku in SKUS}}


def reset() -> None:  # for tests
    with _lock:
        _used.clear()
