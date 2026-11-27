"""Walking, cycling, and driving times from OpenStreetMap ways and OSRM.

Walking and cycling graphs are built from ways fetched per map tile, so
neighboring listings share one cached response. Edge weights are seconds at the
spec's pace, with a wait added for each ferry crossing.
"""

import heapq
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from lodging_finder.geo import haversine_m
from lodging_finder.net import Fetcher

TILE_DEGREES = 0.02
SNAP_M = 150.0
FERRY_KMH = 15.0
FERRY_WAIT_MINUTES = 10.0
RURAL_SIDEWALK_FRACTION = 0.05
OSRM_CHUNK = 100
M_PER_DEGREE_LAT = 111_320.0

ALWAYS_FOOT = {
    "footway",
    "path",
    "pedestrian",
    "steps",
    "living_street",
    "residential",
    "service",
    "unclassified",
    "track",
}
SIDEWALK_ROADS = {
    "tertiary",
    "secondary",
    "primary",
    "trunk",
    "tertiary_link",
    "secondary_link",
    "primary_link",
    "trunk_link",
}
QUIET_WHERE_RURAL = {"tertiary", "tertiary_link"}
SIDEWALK_KEYS = ("sidewalk", "sidewalk:left", "sidewalk:right", "sidewalk:both")
SIDEWALK_YES = {"both", "left", "right", "yes", "separate"}
ALWAYS_BIKE = {
    "cycleway",
    "path",
    "track",
    "residential",
    "service",
    "living_street",
    "unclassified",
    "tertiary",
    "tertiary_link",
}
BIKE_WITH_LANE = {"secondary", "secondary_link", "primary", "primary_link", "trunk", "trunk_link"}
CYCLE_TAGS = ("cycleway", "cycleway:left", "cycleway:right", "cycleway:both")
CYCLE_YES = {"lane", "track", "yes", "shared_lane", "share_busway", "opposite_lane"}
DESIGNATED = {"yes", "designated", "permissive"}


@dataclass(frozen=True)
class Point:
    """A named place with coordinates."""

    lat: float
    lng: float
    name: str = ""
    osm: str = ""


Tile = tuple[int, int]


def tile_of(lat: float, lng: float) -> Tile:
    """Return the map tile containing a point."""
    return math.floor(lat / TILE_DEGREES), math.floor(lng / TILE_DEGREES)


def tiles_around(lat: float, lng: float, radius_m: float) -> list[Tile]:
    """Return every tile that intersects a square of ``radius_m`` around a point."""
    dlat = radius_m / M_PER_DEGREE_LAT
    dlng = radius_m / (M_PER_DEGREE_LAT * max(math.cos(math.radians(lat)), 0.01))
    south, west = tile_of(lat - dlat, lng - dlng)
    north, east = tile_of(lat + dlat, lng + dlng)
    return [(row, col) for row in range(south, north + 1) for col in range(west, east + 1)]


def way_query(tile: Tile) -> str:
    """Return the Overpass query for a tile's highways and ferry routes."""
    south = tile[0] * TILE_DEGREES
    west = tile[1] * TILE_DEGREES
    box = f"{south:.5f},{west:.5f},{south + TILE_DEGREES:.5f},{west + TILE_DEGREES:.5f}"
    return (
        f"[out:json][timeout:90];(way[highway]({box});way[route=ferry]({box}););"
        "out body;>;out skel qt;"
    )


def fetch_tile(fetcher: Fetcher, tile: Tile) -> list[dict[str, Any]]:
    """Fetch one tile's ways and nodes, cached for later listings."""
    response = fetcher.service("overpass", data=way_query(tile), kind="ways")
    data = response.json()
    return list(data.get("elements", []))


def _has_sidewalk(tags: Mapping[str, str]) -> bool:
    return any(tags.get(key) in SIDEWALK_YES for key in SIDEWALK_KEYS)


def rural_without_sidewalks(ways: Iterable[Mapping[str, Any]]) -> bool:
    """Return whether the area maps almost no sidewalks along larger roads.

    Where it does, quiet roads count as walkable even without a sidewalk tag.

    Parameters
    ----------
    ways : iterable of mapping
        Overpass way elements with ``tags``.

    Returns
    -------
    bool
        True when larger roads exist and fewer than 5 percent carry a sidewalk tag.
    """
    roads = [
        way.get("tags", {})
        for way in ways
        if way.get("type") == "way" and way.get("tags", {}).get("highway") in SIDEWALK_ROADS
    ]
    if not roads:
        return False
    tagged = sum(1 for tags in roads if _has_sidewalk(tags))
    return tagged / len(roads) < RURAL_SIDEWALK_FRACTION


