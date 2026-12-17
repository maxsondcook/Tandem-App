"""Weather on a trip plan: one rider-facing note, and Just walk when biking is a poor choice.

The forecast is stubbed. These tests never call Open-Meteo.
"""

import copy
import json
import time
import urllib.error
from datetime import datetime, timedelta

import pytest

from app.weather import NY, Hour, attach_weather, describe

WHEN = datetime(2026, 12, 8, 18, 10, tzinfo=NY)   # an evening hour
NOW = WHEN.timestamp()
ORIGIN = (40.7300, -73.9900)
DEST = (40.7500, -73.9800)

FIELDS = (
    "temperature_2m", "apparent_temperature", "precipitation", "weather_code",
    "wind_speed_10m", "wind_gusts_10m", "snowfall",
)


def hour(at=WHEN, **kw) -> Hour:
    base = dict(code=0, temp_f=62, feels_f=62, precip_mm=0, snow_cm=0, wind_mph=8, gust_mph=12)
    base.update(kw)
    return Hour(start=at, **base)


def payload(*rows) -> dict:
    """rows: (local datetime, field overrides) for each forecast hour."""
    hourly = {"time": [], **{name: [] for name in FIELDS}}
    blank = dict(temperature_2m=62, apparent_temperature=62, precipitation=0, weather_code=0,
                 wind_speed_10m=8, wind_gusts_10m=12, snowfall=0)
    for at, fields in rows:
        hourly["time"].append(at.strftime("%Y-%m-%dT%H:%M"))
        row = {**blank, **fields}
        for name in FIELDS:
            hourly[name].append(row[name])
    return {"hourly": hourly}


class _Body:
    def __init__(self, raw: bytes):
        self.raw = raw

    def read(self):
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def stub(monkeypatch, body, seen=None):
    def open_(req, timeout=None):
        if seen is not None:
            seen.append((req.full_url, timeout))
        if isinstance(body, Exception):
            raise body
        return _Body(body if isinstance(body, bytes) else json.dumps(body).encode())
    monkeypatch.setattr("urllib.request.urlopen", open_)


def on(monkeypatch):
    monkeypatch.setenv("WEATHER", "1")
    monkeypatch.delenv("OPEN_METEO_API_KEY", raising=False)


def trip(**kw) -> dict:
    plan = {
        "total_minutes": 25,
        "expected_minutes": 20,
        "start_dock": {"station_id": "S1", "chance_bike": 80, "chance_label": "80%"},
        "end_dock": {"station_id": "E1", "chance_open": 90, "chance_label": "90%"},
        "other_end_docks": [{"station_id": "E2", "chance_open": 70}],
        "route": [{"mode": "WALK"}, {"mode": "BICYCLE"}, {"mode": "WALK"}],
        "at_risk": False,
        "start_at_risk": False,
        "just_walk": {"minutes": 21.5, "suggested": False, "minutes_vs_bike": 1.5},
    }
    plan.update(kw)
    return plan


def assert_rider_language(note: str):
    assert not any(ch.isdigit() for ch in note)
    low = note.lower()
    for word in ("hpa", "gfs", "station", "mph", "mm", "probability", "latitude", "longitude",
                 "forecast", "model", "s1", "e1"):
        assert word not in low, note
    assert note.count(".") == 2


def assert_docks_unchanged(before: dict, after: dict):
    for key in ("start_dock", "end_dock", "other_end_docks", "route", "expected_minutes",
                "total_minutes", "at_risk", "start_at_risk"):
        assert after[key] == before[key]


# ---- the words a rider sees ----------------------------------------------------------

def test_clear_evening_is_a_reassuring_note_and_the_plan_stays():
    spoken = describe([hour()], walk_offered=True, walk_suggested=False)
    assert spoken == {"note": "Clear and mild. A good evening to bike.", "advice": "bike"}
    assert_rider_language(spoken["note"])


def test_clear_weather_keeps_an_already_suggested_walk():
    spoken = describe([hour()], walk_offered=True, walk_suggested=True)
    assert spoken["note"] == "Clear and mild. A good evening to be outside."
    assert spoken["advice"] == "bike"


def test_light_rain_at_arrival_keeps_the_bike():
    hours = [hour(WHEN.replace(minute=0)), hour(WHEN.replace(minute=0) + timedelta(hours=1), code=61, precip_mm=0.4)]
    spoken = describe(hours, walk_offered=True, walk_suggested=False)
    assert spoken == {
        "note": "Light rain around the time you arrive. The bike is still the faster way.",
        "advice": "bike",
    }
    assert_rider_language(spoken["note"])


def test_light_rain_the_whole_way_does_not_say_when():
    wet = dict(code=61, precip_mm=0.4)
    start = WHEN.replace(minute=0)
    spoken = describe(
        [hour(start, **wet), hour(start + timedelta(hours=1), **wet)],
        walk_offered=True, walk_suggested=False,
    )
    assert spoken["note"] == "Light rain. The bike is still the faster way."


