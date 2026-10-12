"""Tests for geometry measures: edges, radii, areas, routes, and precision rules."""

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from lodging_finder import features, nearby, records
from lodging_finder.routing import build_graph
from lodging_finder.spec import parse_spec
from lodging_support import FakeTransport, make_fetcher, spec_dict

LAT, LNG = 10.0, 20.0
EAST = 0.0009  # about 98.6 m east at this latitude
NOW = dt.datetime(2027, 1, 12, 10, 0, tzinfo=dt.UTC)
HOUSE = records.Location(LAT, LNG, "house", "card")
STREET = records.Location(LAT, LNG, "street", "nominatim")
AREA = records.Location(LAT, LNG, "area", "pin")


def _geom(*points: tuple[float, float]) -> list[dict[str, float]]:
    return [{"lat": lat, "lon": lng} for lat, lng in points]


def _way(ident: int, *points: tuple[float, float], **tags: str) -> dict[str, Any]:
    return {"type": "way", "id": ident, "geometry": _geom(*points), "tags": tags}


def _spec(criteria: list[dict[str, Any]], **sections: Any) -> Any:
    raw = spec_dict()
    raw["travel"] = {"modes": ["foot", "car"]}
    raw["criteria"] = criteria
    raw.update(sections)
    return parse_spec(raw)


# Geometry


def test_distance_to_a_line_and_its_nearest_point() -> None:
    shape = features.Shape("way/1", ((LAT - 0.001, LNG + EAST), (LAT + 0.001, LNG + EAST)), {})

    meters, point = features.nearest_on_shape((LAT, LNG), shape)

    assert meters == pytest.approx(98.6, abs=0.5)
    assert point[0] == pytest.approx(LAT, abs=1e-6)
    assert point[1] == pytest.approx(LNG + EAST, abs=1e-6)


def test_distance_to_a_point_shape_is_the_great_circle_distance() -> None:
    shape = features.Shape("node/1", ((LAT + 0.0009, LNG),), {})

    meters, point = features.nearest_on_shape((LAT, LNG), shape)

    assert meters == pytest.approx(100.1, abs=0.3)
    assert point == (LAT + 0.0009, LNG)


def test_nearest_shape_picks_the_closest_and_handles_none() -> None:
    near = features.Shape("way/1", ((LAT, LNG + EAST), (LAT + 0.001, LNG + EAST)), {})
    far = features.Shape("way/2", ((LAT, LNG + 5 * EAST), (LAT + 0.001, LNG + 5 * EAST)), {})

    found = features.nearest_shape((LAT, LNG), [far, near])

    assert found is not None
    assert found[2].osm == "way/1"
    assert features.nearest_shape((LAT, LNG), []) is None


def test_a_road_between_origin_and_target_is_found() -> None:
    target = (LAT, LNG + 2 * EAST)
    between = features.Shape("way/1", ((LAT - 0.001, LNG + EAST), (LAT + 0.001, LNG + EAST)), {})
    beyond = features.Shape(
        "way/2", ((LAT - 0.001, LNG + 3 * EAST), (LAT + 0.001, LNG + 3 * EAST)), {}
    )
    parallel = features.Shape("way/3", ((LAT + 0.0005, LNG), (LAT + 0.0005, LNG + 2 * EAST)), {})

    crossing = features.shapes_crossing((LAT, LNG), target, [between, beyond, parallel])

    assert [shape.osm for shape in crossing] == ["way/1"]


def test_rings_are_assembled_from_loose_ways() -> None:
    a, b, c, d = (0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)

    rings = features.assemble_rings([[a, b], [c, b], [c, d, a]])

    assert len(rings) == 1
    assert rings[0][0] == rings[0][-1]
    assert set(rings[0]) == {a, b, c, d}


