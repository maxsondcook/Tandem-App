"""Tandem: Flask backend for the one-page app.

Serves the built React page, a small sample from the stations table, and /api/check, which
applies model v1 (app/model.py) to the rider's destination dock.

Live routes (/api/live, /api/plan, /api/reroute) use the in-memory Citi Bike feed
(app/live.py), which a background thread keeps current. Set LIVE_FEED=0 to turn it off.
"""

import os
import threading
import time
from collections import defaultdict, deque
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from app import budget, db
from app.live import feed
from app.model import MINUTES_AHEAD, decide, minutes_after_4pm, predict_docks
from app.planner import check_reroute, end_route, plan_trip
from app.routing import geocode, geocode_place_id, get_router, google_key, meters_between, suggest

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "frontend" / "dist"
# The Vite dev server serves the page in development. This is the production build,
# or the source index.html when the build is not present (tests, first clone).
PAGE_DIR = DIST_DIR if (DIST_DIR / "index.html").is_file() else ROOT / "frontend"

app = Flask(__name__)


@app.get("/")
def index():
    return send_from_directory(PAGE_DIR, "index.html")


@app.get("/assets/<path:name>")
def frontend_assets(name):
    return send_from_directory(DIST_DIR / "assets", name)


@app.get("/api/health")
def health():
    """Railway healthcheck: is the database reachable?"""
    try:
        db.fetch_all("SELECT 1")
    except Exception as exc:  # report, don't crash, so the page can show what's wrong
        return jsonify(ok=False, error=str(exc)), 503
    return jsonify(ok=True)


@app.get("/api/sample")
def sample():
    """Three rows and three columns from the stations table."""
    columns = ["short_name", "name", "capacity"]
    try:
        rows = db.fetch_all(f"SELECT {', '.join(columns)} FROM stations ORDER BY short_name LIMIT 3")
    except Exception as exc:
        return jsonify(error=str(exc)), 503
    # Send rows as lists in column order (JSON object keys get sorted alphabetically).
    return jsonify(table="stations", columns=columns, rows=[[r[c] for c in columns] for r in rows])


@app.get("/api/docks")
def docks():
    """Every dock (station) a rider can pick as their destination."""
    try:
        rows = db.fetch_all("SELECT station_id, name FROM stations ORDER BY name")
    except Exception as exc:
        return jsonify(error=str(exc)), 503
    return jsonify(rows)


