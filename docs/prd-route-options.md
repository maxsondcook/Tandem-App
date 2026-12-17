# PRD: Route options (avoid cobblestone, fastest or safer roads)

## Problem

Tandem draws the bike leg with whatever route Google thinks is fastest. That route can run over cobblestone (rough on a Citi Bike, and slippery when wet), through a block closed for construction, or down a street with no bike lane and a long record of cyclists being hit. Riders who care have no way to tell the app, so they either follow a route they don't like or leave the app.

Riders should be able to set this once, the way Apple Maps lets you "Avoid tolls", and not think about it again.

## User

A Tandem rider planning or riding a trip. Most never open the options. The ones who do are either riders who hate cobblestone, or riders (often new or nervous) who will trade a few minutes for protected lanes and quieter, better-paved streets. Guests and signed-in riders get the same thing.

## The two options

```
Route options
  Avoid cobblestone            [on]
  Route:   ( Fastest )  ( Safer roads )
```

- **Avoid cobblestone** — on by default. While it's on, the bike leg never uses a cobbled street, except the last bit next to a dock that is itself on a cobbled street (see below).
- **Fastest / Safer roads** — Fastest by default.
  - **Fastest:** the quickest bike route that obeys the cobblestone setting and doesn't go through a closed block.
  - **Safer roads:** prefers protected bike lanes, then painted lanes; stays off streets with many cyclist crashes, poor pavement and recent pothole reports; and doesn't go through a closed block. It accepts a longer ride for that, up to a limit.

**Closures are avoided in both modes.** A closed block isn't faster, so it isn't a safety preference.

**No dock is ever banned.** About 28 of the 2,520 docks are within 15 m of a cobbled street (DUMBO, the Meatpacking District, SoHo, Tribeca, Red Hook). If the pick-up or drop-off dock is one of them, the route may use cobblestone within 40 m of that dock, and the step says "Walk your bike the last 40 m (cobblestone)" (or "the first 40 m" at pick-up).

## Acceptance criteria

- Under the address boxes is a "Route options" line. Tapping it opens the two controls. It shows a short summary when closed: "Avoids cobblestone · Fastest".
- Both settings are saved on the device and come back after a reload or a new visit. Nothing is saved on the server.
- Changing a setting while a plan is on screen re-plans the trip straight away.
- With "Avoid cobblestone" on, no bike leg on the map runs along a cobbled street, except within 40 m of a cobbled dock, and that step tells the rider to walk the bike.
- With it off, routes are the same as today's for the same trip (Fastest mode).
- With "Safer roads", the plan says why under the "Bike N min" step, in one line, only when the safer route differs from the fastest one: "2 min longer, 1.4 km more protected lane" or "Avoids 3 streets with cyclist crashes".
- If the safer route would add more than 8 minutes or 40% to the ride (whichever is smaller), the fastest route is used and the line says "No safer route close enough; showing the fastest."
- If no cobblestone-free route can be found, the plan uses the best one it has and says so in red under the "Bike N min" step: "Includes 60 m of cobblestone on Water St." The rider is never sent the wrong way silently.
- When Google is over the daily budget (straight lines only), the plan says "Route not checked for cobblestone or closures." It never claims a straight line is clean.
- A route never passes through a block with a construction closure in effect at the time the rider will be there.
- Mid-ride reroutes, "No bike", "Dock is full" and a dock picked by hand all use the same settings. The settings are locked during a ride ("You can change these after this ride."), and a red note on a reroute goes into the ride log.
- Walking legs are not affected.

## How a route is picked

Today the planner picks docks with travel times only (`computeRouteMatrix`), then draws each leg with one `computeRoutes` call (`app/routing.py`, `GoogleRouter.leg`). Route options change only the second step, for the bike leg:

1. Ask Google for the bike leg with `computeAlternativeRoutes: true`. That returns up to 3 routes in the same call.
2. Score each route against the road data (below). With cobblestone on, a route that touches cobblestone outside the 40 m dock allowance is thrown out. A route through an active closure is thrown out.
3. **Fastest:** keep the quickest route left. **Safer roads:** keep the route with the lowest *safety cost* (below), within the 8 min / 40% limit of the quickest.
4. If every route was thrown out, try once more with a via-point about 100 m to the side of the first cobbled or closed stretch (the side nearer the straight line between the docks), which pulls the route onto a parallel street. Google's pass-through "via" points work only for driving, so this is a stop-over point; the rider doesn't see it. Then stop (at most 2 Google calls per bike leg) and use the least-bad route (fewest closures, then least cobblestone, then quickest) with a red note.
5. The ride time shown is the chosen route's own time, not the matrix estimate.

**Known limit (v1):** docks are still chosen before the route, so a dock pair whose only routes are cobbled can still be picked. The red note covers that case. If it happens often, a later version can give the planner a cobblestone penalty per dock pair.

### Safety cost (Safer roads)

Measured along the route. Starting weights, to tune on real trips:

| Thing on the route | Cost |
|---|---|
| Ride time | 1 per minute |
| No bike lane | +1.5 min per km |
| Painted or shared lane | +0.5 min per km |
| Protected lane | 0 |
| A cyclist injured or killed within 20 m, last 3 years | +0.3 min each |
| Poor pavement (bottom rating band) | +1 min per km |
| A pothole reported to 311 within 15 m, last 30 days | +0.2 min each |

## Data needed

All public, no keys. Checked 2026-12-07.

