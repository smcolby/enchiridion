"""Elevation of each listing from the Open-Meteo elevation service (Copernicus 90 m data)."""

import datetime as dt
import json
from collections.abc import Sequence
from pathlib import Path

from lodging_finder.merge import Property
from lodging_finder.nearby import best_location, measurements_path, store_measurements
from lodging_finder.net import Fetcher
from lodging_finder.records import Location, Measurement

BATCH = 50
SOURCE = "Open-Meteo elevation, Copernicus 90 m data"


def fetch_elevations(fetcher: Fetcher, points: Sequence[tuple[float, float]]) -> list[float | None]:
    """Return the elevation in meters for each point.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher.
    points : sequence of tuple
        Latitude and longitude pairs, sent in batches of 50.

    Returns
    -------
    list of float or None
        Meters above sea level, None where the service gave no value.
    """
    found: list[float | None] = []
    for start in range(0, len(points), BATCH):
        chunk = points[start : start + BATCH]
        params = {
            "latitude": ",".join(f"{lat:.4f}" for lat, _ in chunk),
            "longitude": ",".join(f"{lng:.4f}" for _, lng in chunk),
        }
        data = fetcher.service("elevation", params=params).json()
        values = data.get("elevation") or []
        for index in range(len(chunk)):
            value = values[index] if index < len(values) else None
            found.append(float(value) if isinstance(value, (int, float)) else None)
    return found


def run_elevation(
    root: Path,
    properties: Sequence[Property],
    fetcher: Fetcher,
    *,
    refresh: bool = False,
    now: dt.datetime | None = None,
) -> list[str]:
    """Measure elevation for properties that have a location and no result yet.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    properties : sequence of Property
        Merged properties.
    fetcher : Fetcher
        Cached fetcher.
    refresh : bool, optional
        Measure again even when a result exists for the same coordinates.
    now : datetime, optional
        Timestamp to record; defaults to the current time with an offset.

    Returns
    -------
    list of str
        Slugs measured.
    """
    stamp = now or dt.datetime.now().astimezone()
    pending: list[tuple[str, Location]] = []
    for prop in properties:
        found = best_location(prop)
        if found is None:
            continue
        listing, location = found
        if not refresh and _has_elevation(root, listing.slug, location):
            continue
        pending.append((listing.slug, location))

    values = fetch_elevations(fetcher, [(loc.lat, loc.lng) for _, loc in pending])
    for (slug, location), value in zip(pending, values, strict=True):
        measurement = Measurement(
            slug,
            "elevation",
            value,
            "meters",
            SOURCE,
            location.precision,
            stamp,
            {"lat": location.lat, "lng": location.lng},
        )
        store_measurements(root, slug, [measurement])
    return [slug for slug, _ in pending]


def _has_elevation(root: Path, slug: str, location: Location) -> bool:
    path = measurements_path(root, slug)
    if not path.is_file():
        return False
    for item in json.loads(path.read_text(encoding="utf-8")):
        if item.get("measure") == "elevation":
            detail = item.get("detail", {})
            return detail.get("lat") == location.lat and detail.get("lng") == location.lng
    return False
