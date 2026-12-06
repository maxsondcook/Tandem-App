"""Ride gaps closed on 2026-12-05 (docs/ride-test-roadmap.md):

* F2, F3, E3: "No bike" at the pick-up dock -> a new pick-up dock with bikes, from where the rider stands.
* H2, H3: "Dock is full" at the drop-off dock -> a new drop-off dock right away.
* The dock the rider reported is never picked again in that ride.
* C18, G13: a bike leg longer than Citi Bike's included time shows the extra charge (numbers only).
* J3: reload mid-ride is handled in the page (localStorage); the server side is stateless, so a
  resumed ride's first dock check must work with only what the page saved.
"""

from functools import partial

import pytest

from app import main, planner
from app.live import LiveFeed, parse_information
from app.planner import check_reroute, plan_trip, reroute_start, ride_fee
from app.routing import StraightLineRouter

from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed, status

LINE = StraightLineRouter()


def chances(**kw):
    return dict(chance_fn=fixed(**kw), bike_fn=fixed())


# ---- "No bike" at the pick-up dock (F2, F3, E3) -------------------------------------------------

def test_no_bike_sends_rider_to_another_start_dock_with_bikes():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, LINE, ORIGIN, DEST, NOW, **chances())
    assert plan["start_dock"]["station_id"] == "S1"
    # The rider walks to S1 and finds no bike (feed still says 3).
    s1 = (f.stations["S1"].lat, f.stations["S1"].lon)
    r = reroute_start(f, LINE, s1, "S1", DEST, now=NOW, **chances())
    assert r["reroute"] is True
    new = r["plan"]
    assert new["start_dock"]["station_id"] == "S2"
    assert [leg["mode"] for leg in new["route"]] == ["WALK", "BICYCLE", "WALK"]
    assert new["route"][0]["path"][0] == list(s1) or tuple(new["route"][0]["path"][0]) == s1
    assert "No bike at Start Near" in r["reason"] and "Start Far" in r["reason"] and "4 bikes" in r["reason"]


def test_no_bike_never_picks_a_reported_dock_again():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(0, 12), E2=(0, 12))   # only S1 and S2 have bikes
    s2 = (f.stations["S2"].lat, f.stations["S2"].lon)
    # S1 was reported earlier; now S2 is empty too -> nowhere left
    r = reroute_start(f, LINE, s2, "S2", DEST, exclude={"S1"}, now=NOW, **chances())
    assert r["reroute"] is False and "no other dock with a bike" in r["warning"]


def test_no_bike_re_picks_the_drop_off_too():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    s1 = (f.stations["S1"].lat, f.stations["S1"].lon)
    r = reroute_start(f, LINE, s1, "S1", DEST, now=NOW, **chances(E1=0.1))
    assert r["plan"]["end_dock"]["station_id"] == "E2"


def test_dock_that_stopped_renting_is_skipped_after_no_bike():
    # F3: S2 stopped renting -> the only option left is S3, never S1 (reported) or S2 (not renting)
    info = {"data": {"stations": [
        {"station_id": "S1", "name": "Start Near", "lat": 40.7300, "lon": -73.9950, "capacity": 20},
        {"station_id": "S2", "name": "Start Far", "lat": 40.7330, "lon": -73.9950, "capacity": 20},
        {"station_id": "S3", "name": "Start Farther", "lat": 40.7350, "lon": -73.9950, "capacity": 20},
        {"station_id": "E1", "name": "End Closest", "lat": 40.7440, "lon": -73.9950, "capacity": 20},
    ]}}
    f = LiveFeed()
    f.stations = parse_information(info)
    payload = status(S1=(3, 5), S2=(3, 5), S3=(2, 5), E1=(5, 12))
    payload["data"]["stations"][1]["is_renting"] = 0
    f.apply_status(payload, NOW)
    r = reroute_start(f, LINE, ORIGIN, "S1", DEST, now=NOW, **chances())
    assert r["plan"]["start_dock"]["station_id"] == "S3"


# ---- "Dock is full" at the drop-off dock (H2, H3) ----------------------------------------------

def test_dock_full_reroutes_even_when_feed_says_room():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    at_e1 = (f.stations["E1"].lat, f.stations["E1"].lon)
    r = check_reroute(f, LINE, at_e1, "E1", DEST, NOW, chance_fn=fixed(), dock_full=True)
    assert r["reroute"] is True and r["new_end_dock"]["station_id"] == "E2"
    assert r["reason"] == "End Closest is full."


def test_reported_full_dock_is_never_offered_again():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    # Rider reported E1 full, now rides to E2; E1 looks faster and sure, but must not come back.
    r = check_reroute(f, LINE, ORIGIN, "E2", DEST, NOW, chance_fn=fixed(E2=0.1), exclude={"E1"})
    assert r["reroute"] is False and r["station_id"] == "E2"
    # Without the exclude, the same check would send the rider back to E1.
    back = check_reroute(f, LINE, ORIGIN, "E2", DEST, NOW, chance_fn=fixed(E2=0.1))
    assert back["reroute"] is True and back["new_end_dock"]["station_id"] == "E1"


