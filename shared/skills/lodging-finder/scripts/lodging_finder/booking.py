"""Read Booking.com search pages and property pages saved by the browser pass.

Booking.com answers plain requests with a challenge, so the pages come from the
visible browser (`browse`). This module only parses the saved ``page.html`` and
``page.txt``. A search page yields one card per property with the dated price,
the room line, and the photo. A property page adds the map coordinates, the
street address, the photo gallery, and the crib policy.

Selectors rely on ``data-testid`` and ``aria-label`` attributes, never on the
hashed class names, and a page with no cards raises `BookingBlocked` so a layout
change fails loudly instead of writing nothing.
"""

import html as html_lib
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from lodging_finder.net import NetError
from lodging_finder.spec import Spec

CARD_MARK = 'data-testid="property-card"'
HOTEL_URL = re.compile(r'href="(https://www\.booking\.com/hotel/[^"?]+)')
IMAGE_URL = re.compile(r'src="(https://cf\.bstatic\.com/xdata/images/hotel/[^"]+)"')
NAME = re.compile(r'aria-label="([^"]+), Property"')
MILES = re.compile(r"^([\d.]+) miles? from downtown", re.MULTILINE)
KILOMETERS = re.compile(r"^([\d.]+) km from downtown", re.MULTILINE)
AREA = re.compile(r"^(.+), [^,\n]+\nShow on map$", re.MULTILINE)
PER_NIGHT = re.compile(r"^Per night € ([\d,]+)$", re.MULTILINE)
TOTALS = (
    re.compile(r"Current price € ([\d,]+)"),
    re.compile(r"^Price € ([\d,]+)$", re.MULTILINE),
    re.compile(r"^Per night € [\d,]+\n€ ([\d,]+)$", re.MULTILINE),
)
LATLNG = re.compile(r'data-atlas-latlng="(-?[\d.]+),(-?[\d.]+)"')
ADDRESS = re.compile(r'"streetAddress"\s*:\s*"([^"]+)"')
GALLERY = re.compile(r"https://cf\.bstatic\.com/xdata/images/hotel/max1024x768/\d+\.jpg[^\"'\s)]*")
CRIB_POLICY = re.compile(
    r"Crib and extra bed policies\n(.*?)\n(?:Age restriction|Pets|Accepted payment)", re.DOTALL
)
BED_WORDS = re.compile(r"\b(bed|beds|sofa|bunk|twin|futon)\b", re.IGNORECASE)
PHOTO_LIMIT = 6
QUOTE_LIMIT = 200
KM_PER_MILE = 1.609344


class BookingBlocked(NetError):
    """The saved page held no property cards, so it was a challenge or a new layout."""


@dataclass(frozen=True)
class SearchCard:
    """One property card from a search page."""

    slug: str
    name: str
    url: str
    image: str
    area: str
    km_from_center: float | None
    per_night: int | None
    total: int | None
    room: str
    beds: str
    crib_line: str
    free_cancellation: bool


@dataclass(frozen=True)
class PropertyFacts:
    """What a property page adds to a card."""

    lat: float | None
    lng: float | None
    address: str
    photos: tuple[str, ...]
    crib_policy: str


@dataclass(frozen=True)
class Crib:
    """A crib policy reduced to a status and the line that supports it."""

    status: str
    quote: str


def _page_text(fragment: str) -> str:
    """Return a fragment's visible text, one element per line, spaces normalized."""
    stripped = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", fragment, flags=re.DOTALL)
    stripped = re.sub(r"<[^>]+>", "\n", stripped)
    lines = (line.strip() for line in html_lib.unescape(stripped).split("\n"))
    joined = "\n".join(line for line in lines if line)
    return joined.replace("\xa0", " ").replace("Per night\n€", "Per night €")


def _integer(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text)
    if match is None:
        return None
    return int(match.group(1).replace(",", ""))