# The destination's latest recorded status, plus its free docks 15 minutes before that.
LATEST_STATUS_SQL = """
    SELECT s.name, s.capacity, s.lat::float AS lat, s.lon::float AS lon,
           st.fetched_at, st.docks_available,
           (SELECT e.docks_available FROM station_status e
             WHERE e.station_id = s.station_id AND e.fetched_at <= st.fetched_at - interval '15 minutes'
             ORDER BY e.fetched_at DESC LIMIT 1) AS docks_15_ago
    FROM stations s
    JOIN station_status st ON st.station_id = s.station_id
    WHERE s.station_id = %(station_id)s
    ORDER BY st.fetched_at DESC
    LIMIT 1
"""


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Straight-line (haversine) distance in km."""
    lat1, lon1, lat2, lon2 = map(radians, (lat1, lon1, lat2, lon2))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * asin(sqrt(h))


@app.post("/api/check")
def check():
    """Rider's location + destination dock -> model v1 prediction -> pick a new dock or head there."""
    body = request.get_json(silent=True) or {}
    try:
        lat, lon = float(body["lat"]), float(body["lon"])
        station_id = str(body["station_id"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Send lat, lon and station_id."), 400
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify(error="lat/lon out of range."), 400

    try:
        rows = db.fetch_all(LATEST_STATUS_SQL, {"station_id": station_id})
    except Exception as exc:
        return jsonify(error=str(exc)), 503
    if not rows:
        return jsonify(error="No recorded status for that dock."), 404
    s = rows[0]

    change_15 = 0 if s["docks_15_ago"] is None else s["docks_available"] - s["docks_15_ago"]
    predicted = predict_docks(s["docks_available"], change_15, s["capacity"], minutes_after_4pm(s["fetched_at"]))
    return jsonify(
        dock=s["name"],
        as_of=s["fetched_at"].isoformat(),
        docks_now=s["docks_available"],
        predicted_docks=round(predicted, 1),
        minutes_ahead=MINUTES_AHEAD,
        km_from_you=round(km_between(lat, lon, s["lat"], s["lon"]), 2),
        **decide(predicted),
    )


# ---- live data ---------------------------------------------------------------

if os.environ.get("LIVE_FEED", "1") == "1":
    feed.start()

# Routes below may call Google (paid per request), so cap each client.
# Typing fires a suggestion lookup every few keystrokes, so it gets its own, larger allowance.
RATE_LIMIT = int(os.environ.get("RATE_LIMIT_PER_MIN", "30"))
SUGGEST_RATE_LIMIT = int(os.environ.get("SUGGEST_RATE_LIMIT_PER_MIN", "90"))
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def _rate_limited(bucket: str = "api") -> bool:
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()
    limit = SUGGEST_RATE_LIMIT if bucket == "suggest" else RATE_LIMIT
    now = time.time()
    with _hits_lock:
        q = _hits[(bucket, ip)]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


def _point(obj) -> tuple[float, float]:
    """{lat, lon} -> (lat, lon), validated. Raises ValueError."""
    if not isinstance(obj, dict):
        raise ValueError("expected {lat, lon}")
    lat, lon = float(obj["lat"]), float(obj["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("lat/lon out of range")
    return lat, lon


class PlaceNotFound(Exception):
    pass


def _place(obj) -> tuple[tuple[float, float], str | None]:
    """{address}, {place_id} or {lat, lon[, label]} -> ((lat, lon), label).

    place_id and lat/lon+label come from a picked suggestion. Raises ValueError / PlaceNotFound."""
    if isinstance(obj, dict) and "place_id" in obj:
        place_id = str(obj["place_id"]).strip()
        if not place_id or len(place_id) > 300:
            raise ValueError("place_id must be 1-300 characters")
        found = geocode_place_id(place_id, google_key())
        if not found:
            raise PlaceNotFound("Couldn't find that place; try typing the address again.")
        return (found["lat"], found["lon"]), found["label"]
    if isinstance(obj, dict) and "address" in obj:
        address = str(obj["address"]).strip()
        if not address or len(address) > 200:
            raise ValueError("address must be 1-200 characters")
        found = geocode(address, google_key())
        if not found:
            raise PlaceNotFound(f"Couldn't find \"{address}\" in New York City.")
        return (found["lat"], found["lon"]), found["label"]
    label = obj.get("label") if isinstance(obj, dict) else None
    return _point(obj), (str(label)[:120] if label else None)


def _feed_ready():
    if not feed.status:
        return jsonify(error="Live Citi Bike data isn't loaded yet; try again in a few seconds.",
                       live=feed.summary()), 503
    return None


@app.get("/api/config")
def config():
    """Browser map key. GOOGLE_MAPS_BROWSER_KEY (restricted to your website) is preferred; the
    server key is only handed out when the page is opened on localhost, for local testing."""
    key = os.environ.get("GOOGLE_MAPS_BROWSER_KEY")
    if not key and request.host.split(":")[0] in ("localhost", "127.0.0.1"):
        key = google_key()
    if key and not budget.spend("map_loads"):
        key = None                                 # over today's budget: page uses OpenStreetMap
    return jsonify(maps_browser_key=key or None)


@app.get("/api/live")
def live():
    """How fresh the in-memory Citi Bike data is."""
    return jsonify({**feed.summary(), "google_maps": bool(google_key()), "google_budget": budget.summary()})


@app.get("/api/live/docks")
def live_docks():
    """Every dock in the live feed, for the destination picker."""
    if (busy := _feed_ready()):
        return busy
    docks = sorted((s for s in feed.stations.values() if s.station_id in feed.status), key=lambda s: s.name)
    return jsonify([{"station_id": s.station_id, "name": s.name, "lat": s.lat, "lon": s.lon} for s in docks])


@app.get("/api/live/nearby")
def live_nearby():
    """The closest docks to a point, with live bikes / open docks."""
    try:
        here = _point(request.args)
        k = max(1, min(int(request.args.get("k", 5)), 25))
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send lat and lon ({exc})."), 400
    if (busy := _feed_ready()):
        return busy
    near = sorted(feed.stations.values(), key=lambda s: meters_between(here, (s.lat, s.lon)))
    out = []
    for s in near:
        st = feed.status.get(s.station_id)
        if st is None:
            continue
        out.append({"station_id": s.station_id, "name": s.name, "lat": s.lat, "lon": s.lon,
                    "meters": round(meters_between(here, (s.lat, s.lon))), "bikes": st.bikes,
                    "ebikes": st.ebikes, "docks": st.docks, "capacity": s.capacity,
                    "docks_change_15": feed.docks_change(s.station_id)})
        if len(out) == k:
            break
    return jsonify(out)


@app.post("/api/geocode")
def geocode_address():
    """Address text -> lat/lon (Google Geocoding with a key, else OpenStreetMap)."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    address = str((request.get_json(silent=True) or {}).get("address", "")).strip()
    if not address or len(address) > 200:
        return jsonify(error="Send an address (up to 200 characters)."), 400
    try:
        found = geocode(address, google_key())
    except Exception as exc:
        return jsonify(error=f"Address lookup failed: {exc}"), 502
    return (jsonify(found), 200) if found else (jsonify(error="Couldn't find that address."), 404)


@app.get("/api/suggest")
def suggest_places():
    """?q=partial address -> up to 5 matching places in NYC, each with city + ZIP to pick from."""
    q = request.args.get("q", "").strip()
    session = request.args.get("session", "")[:64] or None
    if len(q) > 200:
        return jsonify(error="Query must be up to 200 characters."), 400
    if len(q) < 3:
        return jsonify([])
    if _rate_limited("suggest"):
        return jsonify(error="Too many requests; wait a minute."), 429
    try:
        return jsonify(suggest(q, google_key(), session=session))
    except Exception as exc:
        return jsonify(error=f"Suggestions unavailable: {exc}"), 502


@app.post("/api/place")
def place_details():
    """{place_id} of a picked Google suggestion -> {lat, lon, label, address} (address has the ZIP)."""
    if _rate_limited("suggest"):
        return jsonify(error="Too many requests; wait a minute."), 429
    place_id = str((request.get_json(silent=True) or {}).get("place_id", "")).strip()
    if not place_id or len(place_id) > 300:
        return jsonify(error="Send a place_id."), 400
    try:
        found = geocode_place_id(place_id, google_key())
    except Exception as exc:
        return jsonify(error=f"Place lookup failed: {exc}"), 502
    return (jsonify(found), 200) if found else (jsonify(error="Couldn't find that place."), 404)


@app.post("/api/plan")
def plan():
    """origin / destination as {address} or {lat, lon} -> start dock, end dock and route."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    if (busy := _feed_ready()):
        return busy
    body = request.get_json(silent=True) or {}
    try:
        origin, origin_label = _place(body.get("origin"))
        destination, dest_label = _place(body.get("destination"))
    except PlaceNotFound as exc:
        return jsonify(error=str(exc)), 404
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send a start and a destination ({exc})."), 400
    except Exception as exc:
        return jsonify(error=f"Address lookup failed: {exc}"), 502
    result = plan_trip(feed, get_router(), origin, destination)
    if "error" in result:
        return jsonify(result), 404
    result["origin"] = {"lat": origin[0], "lon": origin[1], "label": origin_label}
    result["destination"] = {"lat": destination[0], "lon": destination[1], "label": dest_label}
    return jsonify(result)


@app.post("/api/end-route")
def chosen_end_route():
    """The rider picked another drop-off dock: {start:{lat,lon}, station_id, destination:{lat,lon}}
    -> bike and walk legs to it."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    body = request.get_json(silent=True) or {}
    try:
        start, destination = _point(body.get("start")), _point(body.get("destination"))
        station_id = str(body["station_id"])
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send start, destination and station_id ({exc})."), 400
    if (busy := _feed_ready()):
        return busy
    result = end_route(feed, get_router(), start, station_id, destination)
    return jsonify(result), 404 if "error" in result else 200


@app.post("/api/reroute")
def reroute():
    """Mid-ride: {position:{lat,lon}, station_id, destination:{lat,lon}} -> keep going or switch dock.

    {"pretend_full": true} acts as if the dock just filled up (test page's reroute button)."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    body = request.get_json(silent=True) or {}
    try:
        position, destination = _point(body.get("position")), _point(body.get("destination"))
        station_id = str(body["station_id"])
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send position, destination and station_id ({exc})."), 400
    if (busy := _feed_ready()):
        return busy
    return jsonify(check_reroute(feed, get_router(), position, station_id, destination,
                                 pretend_full=body.get("pretend_full") is True))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
