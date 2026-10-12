"""Tests for place measurements, transit grading, and the network commands."""

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest
from lodging_finder import cli, merge, nearby, project, records, routing, transit
from lodging_finder.net import NetError
from lodging_finder.routing import Point, build_graph
from lodging_finder.spec import parse_spec
from lodging_support import (
    FakeTransport,
    listing_dict,
    make_fetcher,
    quote_dict,
    spec_dict,
    street,
)

LAT, LNG = 10.0, 20.0
STEP = 0.0009
NOW = dt.datetime(2027, 1, 12, 10, 0, tzinfo=dt.UTC)
HOUSE = {"lat": LAT, "lng": LNG, "precision": "house", "source": "card"}


def _spec(**sections: Any) -> Any:
    raw = spec_dict()
    raw["travel"] = {"modes": ["foot", "car"]}
    raw.update(sections)
    return parse_spec(raw)


def _food_map() -> list[tuple[str, Any]]:
    """Routes for a street with a restaurant 3 blocks north and a supermarket 6 blocks north."""
    ways = street(1, 8, LAT, LNG, {"highway": "footway"})
    restaurant = {
        "type": "node",
        "id": 5001,
        "lat": LAT + 3 * STEP,
        "lon": LNG,
        "tags": {"amenity": "restaurant", "name": "Corner Cafe"},
    }
    market = {
        "type": "way",
        "id": 6001,
        "center": {"lat": LAT + 6 * STEP, "lon": LNG},
        "tags": {"shop": "supermarket", "name": "Big Market"},
    }

    def places(request: Any) -> dict[str, Any]:
        if '"amenity"="restaurant"' in request.data:
            return {"elements": [restaurant]}
        return {"elements": [market]}

    return [
        ("way[highway]", {"elements": ways}),
        ("nwr(around", places),
        ("osrm", {"code": "Ok", "durations": [[0, 120]]}),
    ]


# Planning


def test_plan_includes_food_and_distance_criteria() -> None:
    criteria = [
        {
            "id": "park",
            "kind": "distance_to",
            "rule": {"feature": "parks", "mode": "foot", "max_minutes": 10},
        },
        {
            "id": "hikes",
            "kind": "distance_to",
            "rule": {"feature": "parks", "mode": "car", "measure": "count", "within_minutes": 30},
            "scoring": {"steps": [{"limit": 5, "class": "good"}, {"limit": 1, "class": "okay"}]},
        },
        {
            "id": "metro_ride",
            "kind": "distance_to",
            "rule": {"feature": "parks", "mode": "transit", "max_minutes": 10},
        },
    ]
    spec = _spec(
        features=[{"id": "parks", "osm": ["leisure=park"]}],
        criteria=criteria,
        travel={"modes": ["foot", "car", "transit"], "transit_use": "occasional"},
    )

    plans = {plan.name: plan for plan in nearby.plan_measures(spec)}

    assert set(plans) == {"restaurants", "groceries", "park", "hikes"}
    assert plans["restaurants"].modes == ("foot", "car")
    assert plans["hikes"].kind == "count"
    assert plans["hikes"].within == 30


def test_switched_off_food_is_not_planned() -> None:
    spec = _spec(factors={"restaurants": "off"})

    assert [plan.name for plan in nearby.plan_measures(spec)] == ["groceries"]


def test_search_radius_comes_from_the_farthest_threshold_and_is_capped() -> None:
    spec = _spec()

    radii = nearby.search_radius_m(nearby.plan_measures(spec), spec)

    # Groceries by car: 15 minutes, doubled, at 1 km per minute
    assert radii["groceries"] == 25_000.0
    # Restaurants by car: 5 minutes, doubled, at 1 km per minute is 10 km; walking gives 1.6 km
    assert radii["restaurants"] == 10_000.0


def test_places_query_lists_each_tag() -> None:
    spec = _spec()

    query = nearby.places_query(spec.features["groceries"], 10.0, 20.0, 1500)

    assert '["shop"="supermarket"]' in query
    assert '["shop"="wholesale"]' in query
    assert "(around:1500,10.000000,20.000000)" in query


def test_landmark_feature_is_its_own_place(tmp_path: Path) -> None:
    spec = _spec(features=[{"id": "square", "label": "Main Square", "point": [10.5, 20.5]}])
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))

    places = nearby.fetch_places(fetcher, spec.features["square"], LAT, LNG, 1000)

    assert places == [Point(10.5, 20.5, "Main Square", "point/square")]


# Measuring


