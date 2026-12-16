"""Tandem: Flask backend for the one-page app.

Serves the built React page and a small sample from the stations table (/api/sample, /api/docks).

Live routes (/api/live, /api/plan, /api/reroute, /api/reroute-start) use the in-memory Citi Bike feed
(app/live.py), which a background thread keeps current. Set LIVE_FEED=0 to turn it off.
"""

import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from app import budget, checkins, db, roads, share
from app.live import feed
from app.planner import (MAX_LEAVE_IN_MIN, check_reroute, end_route, own_bike_route, plan_trip,
                         recheck_start, reroute_start, walk_route)
from app.route_options import OptionsRouter, parse_options
from app.routing import geocode, geocode_place_id, get_router, google_key, meters_between, suggest
from app.weather import attach_weather

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "frontend" / "dist"
# The Vite dev server serves the page in development. This is the production build,
# or the source index.html when the build is not present (tests, first clone).
PAGE_DIR = DIST_DIR if (DIST_DIR / "index.html").is_file() else ROOT / "frontend"

app = Flask(__name__)


@app.get("/")
def index():
    return send_from_directory(PAGE_DIR, "index.html")


@app.get("/s/<share_id>")
def share_page(share_id):
    """A friend's page for a shared ETA (Share my ETA): the same one-page app, which reads the id from
    the path. The link is what lets someone follow the ride, so it isn't cached or passed on."""
    res = send_from_directory(PAGE_DIR, "index.html")
    res.headers["Cache-Control"] = "no-store"
    res.headers["Referrer-Policy"] = "no-referrer"
    res.headers["X-Robots-Tag"] = "noindex"
    return res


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


# ---- live data ---------------------------------------------------------------

if os.environ.get("LIVE_FEED", "1") == "1":
    feed.start()
    roads.start_daily_refresh()   # closures, crashes, potholes for route options; ROAD_DATA=0 turns it off

# Routes below may call Google (paid per request), so cap each client.
# Typing fires a suggestion lookup every few keystrokes, so it gets its own, larger allowance.
RATE_LIMIT = int(os.environ.get("RATE_LIMIT_PER_MIN", "30"))
SUGGEST_RATE_LIMIT = int(os.environ.get("SUGGEST_RATE_LIMIT_PER_MIN", "90"))
# Share my ETA: the rider's page sends a position every few seconds and each friend's page reads every
# few seconds (no Google calls), so it gets a larger allowance of its own.
SHARE_RATE_LIMIT = int(os.environ.get("SHARE_RATE_LIMIT_PER_MIN", "120"))
_hits: dict[tuple[str, str], deque] = defaultdict(deque)
_hits_lock = threading.Lock()


def _rate_limited(bucket: str = "api") -> bool:
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "?").split(",")[0].strip()
    limit = {"suggest": SUGGEST_RATE_LIMIT, "share": SHARE_RATE_LIMIT}.get(bucket, RATE_LIMIT)
    now = time.time()
    with _hits_lock:
        q = _hits[(bucket, ip)]
        while q and q[0] < now - 60:
            q.popleft()
        if len(q) >= limit:
            return True
        q.append(now)
        return False


def _body() -> dict:
    """The JSON request body as a dict; anything else (a number, a list, bad JSON) counts as empty."""
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _point(obj) -> tuple[float, float]:
    """{lat, lon} -> (lat, lon), validated. Raises ValueError."""
    if not isinstance(obj, dict):
        raise ValueError("expected {lat, lon}")
    lat, lon = float(obj["lat"]), float(obj["lon"])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("lat/lon out of range")
    return lat, lon


MAX_EXCLUDE = 50


def _exclude(body) -> frozenset[str]:
    """Station ids the rider reported this ride ("No bike" / "Dock is full"). Raises ValueError."""
    raw = body.get("exclude") or []
    if not isinstance(raw, list) or len(raw) > MAX_EXCLUDE:
        raise ValueError(f"exclude must be a list of up to {MAX_EXCLUDE} station ids")
    out = set()
    for sid in raw:
        if not isinstance(sid, str) or not 0 < len(sid) <= 64:
            raise ValueError("each excluded station id must be a string of 1-64 characters")
        out.add(sid)
    return frozenset(out)


