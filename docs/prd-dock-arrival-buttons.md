# PRD: End ride / Dock is full at the drop-off dock

## Problem

At the drop-off dock, the rider can find it full even when the app showed a high % (a broken dock, someone parked across it, the feed is late). Today the only fix is the automatic reroute check, which trusts the feed, so a rider standing at a full dock has no way to tell the app. We also never learn what really happened at the dock. Riders won't answer a survey (they close the app), so most of that has to be worked out without them.

## User

A Tandem rider in navigation who has just reached their drop-off dock. Their hands are on the bike and they glance at the phone once. Guests and signed-in riders get the same thing.

## Acceptance criteria

- No buttons are shown on the plan screen, during the walk to the pick-up dock, at the pick-up dock, or during the ride.
- When GPS puts the rider within about 40 m of the drop-off dock, two large buttons appear side by side under the navigation bar: green "End ride" on the left and red "Dock is full" on the right. They fill the width of the screen and are big enough to hit with a thumb.
- Tapping "End ride" hides both buttons and moves navigation to the final walk ("You've arrived at …" when there is no walk left).
- Tapping "Dock is full" hides both buttons and reroutes straight away, with no confirmation step. The new dock is picked from the rider's current position, not the original start, using the same rule as today's reroute. The navigation bar turns red and shows "Rerouting" with the new dock name and its %.
- After a "Dock is full" reroute, the two buttons appear again only when the rider reaches the new dock.
- If the rider taps neither button (or closes the app), nothing on screen asks them anything afterwards.
- The buttons never show a word in place of a %, and never ask a question.

## Data needed

- A `trips` table in the existing Postgres (`app/db.py`): `trip_id`, `started_at`, start and end `station_id`, the % shown for each (bike at pick-up, room at drop-off), the planned arrival time at the drop-off dock, and `outcome`.
- `outcome` is one of `ended` (green tap), `full` (red tap), `inferred_ok` / `inferred_full` (from GPS + feed), or `assumed_ok`.
- How the inference works when nothing is tapped:
  1. If the app was still open, the last GPS point within 40 m of the dock is the arrival time.
  2. Otherwise the planned arrival time is used.
  3. At that time, the dock's live count from the feed's in-memory history (`live.count_ago`) decides: at least 1 free dock = `inferred_ok`, 0 = `inferred_full`.
  4. If there is no feed data for that minute, the outcome is `assumed_ok`.
- A rerouted trip keeps the same `trip_id` and records the final dock.
- No rider location is stored, only station ids and times. No account is needed.

## Endpoint contract

Start a trip record when navigation starts:

- Method: `POST`
- Path: `/api/trips`
- Request: `{ "start_station_id": "…", "end_station_id": "…", "chance_bike": 100, "chance_open": 85, "arrive_at": "2026-12-05T17:20:00-05:00" }`
- Response: `{ "trip_id": "uuid" }`. Rate-limited like the other endpoints. On a database error, the app keeps navigating without a trip id.

Record what happened:

- Method: `POST`
- Path: `/api/trips/{trip_id}/outcome`
- Request: `{ "outcome": "ended" | "full" | "arrived", "station_id": "…", "at": "ISO time" }`. `arrived` is sent when GPS reaches the dock and no button has been tapped yet.
- Response: `{ "ok": true }`

Reroute on "Dock is full" uses the existing `POST /api/reroute` with `{ "position", "station_id", "destination", "pretend_full": true }` (rename the flag to `dock_full` and keep `pretend_full` as an alias). The response is unchanged: `reroute`, `reason`, `new_end_dock`, `route`.

A background job runs every 5 minutes. For trips past `arrive_at` + 5 min with no outcome, it fills in `inferred_*` or `assumed_ok`.

## Screen

Navigation, arriving at the drop-off:

```
┌──────────────────────────────────────┐
│ 📍 In 130 ft                          │
│    Dock your bike at E 10 St & Ave A  │
│ 🚲 Biking        Arrive 4:37 PM · 2 min│
├──────────────────┬───────────────────┤
│    End ride      │   Dock is full    │   ← green | red, only within ~40 m
├──────────────────┴───────────────────┤
│               map                    │
```

Prototype: `localhost:8002/?dockbuttons` (local only, not committed).
