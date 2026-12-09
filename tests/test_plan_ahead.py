"""Plan ahead (A20): plan a trip the rider will start up to 30 minutes from now."""

import pytest

from app import main, planner
from app.model_v5 import Estimate
from app.planner import MAX_LEAVE_IN_MIN, plan_trip
from app.routing import StraightLineRouter
from tests.test_live import DEST, NOW, ORIGIN, make_feed


def recording(seen: list):
    """A chance function that is always sure and notes the minutes it was asked about."""
    def fn(feed, stations, minutes, now):
        seen.extend(minutes)
        return [Estimate(1.0, 5.0, 3.0, 8.0) for _ in stations]
    return fn


def asked(leave_in: float) -> tuple[list, list, dict]:
    docks, bikes = [], []
    f = make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, StraightLineRouter(), ORIGIN, DEST, NOW,
                     chance_fn=recording(docks), bike_fn=recording(bikes), leave_in=leave_in)
    return docks, bikes, plan


def test_a20_every_percent_counts_from_the_later_start():
    docks_now, bikes_now, now = asked(0)
    docks_later, bikes_later, later = asked(20)
    assert docks_later == pytest.approx([m + 20 for m in docks_now])
    assert bikes_later == pytest.approx([m + 20 for m in bikes_now])
    assert now["leave_in_minutes"] == 0 and later["leave_in_minutes"] == 20


def test_a20_the_trip_itself_is_the_same_later():
    *_, now = asked(0)
    *_, later = asked(MAX_LEAVE_IN_MIN)
    assert later["route"] == now["route"] and later["total_minutes"] == now["total_minutes"]
    assert later["start_dock"]["station_id"] == now["start_dock"]["station_id"]


@pytest.fixture
def client(monkeypatch):
    seen = []

    def plan(feed, router, o, d, **kw):
        seen.append(kw)
        return planner.plan_trip(feed, router, o, d, NOW, chance_fn=recording([]), bike_fn=recording([]), **kw)

    monkeypatch.setattr(main, "feed", make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12)))
    monkeypatch.setattr(main, "get_router", lambda: StraightLineRouter())
    monkeypatch.setattr(main, "plan_trip", plan)
    main._hits.clear()
    c = main.app.test_client()
    c.seen = seen
    return c


BODY = {"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]}, "destination": {"lat": DEST[0], "lon": DEST[1]}}


def test_a20_plan_endpoint_takes_leave_in(client):
    res = client.post("/api/plan", json={**BODY, "leave_in": 15})
    assert res.status_code == 200 and res.get_json()["leave_in_minutes"] == 15
    assert client.seen[-1] == {"leave_in": 15.0}


def test_without_leave_in_the_plan_is_for_now(client):
    for body in (BODY, {**BODY, "leave_in": 0}, {**BODY, "leave_in": None}):
        res = client.post("/api/plan", json=body)
        assert res.status_code == 200 and res.get_json()["leave_in_minutes"] == 0
        assert client.seen[-1] == {}


@pytest.mark.parametrize("bad", [-5, MAX_LEAVE_IN_MIN + 1, 600, "soon", True, [10]])
def test_a20_bad_leave_in_is_a_400(client, bad):
    res = client.post("/api/plan", json={**BODY, "leave_in": bad})
    assert res.status_code == 400 and "leave_in" in res.get_json()["error"]
