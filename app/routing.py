"""Travel times, route lines and address lookup.

With GOOGLE_MAPS_API_KEY set, walking and biking times and route lines come from the Google
Routes API, and addresses are looked up with the Geocoding API. Without a key, times are
estimated from straight-line distance, routes are drawn as straight lines, and addresses go
to OpenStreetMap's free Nominatim service (max 1 request/second, fine for local testing).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from math import asin, cos, radians, sin, sqrt

from app import budget

log = logging.getLogger(__name__)

Point = tuple[float, float]  # (lat, lon)

WALK_M_PER_MIN = 80.0    # ~4.8 km/h
BIKE_M_PER_MIN = 230.0   # ~14 km/h, a relaxed Citi Bike pace
DETOUR = 1.3             # street grid vs. straight line

ROUTES_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
DIRECTIONS_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NYC_VIEWBOX = "-74.259,40.917,-73.700,40.477"
USER_AGENT = "Tandem/1.0 (student project)"
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
NYC_BOUNDS = "40.477,-74.259|40.917,-73.700"


def meters_between(a: Point, b: Point) -> float:
    """Straight-line (haversine) distance in meters."""
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * asin(sqrt(h))


def decode_polyline(encoded: str) -> list[Point]:
    """Google's encoded polyline format -> [(lat, lon), ...]."""
    points, index, lat, lon = [], 0, 0, 0
    while index < len(encoded):
        for is_lon in (False, True):
            shift = result = 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if is_lon:
                lon += delta
            else:
                lat += delta
        points.append((lat / 1e5, lon / 1e5))
    return points


class StraightLineRouter:
    name = "straight-line estimate"

    def leg(self, a: Point, b: Point, mode: str) -> dict:
        return {"path": [a, b], "steps": []}

    def minutes(self, origins: list[Point], destinations: list[Point], mode: str) -> list[list[float]]:
        speed = WALK_M_PER_MIN if mode == "WALK" else BIKE_M_PER_MIN
        return [[meters_between(o, d) * DETOUR / speed for d in destinations] for o in origins]


class GoogleRouter:
    """Routes API matrix. Falls back to straight-line estimates for any pair Google can't route."""

    name = "Google Routes"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.fallback = StraightLineRouter()

    def minutes(self, origins: list[Point], destinations: list[Point], mode: str) -> list[list[float]]:
        result = self.fallback.minutes(origins, destinations, mode)
        if not origins or not destinations:
            return result
        if not budget.spend("route_matrix", len(origins) * len(destinations)):
            return result                          # over today's Google budget: use estimates
        wp = lambda p: {"waypoint": {"location": {"latLng": {"latitude": p[0], "longitude": p[1]}}}}
        body = {"origins": [wp(o) for o in origins], "destinations": [wp(d) for d in destinations],
                "travelMode": mode}
        req = urllib.request.Request(
            ROUTES_URL, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "X-Goog-Api-Key": self.api_key,
                     "X-Goog-FieldMask": "originIndex,destinationIndex,duration,condition"})
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                elements = json.load(res)
        except Exception as exc:
            log.warning("Google Routes failed, using estimates: %s", exc)
            return result
        for el in elements:
            if el.get("condition") == "ROUTE_EXISTS" and "duration" in el:
                result[el.get("originIndex", 0)][el.get("destinationIndex", 0)] = \
                    float(el["duration"].rstrip("s")) / 60
        return result

    def leg(self, a: Point, b: Point, mode: str) -> dict:
        """Street-following line + turn-by-turn steps for one leg (straight line if Google fails)."""
        if not budget.spend("routes"):
            return self.fallback.leg(a, b, mode)
        ll = lambda p: {"location": {"latLng": {"latitude": p[0], "longitude": p[1]}}}
        body = {"origin": ll(a), "destination": ll(b), "travelMode": mode}
        req = urllib.request.Request(
            DIRECTIONS_URL, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "X-Goog-Api-Key": self.api_key,
                     "X-Goog-FieldMask": "routes.polyline.encodedPolyline,routes.legs.steps.distanceMeters,"
                                         "routes.legs.steps.navigationInstruction"})
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                routes = json.load(res).get("routes") or []
        except Exception as exc:
            log.warning("Google route failed, drawing a straight line: %s", exc)
            return self.fallback.leg(a, b, mode)
        if not routes:
            return self.fallback.leg(a, b, mode)
        steps = []
        for leg in routes[0].get("legs", []):
            for st in leg.get("steps", []):
                nav = st.get("navigationInstruction") or {}
                if nav.get("instructions"):
                    steps.append({"text": nav["instructions"].split("\n")[0],
                                  "maneuver": nav.get("maneuver", ""),
                                  "meters": st.get("distanceMeters", 0)})
        return {"path": decode_polyline(routes[0]["polyline"]["encodedPolyline"]), "steps": steps}


