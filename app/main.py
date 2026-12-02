"""Tandem: Flask backend for the one-page app.

Serves the page, a small sample from the stations table, and /api/check, which
applies model v1 (app/model.py) to the rider's destination dock.
"""

from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from app import db
from app.model import MINUTES_AHEAD, decide, minutes_after_4pm, predict_docks

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")


@app.get("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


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