def _leave_in(body) -> float:
    """Plan ahead: minutes from now the rider will set off, 0 (now) to MAX_LEAVE_IN_MIN. Raises ValueError."""
    raw = body.get("leave_in", 0)
    if raw is None:
        return 0.0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("leave_in must be a number of minutes")
    if not 0 <= raw <= MAX_LEAVE_IN_MIN:
        raise ValueError(f"leave_in must be 0 to {MAX_LEAVE_IN_MIN} minutes")
    return float(raw)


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
    """How fresh the in-memory Citi Bike data is, and which commit is deployed (Railway sets
    RAILWAY_GIT_COMMIT_SHA), so the after-deploy check (scripts/smoke.py) knows the new version is live."""
    return jsonify({**feed.summary(), "google_maps": bool(google_key()), "google_budget": budget.summary(),
                    "roads": roads.roads().summary() if roads._roads is not None else None,
                    "version": os.environ.get("RAILWAY_GIT_COMMIT_SHA", "")[:12]})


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
    address = str(_body().get("address", "")).strip()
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
    place_id = str(_body().get("place_id", "")).strip()
    if not place_id or len(place_id) > 300:
        return jsonify(error="Send a place_id."), 400
    try:
        found = geocode_place_id(place_id, google_key())
    except Exception as exc:
        return jsonify(error=f"Place lookup failed: {exc}"), 502
    return (jsonify(found), 200) if found else (jsonify(error="Couldn't find that place."), 404)


def _options_router(body: dict):
    """The router with the rider's route options (docs/prd-route-options.md) applied to bike legs.
    ValueError if "route_options" is malformed."""
    return OptionsRouter(get_router(), parse_options(body.get("route_options")))


def _bad_options(exc: ValueError):
    return jsonify(error=f"Bad route_options: {exc}"), 400


@app.post("/api/plan")
def plan():
    """origin / destination as {address} or {lat, lon} -> start dock, end dock and route.
    Optional leave_in: plan for a rider who sets off that many minutes from now (plan ahead, 0-30).

    A live forecast may add one weather note and prefer Just walk. If that request fails
    or is slow, the plan is unchanged: no weather note and no error."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    if (busy := _feed_ready()):
        return busy
    body = _body()
    try:
        router = _options_router(body)
    except ValueError as exc:
        return _bad_options(exc)
    try:
        leave_in = _leave_in(body)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    try:
        origin, origin_label = _place(body.get("origin"))
        destination, dest_label = _place(body.get("destination"))
    except PlaceNotFound as exc:
        return jsonify(error=str(exc)), 404
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send a start and a destination ({exc})."), 400
    except Exception as exc:
        return jsonify(error=f"Address lookup failed: {exc}"), 502
    later = {"leave_in": leave_in} if leave_in else {}
    result = plan_trip(feed, router, origin, destination, **later)
    if "error" in result:
        return jsonify(result), 404
    attach_weather(result, origin, destination, time.time() + leave_in * 60 if leave_in else None)
    result["origin"] = {"lat": origin[0], "lon": origin[1], "label": origin_label}
    result["destination"] = {"lat": destination[0], "lon": destination[1], "label": dest_label}
    return jsonify(result)


@app.post("/api/own-bike")
def own_bike():
    """My bike mode: origin / destination as /api/plan takes them -> ride to bike parking near the
    destination, then walk (or ride to the door when there is none). Same route_options and leave_in as
    /api/plan; park_id picks another spot from the plan's parking options. Needs no Citi Bike feed, so
    it works while the feed is down. Also used mid-ride to reroute from the rider's position when they
    leave the route."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    body = _body()
    try:
        router = _options_router(body)
    except ValueError as exc:
        return _bad_options(exc)
    try:
        leave_in = _leave_in(body)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    try:
        origin, origin_label = _place(body.get("origin"))
        destination, dest_label = _place(body.get("destination"))
    except PlaceNotFound as exc:
        return jsonify(error=str(exc)), 404
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send a start and a destination ({exc})."), 400
    except Exception as exc:
        return jsonify(error=f"Address lookup failed: {exc}"), 502
    park_id = body.get("park_id")
    if park_id is not None and (isinstance(park_id, bool) or not isinstance(park_id, int) or park_id < 0):
        return jsonify(error="park_id must be a spot id from the plan"), 400
    result = own_bike_route(router, origin, destination, leave_in, park_id=park_id)
    if "error" in result:
        return jsonify(result), 400
    if body.get("weather", True) is not False:   # a mid-ride reroute skips the forecast
        attach_weather(result, origin, destination, time.time() + leave_in * 60 if leave_in else None)
    result["origin"] = {"lat": origin[0], "lon": origin[1], "label": origin_label}
    result["destination"] = {"lat": destination[0], "lon": destination[1], "label": dest_label}
    return jsonify(result)