def foot_allowed(tags: Mapping[str, str], rural: bool) -> bool:
    """Return whether a way can be walked under the sidewalk-or-path rule."""
    highway = tags.get("highway", "")
    if (
        tags.get("foot") == "no"
        or tags.get("access") == "no"
        and tags.get("foot") not in DESIGNATED
    ):
        return False
    if tags.get("route") == "ferry":
        return True
    if highway in ALWAYS_FOOT:
        return True
    if highway == "cycleway":
        return tags.get("foot") in DESIGNATED
    if highway in SIDEWALK_ROADS:
        return _has_sidewalk(tags) or (rural and highway in QUIET_WHERE_RURAL)
    return False


def bike_allowed(tags: Mapping[str, str]) -> bool:
    """Return whether a way is a cycleway or a road open to bikes."""
    highway = tags.get("highway", "")
    if (
        tags.get("bicycle") == "no"
        or tags.get("access") == "no"
        and tags.get("bicycle") not in DESIGNATED
    ):
        return False
    if tags.get("route") == "ferry":
        return True
    if highway in ALWAYS_BIKE:
        return True
    if highway in ("footway", "pedestrian"):
        return tags.get("bicycle") in DESIGNATED
    if highway in BIKE_WITH_LANE:
        return tags.get("bicycle") in DESIGNATED or any(
            tags.get(key) in CYCLE_YES for key in CYCLE_TAGS
        )
    return False


