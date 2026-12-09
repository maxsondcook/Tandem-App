"""Road data for route options (app/roads.py, scripts/build_road_data.py). Offline: tiny fake layers,
plus the real static files shipped in app/roads/."""

import importlib.util
from datetime import date, datetime
from pathlib import Path

import pytest

from app import roads as R
from app.roads import LineIndex, PointIndex, RoadData

ROOT = Path(__file__).resolve().parent.parent
LAT_M = 1 / 111_320          # one metre north, in degrees
WHEN = datetime(2026, 12, 8, 17, 30, tzinfo=R.NYC)

# A north-south avenue at lon -73.9950 from 40.7300 north; a cross street at 40.7350.
LON = -73.9950


def north(m0: float, m1: float, lon: float = LON) -> list[tuple[float, float]]:
    """A line along the avenue from m0 to m1 metres north of 40.7300."""
    return [(40.7300 + m0 * LAT_M, lon), (40.7300 + m1 * LAT_M, lon)]


def east(at_m: float, half: float) -> list[tuple[float, float]]:
    """A cross street at at_m metres north, half metres each side of the avenue."""
    d = half / R.M_PER_LON
    return [(40.7300 + at_m * LAT_M, LON - d), (40.7300 + at_m * LAT_M, LON + d)]


def city(cobble=(), lanes=(), poor=(), closures=(), crashes=(), potholes=()) -> RoadData:
    r = RoadData(files=None)
    r.cobblestone = LineIndex([(name, pts, {}) for name, pts in cobble])
    r.bike_lanes = LineIndex([(kind, pts, {}) for kind, pts in lanes])
    r.pavement = LineIndex([(name, pts, {}) for name, pts in poor])
    r.set_daily(LineIndex(list(closures)), PointIndex(list(crashes)), PointIndex(list(potholes)))
    return r


ROUTE = north(0, 1000)  # a 1 km ride up the avenue: start dock at 0 m, end dock at 1000 m


def test_riding_along_a_cobbled_street_counts_and_names_it():
    rep = city(cobble=[("Water Street", north(400, 600))]).measure(ROUTE, WHEN)
    assert rep.meters == pytest.approx(1000, abs=10)
    assert rep.cobble_meters == pytest.approx(200, abs=20)
    assert rep.cobble_streets == {"Water Street": rep.cobble_meters}
    assert rep.cobble_dock_start == rep.cobble_dock_end == 0


def test_crossing_a_cobbled_street_does_not_count():
    rep = city(cobble=[("Jane Street", east(500, 300))]).measure(ROUTE, WHEN)
    assert rep.cobble_meters == 0


def test_a_parallel_cobbled_street_a_block_away_does_not_count():
    away = LON + 80 / R.M_PER_LON  # 80 m east: the next street over
    rep = city(cobble=[("Greene Street", north(0, 1000, away))]).measure(ROUTE, WHEN)
    assert rep.cobble_meters == 0


def test_cobblestone_next_to_a_dock_is_allowed_and_reported_separately():
    r = city(cobble=[("Front Street", north(0, 30)), ("Plymouth Street", north(975, 1000))])
    rep = r.measure(ROUTE, WHEN)
    assert rep.cobble_meters == 0
    assert rep.cobble_dock_start == pytest.approx(30, abs=10)
    assert rep.cobble_dock_end == pytest.approx(25, abs=10)


def test_cobblestone_past_the_dock_allowance_counts():
    rep = city(cobble=[("Front Street", north(0, 120))]).measure(ROUTE, WHEN)
    assert rep.cobble_dock_start == pytest.approx(R.DOCK_ALLOWANCE, abs=10)
    assert rep.cobble_meters == pytest.approx(120 - R.DOCK_ALLOWANCE, abs=10)


def test_a_brush_shorter_than_the_minimum_run_is_ignored():
    assert R._runs([None, 3, None, 4, 4, None]) == [None, None, None, 4, 4, None]
    rep = city(cobble=[("Peck Slip", north(500, 508))]).measure(ROUTE, WHEN)
    assert rep.cobble_meters == 0


