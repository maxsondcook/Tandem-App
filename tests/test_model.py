from datetime import datetime, timezone

import pytest

from app.model import MODEL, minutes_after_4pm, predict_docks


def test_prediction_is_the_regression_formula():
    c = MODEL["coefficients"]
    expected = (MODEL["intercept"] + c["docks_now"] * 10 + c["docks_change_15"] * -2
                + c["capacity"] * 40 + c["minutes_after_4pm"] * 60)
    assert predict_docks(10, -2, 40, 60) == pytest.approx(expected)


def test_prediction_stays_between_zero_and_capacity():
    assert predict_docks(0, -20, 30, 0) == 0.0
    assert predict_docks(30, 20, 30, 0) == 30.0


def test_minutes_after_4pm_uses_new_york_time():
    # 21:30 UTC on Oct 14 is 5:30 PM in New York (daylight time)
    assert minutes_after_4pm(datetime(2026, 10, 14, 21, 30, tzinfo=timezone.utc)) == 90


def test_minutes_after_4pm_is_kept_inside_rush_hours():
    assert minutes_after_4pm(datetime(2026, 10, 14, 14, 0, tzinfo=timezone.utc)) == 0    # 10 AM
    assert minutes_after_4pm(datetime(2026, 10, 15, 2, 0, tzinfo=timezone.utc)) == 180   # 10 PM
