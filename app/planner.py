"""Pick the start dock, the end dock, and decide when to reroute (model v5).

End docks are compared by EXPECTED trip time (the user's idea, adopted 2026-12-03 after the replay on
October's real trips beat every simpler rule):

    expected = ride there + walk to destination + (1 - chance open) x extra time if it is full
    extra    = ride on to the best other candidate + change in walking + (1 - its chance) x 3 minutes

  * end candidates: the END_CANDIDATES docks nearest the destination that accept returns
  * chance open:   app/model_v5.py (trees + the % table), at the minute the rider would get there
  * start docks:   the START_CANDIDATES nearest the rider with a bike; a pair scores
                   walk to the start + the best end's expected time (+1 minute if it's the last bike)
  * times: Google (or the straight-line estimate) for the legs a rider takes; rides between
           candidate end docks always use the free estimate

Rerouting uses the same comparison from the rider's position. The rider is moved when another dock is
expected to save at least REROUTE_MARGIN_MIN, when their dock is under AT_RISK and another dock is faster
on average at all, or when their dock stops taking bikes. The margin keeps the suggestion from flipping
between two docks that are both likely to have room.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from app import model_v5
from app.live import LiveFeed, Station
from app.routing import Point, StraightLineRouter, meters_between

START_CANDIDATES = 5
END_CANDIDATES = 3
SECOND_FULL_MINUTES = 3.0    # the backup's own risk, as in the model repo's replay
LAST_BIKE_PENALTY_MIN = 1.0
SHORTLIST_STARTS = 2         # start docks sent to Google (each with the END_CANDIDATES ends)
REROUTE_MARGIN_MIN = 0.5     # move the rider only for at least this many expected minutes
AT_RISK = 0.5                # every candidate under this chance -> warn the rider

ChanceFn = Callable[[LiveFeed, list, list, float], list]


def expected_times(ride: list[float], walk: list[float], between: list[list[float]],
                   chance: list[float]) -> tuple[list[float], list[int | None]]:
    """Expected minutes for each candidate and the backup it would fall back to."""
    k = len(ride)
    exp, backup = [], []
    for i in range(k):
        best, at = None, None
        for j in range(k):
            if j == i:
                continue
            extra = between[i][j] + walk[j] - walk[i] + (1 - chance[j]) * SECOND_FULL_MINUTES
            if best is None or extra < best:
                best, at = extra, j
        exp.append(ride[i] + walk[i] + (1 - chance[i]) * (best if best is not None else SECOND_FULL_MINUTES))
        backup.append(at)
    return exp, backup


def _nearest(feed: LiveFeed, point: Point, ok, k: int) -> list[Station]:
    found = [s for sid, s in feed.stations.items() if sid in feed.status and ok(feed.status[sid])]
    found.sort(key=lambda s: meters_between(point, (s.lat, s.lon)))
    return found[:k]


def _between(ends: list[Station]) -> list[list[float]]:
    pts = [(e.lat, e.lon) for e in ends]
    return StraightLineRouter().minutes(pts, pts, "BICYCLE")


@dataclass
class _End:
    station: Station
    ride: float
    walk: float
    est: model_v5.Estimate
    expected: float
    backup: Station | None


def _rate(feed, ends, rides: list[list[float]], walk, between, before: list[float], now, chance_fn) -> list[list[_End]]:
    """For each set of ride times (one per start), every end rated by expected time; one model call."""
    stations = [e for _ in rides for e in ends]
    minutes = [before[r] + rides[r][j] for r in range(len(rides)) for j in range(len(ends))]
    est = chance_fn(feed, stations, minutes, now)
    out = []
    for r, ride in enumerate(rides):
        e = est[r * len(ends):(r + 1) * len(ends)]
        exp, backup = expected_times(ride, walk, between, [x.chance for x in e])
        out.append([_End(ends[j], ride[j], walk[j], e[j], exp[j], None if backup[j] is None else ends[backup[j]])
                    for j in range(len(ends))])
    return out


def _dock_json(s: Station, feed: LiveFeed, **extra) -> dict:
    st = feed.status[s.station_id]
    return {"station_id": s.station_id, "name": s.name, "lat": s.lat, "lon": s.lon,
            "bikes": st.bikes, "ebikes": st.ebikes, "docks": st.docks, "capacity": s.capacity, **extra}


def _end_json(e: _End, feed: LiveFeed) -> dict:
    return _dock_json(
        e.station, feed, bike_minutes=round(e.ride, 1), walk_minutes=round(e.walk, 1),
        predicted_docks_on_arrival=round(e.est.predicted, 1),
        chance_open=round(e.est.chance * 20) * 5, chance_label=model_v5.label(e.est.chance),
        docks_range=[round(e.est.low), round(e.est.high)], expected_minutes=round(e.expected, 1),
        backup=None if e.backup is None else {"station_id": e.backup.station_id, "name": e.backup.name})


def _best(rated: list[list[_End]], walk1: list[float], penalty: list[float]) -> tuple[int, _End]:
    i, e = min(((i, e) for i, row in enumerate(rated) for e in row),
               key=lambda p: walk1[p[0]] + penalty[p[0]] + p[1].expected)
    return i, e


def plan_trip(feed: LiveFeed, router, origin: Point, destination: Point, now: float | None = None,
              chance_fn: ChanceFn = model_v5.chances) -> dict:
    now = now or time.time()
    starts = _nearest(feed, origin, lambda st: st.is_renting and st.bikes > 0, START_CANDIDATES)
    ends = _nearest(feed, destination, lambda st: st.is_returning, END_CANDIDATES)
    if not starts:
        return {"error": "No dock with a bike near your starting point right now."}
    if not ends:
        return {"error": "No dock taking bikes near your destination right now."}
    between = _between(ends)
    e_pts = [(e.lat, e.lon) for e in ends]

    # Shortlist starts with free straight-line times, then ask the real router (Google) only about those:
    # SHORTLIST_STARTS x END_CANDIDATES rides + the walks, ~11 matrix elements per trip.
    starts = _shortlist(feed, starts, ends, between, origin, destination, now, chance_fn)

    s_pts = [(s.lat, s.lon) for s in starts]
    walk1 = router.minutes([origin], s_pts, "WALK")[0]
    bike = router.minutes(s_pts, e_pts, "BICYCLE")
    walk2 = [row[0] for row in router.minutes(e_pts, [destination], "WALK")]
    rated = _rate(feed, ends, bike, walk2, between, walk1, now, chance_fn)
    penalty = [LAST_BIKE_PENALTY_MIN if feed.status[s.station_id].bikes == 1 else 0.0 for s in starts]
    i, end = _best(rated, walk1, penalty)
    s_pt, e_pt = s_pts[i], (end.station.lat, end.station.lon)
    total = walk1[i] + end.ride + end.walk
    return {
        "route": [
            {"mode": "WALK", "minutes": round(walk1[i], 1), **router.leg(origin, s_pt, "WALK")},
            {"mode": "BICYCLE", "minutes": round(end.ride, 1), **router.leg(s_pt, e_pt, "BICYCLE")},
            {"mode": "WALK", "minutes": round(end.walk, 1), **router.leg(e_pt, destination, "WALK")},
        ],
        "start_dock": _dock_json(starts[i], feed, walk_minutes=round(walk1[i], 1)),
        "end_dock": _end_json(end, feed),
        "other_end_docks": [_end_json(e, feed) for e in rated[i] if e is not end],
        "total_minutes": round(total, 1),
        "expected_minutes": round(walk1[i] + end.expected, 1),
        "at_risk": all(e.est.chance < AT_RISK for e in rated[i]),
        "router": router.name,
        "feed_age_seconds": None if feed.updated_at is None else round(now - feed.updated_at),
    }


def _shortlist(feed, starts, ends, between, origin, destination, now, chance_fn,
               keep: int = SHORTLIST_STARTS) -> list[Station]:
    """The `keep` best starts by straight-line estimate (expected time to the best end)."""
    est = StraightLineRouter()
    s_pts, e_pts = [(s.lat, s.lon) for s in starts], [(e.lat, e.lon) for e in ends]
    walk1 = est.minutes([origin], s_pts, "WALK")[0]
    bike = est.minutes(s_pts, e_pts, "BICYCLE")
    walk2 = [row[0] for row in est.minutes(e_pts, [destination], "WALK")]
    rated = _rate(feed, ends, bike, walk2, between, walk1, now, chance_fn)
    score = [walk1[i] + (LAST_BIKE_PENALTY_MIN if feed.status[s.station_id].bikes == 1 else 0.0)
             + min(e.expected for e in rated[i]) for i, s in enumerate(starts)]
    order = sorted(range(len(starts)), key=lambda i: score[i])[:keep]
    return [starts[i] for i in sorted(order)]


def check_reroute(feed: LiveFeed, router, position: Point, station_id: str, destination: Point,
                  now: float | None = None, pretend_full: bool = False,
                  chance_fn: ChanceFn = model_v5.chances) -> dict:
    """Mid-ride check: keep heading to `station_id`, or switch to a dock with a lower expected time?

    pretend_full treats the rider's dock as full, so the test page can show a reroute on demand.
    """
    now = now or time.time()
    current = feed.stations.get(station_id)
    st = feed.status.get(station_id)
    if current is None or st is None:
        forced = "Your dock is not reporting right now."
    elif not st.is_returning:
        forced = "Your dock stopped accepting returns."
    elif pretend_full:
        forced = "Your dock just filled up."
    else:
        forced = None

    ends = [e for e in _nearest(feed, destination, lambda s: s.is_returning, END_CANDIDATES)
            if e.station_id != station_id]
    if forced is None:
        ends = [current] + ends
    if not ends:
        return {"reroute": False, "station_id": station_id, "docks_now": None if st is None else st.docks,
                "warning": (forced or "") + " No other dock nearby yet; keep going."}
    pts = [(e.lat, e.lon) for e in ends]
    ride = router.minutes([position], pts, "BICYCLE")[0]
    walk = [row[0] for row in router.minutes(pts, [destination], "WALK")]
    rated = _rate(feed, ends, [ride], walk, _between(ends), [0.0], now, chance_fn)[0]

    keep = {"reroute": False, "station_id": station_id, "docks_now": None if st is None else st.docks}
    if forced is None:
        cur = rated[0]
        keep.update(eta_minutes=round(cur.ride, 1), predicted_docks_on_arrival=round(cur.est.predicted, 1),
                    chance_open=round(cur.est.chance * 20) * 5, chance_label=model_v5.label(cur.est.chance),
                    expected_minutes=round(cur.expected, 1))
        others = rated[1:]
        if not others:
            return keep
        new = min(others, key=lambda e: e.expected)
        saving = cur.expected - new.expected
        if saving <= 0 or (saving < REROUTE_MARGIN_MIN and cur.est.chance >= AT_RISK):
            return keep
        reason = (f"Your dock has a {model_v5.label(cur.est.chance)} chance of room. "
                  f"{new.station.name} is about {saving:.1f} min faster on average.")
    else:
        new = min(rated, key=lambda e: e.expected)
        reason = forced

    return {
        "reroute": True,
        "reason": reason,
        "new_end_dock": _end_json(new, feed),
        "previous": keep,
        "route": [
            {"mode": "BICYCLE", "minutes": round(new.ride, 1),
             **router.leg(position, (new.station.lat, new.station.lon), "BICYCLE")},
            {"mode": "WALK", "minutes": round(new.walk, 1),
             **router.leg((new.station.lat, new.station.lon), destination, "WALK")},
        ],
    }


def end_route(feed: LiveFeed, router, start: Point, station_id: str, destination: Point) -> dict:
    """Bike and walk legs when the rider picks a different drop-off dock from the plan's list."""
    dock = feed.stations.get(station_id)
    if dock is None or station_id not in feed.status:
        return {"error": "That dock isn't reporting right now."}
    pt = (dock.lat, dock.lon)
    bike = router.minutes([start], [pt], "BICYCLE")[0][0]
    walk = router.minutes([pt], [destination], "WALK")[0][0]
    return {"route": [
        {"mode": "BICYCLE", "minutes": round(bike, 1), **router.leg(start, pt, "BICYCLE")},
        {"mode": "WALK", "minutes": round(walk, 1), **router.leg(pt, destination, "WALK")},
    ]}