def test_closures_count_only_on_the_days_they_are_in_effect():
    closures = [("Hudson Street", north(300, 500), {"start": date(2026, 12, 8), "end": date(2026, 12, 8)}),
                ("Bank Street", north(600, 800), {"start": date(2026, 12, 9), "end": date(2027, 1, 6)}),
                ("Perry Street", north(100, 200), {"start": date(2026, 11, 1), "end": date(2026, 12, 7)})]
    r = city(closures=closures)
    assert r.measure(ROUTE, WHEN).closures == ["Hudson Street"]
    assert r.measure(ROUTE, datetime(2026, 12, 9, 9, 0, tzinfo=R.NYC)).closures == ["Bank Street"]


def test_closure_day_is_the_new_york_date_not_utc():
    closures = [("Hudson Street", north(300, 500), {"start": date(2026, 12, 8), "end": date(2026, 12, 8)})]
    late_evening = datetime(2026, 12, 9, 2, 30, tzinfo=R.ZoneInfo("UTC"))  # 9:30 PM Dec 8 in New York
    assert city(closures=closures).measure(ROUTE, late_evening).closures == ["Hudson Street"]


def test_lane_metres_add_up_to_the_route():
    rep = city(lanes=[("protected", north(0, 500)), ("painted", north(500, 700))]).measure(ROUTE, WHEN)
    assert rep.lanes["protected"] == pytest.approx(500, abs=20)
    assert rep.lanes["painted"] == pytest.approx(200, abs=20)
    assert rep.lanes["none"] == pytest.approx(300, abs=20)
    assert sum(rep.lanes.values()) == rep.meters


def test_poor_pavement_metres():
    rep = city(poor=[("Broadway", north(100, 350))]).measure(ROUTE, WHEN)
    assert rep.poor_pavement_meters == pytest.approx(250, abs=20)


def test_crashes_and_potholes_are_counted_once_and_only_when_close():
    on = [(40.7300 + 200 * LAT_M, LON), (40.7300 + 205 * LAT_M, LON)]      # on the route
    beside = [(40.7300 + 600 * LAT_M, LON + 12 / R.M_PER_LON)]              # 12 m to the side
    far = [(40.7300 + 600 * LAT_M, LON + 60 / R.M_PER_LON)]                 # a block away
    rep = city(crashes=on + beside + far, potholes=on + beside + far).measure(ROUTE, WHEN)
    assert rep.crashes == 3       # within 20 m
    assert rep.potholes == 3      # within 15 m
    rep = city(potholes=[(40.7300 + 600 * LAT_M, LON + 18 / R.M_PER_LON)]).measure(ROUTE, WHEN)
    assert rep.potholes == 0


def test_an_empty_or_one_point_path_reports_nothing():
    r = city(cobble=[("Water Street", north(0, 100))])
    assert r.measure([], WHEN).meters == 0
    assert r.measure([(40.73, LON)], WHEN).cobble_meters == 0


def test_without_road_files_the_route_is_marked_unchecked():
    assert RoadData(files=Path("/nowhere")).measure(ROUTE, WHEN).checked is False


def test_parse_closures_and_points_drop_bad_rows():
    rows = [{"onstreetname": "HUDSON STREET", "work_start_date": "2026-12-07T00:00:00.000",
             "work_end_date": "2027-01-06T00:00:00.000",
             "the_geom": {"type": "MultiLineString", "coordinates": [[[-74.0, 40.73], [-74.0, 40.731]]]}},
            {"onstreetname": "X", "work_start_date": "soon", "work_end_date": "2027-01-06",
             "the_geom": {"type": "LineString", "coordinates": [[-74.0, 40.73], [-74.0, 40.731]]}},
            {"onstreetname": "Y", "work_start_date": "2026-12-07", "work_end_date": "2027-01-06",
             "the_geom": {"type": "Point", "coordinates": [-74.0, 40.73]}}]
    out = R.parse_closures(rows)
    assert len(out) == 1
    assert out[0][0] == "Hudson Street"
    assert out[0][1] == [(40.73, -74.0), (40.731, -74.0)]
    assert out[0][2] == {"start": date(2026, 12, 7), "end": date(2027, 1, 6)}
    pts = R.parse_points([{"latitude": "40.73", "longitude": "-73.99"}, {"latitude": "0", "longitude": "0"},
                          {"latitude": None, "longitude": "-73.99"}, {}])
    assert pts == [(40.73, -73.99)]