def test_point_in_rings_with_a_hole() -> None:
    outer = [(0.0, 0.0), (0.0, 10.0), (10.0, 10.0), (10.0, 0.0), (0.0, 0.0)]
    hole = [(4.0, 4.0), (4.0, 6.0), (6.0, 6.0), (6.0, 4.0), (4.0, 4.0)]

    assert features.point_in_rings((1.0, 1.0), [outer, hole])
    assert not features.point_in_rings((5.0, 5.0), [outer, hole])
    assert not features.point_in_rings((20.0, 20.0), [outer, hole])


def test_boundary_distance() -> None:
    ring = [
        (LAT - 0.01, LNG - 0.01),
        (LAT - 0.01, LNG + 0.01),
        (LAT + 0.01, LNG + 0.01),
        (LAT + 0.01, LNG - 0.01),
        (LAT - 0.01, LNG - 0.01),
    ]

    assert features.boundary_distance_m((LAT, LNG), [ring]) == pytest.approx(1096.0, abs=5)


def test_shapes_from_elements_covers_nodes_ways_and_relations() -> None:
    elements = [
        {"type": "node", "id": 1, "lat": 1.0, "lon": 2.0, "tags": {"amenity": "bar"}},
        _way(2, (1.0, 2.0), (1.0, 3.0), railway="tram"),
        {
            "type": "relation",
            "id": 3,
            "tags": {"route": "hiking"},
            "members": [{"type": "way", "geometry": _geom((5.0, 5.0), (5.0, 6.0))}],
        },
    ]

    shapes = features.shapes_from_elements(elements)

    assert [shape.osm for shape in shapes] == ["node/1", "way/2", "relation/3"]
    assert shapes[1].points == ((1.0, 2.0), (1.0, 3.0))


def test_geometry_query_lists_each_tag() -> None:
    query = features.geometry_query(["amenity=bar", "amenity=pub"], 1.0, 2.0, 150)

    assert '["amenity"="bar"]' in query
    assert '["amenity"="pub"]' in query
    assert query.endswith("out geom;")


# Routes


def _route(ident: int, start: tuple[float, float], **tags: str) -> dict[str, Any]:
    return {
        "type": "relation",
        "id": ident,
        "tags": {"route": "hiking", **tags},
        "members": [{"type": "way", "geometry": _geom(start, (start[0] + 0.01, start[1]))}],
    }


def _hike_feature(grade: str | None = None) -> Any:
    raw: dict[str, Any] = {"id": "hikes", "osm": ["route=hiking"]}
    if grade:
        raw["grade"] = grade
    return _spec([], features=[raw]).features["hikes"]


def test_route_start_is_the_first_coordinate_of_the_route(tmp_path: Path) -> None:
    routes = [_route(1, (10.0, 20.0), name="Lake loop", sac_scale="hiking")]
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("interpreter", {"elements": routes})]))

    starts = features.route_starts(fetcher, _hike_feature(), LAT, LNG, 5000)

    assert [(p.lat, p.lng, p.name) for p in starts] == [(10.0, 20.0, "Lake loop")]


def test_easy_routes_exclude_harder_grades_and_keep_ungraded(tmp_path: Path) -> None:
    routes = [
        _route(1, (10.0, 20.0), sac_scale="hiking"),
        _route(2, (10.1, 20.0), sac_scale="mountain_hiking"),
        _route(3, (10.2, 20.0), sac_scale="alpine_hiking"),
        _route(4, (10.3, 20.0)),
    ]
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("interpreter", {"elements": routes})]))

    easy = features.route_starts(fetcher, _hike_feature(), LAT, LNG, 5000)
    moderate = features.route_starts(fetcher, _hike_feature("moderate"), LAT, LNG, 5000)
    anything = features.route_starts(fetcher, _hike_feature("any"), LAT, LNG, 5000)

    assert [p.osm for p in easy] == ["relation/1", "relation/4"]
    assert [p.osm for p in moderate] == ["relation/1", "relation/2", "relation/4"]
    assert len(anything) == 4


def test_route_features_default_to_easy_and_others_take_no_grade() -> None:
    assert _hike_feature().grade == "easy"
    assert (
        _spec([], features=[{"id": "bars", "osm": ["amenity=bar"]}]).features["bars"].grade is None
    )


# Edge distance


