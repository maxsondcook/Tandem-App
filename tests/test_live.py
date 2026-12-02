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


def test_plan_picks_nearest_start_with_bikes_and_closest_safe_end():
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW)
    assert plan["start_dock"]["station_id"] == "S1"
    assert plan["end_dock"]["station_id"] == "E1"
    assert plan["at_risk"] is False
    assert plan["total_minutes"] > 0


def test_plan_skips_start_dock_without_bikes():
    f = make_feed(S1=(0, 20), S2=(3, 5), E1=(5, 12))
    assert plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW)["start_dock"]["station_id"] == "S2"


def test_plan_avoids_end_dock_predicted_to_fill():
    f = make_feed(S1=(3, 5), E1=(5, 10), E2=(5, 12))
    f.apply_status(status(S1=(3, 5), E1=(18, 2), E2=(5, 12)), NOW + 16 * 60)  # E1 filling fast
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW + 16 * 60)
    assert plan["end_dock"]["station_id"] == "E2"


def test_plan_errors_when_no_bikes_anywhere():
    f = make_feed(S1=(0, 5), E1=(0, 12))
    assert "error" in plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW)


def test_reroute_keeps_dock_when_safe():
    f = make_feed(E1=(5, 12), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW)
    assert r["reroute"] is False and r["docks_now"] == 12


def test_reroute_when_dock_fills():
    f = make_feed(E1=(20, 0), E2=(5, 12))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW)
    assert r["reroute"] is True
    assert r["new_end_dock"]["station_id"] == "E2"
    assert "filled" in r["reason"]


def test_reroute_warns_when_nowhere_better():
    f = make_feed(E1=(20, 0))
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW)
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
    r = check_reroute(f, StraightLineRouter(), ORIGIN, "E1", DEST, NOW)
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
    from app.planner import _shortlist
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    starts, ends = _shortlist(f, list(f.stations.values())[:2], list(f.stations.values())[2:], ORIGIN, DEST, NOW, pairs=1)
    assert [s.station_id for s in starts] == ["S1"] and [e.station_id for e in ends] == ["E1"]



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
