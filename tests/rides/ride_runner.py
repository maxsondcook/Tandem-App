"""Plays a ride file (tests/rides/rides/*.yaml) through the real Flask routes and checks it.

Nothing leaves the laptop: the Citi Bike feed is a fake one the ride file scripts minute by minute, the
model's % comes from the ride file (or the real model v5 with `model: v5`), times are straight-line
estimates, and addresses come from the city file. The clock is fake too, so a 20-minute ride takes
a fraction of a second.

See tests/rides/README.md for the ride file format.
"""

from __future__ import annotations

import math
import os
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

os.environ["LIVE_FEED"] = "0"                          # never poll the real Citi Bike feed in a ride
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the repo root, for `app`

from app import budget, main, model_v5, planner
from app.live import LiveFeed, Station
from app.routing import meters_between

HERE = Path(__file__).resolve().parent
RIDES = HERE / "rides"
CITIES = HERE / "cities"
NEW_YORK = ZoneInfo("America/New_York")
DEFAULT_START = "2026-12-08 08:30"     # a Tuesday morning
CHECK_EVERY_MIN = 0.25                 # the page checks the drop-off dock every 15 s while riding
WORDS = ("likely", "unlikely", "risky", "sure", "maybe", "good", "bad")   # never shown (Percent, not words)


class RideFailed(AssertionError):
    pass


def ride_files() -> list[Path]:
    return sorted(RIDES.glob("*.yaml"))


def load(path: Path) -> dict:
    spec = yaml.safe_load(path.read_text())
    city = yaml.safe_load((CITIES / f"{spec.get('city', 'grid')}.yaml").read_text())
    spec["_city"] = city
    spec["_file"] = path.name
    return spec


# ---- the fake world ------------------------------------------------------------------

@dataclass
class World:
    """The fake feed and clock. `t` is minutes since the ride started."""
    spec: dict
    t: float = 0.0
    loaded: bool = True
    status: dict = field(default_factory=dict)      # dock -> dict(bikes, docks, renting, returning)
    gone: set = field(default_factory=set)           # docks that stopped reporting
    chances: dict = field(default_factory=dict)      # dock -> room % (drop-off)
    bike_chances: dict = field(default_factory=dict)  # dock -> bike % (pick-up)
    applied: set = field(default_factory=set)

    def __post_init__(self):
        city = self.spec["_city"]
        self.t0 = datetime.strptime(str(self.spec.get("start_time", DEFAULT_START)),
                                    "%Y-%m-%d %H:%M").replace(tzinfo=NEW_YORK).timestamp()
        self.stations = {sid: Station(sid, d["name"], d["at"][0], d["at"][1], d["capacity"])
                         for sid, d in city["docks"].items()}
        for sid, d in city["docks"].items():
            self._set(sid, d["start"])
        self.feed = LiveFeed()
        self.feed.stations = dict(self.stations)
        self.catch_up()

    @property
    def now(self) -> float:
        return self.t0 + self.t * 60

    def _set(self, sid: str, value) -> None:
        if value == "gone":
            self.gone.add(sid)
            return
        self.gone.discard(sid)
        old = self.status.get(sid, {"bikes": 0, "docks": 0, "renting": True, "returning": True})
        if isinstance(value, list):
            value = {"bikes": value[0], "docks": value[1]}
        self.status[sid] = {**old, **value}

    def catch_up(self) -> None:
        """Apply every feed / % change due by now, then hand the feed a fresh snapshot."""
        for kind, store in (("feed", None), ("chances", self.chances), ("bike_chances", self.bike_chances)):
            for minute, changes in sorted((self.spec.get(kind) or {}).items(), key=lambda kv: float(kv[0])):
                key = (kind, minute)
                if float(minute) > self.t + 1e-9 or key in self.applied:
                    continue
                self.applied.add(key)
                for sid, value in (changes or {}).items():
                    if kind != "feed":
                        store[sid] = value
                    elif sid == "loaded":
                        if value and not self.loaded:          # the server (re)started: no history yet
                            self.feed = LiveFeed()
                            self.feed.stations = dict(self.stations)
                            main.feed = self.feed
                        self.loaded = bool(value)
                    else:
                        self._set(sid, value)
        if self.loaded:
            self.feed.apply_status(self.payload(), self.now)
        else:
            self.feed.status = {}

    def payload(self) -> dict:
        return {"last_updated": self.now, "data": {"stations": [
            {"station_id": sid, "num_bikes_available": s["bikes"], "num_ebikes_available": 0,
             "num_docks_available": s["docks"], "is_installed": 1, "is_renting": int(s["renting"]),
             "is_returning": int(s["returning"]), "last_reported": self.now,
             "num_docks_disabled": s.get("docks_disabled", 0), "num_bikes_disabled": s.get("bikes_disabled", 0)}
            for sid, s in self.status.items() if sid not in self.gone]}}

    def advance(self, minutes: float) -> None:
        end = self.t + minutes
        while self.t < end - 1e-9:
            self.t = min(end, self.t + CHECK_EVERY_MIN)
            self.catch_up()

    # the model's % for a ride file without `model: v5`
    def chance_fn(self, which: str):
        def fn(feed, stations, minutes, now):
            pct = self.chances if which == "docks" else self.bike_chances
            return [model_v5.Estimate(pct.get(s.station_id, 100) / 100, 5.0, 3.0, 8.0) for s in stations]
        return fn


