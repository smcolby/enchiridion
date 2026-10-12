"""Read Airbnb search results and listings from the JSON in their pages.

Airbnb embeds page data in a ``data-deferred-state-0`` script tag, so a plain
request returns the results without a browser. The requests name the tool
honestly; when Airbnb answers with a challenge, the page goes to the visible
browser pass instead.

Search filters are passed in by the caller, each with the criterion ids it
stands for, so the search record can say what to rerun when the spec changes.
Nothing here knows an amenity id.
"""

import base64
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlencode

from lodging_finder.net import Fetcher, NetError
from lodging_finder.spec import Criterion, Spec

STATE_RE = re.compile(r'<script id="data-deferred-state-0"[^>]*>(.*?)</script>', re.DOTALL)
PRICE_RE = re.compile(r"(\d[\d,.   ]*\d|\d)")
BEDROOM_RE = re.compile(r"^(?P<room>[^:]+):\s*(?P<beds>.+)$")
STOP_WORDS = frozenset(
    {"the", "and", "for", "with", "from", "that", "this", "has", "have", "are", "any", "not", "its"}
)
MAX_PAGES = 15


class AirbnbBlocked(NetError):
    """The page carried no search data, so it was blocked or its layout changed."""


@dataclass(frozen=True)
class SearchResult:
    """One flattened search result."""

    id: str
    url: str
    name: str
    title: str
    subtitle: str
    rooms: tuple[str, ...]
    rating: str
    price_label: str
    lat: float | None
    lng: float | None
    photo: str | None


@dataclass(frozen=True)
class Digest:
    """A listing page reduced to its decision text."""

    title: str
    coordinates: tuple[tuple[float, float], ...]
    highlights: tuple[str, ...]
    sleeping: tuple[str, ...]
    amenities: tuple[str, ...]
    unavailable: tuple[str, ...]
    description: tuple[str, ...]
    text: str = field(default="", repr=False)


def page_state(html: str) -> dict[str, Any]:
    """Return the embedded page state.

    Parameters
    ----------
    html : str
        Page HTML.

    Returns
    -------
    dict
        The decoded ``data-deferred-state-0`` JSON.

    Raises
    ------
    AirbnbBlocked
        If the script tag is missing or not JSON.
    """
    match = STATE_RE.search(html)
    if not match:
        raise AirbnbBlocked("no page data found; the page was blocked or its layout changed")
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError as err:
        raise AirbnbBlocked("page data was not valid JSON") from err


def listing_id(result: Mapping[str, Any]) -> str:
    """Return a result's numeric listing id from its base64 identifier."""
    encoded = result.get("demandStayListing", {}).get("id", "")
    if not encoded:
        return ""
    try:
        decoded = base64.b64decode(encoded).decode()
    except (ValueError, UnicodeDecodeError):
        return ""
    return decoded.rsplit(":", 1)[-1]


def room_url(room_id: str, spec: Spec, currency: str | None = None) -> str:
    """Return a listing URL carrying the trip dates and guest counts."""
    params = {
        "check_in": spec.trip.arrival.isoformat(),
        "check_out": spec.trip.departure.isoformat(),
        "adults": spec.party.adults,
        "children": spec.party.children,
        "infants": spec.party.infants,
    }
    if currency:
        params["currency"] = currency
    return f"https://www.airbnb.com/rooms/{room_id}?{urlencode(params)}"


def search_url(query: str, spec: Spec, filters: Mapping[str, str | int] | None = None) -> str:
    """Build a search URL for the trip dates and party.

    Parameters
    ----------
    query : str
        Place to search, such as ``"Hohe Tauern, Austria"``.
    spec : Spec
        The trip spec, which gives dates and guest counts.
    filters : mapping, optional
        Extra query parameters, such as amenity ids. The caller records which
        criteria they stand for.

    Returns
    -------
    str
        An Airbnb ``/s/<place>/homes`` URL.
    """
    params: dict[str, str | int] = {
        "checkin": spec.trip.arrival.isoformat(),
        "checkout": spec.trip.departure.isoformat(),
        "adults": spec.party.adults,
        "children": spec.party.children,
        "infants": spec.party.infants,
        **(filters or {}),
    }
    return f"https://www.airbnb.com/s/{quote(query)}/homes?{urlencode(params)}"


