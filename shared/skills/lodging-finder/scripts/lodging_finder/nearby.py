"""Measure features near each listing: food, groceries, and spec categories.

Places come from OpenStreetMap through Overpass. Times come from the walking and
cycling graphs and from OSRM. Each place's time is stored, earlier results are
kept, and only listings with no result for their current coordinates are
measured again.
"""

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lodging_finder import features, routing, transit
from lodging_finder.geo import haversine_m
from lodging_finder.locking import atomic_write, file_lock
from lodging_finder.merge import Property
from lodging_finder.net import Fetcher, HostUnresolvable, NetError
from lodging_finder.records import (
    PRECISIONS,
    Listing,
    Location,
    Measurement,
    measurement_to_dict,
    parse_measurement,
    read_json,
)
from lodging_finder.routing import Point, RouteGraph
from lodging_finder.spec import Feature, Spec

# Coordinates at these precisions are exact enough to measure from
MEASURABLE_PRECISIONS = ("house", "building", "street")
MAX_RADIUS_M = 25_000.0
CAR_M_PER_MINUTE = 1_000.0
SEARCH_FACTOR = 2.0
OSRM_CANDIDATES = 25
ROUTED_MODES = ("foot", "bike")
PLACE_DETAIL_LIMIT = 5


@dataclass(frozen=True)
class MeasureSpec:
    """One measurement to take for each listing."""

    name: str
    feature: str
    modes: tuple[str, ...]
    kind: str
    limits: Mapping[str, float]
    within: float | None = None


@dataclass
class NearbyReport:
    """Which properties were measured, kept, or could not be located."""

    scored: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    unlocated: list[str] = field(default_factory=list)


def plan_measures(spec: Spec) -> list[MeasureSpec]:
    """List the measurements the spec asks for.

    Parameters
    ----------
    spec : Spec
        The trip spec.

    Returns
    -------
    list of MeasureSpec
        Restaurants and groceries when their factors are on, then one entry
        per distance-to criterion that routing can answer. A transit-mode
        criterion is left out because transit routing is not supported.
    """
    plans: list[MeasureSpec] = []
    for name in ("restaurants", "groceries"):
        if not spec.factors[name].enabled:
            continue
        minutes = spec.features[name].minutes
        modes = tuple(mode for mode in ("foot", "bike", "car") if mode in minutes)
        plans.append(MeasureSpec(name, name, modes, "food", {m: minutes[m] for m in modes}))
    for criterion in spec.criteria:
        if criterion.kind != "distance_to":
            continue
        rule = criterion.rule
        mode = str(rule.get("mode"))
        if mode not in ("foot", "bike", "car"):
            continue
        measure = str(rule.get("measure", "nearest"))
        if measure == "edge":
            continue
        feature = spec.features[str(rule["feature"])]
        within = rule.get("within_minutes")
        reach = float(within or rule.get("max_minutes") or feature.minutes.get(mode, 30))
        if criterion.scoring and criterion.scoring.steps and measure == "nearest":
            reach = max(reach, max(step.limit for step in criterion.scoring.steps))
        if criterion.scoring and criterion.scoring.linear:
            reach = max(reach, max(criterion.scoring.linear))
        plans.append(
            MeasureSpec(
                criterion.id,
                feature.id,
                (mode,),
                measure,
                {mode: reach},
                float(within) if within is not None else None,
            )
        )
    return plans


def search_radius_m(plans: Sequence[MeasureSpec], spec: Spec) -> dict[str, float]:
    """Return the search radius per feature, from the farthest threshold any plan needs.

    Parameters
    ----------
    plans : sequence of MeasureSpec
        Measurements to take.
    spec : Spec
        The trip spec, for paces.

    Returns
    -------
    dict
        Feature id to radius in meters, capped at 25 km.
    """
    speeds = {
        "foot": spec.travel.walk_kmh * 1000 / 60,
        "bike": spec.travel.bike_kmh * 1000 / 60,
        "car": CAR_M_PER_MINUTE,
    }
    radius: dict[str, float] = {}
    for plan in plans:
        for mode, minutes in plan.limits.items():
            meters = minutes * SEARCH_FACTOR * speeds[mode]
            radius[plan.feature] = min(max(radius.get(plan.feature, 0.0), meters), MAX_RADIUS_M)
    return radius


