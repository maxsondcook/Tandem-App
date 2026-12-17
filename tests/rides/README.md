# Ride tests

Sample rides that play through the real app (the Flask routes and the planner) and say pass or fail.
Plan and catalog: [docs/ride-test-roadmap.md](../../docs/ride-test-roadmap.md).

```bash
python3 -m pytest tests/rides -v          # every ride
python3 -m pytest tests/rides -k R09      # one ride
python3 tests/rides/ride_runner.py R09    # print what happens at each step (no checks)
```

Nothing leaves the laptop: the Citi Bike feed is fake and scripted by the ride, the % comes from
the ride file, times are straight-line estimates, and addresses come from the city file. The clock
is fake too, so a 20-minute ride takes a fraction of a second.

```
tests/rides/
  cities/grid.yaml   the docks and named places rides use
  rides/R*.yaml      one sample ride per file
  ride_runner.py     plays a ride and checks it
  test_rides.py      makes every ride file a pytest test
  test_rules.py      Phase 2: rules every trip must follow, on thousands of random cities
```

`test_rules.py` uses `hypothesis`: it makes up random docks, %, places and junk requests, and when a
rule breaks it shrinks the city to the smallest one that still breaks it and prints it. Copy that city
into a ride file (or a plain test, as `test_a_dock_showing_50_percent...` does) so it stays fixed.
The margins you decided (0.5 min ties and reroutes, 2 min "just walk") are written in the test itself, so
changing them in the planner fails the test until you change them here too.

Test-only packages: `pip install -r tests/requirements.txt` (pytest, PyYAML, hypothesis).

## Writing a ride

```yaml
name: Dock fills while riding
covers: [G2, G7, G10]          # IDs from the catalog in docs/ride-test-roadmap.md
story: What happens, in plain words.

start_time: "2026-12-08 08:50" # optional; New York time. Default: a Tuesday at 8:30 am
google: off                    # optional: off (default) | failing | over_budget
rate_limit: 3                  # optional: route requests a minute (default: no limit)
model: v5                      # optional: use the real model instead of the % below

feed:                          # minute -> what changes. Docks start as in the city file.
  3: {E1: [20, 0]}             #   [bikes, open docks]
  7: {E2: {returning: false}}  #   or any of: bikes, docks, renting, returning
  8: {E3: gone}                #   the dock stops reporting
  9: {loaded: false}           #   the server restarts (no feed), `loaded: true` to bring it back
chances:                       # minute -> % chance of ROOM at a drop-off dock (default 100)
  3: {E1: 0}
bike_chances:                  # minute -> % chance of a BIKE at a pick-up dock (default 100)
  0: {S1: 5}

known_issue: >                 # optional: the app gets this ride wrong today. It shows as
  What's wrong.                # "expected to fail"; once fixed, the run tells you to remove this.

steps:
  - plan: {from: home, to: work}    # places from the city file, a dock id, [lat, lon],
    expect: {end_dock: E1}          # {address: home} (typed, not picked), or `here`
  - walk_to_bike:
  - ride:                           # until arrival, or {minutes: 3} to stop early (End)
    expect: {reroutes: [E2, E3], arrived_at: E3}
  - walk_to_destination:
```

**Actions and what each one lets you check in `expect`:**

| Action | Checks |
|---|---|
| `plan: {from, to}` | `status`, `error`, `start_dock`, `end_dock`, `start_backup`, `end_backup`, `other_end_docks`, `sure_end_dock`, `chance_bike`, `chance_open`, `start_at_risk`, `at_risk`, `just_walk` (hidden / shown / suggested), `router`, `total_minutes`, `expected_minutes` |
| `pick_end: E2` | `status`, `error`, `end_dock`, `legs` |
| `just_walk:` | `status`, `legs`, `minutes` |
| `wait: 5` | nothing; the clock moves 5 minutes |
| `walk_to_bike:` | `bike_at_pickup` |
| `ride:` | `reroutes`, `reasons`, `warnings`, `offers`, `check_failures`, `arrived_at`, `room_at_dropoff` |
| `walk_to_destination:` | `arrived`, `minute` (minutes since the ride started) |
| `suggest: wor` | `status`, `count` |
| `live:` | `with_status`, `google_maps` |

A value can be exact (`end_dock: E1`), `{contains: text}`, `{at_least: n}` or `{between: [a, b]}`.

**Checked on every plan and every reroute, in every ride:** walk/bike/walk legs; start ≠ end dock;
the start dock really has a bike and the end dock takes returns; minutes add up; expected time is a real number
of minutes; every % is 0–100 in steps of 5 and shown as just "85%", never a word.

**Found a bug?** Write the ride that shows it first (with `known_issue:`), then fix the app and delete
the `known_issue` line.
