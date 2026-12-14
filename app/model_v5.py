"""Tandem v5 in the app: the % chance a dock has room (or a bike) when the rider gets there, and an 80% range.

Two models, built the same way by the model repo (maxsondcook/tandem-model, model/retrain_weekly.py):
  docks   app/model_v5/         free docks at the drop-off dock
  bikes   app/model_v5_bikes/   bikes to rent at the pick-up dock (user, 2026-12-04)
Each folder has:
  trees.txt    gradient boosted trees (LightGBM): change in free docks from now
  tables.npz   each station's habit and busyness tier, and the % lookup table
  meta.json    what was built, from which days

For a station and an arrival time:
  1. the trees predict free docks on arrival from docks now, capacity, the 5- and 15-minute trend,
     a missing-history flag, the station's habit, minutes ahead, time of day and day type
  2. the table turns that prediction into a % open: the share of the trees' real past errors in the
     same bucket (situation x trip length x docks-now band x busyness) that leave at least 1 free dock
  3. trip lengths are trained at 5, 10 ... 60 minutes; anything in between blends the two neighbours

Stations newer than the export get no habit (0) and the middle busyness tier. Below, "docks" means
whichever count the model predicts. Walks under 5 minutes use the 5-minute table (the shortest trained).
"""

from __future__ import annotations

import json
import math
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

_APP = Path(__file__).resolve().parent
# v6 (user, 2026-12-10): the v5 trees plus the 5 nearest docks' fill and 15-minute change (both models) and
# e-bikes at the dock (bikes model). MODEL_VERSION=v5 switches back to the v5 files, which stay in the repo.
VERSION = os.environ.get("MODEL_VERSION", "v6" if (_APP / "model_v6" / "trees.txt").is_file() else "v5")
FILES = _APP / f"model_{VERSION}"
FOLDERS = {"docks": FILES, "bikes": _APP / f"model_{VERSION}_bikes"}
BASE_INPUTS = {"missing_history": "missing"}     # meta feature name -> station_inputs key, where they differ
KM_PER_LAT, KM_PER_LON = 110.57, 111.32 * math.cos(math.radians(40.73))   # as the model repo (flat earth)
NEW_YORK = ZoneInfo("America/New_York")
TRIP_LENGTHS = np.arange(5, 65, 5)
BAND_EDGES = [1, 3, 6, 11]                 # docks now: 0 | 1-2 | 3-5 | 6-10 | 11+
WEEKDAY_EDGES, WEEKEND_EDGES = [6, 10, 16, 20], [4, 9, 19]
MIDDLE_TIER = 1
OPEN_AT = 0.5


@dataclass(frozen=True)
class Estimate:
    chance: float          # 0-1: at least one free dock on arrival
    predicted: float       # free docks the trees expect
    low: float             # 80% range of free docks on arrival
    high: float
    modelled: bool = True  # False: a stand-in (no model files), so the page shows no %


def day_type(dow: int) -> int:
    """0 = Mon-Thu, 1 = Friday, 2 = Weekend (Monday is 0)."""
    return 0 if dow <= 3 else 1 if dow == 4 else 2


def situation(dow: int, hour_dec: float) -> int:
    """One of the 14 situations: 5 weekday blocks for Mon-Thu, 5 for Friday, 4 weekend blocks."""
    dt = day_type(dow)
    if dt == 2:
        return 10 + int(np.searchsorted(WEEKEND_EDGES, hour_dec, side="right"))
    return 5 * dt + int(np.searchsorted(WEEKDAY_EDGES, hour_dec, side="right"))


def band(n: float) -> int:
    return int(np.digitize(n, BAND_EDGES))


def blend(minutes: float) -> tuple[int, int, float]:
    """(lower trained length, upper trained length, weight on the upper)."""
    lo = int(np.clip(np.floor(minutes / 5) * 5, 5, 60))
    hi = min(lo + 5, 60)
    return lo, hi, float(np.clip((minutes - lo) / 5, 0, 1))


def label(chance: float) -> str:
    """Factor 21: the % to the nearest 5, e.g. '85%'. No word (user, 2026-12-04)."""
    return f"{int(round(chance * 20) * 5)}%"


class Model:
    """Loaded once, on first use (LightGBM and the tables take ~1 s)."""

    def __init__(self, files: Path = FILES) -> None:
        import lightgbm as lgb

        self.meta = json.loads((files / "meta.json").read_text())
        self.trees = lgb.Booster(model_file=str(files / "trees.txt"))
        z = np.load(files / "tables.npz")
        self.row = {sid: i for i, sid in enumerate(z["station_id"].tolist())}
        self.habit, self.tier = z["habit"], z["tier"]
        self.chance_table = z["chance"].astype("float64") / 10000
        self.low_high = z["low_high"]
        g = self.meta["grid"]
        self.grid = np.round(np.arange(g["start"], g["stop"] + g["step"] / 2, g["step"]), 2)
        self.features = self.meta["features"]
        self.neighbours = self.meta.get("neighbours")          # v6: {"k", "max_meters", "minutes"}
        assert self.meta["trip_lengths"] == TRIP_LENGTHS.tolist() and self.meta["band_edges"] == BAND_EDGES

    def predict(self, rows: np.ndarray) -> np.ndarray:
        """rows: (k, len(features)) in meta["features"] order -> change from docks now."""
        return self.trees.predict(rows)

    def lookup(self, sit: int, h: int, n: float, tier: int, pred: float) -> tuple[float, float, float]:
        hi = int(np.searchsorted(TRIP_LENGTHS, h))
        b = band(n)
        p = float(np.interp(min(pred, self.grid[-1]), self.grid, self.chance_table[sit, hi, b, tier]))
        lo, up = self.low_high[sit, hi, b, tier]
        return p, float(lo), float(up)

    def estimate(self, inputs: list[dict], minutes: list[float]) -> list[Estimate]:
        """One Estimate per (station inputs, minutes until arrival); one call to the trees."""
        rows, plan = [], []
        for x, m in zip(inputs, minutes):
            lo, hi, w = blend(m)
            for h, share in ((lo, 1 - w), (hi, w)):
                rows.append([h if f == "h" else _num(x[BASE_INPUTS.get(f, f)]) for f in self.features])
                plan.append((h, share))
        change = self.predict(np.asarray(rows, dtype="float64")) if rows else []
        out = []
        for k, (x, _) in enumerate(zip(inputs, minutes)):
            cap = x["capacity"]
            c = p = lo = up = 0.0
            for j in (2 * k, 2 * k + 1):
                h, share = plan[j]
                pred = float(np.clip(x["n"] + change[j], 0, cap))
                ch, e_lo, e_hi = self.lookup(x["situation"], h, x["n"], x["tier"], pred)
                c += share * ch
                p += share * pred
                lo += share * float(np.clip(pred + e_lo, 0, cap))
                up += share * float(np.clip(pred + e_hi, 0, cap))
            out.append(Estimate(c, p, lo, up))
        return out


