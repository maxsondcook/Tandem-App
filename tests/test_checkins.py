"""Dock check-ins: answers saved next to the % shown, and the per-band summary. No real database:
app.db is replaced with an in-memory list."""

import pytest

from app import checkins, db, main


@pytest.fixture
def store(monkeypatch):
    rows, sql_seen = [], []

    def execute(sql, params=()):
        sql_seen.append(sql)
        if sql.lstrip().startswith("INSERT"):
            rows.append(dict(params))

    def fetch_all(sql, params=()):
        keep = [r for r in rows if "NOT simulated" not in sql or not r["simulated"]]
        return [{k: r[k] for k in ("kind", "outcome", "shown_pct")} for r in keep]

    monkeypatch.setattr(db, "execute", execute)
    monkeypatch.setattr(db, "fetch_all", fetch_all)
    monkeypatch.setattr(checkins, "_ready", False)
    monkeypatch.setattr(main, "_hits", main.defaultdict(main.deque))
    return rows, sql_seen


@pytest.fixture
def client():
    return main.app.test_client()


def test_a_checkin_is_saved_with_the_percent_and_no_rider_data(store, client):
    rows, sql_seen = store
    r = client.post("/api/checkin", json={"kind": "drop", "station_id": "E1", "outcome": "no",
                                          "shown_pct": 85, "minutes_ahead": 12.5, "simulated": False,
                                          "lat": 40.7, "lon": -73.9})
    assert r.status_code == 200 and r.get_json() == {"saved": True}
    assert rows == [{"station_id": "E1", "kind": "drop", "outcome": "no", "shown_pct": 85,
                     "minutes_ahead": 12.5, "simulated": False}]       # the position sent is not kept
    assert "CREATE TABLE IF NOT EXISTS dock_checkins" in sql_seen[0]   # never drops or alters rows


@pytest.mark.parametrize("body", [
    {}, {"kind": "walk", "station_id": "E1", "outcome": "yes"},
    {"kind": "pick", "station_id": "E1", "outcome": "maybe"},
    {"kind": "pick", "station_id": "", "outcome": "yes"},
    {"kind": "pick", "station_id": "E1", "outcome": "yes", "shown_pct": 140},
    {"kind": "pick", "station_id": "E1", "outcome": "yes", "shown_pct": True},
    {"kind": "pick", "station_id": "E1", "outcome": "yes", "minutes_ahead": -3},
])
def test_bad_checkins_are_refused(store, client, body):
    assert client.post("/api/checkin", json=body).status_code == 400
    assert store[0] == []


def test_database_down_says_so_without_crashing(monkeypatch, client):
    def down(*a, **k):
        raise RuntimeError("no database")
    monkeypatch.setattr(db, "execute", down)
    monkeypatch.setattr(checkins, "_ready", False)
    monkeypatch.setattr(main, "_hits", main.defaultdict(main.deque))
    r = client.post("/api/checkin", json={"kind": "pick", "station_id": "S1", "outcome": "yes"})
    assert r.status_code == 503 and r.get_json()["saved"] is False


def test_summary_by_band_leaves_simulated_rides_out(store, client):
    for pct, outcome, sim in [(95, "yes", False), (95, "yes", False), (90, "no", False), (60, "no", False),
                              (95, "no", True)]:
        client.post("/api/checkin", json={"kind": "drop", "station_id": "E1", "outcome": outcome,
                                          "shown_pct": pct, "simulated": sim})
    s = client.get("/api/checkins/summary").get_json()
    top = next(b for b in s["bands"] if b["kind"] == "drop" and b["band"] == "90-100%")
    assert s["answers"] == 4 and s["includes_simulated"] is False
    assert (top["answers"], top["yes"], top["share_yes"]) == (3, 2, 67)
    mid = next(b for b in s["bands"] if b["kind"] == "drop" and b["band"] == "50-69%")
    assert (mid["answers"], mid["share_yes"]) == (1, 0)
    assert client.get("/api/checkins/summary?simulated=1").get_json()["answers"] == 5


def test_summary_with_no_answers_has_empty_bands():
    s = checkins.summarize([])
    assert s["answers"] == 0
    assert all(b["share_yes"] is None for b in s["bands"])
    assert {b["about"] for b in s["bands"]} == {"bike", "room"}
