"""Route options (app/route_options.py, docs/prd-route-options.md): avoid cobblestone, Fastest or Safer roads.

Google is faked with routes laid out on a tiny grid: avenue A runs north along lon -73.9950 (the test
docks sit on it), avenues B and C run parallel 80 m east and west. The road data is faked the same way
(tests/test_roads.py helpers)."""

import io
import json
from datetime import date

import pytest

from app import roads as R
from app.planner import check_reroute, end_route, plan_trip
from app.route_options import DEFAULT, OptionsRouter, RouteOptions, choose_bike_leg, parse_options
from app.routing import GoogleRouter, StraightLineRouter, decode_polyline
from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed
from tests.test_roads import LAT_M, LON, WHEN, city, north

EAST = LON + 80 / R.M_PER_LON
WEST = LON - 80 / R.M_PER_LON
A_DOCK = (40.7300, LON)                    # start dock (S1 in the test feed)
B_DOCK = (40.7300 + 1000 * LAT_M, LON)     # end dock, 1 km north


def via_avenue(a, b, lon):
    """a -> over to avenue `lon` -> north -> back to b."""
    return [a, (a[0], lon), (b[0], lon), b]


class FakeGoogle(StraightLineRouter):
    """Stands in for Google. `alts` are (avenue lon, minutes) for the alternatives, in Google's order;
    `via` is what a via-point call returns (avenue lon, minutes), or None for "no route"."""
    name = "fake google"

    def __init__(self, alts=((LON, 4.0), (EAST, 5.0), (WEST, 6.0)), via=None, down=False):
        self.alts, self.via, self.down = alts, via, down
        self.calls: list = []

    def bike_routes(self, a, b, via=None):
        self.calls.append(("via", via) if via else ("alts",))
        if self.down:
            return None
        if via is not None:
            return None if self.via is None else [self._route(a, b, *self.via)]
        return [self._route(a, b, lon, m) for lon, m in self.alts]

    def leg(self, a, b, mode):
        self.calls.append(("leg", mode))
        return super().leg(a, b, mode)

    @staticmethod
    def _route(a, b, lon, minutes):
        path = [a, b] if lon == a[1] == b[1] else via_avenue(a, b, lon)
        return {"path": path, "steps": [{"text": f"Ride on {lon}", "maneuver": "", "meters": 1000}],
                "minutes": minutes}


def choose(google, roads, avoid=True, prefer="fastest", a=A_DOCK, b=B_DOCK):
    return choose_bike_leg(google, a, b, RouteOptions(avoid, prefer), roads, WHEN)


def on_avenue(leg, lon) -> bool:
    return any(abs(p[1] - lon) < 1e-9 for p in leg["path"][1:-1]) or (
        len(leg["path"]) == 2 and abs(leg["path"][0][1] - lon) < 1e-9)


# ---- avoid cobblestone ----

def test_c21_fastest_route_over_cobblestone_is_swapped_for_a_clean_one():
    roads = city(cobble=[("Water Street", north(300, 600))])        # on avenue A, mid-ride
    leg = choose(FakeGoogle(), roads)
    assert on_avenue(leg, EAST) and leg["minutes"] == 5.0 and leg["checked"] is True
    assert leg["road_notes"] == []


def test_c27_with_the_setting_off_the_fastest_route_is_used_as_before():
    roads = city(cobble=[("Water Street", north(300, 600))])
    leg = choose(FakeGoogle(), roads, avoid=False)
    assert leg["path"] == [A_DOCK, B_DOCK] and leg["minutes"] == 4.0
    assert leg["road_notes"] == []


def test_c22_cobblestone_next_to_a_dock_is_allowed_with_a_walk_your_bike_note():
    roads = city(cobble=[("Front Street", north(0, 30)), ("Plymouth Street", north(970, 1000))])
    leg = choose(FakeGoogle(), roads)
    assert leg["path"] == [A_DOCK, B_DOCK]                       # the fastest, not a detour
    kinds = [(n["kind"], n["text"]) for n in leg["road_notes"]]
    assert kinds[0] == ("cobblestone_dock", "Walk your bike the first 30 m (cobblestone).")
    assert kinds[-1][0] == "cobblestone_dock" and kinds[-1][1].startswith("Walk your bike the last")
    assert choose(FakeGoogle(), roads, avoid=False)["road_notes"] == []   # setting off: no walking