def test_food_is_measured_by_each_mode(tmp_path: Path) -> None:
    spec = _spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(_food_map()))
    location = records.Location(LAT, LNG, "house", "card")

    result = {
        m.measure: m for m in nearby.measure_location(spec, "alpha-house", location, fetcher, NOW)
    }

    restaurants = result["restaurants"]
    # Three blocks of about 100 m at the default 80 m per minute
    assert restaurants.value == pytest.approx(3.75, abs=0.1)
    assert restaurants.detail["minutes"]["car"] == 2.0
    assert restaurants.detail["searched"] == {"foot": True, "car": True}
    assert restaurants.detail["places"][0]["name"] == "Corner Cafe"
    assert result["groceries"].value == pytest.approx(7.5, abs=0.15)


def test_count_measure_counts_places_within_the_window(tmp_path: Path) -> None:
    criteria = [
        {
            "id": "cafes_near",
            "kind": "distance_to",
            "rule": {
                "feature": "restaurants",
                "mode": "foot",
                "measure": "count",
                "within_minutes": 4,
            },
            "scoring": {"steps": [{"limit": 2, "class": "good"}, {"limit": 1, "class": "okay"}]},
        }
    ]
    spec = _spec(criteria=criteria)
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(_food_map()))
    location = records.Location(LAT, LNG, "house", "card")

    result = {
        m.measure: m for m in nearby.measure_location(spec, "alpha-house", location, fetcher, NOW)
    }

    assert result["cafes_near"].value == 1.0
    assert result["cafes_near"].unit == "count"


def test_coarse_locations_are_unknown_and_use_no_network(tmp_path: Path) -> None:
    transport = FakeTransport([])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    location = records.Location(LAT, LNG, "area", "airbnb pin")

    result = nearby.measure_location(_spec(), "alpha-house", location, fetcher, NOW)

    assert {m.measure for m in result} == {"restaurants", "groceries"}
    assert all(m.value is None for m in result)
    assert "too coarse to measure" in result[0].detail["reason"]
    assert transport.calls == []


def test_a_location_off_the_walking_graph_is_not_searched(tmp_path: Path) -> None:
    ways = street(1, 5, LAT + 0.1, LNG, {"highway": "footway"})
    routes = [
        ("way[highway]", {"elements": ways}),
        ("nwr(around", {"elements": []}),
        ("osrm", {"code": "Ok", "durations": [[0]]}),
    ]
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(routes))
    location = records.Location(LAT, LNG, "house", "card")

    result = {m.measure: m for m in nearby.measure_location(_spec(), "a", location, fetcher, NOW)}

    assert result["restaurants"].detail["searched"]["foot"] is False
    assert result["restaurants"].value is None


def test_routing_servers_answer_when_the_map_data_service_is_down(tmp_path: Path) -> None:
    def down(request: Any) -> Any:
        raise NetError("curl failed for overpass-api.de with exit status 28")

    routes = [
        ("way[highway]", down),
        ("nwr(around", {"elements": [{"type": "node", "id": 5001, "lat": LAT, "lon": LNG}]}),
        # 1,040 m at the default 80 m per minute
        ("routed-foot", {"code": "Ok", "distances": [[0, 1040.0]]}),
        ("osrm", {"code": "Ok", "durations": [[0, 120]]}),
    ]
    transport = FakeTransport(routes)
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    location = records.Location(LAT, LNG, "house", "card")

    result = {m.measure: m for m in nearby.measure_location(_spec(), "a", location, fetcher, NOW)}

    assert result["restaurants"].detail["minutes"]["foot"] == pytest.approx(13.0)
    assert result["restaurants"].detail["searched"]["foot"] is True
    assert transport.count("routed-foot") >= 1


def test_routed_minutes_use_the_spec_pace_on_the_route_length(tmp_path: Path) -> None:
    routes = [("routed-bike", {"code": "Ok", "distances": [[0, 1300.0, None]]})]
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(routes))
    points = [Point(10.0, 20.0, "a", "node/1"), Point(11.0, 21.0, "b", "node/2")]

    minutes = routing.routed_minutes(fetcher, "bike", 13.0, (LAT, LNG), points)

    assert minutes == [pytest.approx(6.0), None]


# Running over a project


def _project(tmp_path: Path, **listing_fields: Any) -> tuple[Path, list[merge.Property]]:
    created = project.init_project(tmp_path / "trip")
    raw = listing_dict(location=HOUSE, quotes=[quote_dict(total=500)], **listing_fields)
    (created.root / "records/alpha-house.json").write_text(json.dumps(raw))
    prop = merge.merge_group([records.parse_listing(raw)])
    return created.root, [prop]


def test_run_scores_new_listings_and_keeps_earlier_results(tmp_path: Path) -> None:
    root, props = _project(tmp_path)
    transport = FakeTransport(_food_map())
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    spec = _spec()

    first = nearby.run_nearby(root, spec, props, fetcher, now=NOW)
    calls = len(transport.calls)
    second = nearby.run_nearby(root, spec, props, fetcher, now=NOW)

    assert first.scored == ["alpha-house"]
    assert second.kept == ["alpha-house"]
    assert len(transport.calls) == calls
    stored = nearby.load_measurements(root)
    assert {m.measure for m in stored} == {"restaurants", "groceries"}


