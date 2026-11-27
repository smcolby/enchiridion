"""Geometry measures: distance to an edge, features within a radius, areas, and routes.

Measures that depend on an exact position return unknown unless the location's
precision is house or building: road crossings, fronting a road, closeness to an
area boundary, and distance to sand or any other mapped edge. Wider checks
accept street-level precision.
"""

import datetime as dt
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from lodging_finder import routing
from lodging_finder.geo import EARTH_RADIUS_M, haversine_m
from lodging_finder.net import Fetcher
from lodging_finder.records import Location, Measurement
from lodging_finder.routing import Point, RouteGraph
from lodging_finder.spec import Criterion, Feature, Spec

LatLng = tuple[float, float]

PUBLIC_ROADS = (
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "living_street",
    "road",
)
EXACT_PRECISIONS = ("house", "building")
LOOSE_PRECISIONS = ("house", "building", "street")
EXACT_RADIUS_M = 100.0
BOUNDARY_MARGIN_M = {"house": 25.0, "building": 25.0, "street": 150.0}
DETOUR_FACTOR = 1.3
EDGE_SEARCH_FACTOR = 2.0
MIN_RADIUS_M = 300.0
ROUTE_GRADES = {
    "hiking": "easy",
    "mountain_hiking": "moderate",
    "demanding_mountain_hiking": "hard",
    "alpine_hiking": "hard",
    "demanding_alpine_hiking": "hard",
    "difficult_alpine_hiking": "hard",
}
_GRADE_ORDER = {"easy": 0, "moderate": 1, "hard": 2}


@dataclass(frozen=True)
class Shape:
    """A mapped point, line, or ring with its OpenStreetMap id and tags."""

    osm: str
    points: tuple[LatLng, ...]
    tags: Mapping[str, str]


def _xy(origin: LatLng, point: LatLng) -> tuple[float, float]:
    x = math.radians(point[1] - origin[1]) * EARTH_RADIUS_M * math.cos(math.radians(origin[0]))
    y = math.radians(point[0] - origin[0]) * EARTH_RADIUS_M
    return x, y


def _latlng(origin: LatLng, x: float, y: float) -> LatLng:
    lat = origin[0] + math.degrees(y / EARTH_RADIUS_M)
    lng = origin[1] + math.degrees(x / (EARTH_RADIUS_M * math.cos(math.radians(origin[0]))))
    return lat, lng


def _closest_on_segment(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> tuple[float, float]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length_sq = dx * dx + dy * dy
    if length_sq == 0:
        return a
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length_sq))
    return a[0] + t * dx, a[1] + t * dy


def shapes_from_elements(elements: Sequence[Mapping[str, Any]]) -> list[Shape]:
    """Turn Overpass ``out geom`` elements into shapes.

    Parameters
    ----------
    elements : sequence of mapping
        Nodes, ways with ``geometry``, and relations whose members carry
        ``geometry``.

    Returns
    -------
    list of Shape
        One shape per node and way, and one per way member of a relation, all
        sharing the relation's id so counts treat the relation as one feature.
    """
    shapes: list[Shape] = []
    for element in elements:
        kind, ident = element.get("type"), element.get("id")
        tags = element.get("tags", {})
        if kind == "node" and "lat" in element:
            shapes.append(Shape(f"node/{ident}", ((element["lat"], element["lon"]),), tags))
        elif kind == "way" and element.get("geometry"):
            points = tuple((p["lat"], p["lon"]) for p in element["geometry"])
            shapes.append(Shape(f"way/{ident}", points, tags))
        elif kind == "relation":
            for member in element.get("members", []):
                if member.get("geometry"):
                    points = tuple((p["lat"], p["lon"]) for p in member["geometry"])
                    shapes.append(Shape(f"relation/{ident}", points, tags))
    return shapes


def nearest_on_shape(origin: LatLng, shape: Shape) -> tuple[float, LatLng]:
    """Return the distance in meters to a shape and the nearest point on it."""
    if len(shape.points) == 1:
        point = shape.points[0]
        return haversine_m(*origin, *point), point
    projected = [_xy(origin, point) for point in shape.points]
    best = (math.inf, projected[0])
    for a, b in zip(projected, projected[1:], strict=False):
        near = _closest_on_segment((0.0, 0.0), a, b)
        distance = math.hypot(near[0], near[1])
        if distance < best[0]:
            best = (distance, near)
    return best[0], _latlng(origin, *best[1])