def test_heavy_rain_and_gusts_prefer_walking():
    spoken = describe(
        [hour(code=65, precip_mm=8, gust_mph=24)],
        walk_offered=True, walk_suggested=False,
    )
    assert spoken == {
        "note": "Heavy rain and gusty wind. Walking is the better choice.",
        "advice": "walk",
    }
    assert_rider_language(spoken["note"])


def test_heavy_rain_with_no_walk_option_warns_the_bike_is_exposed():
    spoken = describe([hour(code=65, precip_mm=8, gust_mph=24)], walk_offered=False, walk_suggested=False)
    assert spoken == {
        "note": "Heavy rain and gusty wind. The bike trip is exposed.",
        "advice": "exposed",
    }


@pytest.mark.parametrize("kw,name", [
    (dict(code=95), "Thunderstorms"),
    (dict(code=66, temp_f=30, feels_f=28), "Ice"),
    (dict(code=61, temp_f=30, feels_f=28, precip_mm=1), "Ice"),
    (dict(code=71, temp_f=28, feels_f=24, snow_cm=0.4), "Snow"),
    (dict(code=75, temp_f=28, feels_f=24, snow_cm=2), "Heavy snow"),
    (dict(code=0, wind_mph=18, gust_mph=40), "Strong wind"),
    (dict(code=0, temp_f=98, feels_f=99), "Extreme heat"),
    (dict(code=0, temp_f=10, feels_f=5), "Extreme cold"),
])
def test_poor_conditions_are_named_and_prefer_the_walk(kw, name):
    spoken = describe([hour(**kw)], walk_offered=True, walk_suggested=False)
    assert spoken["note"].startswith(name)
    assert spoken["note"].endswith("Walking is the better choice.")
    assert spoken["advice"] == "walk"
    assert_rider_language(spoken["note"])


def test_rain_as_you_set_out_names_the_start():
    start = WHEN.replace(minute=0)
    spoken = describe(
        [hour(start, code=65, precip_mm=8), hour(start + timedelta(hours=1))],
        walk_offered=False, walk_suggested=False,
    )
    assert spoken["note"] == "Heavy rain as you set out. The bike trip is exposed."


def test_moderate_rain_does_not_change_the_advice():
    spoken = describe([hour(code=63, precip_mm=3)], walk_offered=True, walk_suggested=False)
    assert spoken == {"note": "Rain. The bike is still the faster way.", "advice": "bike"}


def test_a_warm_clear_hour_is_not_extreme_heat():
    spoken = describe([hour(temp_f=94, feels_f=94)], walk_offered=True, walk_suggested=False)
    assert spoken["note"] == "Clear and warm. A good evening to bike."


def test_snow_is_not_called_ice():
    spoken = describe([hour(code=71, temp_f=20, feels_f=16, snow_cm=0.4)], walk_offered=True, walk_suggested=False)
    assert spoken["note"].startswith("Snow")


# ---- attaching a forecast to a plan --------------------------------------------------

def test_pleasant_forecast_adds_a_note_and_leaves_the_plan(monkeypatch):
    on(monkeypatch)
    stub(monkeypatch, payload((WHEN.replace(minute=0), {})))
    plan = trip()
    before = copy.deepcopy(plan)
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert_docks_unchanged(before, plan)
    assert plan["just_walk"] == before["just_walk"]
    assert plan["weather"] == {"note": "Clear and mild. A good evening to bike.", "advice": "bike"}


def test_bad_weather_prefers_just_walk_without_touching_docks_or_times(monkeypatch):
    on(monkeypatch)
    stub(monkeypatch, payload((WHEN.replace(minute=0), {
        "weather_code": 65, "precipitation": 8, "wind_gusts_10m": 24,
    })))
    plan = trip()
    before = copy.deepcopy(plan)
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert_docks_unchanged(before, plan)
    assert plan["just_walk"]["suggested"] is True
    assert plan["just_walk"]["minutes"] == 21.5
    assert plan["just_walk"]["minutes_vs_bike"] == 1.5
    assert plan["start_dock"]["chance_bike"] == 80
    assert plan["end_dock"]["chance_open"] == 90
    assert plan["weather"]["advice"] == "walk"
    assert plan["weather"]["note"] == "Heavy rain and gusty wind. Walking is the better choice."


def test_bad_weather_does_not_invent_a_walk_when_biking_is_much_faster(monkeypatch):
    on(monkeypatch)
    stub(monkeypatch, payload((WHEN.replace(minute=0), {
        "weather_code": 65, "precipitation": 8, "wind_gusts_10m": 24,
    })))
    plan = trip(just_walk=None)
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert plan["just_walk"] is None
    assert plan["weather"] == {
        "note": "Heavy rain and gusty wind. The bike trip is exposed.",
        "advice": "exposed",
    }


def test_light_rain_does_not_flip_the_suggestion(monkeypatch):
    on(monkeypatch)
    stub(monkeypatch, payload((WHEN.replace(minute=0), {"weather_code": 61, "precipitation": 0.4})))
    plan = trip()
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert plan["just_walk"]["suggested"] is False
    assert plan["weather"]["advice"] == "bike"
    assert plan["weather"]["note"].startswith("Light rain")