def places_query(feature: Feature, lat: float, lng: float, radius_m: float) -> str:
    """Return the Overpass query for a feature's places around a point."""
    around = f"(around:{radius_m:.0f},{lat:.6f},{lng:.6f})"
    clauses = []
    for tag in feature.osm:
        key, _, value = tag.partition("=")
        clauses.append(f'nwr{around}["{key}"="{value}"];')
    return f"[out:json][timeout:60];({''.join(clauses)});out center tags;"


def fetch_places(
    fetcher: Fetcher, feature: Feature, lat: float, lng: float, radius_m: float
) -> list[Point]:
    """Fetch a feature's places around a point.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher.
    feature : Feature
        The feature, with OpenStreetMap tags or a fixed point.
    lat, lng : float
        Center of the search.
    radius_m : float
        Search radius.

    Returns
    -------
    list of Point
        Places with coordinates. A landmark feature returns its one point.
    """
    if feature.point is not None:
        return [Point(feature.point[0], feature.point[1], feature.label, f"point/{feature.id}")]
    if feature.grade is not None:
        return features.route_starts(fetcher, feature, lat, lng, radius_m)
    data = fetcher.service(
        "overpass", data=places_query(feature, lat, lng, radius_m), kind="overpass"
    ).json()
    places = []
    for element in data.get("elements", []):
        where = element if "lat" in element else element.get("center")
        if not where:
            continue
        name = element.get("tags", {}).get("name", "")
        places.append(Point(where["lat"], where["lon"], name, f"{element['type']}/{element['id']}"))
    return places


def _smallest(values: Sequence[float | None]) -> float | None:
    found = [value for value in values if value is not None]
    return min(found) if found else None


def _minutes_by_mode(
    fetcher: Fetcher,
    graphs: Mapping[str, RouteGraph],
    origin: tuple[float, float],
    places: Sequence[Point],
    modes: Sequence[str],
    limits: Mapping[str, float],
    speeds: Mapping[str, float],
) -> tuple[dict[str, list[float | None]], dict[str, bool]]:
    result: dict[str, list[float | None]] = {}
    searched: dict[str, bool] = {}
    for mode in modes:
        if mode == "car" or (
            mode in ROUTED_MODES
            and places
            and (graphs.get(mode) is None or graphs[mode].snap(*origin) is None)
        ):
            # Route the nearest candidates remotely when no graph can answer
            ordered = sorted(places, key=lambda p: haversine_m(*origin, p.lat, p.lng))
            nearest = ordered[:OSRM_CANDIDATES]
            if mode == "car":
                times = routing.drive_minutes(fetcher, origin, nearest) if nearest else []
            else:
                times = routing.routed_minutes(fetcher, mode, speeds[mode], origin, nearest)
            by_osm = {
                point.osm or id(point): time for point, time in zip(nearest, times, strict=True)
            }
            result[mode] = [by_osm.get(point.osm or id(point)) for point in places]
            searched[mode] = True
            continue
        graph = graphs.get(mode)
        if graph is None or graph.snap(*origin) is None:
            result[mode] = [None] * len(places)
            searched[mode] = False
            continue
        limit = limits[mode] * SEARCH_FACTOR
        result[mode] = routing.minutes_to_points(graph, origin, places, limit)
        searched[mode] = True
    return result, searched


