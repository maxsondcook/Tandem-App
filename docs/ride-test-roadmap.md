# Ride tests: everything that can happen in a ride, and the roadmap to test it

Written 2026-12-05. Goal: one command that replays a library of sample rides through the app and
says **pass** or **fail**, and that has to pass before anything reaches riders.

The plan in three steps (the steps you asked for):

1. **Catalog** — every thing that can happen in a ride (this file, part 1). Each item has an ID.
2. **Sample rides** — concrete trips that string catalog items together (part 2 starts the list).
3. **The test file** — a runner that plays every sample ride and reports pass/fail (part 3 + roadmap).

Status tags in the catalog:
- **now** — the app does this today, so it gets a test now.
- **gap** — can happen in real life but the app doesn't handle it yet. The test is written as
  "expected to fail" so we see it, and it flips to a real test when the feature ships.
- **PRD** — part of a planned feature in `docs/prd-*.md`; tests get added with the feature.

---

## Part 1 — The ride catalog

A ride goes: **enter the trip → get a plan → choose → walk to the bike → pick up → ride → drop off →
walk → arrive**. Things can also go wrong at any point (section J) and the world around the app can
change (section K).

### A. Entering the trip

| ID | What happens | Status |
|---|---|---|
| A1 | Type a start address and press Go without picking a suggestion | now |
| A2 | Type 3+ letters and pick one of the suggestions (street, borough, ZIP) | now |
| A3 | Type fewer than 3 letters: no suggestions | now |
| A4 | Ambiguous address ("75 3rd") shows the different matches | now |
| A5 | Suggestion in New Jersey is filtered out | now |
| A6 | Address that doesn't exist → "couldn't find" (404) | now |
| A7 | Very long text, emoji, symbols in the address box | now |
| A8 | Empty start, or empty destination | now |
| A9 | "Use my location": allowed | now |
| A10 | "Use my location": denied, or times out | now |
| A11 | Use my location, then edit the box (location is dropped) | now |
| A12 | Voice: speak the start / destination, then confirm from the suggestions | now |
| A13 | Voice on a browser without speech recognition (button hidden) | now |
| A14 | Voice hears nothing, or hears the wrong place | now |
| A15 | Destination typed as a dock name | now |
| A16 | Start and destination are the same place | now |
| A17 | Start or destination outside the Citi Bike area (no docks nearby) | gap |
| A18 | Typing fast enough to hit the suggestion rate limit (90/min) | now |
| A19 | Saved places: home/work, signed in or as a guest | PRD |
| A20 | Plan for later: leave now or in 10, 20 or 30 minutes; every % is for that start (docs/prd-saved-trips.md) | now |
| A21 | "Docks near me" with no destination | PRD |
| A22 | Route options (avoid cobblestone, Fastest / Safer roads) are saved on the phone and survive a reload | now |
| A23 | Saved trips: save a start and destination under a name, plan it again in one tap; one saved from "Current location" asks for the location again | now |

### B. The state of the system when the rider presses Go

| ID | What happens | Status |
|---|---|---|
| B1 | Live feed fresh, Google key on — the normal case | now |
| B2 | No Google key: OpenStreetMap lookup, straight-line times and lines | now |
| B3 | Google over the daily budget → falls back to straight lines; map key withheld | now |
| B4 | Google errors or times out → fallback | now |
| B5 | Photon / Nominatim down (no key): suggestions or lookup fail | now |
| B6 | Live feed not loaded yet (server just started) → 503 | now |
| B7 | Live feed stale (Citi Bike down); last good snapshot kept, `/api/live` shows age | now |
| B8 | Less than 15 minutes of history (new server, new dock): model inputs flagged | now |
| B9 | Bike model files missing → "a bike now counts as sure" | now |
| B10 | Route rate limit hit (30/min) → 429 | now |
| B11 | Database down (health check fails; planning still works) | now |
| B12 | A dock in the status feed isn't in the station list, or the other way round | now |
| B13 | Straight lines (no key, over budget, Google down): the bike leg says "Route not checked for cobblestone or closures" | now |

### C. The plan the rider gets back

