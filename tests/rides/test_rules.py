"""Phase 2: rules that must hold for EVERY trip, checked on thousands of random cities.

The sample rides check trips we thought of. These check trips nobody thought of: `hypothesis` makes up
random docks (bikes, open docks, closed, not renting), random % from the model, random places to go
from and to, and random junk sent to the routes. When a rule breaks, it shrinks the city down to the
smallest one that still breaks it and prints it.

    python3 -m pytest tests/rides/test_rules.py -v
"""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app import main, model_v5, planner
from app.live import LiveFeed, Station
from app.routing import StraightLineRouter, meters_between

NOW = 1_796_000_000.0                     # a fixed clock (Nov 2026)
ROUTER = StraightLineRouter()
# The user's decisions (2026-12-04/05), written here rather than read from the planner, so a change to the
# planner's numbers fails these tests instead of silently moving them too.
TIE_MINUTES = 0.5            # expected times this close count as tied
JUST_WALK_MARGIN_MIN = 2.0   # "just walk" shown when walking is at most 2 min slower
REROUTE_MARGIN_MIN = 0.5     # a dock at 50%+ is only swapped for one at least 0.5 min faster
MANY = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
SOME = settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])


# ---- random cities ----------------------------------------------------------------

lat = st.floats(40.700, 40.760)
lon = st.floats(-74.010, -73.960)
point = st.tuples(lat, lon)
pct = st.sampled_from([0.0, 0.03, 0.2, 0.45, 0.5, 0.55, 0.8, 0.97, 1.0]) | st.floats(0, 1)


@st.composite
def docks(draw, min_size=1, max_size=12):
    n = draw(st.integers(min_size, max_size))
    out = {}
    for k in range(n):
        cap = draw(st.integers(0, 40))
        out[f"D{k}"] = dict(
            at=draw(point), capacity=cap,
            bikes=draw(st.integers(0, cap + 2)),          # + 2: the feed is sometimes a bit off
            docks=draw(st.integers(0, cap + 2)),
            renting=draw(st.booleans() | st.just(True)),   # mostly open
            returning=draw(st.booleans() | st.just(True)),
            room=draw(pct), bike=draw(pct))
    return out


def make_feed(city: dict) -> LiveFeed:
    f = LiveFeed()
    f.stations = {sid: Station(sid, f"Dock {sid}", d["at"][0], d["at"][1], d["capacity"])
                  for sid, d in city.items()}
    f.apply_status({"last_updated": NOW, "data": {"stations": [
        {"station_id": sid, "num_bikes_available": d["bikes"], "num_ebikes_available": 0,
         "num_docks_available": d["docks"], "is_installed": 1, "is_renting": int(d["renting"]),
         "is_returning": int(d["returning"]), "last_reported": NOW} for sid, d in city.items()]}}, NOW)
    return f


def chance_fns(city: dict):
    def room(feed, stations, minutes, now):
        return [model_v5.Estimate(city[s.station_id]["room"], 5.0, 3.0, 8.0) for s in stations]

    def bike(feed, stations, minutes, now):
        return [model_v5.Estimate(city[s.station_id]["bike"], 5.0, 3.0, 8.0) for s in stations]
    return room, bike


def can_rent(d):
    return d["renting"] and d["bikes"] > 0


def percent_ok(dock: dict) -> list[str]:
    bad = []
    for key in ("chance_bike", "chance_open"):
        if key in dock:
            v = dock[key]
            if not isinstance(v, int) or not 0 <= v <= 100 or v % 5:
                bad.append(f"{key}={v!r}")
            if dock.get("chance_label") != f"{v}%":
                bad.append(f"label {dock.get('chance_label')!r} for {v}")
    return bad


# ---- plans --------------------------------------------------------------------

