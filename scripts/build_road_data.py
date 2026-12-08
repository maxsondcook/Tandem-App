"""Build the slow-changing road layers in app/roads/ (cobblestone, bike lanes, poor pavement).

    python scripts/build_road_data.py            # all three
    python scripts/build_road_data.py cobblestone bike_lanes

These change a few times a year, so they live in the repo and are rebuilt by hand. The layers that
change daily (closures, crashes, potholes) are fetched by the server instead (app/roads.py).

Sources (all public, no key):
  cobblestone  OpenStreetMap ways tagged surface=sett / cobblestone / unhewn_cobblestone (Overpass)
  bike_lanes   NYC DOT "New York City Bike Routes", data.cityofnewyork.us mzxg-pwib, current only
  pavement     NYC DOT "Street Pavement Ratings", 6yyb-pb25: blocks whose newest rating is poor (1-3.99)

File format (one JSON file per layer, small enough to keep in git):
  {"source": ..., "built": ISO time, "lines": [[label, [lat, lon, lat, lon, ...]], ...]}
Coordinates are rounded to 5 decimals (about 1 m).
"""

from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "app" / "roads"
SODA = "https://data.cityofnewyork.us/resource/"
OVERPASS = ["https://overpass-api.de/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]
USER_AGENT = "Tandem/1.0 (student project)"
NYC_BBOX = (40.49, -74.27, 40.92, -73.68)  # south, west, north, east

ROUGH_SURFACES = ("sett", "cobblestone", "unhewn_cobblestone")
# Streets a bike can be routed on. Footways, steps etc. are left out: Google doesn't route bikes there.
RIDEABLE = ("primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
            "service", "cycleway", "primary_link", "secondary_link", "tertiary_link")

# DOT facility classes: I = protected lane or off-street path, II = painted lane,
# III = shared lane / signed route, L = short link between facilities.
LANE_CLASS = {"I": "protected", "II": "painted", "III": "shared", "L": "shared"}
POOR_BELOW = 4.0  # DOT: 1-3 is poor, 4-7 fair, 8-10 good; 0 means not rated


def _get(url: str, data: bytes | None = None, tries: int = 5) -> bytes:
    """GET (or POST) with backoff: Open Data and Overpass both answer 503 when busy."""
    wait = 5
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=180) as res:
                body = res.read()
            if body[:1] in (b"{", b"["):
                return body
            raise ValueError(f"not JSON: {body[:80]!r}")
        except Exception as exc:
            if attempt == tries - 1:
                raise
            print(f"  {exc}; retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
            wait *= 2
    raise AssertionError("unreachable")


def soda(dataset: str, **params) -> list[dict]:
    """Every row of a Socrata query, 50,000 at a time."""
    rows, offset = [], 0
    while True:
        p = {"$" + k: v for k, v in params.items()} | {"$limit": 50000, "$offset": offset,
                                                       "$order": ":id"}
        page = json.loads(_get(SODA + dataset + ".json?" + urllib.parse.urlencode(p)))
        rows += page
        if len(page) < 50000:
            return rows
        offset += 50000


def flat(points) -> list[float]:
    """[(lat, lon), ...] -> [lat, lon, lat, lon, ...] rounded to ~1 m."""
    out = []
    for lat, lon in points:
        out += [round(lat, 5), round(lon, 5)]
    return out


def geojson_lines(geom: dict | None) -> list[list[tuple[float, float]]]:
    """LineString / MultiLineString (lon, lat) -> list of [(lat, lon), ...]."""
    if not geom:
        return []
    if geom["type"] == "LineString":
        parts = [geom["coordinates"]]
    elif geom["type"] == "MultiLineString":
        parts = geom["coordinates"]
    else:
        return []
    return [[(c[1], c[0]) for c in part] for part in parts if len(part) >= 2]


# ---- parse (pure: payload in, lines out; tested offline) ----

def parse_cobblestone(payload: dict) -> list[list]:
    lines = []
    for el in payload.get("elements", []):
        tags = el.get("tags", {})
        if tags.get("surface") not in ROUGH_SURFACES or tags.get("highway") not in RIDEABLE:
            continue
        pts = [(g["lat"], g["lon"]) for g in el.get("geometry", [])]
        if len(pts) >= 2:
            lines.append([tags.get("name") or "", flat(pts)])
    return lines


def parse_bike_lanes(rows: list[dict]) -> list[list]:
    lines = []
    for r in rows:
        kind = LANE_CLASS.get((r.get("facilitycl") or "").strip())
        if not kind or r.get("status") != "Current":
            continue
        for part in geojson_lines(r.get("the_geom")):
            lines.append([kind, flat(part)])
    return lines


def parse_pavement(rows: list[dict]) -> list[list]:
    """Keep a block only if its newest rating is poor. A block is (oftcode, direction, road_type)."""
    newest: dict[tuple, dict] = {}
    for r in rows:
        try:
            rating = float(r.get("systemrating") or 0)
        except ValueError:
            continue
        if rating <= 0 or not r.get("inspection"):
            continue  # 0 = not rated
        key = (r.get("oftcode"), r.get("direction"), r.get("road_type"))
        if key not in newest or r["inspection"] > newest[key]["inspection"]:
            newest[key] = r
    lines = []
    for r in newest.values():
        if float(r["systemrating"]) < POOR_BELOW:
            for part in geojson_lines(r.get("the_geom")):
                lines.append([(r.get("onstreetna") or "").title(), flat(part)])
    return lines


# ---- fetch ----

def fetch_cobblestone() -> dict:
    s, w, n, e = NYC_BBOX
    q = (f'[out:json][timeout:120];way["highway"]["surface"~"^({"|".join(ROUGH_SURFACES)})$"]'
         f"({s},{w},{n},{e});out tags geom;")
    last = None
    for url in OVERPASS:
        try:
            return json.loads(_get(url, data=urllib.parse.urlencode({"data": q}).encode()))
        except Exception as exc:
            last = exc
    raise RuntimeError(f"every Overpass server failed: {last}")


def build(name: str) -> None:
    print(f"{name}: downloading")
    if name == "cobblestone":
        lines, source = parse_cobblestone(fetch_cobblestone()), "OpenStreetMap (ODbL), surface tags"
    elif name == "bike_lanes":
        rows = soda("mzxg-pwib", select="facilitycl,status,the_geom", where="status='Current'")
        lines, source = parse_bike_lanes(rows), "NYC DOT Bike Routes (mzxg-pwib)"
    elif name == "pavement":
        rows = soda("6yyb-pb25", select="oftcode,direction,road_type,onstreetna,systemrating,"
                                        "inspection,the_geom", where="systemrating > 0")
        lines, source = parse_pavement(rows), "NYC DOT Street Pavement Ratings (6yyb-pb25), poor only"
    else:
        raise SystemExit(f"unknown layer {name!r}")
    OUT.mkdir(parents=True, exist_ok=True)
    doc = {"source": source, "built": datetime.now(UTC).isoformat(timespec="seconds"), "lines": lines}
    path = OUT / f"{name}.json"
    path.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    print(f"{name}: {len(lines)} lines, {path.stat().st_size / 1e6:.2f} MB -> {path}")


if __name__ == "__main__":
    for layer in sys.argv[1:] or ["cobblestone", "bike_lanes", "pavement"]:
        build(layer)