| Layer | Source | What's in it | How fresh | Kept as |
|---|---|---|---|---|
| Cobblestone | OpenStreetMap streets tagged `surface=sett`, `cobblestone` or `unhewn_cobblestone` (not `paving_stones`, which is mostly smooth pavers on sidewalks) | 285 road and cycleway pieces, about 27 km | Changes rarely | A file in the repo, rebuilt by a script |
| Bike lanes | NYC DOT "New York City Bike Routes" (`mzxg-pwib`) | 24,461 current segments: Protected, Conventional, Shared, Buffered, etc. | Last updated 2026-07-24 | A file in the repo, rebuilt by a script |
| Pavement | NYC DOT "Street Pavement Ratings" (`6yyb-pb25`) | Block-by-block ratings, inspected 2018 to 2026 | Updated 2026-12-01 | A file in the repo, newest rating per block |
| Closures | NYC DOT "Street Closures due to Construction Activities by Block" (`i6b5-j7bu`) | Block line, start and end date, purpose; about 1,900 run past today | Daily | Loaded on start, refreshed daily in the background (like `station_information`) |
| Crashes | NYPD "Motor Vehicle Collisions - Crashes" (`h9gi-nx95`) | 14,062 crashes with a cyclist hurt or killed since 2024-01-01 | Daily, about 3 days behind | Refreshed daily |
| Potholes | 311 Service Requests (`erm2-nwe9`), descriptor "Pothole" | 9,411 in the last 90 days | Daily, about 3 days behind | Refreshed daily |

Not verified yet:

- **What the pavement numbers mean.** About 74,000 blocks show `0.0`, which probably means "not rated". The scale of the rest (seen from about 1.6 upward) needs DOT's data dictionary before picking the "poor" band.
- **Whether Google returns alternatives for bike routes,** and whether asking for them changes the price per call. This needs one test call with the Railway key. If there are no alternatives, step 1 gives one route and the via-point step does all the work, at up to 2 calls per bike leg.
- **OpenStreetMap coverage.** Cobbled streets are tagged by volunteers. Some will be missing and a few will be wrong.

The road files are matched to a route by a simple grid lookup in memory (no PostGIS). The static files should stay well under a few MB in total. Nothing about the rider's route or location is stored.

## Endpoint contract

Every endpoint that returns a bike leg takes the settings, and leaving them out means the defaults:

- `POST /api/plan`, `/api/reroute`, `/api/reroute-start`, `/api/end-route` accept
  `"route_options": { "avoid_cobblestone": true, "prefer": "fastest" | "safer" }`.
  Anything else in `prefer` is a 400.

Each bike leg in the response gets two new fields:

```json
{
  "mode": "BICYCLE",
  "minutes": 11.5,
  "path": [...],
  "steps": [...],
  "checked": true,
  "road_notes": [
    { "kind": "cobblestone_dock", "meters": 40, "text": "Walk your bike the last 40 m (cobblestone)" },
    { "kind": "safer", "text": "2 min longer, 1.4 km more protected lane" }
  ]
}
```

- `checked: false` means straight lines (over budget or no key): the route could not be checked.
- `road_notes[].kind` is one of `cobblestone_dock`, `cobblestone` (red: unavoidable), `closure` (red: unavoidable, "Goes past construction on Hudson Street; the street may be closed."), `safer`, `no_safer_route`, `already_safest` (Safer roads on, and the fastest route is also the safest: "Already the safest route: 2.6 km of protected bike lane, no cyclist crash sites"), `not_checked`.
- `minutes` on the bike leg is the chosen route's own ride time. The plan's `total_minutes`, `expected_minutes` and the drop-off dock's `bike_minutes` and fee follow it. The drop-off % stays the one for the estimated arrival.
- `checked` is also false if the road files in `app/roads/` are missing on the server.

## Screen

Plan screen, options open:

```
┌──────────────────────────────────────┐
│ From  [ 75 E 3rd St              ]   │
│ To    [ Front St & Washington St ]   │
│ ▸ Route options                      │
│   Avoid cobblestone          [ on ]  │
│   Route  [ Fastest ][ Safer roads ]  │
│              [ Get route ]           │
├──────────────────────────────────────┤
│ 🚲 Ride 14 min                        │
│    2 min longer, 1.4 km more         │
│    protected lane                    │
│    Walk your bike the last 40 m      │
│    (cobblestone)                     │
└──────────────────────────────────────┘
```

## Tests (ride-test catalog)

Rows added to `docs/ride-test-roadmap.md`. Unit tests in `tests/test_roads.py` and `tests/test_route_options.py` (listed in `tests/coverage.yaml`); screen tests in `tests/e2e/specs/route-options.spec.js`. The screen-test world has no Google, so its server can fake the notes (`road_notes` in a scenario) and reports the options each bike leg was planned with (`GET /__test/route-options`).

| ID | What | Status |
|---|---|---|
| A22 | Settings survive a reload | now |
| B13 | Straight lines: "Route not checked" | now |
| C21 | Fastest route crosses cobbles: a clean alternative is used | now |
| C22 | Cobbled dock: "Walk your bike the first/last 40 m" | now |
| C23 | No clean route even with a via-point: least-bad, red note | now |
| C24 | Safer roads picks the protected-lane route and says why | now |
| C25 | Safer route over the 8 min / 40% limit: fastest, with a note | now |
| C26 | A closed block is never chosen, in either mode | now |
| C27 | Setting off, Fastest: the same route as before | now |
| C28 | Bad `route_options` → 400 | now |
| G14 | Reroutes, "No bike", "Dock is full" and a hand-picked dock keep the settings | now |

Google is faked in tests with recorded alternative routes, so no test calls Google.

## Build order

1. Road data: a script that builds the static files (cobblestone, bike lanes, pavement), plus the daily loader for closures, crashes and potholes. Unit tests for matching a route to the data.
2. Route choice: alternatives, scoring, via-point fallback, `route_options` on all four endpoints, `road_notes`.
3. Screen: the options panel, saved settings, notes under the ride time, screen tests.

One pull request per step.
