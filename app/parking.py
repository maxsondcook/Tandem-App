"""Bike parking near a My bike destination: NYC DOT racks, corrals and covered shelters.

The spots live in app/roads/parking.json, built by `python scripts/build_road_data.py parking` (racks within
~15 m of each other are one spot with a count). Loaded once, on first use, into a 100 m grid.

A spot's id is its index in the file: stable for one build, so the page sends it back when the rider picks
another spot from the plan. A rebuild can change ids; the page then just gets the nearest spot again.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from app.routing import Point, meters_between

log = logging.getLogger(__name__)

FILE = Path(__file__).resolve().parent / "roads" / "parking.json"
CELL_M = 100.0
M_PER_LAT = 111_320.0
M_PER_LON = M_PER_LAT * 0.7578          # cos(40.73 deg), as in app/roads.py
NEAR_M = 400.0                          # look this far from the destination (about a 5-minute walk)
SHOW = 3                                # spots offered on the plan
KINDS = ("rack", "corral", "shelter")


@dataclass(frozen=True)
class Spot:
    id: int
    lat: float
    lon: float
    kind: str
    count: int
    label: str

    def name(self) -> str:
        """What the rider reads and hears: "Bike rack at 825 8 Avenue", "Covered bike parking at ..."."""
        what = {"rack": "Bike rack" if self.count == 1 else f"{self.count} bike racks",
                "corral": "Bike corral", "shelter": "Covered bike parking"}[self.kind]
        return f"{what} at {self.label}" if self.label else what


class Parking:
    def __init__(self, spots: list[Spot]) -> None:
        self.spots = spots
        self.grid: dict[tuple[int, int], list[Spot]] = {}
        for s in spots:
            self.grid.setdefault(self._cell(s.lat, s.lon), []).append(s)

    @staticmethod
    def _cell(lat: float, lon: float) -> tuple[int, int]:
        return int(lat * M_PER_LAT // CELL_M), int(lon * M_PER_LON // CELL_M)

    def __len__(self) -> int:
        return len(self.spots)

    def near(self, point: Point, meters: float = NEAR_M, limit: int = SHOW) -> list[tuple[Spot, float]]:
        """Spots within `meters` of `point` (straight line), nearest first: [(spot, metres), ...]."""
        cy, cx = self._cell(*point)
        r = int(meters // CELL_M) + 1
        found = []
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                for s in self.grid.get((cy + dy, cx + dx), ()):
                    m = meters_between(point, (s.lat, s.lon))
                    if m <= meters:
                        found.append((s, m))
        found.sort(key=lambda sm: (sm[1], sm[0].id))
        return found[:limit]

    def get(self, spot_id: int) -> Spot | None:
        return self.spots[spot_id] if 0 <= spot_id < len(self.spots) else None


def parse(doc: dict) -> Parking:
    spots = []
    for i, row in enumerate(doc.get("spots") or []):
        try:
            lat, lon, kind, count, label = row
            if kind not in KINDS:
                continue
            spots.append(Spot(i, float(lat), float(lon), kind, max(1, int(count)), str(label or "")))
        except (TypeError, ValueError):
            continue
    return Parking(spots)


_parking: Parking | None = None
_lock = threading.Lock()


def parking() -> Parking:
    """The spots from app/roads/parking.json (empty if the file is missing or unreadable)."""
    global _parking
    with _lock:
        if _parking is None:
            try:
                _parking = parse(json.loads(FILE.read_text(encoding="utf-8")))
            except Exception as exc:
                log.warning("bike parking not loaded (%s)", type(exc).__name__)
                _parking = Parking([])
        return _parking


def spot_json(s: Spot, meters: float) -> dict:
    """A spot as the page shows it: name, kind, how many racks, and the walk to the destination."""
    return {"id": s.id, "lat": s.lat, "lon": s.lon, "kind": s.kind, "count": s.count, "label": s.label,
            "name": s.name(), "meters_to_destination": round(meters)}