_nominatim_lock = threading.Lock()
_nominatim_last = 0.0
_geocode_cache: dict[str, dict | None] = {}


def _geocode_nominatim(address: str) -> dict | None:
    global _nominatim_last
    query = urllib.parse.urlencode({"q": address, "format": "jsonv2", "limit": 1,
                                    "viewbox": NYC_VIEWBOX, "bounded": 1})
    req = urllib.request.Request(f"{NOMINATIM_URL}?{query}", headers={"User-Agent": USER_AGENT})
    with _nominatim_lock:                      # Nominatim's policy: at most 1 request per second
        wait = 1.0 - (time.time() - _nominatim_last)
        if wait > 0:
            time.sleep(wait)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                results = json.load(res)
        finally:
            _nominatim_last = time.time()
    if not results:
        return None
    top = results[0]
    label = top.get("name") or top.get("display_name", address).split(",")[0]
    return {"lat": float(top["lat"]), "lon": float(top["lon"]), "label": label}


def geocode(address: str, api_key: str | None = None) -> dict | None:
    """Address text -> {lat, lon, label} in New York City. None if not found.

    Google Geocoding when a key is given, otherwise OpenStreetMap Nominatim. Results are cached.
    """
    cache_key = address.strip().lower()
    if cache_key in _geocode_cache:
        return _geocode_cache[cache_key]
    found = None
    if api_key and not budget.spend("geocoding"):
        api_key = None                             # over today's Google budget
    if api_key:
        try:
            found = _geocode_google(address, api_key)
        except Exception as exc:  # e.g. Geocoding API not enabled -> use OpenStreetMap instead
            log.warning("Google geocoding unavailable, using OpenStreetMap: %s", exc)
            api_key = None
    if not api_key:
        found = _geocode_nominatim(address)
    if len(_geocode_cache) > 500:
        _geocode_cache.clear()
    _geocode_cache[cache_key] = found
    return found


def _geocode_google(address: str, api_key: str) -> dict | None:
    query = urllib.parse.urlencode({"address": address, "bounds": NYC_BOUNDS, "key": api_key})
    with urllib.request.urlopen(f"{GEOCODE_URL}?{query}", timeout=10) as res:
        data = json.load(res)
    if data.get("status") in ("REQUEST_DENIED", "OVER_QUERY_LIMIT", "UNKNOWN_ERROR"):
        raise RuntimeError(f"{data['status']}: {data.get('error_message', '')}")
    if data.get("status") != "OK" or not data.get("results"):
        return None
    top = data["results"][0]
    loc = top["geometry"]["location"]
    return {"lat": loc["lat"], "lon": loc["lng"],
            "label": top.get("formatted_address", address).split(",")[0]}


def google_key() -> str | None:
    return os.environ.get("GOOGLE_MAPS_API_KEY") or None


def get_router():
    key = google_key()
    return GoogleRouter(key) if key else StraightLineRouter()
