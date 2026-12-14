"""Model v5 in the app: same predictions and % as the model repo, and the live inputs built right."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app import model_v5 as m
from app.live import LiveFeed, parse_information

CHECK = json.loads((m.FILES / "check.json").read_text())
NY = ZoneInfo("America/New_York")
COUNTS = [pytest.param(c, marks=pytest.mark.skipif(not m.has_model(c), reason=f"no {c} model files"))
          for c in ("docks", "bikes")]


@pytest.mark.parametrize("count", COUNTS)
def test_trees_and_table_match_the_model_repo_exactly(count):
    """300 rows the export scored: the app's trees and lookup must give the same answers."""
    model = m.model(count)
    assert model.meta.get("count", "docks") == count
    for row in json.loads((m.FOLDERS[count] / "check.json").read_text()):
        x = [m._num(row[m.BASE_INPUTS.get(f, f)]) for f in model.features]     # v5: 9 inputs; v6 adds more
        pred = min(max(row["n"] + float(model.predict([x])[0]), 0), row["capacity"])
        assert pred == pytest.approx(row["pred"], abs=1e-4)
        i = model.row[row["station_id"]]
        assert m.situation(*_dow_for(row)) == row["situation"]
        assert model.habit[i, row["day_type"], int(row["hour_dec"])] == pytest.approx(row["habit"], abs=1e-5)
        p, lo, hi = model.lookup(row["situation"], row["h"], row["n"], int(model.tier[i]), pred)
        assert p == pytest.approx(row["chance"], abs=1e-9)
        assert (lo, hi) == pytest.approx((row["err_low"], row["err_high"]), abs=1e-6)


def _dow_for(row):
    """A weekday with the row's day type (Mon for Mon-Thu, Fri, Sat) and its hour."""
    return {0: 0, 1: 4, 2: 5}[row["day_type"]], row["hour_dec"]


def test_situations_match_the_blocks():
    assert m.situation(0, 5.9) == 0 and m.situation(0, 6.0) == 1 and m.situation(3, 17.5) == 3
    assert m.situation(4, 8.0) == 6 and m.situation(4, 23.0) == 9
    assert m.situation(5, 3.0) == 10 and m.situation(6, 12.0) == 12 and m.situation(6, 19.0) == 13


def test_trip_lengths_blend_between_trained_ones():
    assert m.blend(13) == (10, 15, pytest.approx(0.6))
    assert m.blend(2) == (5, 10, 0.0) and m.blend(75)[:2] == (60, 60) and m.blend(60)[:2] == (60, 60)


def test_labels_are_just_the_percent_to_the_nearest_5():
    assert m.label(0.87) == "85%" and m.label(0.99) == "100%"
    assert m.label(0.5) == "50%" and m.label(0.02) == "0%"


def test_live_inputs_and_estimates():
    sid = CHECK[0]["station_id"]
    info = {"data": {"stations": [{"station_id": sid, "name": "A", "lat": 40.74, "lon": -73.99, "capacity": 30},
                                  {"station_id": "new-dock", "name": "B", "lat": 40.75, "lon": -73.99,
                                   "capacity": 20}]}}
    now = datetime(2026, 12, 2, 17, 30, tzinfo=NY).timestamp()       # Wednesday, evening rush

    def payload(d1, d2):
        return {"last_updated": now, "data": {"stations": [
            {"station_id": s, "num_bikes_available": 1, "num_docks_available": d, "is_installed": 1,
             "is_renting": 1, "is_returning": 1, "last_reported": now} for s, d in ((sid, d1), ("new-dock", d2))]}}

    f = LiveFeed()
    f.stations = parse_information(info)
    f.apply_status(payload(9, 5), now - 15 * 60)
    f.apply_status(payload(7, 5), now - 5 * 60)
    f.apply_status(payload(4, 5), now)
    a, b = f.stations[sid], f.stations["new-dock"]
    x = m.station_inputs(f, a, now)
    assert (x["n"], x["trend5"], x["trend15"], x["missing"]) == (4.0, -3.0, -5.0, 0.0)
    assert x["day_type"] == 0 and x["situation"] == 3 and x["hour_dec"] == 17.5
    y = m.station_inputs(f, b, now)
    assert y["habit"] == 0.0 and y["tier"] == m.MIDDLE_TIER          # not in the export
    est = m.chances(f, [a, b, a], [8.0, 8.0, 40.0], now)
    for e, cap in zip(est, (30, 20, 30)):
        assert 0 <= e.chance <= 1 and 0 <= e.low <= e.predicted <= e.high <= cap