def test_when_every_alternative_is_cobbled_a_via_point_finds_a_clean_route():
    roads = city(cobble=[("A", north(300, 600)), ("B", north(300, 600, EAST)), ("C", north(300, 600, WEST))])
    far_east = LON + 160 / R.M_PER_LON
    g = FakeGoogle(via=(far_east, 7.0))
    leg = choose(g, roads)
    assert on_avenue(leg, far_east) and leg["minutes"] == 7.0 and leg["road_notes"] == []
    assert [c[0] for c in g.calls] == ["alts", "via"]            # at most 2 Google calls per bike leg
    via = g.calls[1][1]
    assert abs(via[0] - (40.7300 + 300 * LAT_M)) < 15 * LAT_M      # beside where the cobbles start


def test_c23_no_clean_route_uses_the_least_bad_one_and_says_so():
    roads = city(cobble=[("Water Street", north(300, 600)), ("Greene Street", north(300, 400, EAST)),
                         ("Jane Street", north(300, 900, WEST))])
    g = FakeGoogle(via=None)
    leg = choose(g, roads)
    assert on_avenue(leg, EAST)                                  # 100 m of cobbles, the least
    note = leg["road_notes"][-1]
    assert note["kind"] == "cobblestone" and note["meters"] == 100
    assert note["text"] == "Includes 100 m of cobblestone on Greene Street."
    assert len(g.calls) == 2


# ---- closures ----

@pytest.mark.parametrize("prefer", ["fastest", "safer"])
def test_c26_a_closed_block_is_never_chosen_in_either_mode(prefer):
    closed = [("Hudson Street", north(200, 400), {"start": date(2026, 12, 1), "end": date(2026, 12, 31)})]
    leg = choose(FakeGoogle(), city(closures=closed), prefer=prefer)
    assert not on_avenue(leg, LON)
    assert all(n["kind"] in ("safer", "already_safest") for n in leg["road_notes"])   # never a closure note


def test_a_closure_that_ended_yesterday_is_ignored():
    closed = [("Hudson Street", north(200, 400), {"start": date(2026, 11, 1), "end": date(2026, 12, 7)})]
    assert choose(FakeGoogle(), city(closures=closed))["path"] == [A_DOCK, B_DOCK]


def test_an_unavoidable_closure_is_reported():
    closed = [(n, north(200, 400, lon), {"start": date(2026, 12, 1), "end": date(2026, 12, 31)})
              for n, lon in [("Hudson Street", LON), ("Bank Street", EAST), ("Perry Street", WEST)]]
    leg = choose(FakeGoogle(), city(closures=closed))
    assert leg["path"] == [A_DOCK, B_DOCK]                       # all equally bad: the fastest
    assert leg["road_notes"][-1]["kind"] == "closure" and "Hudson Street" in leg["road_notes"][-1]["text"]


# ---- Fastest / Safer roads ----

def test_c24_safer_roads_picks_the_protected_lane_and_says_why():
    roads = city(lanes=[("protected", north(0, 1000, EAST))])
    assert choose(FakeGoogle(), roads)["minutes"] == 4.0               # Fastest ignores lanes
    leg = choose(FakeGoogle(), roads, prefer="safer")
    assert on_avenue(leg, EAST) and leg["minutes"] == 5.0
    assert leg["road_notes"] == [{"kind": "safer", "text": "1 min longer, 1.0 km more protected lane"}]


def test_safer_roads_avoids_crash_sites():
    crashes = [(40.7300 + m * LAT_M, LON) for m in range(100, 900, 50)]      # 16 on avenue A
    leg = choose(FakeGoogle(), city(crashes=crashes), prefer="safer")
    assert not on_avenue(leg, LON)
    assert "fewer cyclist crash sites" in leg["road_notes"][0]["text"]


def test_c25_a_safer_route_too_much_longer_falls_back_to_fastest():
    crashes = [(40.7300 + m * LAT_M, LON) for m in range(100, 900, 50)]      # avenue A is much less safe
    roads = city(lanes=[("protected", north(0, 1000, EAST))], crashes=crashes)
    g = FakeGoogle(alts=((LON, 4.0), (EAST, 6.0)))           # +2 min on a 4 min ride: over the 40% limit
    leg = choose(g, roads, prefer="safer")
    assert leg["path"] == [A_DOCK, B_DOCK]
    assert leg["road_notes"] == [{"kind": "no_safer_route",
                                  "text": "No safer route close enough; showing the fastest."}]


def test_safer_roads_keeps_the_fastest_when_it_is_also_the_safest():
    roads = city(lanes=[("protected", north(0, 1000))])
    leg = choose(FakeGoogle(), roads, prefer="safer")
    assert leg["path"] == [A_DOCK, B_DOCK]
    assert leg["road_notes"] == [{"kind": "already_safest",
                                  "text": "Already the safest route: 1.0 km of protected bike lane, "
                                          "no cyclist crash sites"}]