def _lines(items: Sequence[Mapping[str, Any]] | None) -> tuple[str, ...]:
    return tuple(item["body"] for item in items or [] if item.get("body"))


def parse_search_page(html: str, spec: Spec) -> tuple[list[SearchResult], list[str]]:
    """Parse one search results page.

    Parameters
    ----------
    html : str
        Page HTML.
    spec : Spec
        The trip spec, used to build each result's URL.

    Returns
    -------
    results : list of SearchResult
        Results on this page.
    cursors : list of str
        Page cursors Airbnb lists for the next pages.

    Raises
    ------
    AirbnbBlocked
        If the page has no search data.
    """
    state = page_state(html)
    try:
        results = state["niobeClientData"][0][1]["data"]["presentation"]["staysSearch"]["results"]
    except (KeyError, IndexError, TypeError) as err:
        raise AirbnbBlocked("search data is missing from the page") from err
    parsed = []
    for item in results.get("searchResults", []):
        room_id = listing_id(item)
        if not room_id:
            continue
        price = (item.get("structuredDisplayPrice") or {}).get("primaryLine") or {}
        content = item.get("structuredContent") or {}
        coordinate = item.get("demandStayListing", {}).get("location", {}).get("coordinate", {})
        pictures = item.get("contextualPictures") or []
        parsed.append(
            SearchResult(
                id=room_id,
                url=room_url(room_id, spec),
                name=(item.get("nameLocalized") or {}).get(
                    "localizedStringWithTranslationPreference"
                )
                or "",
                title=item.get("title") or "",
                subtitle=item.get("subtitle") or "",
                rooms=_lines(content.get("primaryLine")),
                rating=item.get("avgRatingLocalized") or "",
                price_label=price.get("accessibilityLabel") or "",
                lat=coordinate.get("latitude"),
                lng=coordinate.get("longitude"),
                photo=pictures[0].get("picture") if pictures else None,
            )
        )
    cursors = (results.get("paginationInfo") or {}).get("pageCursors") or []
    return parsed, list(cursors)


def search(
    fetcher: Fetcher, url: str, spec: Spec, max_pages: int = MAX_PAGES
) -> list[SearchResult]:
    """Collect every result page for a search URL.

    Parameters
    ----------
    fetcher : Fetcher
        Cached fetcher. A challenge page raises ``ChallengeDetected``.
    url : str
        Search URL, usually from `search_url`.
    spec : Spec
        The trip spec.
    max_pages : int, optional
        Page cap. Defaults to 15.

    Returns
    -------
    list of SearchResult
        Unique results across pages.

    Raises
    ------
    AirbnbBlocked
        If a page has no search data.
    """
    found: dict[str, SearchResult] = {}
    visited: set[str] = set()
    cursor: str | None = None
    for _ in range(max_pages):
        page_url = url if cursor is None else f"{url}&pagination_search=true&cursor={quote(cursor)}"
        page = fetcher.page(page_url, kind="page")
        results, cursors = parse_search_page(page.body, spec)
        for result in results:
            found.setdefault(result.id, result)
        remaining = [value for value in cursors if value not in visited]
        if not remaining:
            break
        cursor = remaining[0]
        visited.add(cursor)
    return list(found.values())