def test_refresh_measures_again(tmp_path: Path) -> None:
    root, props = _project(tmp_path)
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(_food_map()))
    spec = _spec()
    nearby.run_nearby(root, spec, props, fetcher, now=NOW)

    report = nearby.run_nearby(root, spec, props, fetcher, refresh=True, now=NOW)

    assert report.scored == ["alpha-house"]


def test_changed_coordinates_trigger_a_new_measurement(tmp_path: Path) -> None:
    root, props = _project(tmp_path)
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(_food_map()))
    spec = _spec()
    nearby.run_nearby(root, spec, props, fetcher, now=NOW)
    moved = dict(HOUSE, lat=LAT + 0.0002)
    raw = listing_dict(location=moved, quotes=[quote_dict(total=500)])
    moved_prop = merge.merge_group([records.parse_listing(raw)])

    report = nearby.run_nearby(root, spec, [moved_prop], fetcher, now=NOW)

    assert report.scored == ["alpha-house"]


def test_listings_without_coordinates_are_reported(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    prop = merge.merge_group([records.parse_listing(listing_dict())])
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))

    report = nearby.run_nearby(root, _spec(), [prop], fetcher, now=NOW)

    assert report.unlocated == ["alpha-house"]


def test_only_limits_the_run(tmp_path: Path) -> None:
    root, props = _project(tmp_path)
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(_food_map()))

    report = nearby.run_nearby(root, _spec(), props, fetcher, only=["other"], now=NOW)

    assert report.scored == []


def test_the_most_precise_channel_location_is_used() -> None:
    airbnb = records.parse_listing(
        listing_dict(
            slug="a",
            url="https://airbnb.com/1",
            source="airbnb",
            location={"lat": 1.0, "lng": 1.0, "precision": "area", "source": "pin"},
        )
    )
    agency = records.parse_listing(
        listing_dict(
            slug="b",
            url="https://agency.com/1",
            location={"lat": 2.0, "lng": 2.0, "precision": "house", "source": "address"},
        )
    )
    prop = merge.merge_group([airbnb, agency])

    found = nearby.best_location(prop)

    assert found is not None
    assert found[0].slug == "b"
    assert found[1].precision == "house"


def test_storing_replaces_the_same_measure_only(tmp_path: Path) -> None:
    root = project.init_project(tmp_path / "trip").root
    first = records.Measurement("a", "restaurants", 3.0, "minutes", "nearby", "house", NOW)
    other = records.Measurement("a", "groceries", 6.0, "minutes", "nearby", "house", NOW)
    newer = records.Measurement("a", "restaurants", 9.0, "minutes", "nearby", "house", NOW)

    nearby.store_measurements(root, "a", [first, other])
    nearby.store_measurements(root, "a", [newer])

    values = {m.measure: m.value for m in nearby.load_measurements(root)}
    assert values == {"restaurants": 9.0, "groceries": 6.0}


# Transit


@pytest.mark.parametrize(
    ("tags", "kind"),
    [
        ({"railway": "tram_stop"}, "tram"),
        ({"railway": "station"}, "train"),
        ({"railway": "halt"}, "train"),
        ({"railway": "station", "station": "subway"}, "metro"),
        ({"highway": "bus_stop"}, "bus"),
        ({"amenity": "ferry_terminal"}, "ferry"),
        ({"shop": "bakery"}, None),
    ],
)
def test_stop_kind(tags: dict[str, str], kind: str | None) -> None:
    assert transit.stop_kind(tags) == kind


def test_stops_carry_the_lines_that_serve_them() -> None:
    elements = [
        {
            "type": "node",
            "id": 1,
            "lat": 10.0,
            "lon": 20.0,
            "tags": {"railway": "tram_stop", "name": "Plein"},
        },
        {
            "type": "node",
            "id": 2,
            "lat": 10.0,
            "lon": 20.0,
            "tags": {"highway": "bus_stop", "name": "Laan"},
        },
        {
            "type": "relation",
            "id": 9,
            "tags": {"route": "tram", "ref": "12"},
            "members": [{"type": "node", "ref": 1}, {"type": "way", "ref": 5}],
        },
        {
            "type": "relation",
            "id": 10,
            "tags": {"route": "tram", "name": "Ring"},
            "members": [{"type": "node", "ref": 1}],
        },
    ]

    stops = {stop.name: stop for stop in transit.parse_stops(elements)}

    assert stops["Plein"].lines == ("12", "Ring")
    assert stops["Laan"].lines == ()


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        ({"tram": 4.0}, "good"),
        ({"metro": 5.0, "bus": 1.0}, "good"),
        ({"train": 9.0}, "okay"),
        ({"tram": 12.0, "bus": 2.0}, "poor"),
        ({"bus": 3.0}, "poor"),
        ({"ferry": 14.0}, "poor"),
        ({"bus": 20.0}, "bad"),
        ({}, "bad"),
    ],
)
def test_transit_grade_puts_rail_above_buses(minutes: dict[str, float], expected: str) -> None:
    assert transit.grade(minutes) == expected


