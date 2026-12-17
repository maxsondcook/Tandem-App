# Lets pytest import the app/ package from the repo root, and keeps tests offline.
import os

os.environ["LIVE_FEED"] = "0"            # don't start the Citi Bike poller in tests
os.environ["WEATHER"] = "0"              # plans under test don't call the weather API
os.environ.pop("GOOGLE_MAPS_API_KEY", None)


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_walking_check_memory():
    """The walking check remembers switches Google turned down (a cool-down); no test sees another's."""
    from app import planner
    planner._DECLINED.clear()
    yield
