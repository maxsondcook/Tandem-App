# PRD: Pick-up reroute while walking to the bike

## Problem

The drop-off dock is re-checked during the ride, but the pick-up dock is never re-checked during the walk to it. A rider can walk 5 minutes to a dock that emptied while they walked, when a backup was on the way.

## User

A Tandem rider in navigation, on the walking leg to the pick-up dock.

## Acceptance criteria

- About every minute while the rider walks to the pick-up dock, the app re-scores the pick-up dock and its backups.
- Every re-score measures walking from the rider's current GPS position, never from where the trip started. A dock that is farther from where the rider is now is not offered just because it was close to the start.
- The app keeps the rider on their pick-up dock, using the same rule as the drop-off reroute (2026-12-05): it switches by itself only when the dock stops renting, its % drops under 50%, or another dock is at least 30 seconds faster on average and at least as sure (to the nearest 5%). New walking route, new pick-up dock, same drop-off rule.
- When it switches, the navigation bar turns red and says "Washington Pl is running out of bikes. Go to University Pl instead · +1 min". The same sentence is spoken aloud (unless voice is muted).
- If the rider is within 100 m of their pick-up dock, the app never switches them to a different dock.
- If the pick-up dock has 0 bikes in the live feed, it is treated as having no bike (0%) and the switch happens at once.
- The drop-off dock is re-picked from the new pick-up dock, so the total plan stays the best.

## Data needed

- The live feed and the v5 bike model (`model_v5.bike_chances`), as today.
- The rider's current GPS position, sent with each check and not stored.
- Walk times from the current position to each candidate (Google Routes walking matrix, one row). The calls are limited by the existing Google budget. If the budget is used up, fall back to straight-line distance × detour.

## Endpoint contract

- Method: `POST`
- Path: `/api/reroute-start`
- Request: `{ "position": {lat, lon}, "station_id": "<current pick-up>", "destination": {lat, lon} }`
- Response: `{ "reroute": false, "chance_bike": 85 }` or `{ "reroute": true, "reason": "…", "spoken": "…", "new_start_dock": {…as in /api/plan}, "end_dock": {…}, "route": [walk, ride, walk] }`
- Rate-limited: at most 2 per minute per client.

## Screen

```
┌──────────────────────────────────────┐
│ ⟳ Rerouting                           │  ← red bar
│   Washington Pl is running out of     │
│   bikes. Go to University Pl · +1 min │
│ 🚶 Walking       Arrive 4:52 PM       │
└──────────────────────────────────────┘
              map (new walk line)
```