_models: dict[str, Model] = {}
_lock = threading.Lock()


def has_model(count: str = "docks") -> bool:
    return (FOLDERS[count] / "trees.txt").is_file()


def model(count: str = "docks") -> Model:
    with _lock:
        if count not in _models:
            _models[count] = Model(FOLDERS[count])
    return _models[count]


def _num(v) -> float:
    return math.nan if v is None else float(v)


_near_cache: dict[tuple, list[str]] = {}
_near_for: list = [None]          # the station list the cache was built from


def nearest(feed, station, k: int, max_m: float) -> list[str]:
    """The k nearest other docks (capacity > 0) within max_m metres, nearest first. Docks don't move, so
    this is worked out once per station, and afresh when the feed swaps in a new station list."""
    if _near_for[0] is not feed.stations:
        _near_cache.clear()
        _near_for[0] = feed.stations
    key = (station.station_id, k, max_m)
    if key not in _near_cache:
        def metres(s):
            dx = (s.lon - station.lon) * KM_PER_LON * 1000
            dy = (s.lat - station.lat) * KM_PER_LAT * 1000
            return math.hypot(dx, dy)
        near = sorted((metres(s), s.station_id) for s in feed.stations.values()
                      if s.station_id != station.station_id and s.capacity > 0)
        _near_cache[key] = [sid for d, sid in near[:k] if d <= max_m]
    return _near_cache[key]


def neighbour_inputs(feed, station, now: float, count: str, k: int, max_m: float, minutes: int) -> dict:
    """nbr_fill: the neighbours' count / their spaces; nbr_t15: the sum of their changes over `minutes`.
    Only neighbours the feed reports count (as in training: model/v6_inputs.neighbour_arrays); None when
    none qualify, which the trees treat as missing."""
    total = cap = change = 0.0
    seen = changed = 0
    for sid in nearest(feed, station, k, max_m):
        st = feed.status.get(sid)
        if st is None:
            continue
        c = st.docks if count == "docks" else st.bikes
        total += c
        cap += feed.stations[sid].capacity
        seen += 1
        past = feed.count_ago(sid, minutes, now, count)
        if past is not None:
            change += c - past
            changed += 1
    return {"nbr_fill": total / cap if seen and cap > 0 else None, "nbr_t15": change if changed else None}


def station_inputs(feed, station, now: float, count: str = "docks") -> dict:
    """The trees' inputs for one station right now, from the live feed."""
    m = model(count)
    st = feed.status[station.station_id]
    n = float(st.docks if count == "docks" else st.bikes)
    sid = station.station_id
    ago5, ago15 = feed.count_ago(sid, 5, now, count), feed.count_ago(sid, 15, now, count)
    local = datetime.fromtimestamp(now, timezone.utc).astimezone(NEW_YORK)
    hour_dec = local.hour + local.minute / 60
    dt = day_type(local.weekday())
    i = m.row.get(station.station_id)
    extra = {}
    if m.neighbours:
        nb = m.neighbours
        extra = neighbour_inputs(feed, station, now, count, int(nb["k"]), float(nb["max_meters"]), int(nb["minutes"]))
    if "ebikes" in m.features:
        extra["ebikes"] = float(st.ebikes)
    return {**extra,
        "n": n, "capacity": float(station.capacity),
        "trend5": 0.0 if ago5 is None else n - ago5, "trend15": 0.0 if ago15 is None else n - ago15,
        "missing": float(ago5 is None or ago15 is None),
        "habit": 0.0 if i is None else float(m.habit[i, dt, local.hour]),
        "tier": MIDDLE_TIER if i is None else int(m.tier[i]),
        "hour_dec": hour_dec, "day_type": dt, "situation": situation(local.weekday(), hour_dec),
    }


def chances(feed, stations: list, minutes: list[float], now: float) -> list[Estimate]:
    """Free docks: estimate for each station, reached `minutes` from now."""
    return model("docks").estimate([station_inputs(feed, s, now) for s in stations], minutes)


def bike_chances(feed, stations: list, minutes: list[float], now: float) -> list[Estimate]:
    """Bikes to rent: estimate for each station, reached `minutes` from now. Without the bike model's
    files, a dock with a bike now counts as sure (the app's behaviour before the bike model)."""
    if not has_model("bikes"):
        out = []
        for s in stations:
            b = float(feed.status[s.station_id].bikes)
            out.append(Estimate(1.0 if b > 0 else 0.0, b, b, b, modelled=False))
        return out
    return model("bikes").estimate([station_inputs(feed, s, now, "bikes") for s in stations], minutes)
