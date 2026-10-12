"""Tests for tiles, walking and cycling graphs, ferries, and driving times."""

from pathlib import Path
from typing import Any

import pytest
from lodging_finder import net, routing
from lodging_finder.routing import Point
from lodging_support import FakeTransport, make_fetcher, street

LAT, LNG = 10.0, 20.0
STEP = 0.0009


def _graph(
    elements: list[dict[str, Any]], mode: str = "foot", kmh: float = 6.0
) -> routing.RouteGraph:
    return routing.build_graph(elements, mode, kmh, (LAT, LNG))


def _point(index: int, name: str = "p") -> Point:
    return Point(LAT + index * STEP, LNG, name)


# Tiles


def test_tile_of_floors_to_the_grid() -> None:
    assert routing.tile_of(10.0, 20.0) == (500, 1000)
    assert routing.tile_of(10.0199, 20.0199) == (500, 1000)
    assert routing.tile_of(-0.001, -0.001) == (-1, -1)


def test_tiles_around_a_point_near_a_corner_cover_the_neighbors() -> None:
    tiles = routing.tiles_around(10.019, 20.019, 500)

    assert set(tiles) == {(500, 1000), (500, 1001), (501, 1000), (501, 1001)}


def test_tiles_around_a_point_inside_one_tile() -> None:
    assert routing.tiles_around(10.01, 20.01, 300) == [(500, 1000)]


def test_way_query_uses_the_tile_box() -> None:
    query = routing.way_query((500, 1000))

    assert "10.00000,20.00000,10.02000,20.02000" in query
    assert "way[route=ferry]" in query


# Allowed ways


@pytest.mark.parametrize(
    ("tags", "rural", "expected"),
    [
        ({"highway": "footway"}, False, True),
        ({"highway": "residential"}, False, True),
        ({"highway": "residential", "foot": "no"}, False, False),
        ({"highway": "motorway"}, False, False),
        ({"highway": "secondary"}, False, False),
        ({"highway": "secondary", "sidewalk": "both"}, False, True),
        ({"highway": "tertiary", "sidewalk:left": "yes"}, False, True),
        ({"highway": "tertiary"}, False, False),
        ({"highway": "tertiary"}, True, True),
        ({"highway": "secondary"}, True, False),
        ({"highway": "cycleway"}, False, False),
        ({"highway": "cycleway", "foot": "designated"}, False, True),
        ({"route": "ferry"}, False, True),
        ({"highway": "path", "access": "no"}, False, False),
        ({"highway": "path", "access": "no", "foot": "yes"}, False, True),
    ],
)
def test_foot_rule(tags: dict[str, str], rural: bool, expected: bool) -> None:
    assert routing.foot_allowed(tags, rural) is expected


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({"highway": "cycleway"}, True),
        ({"highway": "residential"}, True),
        ({"highway": "residential", "bicycle": "no"}, False),
        ({"highway": "steps"}, False),
        ({"highway": "footway"}, False),
        ({"highway": "footway", "bicycle": "designated"}, True),
        ({"highway": "primary"}, False),
        ({"highway": "primary", "cycleway": "lane"}, True),
        ({"highway": "secondary", "cycleway:both": "track"}, True),
        ({"route": "ferry"}, True),
    ],
)
def test_bike_rule(tags: dict[str, str], expected: bool) -> None:
    assert routing.bike_allowed(tags) is expected


def test_rural_areas_are_those_that_map_no_sidewalks() -> None:
    plain = [{"type": "way", "tags": {"highway": "tertiary"}} for _ in range(20)]
    mapped = [
        {"type": "way", "tags": {"highway": "tertiary", "sidewalk": "both"}} for _ in range(20)
    ]

    assert routing.rural_without_sidewalks(plain)
    assert not routing.rural_without_sidewalks(mapped)
    assert not routing.rural_without_sidewalks([])


# Graph times


def test_walk_time_follows_the_pace_over_the_network() -> None:
    elements = street(1, 5, LAT, LNG, {"highway": "footway"})

    minutes = routing.minutes_to_points(_graph(elements), (LAT, LNG), [_point(4)], 30)

    # Four segments of about 100 m at 100 m per minute
    assert minutes[0] == pytest.approx(4.0, abs=0.05)


def test_a_slower_pace_takes_longer() -> None:
    elements = street(1, 5, LAT, LNG, {"highway": "footway"})

    fast = routing.minutes_to_points(_graph(elements, kmh=6.0), (LAT, LNG), [_point(4)], 60)
    slow = routing.minutes_to_points(_graph(elements, kmh=3.0), (LAT, LNG), [_point(4)], 60)

    assert fast[0] is not None
    assert slow[0] == pytest.approx(2 * fast[0], rel=0.01)


def test_snap_distance_is_added_to_the_route() -> None:
    elements = street(1, 5, LAT, LNG, {"highway": "footway"})
    off_street = Point(LAT + 4 * STEP, LNG + 0.0004, "p")

    minutes = routing.minutes_to_points(_graph(elements), (LAT, LNG), [off_street], 30)

    # About 44 m from the street adds about 0.44 minutes
    assert minutes[0] == pytest.approx(4.44, abs=0.1)


