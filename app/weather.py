"""One plain-language weather note for a bike trip, from a live forecast.

The note names the condition that matters for riding (rain, snow, ice, thunderstorms,
strong wind, extreme heat, or extreme cold). Pleasant weather leaves the route alone
and can still add a short reassuring line. Bad weather prefers the existing Just walk
option when that option is already on the plan, and otherwise says the bike trip is
exposed. It does not pick different docks or change a bike or room chance.

The forecast is fetched here, on the server. OPEN_METEO_API_KEY, if set, is sent only
to Open-Meteo. If the request fails, times out, or is unreadable, the plan is left
exactly as it was: no weather note and no error.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

log = logging.getLogger(__name__)

NY = ZoneInfo("America/New_York")
TIMEOUT_S = 1.5
USER_AGENT = "Tandem/1.0 (student project)"
FREE_URL = "https://api.open-meteo.com/v1/forecast"
CUSTOMER_URL = "https://customer-api.open-meteo.com/v1/forecast"

# Amounts are for one forecast hour. Gusts are "gusty" only as a companion to rain,
# snow, or a storm. Strong wind is enough on its own to make biking a poor choice.
GUSTY_MPH = 20
STRONG_GUST_MPH = 35
STRONG_SUSTAINED_MPH = 25
LIGHT_RAIN_MM = 0.2
MODERATE_RAIN_MM = 2.5
HEAVY_RAIN_MM = 7.6
HEAVY_SNOW_CM = 1.0
FREEZING_F = 32
EXTREME_HEAT_F = 95
EXTREME_COLD_F = 15

THUNDER_CODES = {95, 96, 99}
ICE_CODES = {56, 57, 66, 67}
SNOW_CODES = {71, 73, 75, 77, 85, 86}
HEAVY_SNOW_CODES = {75, 86}
LIGHT_RAIN_CODES = {51, 53, 61, 80}
MODERATE_RAIN_CODES = {55, 63, 81}
HEAVY_RAIN_CODES = {65, 82}

_HOURLY = (
    "time", "temperature_2m", "apparent_temperature", "precipitation",
    "weather_code", "wind_speed_10m", "wind_gusts_10m", "snowfall",
)


@dataclass(frozen=True)
class Hour:
    """One local hour of the forecast that overlaps the trip."""

    start: datetime
    code: int
    temp_f: float
    feels_f: float
    precip_mm: float
    snow_cm: float
    wind_mph: float
    gust_mph: float


@dataclass(frozen=True)
class Conditions:
    thunder: bool = False
    ice: bool = False
    snow: bool = False
    heavy_snow: bool = False
    heavy_rain: bool = False
    rain: bool = False
    light_rain: bool = False
    strong_wind: bool = False
    gusty: bool = False
    extreme_heat: bool = False
    extreme_cold: bool = False

    @property
    def poor(self) -> bool:
        """Biking is a poor choice: prefer Just walk, or warn that the ride is exposed."""
        return (self.thunder or self.ice or self.snow or self.heavy_rain or self.strong_wind
                or self.extreme_heat or self.extreme_cold)


def attach_weather(plan: dict, origin: tuple[float, float], destination: tuple[float, float],
                   now: float | None = None) -> None:
    """Add `plan["weather"]` when a forecast arrives in time. Otherwise leave `plan` untouched."""
    if os.environ.get("WEATHER", "1") == "0":
        return
    try:
        _apply(plan, origin, destination, now)
    except Exception as exc:
        log.warning("weather skipped (%s)", type(exc).__name__)


def describe(hours: list[Hour], *, walk_offered: bool, walk_suggested: bool) -> dict | None:
    """`{note, advice}` for the hours the trip overlaps. advice is bike, walk, or exposed."""
    if not hours:
        return None
    scored = [(severity(conditions(hour)), hour) for hour in hours]
    worst = max(score for score, _hour in scored)
    if worst == 0:
        return _pleasant(hours[-1], walk_suggested)

    chosen = hours[-1] if scored[-1][0] == worst else next(hour for score, hour in scored if score == worst)
    timing = _timing(scored, worst)
    cond = conditions(chosen)
    parts = clauses(cond)
    if not parts:
        return _pleasant(chosen, walk_suggested)
    spoken = _join(parts)
    if timing == "arrive":
        spoken = f"{spoken} around the time you arrive"
    elif timing == "start":
        spoken = f"{spoken} as you set out"
    if cond.poor and walk_offered:
        advice, second = "walk", "Walking is the better choice."
    elif cond.poor:
        advice, second = "exposed", "The bike trip is exposed."
    elif walk_suggested:
        advice, second = "bike", "Walking is a little faster."
    else:
        advice, second = "bike", "The bike is still the faster way."
    return {"note": f"{spoken}. {second}", "advice": advice}


def _fetch_in_time(lat: float, lon: float, start: datetime, end: datetime) -> list[Hour] | None:
    """Give up if the forecast is still out after TIMEOUT_S, so a slow call can't hold the plan."""
    box: dict = {}

    def run() -> None:
        box["hours"] = fetch(lat, lon, start, end)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(TIMEOUT_S)
    if thread.is_alive():
        log.warning("weather unavailable (slow)")
        return None
    return box.get("hours")


