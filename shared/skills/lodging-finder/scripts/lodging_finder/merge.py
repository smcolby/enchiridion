"""Group listings that describe the same property, and flag duplicates after corrections."""

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from lodging_finder.records import Listing
from lodging_finder.spec import Spec

# Words that say what kind of place a listing is, never which one
GENERIC_WORDS = frozenset(
    {
        "the", "and", "for", "with", "at", "of", "in", "by", "on", "to", "a",
        "home", "house", "villa", "apartment", "apt", "condo", "cottage", "cabin",
        "chalet", "hotel", "suite", "room", "studio", "rental", "holiday", "vacation",
        "stay", "lodge", "inn", "resort", "unit", "bnb", "guesthouse", "farm",
    }
)  # fmt: skip

# Query parameters that carry a search, not a property
_IGNORED_PARAMS = frozenset(
    {
        "checkin", "checkout", "check_in", "check_out", "arrival", "departure",
        "startdate", "enddate", "start", "end", "adults", "children", "infants",
        "guests", "pets", "dates", "currency", "locale", "lang", "ref", "source",
        "gclid", "fbclid", "sid",
    }
)  # fmt: skip

_UNIT_RE = re.compile(r"(?<!\d)\d{2,4}(?!\d)")
_EARTH_RADIUS_M = 6_371_000


@dataclass(frozen=True)
class Property:
    """One real-world property with every channel it was found on."""

    slug: str
    name: str
    base: Listing
    channels: tuple[Listing, ...]
    urls: tuple[str, ...]

    @property
    def complex(self) -> str:
        """Complex name of the base listing."""
        return self.base.complex


def normalize_url(url: str) -> str:
    """Return a URL reduced to what identifies the page.

    Parameters
    ----------
    url : str
        A listing URL.

    Returns
    -------
    str
        Lowercase host without ``www.``, path without a trailing slash, and the
        query reduced to parameters that are not search dates, guest counts, or
        tracking.
    """
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/").lower()
    kept = sorted(
        (key.lower(), value)
        for key, value in parse_qsl(parts.query)
        if key.lower() not in _IGNORED_PARAMS and not key.lower().startswith("utm_")
    )
    query = "&".join(f"{key}={value}" for key, value in kept)
    return f"{host}{path}?{query}" if query else f"{host}{path}"


def normalize_address(address: str) -> str:
    """Return an address reduced to lowercase words and digits."""
    return " ".join(re.findall(r"[a-z0-9]+", address.lower()))


def name_tokens(name: str, stop_words: frozenset[str]) -> set[str]:
    """Return the distinctive lowercase words of a property name."""
    return {word for word in re.findall(r"[a-z0-9]+", name.lower()) if word not in stop_words}


def stop_words_for(spec: Spec) -> frozenset[str]:
    """Build stop-words from the generic list, the trip name, and feature labels.

    Parameters
    ----------
    spec : Spec
        The trip spec.

    Returns
    -------
    frozenset of str
        Words too common in this trip's listings to identify a property.
    """
    words = set(GENERIC_WORDS)
    texts = [spec.trip.name, *(feature.label for feature in spec.features.values())]
    for text in texts:
        words.update(re.findall(r"[a-z0-9]+", text.lower()))
    return frozenset(words)


def _urls(listing: Listing) -> set[str]:
    return {normalize_url(url) for url in (listing.url, *listing.other_urls) if url}


def _units(listing: Listing) -> set[str]:
    return set(_UNIT_RE.findall(f"{listing.name} {listing.slug} {listing.unit}"))


def distance_m(a: Listing, b: Listing) -> float | None:
    """Return the great-circle distance in meters, or None without both locations."""
    if a.location is None or b.location is None:
        return None
    lat1, lat2 = math.radians(a.location.lat), math.radians(b.location.lat)
    dlat = lat2 - lat1
    dlng = math.radians(b.location.lng - a.location.lng)
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlng / 2) ** 2
    return 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(h))


