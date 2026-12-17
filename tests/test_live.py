import pytest

from app.live import LiveFeed, parse_information
from app.planner import check_reroute, plan_trip
from app.routing import StraightLineRouter

NOW = 1_800_000_000.0  # fixed clock for tests

# A tiny city: the rider is at the south end, the destination is ~1.5 km north.
INFO = {"data": {"stations": [
    {"station_id": "S1", "name": "Start Near", "lat": 40.7300, "lon": -73.9950, "capacity": 20},
    {"station_id": "S2", "name": "Start Far", "lat": 40.7330, "lon": -73.9950, "capacity": 20},
    {"station_id": "E1", "name": "End Closest", "lat": 40.7440, "lon": -73.9950, "capacity": 20},
    {"station_id": "E2", "name": "End Next", "lat": 40.7450, "lon": -73.9940, "capacity": 20},
]}}
ORIGIN = (40.7295, -73.9950)
DEST = (40.7442, -73.9950)


def status(**docks_bikes):
    """status(S1=(bikes, docks), ...) -> a GBFS station_status payload."""
    return {"last_updated": NOW, "data": {"stations": [
        {"station_id": sid, "num_bikes_available": b, "num_ebikes_available": 0,
         "num_docks_available": d, "is_installed": 1, "is_renting": 1, "is_returning": 1,
         "last_reported": NOW}
        for sid, (b, d) in docks_bikes.items()]}}


def make_feed(**docks_bikes) -> LiveFeed:
    f = LiveFeed()
    f.stations = parse_information(INFO)
    f.apply_status(status(**docks_bikes), NOW)
    return f


def test_status_snapshot_is_replaced_not_accumulated():
    f = make_feed(S1=(5, 10), E1=(5, 10))
    f.apply_status(status(S1=(4, 11)), NOW + 60)
    assert set(f.status) == {"S1"}            # E1 dropped out of the feed -> dropped from memory
    assert f.status["S1"].docks == 11
    assert "E1" not in f._history


def test_history_keeps_only_recent_minutes():
    f = make_feed(S1=(5, 10))
    for minute in range(1, 40):
        f.apply_status(status(S1=(5, 10 + minute)), NOW + minute * 60)
    assert len(f._history["S1"]) <= 21


def test_docks_change_over_15_minutes():
    f = make_feed(E1=(5, 10))
    f.apply_status(status(E1=(5, 4)), NOW + 16 * 60)
    assert f.docks_change("E1", 15, NOW + 16 * 60) == -6
    assert make_feed(E1=(5, 10)).docks_change("E1") == 0   # not running long enough yet


def fixed(**chance):
    """A chance function for tests: fixed % per station (default 1.0), no model."""
    from app.model_v5 import Estimate

    def fn(feed, stations, minutes, now):
        return [Estimate(chance.get(s.station_id, 1.0), 5.0, 3.0, 8.0) for s in stations]
    return fn


def test_expected_times_matches_the_users_example():
    # A: 10 min, sure. B: 9 min, 30%. Riding B -> A takes 2 min.
    from app.planner import expected_times
    exp, backup = expected_times([8.0, 7.0], [2.0, 2.0], [[0, 2.0], [2.0, 0]], [1.0, 0.3])
    assert exp[0] == 10.0 and exp[1] == pytest.approx(9 + 0.7 * 2) and backup == [1, 0]


def test_plan_picks_nearest_start_with_bikes_and_fastest_sure_end():
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())
    assert plan["start_dock"]["station_id"] == "S1"
    assert plan["end_dock"]["station_id"] == "E1"
    assert plan["end_dock"]["chance_open"] == 100 and plan["end_dock"]["chance_label"] == "100%"
    assert plan["end_dock"]["backup"]["station_id"] == "E2"
    assert plan["at_risk"] is False
    assert plan["total_minutes"] > 0 and plan["expected_minutes"] == pytest.approx(plan["total_minutes"], abs=0.1)


def test_plan_carries_citi_bikes_unlock_link_for_the_pickup_dock():
    # Citi Bike's feed lists a "rent here" link per station (GBFS rental_uris); the plan passes it on.
    link = "https://bkn.lft.to/lastmile_qr_scan"
    info = {"data": {"stations": [
        {**s, "rental_uris": {"ios": link, "android": link}} if s["station_id"] == "S1" else s
        for s in INFO["data"]["stations"]]}}
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    f.stations = parse_information(info)
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())
    assert plan["start_dock"]["unlock"] == {"ios": link, "android": link}
    assert plan["end_dock"]["unlock"] is None              # no link in the feed -> no button