def _edge_criterion(**rule: Any) -> dict[str, Any]:
    return {
        "id": "sand",
        "kind": "distance_to",
        "label": "Sand",
        "rule": {"feature": "beach", "mode": "foot", "measure": "edge", "max_minutes": 10, **rule},
        "required": True,
    }


def _edge_spec() -> Any:
    return _spec([_edge_criterion()], features=[{"id": "beach", "osm": ["natural=beach"]}])


def _edge_transport(*, road: bool = False) -> FakeTransport:
    beach = _way(1, (LAT - 0.001, LNG + EAST), (LAT + 0.001, LNG + EAST), natural="beach")
    cross = [
        _way(
            2,
            (LAT - 0.001, LNG + EAST / 2),
            (LAT + 0.001, LNG + EAST / 2),
            highway="residential",
            name="Shore Rd",
        )
    ]

    def overpass(request: Any) -> dict[str, Any]:
        if "highway" in request.data:
            return {"elements": cross if road else []}
        return {"elements": [beach]}

    return FakeTransport([("interpreter", overpass)])


def test_edge_distance_is_estimated_from_the_straight_line_off_the_graph(tmp_path: Path) -> None:
    spec = _edge_spec()
    fetcher, _, _ = make_fetcher(tmp_path, _edge_transport())

    result = features.measure_edge(spec, spec.criteria[0], HOUSE, "alpha", fetcher, {}, NOW)

    # 98.6 m with a 1.3 detour at 80 m per minute
    assert result.value == pytest.approx(1.6, abs=0.1)
    assert result.detail["estimated"] is True
    assert result.detail["straight_m"] == 99
    assert result.detail["roads_crossed"] == 0


def test_edge_distance_is_routed_when_the_target_is_on_the_graph(tmp_path: Path) -> None:
    spec = _edge_spec()
    path = [
        {"type": "node", "id": 1, "lat": LAT, "lon": LNG},
        {"type": "node", "id": 2, "lat": LAT, "lon": LNG + EAST},
        {"type": "way", "id": 3, "nodes": [1, 2], "tags": {"highway": "footway"}},
    ]
    graph = build_graph(path, "foot", 4.8, (LAT, LNG))
    fetcher, _, _ = make_fetcher(tmp_path, _edge_transport())

    result = features.measure_edge(
        spec, spec.criteria[0], HOUSE, "alpha", fetcher, {"foot": graph}, NOW
    )

    assert result.value == pytest.approx(1.23, abs=0.05)
    assert result.detail["estimated"] is False


def test_a_road_between_the_listing_and_the_sand_is_counted(tmp_path: Path) -> None:
    spec = _edge_spec()
    fetcher, _, _ = make_fetcher(tmp_path, _edge_transport(road=True))

    result = features.measure_edge(spec, spec.criteria[0], HOUSE, "alpha", fetcher, {}, NOW)

    assert result.detail["roads_crossed"] == 1
    assert result.detail["road_names"] == ["Shore Rd"]


@pytest.mark.parametrize("location", [STREET, AREA])
def test_edge_distance_needs_house_precision(tmp_path: Path, location: records.Location) -> None:
    spec = _edge_spec()
    transport = _edge_transport()
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    result = features.measure_edge(spec, spec.criteria[0], location, "alpha", fetcher, {}, NOW)

    assert result.value is None
    assert "needs house or building" in result.detail["reason"]
    assert transport.calls == []


def test_no_mapped_feature_is_unknown_not_far(tmp_path: Path) -> None:
    spec = _edge_spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("interpreter", {"elements": []})]))

    result = features.measure_edge(spec, spec.criteria[0], HOUSE, "alpha", fetcher, {}, NOW)

    assert result.value is None
    assert "no mapped feature" in result.detail["reason"]


# Distance away


