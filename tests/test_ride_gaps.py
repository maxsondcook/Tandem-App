"""Ride gaps closed on 2026-12-05 (docs/ride-test-roadmap.md):

* H2, H3: "Dock is full" at the drop-off dock -> a new drop-off dock right away.
* The dock the rider reported is never picked again in that ride.
"""

from app.planner import check_reroute, plan_trip
from app.routing import StraightLineRouter

from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed

LINE = StraightLineRouter()


def chances(**kw):
    return dict(chance_fn=fixed(**kw), bike_fn=fixed())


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