def test_unlock_links_must_be_https():
    info = {"data": {"stations": [{"station_id": "X", "name": "X", "lat": 40.7, "lon": -74.0, "capacity": 10,
                                   "rental_uris": {"ios": "javascript:alert(1)", "android": "http://x.test"}}]}}
    st = parse_information(info)["X"]
    assert st.unlock_ios is None and st.unlock_android is None


def test_plan_skips_start_dock_without_bikes():
    f = make_feed(S1=(0, 20), S2=(3, 5), E1=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())
    assert plan["start_dock"]["station_id"] == "S2"


def test_plan_avoids_an_end_dock_unlikely_to_have_room():
    f = make_feed(S1=(3, 5), E1=(5, 1), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.05), bike_fn=fixed())
    assert plan["end_dock"]["station_id"] == "E2"
    assert plan["at_risk"] is False


def test_plan_keeps_a_risky_dock_when_the_backup_is_close():
    # E1 is a toss-up, but E2 is next door: going to E1 first still has the lower expected time
    f = make_feed(S1=(3, 5), E1=(5, 1), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.6), bike_fn=fixed())
    assert plan["end_dock"]["station_id"] == "E1"


def test_plan_warns_when_every_end_dock_is_unlikely():
    f = make_feed(S1=(3, 5), E1=(5, 0), E2=(5, 0))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.1, E2=0.2, S1=0.1, S2=0.1), bike_fn=fixed())
    assert plan["at_risk"] is True


def test_plan_errors_when_no_bikes_anywhere():
    f = make_feed(S1=(0, 5), E1=(0, 12))
    assert "error" in plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())


def test_reroute_keeps_dock_when_it_is_best():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed())
    assert r["reroute"] is False and r["docks_now"] == 12 and r["chance_open"] == 100


def test_reroute_when_your_dock_drops_under_half():
    f = make_feed(E1=(20, 0), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed(E1=0.0))
    assert r["reroute"] is True
    assert r["new_end_dock"]["station_id"] == "E2"
    assert "dropped to a 0%" in r["reason"] and "100%" in r["reason"]


def test_reroute_keeps_a_sure_dock_over_a_faster_less_sure_one():
    # The rider picked E2 (100%) over the app's E1 (70%, faster): never move them for time alone
    f = make_feed(E1=(5, 12), E2=(5, 12))
    for c in (0.7, 0.9, 0.3):
        r = check_reroute(f, StraightLineRouter(), ORIGIN, "E2", DEST, NOW, chance_fn=fixed(E1=c))
        assert r["reroute"] is False and r["chance_open"] == 100


def test_reroute_when_a_faster_dock_becomes_as_sure():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E2", DEST, NOW, chance_fn=fixed())
    assert r["reroute"] is True and r["new_end_dock"]["station_id"] == "E1"
    assert "100%" in r["reason"] and "faster" in r["reason"]
    # as shown, to the nearest 5%: 88% and 90% both show as 90%
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E2", DEST, NOW, chance_fn=fixed(E1=0.88, E2=0.9))
    assert r["reroute"] is True and r["new_end_dock"]["station_id"] == "E1"


def test_reroute_keeps_dock_at_half_or_more():
    # 50% is not under the at-risk line: a faster but less sure dock doesn't pull the rider over
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E2", DEST, NOW, chance_fn=fixed(E1=0.45, E2=0.5))
    assert r["reroute"] is False


def test_reroute_ignores_small_savings():
    # E1 at 90% vs a sure E2 next door: E2 saves well under REROUTE_MARGIN_MIN, so no flip
    f = make_feed(E1=(5, 3), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed(E1=0.9))
    assert r["reroute"] is False


def test_reroute_when_dock_stops_taking_bikes_or_pretend_full():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, pretend_full=True, chance_fn=fixed())
    assert r["reroute"] is True and r["new_end_dock"]["station_id"] == "E2" and "filled" in r["reason"]


def test_reroute_warns_when_nowhere_else():
    f = make_feed(E1=(20, 0))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, pretend_full=True, chance_fn=fixed())
    assert r["reroute"] is False and "warning" in r


# ---- routes ------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "feed", make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12)))
    main._hits.clear()
    return main.app.test_client()


def test_plan_route(client):
    res = client.post("/api/plan", json={"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]},
                                         "destination": {"lat": DEST[0], "lon": DEST[1]}})
    assert res.status_code == 200
    assert res.get_json()["end_dock"]["station_id"] == "E1"