| ID | What happens | Status |
|---|---|---|
| C1 | Normal plan: start dock, end dock, walk/bike/walk, arrival time, route on the map | now |
| C2 | Nearest start dock has no bikes → skipped | now |
| C3 | Start dock not renting (`is_renting=0`) → skipped | now |
| C4 | Start dock's bike % is low and a sure dock is close → the sure one wins | now |
| C5 | Start dock shows its % and a backup dock | now |
| C6 | Every start dock is unlikely → at-risk warning | now |
| C7 | No bikes anywhere near → clear error | now |
| C8 | Nearest end dock is unlikely to have room → avoided | now |
| C9 | Risky end dock kept because its backup is very close | now |
| C10 | Every end dock is unlikely → warning | now |
| C11 | End dock not taking returns → skipped | now |
| C12 | Start and end would be the same dock → ruled out | now |
| C13 | Near-tie (within 0.5 min): higher % wins, then the shorter walk | now |
| C14 | "Just walk" hidden (walking is >2 min slower) | now |
| C15 | "Just walk" shown (within 2 min) | now |
| C16 | "Just walk" suggested (walking is faster) | now |
| C17 | Every % shown is a whole number from 0 to 100, to the nearest 5, never a word | now |
| C18 | Trip longer than Citi Bike's included ride time (45 min members / 30 min day pass) | now |
| C19 | Only e-bikes, or only classic bikes, at the start dock | PRD (e-bike) |
| C20 | % pins on the map | PRD |
| C21 | Avoid cobblestone on: the fastest route crosses cobbles, a clean alternative is used | now |
| C22 | Pick-up or drop-off dock on a cobbled street: allowed, with "Walk your bike the first/last 40 m" | now |
| C23 | No cobblestone-free route even with a via-point: the least-bad one, with a red note | now |
| C24 | Safer roads: the protected-lane / fewer-crash route is picked, with one line saying why | now |
| C25 | Safer roads: the safer route is over the 8 min / 40% limit, so the fastest is used, with a note | now |
| C26 | A block closed for construction on the ride day is never routed through, in either mode | now |
| C27 | Avoid cobblestone off, Fastest: the same route as before route options | now |
| C28 | Bad route_options in a request → 400 | now |
| C29 | The suggested drop-off is not the nearest dock: a "Why this dock?" line gives the trade in minutes and % | now |
| C30 | Docks around a dock lost 5+ free docks (drop-off) or bikes (pick-up) in 15 min: "Filling fast nearby" note | now |
| C31 | Broken equipment at a dock: "N docks out of service here" at the drop-off; at the pick-up only when broken bikes outnumber working ones | now |
| C32 | The plan says how the drop-off % held up on days the model never saw, in one line under the odds | now |

### D. Choices on the plan, before leaving

| ID | What happens | Status |
|---|---|---|
| D1 | Pick a different drop-off dock (route loads, total time updates) | now |
| D2 | Pick that dock again (no second request — cached) | now |
| D3 | Pick the dock that's already chosen (nothing happens) | now |
| D4 | Tap a second dock while the first is still loading | now |
| D5 | Loading a picked dock's route fails → error, plan unchanged | now |
| D6 | Switch to "Just walk", then back to the bike plan | now |
| D7 | Loading the walking route fails | now |
| D8 | "Open in Google Maps" link points at the right docks | now |
| D9 | Change the addresses and press Go again (old plan replaced) | now |
| D10 | Press Go twice fast | now |
| D11 | Wait 5+ minutes before leaving: plan goes stale | PRD (live refresh) |

### E. Walking to the pick-up dock

| ID | What happens | Status |
|---|---|---|
| E1 | Start navigation: turn-by-turn, distance to next turn, arrival time | now |
| E2 | Simulation speed changed mid-walk | now |
| E3 | Pick-up dock empties while walking | now (re-checked every 30 s on the walk; "No bike" at the dock) |
| E4 | Rider leaves the route / GPS jumps | gap (navigation is simulated today) |
| E5 | Spoken directions, screen off | PRD (hands-free) |

### F. At the pick-up dock

