"""Dock check-ins: was there a bike / was there room, next to the % the app showed.

Every answer is a real-world check of the %: the model repo can only score against the Citi Bike feed,
which doesn't know about a broken dock or a bike nobody can unlock. With enough answers, the summary
says how often each % band was right on actual rides ("when we said 90%+, there was room 93 times in 100").

Where answers come from:
  - a real ride (GPS guidance on a phone): at the drop-off dock the page asks "Was there room?"
  - the simulated ride: "Got a bike" / "No bike" / "End ride" / "Dock is full". These are marked
    simulated and left out of the summary unless asked for, since nobody is really at the dock.

Nothing about the rider is stored: no position, no address, no IP. Only the dock, the answer, the %, the
time, and how many minutes ahead the % was for.
"""

from __future__ import annotations

import threading

from app import db

KINDS = {"pick": "bike", "drop": "room"}          # kind -> what the question was about
OUTCOMES = {"yes", "no"}
BANDS = [(0, 49), (50, 69), (70, 89), (90, 100)]  # % bands for the summary

TABLE = """
CREATE TABLE IF NOT EXISTS dock_checkins (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    station_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('pick', 'drop')),
    outcome text NOT NULL CHECK (outcome IN ('yes', 'no')),
    shown_pct integer CHECK (shown_pct BETWEEN 0 AND 100),
    minutes_ahead real CHECK (minutes_ahead >= 0),
    simulated boolean NOT NULL
)"""

_ready = False
_lock = threading.Lock()


def _ensure_table() -> None:
    """Create the table the first time it's needed (CREATE IF NOT EXISTS: never touches existing rows)."""
    global _ready
    with _lock:
        if not _ready:
            db.execute(TABLE)
            _ready = True


def parse(body: dict) -> dict:
    """A check-in from the page, checked. Raises ValueError with a plain message."""
    kind = body.get("kind")
    outcome = body.get("outcome")
    station_id = body.get("station_id")
    if kind not in KINDS:
        raise ValueError("kind must be 'pick' or 'drop'")
    if outcome not in OUTCOMES:
        raise ValueError("outcome must be 'yes' or 'no'")
    if not isinstance(station_id, str) or not station_id or len(station_id) > 100:
        raise ValueError("station_id is required")
    pct = body.get("shown_pct")
    if pct is not None and (isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 <= pct <= 100):
        raise ValueError("shown_pct must be 0-100")
    ahead = body.get("minutes_ahead")
    if ahead is not None and (isinstance(ahead, bool) or not isinstance(ahead, (int, float)) or not 0 <= ahead <= 240):
        raise ValueError("minutes_ahead must be 0-240")
    return {"station_id": station_id, "kind": kind, "outcome": outcome,
            "shown_pct": None if pct is None else round(pct), "minutes_ahead": ahead,
            "simulated": bool(body.get("simulated", False))}


def record(checkin: dict) -> None:
    _ensure_table()
    db.execute(
        "INSERT INTO dock_checkins (station_id, kind, outcome, shown_pct, minutes_ahead, simulated) "
        "VALUES (%(station_id)s, %(kind)s, %(outcome)s, %(shown_pct)s, %(minutes_ahead)s, %(simulated)s)",
        checkin)


def summarize(rows: list[dict]) -> dict:
    """rows: {kind, outcome, shown_pct} -> for each kind and % band, how often the answer was yes."""
    out = []
    for kind, about in KINDS.items():
        for lo, hi in BANDS:
            band = [r for r in rows if r["kind"] == kind and r["shown_pct"] is not None and lo <= r["shown_pct"] <= hi]
            yes = sum(r["outcome"] == "yes" for r in band)
            out.append({"kind": kind, "about": about, "band": f"{lo}-{hi}%", "answers": len(band), "yes": yes,
                        "share_yes": round(100 * yes / len(band)) if band else None})
    return {"answers": len(rows), "bands": out}


def summary(include_simulated: bool = False) -> dict:
    _ensure_table()
    rows = db.fetch_all(
        "SELECT kind, outcome, shown_pct FROM dock_checkins" + ("" if include_simulated else " WHERE NOT simulated"))
    return {**summarize(rows), "includes_simulated": include_simulated}
