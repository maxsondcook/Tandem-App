# Tandem — app

A Python/Flask backend and a React page, deployed on Railway with the team's
Railway Postgres. The page shows a 3-row sample from the `stations` table, and asks the rider for
their location and destination dock. Submitting runs model v1 on that dock and answers
**"Pick a new dock"** if it predicts fewer than 3 free docks in 30 minutes, otherwise **"Head there"**.

The app holds only the fitted model and the decision rule. Fitting and evaluation live in
[tandem-model](https://github.com/maxsondcook/tandem-model).

```
app.py                  run locally with: python app.py
app/main.py             Flask routes; serves frontend/dist in production
app/model.py            model v1 prediction + decision rule (applies app/model_v1.json)
app/model_v1.json       fitted coefficients, copied from tandem-model
app/db.py               Postgres access (reads DATABASE_URL)
app/live.py             live Citi Bike feed, polled in the background and kept in memory
app/planner.py          picks the start + end dock for a trip; decides when to reroute
app/routing.py          walking/biking times (Google Routes, or straight-line estimates), geocoding + address suggestions
frontend/               React + Vite page (npm run dev). The production build is frontend/dist
db/schema.sql           schema
scripts/load_sample.py  creates the schema + loads data/citibike_rush_hour_sample.csv if empty
tests/                  pytest tests for the routes and the model (no database needed)
```

## Data

Two kinds of data: the **recorded history** the model was trained on, and the **live feed** the
app plans trips with.

### Recorded history (for training)

[tandem-data](https://github.com/alexxu2027/tandem-data) has a snapshot of every station every
5 minutes since 2026-10-14, written by a GitHub Actions job. `db/schema.sql` + `scripts/load_sample.py`
load a rush-hour sample of it into Postgres for `/api/check`.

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
- **A short rolling history:** one open-docks reading per station per minute, for the last 20 minutes.
  That's all model v1 needs (its "change over the last 15 minutes" input). Older readings are dropped.
- **Failures keep the last good snapshot.** `/api/live` shows how old the data is and the last error.

The live feed is not written to Postgres. The GitHub Actions collector already keeps the history.

### Picking docks

`app/planner.py` scores the whole trip, not just the closest dock:

    walk (start -> start dock) + bike (start dock -> end dock) + walk (end dock -> destination)

1. Take the 5 docks nearest the start that have a bike, and the 5 nearest the destination that
   accept returns and have an open dock (straight-line distance, free).
2. Get walking and biking times for those pairs from Google Routes (`computeRouteMatrix`), or
   estimate them from distance when no Google key is set.
3. Predict each end dock's open docks **at the rider's arrival time** with model v1, using the live
   docks now and the change over the last 15 minutes. Docks predicted under 3 are only used when nothing
   else is available. Nearly-full end docks and start docks with one bike left get a small time penalty.
4. Pick the pair with the lowest total.

**Rerouting.** While riding, the app sends its position to `/api/reroute` (every 15 s on the test
page). The rider is moved to a new dock only when the current one is at risk (full, not accepting
returns, or predicted under 3 open docks on arrival), so the suggestion doesn't flip between two
similar docks.

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/` | The page |
| GET | `/api/sample` | 3 rows from `stations` |
| GET | `/api/docks` | Every dock, for the destination dropdown |
| POST | `/api/check` | `{lat, lon, station_id}` → predicted docks in 30 min + pick a new dock / head there |
| GET | `/api/health` | Database check (Railway healthcheck) |
| GET | `/api/live` | How fresh the live data is; whether Google Maps is on |
| GET | `/api/live/docks` | Every dock in the live feed (destination picker) |
| GET | `/api/live/nearby?lat=&lon=&k=` | Closest docks with live bikes / open docks |
| POST | `/api/geocode` | `{address}` → `{lat, lon, label}` |
| POST | `/api/plan` | `origin` / `destination` as `{address}` or `{lat, lon}` → start dock, end dock, route lines |
| POST | `/api/reroute` | `{position, station_id, destination}` → keep going, or a new end dock |

`/api/geocode`, `/api/plan` and `/api/reroute` are limited to 30 requests per minute per client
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

```bash
pip install pytest && python -m pytest
```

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