@app.post("/api/checkin")
def dock_checkin():
    """Was there a bike / was there room: {kind: pick|drop, station_id, outcome: yes|no, shown_pct,
    minutes_ahead, simulated} -> saved next to the % shown (app/checkins.py). No rider data is stored."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    try:
        checkin = checkins.parse(_body())
    except ValueError as exc:
        return jsonify(error=f"Bad check-in: {exc}."), 400
    try:
        checkins.record(checkin)
    except Exception:
        return jsonify(saved=False, error="Couldn't save the check-in right now."), 503
    return jsonify(saved=True)


@app.get("/api/checkins/summary")
def checkin_summary():
    """How often each % band was right on real rides. ?simulated=1 also counts simulated rides."""
    try:
        return jsonify(checkins.summary(include_simulated=request.args.get("simulated") == "1"))
    except Exception:
        return jsonify(error="Check-ins are not available right now."), 503


_SHARE_GONE = "This ride is over, or the link has ended."


def _no_store(res):
    res.headers["Cache-Control"] = "no-store"
    return res


@app.post("/api/share")
def share_create():
    """Share my ETA (app/share.py): {legs, destination, start_dock, end_dock, arrive_at, simulated, leg,
    position?} -> {id, key, path}. Only the rider's page gets the key; the link is /s/<id>."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    try:
        s = share.store.create(_body())
    except ValueError as exc:
        return jsonify(error=f"Couldn't share this trip: {exc}."), 400
    except OverflowError as exc:
        return jsonify(error=str(exc)), 503
    return _no_store(jsonify(id=s.id, key=s.key, path=f"/s/{s.id}", expires_at=round(s.expires_at()))), 201


@app.post("/api/share/<share_id>/position")
def share_position(share_id):
    """The rider's page: {key, lat, lon, heading?, seconds_left?, leg?, arrived?, legs?, end_dock?}."""
    if _rate_limited("share"):
        return jsonify(error="Too many requests; wait a minute."), 429
    body = _body()
    try:
        s = share.store.update(share_id, body.get("key"), body)
    except share.ShareGone:
        return jsonify(error=_SHARE_GONE, ended=True), 410
    except share.WrongKey:
        return jsonify(error="Only the rider's phone can update this link."), 403
    except ValueError as exc:
        return jsonify(error=f"Bad position: {exc}."), 400
    return _no_store(jsonify(ok=True, arrived=s.arrived_at is not None, expires_at=round(s.expires_at())))


@app.post("/api/share/<share_id>/end")
def share_end(share_id):
    """The rider tapped Stop: {key}. The link ends now."""
    if _rate_limited("share"):
        return jsonify(error="Too many requests; wait a minute."), 429
    try:
        share.store.end(share_id, _body().get("key"))
    except share.ShareGone:
        return jsonify(ok=True, ended=True)          # already over: nothing to stop
    except share.WrongKey:
        return jsonify(error="Only the rider's phone can stop this link."), 403
    return jsonify(ok=True, ended=True)


