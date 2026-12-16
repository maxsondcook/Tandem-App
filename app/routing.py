"""Travel times, route lines and address lookup.

With GOOGLE_MAPS_API_KEY set, walking and biking times and route lines come from the Google
Routes API, addresses are looked up with the Geocoding API, and type-ahead suggestions come
from Places Autocomplete (New). Without a key, times are estimated from straight-line distance,
routes are drawn as straight lines, addresses go to OpenStreetMap's free Nominatim service
(max 1 request/second, fine for local testing), and suggestions come from Photon, a free
OpenStreetMap search built for type-ahead (Nominatim's policy forbids autocomplete).
"""

from __future__ import annotations

import json
import logging
import os
import re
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
AUTOCOMPLETE_URL = "https://places.googleapis.com/v1/places:autocomplete"
PHOTON_URL = "https://photon.komoot.io/api/"
NYC_CENTER = (40.7484, -73.9857)
STATE_ABBR = {"New York": "NY", "New Jersey": "NJ", "Connecticut": "CT"}

# Google answers are kept and reused: walking and biking times don't change with traffic, and the same
# dock pairs come up again and again (every plan, every mid-ride check). Points are rounded to 4 decimals
# (about 10 m). Kept in memory, so a restart or redeploy starts empty.
CACHE_TTL_S = 7 * 24 * 3600
CACHE_MAX = 200_000
_cache_lock = threading.Lock()
_minutes_cache: dict[tuple, tuple[float, float]] = {}    # (mode, a, b) -> (saved at, minutes)
_routes_cache: dict[tuple, tuple[float, list]] = {}      # (mode, a, b, alternatives, via) -> (saved at, routes)


def _ck(p: Point | None):
    return None if p is None else (round(p[0], 4), round(p[1], 4))


def _cache_get(cache: dict, key):
    with _cache_lock:
        hit = cache.get(key)
        if hit is None:
            return None
        if time.time() - hit[0] > CACHE_TTL_S:
            del cache[key]
            return None
        return hit[1]