def _quiet_spec() -> Any:
    criteria = [
        {
            "id": "quiet",
            "kind": "distance_away",
            "label": "Quiet nights",
            "rule": {
                "checks": [
                    {"feature": "clubs", "radius_m": 300, "max_count": 0},
                    {"feature": "bars", "radius_m": 150, "max_count": 3},
                ]
            },
        }
    ]
    feats = [
        {"id": "clubs", "osm": ["amenity=nightclub"]},
        {"id": "bars", "osm": ["amenity=bar"]},
    ]
    return _spec(criteria, features=feats)


def _nodes(count: int, offset_m: float, **tags: str) -> list[dict[str, Any]]:
    # Nodes placed north of the origin, offset in meters
    base = LAT + offset_m / 111_195
    return [
        {"type": "node", "id": 100 + i, "lat": base + i * 1e-6, "lon": LNG, "tags": tags}
        for i in range(count)
    ]


def _venue_transport(clubs: int, bars: int) -> FakeTransport:
    def overpass(request: Any) -> dict[str, Any]:
        if "nightclub" in request.data:
            return {"elements": _nodes(clubs, 200, amenity="nightclub")}
        return {
            "elements": [
                {**node, "id": node["id"] + 1000} for node in _nodes(bars, 100, amenity="bar")
            ]
        }

    return FakeTransport([("interpreter", overpass)])


def test_quiet_when_no_check_fails(tmp_path: Path) -> None:
    spec = _quiet_spec()
    fetcher, _, _ = make_fetcher(tmp_path, _venue_transport(clubs=0, bars=3))

    result = features.measure_distance_away(spec, spec.criteria[0], STREET, "a", fetcher, NOW)

    assert result.value == 0.0
    assert [c["count"] for c in result.detail["checks"]] == [0, 3]


def test_each_failed_check_adds_one(tmp_path: Path) -> None:
    spec = _quiet_spec()
    fetcher, _, _ = make_fetcher(tmp_path, _venue_transport(clubs=1, bars=4))

    result = features.measure_distance_away(spec, spec.criteria[0], HOUSE, "a", fetcher, NOW)

    assert result.value == 2.0
    assert [c["failed"] for c in result.detail["checks"]] == [True, True]


def test_venues_outside_the_radius_do_not_count(tmp_path: Path) -> None:
    spec = _quiet_spec()

    def overpass(request: Any) -> dict[str, Any]:
        return {"elements": _nodes(2, 500, amenity="nightclub")}

    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("interpreter", overpass)]))

    result = features.measure_distance_away(spec, spec.criteria[0], HOUSE, "a", fetcher, NOW)

    assert result.value == 0.0


def test_a_small_radius_check_needs_exact_precision(tmp_path: Path) -> None:
    criteria = [
        {
            "id": "quiet",
            "kind": "distance_away",
            "rule": {"checks": [{"feature": "tram", "radius_m": 20, "max_count": 0}]},
        }
    ]
    spec = _spec(criteria, features=[{"id": "tram", "osm": ["railway=tram"]}])
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([("interpreter", {"elements": []})]))

    result = features.measure_distance_away(spec, spec.criteria[0], STREET, "a", fetcher, NOW)

    assert result.value is None
    assert "house or building" in result.detail["reason"]


def test_coarse_precision_is_unknown_for_wide_checks_too(tmp_path: Path) -> None:
    spec = _quiet_spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))

    result = features.measure_distance_away(spec, spec.criteria[0], AREA, "a", fetcher, NOW)

    assert result.value is None


# Areas


def _area_spec(**area: Any) -> Any:
    polygon = [
        [LAT - 0.01, LNG - 0.01],
        [LAT - 0.01, LNG + 0.01],
        [LAT + 0.01, LNG + 0.01],
        [LAT + 0.01, LNG - 0.01],
    ]
    criteria = [{"id": "inside", "kind": "area", "rule": {"area": "centre", "inside": True}}]
    areas = [{"id": "centre", "source": "n", **({"polygon": polygon} if not area else area)}]
    return _spec(criteria, areas=areas)


def test_point_well_inside_a_polygon(tmp_path: Path) -> None:
    spec = _area_spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))

    result = features.measure_area(spec, spec.criteria[0], STREET, "a", fetcher, NOW)

    assert result.value == 1.0


