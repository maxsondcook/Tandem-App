"""Route options: avoid cobblestone, and Fastest or Safer roads (docs/prd-route-options.md).

The rider's two settings wrap the router (OptionsRouter). The planner asks for legs as before; every
bike leg goes through choose_bike_leg:

  1. Ask Google for the bike leg with alternatives (up to 3 routes, one call).
  2. Measure each against the road data (app/roads.py). Throw out a route that goes through a closed
     block, or (with "avoid cobblestone" on) rides on cobblestone beyond the 40 m next to a dock.
  3. Fastest: the quickest route left. Safer roads: the lowest safety cost, within SAFER_MAX_EXTRA of
     the quickest.
  4. Nothing left: one more call through a via-point beside the first bad stretch. Still nothing: the
     least-bad route, with a red note. At most 2 Google calls per bike leg.

Walking legs pass straight through.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from app import roads as road_data
from app.roads import DOCK_ALLOWANCE, M_PER_LAT, M_PER_LON, NYC, RoadReport
from app.routing import StraightLineRouter

PREFER = ("fastest", "safer")
SAFER_MAX_EXTRA_MIN = 8.0     # Safer roads never adds more than this...
SAFER_MAX_EXTRA_SHARE = 0.4   # ...or this share of the fastest ride, whichever is smaller
VIA_OFFSET_M = 100.0          # a via-point goes this far to the side of the bad stretch (about a block)

# Safety cost, in minutes (PRD table; starting weights, to tune on real trips).
COST_NO_LANE_PER_KM = 1.5
COST_PAINTED_PER_KM = 0.5     # painted and shared lanes
COST_CRASH = 0.3
COST_POOR_PAVEMENT_PER_KM = 1.0
COST_POTHOLE = 0.2


@dataclass(frozen=True)
class RouteOptions:
    avoid_cobblestone: bool = True
    prefer: str = "fastest"


DEFAULT = RouteOptions()


def parse_options(obj) -> RouteOptions:
    """The request's "route_options" -> RouteOptions. Missing means the defaults. ValueError if bad."""
    if obj is None:
        return DEFAULT
    if not isinstance(obj, dict):
        raise ValueError("route_options must be an object")
    avoid = obj.get("avoid_cobblestone", DEFAULT.avoid_cobblestone)
    prefer = obj.get("prefer", DEFAULT.prefer)
    if not isinstance(avoid, bool):
        raise ValueError("avoid_cobblestone must be true or false")
    if prefer not in PREFER:
        raise ValueError('prefer must be "fastest" or "safer"')
    return RouteOptions(avoid, prefer)


class OptionsRouter:
    """The planner's router, with the rider's route options applied to bike legs."""

    def __init__(self, inner, options: RouteOptions = DEFAULT, roads=None, when: datetime | None = None):
        self.inner, self.options, self._roads, self.when = inner, options, roads, when
        self.name = inner.name

    def minutes(self, origins, destinations, mode):
        return self.inner.minutes(origins, destinations, mode)

    def leg(self, a, b, mode: str) -> dict:
        if mode != "BICYCLE":
            return self.inner.leg(a, b, mode)
        roads = self._roads or road_data.roads()
        return choose_bike_leg(self.inner, a, b, self.options, roads, self.when or datetime.now(NYC))


def safety_cost(minutes: float, rep: RoadReport) -> float:
    km = lambda m: m / 1000
    return (minutes
            + COST_NO_LANE_PER_KM * km(rep.lanes["none"])
            + COST_PAINTED_PER_KM * km(rep.lanes["painted"] + rep.lanes["shared"])
            + COST_CRASH * rep.crashes
            + COST_POOR_PAVEMENT_PER_KM * km(rep.poor_pavement_meters)
            + COST_POTHOLE * rep.potholes)


