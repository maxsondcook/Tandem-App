# Tandem — app

A Python/Flask backend and a React page, deployed on Railway
(https://tandem-app-production-ebe9063c.up.railway.app). The rider types where they are and where
they're going; the app plans walk → bike → walk with live Citi Bike data and **model v6** (v5's method plus the 5 nearest docks and e-bikes):

- the **% chance a bike is still at the pick-up dock** when they walk up, with a backup dock
- the **% chance the drop-off dock has room** when they ride up, with the other nearby docks to pick from
- docks chosen by **expected trip time** (the trip, plus the chance of a full or empty dock times the
  detour to the backup)
- **"Just walk"** when walking is within 2 minutes of the bike trip, suggested when it's faster

The app holds only the fitted models. Fitting, evaluation and the weekly retrain live in
[tandem-model](https://github.com/maxsondcook/tandem-model).

```
app.py                  run locally with: python app.py
app/main.py             Flask routes; serves frontend/dist in production
app/model_v5.py         the model code: the trees + the % table, for docks and for bikes (loads v6 by default)
app/model_v6/           v6 docks model files (trees.txt, tables.npz, meta.json, check.json), from tandem-model;
                        app/model_v6_bikes/ for bikes; app/model_v5*/ kept as the rollback (MODEL_VERSION=v5)
app/model_v5_bikes/     bikes model files, same layout
app/db.py               Postgres access (reads DATABASE_URL)
app/live.py             live Citi Bike feed, polled in the background and kept in memory
app/planner.py          picks the start + end dock for a trip; decides when to reroute
app/routing.py          walking/biking times (Google Routes, or straight-line estimates), geocoding + address suggestions
app/route_options.py    avoid cobblestone, Fastest / Safer roads: picks each bike leg from Google's alternatives
app/parking.py          bike parking near a My bike destination (racks, corrals, shelters)
app/roads.py            road data for route options (cobblestone, bike lanes, pavement, closures, crashes, potholes)
app/roads/              the slow-changing road layers, rebuilt by scripts/build_road_data.py
frontend/               React + Vite page (npm run dev). The production build is frontend/dist
db/schema.sql           schema
scripts/load_sample.py  creates the schema + loads data/citibike_rush_hour_sample.csv if empty
tests/                  every test: unit tests, sample rides, random-trip rules, screen tests (tests/README.md)
```

## Data

Two kinds of data: the **recorded history** the model was trained on, and the **live feed** the
app plans trips with.

### Recorded history (for training)

[tandem-data](https://github.com/alexxu2027/tandem-data) has a snapshot of every station every
5 minutes since 2026-10-14, written by a GitHub Actions job. `db/schema.sql` + `scripts/load_sample.py`
load a rush-hour sample of it into Postgres (`/api/sample`, `/api/docks`). tandem-model trains on
the full history and rebuilds the model files every Wednesday; it opens a pull request here with them.

### Live feed (for planning and rerouting)

Citi Bike publishes two [GBFS](https://gbfs.citibikenyc.com/gbfs/2.3/gbfs.json) feeds the app reads directly:

| Feed | What it has | How often we fetch it |
|---|---|---|
| `station_information.json` | name, location, capacity of ~2,500 docks | once a day |
| `station_status.json` | bikes, e-bikes, open docks, renting/returning | every 10 seconds |

How `app/live.py` keeps it current without using much memory or bandwidth:

- **One background thread** polls `station_status` every 10 s (`POLL_SECONDS`). Citi Bike updates the
  file about once a minute (its `ttl` is 60 s), so most polls see no change.
- **Conditional requests.** Each poll sends the last `ETag`. If nothing changed, Citi Bike answers
  `304 Not Modified` with no body, so we only download the ~1 MB file when it actually changed.
- **Overwrite, don't append.** Each new snapshot replaces the old one in a single swap, so memory stays
  flat (a few hundred KB) no matter how long the server runs, and readers never see half an update.
- **A short rolling history:** one (open docks, bikes) reading per station per minute, for the last 20
  minutes. That's what the model needs (its 5- and 15-minute trends). Older readings are dropped.
- **Failures keep the last good snapshot.** `/api/live` shows how old the data is and the last error.

The live feed is not written to Postgres. The GitHub Actions collector already keeps the history.

### Picking docks

`app/planner.py` scores the whole trip, not just the closest dock:

    walk (start -> start dock) + bike (start dock -> end dock) + walk (end dock -> destination)

1. Take the 5 docks nearest the start that are renting and have a bike, and the 3 nearest the
   destination that accept returns (straight-line distance, free).
2. Rate every pair with free straight-line times and keep the best 2 starts; get their walking and
   biking times from Google Routes (`computeRouteMatrix`), or estimates when no Google key is set.
3. The model (v6) gives each start dock's % chance of a bike **when the rider walks up** and each end dock's %
   chance of room **when they ride up** (trees + a table of the trees' real past errors).
4. Each dock's expected time = time to it + (1 − its %) × the detour to the best backup dock.
   Pick the pair with the lowest expected start + end time. A pair can't start and end at the same dock.
   Options within 0.5 minutes of the best count as tied: then the higher % wins, then the shorter walk.
5. One more walking time, origin → destination: if it's within 2 minutes of the bike plan's expected
   time the page shows **Just walk**, and suggests it when it's faster.

**Route options.** Under the address boxes, like "Avoid tolls" in Apple Maps: **Avoid cobblestone** (on by
default) and **Fastest / Safer roads** (Fastest by default), saved on the device and sent with every route
request as `route_options`. Each bike leg is picked from Google's alternatives by `app/route_options.py`,
measured against road data in `app/roads.py`: cobbled streets (OpenStreetMap), bike lanes and poor pavement
(NYC DOT), kept in `app/roads/` and rebuilt with `python scripts/build_road_data.py`; and construction
closures, cyclist crashes and 311 potholes, fetched daily from NYC Open Data (`ROAD_DATA=0` turns that off).
Closed blocks are avoided in both modes; docks on cobbled streets stay usable ("Walk your bike the last 40 m").
Details: [docs/prd-route-options.md](docs/prd-route-options.md).

**My bike.** A "Ride: Citi Bike | My bike" switch on the "Where to?" screen (saved on the device). My bike
plans one bike leg door to door through `POST /api/own-bike` (`own_bike_route` in `app/planner.py`): the same
route options, road notes, weather, plan ahead, spoken directions, simulated ride, saved trips and Share my
ETA, with no docks, odds or dock buttons. It never reads the Citi Bike feed, so it works while the feed is
down, and costs about 1 to 3 Google calls a trip (a Citi Bike plan is ~11). Off the route mid-ride, the page
asks the same endpoint for a new route from where the rider is. **Bike parking:** the ride ends at the nearest public
bike rack, corral or covered shelter within 400 m of the destination (NYC DOT data in `app/roads/parking.json`,
built by `python scripts/build_road_data.py parking`; `app/parking.py`), then a short walk. The plan offers the
3 nearest spots to pick from (`park_id`); with none nearby the ride goes to the door and the plan says so. The friend's Share my ETA line leaves out
the first 150 m, so it never shows the rider's door.

**Rerouting.** While riding, the app sends its position to `/api/reroute` (every 15 s on the test
page). The rider keeps the dock they are riding to unless it closes, fills or stops reporting; its % drops
under 50% and another dock is faster on average **and** shows a higher %; or another dock is at least
0.5 minutes faster and shows at least the same %.

**Very low docks (under 25%).** If every dock near the destination is under 25%, the plan also returns
`sure_end_dock`: the nearest dock at 50% or more (of the 10 nearest, at most a 15-minute walk), shown as a
choice. Mid-ride, if the rider's dock is under 25% and nothing nearby is faster and surer, the rider is
moved to that dock by itself (they can't tap the phone on a bike); only when there is no such dock does
the check return a `warning` with the %. After "Dock is full", if every dock nearby is under 50%, the
rider is sent to that kind of dock too instead of another likely-full one.

**During a ride.** What the rider sees after tapping Start:

- **Walking to the pick-up dock.** Every 30 s the app checks the dock's % again. If another dock is
  surer and not slower, the walk is redrawn to it.
- **At the pick-up dock.** Two buttons: "Got a bike" and "No bike". "No bike" makes a new plan from
  where the rider stands and never sends them back to that dock this ride.
- **At the drop-off dock.** "End ride" and "Dock is full". "Dock is full" sends them to another dock at
  once, never back to one they reported.
- **Overtime fee.** If the bike leg is longer than Citi Bike's included time (30 min for a single ride or
  day pass, 45 for members), the plan shows the extra minutes and what they cost.
- **Page reload.** The ride is saved in the browser and carries on after a reload, with the address
  boxes filled in again.

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/` | The page |
| GET | `/api/sample` | 3 rows from `stations` |
| GET | `/api/docks` | Every dock, for the destination dropdown |
| GET | `/api/health` | Database check (Railway healthcheck) |
| GET | `/api/live` | How fresh the live data is; whether Google Maps is on |
| GET | `/api/live/docks` | Every dock in the live feed (destination picker) |
| GET | `/api/live/nearby?lat=&lon=&k=` | Closest docks with live bikes / open docks |
| POST | `/api/geocode` | `{address}` → `{lat, lon, label}` |
| POST | `/api/plan` | `origin` / `destination` as `{address}` or `{lat, lon}` → start dock, end dock, route lines |
| POST | `/api/reroute` | `{position, station_id, destination, exclude?, dock_full?}` → keep going, or a new end dock. `dock_full`: the rider tapped "Dock is full". `exclude`: docks reported this ride, never offered again |
| POST | `/api/reroute-start` | `{position, station_id, destination, exclude?}` → the rider tapped "No bike": a new plan from where they stand (new pick-up dock, walk to it, best drop-off). With `walking: true` it is the check every 30 s on the walk to the dock: `{reroute: false, chance_bike}` or the same new plan |
| POST | `/api/end-route` | `{start, station_id, destination}` → bike + walk legs to a drop-off dock the rider picked |
| POST | `/api/walk-route` | `{origin, destination}` → the "just walk" leg |
| POST | `/api/share` | Share my ETA: the route, docks and arrival time → `{id, key, path}`. The link is `/s/<id>`; only the rider's page has the key |
| POST | `/api/share/<id>/position` | `{key, lat, lon, …}` → moves the rider's dot and updates the arrival time |
| POST | `/api/share/<id>/end` | `{key}` → the rider tapped Stop; the link ends now |
| GET | `/api/share/<id>` | What a friend's page shows (no key, no start address). 404 once the link has ended |
| GET | `/s/<id>` | A friend's page for a shared ride |

Shared rides live in memory only and end when the rider arrives (+30 min), stops, goes quiet for 20 min, or after
3 hours (docs/prd-share-eta.md).

`/api/plan`, `/api/reroute`, `/api/reroute-start` and `/api/end-route` also take
`route_options: {avoid_cobblestone: true|false, prefer: "fastest"|"safer"}` (missing = the defaults; anything
else is a 400). Their bike legs carry `checked` and `road_notes` (docs/prd-route-options.md).

`/api/geocode`, `/api/plan`, `/api/reroute`, `/api/reroute-start`, `/api/end-route` and `/api/walk-route` are limited to 30 requests per minute per client
(`RATE_LIMIT_PER_MIN`) because they can call paid Google APIs.

## Run locally

Two terminals.

```bash
# terminal 1 — backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # paste the Postgres *public* URL from Railway → Postgres → Connect
set -a; source .env; set +a; python3 -m app.main
```

```bash
# terminal 2 — page
cd frontend && npm install && npm run dev
```

**Mac setup notes.**

- Use **Python 3.12**, the same as `.python-version` and the Docker image. If `python3` on your Mac is a different version (for example Anaconda's 3.13), create the environment with that version instead: `conda create -y --prefix .venv python=3.12 pip`. The activate path is `.venv/bin/activate`, with a slash.
- LightGBM, which runs the model, needs the OpenMP library `libomp`, and pip doesn't install it. Without it, plans fail with `Library not loaded: @rpath/libomp.dylib`. Install it once:
  - conda env: `conda install -y -p .venv llvm-openmp`
  - venv: `brew install libomp`
- `python3 -m app.main` runs in debug mode and restarts on every `.py` save. If a restart hits an import error (for example a new package isn't installed yet), the server stops and stays down, and the page says "Live Citi Bike data unavailable". Read the traceback in that terminal, install what's missing, and start it again. Don't rebuild `.venv` for that.

Open the Vite address (http://localhost:5173). Vite sends `/api` to the Flask app on port 8000.
Under **Where to?**, type a starting address (or press *Use my location*)
and a destination; you get an arrival time, walk / bike / walk directions and the route on a map.
Riders never see coordinates. This works without the database or a Google key: without a key,
addresses are looked up with OpenStreetMap (Nominatim, 1 request/second), times are straight-line
estimates and the route is drawn as straight lines.

**Address suggestions.** After 3 letters, both address boxes show up to 5 matching places in NYC,
each with its street, borough/city and ZIP (`GET /api/suggest?q=`), so "75 3rd" can be told apart
from "75 East 3rd St" or Brooklyn's "75 South 3rd St". Picking one sends its exact location to
`/api/plan`, so the server doesn't guess. Suggestions come from Google Places Autocomplete with a
key, otherwise from [Photon](https://photon.komoot.io) (free OpenStreetMap search made for type-ahead;
Nominatim's policy forbids autocomplete). Typing has its own rate limit (`SUGGEST_RATE_LIMIT_PER_MIN`,
default 90) so it doesn't use up the 30 route requests a minute.

**Google Maps (optional).** With a key, addresses, travel times and street-following route lines all
come from Google. In Google Cloud, turn on the **Routes API**, **Geocoding API** and **Places API (New)**, create
an API key restricted to those three APIs, and add `GOOGLE_MAPS_API_KEY=...` to `.env`. Keep the key on
the server; never put it in the page.

**Daily Google spending cap.** `app/budget.py` counts every Google call. Each API gets a daily
allowance of its share of Google's free monthly usage plus its share of `GOOGLE_DAILY_BUDGET_USD`
(default `0.50`). Past that, the app switches to the free fallbacks (straight-line times,
OpenStreetMap lookup and map) until midnight Pacific, so Google can't bill more than about
$0.50 a day. `/api/live` shows today's usage. The count is kept in memory and resets on restart,
so also keep a budget alert on in Google Cloud.

`LIVE_FEED=0` turns off the background poller.

## Tests

One command checks everything before a change reaches riders. It prints PASS, or the step that failed:

```bash
scripts/check.sh          # backend tests, sample rides, random-trip rules, page build, screen tests (~40 s)
scripts/check.sh --fast   # everything except the browser (~10 s)
```

First time only:

```bash
.venv/bin/pip install -r tests/requirements.txt
npm --prefix tests/e2e ci && npx --prefix tests/e2e playwright install chromium
```

GitHub runs `scripts/check.sh` on every pull request (`.github/workflows/check.yml`) and checks the live
site after every deploy and every 6 hours (`scripts/smoke.py`, `.github/workflows/smoke.yml`).
What each kind of test is for, and how to add one: [tests/README.md](tests/README.md).

## Deploy on Railway

1. Push to the team GitHub repo.
2. In the Railway project that has the Postgres service: **+ New → GitHub Repo** → pick the repo.
3. On the new service → **Variables** → add `DATABASE_URL` = `${{Postgres.DATABASE_URL}}`.
4. **Settings → Networking → Generate Domain**. That URL is the submission link.
5. `railway.json` sets the start command and the `/api/health` healthcheck. On start it runs
   `scripts/load_sample.py`, which creates the tables and loads the sample only if the database is empty.

If `stations` is empty in Railway, load the sample once from your laptop:

```bash
DATABASE_URL='<public Postgres URL>' python scripts/load_sample.py
```

It leaves an already-populated database alone; `--reset` drops and reloads everything.