def fetch(lat: float, lon: float, start: datetime, end: datetime) -> list[Hour] | None:
    """Hourly forecast for the trip window, or None when the request fails or is slow."""
    url = _url(lat, lon)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:
            payload = json.loads(res.read())
    except Exception as exc:
        # The exception text can include the request URL, and the URL can include the key.
        log.warning("weather unavailable (%s)", type(exc).__name__)
        return None
    try:
        return hours_covering(payload, start, end)
    except Exception as exc:
        log.warning("weather unavailable (%s)", type(exc).__name__)
        return None


def hours_covering(payload: dict, start: datetime, end: datetime) -> list[Hour] | None:
    """Hours in `payload` that overlap [start, end), in order. None when the body is unusable."""
    hourly = payload.get("hourly") if isinstance(payload, dict) else None
    if not isinstance(hourly, dict):
        return None
    columns = [hourly.get(name) for name in _HOURLY]
    if any(not isinstance(col, list) for col in columns) or not columns[0]:
        return None
    if any(len(col) != len(columns[0]) for col in columns):
        return None
    times, temps, feels, precip, codes, winds, gusts, snow = columns
    covered = []
    for i, stamp in enumerate(times):
        try:
            # The clock time in America/New_York. Drop any offset so a trailing "Z" can't shift it.
            at = datetime.fromisoformat(str(stamp)[:16]).replace(tzinfo=NY)
        except ValueError:
            continue
        if at + timedelta(hours=1) <= start or at >= end:
            continue
        temp, feel, code = _num(temps[i]), _num(feels[i]), _num(codes[i])
        if temp is None or feel is None or code is None:
            continue
        covered.append(Hour(
            start=at, code=int(code), temp_f=temp, feels_f=feel,
            precip_mm=_num(precip[i], 0.0) or 0.0, snow_cm=_num(snow[i], 0.0) or 0.0,
            wind_mph=_num(winds[i], 0.0) or 0.0, gust_mph=_num(gusts[i], 0.0) or 0.0,
        ))
    return covered or None


def conditions(hour: Hour) -> Conditions:
    code = hour.code
    snow = code in SNOW_CODES or hour.snow_cm >= 0.1
    ice = code in ICE_CODES or (hour.temp_f <= FREEZING_F and hour.precip_mm >= LIGHT_RAIN_MM and not snow)
    thunder = code in THUNDER_CODES
    wet = not snow and not ice and not thunder
    heavy_rain = wet and (code in HEAVY_RAIN_CODES or hour.precip_mm >= HEAVY_RAIN_MM)
    rain = wet and not heavy_rain and (code in MODERATE_RAIN_CODES or hour.precip_mm >= MODERATE_RAIN_MM)
    light_rain = wet and not heavy_rain and not rain and (
        code in LIGHT_RAIN_CODES or hour.precip_mm >= LIGHT_RAIN_MM)
    strong = hour.gust_mph >= STRONG_GUST_MPH or hour.wind_mph >= STRONG_SUSTAINED_MPH
    return Conditions(
        thunder=thunder, ice=ice, snow=snow,
        heavy_snow=code in HEAVY_SNOW_CODES or hour.snow_cm >= HEAVY_SNOW_CM,
        heavy_rain=heavy_rain, rain=rain, light_rain=light_rain, strong_wind=strong,
        gusty=hour.gust_mph >= GUSTY_MPH and not strong,
        extreme_heat=hour.feels_f >= EXTREME_HEAT_F or hour.temp_f >= EXTREME_HEAT_F,
        extreme_cold=hour.feels_f <= EXTREME_COLD_F or hour.temp_f <= EXTREME_COLD_F,
    )


