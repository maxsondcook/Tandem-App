"""Live Citi Bike data, kept in memory and overwritten on every poll.

Two GBFS feeds:
  station_information  names, locations, capacity   -> refreshed once a day
  station_status       bikes / e-bikes / open docks  -> checked every POLL_SECONDS

Memory stays flat: each poll replaces the previous snapshot instead of adding to it.
The only history kept is one reading (open docks, bikes) per station per minute for the last
HISTORY_MINUTES, which is what the models need (the 5- and 15-minute trends).

Polling is cheap: requests send the last ETag, so when the feed hasn't changed
Citi Bike answers 304 Not Modified with no body instead of the ~1 MB file.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass

log = logging.getLogger(__name__)

FEED_BASE = "https://gbfs.citibikenyc.com/gbfs/en"
STATUS_URL = f"{FEED_BASE}/station_status.json"
INFO_URL = f"{FEED_BASE}/station_information.json"

POLL_SECONDS = 10           # how often we ask; unchanged feeds cost a 304 with no body
INFO_REFRESH_SECONDS = 24 * 60 * 60
HISTORY_MINUTES = 20        # keep a little more than the model's 15-minute lookback
USER_AGENT = "Tandem/1.0 (student project)"


@dataclass(frozen=True, slots=True)
class Station:
    station_id: str
    name: str
    lat: float
    lon: float
    capacity: int
    # Citi Bike's own "rent here" links from the feed (GBFS rental_uris). They open the Citi Bike app
    # on its QR scanner; Tandem can't unlock bikes itself (no public unlock API), so it hands off there.
    unlock_ios: str | None = None
    unlock_android: str | None = None


@dataclass(frozen=True, slots=True)
class Status:
    bikes: int
    ebikes: int
    docks: int
    is_renting: bool
    is_returning: bool
    reported_at: int  # unix seconds, from Citi Bike
    docks_disabled: int = 0   # out of service; not counted in `docks`
    bikes_disabled: int = 0   # reported broken; not counted in `bikes`


def _https(url) -> str | None:
    """Only pass on https links, so a bad feed value can't put another kind of link on the page."""
    return url if isinstance(url, str) and url.startswith("https://") else None


def parse_information(payload: dict) -> dict[str, Station]:
    out = {}
    for s in payload["data"]["stations"]:
        uris = s.get("rental_uris") or {}
        out[s["station_id"]] = Station(s["station_id"], s["name"], float(s["lat"]), float(s["lon"]),
                                       int(s.get("capacity") or 0),
                                       unlock_ios=_https(uris.get("ios")), unlock_android=_https(uris.get("android")))
    return out


def parse_status(payload: dict) -> dict[str, Status]:
    out = {}
    for s in payload["data"]["stations"]:
        if not s.get("is_installed"):
            continue
        out[s["station_id"]] = Status(
            bikes=int(s.get("num_bikes_available", 0)),
            ebikes=int(s.get("num_ebikes_available", 0)),
            docks=int(s.get("num_docks_available", 0)),
            is_renting=bool(s.get("is_renting")),
            is_returning=bool(s.get("is_returning")),
            reported_at=int(s.get("last_reported", 0)),
            docks_disabled=int(s.get("num_docks_disabled") or 0),
            bikes_disabled=int(s.get("num_bikes_disabled") or 0),
        )
    return out


class LiveFeed:
    """Holds the latest snapshot. Readers get plain dicts; the poller swaps them in whole."""

    def __init__(self) -> None:
        self.stations: dict[str, Station] = {}
        self.status: dict[str, Status] = {}
        self.updated_at: float | None = None     # when the feed itself last changed (Citi Bike's clock)
        self.checked_at: float | None = None     # when we last asked
        self.last_error: str | None = None
        self._history: dict[str, deque[tuple[float, int, int]]] = {}   # station -> (minute, docks, bikes)
        self._etags: dict[str, str] = {}
        self._info_loaded_at = 0.0
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # ---- reading -------------------------------------------------------------

    def count_ago(self, station_id: str, minutes: int, now: float | None = None,
                  count: str = "docks") -> int | None:
        """Open docks (or bikes) `minutes` ago, or None if we haven't watched this station that long."""
        hist = self._history.get(station_id)
        if not hist:
            return None
        at = 1 if count == "docks" else 2
        cutoff = (now or time.time()) - minutes * 60
        past = None
        for reading in hist:
            if reading[0] <= cutoff:
                past = reading[at]
            else:
                break
        return past

    def docks_ago(self, station_id: str, minutes: int, now: float | None = None) -> int | None:
        return self.count_ago(station_id, minutes, now, "docks")

    def docks_change(self, station_id: str, minutes: int = 15, now: float | None = None) -> int:
        """Open docks now minus open docks `minutes` ago (0 if we haven't been running that long)."""
        current = self.status.get(station_id)
        past = self.docks_ago(station_id, minutes, now)
        return 0 if past is None or current is None else current.docks - past

    def summary(self) -> dict:
        return {
            "stations": len(self.stations),
            "with_status": len(self.status),
            "feed_updated_at": self.updated_at,
            "checked_at": self.checked_at,
            "age_seconds": None if self.updated_at is None else round(time.time() - self.updated_at),
            "last_error": self.last_error,
            "polling": bool(self._thread and self._thread.is_alive()),
        }

    # ---- updating ------------------------------------------------------------

    def apply_status(self, payload: dict, now: float | None = None) -> None:
        now = now or time.time()
        status = parse_status(payload)
        minute = now - now % 60
        for sid, st in status.items():
            hist = self._history.setdefault(sid, deque())
            if hist and hist[-1][0] == minute:
                hist[-1] = (minute, st.docks, st.bikes)
            else:
                hist.append((minute, st.docks, st.bikes))
            while hist and hist[0][0] < now - HISTORY_MINUTES * 60:
                hist.popleft()
        for gone in self._history.keys() - status.keys():
            del self._history[gone]
        self.status = status                       # one reference swap: readers never see half an update
        self.updated_at = float(payload.get("last_updated") or now)

    def _get(self, url: str) -> dict | None:
        """GET with If-None-Match. Returns None when the feed hasn't changed (304)."""
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        if url in self._etags:
            req.add_header("If-None-Match", self._etags[url])
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                if etag := res.headers.get("ETag"):
                    self._etags[url] = etag
                return json.load(res)
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                return None
            raise

    def poll_once(self) -> None:
        now = time.time()
        with self._lock:
            try:
                if not self.stations or now - self._info_loaded_at > INFO_REFRESH_SECONDS:
                    info = self._get(INFO_URL)
                    if info is not None:
                        self.stations = parse_information(info)
                    self._info_loaded_at = now
                payload = self._get(STATUS_URL)
                if payload is not None:
                    self.apply_status(payload, now)
                self.last_error = None
            except Exception as exc:  # keep the last good snapshot; try again next tick
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.warning("Citi Bike poll failed: %s", self.last_error)
            finally:
                self.checked_at = now

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return

        def run() -> None:
            while True:
                self.poll_once()
                time.sleep(POLL_SECONDS)

        self._thread = threading.Thread(target=run, name="citibike-poller", daemon=True)
        self._thread.start()


feed = LiveFeed()
