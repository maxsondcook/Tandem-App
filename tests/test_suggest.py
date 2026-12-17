"""Address autocomplete: /api/suggest and picking a suggestion in /api/plan."""

import pytest

from app import budget, routing
from tests.test_live import DEST, ORIGIN, make_feed

PHOTON = {"features": [
    {"geometry": {"coordinates": [-73.9934, 40.7505]},
     "properties": {"name": "Madison Square Garden", "housenumber": "4", "street": "Pennsylvania Plaza",
                    "city": "New York", "state": "New York", "postcode": "10001", "countrycode": "US"}},
    {"geometry": {"coordinates": [-73.9877, 40.7425]},
     "properties": {"housenumber": "75", "street": "3rd Avenue", "district": "Manhattan",
                    "city": "New York", "state": "New York", "postcode": "10003"}},
    {"geometry": {"coordinates": [-73.95, 40.65]},
     "properties": {"name": "New York", "state": "New York", "type": "city"}},
]}

GOOGLE = {"suggestions": [
    {"placePrediction": {"placeId": "ChIJhRwB-yFawokR5Phil-QQ3zM",
                         "text": {"text": "Madison Square Garden, Pennsylvania Plaza, New York, NY, USA"},
                         "structuredFormat": {"mainText": {"text": "Madison Square Garden"},
                                              "secondaryText": {"text": "Pennsylvania Plaza, New York, NY, USA"}}}},
    {"queryPrediction": {"text": {"text": "madison avenue"}}},   # not a place: skipped
]}


def test_parse_photon_includes_street_city_and_zip():
    out = routing.parse_photon(PHOTON)
    assert out[0] == {"label": "Madison Square Garden",
                      "detail": "4 Pennsylvania Plaza, New York, NY 10001",
                      "lat": 40.7505, "lon": -73.9934}
    assert out[1]["label"] == "75 3rd Avenue"
    assert out[1]["detail"] == "Manhattan, New York, NY 10003"
    assert out[2] == {"label": "New York", "detail": "NY", "lat": 40.65, "lon": -73.95}


def test_parse_photon_drops_exact_duplicates():
    street = {"geometry": {"coordinates": [-73.99, 40.74]},
              "properties": {"housenumber": "75", "street": "3rd Avenue", "city": "New York", "postcode": "10003"}}
    assert len(routing.parse_photon({"features": [street, street]})) == 1


def test_suggestions_skip_new_jersey():
    nj = {"geometry": {"coordinates": [-74.13, 40.86]},
          "properties": {"housenumber": "75", "street": "3rd Street", "city": "Passaic", "state": "New Jersey"}}
    assert routing.parse_photon({"features": [nj]}) == []
    g = {"suggestions": [{"placePrediction": {"placeId": "x", "text": {"text": "75 3rd Street, Passaic, NJ, USA"}}}]}
    assert routing.parse_google(g) == []


def test_parse_google_keeps_place_predictions_only():
    assert routing.parse_google(GOOGLE) == [{"label": "Madison Square Garden",
                                             "detail": "Pennsylvania Plaza, New York, NY, USA",
                                             "place_id": "ChIJhRwB-yFawokR5Phil-QQ3zM"}]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    routing._suggest_cache.clear()
    budget.reset()


def test_suggest_uses_photon_without_a_key(monkeypatch):
    seen = []
    monkeypatch.setattr(routing, "_get_json", lambda req: seen.append(req.full_url) or PHOTON)
    out = routing.suggest("madison sq", None)
    assert out[0]["label"] == "Madison Square Garden"
    assert "photon" in seen[0] and "bbox=" in seen[0]


def test_suggest_falls_back_to_photon_when_google_fails(monkeypatch):
    def fake(req):
        if "googleapis" in req.full_url:
            raise RuntimeError("Places API (New) not enabled")
        return PHOTON
    monkeypatch.setattr(routing, "_get_json", fake)
    assert routing.suggest("madison sq", "key")[0]["lat"] == 40.7505


def test_suggest_uses_google_with_a_key(monkeypatch):
    monkeypatch.setattr(routing, "_get_json", lambda req: GOOGLE)
    assert routing.suggest("madison sq", "key", session="abc")[0]["place_id"].startswith("ChIJ")


