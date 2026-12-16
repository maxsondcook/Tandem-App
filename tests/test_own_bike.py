"""My bike mode (app/planner.py own_bike_route, POST /api/own-bike): ride to bike parking near the
destination (app/parking.py), then walk; with no parking nearby, one bike leg to the door.

Reuses the route-options fakes: Google's alternatives run up avenues A, B and C (tests/test_route_options.py)
and the road data is a tiny fake city (tests/test_roads.py)."""

import pytest

from app import parking as P
from app import roads as R
from app.planner import own_bike_route
from app.route_options import OptionsRouter, RouteOptions
from app.routing import StraightLineRouter
from tests.test_roads import city, north
from tests.test_route_options import A_DOCK, B_DOCK, EAST, FakeGoogle, on_avenue

HOME, WORK = A_DOCK, B_DOCK   # 1 km apart on avenue A
NONE = P.Parking([])          # no bike parking anywhere: the ride goes to the door
M = 1 / 111_320               # one metre north, in degrees


def spots(*rows):
    """Fake parking: rows of (metres north of WORK, kind, count, label)."""
    return P.Parking([P.Spot(i, WORK[0] + north_m * M, WORK[1], kind, count, label)
                      for i, (north_m, kind, count, label) in enumerate(rows)])


def route(google, roads, avoid=True, prefer="fastest", parking=NONE, park_id=None):
    return own_bike_route(OptionsRouter(google, RouteOptions(avoid, prefer), roads=roads), HOME, WORK,
                          park_id=park_id, spots=parking)


def test_one_bike_leg_door_to_door_with_the_chosen_routes_time():
    r = route(FakeGoogle(), city())
    assert r["mode"] == "own_bike" and len(r["route"]) == 1
    leg = r["route"][0]
    assert leg["mode"] == "BICYCLE" and leg["path"][0] == HOME and leg["path"][-1] == WORK
    assert leg["minutes"] == 4.0 and r["total_minutes"] == r["expected_minutes"] == 4.0
    assert leg["checked"] is True and leg["road_notes"] == []
    assert "start_dock" not in r and "end_dock" not in r and "just_walk" not in r


def test_cobblestone_is_avoided_the_same_way_as_on_a_citi_bike():
    r = route(FakeGoogle(), city(cobble=[("Water Street", north(300, 600))]))
    assert on_avenue(r["route"][0], EAST) and r["total_minutes"] == 5.0


def test_safer_roads_picks_the_protected_lane_and_says_why():
    r = route(FakeGoogle(), city(lanes=[("protected", north(-500, 2000, EAST))]), prefer="safer")
    leg = r["route"][0]
    assert on_avenue(leg, EAST) and leg["road_notes"][0]["kind"] == "safer"


def test_without_google_the_route_is_an_estimate_marked_not_checked():
    r = route(FakeGoogle(down=True), city())
    leg = r["route"][0]
    assert leg["checked"] is False and leg["road_notes"][0]["kind"] == "not_checked"
    assert leg["minutes"] > 0 and r["total_minutes"] == leg["minutes"]


def test_plain_router_with_no_options_still_gives_a_timed_leg():
    r = own_bike_route(StraightLineRouter(), HOME, WORK, spots=NONE)
    assert r["route"][0]["minutes"] > 0 and r["router"] == "straight-line estimate"


def test_start_and_destination_in_the_same_place_is_an_error():
    assert "error" in own_bike_route(StraightLineRouter(), HOME, HOME, spots=NONE)


# ---- bike parking ----

PARKING = spots((120, "rack", 2, "20 Work Ave"), (60, "corral", 1, "5 Work Ave"), (300, "shelter", 1, "Far Pl"),
                (500, "rack", 1, "Too Far St"))


def test_rides_to_the_nearest_parking_then_walks():
    r = route(FakeGoogle(), city(), parking=PARKING)
    bike, walk = r["route"]
    assert bike["mode"] == "BICYCLE" and walk["mode"] == "WALK"
    corral = (WORK[0] + 60 * M, WORK[1])
    assert bike["path"][-1] == corral and walk["path"][0] == corral and walk["path"][-1] == WORK
    assert r["total_minutes"] == round(bike["minutes"] + walk["minutes"], 1)
    p = r["parking"]
    assert p["chosen"]["name"] == "Bike corral at 5 Work Ave" and p["chosen"]["meters_to_destination"] == 60
    assert [o["label"] for o in p["options"]] == ["5 Work Ave", "20 Work Ave", "Far Pl"]   # 500 m is too far
    assert p["options"][1]["name"] == "2 bike racks at 20 Work Ave"
    assert p["options"][2]["name"] == "Covered bike parking at Far Pl"


def test_the_rider_can_pick_another_spot():
    r = route(FakeGoogle(), city(), parking=PARKING, park_id=2)
    assert r["parking"]["chosen"]["label"] == "Far Pl"
    assert r["route"][0]["path"][-1] == (WORK[0] + 300 * M, WORK[1])


def test_an_unknown_spot_falls_back_to_the_nearest():
    r = route(FakeGoogle(), city(), parking=PARKING, park_id=3)       # 500 m: not offered
    assert r["parking"]["chosen"]["label"] == "5 Work Ave"


