"""What the docks around a dock have been doing: the "filling fast" / "emptying fast" note.

For a dock, add up how much its free docks (drop-off) or bikes (pick-up) changed over the last 15 minutes,
together with its nearest neighbours. A neighbourhood that is filling up is an early warning the dock
itself may be next, which is something the Citi Bike app doesn't show. The same idea is an input in the
model work in alexxu2027/tandem (neighbour_change_15); here it is shown to the rider as a plain count.

Uses only the app's live feed history (app/live.py keeps the last 20 minutes), so it costs no requests.
"""

from __future__ import annotations

from app.live import LiveFeed, Station
from app.routing import meters_between

NEIGHBOURS = 5          # the dock plus its 5 nearest docks, as in the model work
MINUTES = 15
MAX_METERS = 600        # neighbours further than this (outer boroughs) are left out
NOTABLE_DROP = 5        # show the note when the area lost at least this many (docks or bikes)


def neighbours(feed: LiveFeed, station: Station, k: int = NEIGHBOURS) -> list[Station]:
    """The k nearest other docks in the feed, within MAX_METERS."""
    here = (station.lat, station.lon)
    near = sorted(
        ((meters_between(here, (s.lat, s.lon)), s) for sid, s in feed.stations.items()
         if sid != station.station_id and sid in feed.status),
        key=lambda pair: pair[0])
    return [s for m, s in near[:k] if m <= MAX_METERS]


def area_trend(feed: LiveFeed, station: Station, count: str, now: float | None = None) -> dict | None:
    """Change in free docks (count="docks") or bikes (count="bikes") over the last 15 minutes at this dock
    and its neighbours, added up. None until the app has watched this dock for 15 minutes.

    Neighbours the app hasn't watched long enough are skipped (they'd count as "no change")."""
    if station.station_id not in feed.status or feed.count_ago(station.station_id, MINUTES, now, count) is None:
        return None
    change, used = 0, 0
    for s in [station, *neighbours(feed, station)]:
        past = feed.count_ago(s.station_id, MINUTES, now, count)
        st = feed.status.get(s.station_id)
        if past is None or st is None:
            continue
        change += (st.docks if count == "docks" else st.bikes) - past
        used += 1
    return {"count": count, "change": change, "minutes": MINUTES, "docks_counted": used,
            "notable": change <= -NOTABLE_DROP}
