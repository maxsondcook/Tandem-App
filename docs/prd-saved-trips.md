# PRD: Saved trips and plan ahead

## Problem

Most Citi Bike trips are repeats: home to work, work to the gym, the dorm to a class building. Today a rider types both addresses on every trip, even when it is the same ride as yesterday. And Tandem only answers "what if I leave right now?", while riders often decide a little ahead: "I'm out of this meeting in 20 minutes, will there be a bike and a dock then?"

## User

A rider on the "Where to?" screen who takes the same few trips each week, or who is about to leave soon but not this minute. There are no accounts yet, so this rider is one person on one browser. Typing, voice, "Use my location", Home and My places all keep working as they do today.

## What it does

```
Where to?
YOUR TRIPS                                   Edit
[ Commute          ] [ Back home        ] [ Gy…
[ 10 Home St → 99… ] [ 99 Work Ave → 1… ]

From / To ...
Leave        ( Now ) ( 10 min ) ( 20 min ) ( 30 min )
Route options ...
[ Plan for 5:05 PM → ]
```

- **Saved trip:** a name ("Commute") plus a start and a destination. Saving happens from a plan: "Save trip" at the bottom of the plan summary, with the name prefilled as "{start} to {destination}".
- **Your trips:** a row of cards above the search card, most recently used first. One tap fills both boxes and plans the trip straight away. Hidden when nothing is saved, so the screen looks as it did before.
- **Leave:** Now (default), or in 10, 20 or 30 minutes. Every % on the plan is then for a rider who sets off that much later, and the times on the plan count from then.

A saved trip stores the two ends, never the docks. Docks fill and empty all day, so a saved trip is planned fresh with live data every time it is opened, exactly like a typed one.

## Acceptance criteria

### Saving

- After a plan is shown, "Save trip" sits at the bottom of the summary card. Tapping it asks for a name, prefilled with "{start} to {destination}" (short labels; "Here" for "Current location").
- Saving a name that already exists says "Replaces your trip called {name}" and the button reads "Replace".
- A trip planned from "Current location" saves its start as "Current location", not the coordinates. Opening it asks the browser for the location again.
- Picks from Google keep only their place ID, not Google's coordinates (Google's terms allow storing place IDs). OpenStreetMap picks keep their coordinates. Typed text is kept as typed and looked up again.
- When the plan on screen is already a saved trip, the summary says "Saved as {name}" instead of the button.
- Up to 10 trips. At the limit, the name form says one has to be removed first (replacing one by name still works).

### Using

- Tapping a trip card fills From and To and plans the trip, with the current Leave choice and route options.
- If it can't be planned (place not found, no docks nearby, location denied), the usual error shows and the boxes stay filled so the rider can fix one end.

### Managing

- "Edit" next to "Your trips" shows a remove button on each card. Removing shows "Removed {name}. Undo" for a few seconds.

### Plan ahead

- "Leave" has Now, 10 min, 20 min and 30 min. With a later choice the main button reads "Plan for {time}".
- The plan for later shows "Leaving at {time}" with "The % are for then. Docks are checked again live when you start." The arrival time and each drop-off dock's arrival count from that start.
- Changing Leave while a plan is on screen re-plans it at once (like route options).
- Starting a ride sets Leave back to Now: a ride starts now.
- Not saved: Leave is for this plan only and starts at Now on every visit.

## Why only up to 30 minutes

The model predicts the change in bikes and docks from the counts in the feed now, for trips 5 to 60 minutes ahead. Leaving later adds the wait to the minutes it is asked about, so 30 minutes of waiting plus a typical walk and ride stays inside the range it was trained on. "Tomorrow at 8:40" would need a different model (a station's usual pattern by time of day, without today's counts), so it is out of scope here.

## Data

Stored in the browser's `localStorage`, under `tandem.trips.v1`:

```json
[
  { "id": "…", "name": "Commute", "used": 1765300000000,
    "from": { "lat": 40.7295, "lon": -73.995, "label": "10 Home St" },
    "to": { "place_id": "ChIJ…", "label": "NYU Stern, 44 W 4th St" } }
]
```

An end is one of `{current: true, label}`, `{place_id, label}`, `{lat, lon, label}` or `{address, label}`.

Why the browser and not Postgres: there is no login yet, so the server can't tell riders apart. Device storage works today and keeps where riders live and work off the server. Once accounts exist, the same shape can move into a `saved_trips` table keyed by user.

## Endpoint contract

One new optional field on the existing planner:

- `POST /api/plan` takes `leave_in`: minutes from now the rider will set off, 0 to 30. Missing, `null` or 0 means now. Anything else (negative, over 30, not a number) is a 400.
- The response adds `leave_in_minutes` (0 for now). Everything else is unchanged; the % in it are for the later start.
- The weather note looks at the hours of the later trip.

## Out of scope

- Planning further ahead than 30 minutes, scheduled rides and reminders.
- Saving the chosen docks.
- Syncing trips across devices (needs accounts).
- Merging with Home and My places (they fill one box; a trip fills both). A later pass could offer saved places as trip ends.