def test_point_well_outside_a_polygon(tmp_path: Path) -> None:
    spec = _area_spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))
    far = records.Location(LAT + 0.5, LNG, "street", "nominatim")

    result = features.measure_area(spec, spec.criteria[0], far, "a", fetcher, NOW)

    assert result.value == 0.0


def test_near_the_boundary_needs_a_precise_location(tmp_path: Path) -> None:
    spec = _area_spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))
    edge_lat = LAT + 0.01 - 0.0009  # about 100 m inside the northern edge
    precise = records.Location(edge_lat, LNG, "house", "card")
    loose = records.Location(edge_lat, LNG, "street", "nominatim")

    sure = features.measure_area(spec, spec.criteria[0], precise, "a", fetcher, NOW)
    unsure = features.measure_area(spec, spec.criteria[0], loose, "a", fetcher, NOW)

    assert sure.value == 1.0
    assert unsure.value is None
    assert "within 150 m of the boundary" in unsure.detail["reason"]


def test_area_precision_never_decides(tmp_path: Path) -> None:
    spec = _area_spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))

    result = features.measure_area(spec, spec.criteria[0], AREA, "a", fetcher, NOW)

    assert result.value is None


def test_relation_boundary_is_fetched_and_assembled(tmp_path: Path) -> None:
    south = [(LAT - 0.01, LNG - 0.01), (LAT - 0.01, LNG + 0.01)]
    east = [(LAT - 0.01, LNG + 0.01), (LAT + 0.01, LNG + 0.01)]
    north = [(LAT + 0.01, LNG + 0.01), (LAT + 0.01, LNG - 0.01)]
    west = [(LAT + 0.01, LNG - 0.01), (LAT - 0.01, LNG - 0.01)]
    relation = {
        "type": "relation",
        "id": 777,
        "members": [
            {"type": "way", "role": "outer", "geometry": _geom(*part)}
            for part in (south, east, north, west)
        ],
    }
    spec = _area_spec(relation=777)
    transport = FakeTransport([("rel(777)", {"elements": [relation]})])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    result = features.measure_area(spec, spec.criteria[0], STREET, "a", fetcher, NOW)

    assert result.value == 1.0
    assert transport.count("rel(777)") == 1


# Integration with nearby


def test_coarse_locations_make_every_geometry_criterion_unknown(tmp_path: Path) -> None:
    spec = _edge_spec()
    fetcher, _, _ = make_fetcher(tmp_path, FakeTransport([]))

    result = {m.measure: m for m in nearby.measure_location(spec, "a", AREA, fetcher, NOW)}

    assert result["sand"].value is None
    assert "too coarse" in result["sand"].detail["reason"]


def test_hike_counts_use_route_starts_and_are_marked_approximate(tmp_path: Path) -> None:
    criteria = [
        {
            "id": "hikes",
            "kind": "distance_to",
            "label": "Easy hikes",
            "rule": {"feature": "hikes", "mode": "car", "measure": "count", "within_minutes": 30},
            "scoring": {"steps": [{"limit": 2, "class": "good"}, {"limit": 1, "class": "okay"}]},
        }
    ]
    spec = _spec(criteria, features=[{"id": "hikes", "osm": ["route=hiking"]}])
    routes = [
        _route(1, (10.0, 20.0), sac_scale="hiking"),
        _route(2, (10.0, 20.05), sac_scale="hiking"),
        _route(3, (10.0, 20.1), sac_scale="alpine_hiking"),
    ]
    routes_in_reach = {"code": "Ok", "durations": [[0, 600, 3000]]}
    transport = FakeTransport(
        [
            ("rel(around", {"elements": routes}),
            ("osrm", routes_in_reach),
            ("interpreter", {"elements": []}),
        ]
    )
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    result = {m.measure: m for m in nearby.measure_location(spec, "a", HOUSE, fetcher, NOW)}

    # Two easy routes; the one 50 minutes away is outside the 30 minute window
    assert result["hikes"].value == 1.0
    assert result["hikes"].detail["approximate"] is True