def test_plan_route_rejects_bad_input(client):
    assert client.post("/api/plan", json={"origin": {"lat": 999, "lon": 0}}).status_code == 400


def test_reroute_route(client):
    res = client.post("/api/reroute", json={"position": {"lat": ORIGIN[0], "lon": ORIGIN[1]},
                                            "station_id": "E1",
                                            "destination": {"lat": DEST[0], "lon": DEST[1]}})
    assert res.status_code == 200 and res.get_json()["reroute"] is False


def test_nearby_route(client):
    data = client.get(f"/api/live/nearby?lat={DEST[0]}&lon={DEST[1]}&k=2").get_json()
    assert [d["station_id"] for d in data] == ["E1", "E2"]


def test_live_route_reports_freshness(client):
    data = client.get("/api/live").get_json()
    assert data["with_status"] == 4 and data["google_maps"] is False


def test_plan_accepts_addresses_and_returns_route(client, monkeypatch):
    from app import main
    places = {"home": (ORIGIN, "Home"), "work": (DEST, "Work")}
    monkeypatch.setattr(main, "geocode", lambda a, key=None:
                        {"lat": places[a][0][0], "lon": places[a][0][1], "label": places[a][1]})
    res = client.post("/api/plan", json={"origin": {"address": "home"}, "destination": {"address": "work"}})
    data = res.get_json()
    assert res.status_code == 200
    assert data["destination"]["label"] == "Work"
    assert [leg["mode"] for leg in data["route"]] == ["WALK", "BICYCLE", "WALK"]
    assert data["route"][0]["path"][0] == list(ORIGIN)


def test_plan_unknown_address_is_404(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "geocode", lambda a, key=None: None)
    res = client.post("/api/plan", json={"origin": {"address": "nowhere"}, "destination": {"address": "x"}})
    assert res.status_code == 404 and "Couldn't find" in res.get_json()["error"]


def test_reroute_includes_new_route():
    f = make_feed(E1=(20, 0), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed(E1=0.0))
    assert [leg["mode"] for leg in r["route"]] == ["BICYCLE", "WALK"]


def test_decode_polyline():
    from app.routing import decode_polyline
    # Example from Google's polyline docs
    assert decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@") == [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]


def test_rate_limit(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "RATE_LIMIT", 2)
    body = {"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]}, "destination": {"lat": DEST[0], "lon": DEST[1]}}
    codes = [client.post("/api/plan", json=body).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_plan_before_feed_loads_is_503(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "feed", LiveFeed())
    body = {"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]}, "destination": {"lat": DEST[0], "lon": DEST[1]}}
    assert client.post("/api/plan", json=body).status_code == 503


def test_live_docks_lists_docks_by_name(client):
    names = [d["name"] for d in client.get("/api/live/docks").get_json()]
    assert names == sorted(names) and len(names) == 4


def test_config_only_shares_server_key_on_localhost(client, monkeypatch):
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "server-key")
    monkeypatch.delenv("GOOGLE_MAPS_BROWSER_KEY", raising=False)
    assert client.get("/api/config", base_url="http://localhost:8001").get_json() == {"maps_browser_key": "server-key"}
    assert client.get("/api/config", base_url="https://tandem-app-production-ebe9063c.up.railway.app").get_json() == {"maps_browser_key": None}
    monkeypatch.setenv("GOOGLE_MAPS_BROWSER_KEY", "browser-key")
    assert client.get("/api/config", base_url="https://tandem-app-production-ebe9063c.up.railway.app").get_json() == {"maps_browser_key": "browser-key"}


def test_shortlist_limits_google_pairs():
    from app.planner import _between, _shortlist
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    st = list(f.stations.values())
    starts = _shortlist(f, st[:2], st[2:], _between(st[2:]), ORIGIN, DEST, NOW, fixed(), fixed(), keep=1)
    assert [st[i].station_id for i in starts] == ["S1"]



def test_budget_allowance_is_free_share_plus_fifty_cents(monkeypatch):
    from app import budget
    monkeypatch.delenv("GOOGLE_DAILY_BUDGET_USD", raising=False)
    budget.reset()
    # 10,000 free / 31 days = 322, plus 40% of $0.50 at $5 per 1,000 = 40
    assert budget.allowance("route_matrix") == 362
    assert budget.spend("route_matrix", 362) is True
    assert budget.spend("route_matrix", 1) is False
    budget.reset()


def test_google_router_falls_back_when_over_budget(monkeypatch):
    from app import budget
    from app.routing import GoogleRouter
    monkeypatch.setattr(budget, "spend", lambda sku, units=1: False)
    def no_network(*a, **k):
        raise AssertionError("Google was called while over budget")
    monkeypatch.setattr("urllib.request.urlopen", no_network)
    r = GoogleRouter("key")
    assert r.minutes([ORIGIN], [DEST], "BICYCLE")[0][0] > 0
    assert r.leg(ORIGIN, DEST, "BICYCLE") == {"path": [ORIGIN, DEST], "steps": []}


def test_config_withholds_map_key_when_over_budget(client, monkeypatch):
    from app import budget
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "server-key")
    monkeypatch.setattr(budget, "spend", lambda sku, units=1: False)
    assert client.get("/api/config", base_url="http://localhost:8001").get_json() == {"maps_browser_key": None}



def test_reroute_pretend_full_forces_a_new_dock():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, pretend_full=True)
    assert r["reroute"] is True and r["new_end_dock"]["station_id"] == "E2"