def test_a_failed_refresh_keeps_the_last_copy(monkeypatch):
    r = city(crashes=[(40.73, LON)])
    monkeypatch.setattr(R, "_soda", lambda *a, **k: (_ for _ in ()).throw(OSError("503")))
    r.refresh(today=date(2026, 12, 8))
    assert len(r.crashes) == 1
    assert "503" in r.last_error


def test_refresh_loads_all_three_daily_layers(monkeypatch):
    def fake(dataset, **params):
        if dataset == "i6b5-j7bu":
            assert "work_end_date >= '2026-12-08'" in params["where"]
            return [{"onstreetname": "BANK ST", "work_start_date": "2026-12-01", "work_end_date": "2026-12-20",
                     "the_geom": {"type": "LineString", "coordinates": [[-74.0, 40.73], [-74.0, 40.731]]}}]
        if dataset == "h9gi-nx95":
            assert "crash_date >= '2023-12-09'" in params["where"]
        if dataset == "erm2-nwe9":
            assert "created_date >= '2026-11-08'" in params["where"]
        return [{"latitude": "40.73", "longitude": "-73.99"}]
    monkeypatch.setattr(R, "_soda", fake)
    r = city()
    r.refresh(today=date(2026, 12, 8))
    assert (len(r.closures), len(r.crashes), len(r.potholes)) == (1, 1, 1)
    assert r.last_error is None and r.summary()["daily_age_s"] == 0


# ---- the shipped static files ----

def test_shipped_road_files_load():
    r = RoadData()
    s = r.summary()
    assert s["cobblestone"] > 200 and s["bike_lanes"] > 20000 and s["poor_pavement"] > 1000


def test_front_street_in_dumbo_is_cobbled_in_the_shipped_data():
    # Along Front St between Washington and Main St (DUMBO), west to east.
    rep = RoadData().measure([(40.70252, -73.98963), (40.70247, -73.98819)], WHEN)
    assert rep.cobble_dock_start + rep.cobble_dock_end + rep.cobble_meters >= 80


# ---- the build script's parsers ----

def _build_script():
    spec = importlib.util.spec_from_file_location("build_road_data", ROOT / "scripts" / "build_road_data.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_keeps_cobbled_streets_not_sidewalk_pavers():
    b = _build_script()
    way = lambda surface, highway, name="": {"tags": {"surface": surface, "highway": highway, "name": name},
                                             "geometry": [{"lat": 40.7, "lon": -74.0}, {"lat": 40.701, "lon": -74.0}]}
    out = b.parse_cobblestone({"elements": [way("sett", "residential", "Jane Street"),
                                            way("paving_stones", "residential"),
                                            way("cobblestone", "footway"),
                                            way("unhewn_cobblestone", "service")]})
    assert [o[0] for o in out] == ["Jane Street", ""]
    assert out[0][1] == [40.7, -74.0, 40.701, -74.0]


def test_build_keeps_only_blocks_whose_newest_rating_is_poor():
    b = _build_script()
    geom = {"type": "LineString", "coordinates": [[-74.0, 40.7], [-74.0, 40.701]]}
    row = lambda code, when, rating: {"oftcode": code, "direction": "N", "road_type": "Main",
                                      "onstreetna": "BROADWAY", "inspection": when,
                                      "systemrating": rating, "the_geom": geom}
    out = b.parse_pavement([row("1", "2019-05-01", "2.5"), row("1", "2024-05-01", "8.1"),   # repaved
                            row("2", "2019-05-01", "9.0"), row("2", "2025-05-01", "3.2"),   # worn out
                            row("3", "2025-05-01", "0.0")])                                 # not rated
    assert [o[0] for o in out] == ["Broadway"]
    assert len(out) == 1


def test_build_maps_dot_classes_to_lane_kinds():
    b = _build_script()
    geom = {"type": "LineString", "coordinates": [[-74.0, 40.7], [-74.0, 40.701]]}
    rows = [{"facilitycl": c, "status": s, "the_geom": geom}
            for c, s in [("I", "Current"), ("II", "Current"), ("III", "Current"), ("L", "Current"),
                         ("I", "Retired"), ("", "Current")]]
    assert [o[0] for o in b.parse_bike_lanes(rows)] == ["protected", "painted", "shared", "shared"]
