"""Tandem v1 model, applied (not fitted) in the app.

The fitted numbers live in app/model_v1.json, written by the model repo
(maxsondcook/tandem-model). This file only plugs a station's numbers into
that regression: free docks 30 minutes from now, from docks free now, the
change over the last 15 minutes, capacity, and minutes after 4 PM New York time.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MODEL = json.loads((Path(__file__).resolve().parent / "model_v1.json").read_text())
MINUTES_AHEAD: int = MODEL["minutes_ahead"]
LOW_DOCKS: int = MODEL["low_docks"]  # fewer predicted free docks than this -> pick another dock
RUSH_START, RUSH_END = MODEL["rush_hours_new_york"]
NEW_YORK = ZoneInfo("America/New_York")


def minutes_after_4pm(at: datetime) -> int:
    """Minutes after 4 PM New York time, kept inside the 4-7 PM window the model was trained on."""
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    local = at.astimezone(NEW_YORK)
    minutes = (local.hour - RUSH_START) * 60 + local.minute
    return max(0, min(minutes, (RUSH_END - RUSH_START) * 60))


def predict_docks(docks_now: int, docks_change_15: int, capacity: int, minutes: int) -> float:
    """Model v1: free docks MINUTES_AHEAD minutes from now, kept between 0 and capacity."""
    c = MODEL["coefficients"]
    raw = (
        MODEL["intercept"]
        + c["docks_now"] * docks_now
        + c["docks_change_15"] * docks_change_15
        + c["capacity"] * capacity
        + c["minutes_after_4pm"] * minutes
    )
    return max(0.0, min(raw, float(capacity)))


def decide(predicted_docks: float) -> dict:
    """Decision rule: fewer than LOW_DOCKS predicted free docks on arrival -> pick a new dock."""
    if predicted_docks < LOW_DOCKS:
        return {"pick_new_dock": True,
                "message": f"Pick a new dock: fewer than {LOW_DOCKS} free docks predicted in {MINUTES_AHEAD} minutes."}
    return {"pick_new_dock": False,
            "message": f"Head there: at least {LOW_DOCKS} free docks predicted in {MINUTES_AHEAD} minutes."}
