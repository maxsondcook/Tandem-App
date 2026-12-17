"""Phase 6: every ride event the app handles today ("now" in docs/ride-test-roadmap.md) has a test.

Covered means one of: a sample ride lists it in `covers`, a screen test has it in its title ("[A1 B2]"),
or tests/coverage.yaml names the unit test that covers it (which must exist) or says why it can't be
tested yet. A new feature that moves an event to "now" fails here until it gets a test.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "docs" / "ride-test-roadmap.md"
ROW = re.compile(r"^\| ([A-K]\d+) \| (.+?) \| (.+?) \|$", re.M)


def catalog() -> dict[str, str]:
    return {i: status.strip() for i, _, status in ROW.findall(CATALOG.read_text())}


def covered() -> set[str]:
    ids = set()
    for p in (ROOT / "tests" / "rides" / "rides").glob("*.yaml"):
        ids |= set(yaml.safe_load(p.read_text()).get("covers") or [])
    for p in (ROOT / "tests" / "e2e" / "specs").glob("*.spec.js"):
        for tags in re.findall(r"\[((?:[A-K]\d+ ?)+)\]", p.read_text()):
            ids |= set(tags.split())
    return ids


def mapping() -> dict:
    return yaml.safe_load((ROOT / "tests" / "coverage.yaml").read_text())


def test_every_event_the_app_handles_has_a_test():
    m = mapping()
    have = covered() | set(m["tested_by"]) | set(m["not_tested"])
    missing = [i for i, status in catalog().items() if status.lower().startswith("now") and i not in have]
    assert not missing, (
        f"No test for {', '.join(missing)} (marked 'now' in {CATALOG.name}). Add a ride with `covers:`, "
        "a screen test with the ID in its title, or an entry in tests/coverage.yaml.")


def test_named_tests_exist():
    for event, ref in mapping()["tested_by"].items():
        path, name = ref.split("::")
        assert re.search(rf"^def {re.escape(name)}\(", (ROOT / path).read_text(), re.M), \
            f"{event}: {ref} doesn't exist (renamed? update tests/coverage.yaml)"


def test_ids_used_by_tests_are_in_the_catalog():
    known = set(catalog())
    unknown = sorted((covered() | set(mapping()["tested_by"]) | set(mapping()["not_tested"])) - known)
    assert not unknown, f"Tests cover {unknown}, which aren't in {CATALOG.name} (typo, or add the row)"


def test_untestable_events_say_why():
    for event, reason in mapping()["not_tested"].items():
        assert isinstance(reason, str) and len(reason) > 20, f"{event}: give a real reason in coverage.yaml"