def test_end_route_gives_bike_and_walk_legs_to_a_chosen_dock():
    from app.planner import end_route
    f = make_feed(S1=(3, 5), E1=(5, 12), E2=(5, 12))
    r = end_route(f, StraightLineRouter(), (40.7300, -73.9950), "E2", DEST)
    assert [leg["mode"] for leg in r["route"]] == ["BICYCLE", "WALK"]
    assert r["route"][0]["path"][-1] == (40.7450, -73.9940)
    assert all(leg["minutes"] > 0 for leg in r["route"])


def test_end_route_rejects_unknown_docks():
    from app.planner import end_route
    f = make_feed(E1=(5, 12))
    assert "error" in end_route(f, StraightLineRouter(), ORIGIN, "nope", DEST)


def test_end_route_endpoint(client):
    body = {"start": {"lat": 40.7300, "lon": -73.9950}, "station_id": "E2",
            "destination": {"lat": DEST[0], "lon": DEST[1]}}
    res = client.post("/api/end-route", json=body)
    assert res.status_code == 200 and len(res.get_json()["route"]) == 2
    assert client.post("/api/end-route", json={**body, "station_id": "nope"}).status_code == 404
    assert client.post("/api/end-route", json={"station_id": "E2"}).status_code == 400


# ---- bikes at the pick-up dock, and "just walk" (2026-12-04)

def test_start_dock_shows_the_chance_of_a_bike_and_a_backup():
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed(S1=0.9))
    start = plan["start_dock"]
    assert start["station_id"] == "S1" and start["chance_bike"] == 90 and start["chance_label"] == "90%"
    assert start["backup"]["station_id"] == "S2" and start["bikes_range"] == [3, 8]
    assert plan["start_at_risk"] is False
    assert plan["expected_minutes"] > plan["total_minutes"]           # the 10% risk costs a little


def test_start_dock_unlikely_to_keep_a_bike_loses_to_a_sure_one_nearby():
    # S1 and S2 are both near the rider; S1's last bike will probably be gone
    f = make_feed(S1=(1, 5), S2=(3, 5), E1=(5, 12))
    f.stations["S2"] = f.stations["S2"].__class__("S2", "Start Next Door", 40.7299, -73.9952, 20)
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed(S1=0.05))
    assert plan["start_dock"]["station_id"] == "S2"


def test_start_at_risk_when_the_only_start_is_unlikely():
    f = make_feed(S1=(1, 5), E1=(0, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed(S1=0.2))
    assert plan["start_at_risk"] is True and plan["start_dock"]["backup"] is None


def test_without_bike_model_files_a_bike_now_counts_as_sure(monkeypatch):
    from app import model_v5
    monkeypatch.setattr(model_v5, "has_model", lambda count="docks": count == "docks")
    f = make_feed(S1=(2, 5), S2=(0, 5), E1=(0, 12))
    est = model_v5.bike_chances(f, [f.stations["S1"], f.stations["S2"]], [3.0, 3.0], NOW)
    assert [e.chance for e in est] == [1.0, 0.0] and not est[0].modelled
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(),
                     bike_fn=model_v5.bike_chances)
    assert "chance_bike" not in plan["start_dock"]


@pytest.mark.parametrize("walk, expected, shown, suggested", [
    (30.0, 20.0, False, None),     # walking is 10 min slower: not shown
    (21.5, 20.0, True, False),     # within 2 min: shown, bike still suggested
    (22.0, 20.0, True, False),     # exactly 2 min: shown
    (18.0, 20.0, True, True),      # faster: walking is the suggestion
])
def test_just_walk(walk, expected, shown, suggested):
    from app.planner import just_walk
    out = just_walk(walk, expected)
    assert (out is not None) == shown
    if shown:
        assert out["suggested"] is suggested and out["minutes"] == walk


