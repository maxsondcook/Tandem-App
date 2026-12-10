"""Share my ETA: a private link a friend opens to follow a ride live (docs/prd-share-eta.md).

The rider's page creates a share and gets back an id (the link) and a key (only the rider's page has
it). With the key, the page sends the rider's position every few seconds; the friend's page reads the
share with the id alone and sees the position, the route from the pick-up dock on, and the arrival time.

Privacy:
  - Kept in memory only, like the live feed. Nothing goes to the database or the logs.
  - A share ends when the rider arrives (the friend still sees "Arrived" for ARRIVED_KEEP_MINUTES),
    when the rider taps Stop, when no position comes for STALE_MINUTES, or MAX_HOURS after it started.
    An ended share is deleted, and its link then says the ride is over.
  - The friend's page never gets the start address, or the walk from the start to the pick-up dock.
  - The id is random (about 96 bits), so a link can't be guessed.

A redeploy ends every live link. That's fine for a ride of under an hour; the friend's page says so.
Works with one gunicorn worker (the Procfile's default); more workers would each have their own store.
"""

from __future__ import annotations

import hmac
import math
import secrets
import threading
import time
from dataclasses import dataclass

MAX_SHARES = 2000            # live shares kept at once; a new one past this is refused
MAX_HOURS = 3                # no link lives longer than this
STALE_MINUTES = 20           # no position for this long: the link ends
ARRIVED_KEEP_MINUTES = 30    # after arrival, the friend still sees "Arrived" for this long
MAX_LEG_POINTS = 1500        # a longer route path is thinned to about this many points
MODES = ("WALK", "BICYCLE")
ARRIVE_METERS = 25           # this close to the end of the last leg counts as arrived
OFF_ROUTE_SPEED = {"WALK": 1.3, "BICYCLE": 4.0}   # m/s, for the stretch back to the route
NAME_LEN = 120


class ShareGone(KeyError):
    """No such share: never made, stopped, or expired."""


class WrongKey(PermissionError):
    """The key doesn't match: only the rider's page can update or stop a share."""


# ---- checking what the page sends ------------------------------------------------------------

def _num(value, lo: float, hi: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{what} must be a number")
    if not lo <= value <= hi:
        raise ValueError(f"{what} is out of range")
    return float(value)


def _point(obj, what: str) -> tuple[float, float]:
    if not isinstance(obj, dict):
        raise ValueError(f"{what} needs lat and lon")
    return _num(obj.get("lat"), -90, 90, f"{what} lat"), _num(obj.get("lon"), -180, 180, f"{what} lon")


def _place(obj, what: str, required: bool = True) -> dict | None:
    if obj is None and not required:
        return None
    lat, lon = _point(obj, what)
    name = obj.get("name") if obj.get("name") is not None else obj.get("label")
    if name is not None and not isinstance(name, str):
        raise ValueError(f"{what} name must be text")
    return {"lat": lat, "lon": lon, "name": (name or "").strip()[:NAME_LEN] or None}


def _thin(path: list, limit: int) -> list:
    if len(path) <= limit:
        return path
    step = math.ceil(len(path) / limit)
    return path[::step] + ([path[-1]] if (len(path) - 1) % step else [])


def parse_legs(legs) -> list[dict]:
    """[{mode, path: [[lat, lon], ...], seconds}] -> checked legs, with the distance along each point."""
    if not isinstance(legs, list) or not 1 <= len(legs) <= 4:
        raise ValueError("legs must be a list of 1 to 4 legs")
    out = []
    for leg in legs:
        if not isinstance(leg, dict) or leg.get("mode") not in MODES:
            raise ValueError("each leg needs a mode, WALK or BICYCLE")
        path = leg.get("path")
        if not isinstance(path, list) or not 1 <= len(path) <= 20000:
            raise ValueError("each leg needs a path")
        pts = []
        for p in path:
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                raise ValueError("path points are [lat, lon]")
            pts.append((_num(p[0], -90, 90, "lat"), _num(p[1], -180, 180, "lon")))
        if len(pts) == 1:
            pts.append(pts[0])
        pts = _thin(pts, MAX_LEG_POINTS)
        cum = [0.0]
        for a, b in zip(pts, pts[1:]):
            cum.append(cum[-1] + meters(a, b))
        out.append({"mode": leg["mode"], "path": pts, "cum": cum,
                    "seconds": _num(leg.get("seconds"), 0, 6 * 3600, "seconds")})
    return out


# ---- where the rider is on the route ---------------------------------------------------------

def meters(a, b) -> float:
    """Distance between two (lat, lon) points; flat-earth is plenty for a city."""
    x = (b[1] - a[1]) * 111_320 * math.cos(math.radians((a[0] + b[0]) / 2))
    y = (b[0] - a[0]) * 110_540
    return math.hypot(x, y)


def _nearest_on_leg(leg: dict, pos) -> tuple[float, float]:
    """(meters from the route, meters along the leg) for the closest point of the leg to pos."""
    pts, cum = leg["path"], leg["cum"]
    best = (meters(pts[0], pos), 0.0)
    kx = 111_320 * math.cos(math.radians(pos[0]))
    for i, (a, b) in enumerate(zip(pts, pts[1:])):
        ax, ay = (a[1] - pos[1]) * kx, (a[0] - pos[0]) * 110_540
        bx, by = (b[1] - pos[1]) * kx, (b[0] - pos[0]) * 110_540
        dx, dy = bx - ax, by - ay
        seg = dx * dx + dy * dy
        t = 0.0 if seg == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg))
        off = math.hypot(ax + t * dx, ay + t * dy)
        if off < best[0]:
            best = (off, cum[i] + t * (cum[i + 1] - cum[i]))
    return best


