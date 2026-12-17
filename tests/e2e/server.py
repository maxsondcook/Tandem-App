"""Test server for the screen tests: the real app (app/main.py, serving frontend/dist) in a fake world.

The world is the ride runner's: a scripted Citi Bike feed, the % from the scenario, places from the city
file, no Google, no network. Two extra routes, only in this script and never in the real app, let a
test set the scenario and move the fake clock:

    POST /__test/scenario  {"ride": "R09"}  or  {"spec": {...ride-file fields...}}  (default: plain grid)
    POST /__test/advance   {"minutes": 3}
    GET  /__test/route-options   the route options each bike leg was planned with, oldest first

Extra scenario fields, only here: "road_notes": [{kind, text}, ...] makes every bike leg come back
checked with those notes (the fake world has no Google, so route options can't pick a real route).
"parking": [[lat, lon, kind, count, label], ...] is the bike parking My bike can use (default: none, so
the real NYC racks in app/roads/parking.json never change a screen test).

Run by Playwright (playwright.config.js). Listens on 127.0.0.1 only.
"""

import os
import sys
import threading
from pathlib import Path

os.environ["LIVE_FEED"] = "0"
os.environ["WEATHER"] = "0"              # screen tests keep today's plan, with no weather note
os.environ.pop("GOOGLE_MAPS_API_KEY", None)
os.environ.pop("GOOGLE_MAPS_BROWSER_KEY", None)
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "rides")]

import pytest  # noqa: E402  (for MonkeyPatch: patches are undone when a new scenario starts)
import yaml  # noqa: E402
from flask import jsonify, request  # noqa: E402

from app import main, parking, route_options  # noqa: E402
from ride_runner import CITIES, RIDES, Rider  # noqa: E402

if not (ROOT / "frontend" / "dist" / "index.html").is_file():
    sys.exit("Build the page first: npm --prefix frontend run build")

_lock = threading.Lock()
_state = {"mp": None, "rider": None, "options": []}


def use(spec: dict) -> None:
    spec = dict(spec)
    spec.setdefault("name", "screen test")
    spec["_city"] = yaml.safe_load((CITIES / f"{spec.get('city', 'grid')}.yaml").read_text())
    spec["_file"] = "e2e"
    spec.setdefault("steps", [])
    with _lock:
        if _state["mp"]:
            _state["mp"].undo()
        mp = pytest.MonkeyPatch()
        _state["mp"], _state["rider"], _state["options"] = mp, Rider(spec, mp), []
        notes, real = spec.get("road_notes"), route_options.choose_bike_leg

        def bike_leg(inner, a, b, options, roads, when):
            _state["options"].append({"avoid_cobblestone": options.avoid_cobblestone, "prefer": options.prefer})
            if notes is None:
                return real(inner, a, b, options, roads, when)
            return {**inner.leg(a, b, "BICYCLE"), "checked": True, "road_notes": notes}
        mp.setattr(route_options, "choose_bike_leg", bike_leg)
        mp.setattr(parking, "_parking", parking.parse({"spots": spec.get("parking") or []}))


@main.app.post("/__test/scenario")
def scenario():
    body = request.get_json(silent=True) or {}
    if "ride" in body:
        path = next(RIDES.glob(f"{body['ride']}*.yaml"), None)
        if path is None:
            return jsonify(error=f"no ride {body['ride']}"), 404
        use(yaml.safe_load(path.read_text()))
    else:
        use(body.get("spec") or {})
    return jsonify(ok=True)


@main.app.get("/__test/route-options")
def seen_options():
    return jsonify(_state["options"])


@main.app.post("/__test/advance")
def advance():
    minutes = float((request.get_json(silent=True) or {}).get("minutes", 0))
    with _lock:
        _state["rider"].world.advance(minutes)
        t = _state["rider"].world.t
    return jsonify(minute=t)


if __name__ == "__main__":
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)   # no line per request
    use({})
    port = int(os.environ.get("E2E_PORT", "8765"))
    main.app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