# ---- the rider ---------------------------------------------------------------------

class Rider:
    def __init__(self, spec: dict, monkeypatch):
        self.spec, self.name = spec, f"{spec['_file']} ({spec.get('name', '')})"
        self.world = World(spec)
        self.places = spec["_city"]["places"]
        self.client = main.app.test_client()
        self.plan = None          # the last good plan
        self.end = None           # the drop-off dock the rider is heading to
        self.legs = None          # [walk, bike, walk] minutes
        self.pos = None
        self._patch(monkeypatch)

    def _patch(self, mp) -> None:
        w, spec = self.world, self.spec
        mp.setattr(main, "feed", w.feed)
        main._hits.clear()
        mp.setattr(main, "RATE_LIMIT", spec.get("rate_limit", 100_000))
        mp.setattr(main, "SUGGEST_RATE_LIMIT", spec.get("suggest_rate_limit", 100_000))
        real = spec.get("model") == "v5"

        both = {} if real else {"chance_fn": w.chance_fn("docks"), "bike_fn": w.chance_fn("bikes")}

        def plan_trip(feed, router, o, d, **options):        # options: whatever the route passes
            return planner.plan_trip(feed, router, o, d, now=w.now, **options, **both)

        def check_reroute(feed, router, pos, sid, dest, **options):
            kw = {} if real else {"chance_fn": w.chance_fn("docks")}
            return planner.check_reroute(feed, router, pos, sid, dest, now=w.now, **options, **kw)

        def pickup(fn):                                       # "No bike" and the walking re-check
            def call(feed, router, pos, sid, dest, exclude=frozenset(), **options):
                return fn(feed, router, pos, sid, dest, exclude, now=w.now, **options, **both)
            return call

        mp.setattr(main, "plan_trip", plan_trip)
        mp.setattr(main, "check_reroute", check_reroute)
        mp.setattr(main, "reroute_start", pickup(planner.reroute_start))
        mp.setattr(main, "recheck_start", pickup(planner.recheck_start))

        def geocode(address, key=None):
            p = self.places.get(address.strip().lower())
            return None if p is None else {"lat": p["at"][0], "lon": p["at"][1], "label": p["label"]}

        def suggest(text, key=None, session=None):
            q = text.strip().lower()
            return [{"label": p["label"], "lat": p["at"][0], "lon": p["at"][1]}
                    for name, p in self.places.items() if q in name or q in p["label"].lower()][:5]

        mp.setattr(main, "geocode", geocode)
        mp.setattr(main, "suggest", suggest)

        google = spec.get("google", "off")
        if google == "off":
            mp.delenv("GOOGLE_MAPS_API_KEY", raising=False)
            return
        mp.setenv("GOOGLE_MAPS_API_KEY", "test-key")
        budget.reset()

        def no_google(*a, **k):
            if google == "over_budget":
                raise RideFailed("Google was called while over the daily budget")
            raise OSError("Google is down (ride test)")
        mp.setattr(urllib.request, "urlopen", no_google)
        if google == "over_budget":
            mp.setattr(budget, "spend", lambda sku, units=1: False)

    # -- helpers

    def fail(self, step: int, action: str, msg: str):
        raise RideFailed(f"{self.name}, step {step} ({action}) at minute {self.world.t:g}: {msg}")

    def where(self, value):
        """A place name, a dock id, 'here', or [lat, lon] -> request body."""
        if value == "here":
            return {"lat": self.pos[0], "lon": self.pos[1]}
        if isinstance(value, list):
            return {"lat": value[0], "lon": value[1]}
        if isinstance(value, dict):          # {address: "..."}: typed, not picked
            return value
        if value in self.world.stations:
            s = self.world.stations[value]
            return {"lat": s.lat, "lon": s.lon, "label": s.name}
        p = self.places[value]
        return {"lat": p["at"][0], "lon": p["at"][1], "label": p["label"]}

    # -- actions; each returns a dict of facts the step's `expect` can check

    def do_plan(self, arg) -> dict:
        body = {"origin": self.where(arg["from"]), "destination": self.where(arg["to"])}
        res = self.client.post("/api/plan", json=body)
        data = res.get_json() or {}
        facts = {"status": res.status_code, "error": data.get("error", "")}
        if res.status_code != 200:
            return facts
        self.plan, self.end = data, data["end_dock"]
        self.dest = (data["destination"]["lat"], data["destination"]["lon"])
        self.legs = [leg["minutes"] for leg in data["route"]]
        self.pos = (data["origin"]["lat"], data["origin"]["lon"])
        self.bike_from = (data["start_dock"]["lat"], data["start_dock"]["lon"])
        jw = data["just_walk"]
        facts.update(
            start_dock=data["start_dock"]["station_id"], end_dock=data["end_dock"]["station_id"],
            start_backup=(data["start_dock"]["backup"] or {}).get("station_id"),
            end_backup=(data["end_dock"]["backup"] or {}).get("station_id"),
            other_end_docks=[d["station_id"] for d in data["other_end_docks"]],
            sure_end_dock=(data.get("sure_end_dock") or {}).get("station_id"),
            chance_bike=data["start_dock"].get("chance_bike"), chance_open=data["end_dock"]["chance_open"],
            start_at_risk=data["start_at_risk"], at_risk=data["at_risk"], router=data["router"],
            just_walk="hidden" if jw is None else ("suggested" if jw["suggested"] else "shown"),
            total_minutes=data["total_minutes"], expected_minutes=data["expected_minutes"])
        self.check_plan(data)
        return facts

    def do_wait(self, minutes) -> dict:
        self.world.advance(float(minutes))
        return {}

    def do_pick_end(self, sid) -> dict:
        body = {"start": {"lat": self.bike_from[0], "lon": self.bike_from[1]}, "station_id": sid,
                "destination": {"lat": self.dest[0], "lon": self.dest[1]}}
        res = self.client.post("/api/end-route", json=body)
        data = res.get_json() or {}
        facts = {"status": res.status_code, "error": data.get("error", "")}
        if res.status_code == 200:
            choices = [self.plan["end_dock"], *self.plan["other_end_docks"],
                       *([self.plan["sure_end_dock"]] if self.plan.get("sure_end_dock") else [])]
            self.end = next((d for d in choices if d["station_id"] == sid), {"station_id": sid})
            self.legs = [self.legs[0], *(leg["minutes"] for leg in data["route"])]
            facts.update(end_dock=sid, legs=[leg["mode"] for leg in data["route"]])
        return facts

    def do_just_walk(self, _) -> dict:
        res = self.client.post("/api/walk-route", json={"origin": self.where("here"),
                                                        "destination": {"lat": self.dest[0], "lon": self.dest[1]}})
        data = res.get_json() or {}
        route = data.get("route") or [{}]
        return {"status": res.status_code, "legs": [leg.get("mode") for leg in route],
                "minutes": route[0].get("minutes")}

    def do_walk_to_bike(self, _) -> dict:
        self.world.advance(self.legs[0])
        sid = self.plan["start_dock"]["station_id"]
        st = self.world.status.get(sid, {})
        self.pos = self.bike_from
        ok = sid not in self.world.gone and st.get("renting") and st.get("bikes", 0) > 0
        return {"bike_at_pickup": bool(ok)}

    def do_ride(self, arg) -> dict:
        """Ride toward the drop-off dock, asking /api/reroute every 15 s like the page does.
        {take_offer: true}: the rider taps the first surer dock the check offers (it then counts as a reroute)."""
        limit = (arg or {}).get("minutes", math.inf) if isinstance(arg, dict) else math.inf
        take_offer = isinstance(arg, dict) and arg.get("take_offer") is True
        reroutes, reasons, warnings, offers, failures, ridden = [], [], [], [], 0, 0.0
        leg_from, leg_minutes, leg_done = self.pos, self.legs[1], 0.0
        while leg_done < leg_minutes - 1e-9 and ridden < limit - 1e-9:
            step = min(CHECK_EVERY_MIN, leg_minutes - leg_done, limit - ridden)
            self.world.advance(step)
            leg_done += step
            ridden += step
            dock = (self.end["lat"], self.end["lon"])
            f = leg_done / leg_minutes
            self.pos = (leg_from[0] + (dock[0] - leg_from[0]) * f, leg_from[1] + (dock[1] - leg_from[1]) * f)
            if leg_done >= leg_minutes - 1e-9:
                break
            res = self.client.post("/api/reroute", json={
                "position": {"lat": self.pos[0], "lon": self.pos[1]}, "station_id": self.end["station_id"],
                "destination": {"lat": self.dest[0], "lon": self.dest[1]}})
            if res.status_code != 200:
                failures += 1                       # the page logs it and keeps riding
                continue
            r = res.get_json()
            if r.get("warning") and r["warning"] not in warnings:
                warnings.append(r["warning"])
            if r.get("offer"):
                self.check_reroute(r["offer"])
                if r["offer"]["new_end_dock"]["station_id"] not in offers:
                    offers.append(r["offer"]["new_end_dock"]["station_id"])
                if take_offer:
                    r = {"reroute": True, **r["offer"]}
            if r["reroute"]:
                self.check_reroute(r)
                self.end = r["new_end_dock"]
                reroutes.append(self.end["station_id"])
                reasons.append(r["reason"])
                self.legs = [self.legs[0], r["route"][0]["minutes"], r["route"][1]["minutes"]]
                leg_from, leg_minutes, leg_done = self.pos, max(r["route"][0]["minutes"], 0.01), 0.0
        arrived = leg_done >= leg_minutes - 1e-9
        facts = {"reroutes": reroutes, "reasons": reasons, "warnings": warnings, "offers": offers,
                 "check_failures": failures,
                 "arrived_at": self.end["station_id"] if arrived else None}
        if arrived:
            sid = self.end["station_id"]
            st = self.world.status.get(sid, {})
            facts["room_at_dropoff"] = bool(sid not in self.world.gone and st.get("returning")
                                            and st.get("docks", 0) > 0)
        return facts

    def do_walk_to_destination(self, _) -> dict:
        self.world.advance(self.legs[2])
        self.pos = self.dest
        return {"arrived": True, "minute": round(self.world.t, 1)}

    def do_suggest(self, text) -> dict:
        res = self.client.get("/api/suggest", query_string={"q": text})
        data = res.get_json()
        return {"status": res.status_code, "count": len(data) if isinstance(data, list) else 0}

    def do_live(self, _) -> dict:
        data = self.client.get("/api/live").get_json()
        return {"with_status": data["with_status"], "google_maps": data["google_maps"]}

    # -- rules every plan / reroute must follow, whatever the ride

    def check_plan(self, p: dict) -> None:
        problems = []
        if [leg["mode"] for leg in p["route"]] != ["WALK", "BICYCLE", "WALK"]:
            problems.append("route is not walk, bike, walk")
        if any(leg["minutes"] < 0 for leg in p["route"]):
            problems.append("a leg has negative minutes")
        s, e = p["start_dock"], p["end_dock"]
        if s["station_id"] == e["station_id"]:
            problems.append("starts and ends at the same dock")
        st = self.world.status.get(s["station_id"], {})
        if not (st.get("renting") and st.get("bikes", 0) > 0) or s["station_id"] in self.world.gone:
            problems.append(f"start dock {s['station_id']} has no bike to rent")
        if not self.world.status.get(e["station_id"], {}).get("returning"):
            problems.append(f"end dock {e['station_id']} doesn't take returns")
        if e["station_id"] in [d["station_id"] for d in p["other_end_docks"]]:
            problems.append("the chosen end dock is also listed as another option")
        if abs(sum(leg["minutes"] for leg in p["route"]) - p["total_minutes"]) > 0.2:
            problems.append("total minutes don't add up")
        if not 0 <= p["expected_minutes"] < 10_000:      # may be below the trip time: a full dock can
            problems.append("expected time isn't a real number of minutes")   # send you to a nearer backup
        sure = p.get("sure_end_dock")
        if sure and sure["station_id"] in [e["station_id"], *(d["station_id"] for d in p["other_end_docks"])]:
            problems.append("the surer dock is already one of the plan's docks")
        for d in [s, e, *p["other_end_docks"], *([sure] if sure else [])]:
            problems += _percent_problems(d)
        if problems:
            raise RideFailed(f"{self.name}: plan breaks the rules: " + "; ".join(problems))

    def check_reroute(self, r: dict) -> None:
        problems = _percent_problems(r["new_end_dock"])
        if [leg["mode"] for leg in r["route"]] != ["BICYCLE", "WALK"]:
            problems.append("reroute route is not bike, walk")
        if r["new_end_dock"]["station_id"] == self.end["station_id"]:
            problems.append("rerouted to the same dock")
        if not self.world.status.get(r["new_end_dock"]["station_id"], {}).get("returning"):
            problems.append("rerouted to a dock that doesn't take returns")
        if problems:
            raise RideFailed(f"{self.name}: reroute breaks the rules: " + "; ".join(problems))


