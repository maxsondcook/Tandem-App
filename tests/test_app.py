import pytest

from app import db
from app.main import app


@pytest.fixture
def client():
    return app.test_client()


def test_index_serves_the_page(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b"<h1>Tandem</h1>" in res.data


def test_sample_returns_three_rows_from_stations(client, monkeypatch):
    rows = [
        {"short_name": "1", "name": "A St", "capacity": 10},
        {"short_name": "2", "name": "B St", "capacity": 20},
        {"short_name": "3", "name": "C St", "capacity": 30},
    ]
    seen = {}

    def fake_fetch_all(sql, params=()):
        seen["sql"] = sql
        return rows

    monkeypatch.setattr(db, "fetch_all", fake_fetch_all)
    res = client.get("/api/sample")
    assert res.status_code == 200
    assert res.get_json() == {
        "table": "stations",
        "columns": ["short_name", "name", "capacity"],
        "rows": [["1", "A St", 10], ["2", "B St", 20], ["3", "C St", 30]],
    }
    assert "FROM stations" in seen["sql"] and "LIMIT 3" in seen["sql"]


def test_sample_reports_database_errors(client, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    res = client.get("/api/sample")
    assert res.status_code == 503
    assert "DATABASE_URL" in res.get_json()["error"]


def test_health_fails_without_database(client, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert client.get("/api/health").status_code == 503


def test_docks_lists_stations(client, monkeypatch):
    rows = [{"station_id": "a", "name": "A St"}, {"station_id": "b", "name": "B St"}]
    monkeypatch.setattr(db, "fetch_all", lambda sql, params=(): rows)
    res = client.get("/api/docks")
    assert res.status_code == 200
    assert res.get_json() == rows


def _status(docks_now, docks_15_ago):
    from datetime import datetime, timezone
    return [{"name": "A St", "capacity": 30, "lat": 40.73, "lon": -73.99,
             "fetched_at": datetime(2026, 10, 14, 22, 0, tzinfo=timezone.utc),  # 6 PM New York
             "docks_available": docks_now, "docks_15_ago": docks_15_ago}]


def test_check_tells_rider_to_pick_a_new_dock_when_few_docks_predicted(client, monkeypatch):
    monkeypatch.setattr(db, "fetch_all", lambda sql, params=(): _status(2, 5))
    res = client.post("/api/check", json={"lat": 40.7295, "lon": -73.9965, "station_id": "a"})
    data = res.get_json()
    assert res.status_code == 200
    assert data["pick_new_dock"] is True
    assert data["predicted_docks"] < 3
    assert data["dock"] == "A St" and data["docks_now"] == 2 and data["minutes_ahead"] == 30


def test_check_says_head_there_when_enough_docks_predicted(client, monkeypatch):
    monkeypatch.setattr(db, "fetch_all", lambda sql, params=(): _status(15, 15))
    data = client.post("/api/check", json={"lat": 40.7295, "lon": -73.9965, "station_id": "a"}).get_json()
    assert data["pick_new_dock"] is False
    assert data["km_from_you"] > 0


@pytest.mark.parametrize("body", [{}, {"lat": "x", "lon": 1, "station_id": "a"}, {"lat": 100, "lon": 0, "station_id": "a"}])
def test_check_rejects_bad_input(client, body):
    assert client.post("/api/check", json=body).status_code == 400


def test_check_unknown_dock_is_404(client, monkeypatch):
    monkeypatch.setattr(db, "fetch_all", lambda sql, params=(): [])
    assert client.post("/api/check", json={"lat": 40.7, "lon": -74, "station_id": "zzz"}).status_code == 404