class RouteGraph:
    """A weighted graph of one travel mode with a grid index for snapping."""

    def __init__(
        self,
        elements: Sequence[Mapping[str, Any]],
        mode: str,
        speed_kmh: float,
        origin: tuple[float, float],
    ) -> None:
        self.mode = mode
        self.speed_mps = speed_kmh * 1000 / 3600
        self._lat0, self._lng0 = origin
        self._cos = math.cos(math.radians(origin[0]))
        self.coords: dict[int, tuple[float, float]] = {}
        self.adj: dict[int, list[tuple[int, float]]] = {}
        ways = [element for element in elements if element.get("type") == "way"]
        rural = mode == "foot" and rural_without_sidewalks(ways)
        for element in elements:
            if element.get("type") == "node":
                self.coords[element["id"]] = (element["lat"], element["lon"])
        ferry_mps = FERRY_KMH * 1000 / 3600
        for way in ways:
            tags = way.get("tags", {})
            allowed = foot_allowed(tags, rural) if mode == "foot" else bike_allowed(tags)
            if not allowed:
                continue
            ferry = tags.get("route") == "ferry"
            speed = ferry_mps if ferry else self.speed_mps
            nodes = [node for node in way.get("nodes", []) if node in self.coords]
            for index, (a, b) in enumerate(zip(nodes, nodes[1:], strict=False)):
                meters = haversine_m(*self.coords[a], *self.coords[b])
                seconds = meters / speed
                if ferry and index == 0:
                    seconds += FERRY_WAIT_MINUTES * 60
                self.adj.setdefault(a, []).append((b, seconds))
                self.adj.setdefault(b, []).append((a, seconds))
        self._grid: dict[tuple[int, int], list[int]] = {}
        for node in self.adj:
            self._grid.setdefault(self._cell(*self.coords[node]), []).append(node)

    def _xy(self, lat: float, lng: float) -> tuple[float, float]:
        x = math.radians(lng - self._lng0) * 6_371_000 * self._cos
        y = math.radians(lat - self._lat0) * 6_371_000
        return x, y

    def _cell(self, lat: float, lng: float) -> tuple[int, int]:
        x, y = self._xy(lat, lng)
        return int(x // SNAP_M), int(y // SNAP_M)

    def snap(self, lat: float, lng: float) -> tuple[int, float] | None:
        """Return the nearest graph node within 150 m and its distance in meters."""
        cx, cy = self._cell(lat, lng)
        best: tuple[int, float] | None = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for node in self._grid.get((cx + dx, cy + dy), ()):
                    meters = haversine_m(lat, lng, *self.coords[node])
                    if meters <= SNAP_M and (best is None or meters < best[1]):
                        best = (node, meters)
        return best

    def seconds_from(self, source: int, limit: float) -> dict[int, float]:
        """Run Dijkstra from a node, pruning paths longer than ``limit`` seconds."""
        best = {source: 0.0}
        heap = [(0.0, source)]
        while heap:
            seconds, node = heapq.heappop(heap)
            if seconds > best.get(node, math.inf):
                continue
            for neighbor, weight in self.adj.get(node, ()):
                total = seconds + weight
                if total <= limit and total < best.get(neighbor, math.inf):
                    best[neighbor] = total
                    heapq.heappush(heap, (total, neighbor))
        return best


def build_graph(
    elements: Sequence[Mapping[str, Any]], mode: str, speed_kmh: float, origin: tuple[float, float]
) -> RouteGraph:
    """Build a walking or cycling graph from Overpass elements.

    Parameters
    ----------
    elements : sequence of mapping
        Nodes and ways, as Overpass returns them.
    mode : str
        ``foot`` or ``bike``.
    speed_kmh : float
        Pace from the spec.
    origin : tuple of float
        Latitude and longitude used as the grid's reference point.

    Returns
    -------
    RouteGraph
        The graph for that mode.
    """
    return RouteGraph(elements, mode, speed_kmh, origin)


def load_graph(
    fetcher: Fetcher,
    lat: float,
    lng: float,
    mode: str,
    speed_kmh: float,
    radius_m: float,
) -> RouteGraph:
    """Fetch the tiles around a point and build a graph.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher.
    lat, lng : float
        Center of the area.
    mode : str
        ``foot`` or ``bike``.
    speed_kmh : float
        Pace from the spec.
    radius_m : float
        Radius to cover.

    Returns
    -------
    RouteGraph
        A graph over the union of the covering tiles, so neighbors share fetches.
    """
    merged: dict[tuple[str, int], Mapping[str, Any]] = {}
    for tile in tiles_around(lat, lng, radius_m):
        for element in fetch_tile(fetcher, tile):
            merged[(element["type"], element["id"])] = element
    return build_graph(list(merged.values()), mode, speed_kmh, (lat, lng))


def minutes_to_points(
    graph: RouteGraph,
    origin: tuple[float, float],
    points: Sequence[Point],
    limit_minutes: float,
) -> list[float | None]:
    """Return travel minutes from an origin to each point over the graph.

    Parameters
    ----------
    graph : RouteGraph
        Walking or cycling graph.
    origin : tuple of float
        Latitude and longitude of the listing.
    points : sequence of Point
        Places to reach.
    limit_minutes : float
        Search limit; points beyond it return None.

    Returns
    -------
    list of float or None
        Minutes including the snap distances, None when unreachable, beyond the
        limit, or more than 150 m from the graph.
    """
    start = graph.snap(*origin)
    if start is None:
        return [None] * len(points)
    node, start_m = start
    reach = graph.seconds_from(node, limit_minutes * 60)
    results: list[float | None] = []
    for point in points:
        snapped = graph.snap(point.lat, point.lng)
        if snapped is None or snapped[0] not in reach:
            results.append(None)
            continue
        seconds = reach[snapped[0]] + (start_m + snapped[1]) / graph.speed_mps
        minutes = seconds / 60
        results.append(minutes if minutes <= limit_minutes else None)
    return results


def routed_minutes(
    fetcher: Fetcher,
    mode: str,
    speed_kmh: float,
    origin: tuple[float, float],
    points: Sequence[Point],
) -> list[float | None]:
    """Return walking or cycling minutes from the OSM community routing servers.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher.
    mode : str
        ``foot`` or ``bike``.
    speed_kmh : float
        Pace from the spec. The route length is divided by it, so results match
        the graph's pace rather than the server's own profile speed.
    origin : tuple of float
        Latitude and longitude of the listing.
    points : sequence of Point
        Destinations, sent in chunks of 100.

    Returns
    -------
    list of float or None
        Minutes along the routed path, None where no route was found.
    """
    minutes: list[float | None] = []
    meters_per_minute = speed_kmh * 1000 / 60
    for start in range(0, len(points), OSRM_CHUNK):
        chunk = points[start : start + OSRM_CHUNK]
        coords = ";".join(
            [f"{origin[1]:.6f},{origin[0]:.6f}", *(f"{p.lng:.6f},{p.lat:.6f}" for p in chunk)]
        )
        response = fetcher.service(
            f"routed-{mode}",
            path=f"/table/v1/driving/{coords}",
            params={"sources": 0, "annotations": "distance"},
            kind="osrm",
        )
        data = response.json()
        if data.get("code") != "Ok":
            raise ValueError(f"Routing server returned {data.get('code')!r}")
        minutes.extend(
            None if value is None else value / meters_per_minute
            for value in data["distances"][0][1:]
        )
    return minutes


def drive_minutes(
    fetcher: Fetcher, origin: tuple[float, float], points: Sequence[Point]
) -> list[float | None]:
    """Return OSRM driving minutes from an origin to each point.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher.
    origin : tuple of float
        Latitude and longitude of the listing.
    points : sequence of Point
        Destinations, sent in chunks of 100.

    Returns
    -------
    list of float or None
        Minutes by road, None where OSRM found no route.
    """
    minutes: list[float | None] = []
    for start in range(0, len(points), OSRM_CHUNK):
        chunk = points[start : start + OSRM_CHUNK]
        coords = ";".join(
            [f"{origin[1]:.6f},{origin[0]:.6f}", *(f"{p.lng:.6f},{p.lat:.6f}" for p in chunk)]
        )
        response = fetcher.service(
            "osrm", path=f"/table/v1/driving/{coords}", params={"sources": 0}
        )
        data = response.json()
        if data.get("code") != "Ok":
            raise ValueError(f"OSRM returned {data.get('code')!r}")
        minutes.extend(None if value is None else value / 60 for value in data["durations"][0][1:])
    return minutes