| ID | What happens | Status |
|---|---|---|
| F1 | There's a bike: next leg starts | now |
| F2 | No bike when they get there | now |
| F3 | Dock stopped renting / bikes broken | now |
| F4 | Only an e-bike / only a classic | PRD (e-bike) |
| F5 | "Was there a bike?" check-in (the "Got a bike" / "No bike" taps, saved with the % shown) | now |

### G. Riding

| ID | What happens | Status |
|---|---|---|
| G1 | Dock checked every 15 s; still best → "Keep going" | now |
| G2 | End dock drops under 50% and another dock is faster at all → reroute | now |
| G3 | Another dock saves ≥ 0.5 min → reroute | now |
| G4 | Another dock saves < 0.5 min → no reroute | now |
| G5 | Sure dock kept over a faster, less sure one (no flip-flopping) | now |
| G6 | A faster dock becomes just as sure → reroute | now |
| G7 | End dock stops taking bikes or fills up → reroute | now |
| G8 | Nowhere else to go → warning, keep going | now |
| G9 | Dock check fails (network) → logged, ride continues | now |
| G10 | Two reroutes in one ride | now |
| G11 | A reroute arrives while another check is still in flight | now |
| G12 | Rider was rerouted, then the original dock becomes better again | now |
| G13 | Ride passes the included ride time | now (fee note on the plan; no alert mid-ride, user 2026-12-05) |
| G14 | A mid-ride reroute (or "Dock is full", "No bike", a dock picked by hand) keeps the rider's route options | now |
| G15 | A reroute shows a large card with the new dock and its %, and vibrates where the phone can, until the rider taps "Got it" | now |

### H. At the drop-off dock

| ID | What happens | Status |
|---|---|---|
| H1 | There's room: dock, last walk starts | now |
| H2 | Dock is full → "Dock is full" → sent to a new dock | now |
| H3 | "End ride" button at the dock | now |
| H4 | "Was there room?" check-in (simulated: "End ride" / "Dock is full"; a real GPS ride: Yes / No / Skip at the dock) | now |

### I. Last walk and arriving

| ID | What happens | Status |
|---|---|---|
| I1 | Walk from the dock, "Arrived" banner at the destination | now |
| I2 | Plan a new trip right after arriving | now |

### J. Interruptions (can happen at any step)

| ID | What happens | Status |
|---|---|---|
| J1 | Rider presses End mid-walk or mid-ride | now |
| J2 | New search during navigation (navigation stops cleanly) | now |
| J3 | Page reloaded mid-ride (trip is saved in the browser and resumes) | now |
| J4 | Phone goes offline mid-ride, then back online | gap |
| J5 | Server restarts mid-ride (feed reloading → 503 on reroute) | gap |
| J6 | Live feed goes stale mid-ride | now |
| J7 | Rate limit hit mid-ride | now |
| J8 | App in the background / screen locked | PRD (hands-free) |
| J9 | Rider presses End after a mid-ride reroute (the plan goes back to the trip as planned) | now |

### K. Time and place

| ID | What happens | Status |
|---|---|---|
| K1 | Morning rush (docks downtown fill up) | now |
| K2 | Evening rush (docks downtown empty out) | now |
| K3 | Late night (few riders, few changes) | now |
| K4 | Holidays (model treats Dec 24/25, Dec 31, Jan 1 differently) | now |
| K5 | Budget day rolls over at midnight mid-ride | now |
| K6 | Daylight saving time change | now |
| K7 | A dock is added or removed in the daily station list | now |
| K8 | Dock at the edge of the system (few neighbours, no backup) | now |
| K9 | Dock with capacity 0, or bikes + docks greater than capacity (bad feed data) | now |

---

## Part 2 — Sample rides (starter list)

Each sample ride is one file: the docks, what the live feed says at each minute, where the rider
starts and goes, what they tap, and what the app must show. These 15 cover every "now" item at least
once; we'll grow the list together.

