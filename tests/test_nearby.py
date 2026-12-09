"""The "filling fast" note: how the docks around a dock changed over the last 15 minutes."""

from app import nearby
from app.live import LiveFeed, parse_information
from app.planner import plan_trip
from app.routing import StraightLineRouter

NOW = 1_800_000_000.0

# Four docks within a few blocks, and one ~3 km away (never a neighbour).
INFO = {"data": {"stations": [
    {"station_id": "A", "name": "Dock A", "lat": 40.7440, "lon": -73.9950, "capacity": 20},
    {"station_id": "B", "name": "Dock B", "lat": 40.7448, "lon": -73.9950, "capacity": 20},
    {"station_id": "C", "name": "Dock C", "lat": 40.7440, "lon": -73.9940, "capacity": 20},
    {"station_id": "D", "name": "Dock D", "lat": 40.7432, "lon": -73.9955, "capacity": 20},
    {"station_id": "FAR", "name": "Far Dock", "lat": 40.7700, "lon": -73.9950, "capacity": 20},
]}}


def status(t, **bikes_docks):
    return {"last_updated": t, "data": {"stations": [
        {"station_id": sid, "num_bikes_available": b, "num_ebikes_available": 0, "num_docks_available": d,
         "is_installed": 1, "is_renting": 1, "is_returning": 1, "last_reported": t}
        for sid, (b, d) in bikes_docks.items()]}}


def feed_over_15_min(before: dict, after: dict) -> LiveFeed:
    f = LiveFeed()
    f.stations = parse_information(INFO)
    f.apply_status(status(NOW, **before), NOW)
    f.apply_status(status(NOW + 16 * 60, **after), NOW + 16 * 60)
    return f


def test_neighbours_are_the_nearest_and_close_by():
    same = {k: (5, 15) for k in ["A", "B", "C", "D", "FAR"]}
    f = feed_over_15_min(same, same)
    names = [s.station_id for s in nearby.neighbours(f, f.stations["A"])]
    assert set(names) == {"B", "C", "D"}           # FAR is ~3 km away: left out
    assert names[0] in {"B", "C", "D"}


def test_area_filling_up_is_notable():
    before = {"A": (5, 15), "B": (5, 15), "C": (5, 15), "D": (5, 15), "FAR": (5, 15)}
    after = {"A": (8, 12), "B": (7, 13), "C": (6, 14), "D": (5, 15), "FAR": (0, 20)}
    f = feed_over_15_min(before, after)
    t = nearby.area_trend(f, f.stations["A"], "docks", NOW + 16 * 60)
    assert t["change"] == -6                       # 3 + 2 + 1 fewer free docks; FAR's change is not counted
    assert t["docks_counted"] == 4
    assert t["notable"] is True
    assert t["minutes"] == 15


def test_bikes_count_for_the_pick_up():
    before = {k: (6, 14) for k in "ABCD"}
    after = {"A": (5, 15), "B": (6, 14), "C": (6, 14), "D": (6, 14)}
    f = feed_over_15_min(before, after)
    t = nearby.area_trend(f, f.stations["A"], "bikes", NOW + 16 * 60)
    assert t["count"] == "bikes" and t["change"] == -1 and t["notable"] is False


def test_unknown_until_watched_for_15_minutes():
    f = LiveFeed()
    f.stations = parse_information(INFO)
    f.apply_status(status(NOW, A=(5, 15), B=(5, 15)), NOW)
    assert nearby.area_trend(f, f.stations["A"], "docks", NOW + 60) is None


def test_plan_carries_the_area_trend_for_both_ends():
    stations = {"data": {"stations": [
        {"station_id": "S1", "name": "Start", "lat": 40.7300, "lon": -73.9950, "capacity": 20},
        *INFO["data"]["stations"][:4]]}}
    f = LiveFeed()
    f.stations = parse_information(stations)
    f.apply_status(status(NOW, S1=(10, 10), A=(5, 15), B=(5, 15), C=(5, 15), D=(5, 15)), NOW)
    later = NOW + 16 * 60
    f.apply_status(status(later, S1=(9, 11), A=(9, 11), B=(8, 12), C=(5, 15), D=(5, 15)), later)
    p = plan_trip(f, StraightLineRouter(), (40.7295, -73.9950), (40.7441, -73.9950), now=later)
    assert p["start_dock"]["area_trend"]["count"] == "bikes"
    assert p["end_dock"]["area_trend"]["count"] == "docks"
    assert p["end_dock"]["area_trend"]["change"] == -7
    assert p["end_dock"]["area_trend"]["notable"] is True