def measure_location(
    spec: Spec,
    slug: str,
    location: Location,
    fetcher: Fetcher,
    now: dt.datetime,
    plans: Sequence[MeasureSpec] | None = None,
) -> list[Measurement]:
    """Take every planned measurement for one location.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    slug : str
        The listing the measurements belong to.
    location : Location
        Coordinates with precision. Anything coarser than a street gives
        unknown values, never a guess.
    fetcher : Fetcher
        Cached fetcher.
    now : datetime
        Computation time, with a time zone.
    plans : sequence of MeasureSpec, optional
        Measurements to take. Defaults to `plan_measures`.

    Returns
    -------
    list of Measurement
        One per plan. Each ``detail`` holds the coordinates used, the minutes by
        mode for food, and the nearest places.
    """
    plans = list(plans if plans is not None else plan_measures(spec))
    base_detail: dict[str, Any] = {"lat": location.lat, "lng": location.lng}
    if location.precision not in MEASURABLE_PRECISIONS:
        reason = f"location precision is {location.precision}, too coarse to measure"
        names = [(plan.name, "count" if plan.kind == "count" else "minutes") for plan in plans]
        if spec.factors["transit"].enabled:
            names.append(("transit", "minutes"))
        detail = {**base_detail, "reason": reason}
        unknowns = [
            Measurement(slug, name, None, unit, "nearby", location.precision, now, detail)
            for name, unit in names
        ]
        return [*unknowns, *features.unknown_measurements(spec, slug, location, now, reason)]

    origin = (location.lat, location.lng)
    radii = search_radius_m(plans, spec)
    modes_needed = {mode for plan in plans for mode in plan.modes}
    with_transit = spec.factors["transit"].enabled
    if with_transit:
        modes_needed.add("foot")
    edge_reach: dict[str, float] = {}
    speeds = {"foot": spec.travel.walk_kmh, "bike": spec.travel.bike_kmh}
    for criterion in features.edge_criteria(spec):
        mode = str(criterion.rule.get("mode", "foot"))
        if mode in speeds:
            modes_needed.add(mode)
            minutes = float(criterion.rule.get("max_minutes") or 15)
            meters = minutes * features.EDGE_SEARCH_FACTOR * speeds[mode] * 1000 / 60
            edge_reach[mode] = max(edge_reach.get(mode, 0.0), meters)
    graphs: dict[str, RouteGraph] = {}
    for mode, speed in (("foot", spec.travel.walk_kmh), ("bike", spec.travel.bike_kmh)):
        if mode in modes_needed:
            reach = max(
                (radii[plan.feature] for plan in plans if mode in plan.modes), default=1_000.0
            )
            reach = max(reach, edge_reach.get(mode, 0.0))
            if mode == "foot" and with_transit:
                stop_reach = transit.REACH_MINUTES * transit.WALK_REACH_FACTOR
                reach = max(reach, stop_reach * spec.travel.walk_kmh * 1000 / 60)
            # Fall back to remote routing when the map data service stays down
            try:
                graphs[mode] = routing.load_graph(fetcher, *origin, mode, speed, reach)
            except HostUnresolvable:
                raise
            except NetError:
                graphs.pop(mode, None)

    places_cache: dict[str, list[Point]] = {}
    measurements: list[Measurement] = []
    for plan in plans:
        feature = spec.features[plan.feature]
        if plan.feature not in places_cache:
            places_cache[plan.feature] = fetch_places(
                fetcher, feature, *origin, radii.get(plan.feature, 1_000.0)
            )
        places = places_cache[plan.feature]
        minutes, searched = _minutes_by_mode(
            fetcher, graphs, origin, places, plan.modes, plan.limits, speeds
        )
        detail: dict[str, Any] = {**base_detail, "searched": searched, "places_found": len(places)}
        if feature.grade is not None:
            detail.update({"approximate": True, "grade": feature.grade})

        if plan.kind == "count":
            mode = plan.modes[0]
            window = plan.within or plan.limits[mode]
            value: float | None = (
                float(sum(1 for m in minutes[mode] if m is not None and m <= window))
                if searched[mode]
                else None
            )
            unit = "count"
        else:
            nearest = {mode: _smallest(values) for mode, values in minutes.items()}
            detail["minutes"] = nearest
            value = next((m for mode in plan.modes if (m := nearest[mode]) is not None), None)
            unit = "minutes"
        ranked = sorted(
            (
                (_smallest([minutes[mode][i] for mode in plan.modes]), place)
                for i, place in enumerate(places)
            ),
            key=lambda pair: (pair[0] is None, pair[0] or 0.0),
        )
        detail["places"] = [
            {"name": place.name, "osm": place.osm, "minutes": None if m is None else round(m, 1)}
            for m, place in ranked[:PLACE_DETAIL_LIMIT]
        ]
        measurements.append(
            Measurement(slug, plan.name, value, unit, "nearby", location.precision, now, detail)
        )
    measurements.extend(features.measure_geometry(spec, slug, location, fetcher, now, graphs))
    if with_transit and "foot" in graphs:
        measurements.append(
            transit.measure_transit(
                slug, location, fetcher, graphs["foot"], now, spec.travel.walk_kmh
            )
        )
    elif with_transit:
        reason = "the walking graph could not be fetched, so stop distances are unknown"
        measurements.append(
            Measurement(
                slug,
                "transit",
                None,
                "minutes",
                "nearby",
                location.precision,
                now,
                {**base_detail, "reason": reason},
            )
        )
    return measurements