def _percent_problems(d: dict) -> list[str]:
    out = []
    for key, label in (("chance_bike", "chance_label"), ("chance_open", "chance_label")):
        if key not in d:
            continue
        v = d[key]
        if not isinstance(v, int) or not 0 <= v <= 100 or v % 5:
            out.append(f"{d['station_id']} {key}={v} is not 0-100 in steps of 5")
        text = d.get(label, "")
        if text != f"{v}%" or any(w in text.lower() for w in WORDS):
            out.append(f"{d['station_id']} label {text!r} should be just {v}%")
    return out


# ---- checking what the ride file expects -------------------------------------------

def _matches(want, got) -> bool:
    if isinstance(want, dict) and ("contains" in want or "at_least" in want or "between" in want):
        if "contains" in want:
            items = got if isinstance(got, list) else [got or ""]
            return any(want["contains"].lower() in str(x).lower() for x in items)
        if "at_least" in want:
            return got is not None and got >= want["at_least"]
        lo, hi = want["between"]
        return got is not None and lo <= got <= hi
    return want == got


def play(path: Path, monkeypatch) -> list[dict]:
    """Play one ride file; raise RideFailed on the first thing that doesn't match. Returns each step's facts."""
    spec = load(path)
    rider = Rider(spec, monkeypatch)
    log = []
    for n, step in enumerate(spec["steps"], start=1):
        step = dict(step)
        expect = step.pop("expect", {}) or {}
        (action, arg), = step.items()
        do = getattr(rider, f"do_{action}", None)
        if do is None:
            rider.fail(n, action, f"unknown action {action!r}")
        if action in ("pick_end", "just_walk", "walk_to_bike", "ride", "walk_to_destination") and rider.plan is None:
            rider.fail(n, action, "there is no plan yet")
        facts = do(arg)
        log.append({"step": n, "action": action, **facts})
        for key, want in expect.items():
            if key not in facts:
                rider.fail(n, action, f"can't check {key!r} here (this step knows {sorted(facts)})")
            if not _matches(want, facts[key]):
                rider.fail(n, action, f"expected {key} = {want!r}, got {facts[key]!r}")
    return log


if __name__ == "__main__":
    # Print what happens in each step of one ride, without checking anything:
    #   python3 tests/rides/ride_runner.py R09
    import json
    import sys

    import pytest

    wanted = sys.argv[1] if len(sys.argv) > 1 else ""
    for path in ride_files():
        if not path.stem.startswith(wanted):
            continue
        spec = load(path)
        for step in spec["steps"]:
            if isinstance(step, dict):
                step.pop("expect", None)
        with pytest.MonkeyPatch.context() as mp:
            rider = Rider(spec, mp)
            print(f"== {path.stem}")
            for n, step in enumerate(spec["steps"], 1):
                (action, arg), = step.items()
                print(n, action, json.dumps(getattr(rider, f"do_{action}")(arg)))
