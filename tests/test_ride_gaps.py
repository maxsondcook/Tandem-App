"""Ride gaps closed on 2026-12-05 (docs/ride-test-roadmap.md):

* F2, F3, E3: "No bike" at the pick-up dock -> a new pick-up dock with bikes, from where the rider stands.
* H2, H3: "Dock is full" at the drop-off dock -> a new drop-off dock right away.
* The dock the rider reported is never picked again in that ride.
* C18, G13: a bike leg longer than Citi Bike's included time shows the extra charge (numbers only).
* J3: reload mid-ride is handled in the page (localStorage); the server side is stateless, so a
  resumed ride's first dock check must work with only what the page saved.
"""

from dataclasses import replace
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


# ---- Pick-up re-check while walking (E3, PRD pick-up reroute) -----------------------------------

from app.planner import recheck_start  # noqa: E402

SOUTH = (40.7280, -73.9950)      # ~220 m south of S1, walking north to it
MIDWAY = (40.7315, -73.9950)     # ~165 m past S1, ~165 m short of S2


def walk_check(f, pos, dock="S1", bikes=None, **kw):
    return recheck_start(f, LINE, pos, dock, DEST, now=NOW, chance_fn=fixed(), bike_fn=fixed(**(bikes or {})), **kw)


def test_walking_check_keeps_a_dock_on_the_way_even_under_50():
    # S1 at 30% but on the way to S2: trying S1 first is still faster on average -> keep (same as drop-off).
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    assert walk_check(f, SOUTH, bikes={"S1": 0.3})["reroute"] is False


def test_walking_check_keeps_a_good_dock():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    r = walk_check(f, SOUTH)
    assert r["reroute"] is False and r["station_id"] == "S1"


def test_walking_check_switches_when_chance_drops_under_50():
    # ~110 m past S1: S2 is only ~0.1 min faster, so at 100% the rider keeps S1 (under the 0.5 min margin).
    near = (40.7310, -73.9950)
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    assert walk_check(f, near)["reroute"] is False
    r = walk_check(f, near, bikes={"S1": 0.3})
    assert r["reroute"] is True and r["plan"]["start_dock"]["station_id"] == "S2"
    assert r["reason"].startswith("Start Near: 30% chance of a bike. Go to Start Far instead: 100%, ")
    assert "likely" not in r["reason"].lower() and "risky" not in r["reason"].lower()