PRECISION_RANK = {name: rank for rank, name in enumerate(reversed(PRECISIONS))}


def best_location(prop: Property) -> tuple[Listing, Location] | None:
    """Return the channel listing with the most precise location.

    Parameters
    ----------
    prop : Property
        The merged property.

    Returns
    -------
    tuple or None
        The listing and its location, or None when no channel has coordinates.
    """
    located = [(listing, listing.location) for listing in prop.channels if listing.location]
    if not located:
        return None
    return max(located, key=lambda pair: PRECISION_RANK[pair[1].precision])


def measurements_path(root: Path, slug: str) -> Path:
    """Return the file that holds a listing's measurements."""
    return root / "measurements" / f"{slug}.json"


def load_measurements(root: Path) -> list[Measurement]:
    """Load every measurement in a project folder."""
    found: list[Measurement] = []
    for path in sorted((root / "measurements").glob("*.json")):
        for index, item in enumerate(read_json(path)):
            found.append(parse_measurement(item, f"{path.name}[{index}]"))
    return found


def store_measurements(root: Path, slug: str, measurements: Sequence[Measurement]) -> None:
    """Write measurements for a listing, replacing earlier ones with the same measure.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    slug : str
        The listing.
    measurements : sequence of Measurement
        Results to store.
    """
    path = measurements_path(root, slug)
    with file_lock(path.with_suffix(".lock")):
        existing: dict[str, Any] = {}
        if path.is_file():
            existing = {item["measure"]: item for item in json.loads(path.read_text("utf-8"))}
        for measurement in measurements:
            existing[measurement.measure] = measurement_to_dict(measurement)
        atomic_write(path, json.dumps(list(existing.values()), indent=2) + "\n")


def _already_measured(root: Path, slug: str, location: Location, names: Sequence[str]) -> bool:
    path = measurements_path(root, slug)
    if not path.is_file():
        return False
    stored = {item["measure"]: item for item in json.loads(path.read_text("utf-8"))}
    for name in names:
        detail = stored.get(name, {}).get("detail", {})
        if detail.get("lat") != location.lat or detail.get("lng") != location.lng:
            return False
    return True


def run_nearby(
    root: Path,
    spec: Spec,
    properties: Sequence[Property],
    fetcher: Fetcher,
    *,
    refresh: bool = False,
    only: Sequence[str] = (),
    now: dt.datetime | None = None,
) -> NearbyReport:
    """Measure each property that has no result for its current coordinates.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    spec : Spec
        The trip spec.
    properties : sequence of Property
        Merged properties.
    fetcher : Fetcher
        Cached fetcher.
    refresh : bool, optional
        Measure every property again.
    only : sequence of str, optional
        Measure only these slugs.
    now : datetime, optional
        Timestamp to record; defaults to the current time with an offset.

    Returns
    -------
    NearbyReport
        Slugs measured, slugs kept from earlier runs, and slugs with no location.
    """
    stamp = now or dt.datetime.now().astimezone()
    plans = plan_measures(spec)
    names = [plan.name for plan in plans]
    names.extend(criterion.id for criterion in features.geometry_criteria(spec))
    if spec.factors["transit"].enabled:
        names.append("transit")
    report = NearbyReport()
    for prop in properties:
        if only and prop.slug not in only:
            continue
        found = best_location(prop)
        if found is None:
            report.unlocated.append(prop.slug)
            continue
        listing, location = found
        if not refresh and _already_measured(root, listing.slug, location, names):
            report.kept.append(prop.slug)
            continue
        measurements = measure_location(spec, listing.slug, location, fetcher, stamp, plans)
        store_measurements(root, listing.slug, measurements)
        report.scored.append(prop.slug)
    return report
