"""After-deploy check of the LIVE site: is it up, is the Citi Bike data fresh, does a real trip plan?

    python3 scripts/smoke.py                                  # the production site
    python3 scripts/smoke.py --url http://127.0.0.1:8000      # any other copy
    python3 scripts/smoke.py --wait-for <git sha>             # first wait (up to 15 min) for that deploy

Costs one plan (about 15 Google Routes elements) per run. No packages needed. Exit code 0 = healthy.
Run by .github/workflows/smoke.yml after every Railway deploy (GitHub deployment_status) and every 6 hours.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request

PRODUCTION = "https://tandem-app-production-ebe9063c.up.railway.app"
# A fixed Manhattan trip with docks all around: Union Square -> Bryant Park.
TRIP = {"origin": {"lat": 40.7359, "lon": -73.9911}, "destination": {"lat": 40.7536, "lon": -73.9832}}
MAX_FEED_AGE_S = 600


def call(base: str, path: str, body: dict | None = None) -> tuple[int, object]:
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "tandem-smoke-test"},
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            raw, code = res.read(), res.status
    except urllib.error.HTTPError as exc:
        raw, code = exc.read(), exc.code
    try:
        return code, json.loads(raw)
    except ValueError:
        return code, raw.decode("utf-8", "replace")


def wait_for(base: str, sha: str, minutes: float = 15) -> None:
    want = sha[:12]
    deadline = time.time() + minutes * 60
    seen = None
    while time.time() < deadline:
        try:
            _, live = call(base, "/api/live")
            seen = live.get("version") if isinstance(live, dict) else None
            if seen == want:
                print(f"deploy {want} is live")
                return
            if not seen and isinstance(live, dict):   # no commit reported: trust the deploy signal, check now
                print("site doesn't report its commit (RAILWAY_GIT_COMMIT_SHA unset); checking it as it is")
                return
        except (OSError, ValueError):
            pass
        time.sleep(20)
    sys.exit(f"FAIL: {want} never went live within {minutes:g} min (site reports {seen!r}). "
             "Did the Railway deploy fail? Check Railway's deploy logs.")


def check(base: str) -> list[str]:
    problems: list[str] = []

    code, page = call(base, "/")
    if code != 200 or 'id="root"' not in str(page):
        problems.append(f"the page: HTTP {code}")
    else:
        for asset in re.findall(r'src="(/assets/[^"]+\.js)"', str(page)):
            if call(base, asset)[0] != 200:
                problems.append(f"the page's script {asset} is missing")

    code, health = call(base, "/api/health")
    if code != 200:
        problems.append(f"/api/health: HTTP {code} {health}")

    code, live = call(base, "/api/live")
    if code != 200 or not isinstance(live, dict):
        problems.append(f"/api/live: HTTP {code}")
    else:
        if (live.get("with_status") or 0) < 1000:
            problems.append(f"live feed has only {live.get('with_status')} docks (expected ~2,000+)")
        age = live.get("age_seconds")
        if age is None or age > MAX_FEED_AGE_S:
            problems.append(f"live feed is {age} s old (last error: {live.get('last_error')})")

    code, plan = call(base, "/api/plan", TRIP)
    if code != 200 or not isinstance(plan, dict):
        problems.append(f"/api/plan: HTTP {code} {plan}")
    else:
        if [leg.get("mode") for leg in plan.get("route", [])] != ["WALK", "BICYCLE", "WALK"]:
            problems.append("plan: route is not walk, bike, walk")
        if not 3 <= (plan.get("total_minutes") or 0) <= 40:
            problems.append(f"plan: {plan.get('total_minutes')} min for a ~2 km trip")
        s, e = plan.get("start_dock", {}), plan.get("end_dock", {})
        if s.get("station_id") == e.get("station_id"):
            problems.append("plan: starts and ends at the same dock")
        for d in [s, e, *plan.get("other_end_docks", [])]:
            for key in ("chance_bike", "chance_open"):
                v = d.get(key)
                if v is not None and (not isinstance(v, int) or not 0 <= v <= 100 or v % 5 or
                                      d.get("chance_label") != f"{v}%"):
                    problems.append(f"plan: {d.get('name')} {key}={v!r} label={d.get('chance_label')!r}")
        print(f"plan: {s.get('name')} -> {e.get('name')}, {plan.get('total_minutes')} min, "
              f"router: {plan.get('router')}")
    return problems


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=PRODUCTION)
    ap.add_argument("--wait-for", metavar="SHA", help="wait until /api/live reports this commit")
    args = ap.parse_args()
    base = args.url.rstrip("/")
    if args.wait_for:
        wait_for(base, args.wait_for)
    problems = check(base)
    if problems:
        print("FAIL —", base)
        for p in problems:
            print("  -", p)
        sys.exit(1)
    print("PASS —", base)


if __name__ == "__main__":
    main()