def test_unreachable_and_far_points_are_none() -> None:
    connected = street(1, 3, LAT, LNG, {"highway": "footway"})
    island = street(100, 3, LAT + 0.01, LNG, {"highway": "footway"})
    graph = _graph(connected + island)
    far_off_graph = Point(LAT + 0.5, LNG, "far")

    minutes = routing.minutes_to_points(
        graph, (LAT, LNG), [Point(LAT + 0.01, LNG, "island"), far_off_graph, _point(2)], 30
    )

    assert minutes[0] is None
    assert minutes[1] is None
    assert minutes[2] == pytest.approx(2.0, abs=0.05)


def test_points_beyond_the_time_limit_are_none() -> None:
    elements = street(1, 5, LAT, LNG, {"highway": "footway"})

    minutes = routing.minutes_to_points(_graph(elements), (LAT, LNG), [_point(4)], 3)

    assert minutes == [None]


def test_origin_away_from_the_graph_gives_nothing() -> None:
    elements = street(1, 5, LAT + 0.1, LNG, {"highway": "footway"})

    assert routing.minutes_to_points(_graph(elements), (LAT, LNG), [_point(1)], 30) == [None]


def test_a_road_without_a_sidewalk_is_not_walked_but_can_be_cycled() -> None:
    elements = street(1, 5, LAT, LNG, {"highway": "secondary", "cycleway": "lane"})

    walking = routing.minutes_to_points(_graph(elements, "foot"), (LAT, LNG), [_point(4)], 30)
    cycling = routing.minutes_to_points(_graph(elements, "bike", 12.0), (LAT, LNG), [_point(4)], 30)

    assert walking == [None]
    # About 400 m at 200 m per minute
    assert cycling[0] == pytest.approx(2.0, abs=0.05)


def test_quiet_roads_count_where_no_sidewalks_are_mapped() -> None:
    elements = street(1, 5, LAT, LNG, {"highway": "tertiary"})

    minutes = routing.minutes_to_points(_graph(elements), (LAT, LNG), [_point(4)], 30)

    assert minutes[0] == pytest.approx(4.0, abs=0.05)


def test_a_ferry_crossing_adds_its_wait() -> None:
    bank_a = street(1, 2, LAT, LNG, {"highway": "cycleway"})
    ferry = [
        {"type": "way", "id": 900, "nodes": [2, 11], "tags": {"route": "ferry"}},
        {"type": "node", "id": 11, "lat": LAT + 0.0009 + 0.009, "lon": LNG},
    ]
    bank_b = street(11, 2, LAT + 0.0009 + 0.009, LNG, {"highway": "cycleway"})
    # The far bank's first node duplicates node 11, so keep one copy
    elements = [*bank_a, *ferry[:1], *[e for e in bank_b if e["id"] != 11], ferry[1]]
    destination = Point(LAT + 0.0009 + 0.009 + STEP, LNG, "across")

    minutes = routing.minutes_to_points(
        _graph(elements, "bike", 12.0), (LAT, LNG), [destination], 60
    )

    # 100 m on the near bank, 1 km on the ferry at 15 km/h (4 min), a 10 min wait, then 100 m
    assert minutes[0] == pytest.approx(0.5 + 4.0 + 10.0 + 0.5, abs=0.2)


# Fetching tiles and driving


def test_neighbors_share_cached_tiles(tmp_path: Path) -> None:
    elements = street(1, 5, LAT + 0.01, LNG + 0.01, {"highway": "footway"})
    transport = FakeTransport([("interpreter", {"elements": elements})])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    routing.load_graph(fetcher, LAT + 0.01, LNG + 0.01, "foot", 4.8, 300)
    routing.load_graph(fetcher, LAT + 0.0102, LNG + 0.0102, "foot", 4.8, 300)

    assert transport.count("interpreter") == 1


def test_drive_minutes_reads_the_osrm_table(tmp_path: Path) -> None:
    table = {"code": "Ok", "durations": [[0, 300, None, 90]]}
    transport = FakeTransport([("osrm", table)])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    minutes = routing.drive_minutes(fetcher, (LAT, LNG), [_point(1), _point(2), _point(3)])

    assert minutes == [5.0, None, 1.5]
    assert "20.000000,10.000000;20.000000,10.000900" in transport.calls[0].url


def test_drive_minutes_chunks_long_lists(tmp_path: Path) -> None:
    def table(request: net.Request) -> dict[str, Any]:
        count = request.url.count(";")
        return {"code": "Ok", "durations": [[0, *([60] * count)]]}

    transport = FakeTransport([("osrm", table)])
    fetcher, _, _ = make_fetcher(tmp_path, transport)
    points = [Point(LAT + i * 1e-5, LNG, "p") for i in range(150)]

    minutes = routing.drive_minutes(fetcher, (LAT, LNG), points)

    assert len(minutes) == 150
    assert transport.count("osrm") == 2


def test_drive_minutes_rejects_an_osrm_error(tmp_path: Path) -> None:
    transport = FakeTransport([("osrm", {"code": "InvalidQuery"})])
    fetcher, _, _ = make_fetcher(tmp_path, transport)

    with pytest.raises(ValueError, match="InvalidQuery"):
        routing.drive_minutes(fetcher, (LAT, LNG), [_point(1)])