def test_suggest_caches_by_text(monkeypatch):
    calls = []
    monkeypatch.setattr(routing, "_get_json", lambda req: calls.append(1) or PHOTON)
    routing.suggest("Madison", None)
    routing.suggest("  madison ", None)
    assert len(calls) == 1


# ---- routes ------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    from app import main
    monkeypatch.setattr(main, "feed", make_feed(S1=(3, 5), S2=(3, 5), E1=(5, 12), E2=(5, 12)))
    main._hits.clear()
    return main.app.test_client()


def test_suggest_route(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "suggest", lambda q, key=None, session=None: [{"label": q}])
    res = client.get("/api/suggest?q=madison")
    assert res.status_code == 200 and res.get_json() == [{"label": "madison"}]


def test_suggest_route_short_query_returns_nothing(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "suggest", lambda *a, **k: pytest.fail("should not look up"))
    assert client.get("/api/suggest?q=ma").get_json() == []


def test_suggest_route_rejects_long_query(client):
    assert client.get("/api/suggest?q=" + "a" * 201).status_code == 400


def test_suggest_has_its_own_rate_limit(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "suggest", lambda *a, **k: [])
    monkeypatch.setattr(main, "SUGGEST_RATE_LIMIT", 2)
    codes = [client.get("/api/suggest?q=madison").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    body = {"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]}, "destination": {"lat": DEST[0], "lon": DEST[1]}}
    assert client.post("/api/plan", json=body).status_code == 200   # typing doesn't eat the plan limit


def test_plan_accepts_a_picked_suggestion(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "geocode_place_id", lambda pid, key=None:
                        {"lat": DEST[0], "lon": DEST[1], "label": "Work"} if pid == "p1" else None)
    res = client.post("/api/plan", json={
        "origin": {"lat": ORIGIN[0], "lon": ORIGIN[1], "label": "Madison Square Garden"},
        "destination": {"place_id": "p1"}})
    data = res.get_json()
    assert res.status_code == 200
    assert data["origin"]["label"] == "Madison Square Garden"
    assert data["destination"]["label"] == "Work"


def test_plan_unknown_place_id_is_404(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "geocode_place_id", lambda pid, key=None: None)
    body = {"origin": {"lat": ORIGIN[0], "lon": ORIGIN[1]}, "destination": {"place_id": "nope"}}
    assert client.post("/api/plan", json=body).status_code == 404


GEOCODE_PLACE = {"status": "OK", "results": [{
    "formatted_address": "4 Pennsylvania Plaza, New York, NY 10001, USA",
    "geometry": {"location": {"lat": 40.7505, "lng": -73.9934}}}]}


def test_geocode_place_id_returns_full_address_with_zip(monkeypatch):
    monkeypatch.setattr(routing, "_get_json", lambda req: GEOCODE_PLACE)
    assert routing.geocode_place_id("p1", "key") == {
        "lat": 40.7505, "lon": -73.9934, "label": "4 Pennsylvania Plaza",
        "address": "4 Pennsylvania Plaza, New York, NY 10001"}


def test_place_route_resolves_a_picked_google_suggestion(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main, "geocode_place_id", lambda pid, key=None:
                        {"lat": 1.0, "lon": 2.0, "label": "x", "address": "x, NY 10001"} if pid == "p1" else None)
    res = client.post("/api/place", json={"place_id": "p1"})
    assert res.status_code == 200 and res.get_json()["address"].endswith("10001")
    assert client.post("/api/place", json={"place_id": "nope"}).status_code == 404
    assert client.post("/api/place", json={}).status_code == 400


def test_nominatim_label_keeps_the_street_with_a_house_number():
    assert routing.nominatim_label({"name": "", "display_name": "7, East 8th Street, Manhattan"}, "x") == "7 East 8th Street"
    assert routing.nominatim_label({"name": "Cooper Union"}, "x") == "Cooper Union"
    assert routing.nominatim_label({"display_name": "Union Square, Manhattan"}, "x") == "Union Square"