| # | Name | Catalog items | Must be true |
|---|---|---|---|
| R01 | Happy path | A2, B1, C1, C5, E1, F1, G1, H1, I1 | Plan, 3 legs, never rerouted, arrives |
| R02 | No key, no Google | A1, B2, C1 | Straight-line times; plan still works |
| R03 | Empty nearest dock | C2, C3, C5 | Start skips the empty + not-renting docks |
| R04 | Long-shot start | C4, C13 | Sure dock wins the near-tie |
| R05 | No bikes anywhere | C7 | Clear error, no plan |
| R06 | Full downtown at 9 am | K1, C8, C9, C10 | Avoids the full dock; warns when all are risky |
| R07 | Short hop | C15, C16, D6 | Just walk shown, then suggested; toggles |
| R08 | Rider picks the drop-off | D1, D2, D3, D4 | Route and total time update; cached |
| R09 | Dock fills while riding | G2, G7, G10 | Rerouted, twice; arrives at the new dock |
| R10 | Hold steady | G1, G4, G5, C9 | % wobbles but the close backup makes staying best; never moved |
| R11 | Nowhere to go | G8, K8 | Warning, keeps the dock |
| R12 | Bad network | B4, D5, D7, G9 | Errors shown; ride never crashes |
| R13 | Server just started | B6, B8, J5 | 503 then works once the feed loads |
| R14 | Rate limits | A18, B10, J7 | 429 handled; suggestions still work |
| R15 | Quit and restart | J1, J2, D9, I2 | Navigation stops cleanly; new plan works |
| R16 | 0% dock, nowhere else | G8 | Rider is warned (**known issue**: no warning today) |

---

## Part 3 — Roadmap

### Phase 1 — Ride scenario files + backend ride runner — **built 2026-12-05**

Status: 16 rides in `tests/rides/` (how to write one: `tests/rides/README.md`). 14 pass, 2 are known
issues (R08: a rider's own drop-off pick is overridden mid-ride; R16: no warning riding to a 0% dock
with nowhere else). Checked by breaking 8 app rules on purpose; every one made at least one ride fail.
The original plan:

- `tests/rides/*.yaml`: one file per sample ride. A ride lists: the docks, the feed at each minute
  (bikes, open docks, renting/returning), origin, destination, the rider's actions (`plan`,
  `pick_end`, `walk_toggle`, `ride` for N minutes, `end`) and the expected results.
- `tests/test_rides.py`: loads every file and plays it through the real Flask routes with a fake
  clock, the fake feed (the same idea as `make_feed` in `tests/test_live.py`) and
  `StraightLineRouter`. No network, no Google, no cost. One test per ride, so a failure names the ride.
- Rides 1–15 above.
- **Done when:** `pytest tests/test_rides.py` runs all 15 in a few seconds and each one fails if you
  break the rule it covers (we check this by breaking each rule on purpose once).

### Phase 2 — Rules that must hold for every trip ("invariants") — **built 2026-12-05**

Status: `tests/rides/test_rules.py`, with `hypothesis` (6.170.29). It builds thousands of random cities
per run and checks every plan, every mid-ride reroute, every "No bike" reroute, the real model v5 on random
docks, and every route against junk input. Checked by breaking 8 more app rules on purpose; every one made
a rule fail. It found three things:
- **Bug, fixed:** a request body that is valid JSON but not an object (e.g. `1`) crashed 5 routes (500).
  The routes now read the body through `_body()` in `app/main.py` and answer 400.
- **Fixed by the reroute-fixes session:** a dock at 48% SHOWS 50%, but counted as under half, so the
  rider could be moved to a 0% dock with "Your dock dropped to a 50% chance of room". Kept as a test.
- **Not a bug:** expected time can be below the trip time (a full dock can send the rider on to a
  backup nearer the destination), so that rule was dropped.

The original plan:

Instead of one trip, generate thousands of random cities and feeds and check rules that are always
true: every % is 0–100 in steps of 5; start ≠ end dock; a dock that isn't renting is never a start;
expected time ≥ trip time; reroute never picks a slower *and* less sure dock; no crash on any input.
Uses `hypothesis` (well-known pytest add-on; we verify the package before adding it).
**Done when:** these run inside the same `pytest` command.

### Phase 3 — Screen tests (the page in a real browser) — **built 2026-12-05**