@MANY
@given(city=docks(), origin=point, destination=point, skip=st.sets(st.sampled_from([f"D{k}" for k in range(12)]), max_size=3))
def test_every_plan_follows_the_rules(city, origin, destination, skip):
    feed = feed2 = make_feed(city)
    room, bike = chance_fns(city)
    plan = planner.plan_trip(feed, ROUTER, origin, destination, NOW, room, bike, exclude=frozenset(skip))
    starts_ok = [sid for sid, d in city.items() if can_rent(d) and sid not in skip]
    ends_ok = [sid for sid, d in city.items() if d["returning"] and sid not in skip]

    if "error" in plan:
        # an error only when there's truly no trip: no bike, no dock taking returns, or one dock for both
        assert not starts_ok or not ends_ok or set(starts_ok) == set(ends_ok) == {starts_ok[0]} \
            or _only_same_dock(feed, origin, destination, skip), f"error with docks available: {plan['error']}"
        return

    s, e = plan["start_dock"], plan["end_dock"]
    assert [leg["mode"] for leg in plan["route"]] == ["WALK", "BICYCLE", "WALK"]
    assert all(leg["minutes"] >= 0 for leg in plan["route"])
    assert s["station_id"] != e["station_id"], "starts and ends at the same dock"
    assert s["station_id"] in starts_ok, "start dock has no bike to rent (or was reported empty)"
    assert e["station_id"] in ends_ok, "end dock doesn't take returns (or was reported full)"
    assert abs(sum(leg["minutes"] for leg in plan["route"]) - plan["total_minutes"]) <= 0.2
    # expected time can be BELOW the trip time (a full dock can send the rider to a backup nearer the
    # destination), so only check that it's a real, finite number of minutes
    assert 0 <= plan["expected_minutes"] < 10_000, f"expected time {plan['expected_minutes']}: " + _brief(plan)

    others = [d["station_id"] for d in plan["other_end_docks"]]
    assert e["station_id"] not in others and len(others) == len(set(others))
    assert not set(others) & set(skip)
    for d in [s, e, *plan["other_end_docks"]]:
        assert not percent_ok(d), percent_ok(d)

    # the start is one of the nearest START_CANDIDATES docks that have a bike; the end, of the nearest ends
    near = lambda pt, ids, k: sorted(ids, key=lambda i: meters_between(pt, tuple(city[i]["at"])))[:k]
    assert s["station_id"] in near(origin, starts_ok, planner.START_CANDIDATES)
    assert e["station_id"] in near(destination, ends_ok, planner.END_CANDIDATES)

    # nothing in the list beats the suggested end dock by more than the near-tie window. Only checked when
    # the pick-up dock is certain: otherwise its own expected time depends on the end (start + end are a pair)
    for d in plan["other_end_docks"] if city[s["station_id"]]["bike"] == 1.0 else []:
        if d["station_id"] != s["station_id"]:
            assert e["expected_minutes"] <= d["expected_minutes"] + TIE_MINUTES + 0.11, \
                f"{d['station_id']} is {e['expected_minutes'] - d['expected_minutes']:.1f} min better on average"

    # "just walk": shown when walking is within 2 min of the bike plan, suggested only when faster
    walk = ROUTER.minutes([origin], [destination], "WALK")[0][0]
    jw = plan["just_walk"]
    gap = walk - (plan["expected_minutes"] + JUST_WALK_MARGIN_MIN)    # expected is rounded to 0.1 min
    if abs(gap) > 0.06:
        assert (jw is not None) == (gap < 0), f"walk {walk:.1f} min vs bike {plan['expected_minutes']} min"
    if jw:
        assert jw["suggested"] == (jw["minutes"] < plan["expected_minutes"] + 0.05) or \
            abs(jw["minutes"] - plan["expected_minutes"]) <= 0.1

    # the same question gets the same answer
    assert planner.plan_trip(feed2, ROUTER, origin, destination, NOW, room, bike, exclude=frozenset(skip)) == plan


def _brief(plan) -> str:
    s, e = plan["start_dock"], plan["end_dock"]
    return (f"start {s['station_id']} (exp {s['expected_minutes']}, backup {(s['backup'] or {}).get('station_id')}), "
            f"end {e['station_id']} (exp {e['expected_minutes']}, backup {(e['backup'] or {}).get('station_id')}), "
            f"legs {[l['minutes'] for l in plan['route']]}, others "
            f"{[(d['station_id'], d['expected_minutes']) for d in plan['other_end_docks']]}")


def _only_same_dock(feed, origin, destination, skip) -> bool:
    """True when every candidate pair would start and end at the same dock."""
    starts = planner._nearest(feed, origin, lambda st: st.is_renting and st.bikes > 0,
                              planner.START_CANDIDATES, frozenset(skip))
    ends = planner._nearest(feed, destination, lambda st: st.is_returning, planner.END_CANDIDATES, frozenset(skip))
    return all(a.station_id == b.station_id for a in starts for b in ends)


# ---- mid-ride reroutes ---------------------------------------------------------

