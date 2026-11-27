"""Nearest public transport stops by kind, with walking times and the lines served.

Stops and lines come from OpenStreetMap stop nodes and route relations. The
grade goes by the best kind within reach, with rail above buses. OpenStreetMap
does not record how often a line runs, so the grade says nothing about service
frequency; verification checks timetables for the top picks.
"""

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from lodging_finder import routing
from lodging_finder.net import Fetcher
from lodging_finder.records import Location, Measurement
from lodging_finder.routing import Point, RouteGraph

KINDS = ("train", "metro", "tram", "bus", "ferry")
RAIL = ("train", "metro", "tram")
GOOD_MINUTES = 5.0
OKAY_MINUTES = 10.0
REACH_MINUTES = 15.0
WALK_REACH_FACTOR = 1.5
_ROUTE_KIND = {
    "train": "train",
    "subway": "metro",
    "light_rail": "metro",
    "tram": "tram",
    "bus": "bus",
    "trolleybus": "bus",
    "ferry": "ferry",
}
_KIND_LABEL = {"train": "Train", "metro": "Metro", "tram": "Tram", "bus": "Bus", "ferry": "Ferry"}


@dataclass(frozen=True)
class Stop:
    """A stop of one kind with the lines that serve it."""

    kind: str
    name: str
    lat: float
    lng: float
    lines: tuple[str, ...] = ()


def stops_query(lat: float, lng: float, radius_m: float) -> str:
    """Return the Overpass query for stops and the relations that serve them."""
    around = f"(around:{radius_m:.0f},{lat:.6f},{lng:.6f})"
    return (
        "[out:json][timeout:60];("
        f'node{around}[railway~"^(station|halt|tram_stop)$"];'
        f"node{around}[highway=bus_stop];"
        f"node{around}[amenity=ferry_terminal];"
        ")->.stops;.stops out body;"
        '(rel(bn.stops)[route~"^(train|subway|light_rail|tram|bus|trolleybus|ferry)$"];);'
        "out body;"
    )


def stop_kind(tags: Mapping[str, str]) -> str | None:
    """Return a stop node's transit kind from its tags, or None when unrecognized."""
    railway = tags.get("railway")
    if railway == "tram_stop":
        return "tram"
    if railway in ("station", "halt"):
        if tags.get("station") in ("subway", "light_rail") or tags.get("subway") == "yes":
            return "metro"
        return "train"
    if tags.get("highway") == "bus_stop":
        return "bus"
    if tags.get("amenity") == "ferry_terminal":
        return "ferry"
    return None


def parse_stops(elements: Sequence[Mapping[str, Any]]) -> list[Stop]:
    """Turn Overpass elements into stops with their lines.

    Parameters
    ----------
    elements : sequence of mapping
        Stop nodes and route relations.

    Returns
    -------
    list of Stop
        Stops of known kinds. Lines come from route relations that list the
        node as a member, labeled by ``ref`` or ``name``.
    """
    lines_by_node: dict[int, set[str]] = {}
    for element in elements:
        if element.get("type") != "relation":
            continue
        tags = element.get("tags", {})
        label = tags.get("ref") or tags.get("name")
        if not label or tags.get("route") not in _ROUTE_KIND:
            continue
        for member in element.get("members", []):
            if member.get("type") == "node":
                lines_by_node.setdefault(member["ref"], set()).add(str(label))
    stops = []
    for element in elements:
        if element.get("type") != "node":
            continue
        tags = element.get("tags", {})
        kind = stop_kind(tags)
        if kind is None:
            continue
        stops.append(
            Stop(
                kind,
                tags.get("name", ""),
                element["lat"],
                element["lon"],
                tuple(sorted(lines_by_node.get(element["id"], ()))),
            )
        )
    return stops


def grade(minutes_by_kind: Mapping[str, float | None]) -> str:
    """Grade transit access from the walking minutes to the nearest stop of each kind.

    Parameters
    ----------
    minutes_by_kind : mapping
        Kind to walking minutes, None when no stop was reached.

    Returns
    -------
    str
        ``good`` with a rail stop within 5 minutes, ``okay`` with rail within 10,
        ``poor`` with rail within 15 or only a bus or ferry within 15, and
        ``bad`` with nothing within 15 minutes.
    """
    rail = [m for kind in RAIL if (m := minutes_by_kind.get(kind)) is not None]
    other = [m for kind in ("bus", "ferry") if (m := minutes_by_kind.get(kind)) is not None]
    nearest_rail = min(rail, default=None)
    nearest_other = min(other, default=None)
    if nearest_rail is not None and nearest_rail <= GOOD_MINUTES:
        return "good"
    if nearest_rail is not None and nearest_rail <= OKAY_MINUTES:
        return "okay"
    if nearest_rail is not None and nearest_rail <= REACH_MINUTES:
        return "poor"
    if nearest_other is not None and nearest_other <= REACH_MINUTES:
        return "poor"
    return "bad"


def _summary(nearest: Mapping[str, dict[str, Any]]) -> str:
    parts = []
    for kind in KINDS:
        found = nearest.get(kind)
        if found is None:
            continue
        lines = f" (lines {', '.join(found['lines'])})" if found["lines"] else ""
        parts.append(f"{_KIND_LABEL[kind]} {found['minutes']:g} min{lines}")
    return "; ".join(parts) if parts else "no stop within reach"


def measure_transit(
    slug: str,
    location: Location,
    fetcher: Fetcher,
    graph: RouteGraph,
    now: dt.datetime,
    walk_kmh: float,
) -> Measurement:
    """Measure transit access for one location.

    Parameters
    ----------
    slug : str
        The listing.
    location : Location
        Coordinates with precision.
    fetcher : Fetcher
        Cached fetcher.
    graph : RouteGraph
        Walking graph around the location.
    now : datetime
        Computation time, with a time zone.
    walk_kmh : float
        Walking pace from the spec, used to size the search radius.

    Returns
    -------
    Measurement
        ``value`` is the walking minutes to the nearest stop of any kind. The
        ``detail`` holds ``class``, a ``summary`` line, and ``stops`` by kind
        with name, minutes, and lines.
    """
    origin = (location.lat, location.lng)
    radius = REACH_MINUTES * WALK_REACH_FACTOR * walk_kmh * 1000 / 60
    data = fetcher.service("overpass", data=stops_query(*origin, radius), kind="overpass").json()
    stops = parse_stops(data.get("elements", []))
    points = [Point(stop.lat, stop.lng, stop.name) for stop in stops]
    times = routing.minutes_to_points(graph, origin, points, REACH_MINUTES * WALK_REACH_FACTOR)

    nearest: dict[str, dict[str, Any]] = {}
    for stop, minutes in zip(stops, times, strict=True):
        if minutes is None:
            continue
        current = nearest.get(stop.kind)
        if current is None or minutes < current["minutes"]:
            nearest[stop.kind] = {
                "name": stop.name,
                "minutes": round(minutes, 1),
                "lines": list(stop.lines),
            }
    minutes_by_kind = {kind: found["minutes"] for kind, found in nearest.items()}
    values = [found["minutes"] for found in nearest.values()]
    detail = {
        "lat": location.lat,
        "lng": location.lng,
        "class": grade(minutes_by_kind),
        "summary": _summary(nearest),
        "stops": nearest,
    }
    return Measurement(
        slug,
        "transit",
        min(values, default=None),
        "minutes",
        "transit",
        location.precision,
        now,
        detail,
    )
