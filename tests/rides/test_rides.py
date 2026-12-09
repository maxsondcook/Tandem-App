"""Every sample ride in tests/rides/rides/ is one test. Run them all with:

    python3 -m pytest tests/rides -v

A failure names the ride, the step and what was different.
"""

import pytest

from ride_runner import CITIES, RIDES, load, play, ride_files

RIDE_FILES = ride_files()


def test_there_are_rides():
    assert RIDE_FILES, f"no ride files in {RIDES}"


@pytest.mark.parametrize("path", RIDE_FILES, ids=[p.stem for p in RIDE_FILES])
def test_ride(path, monkeypatch, request):
    issue = load(path).get("known_issue")
    if issue:   # a ride the app gets wrong today: shown as "expected to fail" until it's fixed
        request.applymarker(pytest.mark.xfail(reason=issue, strict=True, raises=AssertionError))
    play(path, monkeypatch)


@pytest.mark.parametrize("path", RIDE_FILES, ids=[p.stem for p in RIDE_FILES])
def test_ride_file_is_complete(path):
    """Every ride says what it is and which catalog items (docs/ride-test-roadmap.md) it covers."""
    spec = load(path)
    assert spec.get("name") and spec.get("covers") and spec.get("steps"), \
        f"{path.name} needs name, covers and steps"
    assert (CITIES / f"{spec.get('city', 'grid')}.yaml").is_file()