def _total(text: str) -> int | None:
    """Return the current stay price, preferring the discounted figure."""
    for pattern in TOTALS:
        value = _integer(pattern, text)
        if value:
            return value
    return None


def _distance_km(text: str) -> float | None:
    miles = MILES.search(text)
    if miles:
        return round(float(miles.group(1)) * KM_PER_MILE, 2)
    kilometers = KILOMETERS.search(text)
    return float(kilometers.group(1)) if kilometers else None


def parse_search_page(page_html: str) -> list[SearchCard]:
    """Parse every property card on a saved search page.

    Parameters
    ----------
    page_html : str
        The ``page.html`` the visible browser saved for a results page.

    Returns
    -------
    list of SearchCard
        One entry per card, in page order.

    Raises
    ------
    BookingBlocked
        If the page holds no property cards.
    """
    cards: list[SearchCard] = []
    for block in page_html.split(CARD_MARK)[1:]:
        name, url = NAME.search(block), HOTEL_URL.search(block)
        if name is None or url is None:
            continue
        text = _page_text(block)
        image, area = IMAGE_URL.search(block), AREA.search(text)
        crib = re.search(r"[^\n]*[Cc]rib[^\n]*", text)
        room_lines = text.split("Recommended for your group\n", 1)
        room, beds = "", ""
        if len(room_lines) == 2:
            first = room_lines[1].split("\n")
            room = first[0]
            beds = first[1] if len(first) > 1 and BED_WORDS.search(first[1]) else ""
        cards.append(
            SearchCard(
                slug=urlsplit(url.group(1)).path.rsplit("/", 1)[-1].removesuffix(".html"),
                name=html_lib.unescape(name.group(1)),
                url=url.group(1),
                image=html_lib.unescape(image.group(1)) if image else "",
                area=area.group(1).strip() if area else "",
                km_from_center=_distance_km(text),
                per_night=_integer(PER_NIGHT, text),
                total=_total(text),
                room=room,
                beds=beds,
                crib_line=crib.group(0) if crib else "",
                free_cancellation="Free cancellation" in text,
            )
        )
    if not cards:
        raise BookingBlocked("the page holds no property cards; solve the challenge and retry")
    return cards


def parse_property_page(page_html: str, page_text: str) -> PropertyFacts:
    """Read coordinates, address, gallery, and crib policy from a property page.

    Parameters
    ----------
    page_html : str
        The saved ``page.html``.
    page_text : str
        The saved ``page.txt``, which carries the policy section as plain lines.

    Returns
    -------
    PropertyFacts
        Fields the page does not show are None or empty.
    """
    coordinates = LATLNG.search(page_html)
    address = ADDRESS.search(page_html)
    policy = CRIB_POLICY.search(page_text)
    gallery = dict.fromkeys(html_lib.unescape(url) for url in GALLERY.findall(page_html))
    return PropertyFacts(
        lat=float(coordinates.group(1)) if coordinates else None,
        lng=float(coordinates.group(2)) if coordinates else None,
        address=html_lib.unescape(address.group(1)) if address else "",
        photos=tuple(list(gallery)[:PHOTO_LIMIT]),
        crib_policy=" ".join(policy.group(1).split()) if policy else "",
    )


def read_crib(policy: str, card_line: str = "") -> Crib | None:
    """Classify a crib policy.

    Parameters
    ----------
    policy : str
        The property page's crib policy text.
    card_line : str, optional
        The search card's crib line, used when the page states nothing.

    Returns
    -------
    Crib or None
        Status ``no``, ``on_request`` or ``yes`` with a short quote, or None
        when neither source says anything about cribs.
    """
    lowered = policy.lower()
    if "aren't available" in lowered or "not available" in lowered:
        return Crib("no", policy[:QUOTE_LIMIT])
    if "upon request" in lowered or "on request" in lowered:
        return Crib("on_request", policy[:QUOTE_LIMIT])
    if "crib" in lowered and "free" in lowered:
        return Crib("yes", policy[:QUOTE_LIMIT])
    if "crib" in card_line.lower() and "available" in card_line.lower():
        return Crib("yes", card_line.strip())
    return None