def same_property(a: Listing, b: Listing, stop_words: frozenset[str] = GENERIC_WORDS) -> bool:
    """Return whether two listings describe the same property.

    Parameters
    ----------
    a, b : Listing
        Listings to compare.
    stop_words : frozenset of str, optional
        Words ignored when comparing names.

    Returns
    -------
    bool
        True when they share a URL or platform property id, or when they agree
        on area, unit numbers, and either address or name and position.
    """
    if a.region and b.region and a.region.lower() != b.region.lower():
        return False
    if _urls(a) & _urls(b):
        return True
    if any(
        site in b.platform_ids and b.platform_ids[site] == pid
        for site, pid in a.platform_ids.items()
    ):
        return True
    if a.complex and b.complex and a.complex.lower() != b.complex.lower():
        return False

    # Unit numbers tell apart combos inside one complex
    units_a, units_b = _units(a), _units(b)
    if units_a != units_b:
        return False
    address_a, address_b = normalize_address(a.address), normalize_address(b.address)
    if address_a and address_a == address_b:
        return True
    tokens_a, tokens_b = name_tokens(a.name, stop_words), name_tokens(b.name, stop_words)
    if not tokens_a or not tokens_b:
        return False
    overlap = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
    if overlap >= 0.6:
        return True
    gap = distance_m(a, b)
    return overlap >= 0.3 and gap is not None and gap < 150


def group_listings(
    listings: Sequence[Listing], stop_words: frozenset[str] = GENERIC_WORDS
) -> list[list[Listing]]:
    """Group listings into properties by union-find over pairwise matches.

    Parameters
    ----------
    listings : sequence of Listing
        Listings from every channel.
    stop_words : frozenset of str, optional
        Words ignored when comparing names.

    Returns
    -------
    list of list of Listing
        Groups in order of first appearance.
    """
    parent = list(range(len(listings)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i in range(len(listings)):
        for j in range(i + 1, len(listings)):
            if same_property(listings[i], listings[j], stop_words):
                parent[find(i)] = find(j)
    groups: dict[int, list[Listing]] = {}
    for index, listing in enumerate(listings):
        groups.setdefault(find(index), []).append(listing)
    return list(groups.values())


def merge_group(group: Sequence[Listing]) -> Property:
    """Merge one group into a property, using the best record as its base.

    Parameters
    ----------
    group : sequence of Listing
        Listings that describe one property.

    Returns
    -------
    Property
        The base is an agency record when present, otherwise the most complete.
    """
    ordered = sorted(
        group, key=lambda item: (item.source != "agency", -item.completeness, item.slug)
    )
    base = ordered[0]
    urls = sorted({url for listing in group for url in _urls_raw(listing)} - {base.url})
    return Property(
        slug=base.slug,
        name=base.name,
        base=base,
        channels=tuple(ordered),
        urls=tuple(urls),
    )


def _urls_raw(listing: Listing) -> Iterable[str]:
    return (url for url in (listing.url, *listing.other_urls) if url)


def duplicate_groups(properties: Sequence[Property]) -> list[tuple[str, ...]]:
    """Find properties that still share a URL or platform id after corrections.

    Parameters
    ----------
    properties : sequence of Property
        Merged properties built from patched records.

    Returns
    -------
    list of tuple of str
        Slugs of properties that should be merged, one tuple per cluster.
    """
    keys: dict[str, list[int]] = {}
    for index, prop in enumerate(properties):
        for listing in prop.channels:
            for url in _urls(listing):
                keys.setdefault(f"url:{url}", []).append(index)
            for site, pid in listing.platform_ids.items():
                keys.setdefault(f"id:{site}:{pid}", []).append(index)

    # Join properties that share a key, then keep clusters of more than one
    parent = list(range(len(properties)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for members in keys.values():
        for other in members[1:]:
            parent[find(other)] = find(members[0])
    clusters: dict[int, set[int]] = {}
    for index in range(len(properties)):
        clusters.setdefault(find(index), set()).add(index)
    return [
        tuple(properties[index].slug for index in sorted(members))
        for members in clusters.values()
        if len(members) > 1
    ]
