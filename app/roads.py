"""Road data for route options: what a bike route rides over (docs/prd-route-options.md).

Six layers, matched to a route line in memory with a simple grid (no PostGIS):

  static (files in app/roads/, rebuilt by scripts/build_road_data.py)
    cobblestone   OpenStreetMap streets with a cobbled surface         (lines, label = street name)
    bike_lanes    NYC DOT bike routes                                   (lines, label = protected / painted / shared)
    pavement      NYC DOT blocks whose newest rating is poor            (lines, label = street name)

  daily (fetched by a background thread, kept in memory)
    closures      NYC DOT construction closures, with start and end dates (lines)
    crashes       NYPD crashes where a cyclist was hurt or killed, last 3 years (points)
    potholes      311 pothole reports, last 30 days (points)

A route "rides on" a line only where it runs along it: near it (LINE_METERS) and in the same
direction (within ANGLE_DEGREES). Crossing a cobbled street at a corner doesn't count.

measure(path, when) -> RoadReport is all the router needs. Scoring is done elsewhere.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

FILES = Path(__file__).resolve().parent / "roads"
NYC = ZoneInfo("America/New_York")
SODA = "https://data.cityofnewyork.us/resource/"
USER_AGENT = "Tandem/1.0 (student project)"

# Local flat projection around Manhattan: metres east (x) and north (y). Good to ~0.5% across NYC.
M_PER_LAT = 111_320.0
M_PER_LON = M_PER_LAT * math.cos(math.radians(40.73))

CELL = 50.0               # grid cell size, metres
STEP = 10.0               # route is sampled every STEP metres
LINE_METERS = 12.0        # a sample is "on" a street line within this distance...
ANGLE_DEGREES = 30.0      # ...and when it runs the same way (either direction)
DOCK_ALLOWANCE = 40.0     # cobblestone this close to the start or end dock is allowed (walk the bike)
MIN_RUN = 2               # cobblestone / a closure counts only after this many samples in a row (20 m),
                          # so brushing one at a corner, or a slightly off line, doesn't throw a route out
CRASH_METERS = 20.0
POTHOLE_METERS = 15.0

CRASH_YEARS = 3
POTHOLE_DAYS = 30
REFRESH_SECONDS = 24 * 60 * 60

Point = tuple[float, float]  # (lat, lon)


def xy(lat: float, lon: float) -> tuple[float, float]:
    return lon * M_PER_LON, lat * M_PER_LAT


# ---- indexes ----

class LineIndex:
    """Street lines with a label, looked up by position and direction."""

    def __init__(self, lines: list[tuple[str, list[Point], dict]] = ()) -> None:
        # Each segment: (x1, y1, x2, y2, angle mod 180, line number)
        self.labels: list[str] = []
        self.extra: list[dict] = []
        self.segs: list[tuple[float, float, float, float, float, int]] = []
        self.grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for label, pts, extra in lines:
            n = len(self.labels)
            self.labels.append(label)
            self.extra.append(extra)
            for (la1, lo1), (la2, lo2) in zip(pts, pts[1:]):
                x1, y1 = xy(la1, lo1)
                x2, y2 = xy(la2, lo2)
                if x1 == x2 and y1 == y2:
                    continue
                ang = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180
                k = len(self.segs)
                self.segs.append((x1, y1, x2, y2, ang, n))
                pad = LINE_METERS
                for cx in range(int((min(x1, x2) - pad) // CELL), int((max(x1, x2) + pad) // CELL) + 1):
                    for cy in range(int((min(y1, y2) - pad) // CELL), int((max(y1, y2) + pad) // CELL) + 1):
                        self.grid[(cx, cy)].append(k)

    def __len__(self) -> int:
        return len(self.labels)

    def match(self, x: float, y: float, ang: float, ok=None) -> int | None:
        """The line a route sample at (x, y) heading `ang` rides on, or None.
        ok(line_number) -> bool filters lines (e.g. closures in effect today)."""
        best, best_d = None, LINE_METERS
        for k in self.grid.get((int(x // CELL), int(y // CELL)), ()):
            x1, y1, x2, y2, sang, n = self.segs[k]
            diff = abs(ang - sang) % 180
            if min(diff, 180 - diff) > ANGLE_DEGREES:
                continue
            d = _beside(x, y, x1, y1, x2, y2)
            if d is not None and d <= best_d and (ok is None or ok(n)):
                best, best_d = n, d
        return best


class PointIndex:
    """Points (crashes, potholes), counted near a route."""

    def __init__(self, points: list[Point] = ()) -> None:
        self.grid: dict[tuple[int, int], list[tuple[int, float, float]]] = defaultdict(list)
        self.n = 0
        for lat, lon in points:
            x, y = xy(lat, lon)
            self.grid[(int(x // CELL), int(y // CELL))].append((self.n, x, y))
            self.n += 1

    def __len__(self) -> int:
        return self.n

    def near(self, samples: list[tuple[float, float, float]], meters: float) -> set[int]:
        hit: set[int] = set()
        r = int(meters // CELL) + 1
        for x, y, _ in samples:
            cx, cy = int(x // CELL), int(y // CELL)
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    for i, px, py in self.grid.get((cx + dx, cy + dy), ()):
                        if i not in hit and math.hypot(px - x, py - y) <= meters:
                            hit.add(i)
        return hit


def _runs(hits: list[int | None]) -> list[int | None]:
    """Blank out matches that last fewer than MIN_RUN samples in a row."""
    out = list(hits)
    i = 0
    while i < len(out):
        if out[i] is None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j] is not None:
            j += 1
        if j - i < MIN_RUN:
            out[i:j] = [None] * (j - i)
        i = j
    return out


END_SLACK = 2.0  # metres past a segment's end that still count as beside it (joins between segments)


def _beside(px, py, x1, y1, x2, y2) -> float | None:
    """Distance from the point to the segment, if the point sits alongside it (not past either end)."""
    vx, vy = x2 - x1, y2 - y1
    length = math.hypot(vx, vy)
    along = ((px - x1) * vx + (py - y1) * vy) / length
    if along < -END_SLACK or along > length + END_SLACK:
        return None
    return abs((px - x1) * vy - (py - y1) * vx) / length


def sample(path: list[Point]) -> list[tuple[float, float, float]]:
    """Points every STEP metres along the path, each with the heading (degrees, mod 180) there.
    Each sample stands for STEP metres of route."""
    out = []
    pts = [xy(la, lo) for la, lo in path]
    carry = STEP / 2  # first sample half a step in, so samples sit in the middle of their stretch
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        length = math.hypot(x2 - x1, y2 - y1)
        if length == 0:
            continue
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180
        d = carry
        while d < length:
            t = d / length
            out.append((x1 + t * (x2 - x1), y1 + t * (y2 - y1), ang))
            d += STEP
        carry = d - length
    return out


# ---- what a route rides over ----

@dataclass
class RoadReport:
    meters: float = 0.0
    cobble_meters: float = 0.0          # outside the dock allowance: what "avoid cobblestone" forbids
    cobble_dock_start: float = 0.0      # cobblestone within DOCK_ALLOWANCE of the pick-up dock
    cobble_dock_end: float = 0.0        # ...of the drop-off dock
    cobble_streets: dict[str, float] = field(default_factory=dict)   # street -> metres (outside allowance)
    closures: list[str] = field(default_factory=list)                # streets closed when the rider is there
    lanes: dict[str, float] = field(default_factory=lambda: {"protected": 0.0, "painted": 0.0,
                                                             "shared": 0.0, "none": 0.0})
    poor_pavement_meters: float = 0.0
    crashes: int = 0
    potholes: int = 0
    first_bad: tuple[float, float, float] | None = None  # (lat, lon, heading) where the first counted
                                                         # cobblestone or closure starts: for a via-point
    checked: bool = True                # False when a layer was missing (see RoadData.measure)


class RoadData:
    """All six layers. Static ones load from app/roads/ on first use; daily ones come from
    refresh() (or are set directly in tests)."""

    def __init__(self, files: Path | None = FILES) -> None:
        self.cobblestone = LineIndex()
        self.bike_lanes = LineIndex()
        self.pavement = LineIndex()
        self.closures = LineIndex()
        self.crashes = PointIndex()
        self.potholes = PointIndex()
        self.daily_at: float | None = None      # when the daily layers were last fetched
        self.last_error: str | None = None
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # Routes can be checked only if the static files were there (files=None: layers set by hand, tests).
        self.static_ok = files is None or all((files / f"{n}.json").is_file()
                                              for n in ("cobblestone", "bike_lanes", "pavement"))
        if files is not None:
            self.cobblestone = load_lines(files / "cobblestone.json")
            self.bike_lanes = load_lines(files / "bike_lanes.json")
            self.pavement = load_lines(files / "pavement.json")

    def measure(self, path: list[Point], when: datetime | None = None) -> RoadReport:
        """What the route `path` (start dock ... end dock) rides over, for a rider there at `when`."""
        when = when or datetime.now(NYC)
        day = when.astimezone(NYC).date()
        with self._lock:  # take a consistent set of layers; refresh() swaps them under the lock
            cob, lanes, pav, clo = self.cobblestone, self.bike_lanes, self.pavement, self.closures
            crashes, potholes = self.crashes, self.potholes
        rep = RoadReport()
        pts = sample(path)
        rep.meters = len(pts) * STEP
        rep.checked = self.static_ok
        if not pts:
            return rep
        sx, sy = xy(*path[0])
        ex, ey = xy(*path[-1])
        in_effect = lambda n: clo.extra[n]["start"] <= day <= clo.extra[n]["end"]
        cob_hits = _runs([cob.match(x, y, ang) for x, y, ang in pts])
        clo_hits = _runs([clo.match(x, y, ang, ok=in_effect) for x, y, ang in pts])
        closed: dict[str, None] = {}
        for (x, y, ang), n, c in zip(pts, cob_hits, clo_hits):
            if n is not None:
                if math.hypot(x - sx, y - sy) <= DOCK_ALLOWANCE:
                    rep.cobble_dock_start += STEP
                elif math.hypot(x - ex, y - ey) <= DOCK_ALLOWANCE:
                    rep.cobble_dock_end += STEP
                else:
                    rep.cobble_meters += STEP
                    name = cob.labels[n] or "an unnamed street"
                    rep.cobble_streets[name] = rep.cobble_streets.get(name, 0.0) + STEP
                    rep.first_bad = rep.first_bad or (y / M_PER_LAT, x / M_PER_LON, ang)
            n = lanes.match(x, y, ang)
            rep.lanes[lanes.labels[n] if n is not None else "none"] += STEP
            if pav.match(x, y, ang) is not None:
                rep.poor_pavement_meters += STEP
            if c is not None:
                closed[clo.labels[c] or "an unnamed street"] = None
                rep.first_bad = rep.first_bad or (y / M_PER_LAT, x / M_PER_LON, ang)
        rep.closures = list(closed)
        rep.crashes = len(crashes.near(pts, CRASH_METERS))
        rep.potholes = len(potholes.near(pts, POTHOLE_METERS))
        rep.checked = self.static_ok
        return rep

    # ---- daily layers ----

    def set_daily(self, closures: LineIndex, crashes: PointIndex, potholes: PointIndex) -> None:
        with self._lock:
            self.closures, self.crashes, self.potholes = closures, crashes, potholes
            self.daily_at = time.time()

    def refresh(self, today: date | None = None) -> None:
        """Fetch closures, crashes and potholes. On failure keep what we had."""
        today = today or datetime.now(NYC).date()
        try:
            closures = parse_closures(_soda("i6b5-j7bu", select="onstreetname,work_start_date,"
                                            "work_end_date,the_geom",
                                            where=f"work_end_date >= '{today.isoformat()}'"))
            since = (today - timedelta(days=365 * CRASH_YEARS)).isoformat()
            crashes = parse_points(_soda("h9gi-nx95", select="latitude,longitude",
                                         where=f"crash_date >= '{since}' AND (number_of_cyclist_injured > 0 "
                                               "OR number_of_cyclist_killed > 0) AND latitude IS NOT NULL"))
            since = (today - timedelta(days=POTHOLE_DAYS)).isoformat()
            potholes = parse_points(_soda("erm2-nwe9", select="latitude,longitude",
                                          where=f"created_date >= '{since}' AND descriptor = 'Pothole' "
                                                "AND latitude IS NOT NULL"))
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.warning("Road data refresh failed, keeping the last copy: %s", exc)
            return
        self.set_daily(LineIndex(closures), PointIndex(crashes), PointIndex(potholes))
        self.last_error = None
        log.info("Road data: %d closures, %d crashes, %d potholes", len(closures), len(crashes),
                 len(potholes))

    def summary(self) -> dict:
        return {"cobblestone": len(self.cobblestone), "bike_lanes": len(self.bike_lanes),
                "poor_pavement": len(self.pavement), "closures": len(self.closures),
                "crashes": len(self.crashes), "potholes": len(self.potholes),
                "daily_age_s": None if self.daily_at is None else round(time.time() - self.daily_at),
                "last_error": self.last_error}

    def start(self) -> None:
        """Fetch the daily layers now and then once a day, in the background."""
        if self._thread is not None:
            return

        def run() -> None:
            while True:
                self.refresh()
                # Retry sooner after a failure: Open Data is often briefly busy.
                time.sleep(REFRESH_SECONDS if self.last_error is None else 15 * 60)

        self._thread = threading.Thread(target=run, name="road-data", daemon=True)
        self._thread.start()


# ---- parse (pure; tested offline) ----

def load_lines(path: Path) -> LineIndex:
    if not path.is_file():
        log.warning("Road layer missing: %s (run scripts/build_road_data.py)", path)
        return LineIndex()
    doc = json.loads(path.read_text(encoding="utf-8"))
    return LineIndex([(label, list(zip(c[0::2], c[1::2])), {}) for label, c in doc["lines"]])


def _geojson_parts(geom: dict | None) -> list[list[Point]]:
    if not geom:
        return []
    parts = {"LineString": lambda c: [c], "MultiLineString": lambda c: c}.get(geom.get("type"))
    if parts is None:
        return []
    return [[(c[1], c[0]) for c in part] for part in parts(geom["coordinates"]) if len(part) >= 2]


def parse_closures(rows: list[dict]) -> list[tuple[str, list[Point], dict]]:
    out = []
    for r in rows:
        try:
            start = date.fromisoformat(r["work_start_date"][:10])
            end = date.fromisoformat(r["work_end_date"][:10])
        except (KeyError, TypeError, ValueError):
            continue
        name = (r.get("onstreetname") or "").title()
        for part in _geojson_parts(r.get("the_geom")):
            out.append((name, part, {"start": start, "end": end}))
    return out


def parse_points(rows: list[dict]) -> list[Point]:
    out = []
    for r in rows:
        try:
            lat, lon = float(r["latitude"]), float(r["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        if 40.4 < lat < 41.0 and -74.3 < lon < -73.6:  # drops the 0,0 rows the NYPD data has
            out.append((lat, lon))
    return out


def _get_json(url: str, tries: int = 4, wait: float = 5.0):
    """Open Data often answers 503 for a few seconds when busy: back off and try again."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as res:
                return json.load(res)
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(wait * 2 ** attempt)


def _soda(dataset: str, **params) -> list[dict]:
    rows, offset = [], 0
    while True:
        p = {"$" + k: v for k, v in params.items()} | {"$limit": 50000, "$offset": offset,
                                                       "$order": ":id"}
        page = _get_json(SODA + dataset + ".json?" + urllib.parse.urlencode(p))
        rows += page
        if len(page) < 50000:
            return rows
        offset += 50000


_roads: RoadData | None = None
_roads_lock = threading.Lock()


def roads() -> RoadData:
    """The shared road data, loaded on first use (~1 s for the static files)."""
    global _roads
    with _roads_lock:
        if _roads is None:
            _roads = RoadData()
        return _roads


def start_daily_refresh() -> None:
    if os.environ.get("ROAD_DATA", "1") == "1":
        roads().start()
