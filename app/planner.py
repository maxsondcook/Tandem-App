"""Pick the start dock, the end dock, and decide when to reroute (model v5).

End docks are compared by EXPECTED trip time (the user's idea, adopted 2026-12-03 after the replay on
October's real trips beat every simpler rule):

    expected = ride there + walk to destination + (1 - chance open) x extra time if it is full
    extra    = ride on to the best other candidate + change in walking + (1 - its chance) x 3 minutes

  * end candidates: the END_CANDIDATES docks nearest the destination that accept returns
  * chance open:   app/model_v5.py (trees + the % table), at the minute the rider would get there
  * start docks:   the START_CANDIDATES nearest the rider with a bike, also by expected time (user,
                   2026-12-04), with the bike model's % that a bike is still there when they walk up:
                   walk there + (1 - chance of a bike) x extra time if it is empty
                   extra = walk on to the best other start + change in ride time + (1 - its chance) x 3
                   A pair (start, end) scores its start's expected time + the end's expected time.
  * just walk:     one more walking time, origin to destination. Offered when it is within
                   JUST_WALK_MARGIN_MIN of the bike plan's expected time; suggested when it is faster.
  * times: Google (or the straight-line estimate) for the legs a rider takes; rides between
           candidate end docks always use the free estimate

Near-ties (user, 2026-12-04): options whose expected times are within TIE_MINUTES of the best count as
tied; among those the higher % wins (to the nearest 5%, as shown), then the shorter walk, because a
rider on a bike wants to walk as little as possible. So a sure dock beats a 25% one that saves 6 seconds
on average.

Rerouting keeps the rider on the dock they are riding to (user, 2026-12-05: a rider who picks a sure
dock over a faster, less sure one must not be moved back for time alone). They are moved only when
  * their dock stops taking bikes, stops reporting, or fills up -> the best other dock;
  * their dock's % drops under AT_RISK -> the best other dock that is faster on average AND shows a
    higher % (user, 2026-12-05: never 0% -> 0% to save seconds);
  * another dock is at least REROUTE_MARGIN_MIN faster on average AND its % (to the nearest 5%, as
    shown) is at least theirs -> the best such dock.
The margin keeps the suggestion from flipping between two docks that are equally sure.

Plan ahead (A20): a rider can plan a trip they will start up to MAX_LEAVE_IN_MIN minutes from now. Every
% then counts from the moment they would reach the dock if they left that much later; the docks' counts
and trends are still the ones in the feed now, which is all the model ever uses. Later than an hour out
the model has nothing to go on, so the planner doesn't offer it.

Very low docks (user, 2026-12-05: warn only when the dock is very low and there is no other option, tell
the rider before the ride if possible, always try to give alternatives). "Very low" is under VERY_LOW.
  * plan: when every nearby drop-off dock is very low, look further out (SURE_SEARCH_DOCKS docks, at most
    SURE_MAX_WALK_MIN on foot to the destination) for the nearest dock at AT_RISK or more, and return it
    as `sure_end_dock`, a choice next to the plan's own pick (which still follows expected time).
  * mid-ride: when the rider's dock is very low and no dock is faster on average, move them to that
    surer dock by itself, like any reroute (user, 2026-12-05: a rider on a bike can't tap the phone).
    Only when there is none: a warning.
"Under" a line always means under it as the rider sees it (the % to the nearest 5): 48% shows 50%, so
it is not under 50% (found by the rule tests, 2026-12-05).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from typing import Callable

from app import model_v5, nearby, parking
from app.live import LiveFeed, Station
from app.routing import Point, StraightLineRouter, meters_between

START_CANDIDATES = 5
END_CANDIDATES = 3
SECOND_FULL_MINUTES = 3.0    # the backup's own risk, as in the model repo's replay
TIE_MINUTES = 0.5            # expected times this close count as tied (user, 2026-12-04)
JUST_WALK_MARGIN_MIN = 2.0   # show "just walk" when walking is at most this much slower (user, 2026-12-04)
SHORTLIST_STARTS = 2         # start docks sent to Google (each with the END_CANDIDATES ends)
REROUTE_MARGIN_MIN = 0.5     # move the rider only for at least this many expected minutes
AT_RISK = 0.5                # every candidate under this chance -> warn the rider
VERY_LOW = 0.25              # a dock under this chance -> look further out for a surer one (user, 2026-12-05)
SURE_SEARCH_DOCKS = 10       # how many docks nearest the destination that search looks at
SURE_MAX_WALK_MIN = 15.0     # ...and the longest walk from such a dock to the destination
MAX_LEAVE_IN_MIN = 30        # plan ahead: leave up to this many minutes from now. The model is trained
                             # 5-60 minutes ahead, so this keeps most drop-off times inside that range

# Citi Bike classic-bike ride time and overage, from citibikenyc.com/pricing (read 2026-12-05).
# No hard cutoff: every minute past the included time is charged. Single ride and day pass share 30 min.
PASS_INCLUDED_MIN, PASS_PER_MIN = 30, 0.41       # single ride ($4.99) and day pass ($25)
MEMBER_INCLUDED_MIN, MEMBER_PER_MIN = 45, 0.27   # annual member ($239/yr)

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


def rank(expected: list[float], chance: list[float], walk: list[float],
         tie: float = TIE_MINUTES) -> list[int]:
    """Indices, best first: lowest expected time, but options within `tie` minutes of the best left are
    tied, and among them the higher % (nearest 5%) wins, then the shorter walk, then expected time."""
    left, order = list(range(len(expected))), []
    while left:
        best = min(expected[i] for i in left)
        tied = [i for i in left if expected[i] <= best + tie]
        pick = min(tied, key=lambda i: (-round(chance[i] * 20), walk[i], expected[i]))
        order.append(pick)
        left.remove(pick)
    return order


def _nearest(feed: LiveFeed, point: Point, ok, k: int, exclude=frozenset()) -> list[Station]:
    found = [s for sid, s in feed.stations.items()
             if sid in feed.status and sid not in exclude and ok(feed.status[sid])]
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


@dataclass
class _Starts:
    """Every start candidate's bike estimate, and each (start, end) pair's expected start time."""
    est: list
    cost: list[list[float]]           # [start][end]: walk + (1 - chance) x extra
    backup: list[list[int | None]]    # [start][end]: the start to walk on to if it's empty


def _rate_starts(feed, starts, walk: list[float], ends, now, bike_fn) -> _Starts:
    """Expected time to get a bike, for each start and each end (rides compared by the free estimate)."""
    s_pts, e_pts = [(s.lat, s.lon) for s in starts], [(e.lat, e.lon) for e in ends]
    line = StraightLineRouter()
    between, ride = line.minutes(s_pts, s_pts, "WALK"), line.minutes(s_pts, e_pts, "BICYCLE")
    est = bike_fn(feed, starts, walk, now)
    cost, backup = [], []
    for i in range(len(starts)):
        c_row, b_row = [], []
        for e in range(len(ends)):
            best, at = SECOND_FULL_MINUTES, None
            for j in range(len(starts)):
                if j == i:
                    continue
                extra = between[i][j] + ride[j][e] - ride[i][e] + (1 - est[j].chance) * SECOND_FULL_MINUTES
                if at is None or extra < best:
                    best, at = extra, j
            same = starts[i].station_id == ends[e].station_id      # no 0-minute ride to the same dock
            c_row.append(math.inf if same else walk[i] + (1 - est[i].chance) * best)
            b_row.append(at)
        cost.append(c_row)
        backup.append(b_row)
    return _Starts(est, cost, backup)


def _dock_json(s: Station, feed: LiveFeed, **extra) -> dict:
    st = feed.status[s.station_id]
    unlock = ({"ios": s.unlock_ios, "android": s.unlock_android}
              if s.unlock_ios or s.unlock_android else None)
    return {"station_id": s.station_id, "name": s.name, "lat": s.lat, "lon": s.lon,
            "bikes": st.bikes, "ebikes": st.ebikes, "docks": st.docks, "capacity": s.capacity,
            "docks_disabled": st.docks_disabled, "bikes_disabled": st.bikes_disabled, "unlock": unlock, **extra}


def ride_fee(bike_minutes: float) -> dict | None:
    """Extra Citi Bike charge for a classic-bike leg longer than the included time, or None.

    Uses the minutes as shown to the rider (whole minutes), so "31 min" is 1 minute over. Rounds like the
    page does (bike_minutes to 0.1, then halves up), so the note and the "Bike N min" step always agree."""
    shown = math.floor(round(bike_minutes, 1) + 0.5)
    if shown <= PASS_INCLUDED_MIN:
        return None
    over_pass = shown - PASS_INCLUDED_MIN
    over_member = max(0, shown - MEMBER_INCLUDED_MIN)
    return {"bike_minutes": shown,
            "pass_included": PASS_INCLUDED_MIN, "pass_over_minutes": over_pass,
            "pass_extra": round(over_pass * PASS_PER_MIN, 2),
            "member_included": MEMBER_INCLUDED_MIN, "member_over_minutes": over_member,
            "member_extra": round(over_member * MEMBER_PER_MIN, 2)}


def _bike_leg(router, a: Point, b: Point, end: _End) -> tuple[dict, _End]:
    """The bike leg to `end`'s dock. With route options (app/route_options.py) the leg can come back with
    its own ride time (the chosen route's); the dock's ride, expected time and fee then follow it.
    The drop-off % stays the one for the estimated arrival (a few minutes either way barely moves it)."""
    leg = {"mode": "BICYCLE", "minutes": round(end.ride, 1), **router.leg(a, b, "BICYCLE")}
    ride = leg["minutes"]
    if ride != round(end.ride, 1):
        end = replace(end, ride=ride, expected=end.expected + ride - end.ride)
    return leg, end


def _end_json(e: _End, feed: LiveFeed, now: float | None = None) -> dict:
    return _dock_json(
        e.station, feed, bike_minutes=round(e.ride, 1), walk_minutes=round(e.walk, 1),
        ride_fee=ride_fee(e.ride),
        predicted_docks_on_arrival=round(e.est.predicted, 1),
        chance_open=round(e.est.chance * 20) * 5, chance_label=model_v5.label(e.est.chance),
        docks_range=[round(e.est.low), round(e.est.high)], expected_minutes=round(e.expected, 1),
        backup=None if e.backup is None else {"station_id": e.backup.station_id, "name": e.backup.name},
        area_trend=nearby.area_trend(feed, e.station, "docks", now))


def _start_json(starts, i: int, e: int, rs: _Starts, walk: list[float], feed: LiveFeed,
                now: float | None = None) -> dict:
    est, b = rs.est[i], rs.backup[i][e]
    shown = dict(predicted_bikes_on_arrival=round(est.predicted, 1),
                 chance_bike=round(est.chance * 20) * 5, chance_label=model_v5.label(est.chance),
                 bikes_range=[round(est.low), round(est.high)]) if est.modelled else {}
    return _dock_json(
        starts[i], feed, walk_minutes=round(walk[i], 1), expected_minutes=round(rs.cost[i][e], 1), **shown,
        backup=None if b is None else {"station_id": starts[b].station_id, "name": starts[b].name},
        area_trend=nearby.area_trend(feed, starts[i], "bikes", now))


def _best(rated: list[list[_End]], rs: _Starts, rows: list[int], walk1: list[float],
          only_end: int | None = None) -> tuple[int, int]:
    """(row in `rated`, end index): lowest start + end expected time, near-ties by `rank`. The pair's %
    is the chance both go as planned (a bike, then room); its walk is both walks. rows[r] = start index.
    only_end: score only pairs ending at this end index (the drop-off the rider picked)."""
    pairs = [(r, e) for r in range(len(rated)) for e in range(len(rated[r]))
             if only_end is None or e == only_end]
    exp = [rs.cost[rows[r]][e] + rated[r][e].expected for r, e in pairs]
    chance = [rs.est[rows[r]].chance * rated[r][e].est.chance for r, e in pairs]
    walk = [walk1[r] + rated[r][e].walk for r, e in pairs]
    return pairs[rank(exp, chance, walk)[0]]


def _shown(chance: float) -> int:
    """The % as the rider sees it, to the nearest 5 (in 5% steps)."""
    return round(chance * 20)


def _under(chance: float, line: float) -> bool:
    """Under a line (AT_RISK, VERY_LOW) as the rider sees it: 48% shows 50%, so it is not under 50%."""
    return _shown(chance) < _shown(line)


def _ranked(ends: list[_End]) -> list[_End]:
    order = rank([e.expected for e in ends], [e.est.chance for e in ends], [e.walk for e in ends])
    return [ends[i] for i in order]


def _sure_dock(feed: LiveFeed, router, here: Point, destination: Point, skip, before: float, now,
               chance_fn: ChanceFn) -> _End | None:
    """The dock nearest the destination (fewest minutes on foot) that is AT_RISK or surer, from the
    SURE_SEARCH_DOCKS nearest, walk at most SURE_MAX_WALK_MIN, none in `skip`. Candidates are compared with
    the free estimate; only the chosen one goes to `router` (2 elements). before: minutes until `here`."""
    found = [s for s in _nearest(feed, destination, lambda st: st.is_returning, SURE_SEARCH_DOCKS)
             if s.station_id not in skip]
    if not found:
        return None
    line, pts = StraightLineRouter(), [(s.lat, s.lon) for s in found]
    walk = [row[0] for row in line.minutes(pts, [destination], "WALK")]
    ride = line.minutes([here], pts, "BICYCLE")[0]
    near = [i for i in range(len(found)) if walk[i] <= SURE_MAX_WALK_MIN]
    if not near:
        return None
    est = chance_fn(feed, [found[i] for i in near], [before + ride[i] for i in near], now)
    ok = sorted((walk[i], k) for k, i in enumerate(near) if not _under(est[k].chance, AT_RISK))
    if not ok:
        return None
    k = ok[0][1]
    dock = found[near[k]]
    pt = (dock.lat, dock.lon)
    bike = router.minutes([here], [pt], "BICYCLE")[0][0]
    foot = router.minutes([pt], [destination], "WALK")[0][0]
    return _End(dock, bike, foot, est[k], bike + foot + (1 - est[k].chance) * SECOND_FULL_MINUTES, None)


def plan_trip(feed: LiveFeed, router, origin: Point, destination: Point, now: float | None = None,
              chance_fn: ChanceFn = model_v5.chances, bike_fn: ChanceFn = model_v5.bike_chances,
              exclude=frozenset(), start_id: str | None = None, end_id: str | None = None,
              leave_in: float = 0.0) -> dict:
    """exclude: station ids the rider reported (no bike / full) this ride; never picked again.
    start_id: score only this pick-up dock (the one the rider is walking to); the others stay backups.
    end_id: keep this drop-off dock (the one the rider picked), if it still takes bikes; the others
    stay backups. Ignored when it is reported, missing or not taking returns.
    leave_in: minutes from now the rider will set off (plan ahead); every % is for that later trip."""
    now = now or time.time()
    if leave_in:
        chance_fn, bike_fn = _later(chance_fn, leave_in), _later(bike_fn, leave_in)
    starts = _nearest(feed, origin, lambda st: st.is_renting and st.bikes > 0, START_CANDIDATES, exclude)
    if start_id is not None and start_id not in [s.station_id for s in starts]:
        if start_id not in feed.stations:
            return {"error": "That pick-up dock is not reporting right now."}
        starts = [feed.stations[start_id]] + starts[:START_CANDIDATES - 1]
    ends = _nearest(feed, destination, lambda st: st.is_returning, END_CANDIDATES, exclude)
    keep_st = feed.status.get(end_id) if end_id is not None else None
    if (end_id is None or end_id in exclude or end_id not in feed.stations
            or keep_st is None or not keep_st.is_returning):
        end_id = None
    elif end_id not in [e.station_id for e in ends]:
        ends = [feed.stations[end_id]] + ends[:END_CANDIDATES - 1]
    if not starts:
        return {"error": "No dock with a bike near your starting point right now."}
    if not ends:
        return {"error": "No dock taking bikes near your destination right now."}
    between = _between(ends)
    e_pts = [(e.lat, e.lon) for e in ends]

    # Shortlist starts with free straight-line times, then ask the real router (Google) only about those:
    # SHORTLIST_STARTS x END_CANDIDATES rides + the walks, ~11 matrix elements per trip.
    short = _shortlist(feed, starts, ends, between, origin, destination, now, chance_fn, bike_fn)
    if start_id is not None:
        short = [[s.station_id for s in starts].index(start_id)]

    # Google (or the estimate) for the shortlisted starts' legs; every start stays a possible backup.
    s_pts = [(starts[i].lat, starts[i].lon) for i in short]
    walk1 = router.minutes([origin], s_pts, "WALK")[0]
    bike = router.minutes(s_pts, e_pts, "BICYCLE")
    walk2 = [row[0] for row in router.minutes(e_pts, [destination], "WALK")]
    walk_all = StraightLineRouter().minutes([origin], [(s.lat, s.lon) for s in starts], "WALK")[0]
    for r, i in enumerate(short):
        walk_all[i] = walk1[r]
    rs = _rate_starts(feed, starts, walk_all, ends, now, bike_fn)
    rated = _rate(feed, ends, bike, walk2, between, walk1, now, chance_fn)
    only_end = None if end_id is None else [x.station_id for x in ends].index(end_id)
    r, e = _best(rated, rs, short, walk1, only_end)
    if math.isinf(rs.cost[short[r]][e] + rated[r][e].expected):
        return {"error": "The only dock nearby is the same at both ends; this trip is a walk."}
    i, end = short[r], rated[r][e]
    s_pt, e_pt = s_pts[r], (end.station.lat, end.station.lon)
    bike_leg, end = _bike_leg(router, s_pt, e_pt, end)
    total = walk1[r] + end.ride + end.walk
    expected = rs.cost[i][e] + end.expected
    walk_only = router.minutes([origin], [destination], "WALK")[0][0]
    sure = None
    if all(_under(x.est.chance, VERY_LOW) for x in rated[r]):
        sure = _sure_dock(feed, router, s_pt, destination, set(exclude) | {x.station_id for x in ends},
                          walk1[r], now, chance_fn)
    return {
        "route": [
            {"mode": "WALK", "minutes": round(walk1[r], 1), **router.leg(origin, s_pt, "WALK")},
            bike_leg,
            {"mode": "WALK", "minutes": round(end.walk, 1), **router.leg(e_pt, destination, "WALK")},
        ],
        "start_dock": _start_json(starts, i, e, rs, walk_all, feed, now),
        "end_dock": _end_json(end, feed, now),
        # Best first, without the chosen dock. By station id: _bike_leg may have replaced `end` with a copy
        # carrying the chosen route's ride time, and then an identity check let it through twice.
        "other_end_docks": [_end_json(x, feed, now) for x in _ranked(rated[r])
                            if x.station.station_id != end.station.station_id],
        "total_minutes": round(total, 1),
        "expected_minutes": round(expected, 1),
        "at_risk": all(_under(x.est.chance, AT_RISK) for x in rated[r]),
        "sure_end_dock": None if sure is None else _end_json(sure, feed, now),   # every nearby dock very low
        "start_at_risk": _under(rs.est[i].chance, AT_RISK),
        "just_walk": just_walk(walk_only, expected),
        "router": router.name,
        "feed_age_seconds": None if feed.updated_at is None else round(now - feed.updated_at),
        "leave_in_minutes": leave_in,
    }


def _later(fn: ChanceFn, lead: float) -> ChanceFn:
    """The same estimate for a rider who sets off `lead` minutes from now."""
    def later(feed, stations, minutes, now):
        return fn(feed, stations, [lead + m for m in minutes], now)
    return later


def just_walk(walk_minutes: float, expected_minutes: float) -> dict | None:
    """Offer walking when it is within JUST_WALK_MARGIN_MIN of the bike plan; suggest it when faster."""
    if walk_minutes > expected_minutes + JUST_WALK_MARGIN_MIN:
        return None
    return {"minutes": round(walk_minutes, 1), "suggested": walk_minutes < expected_minutes,
            "minutes_vs_bike": round(walk_minutes - expected_minutes, 1)}


def _shortlist(feed, starts, ends, between, origin, destination, now, chance_fn, bike_fn,
               keep: int = SHORTLIST_STARTS) -> list[int]:
    """Indices of the `keep` best starts by straight-line estimate (start + best end expected time)."""
    est = StraightLineRouter()
    s_pts, e_pts = [(s.lat, s.lon) for s in starts], [(e.lat, e.lon) for e in ends]
    walk1 = est.minutes([origin], s_pts, "WALK")[0]
    bike = est.minutes(s_pts, e_pts, "BICYCLE")
    walk2 = [row[0] for row in est.minutes(e_pts, [destination], "WALK")]
    rs = _rate_starts(feed, starts, walk1, ends, now, bike_fn)
    rated = _rate(feed, ends, bike, walk2, between, walk1, now, chance_fn)
    score = [min(rs.cost[i][e] + rated[i][e].expected for e in range(len(ends))) for i in range(len(starts))]
    return sorted(sorted(range(len(starts)), key=lambda i: score[i])[:keep])


def check_reroute(feed: LiveFeed, router, position: Point, station_id: str, destination: Point,
                  now: float | None = None, pretend_full: bool = False,
                  chance_fn: ChanceFn = model_v5.chances, dock_full: bool = False,
                  exclude=frozenset()) -> dict:
    """Mid-ride check: keep heading to `station_id`, or switch to a dock with a lower expected time?

    dock_full: the rider is at the dock and tapped "Dock is full" -> reroute now, whatever the feed says.
    pretend_full: the same, from the test page's "Pretend my dock filled up" button.
    exclude: docks the rider reported earlier this ride; never offered again.
    """
    now = now or time.time()
    current = feed.stations.get(station_id)
    st = feed.status.get(station_id)
    if current is None or st is None:
        forced = "Your dock is not reporting right now."
    elif dock_full or station_id in exclude:
        forced = f"{current.name} is full."
    elif not st.is_returning:
        forced = "Your dock stopped accepting returns."
    elif pretend_full:
        forced = "Your dock just filled up."
    else:
        forced = None

    ends = [e for e in _nearest(feed, destination, lambda s: s.is_returning, END_CANDIDATES, exclude)
            if e.station_id != station_id]
    if forced is None:
        ends = [current] + ends
    if not ends:
        return {"reroute": False, "station_id": station_id, "docks_now": None if st is None else st.docks,
                "warning": (forced or "") + " No other dock nearby yet; keep going."}
    pts = [(e.lat, e.lon) for e in ends]
    # Docks are compared with the free estimate first: a check that keeps the dock costs no Google call.
    line = StraightLineRouter()

    def rate_with(r) -> list[_End]:
        ride = r.minutes([position], pts, "BICYCLE")[0]
        walk = [row[0] for row in r.minutes(pts, [destination], "WALK")]
        return _rate(feed, ends, [ride], walk, _between(ends), [0.0], now, chance_fn)[0]

    def better_than(cur: _End, rated: list[_End]) -> list[_End]:
        mine = _shown(cur.est.chance)
        if _under(cur.est.chance, AT_RISK):
            return [o for o in rated[1:] if o.expected < cur.expected and _shown(o.est.chance) > mine]
        return [o for o in rated[1:]
                if cur.expected - o.expected >= REROUTE_MARGIN_MIN and _shown(o.est.chance) >= mine]

    rated = rate_with(line)
    keep = {"reroute": False, "station_id": station_id, "docks_now": None if st is None else st.docks}
    if forced is None:
        cur = rated[0]
        better = better_than(cur, rated)
        if better:
            # Before moving the rider, confirm with real travel times (Google). The estimate's errors cancel
            # only for docks in the same direction, and a switch can be for as little as half a minute: a
            # rider was moved "2.0 min faster" between two 100% docks right after setting off (2026-12-15).
            rated = rate_with(router)
            cur = rated[0]
            better = better_than(cur, rated)
        keep.update(eta_minutes=round(cur.ride, 1), predicted_docks_on_arrival=round(cur.est.predicted, 1),
                    chance_open=round(cur.est.chance * 20) * 5, chance_label=model_v5.label(cur.est.chance),
                    expected_minutes=round(cur.expected, 1))
        if not better and _under(cur.est.chance, VERY_LOW):
            skip = set(exclude) | {o.station.station_id for o in rated}
            sure = _sure_dock(feed, line, position, destination, skip, 0.0, now, chance_fn)
            if sure is None:
                return {**keep, "warning": f"Your dock dropped to a {model_v5.label(cur.est.chance)} chance of "
                                           f"room. No other dock nearby; keep going."}
            more = round(sure.walk - cur.walk)
            walking = f"{more} min more walking" if more >= 1 else f"{mins_text(sure.walk)} walk"
            reason = (f"{current.name} dropped to a {model_v5.label(cur.est.chance)} chance of room. "
                      f"{sure.station.name}: {model_v5.label(sure.est.chance)}, {walking}.")
            return {"reroute": True, **_reroute_json(sure, reason, feed, router, position, destination),
                    "previous": keep}
        if not better:
            return keep
        new = _ranked(better)[0]
        saving = cur.expected - new.expected
        if _under(cur.est.chance, AT_RISK):
            reason = (f"Your dock dropped to a {model_v5.label(cur.est.chance)} chance of room. "
                      f"{new.station.name} has {model_v5.label(new.est.chance)}.")
        else:
            reason = (f"{new.station.name} is now {model_v5.label(new.est.chance)} and about "
                      f"{saving:.1f} min faster.")
    else:
        # Full, closed or not reporting: the nearby dock that adds the least expected time, whatever its %
        # (user, 2026-12-05: no 50% line here; expected time already counts the chance it is full too).
        new = _ranked(rated)[0]
        reason = forced

    return {"reroute": True, **_reroute_json(new, reason, feed, router, position, destination), "previous": keep}


def _reroute_json(new: _End, reason: str, feed: LiveFeed, router, position: Point, destination: Point) -> dict:
    """A new drop-off dock with its bike and walk legs (the body of a reroute)."""
    pt = (new.station.lat, new.station.lon)
    walk = router.minutes([pt], [destination], "WALK")[0][0]
    new = replace(new, walk=walk, expected=new.expected + walk - new.walk)
    bike_leg, new = _bike_leg(router, position, pt, new)
    return {
        "reason": reason,
        "new_end_dock": _end_json(new, feed),
        "route": [
            bike_leg,
            {"mode": "WALK", "minutes": round(new.walk, 1), **router.leg(pt, destination, "WALK")},
        ],
    }


def reroute_start(feed: LiveFeed, router, position: Point, station_id: str, destination: Point,
                  exclude=frozenset(), now: float | None = None, chance_fn: ChanceFn = model_v5.chances,
                  bike_fn: ChanceFn = model_v5.bike_chances) -> dict:
    """The rider tapped "No bike" at `station_id`: plan again from where they stand, with that dock (and
    any reported earlier) left out. Picks a new pick-up dock and the best drop-off from it (user,
    2026-12-05: re-pick both). Returns {"reroute": True, "reason", "plan": <as plan_trip>} or a warning."""
    skip = frozenset(exclude) | {station_id}
    dock = feed.stations.get(station_id)
    name = dock.name if dock else "Your dock"
    plan = plan_trip(feed, router, position, destination, now, chance_fn, bike_fn, exclude=skip)
    if "error" in plan:
        return {"reroute": False, "station_id": station_id,
                "warning": f"No bike at {name}, and no other dock with a bike near you right now."}
    new = plan["start_dock"]
    reason = f"No bike at {name}. Go to {new['name']}: {new['bikes']} bikes now, {mins_text(new['walk_minutes'])} walk."
    return {"reroute": True, "reason": reason, "plan": plan}


START_LOCK_M = 100           # within this of the pick-up dock, the walking check never switches docks
DECLINE_COOLDOWN_S = 300     # after Google turns a time-only switch down, don't ask again for 5 minutes
_DECLINED: dict[tuple, float] = {}   # (pick-up, other pick-up, drop-off, destination) -> when turned down


def recheck_start(feed: LiveFeed, router, position: Point, station_id: str, destination: Point,
                  exclude=frozenset(), now: float | None = None, chance_fn: ChanceFn = model_v5.chances,
                  bike_fn: ChanceFn = model_v5.bike_chances, end_id: str | None = None) -> dict:
    """While the rider walks to `station_id`: keep it, or switch to a better pick-up dock? Same rule as
    the drop-off check (check_reroute): switch by itself only when the dock stops renting or shows 0
    bikes, its % drops under 50%, or another plan is at least REROUTE_MARGIN_MIN faster on average and
    its pick-up is at least as sure (nearest 5%).
    Never switches within START_LOCK_M of the dock; "No bike" at the dock covers that.
    end_id: the drop-off the rider is heading for (maybe picked by hand); every switch keeps it (user,
    2026-12-05), unless it stopped taking bikes.
    Runs every 30 s on the walk, so the comparison uses the free straight-line estimate. A switch for
    time alone is then confirmed with `router` (Google) for both plans, because the rider's plan came
    from Google and the two estimates can disagree by more than the margin (user, 2026-12-05: the check
    must not undo a plan seconds later over that). If Google says no, the same switch is not asked
    about again for DECLINE_COOLDOWN_S. Other switches ask `router` once, for the new plan."""
    now = now or time.time()
    dock, st = feed.stations.get(station_id), feed.status.get(station_id)
    keep = {"reroute": False, "station_id": station_id, "bikes_now": None if st is None else st.bikes}
    if dock is not None and meters_between(position, (dock.lat, dock.lon)) <= START_LOCK_M:
        return keep
    name = dock.name if dock else "Your pick-up dock"
    skip = frozenset(exclude) - {station_id}
    if dock is None or st is None:
        forced = f"{name} is not reporting right now."
    elif not st.is_renting:
        forced = f"{name} stopped renting bikes."
    elif st.bikes == 0:
        forced = f"{name}: 0 bikes now."
    else:
        forced = None

    line = StraightLineRouter()
    avoid = skip | {station_id} if forced else skip
    best = plan_trip(feed, line, position, destination, now, chance_fn, bike_fn, exclude=avoid, end_id=end_id)
    if "error" in best:
        return {**keep, "warning": f"{forced} No other dock with a bike near you right now."} if forced else keep
    new = best["start_dock"]
    if forced is None:
        if new["station_id"] == station_id:
            return {**keep, "chance_bike": new.get("chance_bike")}
        cur = plan_trip(feed, line, position, destination, now, chance_fn, bike_fn, exclude=skip,
                        start_id=station_id, end_id=end_id)
        if "error" in cur:
            return keep
        mine = cur["start_dock"].get("chance_bike", 100)
        theirs = new.get("chance_bike", 100)
        keep["chance_bike"] = cur["start_dock"].get("chance_bike")
        faster = cur["expected_minutes"] - best["expected_minutes"]
        if mine < AT_RISK * 100:
            switch = faster > 0
        else:
            switch = faster >= REROUTE_MARGIN_MIN and theirs >= mine
        if not switch:
            return keep
        if mine < AT_RISK * 100:
            forced = f"{name}: {mine}% chance of a bike."
        else:
            return _confirm_time_switch(feed, router, position, destination, now, chance_fn, bike_fn,
                                        station_id, skip, avoid, end_id, new["station_id"], keep)
    plan = _real_plan(feed, router, position, destination, now, chance_fn, bike_fn, avoid, best, end_id)
    new = plan["start_dock"]
    sure = f"{new['chance_bike']}%" if "chance_bike" in new else f"{new['bikes']} bikes now"
    return {"reroute": True, "plan": plan,
            "reason": f"{forced} Go to {new['name']} instead: {sure}, {mins_text(new['walk_minutes'])} walk."}


def _confirm_time_switch(feed, router, position, destination, now, chance_fn, bike_fn, station_id, skip,
                         avoid, end_id, new_id, keep) -> dict:
    """The free estimate wants a switch for time alone: plan both with `router` (Google) and switch only
    if it agrees (at least REROUTE_MARGIN_MIN faster, pick-up at least as sure). Remembers a no."""
    key = (station_id, new_id, end_id, round(destination[0], 4), round(destination[1], 4))
    for k, t in list(_DECLINED.items()):
        if now - t >= DECLINE_COOLDOWN_S:
            del _DECLINED[k]
    if key in _DECLINED:
        return keep
    cur = plan_trip(feed, router, position, destination, now, chance_fn, bike_fn, exclude=skip,
                    start_id=station_id, end_id=end_id)
    plan = plan_trip(feed, router, position, destination, now, chance_fn, bike_fn, exclude=avoid,
                     start_id=new_id, end_id=end_id)
    if "error" in cur or "error" in plan:
        _DECLINED[key] = now            # can't confirm: keep the rider's plan
        return keep
    faster = cur["expected_minutes"] - plan["expected_minutes"]
    mine = cur["start_dock"].get("chance_bike", 100)
    theirs = plan["start_dock"].get("chance_bike", 100)
    if faster < REROUTE_MARGIN_MIN or theirs < mine:
        _DECLINED[key] = now
        return keep
    new = plan["start_dock"]
    return {"reroute": True, "plan": plan,
            "reason": f"{new['name']} is {theirs}% and about {faster:.1f} min faster. Go there instead: "
                      f"{mins_text(new['walk_minutes'])} walk."}


def _real_plan(feed, router, position, destination, now, chance_fn, bike_fn, avoid, best: dict,
               end_id: str | None = None) -> dict:
    """The switch the free estimate chose, planned again with `router` (Google) for the rider's real legs,
    keeping the same pick-up dock (and the rider's drop-off). Falls back to the estimate's plan if that fails."""
    plan = plan_trip(feed, router, position, destination, now, chance_fn, bike_fn, exclude=avoid,
                     start_id=best["start_dock"]["station_id"], end_id=end_id)
    return best if "error" in plan else plan


def mins_text(m: float) -> str:
    return f"{max(1, round(m))} min"


def walk_route(router, origin: Point, destination: Point) -> dict:
    """The "just walk" route, fetched only when the rider taps it (one Google call)."""
    minutes = router.minutes([origin], [destination], "WALK")[0][0]
    return {"route": [{"mode": "WALK", "minutes": round(minutes, 1), **router.leg(origin, destination, "WALK")}]}


OWN_BIKE_MIN_M = 50   # start and destination closer than this: there is nothing to ride
PARK_DOOR_M = 20      # parking this close to the destination: no walking leg, the rider is there


def own_bike_route(router, origin: Point, destination: Point, leave_in: float = 0.0,
                   park_id: int | None = None, spots=None) -> dict:
    """My bike mode: ride to bike parking near the destination, then walk the rest. No docks, no feed.

    `router` is the OptionsRouter, so the bike leg gets the rider's route options (cobblestone, Fastest or
    Safer roads, closures) and its road notes. A checked route brings its own ride time; otherwise the
    time comes from the router's estimate.

    Parking (app/parking.py): the SHOW nearest racks, corrals or shelters within NEAR_M of the destination.
    `park_id` picks one of them (the rider chose it on the plan); otherwise the nearest. With none nearby,
    the ride goes to the door and the plan says so. About 2 to 4 Google calls, against ~11 for Citi Bike."""
    if meters_between(origin, destination) < OWN_BIKE_MIN_M:
        return {"error": "Your start and destination are the same place."}
    near = [(s, m) for s, m in (spots if spots is not None else parking.parking()).near(destination)
            if meters_between(origin, (s.lat, s.lon)) >= OWN_BIKE_MIN_M]
    chosen = next(((s, m) for s, m in near if s.id == park_id), near[0] if near else None)
    end = (chosen[0].lat, chosen[0].lon) if chosen else destination

    bike = {"mode": "BICYCLE", **router.leg(origin, end, "BICYCLE")}
    if bike.get("minutes") is None:
        bike["minutes"] = round(router.minutes([origin], [end], "BICYCLE")[0][0], 1)
    route = [bike]
    if chosen and chosen[1] >= PARK_DOOR_M:
        walk = StraightLineRouter().minutes([end], [destination], "WALK")[0][0]
        route.append({"mode": "WALK", "minutes": round(walk, 1), **router.leg(end, destination, "WALK")})
    minutes = round(sum(leg["minutes"] for leg in route), 1)
    return {
        "mode": "own_bike",
        "route": route,
        "total_minutes": minutes,
        "expected_minutes": minutes,
        "parking": {
            "chosen": parking.spot_json(*chosen) if chosen else None,
            "options": [parking.spot_json(s, m) for s, m in near],
            "searched_meters": round(parking.NEAR_M),
        },
        "router": router.name,
        "leave_in_minutes": leave_in,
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