def locate(legs: list[dict], pos, from_leg: int = 0) -> tuple[int, float, bool]:
    """(leg index, seconds left to the destination, arrived?) for a rider at pos.

    Only legs from `from_leg` on are searched: a rider never goes back a leg, and the walk to the
    pick-up dock often runs along the bike route."""
    from_leg = max(0, min(from_leg, len(legs) - 1))
    best = None
    for i in range(from_leg, len(legs)):
        off, along = _nearest_on_leg(legs[i], pos)
        if best is None or off < best[1] - 1e-6:
            best = (i, off, along)
    i, off, along = best
    leg = legs[i]
    total = leg["cum"][-1]
    share_left = 1.0 if total <= 0 else max(0.0, 1 - along / total)
    seconds = share_left * leg["seconds"] + sum(l["seconds"] for l in legs[i + 1:])
    seconds += off / OFF_ROUTE_SPEED[leg["mode"]]
    arrived = i == len(legs) - 1 and total - along <= ARRIVE_METERS and off <= 2 * ARRIVE_METERS
    return i, seconds, arrived


# ---- the store -------------------------------------------------------------------------------

@dataclass
class Share:
    id: str
    key: str
    created: float
    legs: list[dict]
    destination: dict
    start_dock: dict | None
    end_dock: dict | None
    arrive_at: float
    simulated: bool
    leg: int = 0
    position: dict | None = None
    updated: float = 0.0
    arrived_at: float | None = None

    def expires_at(self) -> float:
        hard = self.created + MAX_HOURS * 3600
        if self.arrived_at is not None:
            return min(hard, self.arrived_at + ARRIVED_KEEP_MINUTES * 60)
        return min(hard, (self.updated or self.created) + STALE_MINUTES * 60)