def test_the_note_uses_the_trip_hour_not_a_later_storm(monkeypatch):
    on(monkeypatch)
    evening = WHEN.replace(minute=0)
    stub(monkeypatch, payload(
        (evening, {}),
        (evening + timedelta(hours=5), {"weather_code": 95}),
    ))
    plan = trip()
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert plan["weather"]["note"] == "Clear and mild. A good evening to bike."


@pytest.mark.parametrize("failure", [
    TimeoutError("timed out"),
    urllib.error.URLError("down"),
    b"not json",
    {"hourly": {"time": ["nope"]}},
    {"hourly": {"time": ["2026-12-08T18:00"], "temperature_2m": [None], "apparent_temperature": [62],
                "precipitation": [0], "weather_code": [0], "wind_speed_10m": [8],
                "wind_gusts_10m": [12], "snowfall": [0]}},
])
def test_a_failed_forecast_leaves_the_plan_exactly_as_it_was(monkeypatch, failure):
    on(monkeypatch)
    stub(monkeypatch, failure)
    plan = trip()
    before = copy.deepcopy(plan)
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert plan == before


def test_a_slow_forecast_does_not_hold_the_plan(monkeypatch):
    on(monkeypatch)
    monkeypatch.setattr("app.weather.TIMEOUT_S", 0.2)

    def slow(req, timeout=None):
        time.sleep(2)

    monkeypatch.setattr("urllib.request.urlopen", slow)
    plan = trip()
    before = copy.deepcopy(plan)
    started = time.monotonic()
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert time.monotonic() - started < 1
    assert plan == before


def test_weather_off_never_calls_the_network(monkeypatch):
    monkeypatch.setenv("WEATHER", "0")

    def boom(*a, **k):
        raise AssertionError("weather was called")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    plan = trip()
    before = copy.deepcopy(plan)
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    assert plan == before


def test_the_api_key_stays_on_the_server(monkeypatch):
    on(monkeypatch)
    monkeypatch.setenv("OPEN_METEO_API_KEY", "secret-weather-key")
    seen = []
    stub(monkeypatch, payload((WHEN.replace(minute=0), {})), seen)
    plan = trip()
    attach_weather(plan, ORIGIN, DEST, now=NOW)
    url, timeout = seen[0]
    assert url.startswith("https://customer-api.open-meteo.com/")
    assert "apikey=secret-weather-key" in url
    assert "latitude=40.7400" in url and "longitude=-73.9850" in url
    assert "America" in url
    assert timeout == 1.5
    assert "secret-weather-key" not in json.dumps(plan)
    assert set(plan["weather"]) == {"note", "advice"}


def test_without_a_key_the_free_endpoint_is_used(monkeypatch):
    on(monkeypatch)
    seen = []
    stub(monkeypatch, TimeoutError("down"), seen)
    attach_weather(trip(), ORIGIN, DEST, now=NOW)
    assert seen[0][0].startswith("https://api.open-meteo.com/")
    assert "apikey" not in seen[0][0]


# ---- /api/plan -----------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from app import main
    from tests.test_live import DEST as CITY_DEST
    from tests.test_live import ORIGIN as CITY_ORIGIN
    from tests.test_live import make_feed

    monkeypatch.setattr(main, "feed", make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12)))
    main._hits.clear()
    return main.app.test_client(), CITY_ORIGIN, CITY_DEST


def _post(client, origin, dest):
    return client.post("/api/plan", json={
        "origin": {"lat": origin[0], "lon": origin[1]},
        "destination": {"lat": dest[0], "lon": dest[1]},
    })


def test_get_route_still_returns_the_plan_when_weather_fails(client, monkeypatch):
    on(monkeypatch)
    stub(monkeypatch, TimeoutError("timed out"))
    http, origin, dest = client
    res = _post(http, origin, dest)
    data = res.get_json()
    assert res.status_code == 200
    assert "weather" not in data
    assert data["end_dock"]["station_id"] == "E1"
    assert "chance_open" in data["end_dock"]
    assert "chance_bike" in data["start_dock"]


def test_get_route_adds_the_note_without_changing_docks(client, monkeypatch):
    http, origin, dest = client
    monkeypatch.setenv("WEATHER", "0")
    plain = _post(http, origin, dest).get_json()
    on(monkeypatch)
    now = datetime.now(NY).replace(minute=0, second=0, microsecond=0)
    stub(monkeypatch, payload((now, {}), (now + timedelta(hours=1), {})))
    rich = _post(http, origin, dest).get_json()
    assert rich["start_dock"] == plain["start_dock"]
    assert rich["end_dock"] == plain["end_dock"]
    assert rich["other_end_docks"] == plain["other_end_docks"]
    assert rich["just_walk"] == plain["just_walk"]
    assert rich["route"] == plain["route"]
    assert rich["weather"]["advice"] == "bike"
    assert rich["weather"]["note"].startswith("Clear and mild. ")
    assert rich["weather"]["note"].endswith(" to bike.")
    assert_rider_language(rich["weather"]["note"])
