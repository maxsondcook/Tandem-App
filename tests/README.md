# Tests

Run everything: `scripts/check.sh` (from the repo root). It prints PASS or the step that failed.
Plan and the catalog of ride events: [docs/ride-test-roadmap.md](../docs/ride-test-roadmap.md).

| What | Where | Catches | Run alone |
|---|---|---|---|
| Unit tests | `tests/test_*.py` | one function or route doing the wrong thing | `python3 -m pytest tests -k name` |
| Sample rides | `tests/rides/rides/*.yaml` | a whole trip going wrong: plan, walk, ride, reroutes, arrival | `python3 -m pytest tests/rides -k R09` |
| Random-trip rules | `tests/rides/test_rules.py` | trips nobody thought of: thousands of random cities against rules every trip must follow | `python3 -m pytest tests/rides/test_rules.py` |
| Screen tests | `tests/e2e/specs/*.spec.js` | what the rider sees: buttons, %, banners, reloads | `cd tests/e2e && npx playwright test` |
| Coverage | `tests/test_coverage.py` | an event the app handles ("now" in the catalog) with no test | `python3 -m pytest tests/test_coverage.py` |
| Live site | `scripts/smoke.py` | a bad deploy, stale Citi Bike data, Google failing in production | `python3 scripts/smoke.py` |

Everything except `scripts/smoke.py` is offline: Citi Bike, Google and the clock are faked.

**Found a bug?** Reproduce it first: `python3 scripts/new_ride.py "What went wrong" G7` writes a ride file;
add `known_issue:` so it shows as an expected failure, fix the app, then delete that line.

**Built a feature?** Move its catalog rows to **now** and give each one a ride (`covers:`), a screen test
(the ID in the test title, like `[H2]`) or an entry in `tests/coverage.yaml`. The coverage test fails
until you do.

**A screen test failed?** `cd tests/e2e && npx playwright show-trace test-results/<test>/trace.zip` replays
it step by step with screenshots. On GitHub the report is attached to the failed run.

Details: [rides/README.md](rides/README.md) (writing rides), `e2e/server.py` (the screen-test server).