@MANY
@given(city=docks(min_size=1), position=point, destination=point, mine=st.sampled_from(["nearest", "nearest", "D0", "D1", "D5", "gone"]),
       dock_full=st.booleans(), skip=st.sets(st.sampled_from(["D1", "D2", "D3"]), max_size=2))
def test_every_reroute_follows_the_rules(city, position, destination, mine, dock_full, skip):
    feed = make_feed(city)
    room, _ = chance_fns(city)
    if mine == "nearest":     # the usual case: riding to the dock nearest the destination
        ok = [sid for sid, d in city.items() if d["returning"]] or ["gone"]
        mine = min(ok, key=lambda i: meters_between(destination, tuple(city[i]["at"])) if i in city else 0)
    r = planner.check_reroute(feed, ROUTER, position, mine, destination, NOW, chance_fn=room,
                              dock_full=dock_full, exclude=frozenset(skip))
    d = city.get(mine)
    forced = d is None or dock_full or mine in skip or not d["returning"]

    if not r["reroute"]:
        assert "new_end_dock" not in r
        if forced:
            assert r.get("warning"), "the rider's dock is closed/full/gone, but no reroute and no warning"
        return

    new = r["new_end_dock"]
    assert new["station_id"] != mine, "rerouted to the same dock"
    assert new["station_id"] not in skip, "rerouted to a dock the rider reported"
    assert city[new["station_id"]]["returning"], "rerouted to a dock that doesn't take returns"
    assert [leg["mode"] for leg in r["route"]] == ["BICYCLE", "WALK"]
    assert not percent_ok(new), percent_ok(new)
    assert r["reason"]

    if not forced:
        prev = r["previous"]
        assert prev["expected_minutes"] >= new["expected_minutes"] - 0.11, "moved to a slower dock"
        if prev["chance_open"] >= 50:
            # a dock still at 50%+ is only swapped for one that's as sure and clearly faster (no flip-flop)
            assert new["chance_open"] >= prev["chance_open"], "moved to a less sure dock"
            assert prev["expected_minutes"] - new["expected_minutes"] >= REROUTE_MARGIN_MIN - 0.11


def test_a_dock_showing_50_percent_is_not_swapped_for_a_less_sure_one():
    """Found by hypothesis 2026-12-05: a dock at 48% SHOWS 50%, and the rider was moved to a 0% dock with
    "Your dock dropped to a 50% chance of room". Fixed the same day (the move now needs a % at least theirs)."""
    city = {"D0": dict(at=(40.75, -74.0), capacity=0, bikes=0, docks=0, renting=True, returning=True, room=0.484375, bike=0.0),
            "D2": dict(at=(40.75, -73.96875), capacity=0, bikes=0, docks=0, renting=True, returning=True, room=0.0, bike=0.0),
            "D4": dict(at=(40.71875, -74.0), capacity=0, bikes=0, docks=0, renting=True, returning=True, room=0.0, bike=0.0)}
    room, _ = chance_fns(city)
    r = planner.check_reroute(make_feed(city), ROUTER, (40.7578125, -74.0), "D0", (40.75, -74.0), NOW, chance_fn=room)
    assert r["previous"]["chance_open"] == 50 if r["reroute"] else True
    assert not r["reroute"] or r["new_end_dock"]["chance_open"] >= 50, r.get("reason")


@MANY
@given(city=docks(min_size=1), position=point, destination=point, mine=st.sampled_from(["D0", "D1", "gone"]),
       skip=st.sets(st.sampled_from(["D2", "D3"]), max_size=2))
def test_every_no_bike_reroute_follows_the_rules(city, position, destination, mine, skip):
    """The rider tapped "No bike": never sent back to that dock, or to one reported earlier."""
    feed = make_feed(city)
    room, bike = chance_fns(city)
    r = planner.reroute_start(feed, ROUTER, position, mine, destination, exclude=frozenset(skip), now=NOW,
                              chance_fn=room, bike_fn=bike)
    if not r["reroute"]:
        assert r.get("warning")
        return
    s = r["plan"]["start_dock"]["station_id"]
    assert s != mine and s not in skip, "sent back to a dock reported empty"
    assert can_rent(city[s]), "sent to a dock with no bike to rent"
    assert r["plan"]["end_dock"]["station_id"] not in skip


# ---- the real model ---------------------------------------------------------------

