"""Google answers are saved and reused (app/routing.py): fewer paid calls for the same trips."""

import io
import json

from app import budget, routing
from app.routing import GoogleRouter

A, B, C = (40.7300, -73.9950), (40.7400, -73.9900), (40.7500, -73.9850)
X = (40.7310, -73.9970)


def matrix_google(monkeypatch, minutes=5.0):
    """Fake Routes matrix: every pair is `minutes`. Returns the list of request bodies sent."""
    sent = []

    def fake(req, timeout=None):
        body = json.loads(req.data)
        sent.append(body)
        els = [{"originIndex": i, "destinationIndex": j, "condition": "ROUTE_EXISTS",
                "duration": f"{round(minutes * 60)}s"}
               for i in range(len(body["origins"])) for j in range(len(body["destinations"]))]
        return io.BytesIO(json.dumps(els).encode())
    monkeypatch.setattr("urllib.request.urlopen", fake)
    budget.reset()
    return sent


def test_the_same_matrix_twice_asks_google_once(monkeypatch):
    sent = matrix_google(monkeypatch)
    g = GoogleRouter("k")
    first = g.minutes([A], [B, C], "BICYCLE")
    again = g.minutes([A], [B, C], "BICYCLE")
    assert first == again == [[5.0, 5.0]]
    assert len(sent) == 1
    assert budget.summary()["used_today"]["route_matrix"].startswith("2/")


def test_only_the_missing_pairs_are_asked_for(monkeypatch):
    sent = matrix_google(monkeypatch)
    g = GoogleRouter("k")
    g.minutes([A], [B], "BICYCLE")
    g.minutes([A], [B, C], "BICYCLE")                 # A->B is saved: only A->C goes to Google
    assert len(sent[1]["destinations"]) == 1 and len(sent[1]["origins"]) == 1
    assert sent[1]["destinations"][0]["waypoint"]["location"]["latLng"]["latitude"] == C[0]


def test_walk_and_bike_are_saved_separately(monkeypatch):
    sent = matrix_google(monkeypatch)
    g = GoogleRouter("k")
    g.minutes([A], [B], "BICYCLE")
    g.minutes([A], [B], "WALK")
    assert len(sent) == 2


def test_failures_and_over_budget_are_not_saved(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    budget.reset()
    g = GoogleRouter("k")
    estimate = g.minutes([A], [B], "BICYCLE")[0][0]
    sent = matrix_google(monkeypatch, minutes=9.0)
    assert g.minutes([A], [B], "BICYCLE")[0][0] == 9.0 != estimate
    assert len(sent) == 1


def test_old_answers_expire(monkeypatch):
    sent = matrix_google(monkeypatch)
    g = GoogleRouter("k")
    g.minutes([A], [B], "BICYCLE")
    real = routing.time.time
    monkeypatch.setattr(routing.time, "time", lambda: real() + routing.CACHE_TTL_S + 1)
    g.minutes([A], [B], "BICYCLE")
    assert len(sent) == 2


def test_route_lines_are_saved_too(monkeypatch):
    sent = []

    def fake(req, timeout=None):
        sent.append(1)
        return io.BytesIO(json.dumps({"routes": [{"duration": "300s",
                                                   "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"},
                                                   "legs": []}]}).encode())
    monkeypatch.setattr("urllib.request.urlopen", fake)
    budget.reset()
    g = GoogleRouter("k")
    assert g.bike_routes(A, B) == g.bike_routes(A, B)
    g.leg(A, B, "WALK")
    g.leg(A, B, "WALK")
    assert len(sent) == 2                              # one bike-alternatives call, one walk call


class CountingRouter(routing.StraightLineRouter):
    """Stands in for Google and counts what it is asked."""
    name = "counting"

    def __init__(self):
        self.matrix, self.legs = 0, 0

    def minutes(self, origins, destinations, mode):
        self.matrix += len(origins) * len(destinations)
        return super().minutes(origins, destinations, mode)

    def leg(self, a, b, mode):
        self.legs += 1
        return super().leg(a, b, mode)


def test_a_mid_ride_check_that_keeps_the_dock_costs_nothing():
    from app.planner import check_reroute
    from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed
    g = CountingRouter()
    r = check_reroute(make_feed(E1=(5, 12), E2=(5, 12)), g, ORIGIN, "E1", DEST, NOW, chance_fn=fixed())
    assert r["reroute"] is False
    assert (g.matrix, g.legs) == (0, 0)


def test_a_reroute_asks_only_for_the_new_dock():
    from app.planner import check_reroute
    from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed
    g = CountingRouter()
    r = check_reroute(make_feed(E1=(5, 12), E2=(5, 12)), g, ORIGIN, "E1", DEST, NOW, pretend_full=True, chance_fn=fixed())
    assert r["reroute"] is True
    assert g.matrix == 1 and g.legs == 2          # the walk time, then the bike and walk lines


class FlatRouter(CountingRouter):
    """Real travel times that say every dock is the same distance away."""

    def minutes(self, origins, destinations, mode):
        self.matrix += len(origins) * len(destinations)
        return [[5.0 for _ in destinations] for _ in origins]


def test_a_switch_the_estimate_suggests_is_checked_with_real_times_first():
    """The estimate says E1 is faster than the rider's E2; real times say they're the same: stay."""
    from app.planner import check_reroute
    from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed
    f = make_feed(E1=(5, 12), E2=(5, 12))
    g = FlatRouter()
    r = check_reroute(f, g, ORIGIN, "E2", DEST, NOW, chance_fn=fixed())
    assert r["reroute"] is False and r["station_id"] == "E2"
    assert g.matrix > 0 and g.legs == 0          # Google was asked, and no new route was drawn


def test_a_switch_real_times_agree_with_still_happens():
    from app.planner import check_reroute
    from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed
    f = make_feed(E1=(5, 12), E2=(5, 12))
    g = CountingRouter()                         # real times = the estimate here: E1 is faster
    r = check_reroute(f, g, ORIGIN, "E2", DEST, NOW, chance_fn=fixed())
    assert r["reroute"] is True and r["new_end_dock"]["station_id"] == "E1"