def test_already_safest_without_a_lane_still_says_so():
    crashes = [(40.7300 + 500 * LAT_M, LON)]                 # one on avenue A, only one route
    leg = choose(FakeGoogle(alts=((LON, 4.0),)), city(crashes=crashes), prefer="safer")
    assert leg["road_notes"] == [{"kind": "already_safest", "text": "Already the safest route we found"}]


# ---- when the route can't be checked ----

def test_b13_straight_lines_are_marked_not_checked():
    leg = choose_bike_leg(StraightLineRouter(), A_DOCK, B_DOCK, DEFAULT, city(), WHEN)
    assert leg["checked"] is False and leg["path"] == [A_DOCK, B_DOCK] and "minutes" not in leg
    assert leg["road_notes"][0]["kind"] == "not_checked"


def test_google_failing_is_not_asked_twice_for_the_same_leg():
    g = FakeGoogle(down=True)
    leg = choose(g, city())
    assert leg["checked"] is False and g.calls == [("alts",)]


def test_without_road_files_routes_are_not_checked():
    leg = choose(FakeGoogle(), R.RoadData(files=R.Path("/nowhere")))
    assert leg["checked"] is False and leg["road_notes"][0]["kind"] == "not_checked"


def test_walking_legs_pass_straight_through():
    g = FakeGoogle()
    OptionsRouter(g, roads=city()).leg(A_DOCK, B_DOCK, "WALK")
    assert g.calls == [("leg", "WALK")]


# ---- parsing the settings ----

def test_c28_route_options_are_checked():
    assert parse_options(None) == RouteOptions(True, "fastest")
    assert parse_options({}) == DEFAULT
    assert parse_options({"avoid_cobblestone": False, "prefer": "safer"}) == RouteOptions(False, "safer")
    for bad in [[], "safer", {"prefer": "scenic"}, {"avoid_cobblestone": "yes"}, {"prefer": None}]:
        with pytest.raises(ValueError):
            parse_options(bad)


# ---- through the planner ----

def test_plan_uses_the_chosen_routes_ride_time_everywhere():
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    roads = city(cobble=[("Water Street", north(300, 900))])
    plain = plan_trip(f, FakeGoogle(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())
    p = plan_trip(f, OptionsRouter(FakeGoogle(alts=((LON, 4.0), (EAST, 9.0))), roads=roads, when=WHEN),
                  ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())
    bike = p["route"][1]
    assert bike["minutes"] == 9.0 and on_avenue(bike, EAST)
    assert p["end_dock"]["bike_minutes"] == 9.0
    old = plain["end_dock"]["bike_minutes"]
    assert p["total_minutes"] == pytest.approx(plain["total_minutes"] + 9.0 - old, abs=0.11)
    assert p["expected_minutes"] == pytest.approx(plain["expected_minutes"] + 9.0 - old, abs=0.11)


def test_g14_a_mid_ride_reroute_keeps_the_options():
    f = make_feed(S1=(3, 5), E1=(0, 12), E2=(5, 12))
    roads = city(lanes=[("protected", north(-500, 2000, EAST))])
    r = check_reroute(f, OptionsRouter(FakeGoogle(), RouteOptions(True, "safer"), roads=roads, when=WHEN),
                      ORIGIN, "E1", DEST, NOW, pretend_full=True, chance_fn=fixed())
    assert r["reroute"] is True
    assert on_avenue(r["route"][0], EAST) and r["route"][0]["road_notes"][0]["kind"] == "safer"
    assert r["new_end_dock"]["bike_minutes"] == r["route"][0]["minutes"]


def test_a_dock_picked_by_hand_gets_the_options_too():
    f = make_feed(S1=(3, 5), E1=(5, 12), E2=(5, 12))
    roads = city(cobble=[("Water Street", north(300, 900))])
    r = end_route(f, OptionsRouter(FakeGoogle(), roads=roads, when=WHEN), ORIGIN, "E1", DEST)
    assert not on_avenue(r["route"][0], LON) and r["route"][0]["checked"] is True


# ---- the endpoints ----

@pytest.fixture
def client(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "feed", make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12)))
    monkeypatch.setattr(main, "get_router", lambda: FakeGoogle())
    monkeypatch.setattr(R, "_roads", city(lanes=[("protected", north(-500, 2000, EAST))]))
    main._hits.clear()
    return main.app.test_client()


