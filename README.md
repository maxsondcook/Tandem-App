# Tandem — app

A Python/Flask backend and a single HTML/JavaScript page, deployed on Railway with the team's
Railway Postgres. The page shows a 3-row sample from the `stations` table, and asks the rider for
their location and destination dock. Submitting runs model v1 on that dock and answers
**"Pick a new dock"** if it predicts fewer than 3 free docks in 30 minutes, otherwise **"Head there"**.

The app holds only the fitted model and the decision rule. Fitting and evaluation live in
[tandem-model](https://github.com/maxsondcook/tandem-model).

```
app/main.py             Flask routes; serves static/index.html
app/model.py            model v1 prediction + decision rule (applies app/model_v1.json)
app/model_v1.json       fitted coefficients, copied from tandem-model
app/db.py               Postgres access (reads DATABASE_URL)
static/index.html       the page (HTML + inline JS, no build step)
db/schema.sql           schema
scripts/load_sample.py  creates the schema + loads data/citibike_rush_hour_sample.csv if empty
tests/                  pytest tests for the routes and the model (no database needed)
```

## API

| Method | Path | What it does |
|---|---|---|
| GET | `/` | The page |
| GET | `/api/sample` | 3 rows from `stations` |
| GET | `/api/docks` | Every dock, for the destination dropdown |
| POST | `/api/check` | `{lat, lon, station_id}` → predicted docks in 30 min + pick a new dock / head there |
| GET | `/api/health` | Database check (Railway healthcheck) |

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # paste the Postgres *public* URL from Railway → Postgres → Connect
export $(cat .env) && flask --app app.main run --port 8000
```

Open http://localhost:8000.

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