def test_plan_offers_just_walk_for_a_short_trip():
    f = make_feed(S1=(3, 5), E1=(5, 12))
    near = (40.7305, -73.9950)                                        # ~1 min walk from the origin
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, near, NOW, chance_fn=fixed(), bike_fn=fixed())
    assert plan["just_walk"]["suggested"] is True
    long = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())
    assert long["just_walk"] is None
    assert plan["start_dock"]["station_id"] != plan["end_dock"]["station_id"]


def test_walk_route_endpoint(client):
    res = client.post("/api/walk-route", json={"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]},
                                               "destination": {"lat": DEST[0], "lon": DEST[1]}})
    leg = res.get_json()["route"][0]
    assert res.status_code == 200 and leg["mode"] == "WALK" and leg["minutes"] > 0
    assert client.post("/api/walk-route", json={"origin": {"lat": 999, "lon": 0}}).status_code == 400


# ---- near-ties (2026-12-04): within TIE_MINUTES, the higher % wins, then the shorter walk

def test_rank_prefers_a_sure_dock_over_a_long_shot_that_saves_seconds():
    from app.planner import rank
    # the localhost case: University Pl 25% (5.2 min expected) vs E 10 St 100% (5.3 min)
    assert rank([5.2, 5.3], [0.25, 1.0], [2.0, 2.3]) == [1, 0]


def test_rank_breaks_equal_time_and_chance_by_less_walking():
    from app.planner import rank
    # both arrive 1 PM with 100%: 5 min walk vs 1 min walk
    assert rank([20.0, 20.0], [1.0, 1.0], [5.0, 1.0]) == [1, 0]


def test_rank_keeps_expected_time_outside_the_tie_window():
    from app.planner import rank
    assert rank([5.0, 6.0], [0.5, 1.0], [1.0, 1.0]) == [0, 1]           # 1 min faster on average wins
    assert rank([5.0, 5.4, 5.8], [0.6, 0.6, 1.0], [3.0, 1.0, 1.0]) == [1, 0, 2]


def test_plan_suggests_the_sure_dock_in_a_near_tie():
    f = make_feed(S1=(3, 5), E1=(5, 1), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.2), bike_fn=fixed())
    e1 = next(d for d in plan["other_end_docks"] if d["station_id"] == "E1")
    assert e1["expected_minutes"] < plan["end_dock"]["expected_minutes"] <= e1["expected_minutes"] + 0.5
    assert plan["end_dock"]["station_id"] == "E2" and plan["end_dock"]["chance_open"] == 100


# ---- very low docks: a surer dock further out (before the ride: a choice; mid-ride: moved there), warn only when there is none (user, 2026-12-05) ----

WIDE = {"data": {"stations": INFO["data"]["stations"] + [
    {"station_id": "E3", "name": "End Third", "lat": 40.7460, "lon": -73.9962, "capacity": 20},
    {"station_id": "E4", "name": "End Farther", "lat": 40.7478, "lon": -73.9950, "capacity": 20},
    {"station_id": "F1", "name": "Too Far", "lat": 40.7700, "lon": -73.9950, "capacity": 20},
]}}


def wide_feed(**docks_bikes) -> LiveFeed:
    f = LiveFeed()
    f.stations = parse_information(WIDE)
    f.apply_status(status(**docks_bikes), NOW)
    return f


ALL = dict(S1=(5, 10), S2=(5, 10), E1=(5, 10), E2=(5, 10), E3=(5, 10), E4=(5, 10), F1=(5, 10))


def test_plan_offers_a_sure_dock_when_every_nearby_one_is_very_low():
    p = plan_trip(wide_feed(**ALL), StraightLineRouter(), ORIGIN, DEST, NOW,
                  chance_fn=fixed(E1=0.1, E2=0.2, E3=0.0))
    assert p["sure_end_dock"]["station_id"] == "E4" and p["sure_end_dock"]["chance_open"] == 100
    # The plan's own pick ("Suggested" on the page) still follows expected time, even at 5%; the surer
    # dock is the rider's choice to take (user, 2026-12-05: decided, not an accident).
    assert p["end_dock"]["station_id"] != "E4"