def test_reported_start_dock_is_not_used_as_drop_off():
    f = make_feed(S1=(0, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, LINE, ORIGIN, DEST, NOW, **chances(), exclude={"E1"})
    assert plan.get("end_dock", {}).get("station_id") != "E1"


# ---- Endpoints -------------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    monkeypatch.setattr(main, "feed", f)
    monkeypatch.setattr(main, "get_router", StraightLineRouter)
    monkeypatch.setattr(main, "reroute_start", partial(reroute_start, now=NOW, **chances()))
    monkeypatch.setattr(main, "check_reroute", partial(check_reroute, now=NOW, chance_fn=fixed()))
    main._hits.clear()
    return main.app.test_client()


def pt(lat_lon):
    return {"lat": lat_lon[0], "lon": lat_lon[1]}


def test_reroute_start_endpoint(client):
    res = client.post("/api/reroute-start", json={
        "position": pt(ORIGIN), "station_id": "S1", "destination": pt(DEST), "exclude": []})
    body = res.get_json()
    assert res.status_code == 200 and body["reroute"] is True
    assert body["plan"]["start_dock"]["station_id"] == "S2"
    assert body["plan"]["origin"]["lat"] == ORIGIN[0]


def test_reroute_endpoint_dock_full_with_exclude(client):
    res = client.post("/api/reroute", json={
        "position": pt(DEST), "station_id": "E1", "destination": pt(DEST),
        "dock_full": True, "exclude": ["S1"]})
    body = res.get_json()
    assert body["reroute"] is True and body["new_end_dock"]["station_id"] == "E2"


@pytest.mark.parametrize("exclude", ["E1", [1, 2], ["x" * 65], ["E1"] * 51])
def test_bad_exclude_is_rejected(client, exclude):
    for url in ("/api/reroute", "/api/reroute-start"):
        res = client.post(url, json={"position": pt(ORIGIN), "station_id": "S1",
                                     "destination": pt(DEST), "exclude": exclude})
        assert res.status_code == 400


def test_reroute_start_is_rate_limited(client, monkeypatch):
    monkeypatch.setattr(main, "RATE_LIMIT", 2)
    body = {"position": pt(ORIGIN), "station_id": "S1", "destination": pt(DEST)}
    codes = [client.post("/api/reroute-start", json=body).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_reroute_start_waits_for_the_feed(client, monkeypatch):
    monkeypatch.setattr(main, "feed", LiveFeed())
    res = client.post("/api/reroute-start", json={
        "position": pt(ORIGIN), "station_id": "S1", "destination": pt(DEST)})
    assert res.status_code == 503


# ---- Included ride time (C18, G13) -------------------------------------------------------------

def test_no_fee_within_30_minutes():
    assert ride_fee(12) is None
    assert ride_fee(30.4) is None          # shown as "30 min"


def test_fee_past_30_minutes_is_numbers_only():
    fee = ride_fee(38)
    assert fee == {"bike_minutes": 38, "pass_included": 30, "pass_over_minutes": 8, "pass_extra": 3.28,
                   "member_included": 45, "member_over_minutes": 0, "member_extra": 0.0}


def test_fee_past_45_minutes_for_members():
    fee = ride_fee(50)
    assert fee["pass_over_minutes"] == 20 and fee["pass_extra"] == pytest.approx(8.2)
    assert fee["member_over_minutes"] == 5 and fee["member_extra"] == pytest.approx(1.35)


def test_plan_and_reroute_carry_the_fee():
    f = make_feed(S1=(3, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, LINE, ORIGIN, DEST, NOW, **chances())
    assert "ride_fee" in plan["end_dock"] and plan["end_dock"]["ride_fee"] is None   # short city
    far = (40.60, -73.995)                     # ~16 km south: a long ride
    r = check_reroute(f, LINE, far, "E1", DEST, NOW, chance_fn=fixed(), dock_full=True)
    fee = r["new_end_dock"]["ride_fee"]
    assert fee and fee["pass_over_minutes"] > 0
    assert all(isinstance(v, (int, float)) for v in fee.values())


def test_prices_match_citi_bike_pricing_page():
    # citibikenyc.com/pricing, read 2026-12-05. Update both if Citi Bike changes prices.
    assert (planner.PASS_INCLUDED_MIN, planner.PASS_PER_MIN) == (30, 0.41)
    assert (planner.MEMBER_INCLUDED_MIN, planner.MEMBER_PER_MIN) == (45, 0.27)


# ---- Reload mid-ride (J3) ---------------------------------------------------------------------

def test_resumed_ride_check_needs_only_what_the_page_saved(client):
    # After a reload the page has: its position, its drop-off id, the destination and the reported ids.
    saved = {"position": pt(ORIGIN), "station_id": "E2", "destination": pt(DEST), "exclude": ["E1"]}
    res = client.post("/api/reroute", json=saved)
    assert res.status_code == 200
    assert res.get_json()["station_id"] == "E2"
