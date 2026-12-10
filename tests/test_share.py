"""Share my ETA (app/share.py): links, keys, the ETA from a position, privacy, and when a link ends."""

import pytest

from app import share
from app.main import app
from app.share import ShareGone, ShareStore, WrongKey

NOW = 1_800_000_000.0

# A straight trip north on one avenue: walk 200 m to the dock, bike ~1.5 km, walk 100 m.
HOME = (40.7300, -73.9950)
DOCK_A = (40.7318, -73.9950)
DOCK_B = (40.7453, -73.9950)
DEST = (40.7462, -73.9950)


def legs():
    return [
        {"mode": "WALK", "path": [list(HOME), list(DOCK_A)], "seconds": 150},
        {"mode": "BICYCLE", "path": [list(DOCK_A), [40.7385, -73.9950], list(DOCK_B)], "seconds": 360},
        {"mode": "WALK", "path": [list(DOCK_B), list(DEST)], "seconds": 75},
    ]


def body(**extra):
    return {
        "legs": legs(),
        "destination": {"lat": DEST[0], "lon": DEST[1], "label": "Washington Square Park"},
        "start_dock": {"lat": DOCK_A[0], "lon": DOCK_A[1], "name": "Dock A"},
        "end_dock": {"lat": DOCK_B[0], "lon": DOCK_B[1], "name": "Dock B"},
        "arrive_at": NOW + 585,
        "simulated": False,
        **extra,
    }


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    return ShareStore(clock)


def at(lat, lon, **extra):
    return {"lat": lat, "lon": lon, **extra}


def test_a_link_is_random_and_the_key_is_separate(store):
    a, b = store.create(body()), store.create(body())
    assert a.id != b.id and a.key != a.id and len(a.id) >= 16 and len(a.key) >= 32


def test_the_friend_sees_the_eta_but_never_the_key_or_the_start(store):
    s = store.create(body())
    v = store.view(s.id)
    assert v["status"] == "live" and v["phase"] == "to_dock"
    assert v["arrive_at"] == round(NOW + 585) and v["minutes_left"] == 10
    assert s.key not in repr(v)
    # The walk from the start address is left out: the start point appears nowhere.
    assert all(list(HOME) not in leg["path"] for leg in v["legs"])
    assert [leg["mode"] for leg in v["legs"]] == ["BICYCLE", "WALK"]
    assert v["start_dock"]["name"] == "Dock A" and v["end_dock"]["name"] == "Dock B"


def test_only_the_key_can_update_or_stop_a_link(store):
    s = store.create(body())
    with pytest.raises(WrongKey):
        store.update(s.id, "not-the-key", at(*DOCK_A))
    with pytest.raises(WrongKey):
        store.update(s.id, None, at(*DOCK_A))
    with pytest.raises(WrongKey):
        store.end(s.id, s.id)
    store.view(s.id)                                       # still there


def test_eta_follows_a_real_rider_along_the_route(store, clock):
    s = store.create(body())
    clock.t += 120
    store.update(s.id, s.key, at(40.7385, -73.9950))      # halfway up the bike leg
    v = store.view(s.id)
    assert v["phase"] == "riding"
    # ~half of 360 s of biking + the 75 s walk, from now
    assert v["arrive_at"] == pytest.approx(clock.t + 180 + 75, abs=20)
    assert [leg["mode"] for leg in v["legs"]] == ["BICYCLE", "WALK"]


def test_a_rider_never_goes_back_a_leg(store, clock):
    s = store.create(body())
    store.update(s.id, s.key, at(40.7420, -73.9950))      # on the bike
    store.update(s.id, s.key, at(40.7300, -73.9950))      # a stray GPS point back at the start
    assert store.view(s.id)["phase"] == "riding"


def test_reaching_the_destination_ends_the_ride_and_the_link_later(store, clock):
    s = store.create(body())
    store.update(s.id, s.key, at(40.7420, -73.9950))
    clock.t += 400
    store.update(s.id, s.key, at(*DEST))
    v = store.view(s.id)
    assert v["status"] == "arrived" and v["phase"] == "arrived" and v["minutes_left"] == 0
    assert v["arrive_at"] == round(clock.t)
    clock.t += share.ARRIVED_KEEP_MINUTES * 60 - 1
    store.view(s.id)                                       # the friend can still see "Arrived"
    clock.t += 2
    with pytest.raises(ShareGone):
        store.view(s.id)


def test_a_simulated_ride_sends_its_own_time_left(store, clock):
    s = store.create(body(simulated=True))
    store.update(s.id, s.key, at(40.7385, -73.9950, seconds_left=200, leg=1, heading=370))
    v = store.view(s.id)
    assert v["simulated"] is True and v["phase"] == "riding"
    assert v["arrive_at"] == round(NOW + 200)
    assert v["position"]["heading"] == pytest.approx(10)
    store.update(s.id, s.key, at(*DEST, seconds_left=0, leg=2, arrived=True))
    assert store.view(s.id)["status"] == "arrived"


def test_shared_on_the_plan_then_simulated_shows_as_simulated(store):
    s = store.create(body())
    assert store.view(s.id)["simulated"] is False
    store.update(s.id, s.key, at(*DOCK_A, seconds_left=500, leg=0, simulated=True))
    store.update(s.id, s.key, at(*DOCK_A))                 # a later real fix doesn't clear it
    assert store.view(s.id)["simulated"] is True