@app.get("/api/share/<share_id>")
def share_view(share_id):
    """The friend's page: where the rider is, the route left, and when they'll arrive. No key needed."""
    if _rate_limited("share"):
        return jsonify(error="Too many requests; wait a minute."), 429
    try:
        return _no_store(jsonify(share.store.view(share_id)))
    except share.ShareGone:
        return _no_store(jsonify(error=_SHARE_GONE, ended=True)), 404


@app.post("/api/end-route")
def chosen_end_route():
    """The rider picked another drop-off dock: {start:{lat,lon}, station_id, destination:{lat,lon}}
    -> bike and walk legs to it."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    body = _body()
    try:
        router = _options_router(body)
    except ValueError as exc:
        return _bad_options(exc)
    try:
        start, destination = _point(body.get("start")), _point(body.get("destination"))
        station_id = str(body["station_id"])
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send start, destination and station_id ({exc})."), 400
    if (busy := _feed_ready()):
        return busy
    result = end_route(feed, router, start, station_id, destination)
    return jsonify(result), 404 if "error" in result else 200


@app.post("/api/walk-route")
def just_walk_route():
    """The rider chose "just walk": {origin:{lat,lon}, destination:{lat,lon}} -> one walking leg."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    body = _body()
    try:
        origin, destination = _point(body.get("origin")), _point(body.get("destination"))
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send origin and destination ({exc})."), 400
    return jsonify(walk_route(get_router(), origin, destination))


@app.post("/api/reroute")
def reroute():
    """Mid-ride: {position:{lat,lon}, station_id, destination:{lat,lon}, exclude?:[ids]} -> keep going
    or switch dock.

    {"dock_full": true}: the rider tapped "Dock is full" at the dock -> reroute now.
    {"pretend_full": true}: the test page's "Pretend my dock filled up" button (same reroute).
    exclude: docks the rider reported earlier this ride; never offered again."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    body = _body()
    try:
        router = _options_router(body)
    except ValueError as exc:
        return _bad_options(exc)
    try:
        position, destination = _point(body.get("position")), _point(body.get("destination"))
        station_id = str(body["station_id"])
        exclude = _exclude(body)
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send position, destination and station_id ({exc})."), 400
    if (busy := _feed_ready()):
        return busy
    return jsonify(check_reroute(feed, router, position, station_id, destination,
                                 pretend_full=body.get("pretend_full") is True,
                                 dock_full=body.get("dock_full") is True, exclude=exclude))


@app.post("/api/reroute-start")
def reroute_pickup():
    """At the pick-up dock, the rider tapped "No bike": {position:{lat,lon}, station_id,
    destination:{lat,lon}, exclude?:[ids]} -> a new plan from where they stand (new pick-up dock with
    bikes, walk to it, best drop-off), never using a reported dock.
    walking: true (+ end_id?: the drop-off to keep) -> the check while the rider walks to the dock: keep it unless the drop-off rule says
    switch ({reroute: false, chance_bike} or the same reroute answer)."""
    if _rate_limited():
        return jsonify(error="Too many requests; wait a minute."), 429
    body = _body()
    try:
        router = _options_router(body)
    except ValueError as exc:
        return _bad_options(exc)
    try:
        position, destination = _point(body.get("position")), _point(body.get("destination"))
        station_id = str(body["station_id"])
        exclude = _exclude(body)
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=f"Send position, destination and station_id ({exc})."), 400
    if (busy := _feed_ready()):
        return busy
    walking = body.get("walking") is True
    if walking:
        # end_id: the drop-off the rider is heading for; a switch keeps it (user, 2026-12-05).
        end_id = body.get("end_id")
        end_id = str(end_id) if isinstance(end_id, (str, int)) and str(end_id) else None
        result = recheck_start(feed, router, position, station_id, destination, exclude, end_id=end_id)
    else:
        result = reroute_start(feed, router, position, station_id, destination, exclude)
    if result.get("reroute"):
        result["plan"]["origin"] = {"lat": position[0], "lon": position[1], "label": None}
        result["plan"]["destination"] = {"lat": destination[0], "lon": destination[1], "label": None}
    return jsonify(result)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=True)
