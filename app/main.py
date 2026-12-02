"""Tandem: Flask backend that serves one page and a small sample from the stations table."""

from pathlib import Path

from flask import Flask, jsonify, send_from_directory

from app import db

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