def test_missing_history_is_flagged():
    sid = CHECK[0]["station_id"]
    f = LiveFeed()
    f.stations = parse_information({"data": {"stations": [
        {"station_id": sid, "name": "A", "lat": 40.74, "lon": -73.99, "capacity": 30}]}})
    now = 1_800_000_000.0
    f.apply_status({"last_updated": now, "data": {"stations": [
        {"station_id": sid, "num_docks_available": 4, "is_installed": 1, "is_returning": 1}]}}, now)
    x = m.station_inputs(f, f.stations[sid], now)
    assert x["missing"] == 1.0 and x["trend5"] == 0.0 and x["trend15"] == 0.0


@pytest.mark.skipif(not m.has_model("bikes"), reason="no bike model files")
def test_bike_inputs_use_bikes_and_their_trend():
    f = LiveFeed()
    f.stations = parse_information({"data": {"stations": [
        {"station_id": "X", "name": "X", "lat": 40.73, "lon": -73.99, "capacity": 20}]}})
    now = datetime(2026, 12, 2, 17, 30, tzinfo=NY).timestamp()
    for minutes_ago, bikes in ((15, 9), (5, 6), (0, 4)):
        f.apply_status({"last_updated": now, "data": {"stations": [
            {"station_id": "X", "num_bikes_available": bikes, "num_ebikes_available": 0,
             "num_docks_available": 20 - bikes, "is_installed": 1, "is_renting": 1, "is_returning": 1,
             "last_reported": now}]}}, now - minutes_ago * 60)
    x = m.station_inputs(f, f.stations["X"], now, "bikes")
    assert (x["n"], x["trend5"], x["trend15"], x["missing"]) == (4.0, -2.0, -5.0, 0.0)
    est = m.bike_chances(f, [f.stations["X"]], [4.0], now)[0]
    assert 0 <= est.chance <= 1 and est.low <= est.high


def test_neighbour_inputs_use_the_recorded_neighbours():
    """v6 inputs, as model/v6_inputs.neighbour_arrays: fill over the neighbours reported now, 15-minute
    change over those also seen 15 minutes ago; the dock itself is not counted; none in range -> None."""
    info = {"data": {"stations": [
        {"station_id": "A", "name": "A", "lat": 40.7300, "lon": -73.99, "capacity": 10},
        {"station_id": "B", "name": "B", "lat": 40.7309, "lon": -73.99, "capacity": 20},   # ~100 m
        {"station_id": "C", "name": "C", "lat": 40.7318, "lon": -73.99, "capacity": 10},   # ~200 m
        {"station_id": "F", "name": "F", "lat": 40.7750, "lon": -73.99, "capacity": 10}]}}  # ~5 km
    now = datetime(2026, 12, 2, 17, 30, tzinfo=NY).timestamp()

    def payload(docks):
        return {"last_updated": now, "data": {"stations": [
            {"station_id": s, "num_bikes_available": 1, "num_docks_available": d, "is_installed": 1,
             "is_renting": 1, "is_returning": 1, "last_reported": now} for s, d in docks.items()]}}

    f = LiveFeed()
    f.stations = parse_information(info)
    f.apply_status(payload({"A": 1, "B": 4, "F": 3}), now - 15 * 60)       # C not reported yet
    f.apply_status(payload({"A": 1, "B": 10, "C": 5, "F": 3}), now)
    assert m.nearest(f, f.stations["A"], 5, 600) == ["B", "C"]
    a = m.neighbour_inputs(f, f.stations["A"], now, "docks", k=5, max_m=600, minutes=15)
    assert a["nbr_fill"] == pytest.approx((10 + 5) / (20 + 10))
    assert a["nbr_t15"] == 10 - 4                                            # C has no 15-minute history
    far = m.neighbour_inputs(f, f.stations["F"], now, "docks", k=5, max_m=600, minutes=15)
    assert far == {"nbr_fill": None, "nbr_t15": None}