def test_plan_offers_no_sure_dock_when_a_nearby_one_is_25_or_more():
    p = plan_trip(wide_feed(**ALL), StraightLineRouter(), ORIGIN, DEST, NOW,
                  chance_fn=fixed(E1=0.1, E2=0.25, E3=0.0))
    assert p["sure_end_dock"] is None


def test_sure_dock_must_be_50_or_more_and_a_short_walk():
    # E4 at 45% is not sure enough; F1 is 100% but ~20 min on foot from the destination
    p = plan_trip(wide_feed(**ALL), StraightLineRouter(), ORIGIN, DEST, NOW,
                  chance_fn=fixed(E1=0.1, E2=0.1, E3=0.1, E4=0.45))
    assert p["sure_end_dock"] is None


def test_reroute_moves_the_rider_to_a_sure_dock_when_theirs_is_very_low():
    # Almost at E1 (0%); E2 and E3 are 0% too and no faster; E4 (100%) is the 4th dock out -> the rider is
    # moved there by itself: they can't tap the phone on a bike (user, 2026-12-05)
    at_e1 = (40.7439, -73.9950)
    r = check_reroute(wide_feed(**ALL), StraightLineRouter(), at_e1, "E1", DEST, NOW,
                      chance_fn=fixed(E1=0.0, E2=0.0, E3=0.0))
    assert r["reroute"] is True and "offer" not in r and "warning" not in r
    assert r["new_end_dock"]["station_id"] == "E4" and r["new_end_dock"]["chance_open"] == 100
    assert [leg["mode"] for leg in r["route"]] == ["BICYCLE", "WALK"]
    assert r["reason"].startswith("End Closest dropped to a 0% chance of room. End Farther: 100%, ")
    assert r["previous"]["station_id"] == "E1"


def test_lines_use_the_percent_the_rider_sees():
    # 48% shows 50%: not "under 50%", so no "dropped to a 50% chance" message
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E2", DEST, NOW, chance_fn=fixed(E1=0.55, E2=0.48))
    assert "dropped" not in r.get("reason", "")
    # 24% shows 25%: not "very low", so no warning
    r = check_reroute(make_feed(E1=(5, 0)), StraightLineRouter(), ORIGIN, "E1", DEST, NOW,
                      chance_fn=fixed(E1=0.24))
    assert "warning" not in r


def test_reroute_warns_with_the_percent_only_when_nothing_else():
    f = make_feed(E1=(5, 0))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed(E1=0.2))
    assert r["reroute"] is False and "offer" not in r
    assert r["warning"] == "Your dock dropped to a 20% chance of room. No other dock nearby; keep going."
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed(E1=0.25))
    assert "warning" not in r            # 25% is not very low


def test_broken_docks_and_bikes_reach_the_plan():
    """Citi Bike's out-of-service counts are kept and sent with each dock; missing fields count as 0."""
    f = make_feed(S1=(5, 5), S2=(5, 5), E1=(5, 5), E2=(5, 5))
    payload = status(S1=(2, 5), S2=(5, 5), E1=(5, 5), E2=(5, 5))
    for s in payload["data"]["stations"]:
        if s["station_id"] == "E1":
            s["num_docks_disabled"] = 3
        if s["station_id"] == "S1":
            s["num_bikes_disabled"] = 4
    f.apply_status(payload, NOW)
    assert f.status["E1"].docks_disabled == 3 and f.status["E2"].docks_disabled == 0
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST)
    assert plan["end_dock"]["station_id"] == "E1" and plan["end_dock"]["docks_disabled"] == 3
    assert plan["start_dock"]["station_id"] == "S1" and plan["start_dock"]["bikes_disabled"] == 4


def test_the_chosen_drop_off_is_not_listed_again_when_the_route_changes_its_ride_time():
    """The checked bike route (route options) can come back with its own ride time; the chosen dock is then
    a copy, and it was listed a second time among the other docks (two "Suggested" ticks on screen)."""
    class RouteWithItsOwnTime(StraightLineRouter):
        def leg(self, a, b, mode):
            leg = super().leg(a, b, mode)
            return {**leg, "minutes": 42.0} if mode == "BICYCLE" else leg

    f = make_feed(S1=(3, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, RouteWithItsOwnTime(), ORIGIN, DEST, NOW, chance_fn=fixed(), bike_fn=fixed())
    chosen = plan["end_dock"]["station_id"]
    others = [d["station_id"] for d in plan["other_end_docks"]]
    assert plan["route"][1]["minutes"] == 42.0
    assert chosen not in others and len(others) == len(set(others))
