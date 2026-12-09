import pytest

from app import db
from app.main import app


@pytest.fixture
def client():
    return app.test_client()


def test_index_serves_the_page(client):
    res = client.get("/")
    assert res.status_code == 200
    assert b'id="root"' in res.data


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


def test_live_reports_the_deployed_commit(client, monkeypatch):
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "0123456789abcdef0123")
    assert client.get("/api/live").get_json()["version"] == "0123456789ab"
    monkeypatch.delenv("RAILWAY_GIT_COMMIT_SHA")
    assert client.get("/api/live").get_json()["version"] == ""