Status: 23 Playwright tests in `tests/e2e/specs/` against `tests/e2e/server.py` (the real app and built page
in the ride runner's fake world; two test-only routes set the scenario and move the fake clock). The page's
clock is under test control and the internet is blocked, so the 23 run in ~30 s. They cover the whole ride
on screen, both dock buttons (which must reroute right away), reload mid-ride, the fee note, errors and
double taps. Checked by breaking the page twice (words instead of %, a dead "Dock is full" button): both caught.
The original plan:


The backend tests can't see the screen. Playwright opens the page in a headless browser, types the
addresses, taps docks, starts navigation at high speed and checks what's on screen: the %, the
Just-walk card, the reroute banner, "Arrived". It replays the same ride files, with the server
started in a test mode that reads the fake feed instead of Citi Bike.
**Done when:** R01, R07, R08, R09, R12 and R15 pass on screen.

### Phase 4 — One command, then a gate before anything ships — **built 2026-12-05**

Status: `scripts/check.sh` (PASS or the failing step; `--fast` skips the browser),
`.github/workflows/check.yml` (every pull request and push to main), `scripts/install-git-hook.sh`
(optional: the fast check before every push). Two things only the repo owner can switch on, in settings:
**GitHub → Settings → Branches → rule for `main` → require the "check" status**, so a red check blocks the
merge; and in **Railway → the service → Settings → "Wait for CI"**, so Railway deploys only after it passes.
The original plan:


- `scripts/check.sh`: runs pytest (rides + invariants + the existing 79 tests), Playwright and the
  production build of the page. Prints PASS or the failing ride.
- GitHub Actions runs `scripts/check.sh` on every pull request. Since merging to main deploys to
  Railway, a red check means don't merge (branch protection can enforce it).
- Optional: a git pre-push hook that runs the fast part (pytest only) on your laptop.
**Done when:** a pull request with a broken ride shows a red X and can't be merged.

### Phase 5 — Live smoke test after each deploy — **built 2026-12-05**

Status: `scripts/smoke.py` (the page and its script, `/api/health`, a fresh feed with 1,000+ docks, one real
Union Square → Bryant Park plan with plain %). `/api/live` now reports the deployed commit
(`RAILWAY_GIT_COMMIT_SHA`), so `.github/workflows/smoke.yml` waits for the new version after a push to main,
then checks it; it also runs every 6 hours (~4 plans a day of Google use). First run on production: PASS.
The original plan:


After Railway deploys, one small check against the real site: `/api/health`, `/api/live` is fresh,
and one real plan between two fixed addresses comes back with sane numbers. One Google call per
deploy, so it barely touches the budget.
**Done when:** a bad deploy is noticed within minutes, not by a rider.

### Phase 6 — Keep growing it — **built 2026-12-05**

Status: `tests/test_coverage.py` fails when an event marked **now** in the catalog has no test (a ride's
`covers`, a screen test's "[ID]", or `tests/coverage.yaml`, whose named tests must exist). 8 more rides
(R19–R26: real model at rush hour, night, Christmas and the DST change; same place; missing dock...) and
`tests/test_edges.py` closed the gaps; 5 events are listed as not testable yet, with reasons. Tools:
`scripts/new_ride.py`, a pull-request checklist and a bug template in `.github/`. Still to do: replay
real recorded days from tandem-data as rides.
The original plan:


- Every bug found → a new sample ride that reproduces it, before the fix.
- Every new feature (the PRDs) → its catalog rows go from **PRD** to **now**, with rides.
- **Gap** rows get "expected to fail" tests so the list of what we don't handle stays visible.
- Later: replay real recorded feed days from tandem-data (a real 8–9 am rush) as rides.

---

## Optional extras — plans only, not built (2026-12-05)

Both are for testing only: they add files under `tests/` and change nothing riders see,
unless you choose otherwise in the decision at the end of Optional 2.

### Optional 1 — Replay real rush hours from tandem-data

**Why care:** every ride we test today runs in a made-up city of 10 docks. Real
Manhattan at 8:45 am is messier: docks empty in minutes, hundreds at once. Replaying
recorded mornings checks the app against what actually happened. It finds trips where
the plan said 90% and the dock really was empty, and where a reroute bounced between docks.

**What we have:** `tandem-data/citibike/station_status/` holds 50 days (2026-10-14 → 12-02).
Each hourly file has about 12 snapshots, one every 5 minutes (the first is the full list, then only the docks that changed).
Times are UTC. Station names and locations are in `citibike/stations/<date>.csv`.

**Steps**
1. `tests/replay/load_day.py`: rebuild the full dock list for every 5-minute step of one day.
   It starts from the first full snapshot and applies the changed rows on top.
   The output is a small cached file per day, so tests don't re-read 1.1 GB.
2. Pick 3 fixed mornings and 1 evening, all weekdays: a normal day, a rainy day and the
   busiest day in the data. Pin them in `tests/replay/days.yaml`, so results don't change.
3. Hook into the World in `tests/rides/ride_runner.py`. A new field `replay: <date> <start time>`
   feeds the real snapshots in place of the scripted feed, so all the existing rider steps and rules still apply.
   The % numbers come from the real model (v5) instead of being fixed.
4. About 30 replay rides: real home/work pairs (Midtown, FiDi, Williamsburg, UWS) at 8:00–9:30.
5. Checks:
   - every rule from Phase 2 holds;
   - no reroute ping-pong (more than 3 switches);
   - the rider is never sent to a dock that the recording shows empty or full at arrival time, when another dock had room. This one is reported, not failed. It shows how often the % was wrong, but a model miss is not a code bug.
6. Run it with `scripts/check.sh --replay`, not on every push. It needs the data folder, which GitHub doesn't have.

**Cost / risks:** about a day of work. The local clone is stale, so it needs a `git pull` from
alexxu2027/tandem-data first. Step 5's "how often % was wrong" overlaps with model evaluation; it gives a number, not pass/fail.

### Optional 2 — A frozen feed (catalog J6)

**Why care:** Citi Bike's feed sometimes stops updating but still answers. Our app then
keeps planning from old numbers and says nothing, except the small "updated Xs ago"
line. This option lets a test freeze the feed and see exactly what a rider gets.

**What the app does today:**
- `/api/live` reports `age_seconds`, and the plan includes `feed_age_seconds`;
- the page shows "updated Xs ago";
- the app has no stale warning, and plans keep their normal % no matter how old the data is.

**Steps**
1. Add `freeze: <minute>` to ride files. From that minute the World keeps returning the
   same snapshot with the same `last_updated`, while the fake clock moves on.
2. Ride R27: freeze at minute 2, ride for 20 minutes. Check that `feed_age_seconds` grows,
   and that the reroute check doesn't crash or flip-flop on old data.
3. Screen test `[J6]` in `edges.spec.js`: after the freeze, the page's "updated … ago" number keeps growing.
4. Move J6 from `not_tested` to `tested_by` in `tests/coverage.yaml`.

**Decision for you (only if you want more than testing):** should the rider be told when the
data is old (for example "Dock data is 12 min old")? If yes, we pick a cutoff (I'd suggest 10 min),
and the test checks the message. That would change what riders see, so it's your call, not part of this plan.

**Cost:** a couple of hours.

## Decisions for you

**1. Ride files: YAML (my pick) vs Python vs recorded real data.**
- YAML — pros: you can read and write a ride without touching code; one ride per file. Cons: needs a
  small loader; less flexible for odd cases.
- Python fixtures — pros: no loader, full flexibility. Cons: harder to read; rides get mixed into code.
- Recorded real days — pros: real behaviour. Cons: hard to know the "right" answer; big files.
  Best as a later add-on (Phase 6), not the base.

**2. Screen tests: Playwright (my pick) vs Cypress vs skip.**
- Playwright — pros: fast, free, runs headless in GitHub Actions, can fake GPS and the clock.
  Cons: a new tool (Node + a browser download in CI).
- Cypress — pros: nice visual runner. Cons: slower, weaker at faking location.
- Skip — pros: nothing new. Cons: the screen (most of what riders see) stays untested.

**3. Where the gate runs: GitHub Actions + local `check.sh` (my pick) vs a pre-push hook only.**
- Actions — pros: can't be skipped, runs for teammates too, blocks the merge that deploys. Cons:
  takes a few minutes per PR.
- Hook only — pros: instant. Cons: easy to skip (`--no-verify`), only on your laptop.