def test_transit_measurement_lists_stops_with_walking_times(tmp_path: Path) -> None:
    elements = [
        *street(1, 8, LAT, LNG, {"highway": "footway"}),
        {
            "type": "node",
            "id": 700,
            "lat": LAT + 3 * STEP,
            "lon": LNG,
            "tags": {"railway": "tram_stop", "name": "Plein"},
        },
        {
            "type": "relation",
            "id": 9,
            "tags": {"route": "tram", "ref": "12"},
            "members": [{"type": "node", "ref": 700}],
        },
    ]
    transport = FakeTransport([("interpreter", {"elements": elements})])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    graph = build_graph(elements, "foot", 6.0, (LAT, LNG))
    location = records.Location(LAT, LNG, "house", "card")

    measurement = transit.measure_transit("alpha-house", location, fetcher, graph, NOW, 6.0)

    assert measurement.measure == "transit"
    assert measurement.detail["class"] == "good"
    assert measurement.value == pytest.approx(3.0, abs=0.1)
    assert measurement.detail["summary"] == "Tram 3 min (lines 12)"
    assert measurement.detail["stops"]["tram"]["name"] == "Plein"


def test_no_stops_within_reach_grade_bad(tmp_path: Path) -> None:
    elements = street(1, 8, LAT, LNG, {"highway": "footway"})
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("interpreter", {"elements": elements})]))
    graph = build_graph(elements, "foot", 6.0, (LAT, LNG))
    location = records.Location(LAT, LNG, "house", "card")

    measurement = transit.measure_transit("a", location, fetcher, graph, NOW, 6.0)

    assert measurement.detail["class"] == "bad"
    assert measurement.value is None
    assert measurement.detail["summary"] == "no stop within reach"


def test_transit_runs_with_nearby_when_the_factor_is_on(tmp_path: Path) -> None:
    ways = street(1, 8, LAT, LNG, {"highway": "footway"})
    stop = {
        "type": "node",
        "id": 700,
        "lat": LAT + 2 * STEP,
        "lon": LNG,
        "tags": {"railway": "tram_stop"},
    }

    def overpass(request: Any) -> dict[str, Any]:
        if "way[highway]" in request.data:
            return {"elements": ways}
        if "tram_stop" in request.data:
            return {"elements": [*ways, stop]}
        return {"elements": []}

    routes = [("interpreter", overpass), ("osrm", {"code": "Ok", "durations": [[0]]})]
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(routes))
    spec = _spec(travel={"modes": ["foot", "car", "transit"], "transit_use": "main"})
    location = records.Location(LAT, LNG, "house", "card")

    result = {m.measure: m for m in nearby.measure_location(spec, "a", location, fetcher, NOW)}

    assert result["transit"].detail["class"] == "good"


# Commands


def test_geocode_command_patches_locations_in_with_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created = project.init_project(tmp_path / "trip")
    created.spec_path.write_text(json.dumps(spec_dict()))
    raw = listing_dict(address="12 Keizersgracht")
    (created.root / "records/alpha-house.json").write_text(json.dumps(raw))
    nominatim = [{"lat": "52.37", "lon": "4.89", "addresstype": "house"}]
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("nominatim", nominatim)]))
    monkeypatch.setattr(cli, "new_fetcher", lambda: fetcher)

    status = cli.main(["geocode", str(created.root)])

    patches = json.loads((created.root / "patches/alpha-house.json").read_text())
    assert status == 0
    assert patches[0]["set"]["location"] == {
        "lat": 52.37,
        "lng": 4.89,
        "precision": "house",
        "source": "nominatim",
    }
    assert patches[0]["by"] == "lodging.py geocode"
    assert "Located 1 listings" in capsys.readouterr().out


def test_nearby_command_measures_and_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    created = project.init_project(tmp_path / "trip")
    raw = spec_dict()
    raw["travel"] = {"modes": ["foot", "car"]}
    created.spec_path.write_text(json.dumps(raw))
    listing = listing_dict(location=HOUSE)
    (created.root / "records/alpha-house.json").write_text(json.dumps(listing))
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport(_food_map()))
    monkeypatch.setattr(cli, "new_fetcher", lambda: fetcher)

    status = cli.main(["nearby", str(created.root)])

    assert status == 0
    assert "Measured 1, kept 0, no location for 0" in capsys.readouterr().out
    assert (created.root / "measurements/alpha-house.json").is_file()