def graded_cot_level(spec: Spec, crib: Crib) -> str | None:
    """Return the label of the spec's ``cot`` level that matches a crib status.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    crib : Crib
        The classified policy.

    Returns
    -------
    str or None
        None when the spec has no graded criterion with id ``cot`` or no level
        label matches the status.
    """
    criterion = next((c for c in spec.criteria if c.id == "cot" and c.kind == "graded"), None)
    if criterion is None:
        return None
    exact = {
        "yes": {"provided", "listed", "available", "yes"},
        "no": {"unavailable", "none", "no"},
    }
    for level in criterion.levels:
        label = level.label.lower()
        if crib.status == "on_request" and "request" in label:
            return level.label
        if label in exact.get(crib.status, set()):
            return level.label
    return None


def property_changes(spec: Spec, facts: PropertyFacts, crib_line: str = "") -> dict[str, Any]:
    """Build the record fields a property page adds, as patch changes.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    facts : PropertyFacts
        The parsed property page.
    crib_line : str, optional
        The search card's crib line, used when the page states no policy.

    Returns
    -------
    dict
        Only fields the page proved. Coordinates are marked house precision
        because Booking.com shows the building's own map point.
    """
    changes: dict[str, Any] = {}
    if facts.lat is not None and facts.lng is not None:
        changes["location"] = {
            "lat": facts.lat,
            "lng": facts.lng,
            "precision": "house",
            "source": "Booking.com property page map coordinates",
        }
    if facts.address:
        changes["address"] = facts.address
    if facts.photos:
        changes["photos"] = list(facts.photos)
    crib = read_crib(facts.crib_policy, crib_line)
    if crib is not None:
        changes["cot"] = {"status": crib.status, "quote": crib.quote}
        level = graded_cot_level(spec, crib)
        if level is not None:
            changes["graded"] = {"cot": {"level": level, "quote": crib.quote}}
    return changes


def to_listing_record(
    card: SearchCard, spec: Spec, fetched_at: str, currency: str
) -> dict[str, Any]:
    """Build a listing record from a search card.

    Parameters
    ----------
    card : SearchCard
        A card from a dated search, so the property is bookable for the trip.
    spec : Spec
        The trip spec.
    fetched_at : str
        ISO timestamp with a time zone offset.
    currency : str
        Three-letter code of the prices shown.

    Returns
    -------
    dict
        A record that `parse_listing` accepts. The stay price is the card's
        dated price with taxes not included in the total.
    """
    stay = f"{spec.trip.arrival} to {spec.trip.departure}"
    notes = "; ".join(
        part
        for part in (
            card.area,
            f"{card.km_from_center} km from downtown" if card.km_from_center else "",
            card.room,
            card.beds,
        )
        if part
    )
    record: dict[str, Any] = {
        "slug": f"booking-{card.slug}",
        "name": card.name,
        "url": card.url,
        "source": "booking",
        "platform_ids": {"booking": card.slug},
        "fetched_at": fetched_at,
        "currency": currency,
        "area": card.area,
        "notes": notes,
        "availability": {
            "status": "available",
            "method": "date_filtered_search",
            "evidence": f"Returned by a Booking.com search for {stay}",
            "checked_at": fetched_at,
        },
    }
    if card.image:
        record["photos"] = [card.image]
    if card.total:
        record["quotes"] = [
            {
                "kind": "booking_quote",
                "currency": currency,
                "quoted_at": fetched_at,
                "rent": float(card.total),
                "taxes_in_total": False,
                "url": card.url,
            }
        ]
    if card.room and card.beds:
        record["room_type"] = card.room
        record["bedrooms"] = [
            {"room": card.room, "beds": [card.beds], "quote": f"{card.room} {card.beds}"}
        ]
    return record
