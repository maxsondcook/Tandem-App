"""Ride gaps closed on 2026-12-05 (docs/ride-test-roadmap.md):

* The dock the rider reported is never picked again in that ride.
"""

from app.planner import check_reroute, plan_trip
from app.routing import StraightLineRouter

from tests.test_live import DEST, NOW, ORIGIN, fixed, make_feed

LINE = StraightLineRouter()


def chances(**kw):
    return dict(chance_fn=fixed(**kw), bike_fn=fixed())


# ---- Reported docks ---------------------------------------------------------------------------

def test_reported_start_dock_is_not_used_as_drop_off():
    f = make_feed(S1=(0, 5), E1=(5, 12), E2=(5, 12))
    plan = plan_trip(f, LINE, ORIGIN, DEST, NOW, **chances(), exclude={"E1"})
    assert plan.get("end_dock", {}).get("station_id") != "E1"