def _cache_put(cache: dict, key, value) -> None:
    with _cache_lock:
        if len(cache) >= CACHE_MAX:              # drop the oldest tenth (dicts keep insertion order)
            for k in list(cache)[: CACHE_MAX // 10]:
                del cache[k]
        cache[key] = (time.time(), value)


def clear_cache() -> None:  # for tests
    with _cache_lock:
        _minutes_cache.clear()
        _routes_cache.clear()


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
        key = lambda i, j: (mode, _ck(origins[i]), _ck(destinations[j]))
        missing = []
        for i in range(len(origins)):
            for j in range(len(destinations)):
                hit = _cache_get(_minutes_cache, key(i, j))
                if hit is None:
                    missing.append((i, j))
                else:
                    result[i][j] = hit
        if not missing:
            return result
        # Ask Google only for the rows and columns that still have a gap.
        rows = sorted({i for i, _ in missing})
        cols = sorted({j for _, j in missing})
        if not budget.spend("route_matrix", len(rows) * len(cols)):
            return result                          # over today's Google budget: use estimates
        wp = lambda p: {"waypoint": {"location": {"latLng": {"latitude": p[0], "longitude": p[1]}}}}
        body = {"origins": [wp(origins[i]) for i in rows], "destinations": [wp(destinations[j]) for j in cols],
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
                i, j = rows[el.get("originIndex", 0)], cols[el.get("destinationIndex", 0)]
                result[i][j] = float(el["duration"].rstrip("s")) / 60
                _cache_put(_minutes_cache, key(i, j), result[i][j])
        return result

    def leg(self, a: Point, b: Point, mode: str) -> dict:
        """Street-following line + turn-by-turn steps for one leg (straight line if Google fails)."""
        routes = self._routes(a, b, mode)
        return {k: routes[0][k] for k in ("path", "steps")} if routes else self.fallback.leg(a, b, mode)

    def bike_routes(self, a: Point, b: Point, via: Point | None = None) -> list[dict] | None:
        """Bike routes from a to b for route options (app/route_options.py): up to 3 alternatives, or
        one route through `via`. Each is {path, steps, minutes}. None when over budget or Google fails."""
        return self._routes(a, b, "BICYCLE", alternatives=via is None, via=via) or None

    def _routes(self, a: Point, b: Point, mode: str, alternatives: bool = False,
                via: Point | None = None) -> list[dict]:
        """_compute, reusing a saved answer; [] when over budget or Google fails (neither is saved)."""
        key = (mode, _ck(a), _ck(b), alternatives, _ck(via))
        hit = _cache_get(_routes_cache, key)
        if hit is not None:
            return hit
        if not budget.spend("routes"):
            return []
        routes = self._compute(a, b, mode, alternatives=alternatives, via=via)
        if routes:
            _cache_put(_routes_cache, key, routes)
        return routes

    def _compute(self, a: Point, b: Point, mode: str, alternatives: bool = False,
                 via: Point | None = None) -> list[dict]:
        ll = lambda p: {"location": {"latLng": {"latitude": p[0], "longitude": p[1]}}}
        body = {"origin": ll(a), "destination": ll(b), "travelMode": mode}
        if alternatives:
            body["computeAlternativeRoutes"] = True
        if via is not None:
            body["intermediates"] = [ll(via)]   # a stop-over; Google's pass-through "via" is drive-only
        req = urllib.request.Request(
            DIRECTIONS_URL, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "X-Goog-Api-Key": self.api_key,
                     "X-Goog-FieldMask": "routes.duration,routes.polyline.encodedPolyline,"
                                         "routes.legs.steps.distanceMeters,routes.legs.steps.navigationInstruction"})
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                routes = json.load(res).get("routes") or []
        except Exception as exc:
            log.warning("Google route failed, drawing a straight line: %s", exc)
            return []
        out = []
        for route in routes:
            if "polyline" not in route:
                continue
            steps = []
            for leg in route.get("legs", []):
                for st in leg.get("steps", []):
                    nav = st.get("navigationInstruction") or {}
                    if nav.get("instructions"):
                        text = nav["instructions"].split("\n")[0]
                        steps.append({"text": bike_step_text(text) if mode == "BICYCLE" else text,
                                      "maneuver": nav.get("maneuver", ""),
                                      "meters": st.get("distanceMeters", 0)})
            minutes = float(route["duration"].rstrip("s")) / 60 if route.get("duration") else None
            out.append({"path": decode_polyline(route["polyline"]["encodedPolyline"]), "steps": steps,
                        "minutes": minutes})
        return out


# Highways where bikes are banned. Google's bike directions sometimes name one ("Turn right onto FDR Dr")
# when the rider is on the path or service road beside it; read literally, that alarms a cyclist.
NO_BIKE_HIGHWAYS = ("FDR Dr", "Franklin D. Roosevelt Dr", "Harlem River Dr", "Henry Hudson Pkwy",
                    "Brooklyn-Queens Expy", "Brooklyn Queens Expy", "Gowanus Expy", "Belt Pkwy",
                    "Major Deegan Expy", "Cross Bronx Expy", "Bruckner Expy", "Long Island Expy",
                    "Grand Central Pkwy", "Staten Island Expy", "Van Wyck Expy")
_HIGHWAY_STEP = re.compile(r"\b(?:onto|on|along) (?:the )?(" + "|".join(re.escape(h) for h in NO_BIKE_HIGHWAYS)
                           + r")(?![\w-])")


def bike_step_text(text: str) -> str:
    """A bike step that names a no-bike highway says the rider is beside it, not on it."""
    return _HIGHWAY_STEP.sub(lambda m: f"to ride beside {m.group(1)} (not on the highway)", text, count=1)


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
    return {"lat": float(top["lat"]), "lon": float(top["lon"]), "label": nominatim_label(top, address)}


def nominatim_label(top: dict, address: str) -> str:
    """A place's name, or "7 East 8th Street" for an address (not just the house number "7")."""
    if top.get("name"):
        return top["name"]
    parts = [p.strip() for p in top.get("display_name", address).split(",")]
    if len(parts) > 1 and parts[0].replace("-", "").isdigit():
        return f"{parts[0]} {parts[1]}"
    return parts[0]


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


def geocode_place_id(place_id: str, api_key: str | None = None) -> dict | None:
    """A Google place ID (from a picked suggestion) -> {lat, lon, label, address}. None if unknown.

    address is the full street address with ZIP ("4 Pennsylvania Plaza, New York, NY 10001"),
    which Google's suggestion list doesn't include."""
    if not api_key or not budget.spend("geocoding"):
        return None
    query = urllib.parse.urlencode({"place_id": place_id, "key": api_key})
    data = _get_json(urllib.request.Request(f"{GEOCODE_URL}?{query}"))
    if data.get("status") != "OK" or not data.get("results"):
        return None
    top = data["results"][0]
    loc = top["geometry"]["location"]
    address = top.get("formatted_address", "").removesuffix(", USA")
    return {"lat": loc["lat"], "lon": loc["lng"], "label": address.split(",")[0], "address": address}


# ---- type-ahead suggestions --------------------------------------------------

_suggest_cache: dict[str, list[dict]] = {}


def _get_json(req: urllib.request.Request):
    with urllib.request.urlopen(req, timeout=5) as res:
        return json.load(res)


def parse_photon(data: dict) -> list[dict]:
    """Photon GeoJSON -> [{label, detail, lat, lon}]. detail is "street, city, ST ZIP"."""
    out = []
    for f in data.get("features", []):
        p, (lon, lat) = f.get("properties", {}), f["geometry"]["coordinates"]
        street = " ".join(x for x in (p.get("housenumber"), p.get("street")) if x)
        label = p.get("name") or street
        if not label or p.get("state") == "New Jersey":   # the NYC box overlaps NJ; Citi Bike NYC doesn't
            continue
        state = STATE_ABBR.get(p.get("state", ""), p.get("state", ""))
        region = " ".join(x for x in (state, p.get("postcode")) if x)
        parts = [street if street != label else None, p.get("district"), p.get("city"), region]
        detail = ", ".join(x for x in parts if x and x != label)
        if any(o["label"] == label and o["detail"] == detail for o in out):
            continue                       # e.g. two segments of the same street in the same ZIP
        out.append({"label": label, "detail": detail, "lat": lat, "lon": lon})
    return out


def parse_google(data: dict) -> list[dict]:
    """Places Autocomplete (New) -> [{label, detail, place_id}]."""
    out = []
    for s in data.get("suggestions", []):
        pp = s.get("placePrediction")
        if not pp:
            continue
        fmt = pp.get("structuredFormat", {})
        if pp["text"]["text"].endswith(", NJ, USA"):       # the NYC box overlaps NJ; Citi Bike NYC doesn't
            continue
        out.append({"label": fmt.get("mainText", {}).get("text") or pp["text"]["text"],
                    "detail": fmt.get("secondaryText", {}).get("text", ""),
                    "place_id": pp["placeId"]})
    return out


def _suggest_google(text: str, api_key: str, session: str | None) -> list[dict]:
    lat_s, lon_w, lat_n, lon_e = 40.477, -74.259, 40.917, -73.700
    body = {"input": text, "includedRegionCodes": ["us"],
            "locationRestriction": {"rectangle": {"low": {"latitude": lat_s, "longitude": lon_w},
                                                  "high": {"latitude": lat_n, "longitude": lon_e}}}}
    if session:
        body["sessionToken"] = session
    req = urllib.request.Request(AUTOCOMPLETE_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Goog-Api-Key": api_key})
    return parse_google(_get_json(req))


def _suggest_photon(text: str) -> list[dict]:
    lon_w, lat_n, lon_e, lat_s = map(float, NYC_VIEWBOX.split(","))
    query = urllib.parse.urlencode({"q": text, "limit": 6, "lang": "en",
                                    "bbox": f"{lon_w},{lat_s},{lon_e},{lat_n}",
                                    "lat": NYC_CENTER[0], "lon": NYC_CENTER[1]})
    req = urllib.request.Request(f"{PHOTON_URL}?{query}", headers={"User-Agent": USER_AGENT})
    return parse_photon(_get_json(req))[:5]


def suggest(text: str, api_key: str | None = None, session: str | None = None) -> list[dict]:
    """Partial address -> up to 5 places in New York City, each with its city and ZIP.

    Google Places Autocomplete with a key (falls back to Photon if it fails or is over
    budget); otherwise Photon. Results are cached by text.
    """
    cache_key = " ".join(text.lower().split())
    if cache_key in _suggest_cache:
        return _suggest_cache[cache_key]
    found = None
    if api_key and budget.spend("autocomplete"):
        try:
            found = _suggest_google(text, api_key, session)
        except Exception as exc:  # e.g. Places API (New) not enabled
            log.warning("Google autocomplete unavailable, using Photon: %s", exc)
    if found is None:
        found = _suggest_photon(text)
    if len(_suggest_cache) > 1000:
        _suggest_cache.clear()
    _suggest_cache[cache_key] = found
    return found


def google_key() -> str | None:
    return os.environ.get("GOOGLE_MAPS_API_KEY") or None


def get_router():
    key = google_key()
    return GoogleRouter(key) if key else StraightLineRouter()
