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
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed())
    assert plan["start_dock"]["station_id"] == "S1"
    assert plan["end_dock"]["station_id"] == "E1"
    assert plan["end_dock"]["chance_open"] == 100 and plan["end_dock"]["chance_label"] == "100%"
    assert plan["end_dock"]["backup"]["station_id"] == "E2"
    assert plan["at_risk"] is False
    assert plan["total_minutes"] > 0 and plan["expected_minutes"] == pytest.approx(plan["total_minutes"], abs=0.1)


def test_plan_skips_start_dock_without_bikes():
    f = make_feed(S1=(0, 20), S2=(3, 5), E1=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed())
    assert plan["start_dock"]["station_id"] == "S2"


def test_plan_avoids_an_end_dock_unlikely_to_have_room():
    f = make_feed(S1=(3, 5), E1=(5, 1), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.05))
    assert plan["end_dock"]["station_id"] == "E2"
    assert plan["at_risk"] is False


def test_plan_keeps_a_risky_dock_when_the_backup_is_close():
    # E1 is a toss-up, but E2 is next door: going to E1 first still has the lower expected time
    f = make_feed(S1=(3, 5), E1=(5, 1), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.6))
    assert plan["end_dock"]["station_id"] == "E1"


def test_plan_warns_when_every_end_dock_is_unlikely():
    f = make_feed(S1=(3, 5), E1=(5, 0), E2=(5, 0))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed(E1=0.1, E2=0.2, S1=0.1, S2=0.1))
    assert plan["at_risk"] is True


def test_plan_errors_when_no_bikes_anywhere():
    f = make_feed(S1=(0, 5), E1=(0, 12))
    assert "error" in plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW, chance_fn=fixed())


def test_reroute_keeps_dock_when_it_is_best():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed())
    assert r["reroute"] is False and r["docks_now"] == 12 and r["chance_open"] == 100


def test_reroute_when_another_dock_saves_enough_time():
    f = make_feed(E1=(20, 0), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW, chance_fn=fixed(E1=0.0))
    assert r["reroute"] is True
    assert r["new_end_dock"]["station_id"] == "E2"
    assert "faster on average" in r["reason"] and "0% chance of room" in r["reason"]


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
    assert client.get("/api/config", base_url="https://tandem.up.railway.app").get_json() == {"maps_browser_key": None}
    monkeypatch.setenv("GOOGLE_MAPS_BROWSER_KEY", "browser-key")
    assert client.get("/api/config", base_url="https://tandem.up.railway.app").get_json() == {"maps_browser_key": "browser-key"}


def test_shortlist_limits_google_pairs():
    from app.planner import _between, _shortlist
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    st = list(f.stations.values())
    starts = _shortlist(f, st[:2], st[2:], _between(st[2:]), ORIGIN, DEST, NOW, fixed(), keep=1)
    assert [s.station_id for s in starts] == ["S1"]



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
