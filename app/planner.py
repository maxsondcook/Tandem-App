"""Pick the start dock, the end dock, and decide when to reroute.

A trip is scored as a whole:

    walk (rider -> start dock) + bike (start dock -> end dock) + walk (end dock -> destination)

  * start docks: the CANDIDATES nearest the rider that have a bike to rent
  * end docks:   the CANDIDATES nearest the destination that accept returns and are
                 predicted to still have LOW_DOCKS+ open docks when the rider gets there
  * score = total minutes + a small penalty for docks that are nearly empty / nearly full

Rerouting: while riding, the end dock is rechecked. The rider is only moved when the
current dock is at risk (full now, or predicted under LOW_DOCKS on arrival), so the
suggestion doesn't flip back and forth between two similar docks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from app.live import LiveFeed, Station
from app.model import LOW_DOCKS, MINUTES_AHEAD, minutes_after_4pm, predict_docks
from app.routing import Point, StraightLineRouter, meters_between

CANDIDATES = 5
TIGHT_DOCKS = 5          # below this many predicted open docks, add a penalty
TIGHT_PENALTY_MIN = 0.5  # minutes added per missing dock under TIGHT_DOCKS
LAST_BIKE_PENALTY_MIN = 1.0
SHORTLIST_PAIRS = 3      # best pairs (by free estimate) sent to Google for real times


def predicted_docks_on_arrival(feed: LiveFeed, station: Station, minutes: float, now: float) -> float:
    """Model v1 predicts 30 minutes ahead; scale that change to the rider's arrival time.

    Arrivals sooner than 30 minutes get a proportional share of the predicted change;
    later ones use the 30-minute prediction (the model wasn't trained further out).
    """
    from datetime import datetime, timezone

    st = feed.status[station.station_id]
    pred30 = predict_docks(st.docks, feed.docks_change(station.station_id, 15, now), station.capacity,
                           minutes_after_4pm(datetime.fromtimestamp(now, timezone.utc)))
    share = min(max(minutes, 0.0), MINUTES_AHEAD) / MINUTES_AHEAD
    return max(0.0, min(st.docks + (pred30 - st.docks) * share, float(station.capacity)))


def _nearest(feed: LiveFeed, point: Point, ok, k: int = CANDIDATES) -> list[Station]:
    found = [s for sid, s in feed.stations.items() if sid in feed.status and ok(feed.status[sid])]
    found.sort(key=lambda s: meters_between(point, (s.lat, s.lon)))
    return found[:k]


def _dock_json(s: Station, feed: LiveFeed, **extra) -> dict:
    st = feed.status[s.station_id]
    return {"station_id": s.station_id, "name": s.name, "lat": s.lat, "lon": s.lon,
            "bikes": st.bikes, "ebikes": st.ebikes, "docks": st.docks, "capacity": s.capacity, **extra}


@dataclass
class _End:
    station: Station
    bike_min: float
    walk_min: float
    predicted: float

    @property
    def penalty(self) -> float:
        return max(0.0, TIGHT_DOCKS - self.predicted) * TIGHT_PENALTY_MIN


def _best_end(feed: LiveFeed, router, origin: Point, destination: Point, minutes_before_bike: float,
              now: float) -> list[_End]:
    """End docks near the destination, ranked, for a ride starting at `origin`."""
    ends = _nearest(feed, destination, lambda st: st.is_returning and st.docks > 0)
    if not ends:
        return []
    pts = [(e.lat, e.lon) for e in ends]
    bike = router.minutes([origin], pts, "BICYCLE")[0]
    walk = [row[0] for row in router.minutes(pts, [destination], "WALK")]
    out = [_End(e, bike[i], walk[i],
                predicted_docks_on_arrival(feed, e, minutes_before_bike + bike[i], now))
           for i, e in enumerate(ends)]
    out.sort(key=lambda c: (c.predicted < LOW_DOCKS, c.bike_min + c.walk_min + c.penalty))
    return out


def _best_pair(feed, starts, ends, walk1, bike, walk2, now):
    """((at_risk, score), i, j, predicted_docks, total_minutes) for the best start/end pair."""
    best = None
    for i, s in enumerate(starts):
        last_bike = LAST_BIKE_PENALTY_MIN if feed.status[s.station_id].bikes == 1 else 0.0
        for j, e in enumerate(ends):
            arrive = walk1[i] + bike[i][j]
            predicted = predicted_docks_on_arrival(feed, e, arrive, now)
            total = walk1[i] + bike[i][j] + walk2[j]
            score = total + last_bike + max(0.0, TIGHT_DOCKS - predicted) * TIGHT_PENALTY_MIN
            key = (predicted < LOW_DOCKS, score)       # safe docks always beat risky ones
            if best is None or key < best[0]:
                best = (key, i, j, predicted, total)
    return best


def _shortlist(feed, starts, ends, origin, destination, now, pairs: int = SHORTLIST_PAIRS):
    """The starts and ends that appear in the `pairs` best pairs by straight-line estimate."""
    est = StraightLineRouter()
    s_pts = [(s.lat, s.lon) for s in starts]
    e_pts = [(e.lat, e.lon) for e in ends]
    walk1 = est.minutes([origin], s_pts, "WALK")[0]
    bike = est.minutes(s_pts, e_pts, "BICYCLE")
    walk2 = [row[0] for row in est.minutes(e_pts, [destination], "WALK")]
    ranked = []
    for i in range(len(starts)):
        for j in range(len(ends)):
            predicted = predicted_docks_on_arrival(feed, ends[j], walk1[i] + bike[i][j], now)
            score = walk1[i] + bike[i][j] + walk2[j] + max(0.0, TIGHT_DOCKS - predicted) * TIGHT_PENALTY_MIN
            ranked.append(((predicted < LOW_DOCKS, score), i, j))
    ranked.sort()
    keep_s = sorted({i for _, i, _ in ranked[:pairs]})
    keep_e = sorted({j for _, _, j in ranked[:pairs]})
    return [starts[i] for i in keep_s], [ends[j] for j in keep_e]


def plan_trip(feed: LiveFeed, router, origin: Point, destination: Point, now: float | None = None) -> dict:
    now = now or time.time()
    starts = _nearest(feed, origin, lambda st: st.is_renting and st.bikes > 0)
    ends = _nearest(feed, destination, lambda st: st.is_returning and st.docks > 0)
    if not starts:
        return {"error": "No dock with a bike near your starting point right now."}
    if not ends:
        return {"error": "No dock with open spots near your destination right now."}

    # Shortlist with free straight-line estimates, then ask the real router (Google) only about
    # the best few pairs. Keeps Google usage to ~15 matrix elements per trip instead of ~35.
    starts, ends = _shortlist(feed, starts, ends, origin, destination, now)

    s_pts = [(s.lat, s.lon) for s in starts]
    e_pts = [(e.lat, e.lon) for e in ends]
    walk1 = router.minutes([origin], s_pts, "WALK")[0]
    bike = router.minutes(s_pts, e_pts, "BICYCLE")
    walk2 = [row[0] for row in router.minutes(e_pts, [destination], "WALK")]

    best = _best_pair(feed, starts, ends, walk1, bike, walk2, now)
    (risky, _), i, j, predicted, total = best
    s_pt, e_pt = s_pts[i], e_pts[j]
    return {
        "route": [
            {"mode": "WALK", "minutes": round(walk1[i], 1), **router.leg(origin, s_pt, "WALK")},
            {"mode": "BICYCLE", "minutes": round(bike[i][j], 1), **router.leg(s_pt, e_pt, "BICYCLE")},
            {"mode": "WALK", "minutes": round(walk2[j], 1), **router.leg(e_pt, destination, "WALK")},
        ],
        "start_dock": _dock_json(starts[i], feed, walk_minutes=round(walk1[i], 1)),
        "end_dock": _dock_json(ends[j], feed, bike_minutes=round(bike[i][j], 1),
                               walk_minutes=round(walk2[j], 1),
                               predicted_docks_on_arrival=round(predicted, 1)),
        "total_minutes": round(total, 1),
        "at_risk": risky,
        "router": router.name,
        "feed_age_seconds": None if feed.updated_at is None else round(now - feed.updated_at),
    }


def check_reroute(feed: LiveFeed, router, position: Point, station_id: str, destination: Point,
                  now: float | None = None, pretend_full: bool = False) -> dict:
    """Mid-ride check: keep heading to `station_id`, or switch to a better end dock?

    pretend_full treats the rider's dock as full, so the test page can show a reroute on demand.
    """
    now = now or time.time()
    current = feed.stations.get(station_id)
    st = feed.status.get(station_id)

    if current is None or st is None:
        reason, eta, predicted = "Your dock is not reporting right now.", None, 0.0
    else:
        eta = router.minutes([position], [(current.lat, current.lon)], "BICYCLE")[0][0]
        predicted = predicted_docks_on_arrival(feed, current, eta, now)
        if not st.is_returning:
            reason = "Your dock stopped accepting returns."
        elif st.docks == 0 or pretend_full:
            reason = "Your dock just filled up."
        elif predicted < LOW_DOCKS:
            reason = f"Your dock is predicted to have {predicted:.1f} open docks when you arrive."
        else:
            reason = None

    keep = {"reroute": False, "station_id": station_id,
            "eta_minutes": None if eta is None else round(eta, 1),
            "docks_now": None if st is None else st.docks,
            "predicted_docks_on_arrival": round(predicted, 1)}
    if reason is None:
        return keep

    options = [c for c in _best_end(feed, router, position, destination, 0.0, now)
               if c.station.station_id != station_id]
    if not options:
        return {**keep, "warning": reason + " No better dock nearby yet; keep going."}
    new = options[0]
    return {
        "reroute": True,
        "reason": reason,
        "new_end_dock": _dock_json(new.station, feed, bike_minutes=round(new.bike_min, 1),
                                   walk_minutes=round(new.walk_min, 1),
                                   predicted_docks_on_arrival=round(new.predicted, 1)),
        "previous": keep,
        "route": [
            {"mode": "BICYCLE", "minutes": round(new.bike_min, 1),
             **router.leg(position, (new.station.lat, new.station.lon), "BICYCLE")},
            {"mode": "WALK", "minutes": round(new.walk_min, 1),
             **router.leg((new.station.lat, new.station.lon), destination, "WALK")},
        ],
    }
