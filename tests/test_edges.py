"""Catalog events (docs/ride-test-roadmap.md) that no ride or screen test reaches: outside services
failing and the clock rolling over. tests/test_coverage.py maps them here via tests/coverage.yaml."""

from datetime import datetime

import pytest

from app import budget, main
from app.live import LiveFeed


@pytest.fixture
def client(monkeypatch):
    main._hits.clear()
    monkeypatch.setattr(main, "RATE_LIMIT", 10**6)
    monkeypatch.setattr(main, "SUGGEST_RATE_LIMIT", 10**6)
    return main.app.test_client()


def test_address_services_down_give_a_clear_error_not_a_crash(client, monkeypatch):
    """B5: Photon / Nominatim (or Google) down: suggestions and lookups say so, with a 502."""
    def down(*a, **k):
        raise OSError("photon.komoot.io unreachable")
    monkeypatch.setattr(main, "suggest", down)
    monkeypatch.setattr(main, "geocode", down)
    res = client.get("/api/suggest?q=union square")
    assert res.status_code == 502 and "unavailable" in res.get_json()["error"]
    res = client.post("/api/geocode", json={"address": "union square"})
    assert res.status_code == 502 and "failed" in res.get_json()["error"]


def test_citi_bike_down_keeps_the_last_good_snapshot(monkeypatch):
    """B7: a failed poll keeps the docks we had and records the error for /api/live."""
    f = LiveFeed()
    good = {"last_updated": 1.0, "data": {"stations": [
        {"station_id": "S1", "num_bikes_available": 3, "num_ebikes_available": 0, "num_docks_available": 7,
         "is_installed": 1, "is_renting": 1, "is_returning": 1, "last_reported": 1}]}}
    calls = iter([{"data": {"stations": []}}, good])
    monkeypatch.setattr(f, "_get", lambda url: next(calls))
    f.poll_once()
    assert f.status["S1"].bikes == 3 and f.last_error is None

    def down(url):
        raise OSError("gbfs.citibikenyc.com timed out")
    monkeypatch.setattr(f, "_get", down)
    f.poll_once()
    assert f.status["S1"].bikes == 3, "lost the last good snapshot"
    assert "timed out" in f.last_error


def test_google_budget_starts_over_at_midnight_pacific(monkeypatch):
    """K5: the daily Google allowance resets when the day rolls over, even mid-ride."""
    now = {"t": datetime(2026, 12, 5, 23, 59, tzinfo=budget.PACIFIC)}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now["t"]
    monkeypatch.setattr(budget, "datetime", Clock)
    monkeypatch.setattr(budget, "_day", None)
    budget.reset()
    assert budget.spend("routes", budget.allowance("routes")) is True
    assert budget.spend("routes") is False                     # used up today
    now["t"] = datetime(2026, 12, 6, 0, 0, 30, tzinfo=budget.PACIFIC)
    assert budget.spend("routes") is True                      # a new day
    budget.reset()