def _strip_html(text: str) -> str:
    text = re.sub(r"<br\s*/?>", " • ", text)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def digest_listing(html: str) -> Digest:
    """Reduce a listing page to highlights, sleeping arrangements, amenities and description.

    Parameters
    ----------
    html : str
        Listing page HTML.

    Returns
    -------
    Digest
        Typed sections plus a plain-text rendering for reading and searching.

    Raises
    ------
    AirbnbBlocked
        If the page has no embedded data.
    """
    state = page_state(html)
    amenities: list[str] = []
    unavailable: list[str] = []
    sleeping: list[str] = []
    description: list[str] = []
    highlights: list[str] = []
    coordinates: list[tuple[float, float]] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for value in node:
                walk(value)
            return
        if not isinstance(node, dict):
            return
        kind = node.get("__typename")
        if kind == "AmenityItem" and node.get("title"):
            target = amenities if node.get("available", True) else unavailable
            target.append(node["title"])
        elif kind == "MediaTourStop" and node.get("description"):
            texts = [part.get("text", "") for part in node["description"].get("descriptions", [])]
            sleeping.append(f"{node.get('name')}: {', '.join(texts)}")
        elif kind == "Html" and len(node.get("htmlText", "")) > 200:
            description.append(_strip_html(node["htmlText"]))
        elif kind == "ListingPdpHighlight":
            head = (node.get("headline") or {}).get("localizedContent", "")
            body = (node.get("body") or {}).get("localizedContent", "")
            highlights.append(f"{head}: {body}")
        lat, lng = node.get("lat"), node.get("lng")
        if isinstance(lat, float) and isinstance(lng, float):
            coordinates.append((lat, lng))
        for value in node.values():
            walk(value)

    walk(state)
    title_match = re.search(r"<title>(.*?)</title>", html, re.DOTALL)
    title = title_match.group(1).strip() if title_match else ""

    def unique(items: Sequence[Any]) -> tuple[Any, ...]:
        return tuple(dict.fromkeys(items))

    digest = Digest(
        title=title,
        coordinates=unique(coordinates),
        highlights=unique(highlights),
        sleeping=unique(sleeping),
        amenities=unique(amenities),
        unavailable=unique(unavailable),
        description=unique(description),
    )
    parts = [
        f"TITLE: {title}",
        "## Highlights\n" + "\n".join(digest.highlights),
        "## Sleeping arrangements\n" + "\n".join(digest.sleeping),
        "## Amenities\n" + "\n".join(digest.amenities),
        "## Not available\n" + "\n".join(digest.unavailable),
        "## Description\n" + "\n\n".join(digest.description),
    ]
    return Digest(**{**digest.__dict__, "text": "\n\n".join(parts)})


def _to_number(raw: str) -> float | None:
    """Read an amount written with either comma or point as the decimal mark."""
    text = re.sub(r"[\u202f\u00a0 ]", "", raw)
    last_comma, last_point = text.rfind(","), text.rfind(".")
    if last_comma >= 0 and last_point >= 0:
        decimal = "," if last_comma > last_point else "."
    elif last_comma >= 0 or last_point >= 0:
        mark = "," if last_comma >= 0 else "."
        tail = text.rsplit(mark, 1)[1]
        decimal = (
            mark if len(tail) != 3 or text.count(mark) == 1 and len(text.split(mark)[0]) > 3 else ""
        )
    else:
        decimal = ""
    if decimal:
        integer, _, fraction = text.rpartition(decimal)
        digits = re.sub(r"[,.]", "", integer) + "." + fraction
    else:
        digits = re.sub(r"[,.]", "", text)
    try:
        return float(digits)
    except ValueError:
        return None


def parse_price(label: str) -> float | None:
    """Pull the first amount out of a price label.

    Parameters
    ----------
    label : str
        Accessibility label such as ``"$12,345 total before taxes"``.

    Returns
    -------
    float or None
        The first amount in the label, or None when it holds no number. A
        trailing group of exactly three digits is read as thousands, so
        ``1.234`` and ``1,234`` are both 1234.

    Examples
    --------
    >>> parse_price("$12,345 total before taxes")
    12345.0
    """
    match = PRICE_RE.search(label)
    return _to_number(match.group(1)) if match else None