@SOME
@given(city=docks(min_size=1, max_size=6), minutes=st.lists(st.floats(0, 70), min_size=6, max_size=6),
       history=st.lists(st.integers(0, 20), max_size=3), hour=st.floats(0, 24))
def test_the_real_model_always_gives_a_percent(city, minutes, history, hour):
    """Model v5 on random docks, with no history or a few minutes of it, at any time of day."""
    if not model_v5.has_model():
        pytest.skip("model v5 files not present")
    now = NOW + hour * 3600
    feed = make_feed(city)
    for back in sorted(history, reverse=True):                   # earlier readings, oldest first
        feed.apply_status({"last_updated": now - back * 60, "data": {"stations": [
            {"station_id": sid, "num_bikes_available": d["bikes"], "num_ebikes_available": 0,
             "num_docks_available": max(0, d["docks"] - back % 3), "is_installed": 1, "is_renting": 1,
             "is_returning": 1, "last_reported": now} for sid, d in city.items()]}}, now - back * 60)
    stations = list(feed.stations.values())
    mins = minutes[:len(stations)]
    for fn in (model_v5.chances, model_v5.bike_chances):
        for est in fn(feed, stations, mins, now):
            assert 0.0 <= est.chance <= 1.0
            assert est.low <= est.high
            assert model_v5.label(est.chance).endswith("%")


# ---- junk sent to the routes -----------------------------------------------------

json_value = st.recursive(
    st.none() | st.booleans() | st.integers(-10**6, 10**6) | st.floats(allow_nan=True, allow_infinity=True)
    | st.text(max_size=30),
    lambda kids: st.lists(kids, max_size=4) | st.dictionaries(st.text(max_size=12), kids, max_size=4),
    max_leaves=12)
place = (json_value
         | st.fixed_dictionaries({"lat": json_value, "lon": json_value})
         | st.fixed_dictionaries({"lat": lat, "lon": lon})
         | st.fixed_dictionaries({"address": json_value})
         | st.fixed_dictionaries({"place_id": json_value}))
bodies = {
    "/api/plan": st.fixed_dictionaries({"origin": place, "destination": place}),
    "/api/reroute": st.fixed_dictionaries({"position": place, "station_id": json_value, "destination": place,
                                           "dock_full": json_value, "exclude": json_value}),
    "/api/reroute-start": st.fixed_dictionaries({"position": place, "station_id": json_value,
                                                 "destination": place, "exclude": json_value}),
    "/api/end-route": st.fixed_dictionaries({"start": place, "station_id": json_value, "destination": place}),
    "/api/walk-route": st.fixed_dictionaries({"origin": place, "destination": place}),
    "/api/geocode": st.fixed_dictionaries({"address": json_value}),
}
CITY = {"D0": dict(at=(40.730, -73.995), capacity=20, bikes=5, docks=10, renting=True, returning=True, room=1, bike=1),
        "D1": dict(at=(40.744, -73.995), capacity=20, bikes=5, docks=10, renting=True, returning=True, room=1, bike=1)}


@pytest.mark.parametrize("path", sorted(bodies))
def test_routes_never_crash_on_junk(path):
    @SOME
    @given(body=bodies[path] | json_value)
    def check(body):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(main, "feed", make_feed(CITY))
            mp.setattr(main, "RATE_LIMIT", 10**9)
            mp.setattr(main, "geocode", lambda a, key=None: None)
            mp.setattr(main, "geocode_place_id", lambda p, key=None: None)
            mp.delenv("GOOGLE_MAPS_API_KEY", raising=False)
            res = main.app.test_client().post(path, json=body)
            assert res.status_code < 500, f"{path} crashed ({res.status_code}) on {body!r}"
            assert isinstance(res.get_json(), (dict, list))
    check()


@SOME
@given(q=st.text(max_size=250), lat_=st.text(max_size=20), lon_=st.text(max_size=20), k=st.text(max_size=6))
def test_get_routes_never_crash_on_junk(q, lat_, lon_, k):
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(main, "feed", make_feed(CITY))
        mp.setattr(main, "SUGGEST_RATE_LIMIT", 10**9)
        mp.setattr(main, "suggest", lambda text, key=None, session=None: [])
        c = main.app.test_client()
        for res in (c.get("/api/suggest", query_string={"q": q}),
                    c.get("/api/live/nearby", query_string={"lat": lat_, "lon": lon_, "k": k})):
            assert res.status_code < 500, f"{res.request.path} crashed on {q!r} {lat_!r} {lon_!r} {k!r}"