def test_stop_ends_the_link_now(store):
    s = store.create(body())
    store.end(s.id, s.key)
    with pytest.raises(ShareGone):
        store.view(s.id)
    with pytest.raises(ShareGone):
        store.update(s.id, s.key, at(*DOCK_A))


def test_a_link_ends_when_the_phone_goes_quiet(store, clock):
    s = store.create(body())
    clock.t += share.STALE_MINUTES * 60 + 1
    with pytest.raises(ShareGone):
        store.view(s.id)
    assert len(store) == 0


def test_no_link_lives_longer_than_the_cap(store, clock):
    s = store.create(body())
    for _ in range(share.MAX_HOURS * 6 + 1):              # a position every 10 minutes, forever
        clock.t += 600
        try:
            store.update(s.id, s.key, at(*DOCK_A))
        except ShareGone:
            break
    else:
        pytest.fail("the link outlived MAX_HOURS")
    assert clock.t <= NOW + share.MAX_HOURS * 3600 + 600


def test_a_reroute_replaces_the_route_and_drop_off(store, clock):
    s = store.create(body())
    store.update(s.id, s.key, at(40.7385, -73.9950))
    new_dock = (40.7440, -73.9940)
    store.update(s.id, s.key, at(40.7385, -73.9950, legs=[
        {"mode": "BICYCLE", "path": [[40.7385, -73.9950], list(new_dock)], "seconds": 200},
        {"mode": "WALK", "path": [list(new_dock), list(DEST)], "seconds": 150},
    ], end_dock={"lat": new_dock[0], "lon": new_dock[1], "name": "Dock C"}))
    v = store.view(s.id)
    assert v["end_dock"]["name"] == "Dock C" and v["phase"] == "riding"
    assert v["arrive_at"] == pytest.approx(NOW + 350, abs=10)


@pytest.mark.parametrize("bad", [
    {"legs": "nope"},
    {"legs": []},
    {"legs": [{"mode": "CAR", "path": [[40.7, -74.0], [40.8, -74.0]], "seconds": 60}]},
    {"legs": [{"mode": "WALK", "path": [[400, -74.0], [40.8, -74.0]], "seconds": 60}]},
    {"legs": [{"mode": "WALK", "path": [["40.7", -74.0]], "seconds": 60}]},
    {"destination": {"lat": "x", "lon": 0}},
    {"destination": None},
    {"arrive_at": NOW + 30 * 3600},
    {"arrive_at": True},
])
def test_bad_shares_are_refused(store, bad):
    with pytest.raises(ValueError):
        store.create(body(**bad))


def test_long_routes_are_thinned(store):
    path = [[40.70 + i * 1e-5, -74.0] for i in range(10_000)]
    s = store.create(body(legs=[{"mode": "BICYCLE", "path": path, "seconds": 900}]))
    assert len(s.legs[0]["path"]) <= share.MAX_LEG_POINTS + 1
    assert s.legs[0]["path"][-1] == tuple(path[-1])


def test_names_are_kept_short_and_as_text(store):
    s = store.create(body(destination={"lat": DEST[0], "lon": DEST[1], "label": "<b>x</b>" * 100}))
    assert len(store.view(s.id)["destination"]["name"]) == share.NAME_LEN


def test_too_many_live_links_is_refused(store, monkeypatch):
    monkeypatch.setattr(share, "MAX_SHARES", 2)
    store.create(body())
    store.create(body())
    with pytest.raises(OverflowError):
        store.create(body())


# ---- the routes ------------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch, clock):
    monkeypatch.setattr(share, "store", ShareStore(clock))
    return app.test_client()


def test_routes_share_follow_and_stop(client):
    res = client.post("/api/share", json=body())
    assert res.status_code == 201 and res.headers["Cache-Control"] == "no-store"
    made = res.get_json()
    assert made["path"] == f"/s/{made['id']}"

    page = client.get(made["path"])
    assert page.status_code == 200 and b'id="root"' in page.data
    assert page.headers["Referrer-Policy"] == "no-referrer" and page.headers["Cache-Control"] == "no-store"

    seen = client.get(f"/api/share/{made['id']}").get_json()
    assert seen["status"] == "live" and "key" not in seen

    moved = client.post(f"/api/share/{made['id']}/position", json={"key": made["key"], "lat": 40.7385, "lon": -73.995})
    assert moved.status_code == 200 and moved.get_json()["ok"] is True

    wrong = client.post(f"/api/share/{made['id']}/position", json={"key": "nope", "lat": 40.7385, "lon": -73.995})
    assert wrong.status_code == 403
    assert client.post(f"/api/share/{made['id']}/end", json={"key": "nope"}).status_code == 403

    assert client.post(f"/api/share/{made['id']}/end", json={"key": made["key"]}).status_code == 200
    gone = client.get(f"/api/share/{made['id']}")
    assert gone.status_code == 404 and gone.get_json()["ended"] is True
    late = client.post(f"/api/share/{made['id']}/position", json={"key": made["key"], "lat": 40.74, "lon": -73.99})
    assert late.status_code == 410


def test_routes_refuse_bad_input(client):
    assert client.post("/api/share", json={"legs": []}).status_code == 400
    assert client.post("/api/share", data="not json").status_code == 400
    assert client.get("/api/share/does-not-exist").status_code == 404
    made = client.post("/api/share", json=body()).get_json()
    bad = client.post(f"/api/share/{made['id']}/position", json={"key": made["key"], "lat": "north"})
    assert bad.status_code == 400