def criterion_keywords(criterion: Criterion) -> list[str]:
    """Return the words a criterion's label and claim contribute to a text search."""
    text = f"{criterion.label} {criterion.rule.get('claim', '')} {criterion.id.replace('_', ' ')}"
    words = re.findall(r"[a-z]{3,}", text.lower())
    return [word for word in dict.fromkeys(words) if word not in STOP_WORDS]


def signals(digest: Digest, spec: Spec) -> dict[str, list[str]]:
    """Flag amenity lines and sentences that mention a criterion's words.

    Parameters
    ----------
    digest : Digest
        A listing digest.
    spec : Spec
        The trip spec, whose graded, judged and display criteria supply the words.

    Returns
    -------
    dict
        Criterion id to up to ten matching lines. A listing's own mention is a
        claim to verify, never a verdict.
    """
    sentences = re.split(r"(?<=[.!?•])\s+", " ".join(digest.description))
    lines = [*digest.amenities, *digest.highlights, *sentences]
    found: dict[str, list[str]] = {}
    for criterion in spec.criteria:
        if criterion.kind not in ("graded", "judged", "display", "distance_to", "area"):
            continue
        words = criterion_keywords(criterion)
        if not words:
            continue
        pattern = re.compile(r"\b(" + "|".join(re.escape(word) for word in words) + r")", re.I)
        hits = [line.strip()[:220] for line in lines if line and pattern.search(line)]
        if hits:
            found[criterion.id] = list(dict.fromkeys(hits))[:10]
    return found


def bedrooms_from_digest(digest: Digest) -> list[dict[str, Any]]:
    """Turn sleeping-arrangement lines into bedroom entries, each quoting its line."""
    rooms = []
    for line in digest.sleeping:
        match = BEDROOM_RE.match(line)
        if not match:
            continue
        beds = [part.strip() for part in match.group("beds").split(",") if part.strip()]
        rooms.append({"room": match.group("room").strip(), "beds": beds, "quote": line})
    return rooms


def to_listing_record(
    result: SearchResult,
    spec: Spec,
    fetched_at: str,
    currency: str,
    digest: Digest | None = None,
) -> dict[str, Any]:
    """Build a listing record from a search result and, optionally, its digest.

    Parameters
    ----------
    result : SearchResult
        A dated search result. Airbnb returns only places bookable for the dates.
    spec : Spec
        The trip spec.
    fetched_at : str
        ISO timestamp with a time zone offset.
    currency : str
        Three-letter code of the prices shown, from the search's currency.
    digest : Digest, optional
        The listing page digest, which adds bedrooms with their quotes.

    Returns
    -------
    dict
        A record that `parse_listing` accepts. The pin is marked area-level
        because Airbnb offsets coordinates.
    """
    record: dict[str, Any] = {
        "slug": f"airbnb-{result.id}",
        "name": result.name or result.title or f"Airbnb {result.id}",
        "url": result.url,
        "source": "airbnb",
        "platform_ids": {"airbnb": result.id},
        "fetched_at": fetched_at,
        "currency": currency,
        "notes": "; ".join(part for part in (result.title, result.subtitle, *result.rooms) if part),
        "availability": {
            "status": "available",
            "method": "date_filtered_search",
            "evidence": f"Returned by a search for {spec.trip.arrival} to {spec.trip.departure}",
            "checked_at": fetched_at,
        },
    }
    if result.lat is not None and result.lng is not None:
        record["location"] = {
            "lat": result.lat,
            "lng": result.lng,
            "precision": "area",
            "source": "airbnb search pin, offset by the platform",
        }
    if result.photo:
        record["photos"] = [result.photo]
    total = parse_price(result.price_label)
    if total is not None:
        record["quotes"] = [
            {
                "kind": "booking_quote",
                "currency": currency,
                "quoted_at": fetched_at,
                "total": total,
                "taxes_in_total": False,
                "url": result.url,
            }
        ]
    if digest is not None:
        rooms = bedrooms_from_digest(digest)
        if rooms:
            record["bedrooms"] = rooms
    return record