def test_walking_check_switches_at_once_on_zero_bikes():
    f = make_feed(S1=(0, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    r = walk_check(f, SOUTH)
    assert r["reroute"] is True and r["plan"]["start_dock"]["station_id"] == "S2"
    assert r["reason"].startswith("Start Near: 0 bikes now.")


def test_walking_check_switches_when_dock_stops_renting():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    f.status["S1"] = replace(f.status["S1"], is_renting=False)
    r = walk_check(f, SOUTH)
    assert r["reroute"] is True and "stopped renting" in r["reason"]


def test_walking_check_never_switches_within_100_m():
    f = make_feed(S1=(0, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    r = walk_check(f, ORIGIN)            # ~55 m from S1
    assert r["reroute"] is False and r["station_id"] == "S1"


def test_walking_check_measures_from_where_the_rider_is_now():
    # Past S1 now: S2 is ahead and faster, and just as sure -> switch.
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    r = walk_check(f, MIDWAY)
    assert r["reroute"] is True and r["plan"]["start_dock"]["station_id"] == "S2"
    assert r["plan"]["route"][0]["path"][0] in (list(MIDWAY), MIDWAY)
    assert r["reason"].startswith("Start Far is 100% and about ") and "min faster. Go there instead:" in r["reason"]


def test_walking_check_keeps_dock_when_faster_one_is_less_sure():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    r = walk_check(f, MIDWAY, bikes={"S1": 0.9, "S2": 0.85})
    assert r["reroute"] is False and r["chance_bike"] == 90


def test_walking_check_never_offers_a_reported_dock():
    f = make_feed(S1=(0, 5), S2=(4, 5), E1=(0, 12), E2=(0, 12))
    r = walk_check(f, SOUTH, exclude={"S2"})
    assert r["reroute"] is False and "No other dock with a bike" in r["warning"]


def test_walking_check_re_picks_the_drop_off():
    f = make_feed(S1=(0, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    r = recheck_start(f, LINE, SOUTH, "S1", DEST, now=NOW, chance_fn=fixed(E1=0.1), bike_fn=fixed())
    assert r["plan"]["end_dock"]["station_id"] == "E2"


def test_walking_check_endpoint(client, monkeypatch):
    monkeypatch.setattr(main, "recheck_start", partial(recheck_start, now=NOW, **chances()))
    main.feed.status["S1"] = replace(main.feed.status["S1"], bikes=0)
    res = client.post("/api/reroute-start", json={
        "position": pt(SOUTH), "station_id": "S1", "destination": pt(DEST), "walking": True})
    body = res.get_json()
    assert res.status_code == 200 and body["reroute"] is True
    assert body["plan"]["start_dock"]["station_id"] == "S2" and body["plan"]["origin"]["lat"] == SOUTH[0]


class CountingRouter(StraightLineRouter):
    """Stands in for Google: counts every matrix call and leg it is asked for."""
    name = "counting"

    def __init__(self):
        self.calls = 0

    def minutes(self, *a, **k):
        self.calls += 1
        return super().minutes(*a, **k)

    def leg(self, *a, **k):
        self.calls += 1
        return super().leg(*a, **k)


def test_walking_check_never_asks_google_when_it_keeps_the_dock():
    # Every 30 s on the walk: the comparison uses the free estimate, so keeping the dock costs nothing
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    g = CountingRouter()
    r = recheck_start(f, g, SOUTH, "S1", DEST, now=NOW, chance_fn=fixed(), bike_fn=fixed())
    assert r["reroute"] is False and g.calls == 0


def test_walking_check_asks_google_once_for_the_new_plan():
    f = make_feed(S1=(0, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    g = CountingRouter()
    r = recheck_start(f, g, SOUTH, "S1", DEST, now=NOW, chance_fn=fixed(), bike_fn=fixed())
    assert r["reroute"] is True and r["plan"]["start_dock"]["station_id"] == "S2"
    assert r["plan"]["router"] == "counting"            # the rider's new legs come from the real router
    one_plan = CountingRouter()
    plan_trip(f, one_plan, SOUTH, DEST, NOW, chance_fn=fixed(), bike_fn=fixed(), exclude={"S1"})
    assert g.calls == one_plan.calls                   # exactly one plan's worth, not two per check


# ---- Walking check: Google confirms a time-only switch, and the rider's drop-off is kept (#3) ----
# (user, 2026-12-05: the plan used Google and the check the straight-line estimate, so a "same %, 0.5 min
# faster" dock could flip the rider seconds after the plan; and a drop-off picked by hand was lost.)


class SlowToS2(StraightLineRouter):
    """Stands in for Google when it disagrees with the free estimate: every leg touching S2 is 3 min longer."""
    name = "google-ish"

    def __init__(self, s2):
        self.s2, self.calls = s2, 0

    def minutes(self, origins, destinations, mode):
        self.calls += 1
        out = super().minutes(origins, destinations, mode)
        return [[m + (3.0 if self.s2 in (o, d) else 0.0) for d, m in zip(destinations, row)]
                for o, row in zip(origins, out)]

    def leg(self, *a, **k):
        self.calls += 1
        return super().leg(*a, **k)


def s2_point(f):
    return (f.stations["S2"].lat, f.stations["S2"].lon)


def test_plan_keeps_a_given_drop_off_dock():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    free = plan_trip(f, LINE, ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.1), bike_fn=fixed())
    assert free["end_dock"]["station_id"] == "E2"
    kept = plan_trip(f, LINE, ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.1), bike_fn=fixed(), end_id="E1")
    assert kept["end_dock"]["station_id"] == "E1"


def test_walking_check_keeps_the_riders_drop_off_when_it_switches():
    f = make_feed(S1=(0, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    r = recheck_start(f, LINE, SOUTH, "S1", DEST, now=NOW, chance_fn=fixed(E1=0.1), bike_fn=fixed(),
                      end_id="E1")
    assert r["reroute"] is True and r["plan"]["start_dock"]["station_id"] == "S2"
    assert r["plan"]["end_dock"]["station_id"] == "E1"


def test_walking_check_does_not_switch_when_google_disagrees():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    assert walk_check(f, MIDWAY)["reroute"] is True           # the free estimate alone would switch
    g = SlowToS2(s2_point(f))
    r = recheck_start(f, g, MIDWAY, "S1", DEST, now=NOW, chance_fn=fixed(), bike_fn=fixed())
    assert r["reroute"] is False and r["station_id"] == "S1"


def test_walking_check_waits_before_asking_google_again():
    f = make_feed(S1=(3, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    g = SlowToS2(s2_point(f))
    recheck_start(f, g, MIDWAY, "S1", DEST, now=NOW, chance_fn=fixed(), bike_fn=fixed())
    asked = g.calls
    assert asked > 0
    r = recheck_start(f, g, MIDWAY, "S1", DEST, now=NOW + 30, chance_fn=fixed(), bike_fn=fixed())
    assert r["reroute"] is False and g.calls == asked          # 30 s later: no new Google calls
    recheck_start(f, g, MIDWAY, "S1", DEST, now=NOW + planner.DECLINE_COOLDOWN_S + 1,
                  chance_fn=fixed(), bike_fn=fixed())
    assert g.calls > asked                                     # after the cool-down: asks again


def test_walking_check_still_switches_at_once_on_zero_bikes_without_asking_twice():
    f = make_feed(S1=(0, 5), S2=(4, 5), E1=(5, 12), E2=(5, 12))
    g = SlowToS2(s2_point(f))
    r = recheck_start(f, g, SOUTH, "S1", DEST, now=NOW, chance_fn=fixed(), bike_fn=fixed())
    assert r["reroute"] is True and r["plan"]["start_dock"]["station_id"] == "S2"


def test_walking_check_endpoint_passes_the_drop_off(client, monkeypatch):
    seen = {}

    def fake(feed, router, pos, sid, dest, exclude=frozenset(), **kw):
        seen.update(kw)
        return {"reroute": False, "station_id": sid}
    monkeypatch.setattr(main, "recheck_start", fake)
    res = client.post("/api/reroute-start", json={
        "position": pt(SOUTH), "station_id": "S1", "destination": pt(DEST), "walking": True, "end_id": "E1"})
    assert res.status_code == 200 and seen.get("end_id") == "E1"


# ---- "Dock is full": the next dock is the one that adds the least time, whatever its % ---------
# (user, 2026-12-05: no 50% line; was "go to the nearest dock at 50% or more" before that)

from tests.test_live import ALL, wide_feed  # noqa: E402


def test_dock_full_picks_the_fastest_nearby_dock_even_when_it_is_low():
    f = wide_feed(**ALL)
    at_e1 = (f.stations["E1"].lat, f.stations["E1"].lon)
    r = check_reroute(f, LINE, at_e1, "E1", DEST, NOW, chance_fn=fixed(E2=0.3, E3=0.3), dock_full=True)
    assert r["reroute"] is True and r["new_end_dock"]["station_id"] == "E2"
    assert r["reason"] == "End Closest is full."


def test_dock_full_picks_the_fastest_nearby_dock_when_one_is_50_or_more():
    f = wide_feed(**ALL)
    at_e1 = (f.stations["E1"].lat, f.stations["E1"].lon)
    r = check_reroute(f, LINE, at_e1, "E1", DEST, NOW, chance_fn=fixed(E2=0.5, E3=0.3), dock_full=True)
    assert r["new_end_dock"]["station_id"] == "E2" and r["reason"] == "End Closest is full."


def test_dock_full_never_goes_far_out_for_a_surer_dock():
    f = wide_feed(**ALL)
    at_e1 = (f.stations["E1"].lat, f.stations["E1"].lon)
    r = check_reroute(f, LINE, at_e1, "E1", DEST, NOW, dock_full=True,
                      chance_fn=fixed(E2=0.05, E3=0.05, E4=1.0))
    assert r["new_end_dock"]["station_id"] != "E4"


def test_fee_minutes_match_the_bike_step_on_the_page():
    # The page shows Math.round(bike_minutes) with bike_minutes rounded to 0.1; 50.46 -> 50.5 -> "51 min".
    assert ride_fee(50.46)["bike_minutes"] == 51
    assert ride_fee(50.5)["bike_minutes"] == 51      # Python's round() would give 50
    assert ride_fee(50.44)["bike_minutes"] == 50
