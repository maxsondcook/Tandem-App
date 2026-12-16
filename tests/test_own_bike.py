"""My bike mode (app/planner.py own_bike_route, POST /api/own-bike): one bike leg, door to door.

Reuses the route-options fakes: Google's alternatives run up avenues A, B and C (tests/test_route_options.py)
and the road data is a tiny fake city (tests/test_roads.py)."""

import pytest

from app import roads as R
from app.planner import own_bike_route
from app.route_options import OptionsRouter, RouteOptions
from app.routing import StraightLineRouter
from tests.test_roads import city, north
from tests.test_route_options import A_DOCK, B_DOCK, EAST, FakeGoogle, on_avenue

HOME, WORK = A_DOCK, B_DOCK   # 1 km apart on avenue A


def route(google, roads, avoid=True, prefer="fastest"):
    return own_bike_route(OptionsRouter(google, RouteOptions(avoid, prefer), roads=roads), HOME, WORK)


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
    r = own_bike_route(StraightLineRouter(), HOME, WORK)
    assert r["route"][0]["minutes"] > 0 and r["router"] == "straight-line estimate"


def test_start_and_destination_in_the_same_place_is_an_error():
    assert "error" in own_bike_route(StraightLineRouter(), HOME, HOME)


# ---- the endpoint ----

@pytest.fixture
def client(monkeypatch):
    from app import main
    google = FakeGoogle()
    monkeypatch.setattr(main, "get_router", lambda: google)
    monkeypatch.setattr(main, "feed", None)          # no Citi Bike feed at all
    monkeypatch.setattr(main, "attach_weather", lambda plan, *a, **k: plan.update(weather={"note": "Dry", "advice": "bike"}))
    monkeypatch.setattr(R, "_roads", city(lanes=[("protected", north(-500, 2000, EAST))]))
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
    assert r["mode"] == "own_bike" and len(r["route"]) == 1
    assert r["origin"]["label"] == "Home" and r["destination"]["label"] == "Work"
    assert r["weather"] == {"note": "Dry", "advice": "bike"}


def test_endpoint_takes_the_route_options(client):
    safe = client.post("/api/own-bike", json={**BODY, "route_options": {"prefer": "safer"}}).get_json()
    assert safe["route"][0]["road_notes"][0]["kind"] == "safer"


def test_endpoint_takes_plan_ahead(client):
    r = client.post("/api/own-bike", json={**BODY, "leave_in": 20}).get_json()
    assert r["leave_in_minutes"] == 20


def test_mid_ride_reroute_can_skip_the_forecast(client):
    r = client.post("/api/own-bike", json={**BODY, "weather": False}).get_json()
    assert "weather" not in r


@pytest.mark.parametrize("bad", [
    {**BODY, "route_options": {"prefer": "scenic"}},
    {**BODY, "leave_in": 99},
    {"origin": BODY["origin"]},
    {**BODY, "destination": BODY["origin"]},
])
def test_bad_requests_are_a_400(client, bad):
    res = client.post("/api/own-bike", json=bad)
    assert res.status_code == 400 and res.get_json()["error"]


def test_google_calls_stay_few(client):
    client.post("/api/own-bike", json=BODY)
    assert len(client.google.calls) <= 3