def choose_bike_leg(inner, a, b, options: RouteOptions, roads, when: datetime) -> dict:
    """The bike leg from dock a to dock b for these options: {path, steps, minutes?, checked, road_notes}.
    "minutes" is present only when it comes from the chosen route (it then replaces the estimate)."""
    get = getattr(inner, "bike_routes", None)
    cands = [c for c in (get(a, b) if get else None) or [] if c.get("minutes") is not None]
    if not cands:
        # Straight lines (no key, over budget, Google down): the route can't be checked. If Google was
        # just asked and failed, don't ask it again for the plain leg.
        line = StraightLineRouter() if get else inner
        return {**line.leg(a, b, "BICYCLE"), "checked": False,
                "road_notes": [{"kind": "not_checked", "text": "Route not checked for cobblestone or closures."}]}
    reps = [roads.measure(c["path"], when) for c in cands]
    if not all(r.checked for r in reps):
        return {**_leg(cands[0]), "checked": False,
                "road_notes": [{"kind": "not_checked", "text": "Route not checked for cobblestone or closures."}]}

    bad = lambda r: bool(r.closures) or (options.avoid_cobblestone and r.cobble_meters > 0)
    if all(bad(r) for r in reps):
        worst = reps[min(range(len(cands)), key=lambda i: cands[i]["minutes"])]
        via = _via_point(worst.first_bad, a, b) if worst.first_bad else None
        more = get(a, b, via=via) if via else None
        for c in more or []:
            if c.get("minutes") is not None:
                cands.append(c)
                reps.append(roads.measure(c["path"], when))

    ok = [i for i, r in enumerate(reps) if not bad(r)]
    notes: list[dict] = []
    if ok:
        fastest = min(ok, key=lambda i: cands[i]["minutes"])
        pick = fastest
        if options.prefer == "safer":
            fm = cands[fastest]["minutes"]
            limit = fm + min(SAFER_MAX_EXTRA_MIN, SAFER_MAX_EXTRA_SHARE * fm)
            cost = {i: safety_cost(cands[i]["minutes"], reps[i]) for i in ok}
            pick = min((i for i in ok if cands[i]["minutes"] <= limit), key=lambda i: (cost[i], cands[i]["minutes"]))
            if pick != fastest:
                notes.append({"kind": "safer", "text": _safer_text(cands[pick]["minutes"] - fm, reps[pick],
                                                                   reps[fastest])})
            elif min(cost.values()) < cost[fastest] - 1e-9:
                notes.append({"kind": "no_safer_route", "text": "No safer route close enough; showing the fastest."})
            else:
                notes.append({"kind": "already_safest", "text": _already_safest_text(reps[pick])})
    else:
        # Nothing clean even with the via-point: the least-bad route, and say so.
        pick = min(range(len(cands)), key=lambda i: (len(reps[i].closures),
                                                     reps[i].cobble_meters if options.avoid_cobblestone else 0,
                                                     cands[i]["minutes"]))
        r = reps[pick]
        if options.avoid_cobblestone and r.cobble_meters > 0:
            notes.append({"kind": "cobblestone", "meters": _round10(r.cobble_meters),
                          "text": f"Includes {_round10(r.cobble_meters)} m of cobblestone on "
                                  f"{_streets(r.cobble_streets)}."})
        if r.closures:
            notes.append({"kind": "closure", "text": f"Goes past construction on {_join(r.closures)}; "
                                                     "the street may be closed."})

    r = reps[pick]
    if options.avoid_cobblestone:
        if r.cobble_dock_start > 0:
            m = _round10(min(r.cobble_dock_start, DOCK_ALLOWANCE))
            notes.insert(0, {"kind": "cobblestone_dock", "meters": m,
                             "text": f"Walk your bike the first {m} m (cobblestone)."})
        if r.cobble_dock_end > 0:
            m = _round10(min(r.cobble_dock_end, DOCK_ALLOWANCE))
            notes.append({"kind": "cobblestone_dock", "meters": m,
                          "text": f"Walk your bike the last {m} m (cobblestone)."})
    return {**_leg(cands[pick]), "minutes": round(cands[pick]["minutes"], 1), "checked": True,
            "road_notes": notes}


def _leg(c: dict) -> dict:
    return {"path": c["path"], "steps": c["steps"]}


def _via_point(bad: tuple[float, float, float], a, b):
    """A point VIA_OFFSET_M to the side of the bad stretch: the side nearer the straight line a-b."""
    lat, lon, ang = bad
    nx, ny = -math.sin(math.radians(ang)), math.cos(math.radians(ang))   # perpendicular, in metres
    sides = [(lat + s * ny * VIA_OFFSET_M / M_PER_LAT, lon + s * nx * VIA_OFFSET_M / M_PER_LON) for s in (1, -1)]
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    return min(sides, key=lambda p: (p[0] - mid[0]) ** 2 * M_PER_LAT ** 2 + (p[1] - mid[1]) ** 2 * M_PER_LON ** 2)


def _safer_text(extra_min: float, pick: RoadReport, fastest: RoadReport) -> str:
    extra = round(extra_min)
    head = f"{extra} min longer" if extra >= 1 else "About the same time"
    gain = (pick.lanes["protected"] - fastest.lanes["protected"]) / 1000
    if gain >= 0.2:
        return f"{head}, {gain:.1f} km more protected lane"
    fewer = fastest.crashes - pick.crashes
    if fewer > 0:
        return f"{head}, past {fewer} fewer cyclist crash site{'s' if fewer != 1 else ''}"
    lane = (pick.lanes["protected"] + pick.lanes["painted"]) - (fastest.lanes["protected"] + fastest.lanes["painted"])
    if lane >= 200:
        return f"{head}, {lane / 1000:.1f} km more bike lane"
    return f"{head}, smoother streets"


def _already_safest_text(r: RoadReport) -> str:
    """Safer roads kept the fastest route because it is also the safest: say what makes it safe."""
    protected = r.lanes["protected"] / 1000
    lane = (r.lanes["protected"] + r.lanes["painted"]) / 1000
    if protected >= 0.2:
        text = f"Already the safest route: {protected:.1f} km of protected bike lane"
    elif lane >= 0.2:
        text = f"Already the safest route: {lane:.1f} km of bike lane"
    else:
        text = "Already the safest route we found"
    if r.crashes == 0:
        text += ", no cyclist crash sites"
    return text


def _round10(m: float) -> int:
    return max(10, int(round(m / 10.0)) * 10)


def _streets(by_street: dict[str, float]) -> str:
    return _join([s for s, _ in sorted(by_street.items(), key=lambda kv: -kv[1])])


def _join(names: list[str]) -> str:
    names = names[:3]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
