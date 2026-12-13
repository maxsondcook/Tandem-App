import pytest

from app import routing


@pytest.fixture(autouse=True)
def _fresh_route_cache():
    """Saved Google answers (app/routing.py) must not leak from one test into the next."""
    routing.clear_cache()
    yield
    routing.clear_cache()
