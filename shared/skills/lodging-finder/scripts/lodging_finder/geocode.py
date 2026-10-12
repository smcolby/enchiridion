"""Locate a listing: its own pin, then Nominatim, then Photon, never guessing."""

import re
from dataclasses import dataclass
from typing import Any

from lodging_finder.net import Fetcher, HostUnresolvable, NetError
from lodging_finder.records import Listing, Location

# OSM address types grouped by how precisely they locate a listing
_HOUSE = {"house", "building", "apartments", "residential", "detached", "hotel", "guest_house"}
_STREET = {"road", "street", "residential_street", "pedestrian", "path", "footway", "track"}


@dataclass(frozen=True)
class GeocodeResult:
    """A location, or None with the reason no source produced one."""

    location: Location | None
    note: str


def clean_address(address: str) -> str:
    """Drop parenthetical notes and unit designators that confuse geocoders.

    Parameters
    ----------
    address : str
        An address as written on a listing.

    Returns
    -------
    str
        The address without notes, unit and apartment parts.

    Examples
    --------
    >>> clean_address("12 Shore Rd, Unit 4B (ground floor), Springfield")
    '12 Shore Rd, Springfield'
    """
    text = address.split("(")[0]
    parts = [part.strip() for part in text.split(",")]
    parts = [part for part in parts if part and not part.lower().startswith(("unit", "apt"))]
    return ", ".join(parts).strip()


def precision_for(kind: str | None) -> str:
    """Map an OSM address type to a precision level.

    Parameters
    ----------
    kind : str or None
        Nominatim ``addresstype`` or ``type``, or a Photon ``osm_value``.

    Returns
    -------
    str
        ``house``, ``street``, or ``area``; ``unknown`` when no type is given.
    """
    if not kind:
        return "unknown"
    lowered = kind.lower()
    if lowered in _HOUSE:
        return "house"
    if lowered in _STREET:
        return "street"
    return "area"


def _nominatim(fetcher: Fetcher, query: str, country: str | None) -> Location | None:
    params: dict[str, Any] = {"q": query, "format": "json", "limit": 1}
    if country:
        params["countrycodes"] = country
    results = fetcher.service("nominatim", params=params).json()
    if not results:
        return None
    top = results[0]
    kind = top.get("addresstype") or top.get("type")
    return Location(float(top["lat"]), float(top["lon"]), precision_for(kind), "nominatim")


def _photon(fetcher: Fetcher, query: str) -> Location | None:
    data = fetcher.service("photon", params={"q": query, "limit": 1}).json()
    features = data.get("features") or []
    if not features:
        return None
    feature = features[0]
    lng, lat = feature["geometry"]["coordinates"][:2]
    kind = feature.get("properties", {}).get("osm_value")
    return Location(float(lat), float(lng), precision_for(kind), "photon")


def geocode_listing(
    listing: Listing, fetcher: Fetcher, country: str | None = None
) -> GeocodeResult:
    """Return the best location for a listing and record where it came from.

    The listing's own coordinates win. Otherwise the cleaned address goes to
    Nominatim, then Photon. A street-level retry drops a house number that
    Nominatim does not know and lowers the precision to street. No source
    produces a guess: when every one fails the result has no location.

    Parameters
    ----------
    listing : Listing
        The listing, with an address when it has no coordinates.
    fetcher : Fetcher
        Cached fetcher.
    country : str, optional
        Two-letter country code to limit geocoding.

    Returns
    -------
    GeocodeResult
        The location with its source and precision, or None and a note.
    """
    if listing.location is not None:
        return GeocodeResult(listing.location, f"listing coordinates ({listing.location.source})")
    if not listing.address:
        return GeocodeResult(None, "no coordinates and no address")

    query = clean_address(listing.address)
    attempts: list[tuple[str, str]] = [(query, "")]
    if re.match(r"^\d", query) and " " in query:
        attempts.append((query.split(" ", 1)[1], "house number not matched"))

    unavailable: list[str] = []
    for text, caveat in attempts:
        for source in ("nominatim", "photon"):
            try:
                if source == "nominatim":
                    found = _nominatim(fetcher, text, country)
                else:
                    found = _photon(fetcher, text)
            except HostUnresolvable:
                raise
            except NetError as err:
                unavailable.append(f"{source}: {err}")
                continue
            if found is None:
                continue
            if caveat:
                found = Location(found.lat, found.lng, "street", found.source)
            note = f"{found.source} geocode of the address ({found.precision})"
            if caveat:
                note += f", {caveat}"
            return GeocodeResult(found, note)
    reason = f"no geocoder matched {query!r}"
    if unavailable:
        reason += "; " + "; ".join(unavailable)
    return GeocodeResult(None, reason)