def nearest_shape(origin: LatLng, shapes: Sequence[Shape]) -> tuple[float, LatLng, Shape] | None:
    """Return the closest shape with its distance and nearest point, or None."""
    best: tuple[float, LatLng, Shape] | None = None
    for shape in shapes:
        distance, point = nearest_on_shape(origin, shape)
        if best is None or distance < best[0]:
            best = (distance, point, shape)
    return best


def _segments_cross(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> bool:
    def orient(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    d1, d2 = orient(p1, p2, q1), orient(p1, p2, q2)
    d3, d4 = orient(q1, q2, p1), orient(q1, q2, p2)
    return d1 * d2 < 0 and d3 * d4 < 0


def shapes_crossing(origin: LatLng, target: LatLng, shapes: Sequence[Shape]) -> list[Shape]:
    """Return the shapes whose lines cross the straight line from origin to target."""
    a, b = (0.0, 0.0), _xy(origin, target)
    crossing = []
    for shape in shapes:
        points = [_xy(origin, point) for point in shape.points]
        if any(_segments_cross(a, b, p, q) for p, q in zip(points, points[1:], strict=False)):
            crossing.append(shape)
    return crossing


def assemble_rings(ways: Sequence[Sequence[LatLng]]) -> list[list[LatLng]]:
    """Join way segments end to end into closed rings.

    Parameters
    ----------
    ways : sequence of sequence of tuple
        Polylines that together outline a boundary, in any order and direction.

    Returns
    -------
    list of list of tuple
        Rings, each closed by repeating its first point. A chain that does not
        close is closed with a straight edge.
    """
    pending = [list(way) for way in ways if len(way) > 1]
    rings: list[list[LatLng]] = []
    while pending:
        ring = pending.pop(0)
        extended = True
        while extended and ring[0] != ring[-1]:
            extended = False
            for index, way in enumerate(pending):
                if way[0] == ring[-1]:
                    ring.extend(way[1:])
                elif way[-1] == ring[-1]:
                    ring.extend(reversed(way[:-1]))
                else:
                    continue
                pending.pop(index)
                extended = True
                break
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        rings.append(ring)
    return rings


def point_in_rings(point: LatLng, rings: Sequence[Sequence[LatLng]]) -> bool:
    """Return whether a point lies inside the rings, by the even-odd rule."""
    inside = False
    for ring in rings:
        for a, b in zip(ring, ring[1:], strict=False):
            if (a[0] > point[0]) != (b[0] > point[0]):
                cross = a[1] + (point[0] - a[0]) / (b[0] - a[0]) * (b[1] - a[1])
                if point[1] < cross:
                    inside = not inside
    return inside


def boundary_distance_m(point: LatLng, rings: Sequence[Sequence[LatLng]]) -> float:
    """Return the distance in meters from a point to the nearest ring edge."""
    best = math.inf
    for ring in rings:
        distance, _ = nearest_on_shape(point, Shape("ring", tuple(ring), {}))
        best = min(best, distance)
    return best


def tag_selector(tags: Sequence[str]) -> list[tuple[str, str]]:
    """Split ``key=value`` strings into pairs."""
    pairs = []
    for tag in tags:
        key, _, value = tag.partition("=")
        pairs.append((key, value))
    return pairs


def geometry_query(tags: Sequence[str], lat: float, lng: float, radius_m: float) -> str:
    """Return the Overpass query for features with geometry around a point."""
    around = f"(around:{radius_m:.0f},{lat:.6f},{lng:.6f})"
    clauses = "".join(f'nwr{around}["{key}"="{value}"];' for key, value in tag_selector(tags))
    return f"[out:json][timeout:60];({clauses});out geom;"


def roads_query(lat: float, lng: float, radius_m: float) -> str:
    """Return the Overpass query for public roads around a point."""
    around = f"(around:{radius_m:.0f},{lat:.6f},{lng:.6f})"
    highways = "|".join(PUBLIC_ROADS)
    return f'[out:json][timeout:60];way{around}[highway~"^({highways})$"];out geom;'


def fetch_shapes(
    fetcher: Fetcher, tags: Sequence[str], lat: float, lng: float, radius_m: float
) -> list[Shape]:
    """Fetch mapped features with geometry around a point."""
    data = fetcher.service(
        "overpass", data=geometry_query(tags, lat, lng, radius_m), kind="overpass"
    ).json()
    return shapes_from_elements(data.get("elements", []))


def fetch_relation_rings(fetcher: Fetcher, relation_id: int) -> list[list[LatLng]]:
    """Fetch an OpenStreetMap relation's boundary as closed rings."""
    query = f"[out:json][timeout:90];rel({relation_id});out geom;"
    data = fetcher.service("overpass", data=query, kind="overpass").json()
    ways = [
        [(p["lat"], p["lon"]) for p in member["geometry"]]
        for element in data.get("elements", [])
        for member in element.get("members", [])
        if member.get("type") == "way" and member.get("geometry")
    ]
    return assemble_rings(ways)


def route_starts(
    fetcher: Fetcher, feature: Feature, lat: float, lng: float, radius_m: float
) -> list[Point]:
    """Return the start points of mapped routes of at most the feature's grade.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher.
    feature : Feature
        A route feature with a ``grade`` of ``easy``, ``moderate`` or ``any``.
    lat, lng : float
        Center of the search.
    radius_m : float
        Search radius.

    Returns
    -------
    list of Point
        One point per route, at the first coordinate of its first way. Routes
        with no ``sac_scale`` are kept and count as easy, so counts are approximate.
    """
    around = f"(around:{radius_m:.0f},{lat:.6f},{lng:.6f})"
    clauses = "".join(
        f'rel{around}["{key}"="{value}"];' for key, value in tag_selector(feature.osm)
    )
    data = fetcher.service(
        "overpass", data=f"[out:json][timeout:90];({clauses});out geom;", kind="overpass"
    ).json()
    limit = feature.grade or "easy"
    starts: list[Point] = []
    for element in data.get("elements", []):
        tags = element.get("tags", {})
        grade = ROUTE_GRADES.get(tags.get("sac_scale", ""), "easy")
        if limit != "any" and _GRADE_ORDER[grade] > _GRADE_ORDER[limit]:
            continue
        start = None
        for member in element.get("members", []):
            geometry = member.get("geometry")
            if geometry:
                start = (geometry[0]["lat"], geometry[0]["lon"])
                break
            if member.get("type") == "node" and "lat" in member:
                start = (member["lat"], member["lon"])
                break
        if start is not None:
            name = tags.get("name") or tags.get("ref") or ""
            starts.append(Point(start[0], start[1], name, f"relation/{element['id']}"))
    return starts


def edge_criteria(spec: Spec) -> list[Criterion]:
    """Return distance-to criteria that measure to the nearest mapped edge."""
    return [
        criterion
        for criterion in spec.criteria
        if criterion.kind == "distance_to" and criterion.rule.get("measure") == "edge"
    ]


def geometry_criteria(spec: Spec) -> list[Criterion]:
    """Return every criterion measured here: edge distances, counts, and areas."""
    return [
        criterion
        for criterion in spec.criteria
        if criterion.kind in ("distance_away", "area") or criterion in edge_criteria(spec)
    ]


def _unknown(
    slug: str, criterion: Criterion, location: Location, now: dt.datetime, reason: str
) -> Measurement:
    unit = "count" if criterion.kind == "distance_away" else "minutes"
    if criterion.kind == "area":
        unit = "level"
    detail = {"lat": location.lat, "lng": location.lng, "reason": reason}
    return Measurement(slug, criterion.id, None, unit, "features", location.precision, now, detail)


def unknown_measurements(
    spec: Spec, slug: str, location: Location, now: dt.datetime, reason: str
) -> list[Measurement]:
    """Return unknown results for every geometry criterion, with the reason."""
    return [
        _unknown(slug, criterion, location, now, reason) for criterion in geometry_criteria(spec)
    ]


def _walking_minutes(
    graph: RouteGraph | None, origin: LatLng, target: LatLng, straight_m: float, kmh: float
) -> tuple[float | None, bool]:
    """Return minutes to a target, estimated from the straight line when it is off the graph."""
    if graph is not None:
        routed = routing.minutes_to_points(graph, origin, [Point(*target)], 120)[0]
        if routed is not None:
            return routed, False
    return straight_m * DETOUR_FACTOR / (kmh * 1000 / 60), True


def measure_edge(
    spec: Spec,
    criterion: Criterion,
    location: Location,
    slug: str,
    fetcher: Fetcher,
    graphs: Mapping[str, RouteGraph],
    now: dt.datetime,
) -> Measurement:
    """Measure the time to the nearest edge of a mapped feature, and roads in between.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    criterion : Criterion
        A distance-to criterion whose rule has ``measure: edge``.
    location : Location
        Listing coordinates. Anything but house or building precision gives
        unknown, because the answer depends on exact position.
    slug : str
        The listing.
    fetcher : Fetcher
        Cached fetcher.
    graphs : mapping
        Walking and cycling graphs by mode.
    now : datetime
        Computation time, with a time zone.

    Returns
    -------
    Measurement
        ``value`` is minutes to the nearest edge point by the rule's mode, routed
        when the point is on the graph and estimated from the straight line
        otherwise. ``detail`` holds the straight distance, the roads crossed on
        the way, and whether the time was estimated.
    """
    if location.precision not in EXACT_PRECISIONS:
        reason = (
            f"location precision is {location.precision}; an edge distance needs house or building"
        )
        return _unknown(slug, criterion, location, now, reason)

    origin = (location.lat, location.lng)
    mode = str(criterion.rule.get("mode", "foot"))
    feature = spec.features[str(criterion.rule["feature"])]
    reach = float(criterion.rule.get("max_minutes") or feature.minutes.get(mode, 15))
    pace = spec.travel.bike_kmh if mode == "bike" else spec.travel.walk_kmh
    radius = max(reach * EDGE_SEARCH_FACTOR * pace * 1000 / 60, MIN_RADIUS_M)
    shapes = fetch_shapes(fetcher, feature.osm, *origin, radius)
    found = nearest_shape(origin, shapes)
    detail: dict[str, Any] = {"lat": location.lat, "lng": location.lng, "shapes": len(shapes)}
    if found is None:
        detail["reason"] = "no mapped feature within the search radius"
        detail["searched_m"] = round(radius)
        return Measurement(
            slug, criterion.id, None, "minutes", "features", location.precision, now, detail
        )

    straight_m, target, shape = found
    minutes, estimated = _walking_minutes(graphs.get(mode), origin, target, straight_m, pace)
    roads = fetch_shapes_roads(fetcher, origin, target, straight_m)
    detail.update(
        {
            "straight_m": round(straight_m),
            "estimated": estimated,
            "nearest_osm": shape.osm,
            "roads_crossed": len(roads),
            "road_names": sorted(
                {r.tags.get("name") or r.tags.get("ref") or "unnamed" for r in roads}
            ),
        }
    )
    return Measurement(
        slug, criterion.id, minutes, "minutes", "features", location.precision, now, detail
    )


def fetch_shapes_roads(
    fetcher: Fetcher, origin: LatLng, target: LatLng, straight_m: float
) -> list[Shape]:
    """Return public roads that cross the straight line from origin to target."""
    midpoint = ((origin[0] + target[0]) / 2, (origin[1] + target[1]) / 2)
    radius = straight_m / 2 + 60
    data = fetcher.service("overpass", data=roads_query(*midpoint, radius), kind="overpass").json()
    roads = shapes_from_elements(data.get("elements", []))
    return shapes_crossing(origin, target, roads)


def measure_distance_away(
    spec: Spec,
    criterion: Criterion,
    location: Location,
    slug: str,
    fetcher: Fetcher,
    now: dt.datetime,
) -> Measurement:
    """Count the checks a listing fails for a distance-away criterion.

    Parameters
    ----------
    spec : Spec
        The trip spec, for feature definitions.
    criterion : Criterion
        A ``distance_away`` criterion with a list of checks.
    location : Location
        Listing coordinates. A check with a radius under 100 m needs house or
        building precision; wider checks accept street-level precision.
    slug : str
        The listing.
    fetcher : Fetcher
        Cached fetcher.
    now : datetime
        Computation time, with a time zone.

    Returns
    -------
    Measurement
        ``value`` is the number of failed checks, 0 when the place is quiet by
        every check. ``detail["checks"]`` gives each check's count.
    """
    checks = list(criterion.rule.get("checks") or [])
    needs_exact = any(float(check["radius_m"]) < EXACT_RADIUS_M for check in checks)
    allowed = EXACT_PRECISIONS if needs_exact else LOOSE_PRECISIONS
    if location.precision not in allowed:
        reason = (
            f"location precision is {location.precision}; this check needs {' or '.join(allowed)}"
        )
        return _unknown(slug, criterion, location, now, reason)

    origin = (location.lat, location.lng)
    results = []
    failed = 0
    for check in checks:
        feature = spec.features[str(check["feature"])]
        radius = float(check["radius_m"])
        shapes = fetch_shapes(fetcher, feature.osm, *origin, radius + 50)
        within = {shape.osm for shape in shapes if nearest_on_shape(origin, shape)[0] <= radius}
        limit = int(check.get("max_count", 0))
        broke = len(within) > limit
        failed += int(broke)
        results.append(
            {
                "feature": feature.id,
                "radius_m": radius,
                "count": len(within),
                "max_count": limit,
                "failed": broke,
            }
        )
    detail = {"lat": location.lat, "lng": location.lng, "checks": results}
    return Measurement(
        slug, criterion.id, float(failed), "count", "features", location.precision, now, detail
    )


def measure_area(
    spec: Spec,
    criterion: Criterion,
    location: Location,
    slug: str,
    fetcher: Fetcher,
    now: dt.datetime,
) -> Measurement:
    """Decide whether a listing lies inside a mapped area.

    Parameters
    ----------
    spec : Spec
        The trip spec, with the area's relation id or polygon.
    criterion : Criterion
        An ``area`` criterion.
    location : Location
        Listing coordinates. Near the boundary the result is unknown unless the
        precision is house or building; area-level precision never decides.
    slug : str
        The listing.
    fetcher : Fetcher
        Cached fetcher.
    now : datetime
        Computation time, with a time zone.

    Returns
    -------
    Measurement
        ``value`` is 1 inside, 0 outside, and None when position cannot decide.
    """
    if location.precision not in LOOSE_PRECISIONS:
        reason = f"location precision is {location.precision}; an area check needs street or better"
        return _unknown(slug, criterion, location, now, reason)
    area = spec.areas[str(criterion.rule["area"])]
    if area.relation is not None:
        rings = fetch_relation_rings(fetcher, area.relation)
    else:
        rings = assemble_rings([list(area.polygon) + [area.polygon[0]]])
    if not rings:
        return _unknown(slug, criterion, location, now, f"no boundary found for {area.label}")

    point = (location.lat, location.lng)
    margin = BOUNDARY_MARGIN_M[location.precision]
    distance = boundary_distance_m(point, rings)
    detail: dict[str, Any] = {
        "lat": location.lat,
        "lng": location.lng,
        "boundary_m": round(distance),
        "area": area.id,
    }
    if distance < margin:
        detail["reason"] = (
            f"within {margin:.0f} m of the boundary at {location.precision} precision"
        )
        return Measurement(
            slug, criterion.id, None, "level", "features", location.precision, now, detail
        )
    inside = point_in_rings(point, rings)
    return Measurement(
        slug,
        criterion.id,
        1.0 if inside else 0.0,
        "level",
        "features",
        location.precision,
        now,
        detail,
    )


def measure_geometry(
    spec: Spec,
    slug: str,
    location: Location,
    fetcher: Fetcher,
    now: dt.datetime,
    graphs: Mapping[str, RouteGraph],
) -> list[Measurement]:
    """Take every geometry measurement the spec asks for.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    slug : str
        The listing.
    location : Location
        Listing coordinates with precision.
    fetcher : Fetcher
        Cached fetcher.
    now : datetime
        Computation time, with a time zone.
    graphs : mapping
        Walking and cycling graphs by mode, used to route to edge points.

    Returns
    -------
    list of Measurement
        One per edge-distance, distance-away, and area criterion.
    """
    edges = {criterion.id for criterion in edge_criteria(spec)}
    results: list[Measurement] = []
    for criterion in geometry_criteria(spec):
        if criterion.id in edges:
            results.append(measure_edge(spec, criterion, location, slug, fetcher, graphs, now))
        elif criterion.kind == "distance_away":
            results.append(measure_distance_away(spec, criterion, location, slug, fetcher, now))
        else:
            results.append(measure_area(spec, criterion, location, slug, fetcher, now))
    return results