def test_no_parking_nearby_rides_to_the_door_and_says_so():
    r = route(FakeGoogle(), city(), parking=spots((500, "rack", 1, "Too Far St")))
    assert len(r["route"]) == 1 and r["route"][0]["path"][-1] == WORK
    assert r["parking"] == {"chosen": None, "options": [], "searched_meters": 400}


def test_parking_at_the_door_needs_no_walk():
    r = route(FakeGoogle(), city(), parking=spots((10, "rack", 1, "1 Work Ave")))
    assert len(r["route"]) == 1 and r["parking"]["chosen"]["label"] == "1 Work Ave"


def test_parking_next_to_the_start_is_skipped():
    near_home = P.Parking([P.Spot(0, HOME[0] + 20 * M, HOME[1], "rack", 1, "Home St")])
    r = own_bike_route(StraightLineRouter(), HOME, (HOME[0] + 200 * M, HOME[1]), spots=near_home)
    assert r["parking"]["chosen"] is None and len(r["route"]) == 1


def test_parking_file_loads_and_finds_racks_near_union_square():
    found = P.parking().near((40.7359, -73.9911))
    assert len(P.parking()) > 10_000 and found and found[0][1] < 100


def test_build_groups_racks_at_one_site_and_keeps_corrals_and_shelters_apart():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "build_road_data", Path(__file__).resolve().parents[1] / "scripts" / "build_road_data.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    racks = [{"latitude": "40.7300", "longitude": "-73.9950", "program": "Bike Racks", "ifoaddress": "640 MELROSE AV"},
             {"latitude": "40.73005", "longitude": "-73.9950", "program": "Bike Racks", "ifoaddress": "640 MELROSE AV"},
             {"latitude": "40.73005", "longitude": "-73.9950", "program": "Bike Corral", "ifoaddress": "8 Avenue"},
             {"latitude": "40.7400", "longitude": "-73.9950", "program": "Bike Racks", "ifoaddress": "1 Far St"},
             {"latitude": "bad"}]
    shelters = [{"the_geom": {"coordinates": [-73.99, 40.75]}, "location": "Dekalb Ave & Flatbush Ave"}]
    out = b.parse_parking(racks, shelters)
    kinds = sorted((k, n, label) for _, _, k, n, label in out)
    assert kinds == [("corral", 1, "8 Avenue"), ("rack", 1, "1 Far St"), ("rack", 2, "640 Melrose Av"),
                     ("shelter", 1, "Dekalb Ave & Flatbush Ave")]


# ---- the endpoint ----

@pytest.fixture
def client(monkeypatch):
    from app import main
    google = FakeGoogle()
    monkeypatch.setattr(main, "get_router", lambda: google)
    monkeypatch.setattr(main, "feed", None)          # no Citi Bike feed at all
    monkeypatch.setattr(main, "attach_weather", lambda plan, *a, **k: plan.update(weather={"note": "Dry", "advice": "bike"}))
    monkeypatch.setattr(R, "_roads", city(lanes=[("protected", north(-500, 2000, EAST))]))
    monkeypatch.setattr(P, "_parking", PARKING)
    main._hits.clear()
    c = main.app.test_client()
    c.google = google
    return c


BODY = {"origin": {"lat": HOME[0], "lon": HOME[1], "label": "Home"},
        "destination": {"lat": WORK[0], "lon": WORK[1], "label": "Work"}}


def test_endpoint_works_without_the_citi_bike_feed(client):
    res = client.post("/api/own-bike", json=BODY)
    assert res.status_code == 200
    r = res.get_json()
    assert r["mode"] == "own_bike" and [leg["mode"] for leg in r["route"]] == ["BICYCLE", "WALK"]
    assert r["parking"]["chosen"]["label"] == "5 Work Ave"
    assert r["origin"]["label"] == "Home" and r["destination"]["label"] == "Work"
    assert r["weather"] == {"note": "Dry", "advice": "bike"}


def test_endpoint_takes_the_route_options(client):
    safe = client.post("/api/own-bike", json={**BODY, "route_options": {"prefer": "safer"}}).get_json()
    assert safe["route"][0]["road_notes"][0]["kind"] == "safer"


def test_endpoint_takes_plan_ahead(client):
    r = client.post("/api/own-bike", json={**BODY, "leave_in": 20}).get_json()
    assert r["leave_in_minutes"] == 20


def test_endpoint_takes_the_riders_parking_pick(client):
    r = client.post("/api/own-bike", json={**BODY, "park_id": 0}).get_json()
    assert r["parking"]["chosen"]["label"] == "20 Work Ave"


def test_mid_ride_reroute_can_skip_the_forecast(client):
    r = client.post("/api/own-bike", json={**BODY, "weather": False}).get_json()
    assert "weather" not in r


@pytest.mark.parametrize("bad", [
    {**BODY, "route_options": {"prefer": "scenic"}},
    {**BODY, "leave_in": 99},
    {"origin": BODY["origin"]},
    {**BODY, "destination": BODY["origin"]},
    {**BODY, "park_id": "near"},
    {**BODY, "park_id": -1},
    {**BODY, "park_id": True},
])
def test_bad_requests_are_a_400(client, bad):
    res = client.post("/api/own-bike", json=bad)
    assert res.status_code == 400 and res.get_json()["error"]


def test_google_calls_stay_few(client):
    client.post("/api/own-bike", json=BODY)
    assert len(client.google.calls) <= 4   # bike alternatives (+ a via-point) and the short walk