BODY = {"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]}, "destination": {"lat": DEST[0], "lon": DEST[1]}}


def test_plan_endpoint_takes_the_options(client):
    fast = client.post("/api/plan", json=BODY).get_json()
    safe = client.post("/api/plan", json={**BODY, "route_options": {"prefer": "safer"}}).get_json()
    assert fast["route"][1]["road_notes"] == [] and fast["route"][1]["checked"] is True
    assert safe["route"][1]["road_notes"][0]["kind"] == "safer"


@pytest.mark.parametrize("path", ["/api/plan", "/api/reroute", "/api/reroute-start", "/api/end-route"])
def test_c28_bad_options_are_a_400_on_every_endpoint(client, path):
    res = client.post(path, json={**BODY, "route_options": {"prefer": "scenic"}})
    assert res.status_code == 400 and "route_options" in res.get_json()["error"]


# ---- Google's side ----

def _google_reply(*minutes):
    poly = "_p~iF~ps|U_ulLnnqC"   # Google's documented example polyline
    return io.BytesIO(json.dumps({"routes": [
        {"duration": f"{round(m * 60)}s", "polyline": {"encodedPolyline": poly},
         "legs": [{"steps": [{"distanceMeters": 100, "navigationInstruction": {
             "maneuver": "TURN_LEFT", "instructions": "Turn left\nonto Bank St"}}]}]} for m in minutes]}).encode())


def test_google_bike_routes_asks_for_alternatives_and_reads_each_ride_time(monkeypatch):
    sent = []

    def fake_urlopen(req, timeout=None):
        sent.append((json.loads(req.data), req.headers["X-goog-fieldmask"]))
        return _google_reply(4.5, 6.0)
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    routes = GoogleRouter("k").bike_routes(A_DOCK, B_DOCK)
    assert [r["minutes"] for r in routes] == [4.5, 6.0]
    assert routes[0]["path"] == decode_polyline("_p~iF~ps|U_ulLnnqC")
    assert routes[0]["steps"] == [{"text": "Turn left", "maneuver": "TURN_LEFT", "meters": 100}]
    body, mask = sent[0]
    assert body["computeAlternativeRoutes"] is True and body["travelMode"] == "BICYCLE"
    assert "routes.duration" in mask

    GoogleRouter("k").bike_routes(A_DOCK, B_DOCK, via=(40.7310, -73.9940))
    body = sent[1][0]
    assert "computeAlternativeRoutes" not in body
    assert body["intermediates"] == [{"location": {"latLng": {"latitude": 40.7310, "longitude": -73.9940}}}]


def test_google_bike_routes_over_budget_or_down_is_none(monkeypatch):
    from app import budget
    monkeypatch.setattr(budget, "spend", lambda sku, units=1: False)
    assert GoogleRouter("k").bike_routes(A_DOCK, B_DOCK) is None
    monkeypatch.setattr(budget, "spend", lambda sku, units=1: True)
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    assert GoogleRouter("k").bike_routes(A_DOCK, B_DOCK) is None


def test_google_plain_leg_is_unchanged(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=None: _google_reply(4.5))
    leg = GoogleRouter("k").leg(A_DOCK, B_DOCK, "WALK")
    assert set(leg) == {"path", "steps"}


@pytest.mark.parametrize("google, shown", [
    ("Turn right onto FDR Dr", "Turn right to ride beside FDR Dr (not on the highway)"),
    ("Continue onto Henry Hudson Pkwy", "Continue to ride beside Henry Hudson Pkwy (not on the highway)"),
    ("Turn left onto E 38th St", "Turn left onto E 38th St"),
    ("Turn right toward FDR Dr", "Turn right toward FDR Dr"),
    ("Turn left onto FDR Drive Service Rd", "Turn left onto FDR Drive Service Rd"),
])
def test_bike_steps_never_put_the_rider_on_a_no_bike_highway(google, shown):
    from app.routing import bike_step_text
    assert bike_step_text(google) == shown


def test_walk_steps_keep_googles_words(monkeypatch):
    def reply(req, timeout=None):
        return io.BytesIO(json.dumps({"routes": [{"duration": "60s", "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"},
            "legs": [{"steps": [{"distanceMeters": 80, "navigationInstruction": {
                "maneuver": "TURN_RIGHT", "instructions": "Turn right onto FDR Dr"}}]}]}]}).encode())
    monkeypatch.setattr("urllib.request.urlopen", reply)
    assert GoogleRouter("k").leg(A_DOCK, B_DOCK, "WALK")["steps"][0]["text"] == "Turn right onto FDR Dr"
    assert GoogleRouter("k").bike_routes(A_DOCK, B_DOCK)[0]["steps"][0]["text"].endswith("(not on the highway)")