class ShareStore:
    def __init__(self, clock=time.time) -> None:
        self._clock = clock
        self._shares: dict[str, Share] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._shares)

    def _sweep(self, now: float) -> None:
        for sid in [sid for sid, s in self._shares.items() if s.expires_at() <= now]:
            del self._shares[sid]

    def _get(self, share_id, now: float) -> Share:
        s = self._shares.get(share_id) if isinstance(share_id, str) else None
        if s is None:
            raise ShareGone(share_id)
        if s.expires_at() <= now:
            del self._shares[share_id]
            raise ShareGone(share_id)
        return s

    def create(self, body: dict) -> Share:
        """A new share from the rider's page. Raises ValueError with a plain message."""
        now = self._clock()
        legs = parse_legs(body.get("legs"))
        destination = _place(body.get("destination"), "destination")
        start_dock = _place(body.get("start_dock"), "start dock", required=False)
        end_dock = _place(body.get("end_dock"), "end dock", required=False)
        arrive_at = _num(body.get("arrive_at"), now - 3600, now + 6 * 3600, "arrive_at")
        leg = int(_num(body.get("leg", 0), 0, len(legs) - 1, "leg"))
        with self._lock:
            self._sweep(now)
            if len(self._shares) >= MAX_SHARES:
                raise OverflowError("Too many live links right now; try again in a few minutes.")
            s = Share(id=secrets.token_urlsafe(12), key=secrets.token_urlsafe(24), created=now, legs=legs,
                      destination=destination, start_dock=start_dock, end_dock=end_dock, arrive_at=arrive_at,
                      simulated=bool(body.get("simulated", False)), leg=leg, updated=now)
            self._shares[s.id] = s
        if body.get("position") is not None:
            self.update(s.id, s.key, body["position"])
        return s

    def update(self, share_id, key, body: dict) -> Share:
        """A new position (and maybe a new route after a reroute) from the rider's page.

        body: {lat, lon, heading?, seconds_left?, leg?, arrived?, legs?, start_dock?, end_dock?}. A simulated
        ride knows its exact seconds left and leg; a real one sends only where it is and this works it out.
        After a reroute the page sends the whole new route once (legs, and leg: where on it the rider is)."""
        now = self._clock()
        if not isinstance(body, dict):
            raise ValueError("send a position")
        with self._lock:
            s = self._get(share_id, now)
            if not isinstance(key, str) or not hmac.compare_digest(key, s.key):
                raise WrongKey(share_id)
            if body.get("legs") is not None:                 # rerouted: the new route, and where on it
                s.legs = parse_legs(body["legs"])
                s.leg = int(_num(body.get("leg", 0), 0, len(s.legs) - 1, "leg"))
                for name, what in (("start_dock", "start dock"), ("end_dock", "end dock")):
                    if body.get(name) is not None:
                        setattr(s, name, _place(body[name], what))
            lat, lon = _point(body, "position")
            heading = body.get("heading")
            heading = None if heading is None else _num(heading, -360, 720, "heading") % 360
            if body.get("seconds_left") is not None:
                leg = int(_num(body.get("leg", s.leg), 0, len(s.legs) - 1, "leg"))
                seconds = _num(body["seconds_left"], 0, 6 * 3600, "seconds_left")
                arrived = bool(body.get("arrived"))
            else:
                leg, seconds, arrived = locate(s.legs, (lat, lon), s.leg)
                arrived = arrived or bool(body.get("arrived"))
            s.leg = max(s.leg, leg) if body.get("legs") is None else leg
            s.position = {"lat": lat, "lon": lon, "heading": heading}
            s.simulated = s.simulated or bool(body.get("simulated"))   # shared on the plan, then simulated
            s.updated = now
            if arrived and s.arrived_at is None:
                s.arrived_at = now
                seconds = 0
            if s.arrived_at is None:
                s.arrive_at = now + seconds
            return s

    def end(self, share_id, key) -> None:
        """The rider tapped Stop: the link ends now."""
        now = self._clock()
        with self._lock:
            s = self._get(share_id, now)
            if not isinstance(key, str) or not hmac.compare_digest(key, s.key):
                raise WrongKey(share_id)
            del self._shares[share_id]

    def view(self, share_id) -> dict:
        """What the friend's page shows. Never the key, the start address or the first walk."""
        now = self._clock()
        with self._lock:
            s = self._get(share_id, now)
            legs = s.legs
            # Only what's left of the route, and never the walk from the start address to the pick-up dock.
            starts_with_walk = len(legs) == 3 and legs[0]["mode"] == "WALK"
            first = min(max(s.leg, 1) if starts_with_walk else s.leg, len(legs) - 1)
            mode = legs[min(s.leg, len(legs) - 1)]["mode"]
            if s.arrived_at is not None:
                phase = "arrived"
            elif mode == "BICYCLE":
                phase = "riding"
            elif s.leg == 0 and len(legs) == 3:
                phase = "to_dock"
            else:
                phase = "walking"
            return {
                "id": s.id,
                "status": "arrived" if s.arrived_at is not None else "live",
                "phase": phase,
                "simulated": s.simulated,
                "destination": s.destination,
                "start_dock": s.start_dock if phase == "to_dock" else None,
                "end_dock": s.end_dock,
                "legs": [{"mode": l["mode"], "path": [list(p) for p in l["path"]]} for l in legs[first:]],
                "position": s.position,
                "arrive_at": round(s.arrived_at if s.arrived_at is not None else s.arrive_at),
                "minutes_left": 0 if s.arrived_at is not None else max(0, round((s.arrive_at - now) / 60)),
                "updated_seconds_ago": max(0, round(now - s.updated)),
                "expires_at": round(s.expires_at()),
            }


store = ShareStore()