def severity(cond: Conditions) -> int:
    """Higher means it matters more for the note. 0 is pleasant weather."""
    if cond.thunder:
        return 100
    if cond.ice:
        return 90
    if cond.snow:
        return 80
    if cond.heavy_rain:
        return 70
    if cond.extreme_cold:
        return 65
    if cond.extreme_heat:
        return 60
    if cond.strong_wind:
        return 55
    if cond.rain:
        return 25
    if cond.light_rain:
        return 15
    return 0


def clauses(cond: Conditions) -> list[str]:
    """Up to two rider-facing conditions, most serious first. Empty when the hour is pleasant."""
    if cond.thunder:
        primary = "Thunderstorms"
    elif cond.ice:
        primary = "Ice"
    elif cond.heavy_snow:
        primary = "Heavy snow"
    elif cond.snow:
        primary = "Snow"
    elif cond.heavy_rain:
        primary = "Heavy rain"
    elif cond.extreme_cold:
        primary = "Extreme cold"
    elif cond.extreme_heat:
        primary = "Extreme heat"
    elif cond.strong_wind:
        primary = "Strong wind"
    elif cond.rain:
        primary = "Rain"
    elif cond.light_rain:
        primary = "Light rain"
    else:
        return []

    second = None
    if cond.strong_wind and primary != "Strong wind":
        second = "strong wind"
    elif cond.gusty:
        second = "gusty wind"
    return [primary, second] if second else [primary]


def _apply(plan: dict, origin: tuple[float, float], destination: tuple[float, float],
           now: float | None) -> None:
    now = time_now() if now is None else now
    start = datetime.fromtimestamp(now, NY)
    end = start + timedelta(minutes=max(float(plan["total_minutes"]), 1.0))
    lat = (float(origin[0]) + float(destination[0])) / 2
    lon = (float(origin[1]) + float(destination[1])) / 2
    hours = _fetch_in_time(lat, lon, start, end)
    if not hours:
        return
    walk = plan.get("just_walk")
    offered = isinstance(walk, dict)
    spoken = describe(hours, walk_offered=offered, walk_suggested=bool(offered and walk.get("suggested")))
    if not spoken:
        return
    if spoken["advice"] == "walk" and not offered:
        spoken = {
            "advice": "exposed",
            "note": spoken["note"].replace("Walking is the better choice.", "The bike trip is exposed."),
        }
    if spoken["advice"] == "walk" and offered:
        walk["suggested"] = True
    plan["weather"] = {"note": spoken["note"], "advice": spoken["advice"]}


def time_now() -> float:
    return time.time()


def _pleasant(hour: Hour, walk_suggested: bool) -> dict:
    part = _part_of_day(hour.start.hour)
    second = f"A good {part} to be outside." if walk_suggested else f"A good {part} to bike."
    return {"note": f"{_sky(hour.code)} and {_feel(hour.feels_f)}. {second}", "advice": "bike"}


def _timing(scored: list[tuple[int, Hour]], worst: int) -> str | None:
    if len(scored) < 2:
        return None
    start, end = scored[0][0], scored[-1][0]
    if end == worst and start < worst:
        return "arrive"
    if start == worst and end < worst:
        return "start"
    return None


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{parts[0]} and {parts[1]}"


def _sky(code: int) -> str:
    if code in (0, 1):
        return "Clear"
    if code == 2:
        return "Partly cloudy"
    if code in (45, 48):
        return "Foggy"
    return "Cloudy"


def _feel(feels_f: float) -> str:
    if feels_f < 40:
        return "cold"
    if feels_f < 55:
        return "cool"
    if feels_f <= 78:
        return "mild"
    return "warm"


def _part_of_day(hour: int) -> str:
    if 5 <= hour <= 11:
        return "morning"
    if 12 <= hour <= 16:
        return "afternoon"
    if 17 <= hour <= 20:
        return "evening"
    return "night"


def _url(lat: float, lon: float) -> str:
    key = os.environ.get("OPEN_METEO_API_KEY", "").strip()
    query = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "hourly": ",".join(_HOURLY[1:]),
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "mm",
        "timezone": "America/New_York",
        "forecast_days": "2",
    }
    if key:
        query["apikey"] = key
    base = CUSTOMER_URL if key else FREE_URL
    return f"{base}?{urllib.parse.urlencode(query)}"


def _num(value, default=None):
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
