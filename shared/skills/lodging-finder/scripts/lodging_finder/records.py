"""Record schemas for everything agents write during a trip.

One loader per record kind. Each collects every problem with dotted paths and
raises one `RecordError`. Graded fields carry a quote from the page they came
from, and judged verdicts carry independent evidence; the loaders enforce both.
"""

import datetime as dt
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lodging_finder import schema
from lodging_finder.spec import Spec

SOURCES = ("airbnb", "vrbo", "booking", "agency", "hotel", "direct", "other")
PROPERTY_TYPES = ("house", "apartment", "condo", "room", "hotel", "bnb", "cabin", "other")
AVAILABILITY_STATUSES = ("available", "unavailable", "partial", "unverified")
AVAILABILITY_METHODS = (
    "booking_quote",
    "calendar",
    "date_filtered_search",
    "rate_table_only",
    "inquiry_only",
)
STRONG_METHODS = ("booking_quote", "calendar", "date_filtered_search")
QUOTE_KINDS = ("booking_quote", "rate_table", "price_range", "inquiry_only")
COT_STATUSES = ("yes", "on_request", "no", "unknown")
PRECISIONS = ("house", "building", "street", "area", "unknown")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MEALS = ("breakfast", "lunch", "dinner")


class RecordError(ValueError):
    """Raised for a malformed record, carrying every problem found."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        lines = "\n".join(f"  {problem}" for problem in self.problems)
        super().__init__(f"invalid record:\n{lines}")


@dataclass(frozen=True)
class Evidence:
    """A quote and where it came from."""

    quote: str
    source: str
    independent: bool = False


@dataclass(frozen=True)
class Graded:
    """A graded field's level with the quote that supports it."""

    level: str
    quote: str


@dataclass(frozen=True)
class Bedroom:
    """One bedroom as listed, with the quote it was read from."""

    room: str
    beds: tuple[str, ...]
    quote: str
    building: str = "main"


@dataclass(frozen=True)
class Cot:
    """Crib or cot policy with its quote."""

    status: str
    quote: str


@dataclass(frozen=True)
class Availability:
    """What was seen about the trip dates, and how."""

    status: str
    method: str
    evidence: str
    checked_at: dt.datetime


@dataclass(frozen=True)
class Quote:
    """One price quote for the trip dates, in the quote's own currency."""

    kind: str
    currency: str
    quoted_at: dt.datetime
    rent: float | None = None
    cleaning: float | None = None
    other_fees: float | None = None
    taxes: float | None = None
    total: float | None = None
    taxes_in_total: bool = False
    rent_high: float | None = None
    nights: int | None = None
    url: str | None = None


@dataclass(frozen=True)
class Location:
    """Coordinates with their precision and where they came from."""

    lat: float
    lng: float
    precision: str
    source: str


@dataclass(frozen=True)
class Listing:
    """One listing on one channel."""

    slug: str
    name: str
    url: str
    source: str
    fetched_at: dt.datetime
    currency: str
    agent_id: str = ""
    other_urls: tuple[str, ...] = ()
    platform_ids: Mapping[str, str] = field(default_factory=dict)
    property_type: str = "other"
    area: str = ""
    region: str = ""
    address: str = ""
    complex: str = ""
    unit: str = ""
    location: Location | None = None
    weather_station: Location | None = None
    room_type: str = ""
    max_occupancy: int | None = None
    bedrooms: tuple[Bedroom, ...] = ()
    extra_sleeping: tuple[Bedroom, ...] = ()
    cot: Cot | None = None
    breakfast_included: bool | None = None
    meals_included: tuple[str, ...] = ()
    passes_included: tuple[str, ...] = ()
    floor: Graded | None = None
    lift: Graded | None = None
    registration_number: str = ""
    graded: Mapping[str, Graded] = field(default_factory=dict)
    availability: Availability | None = None
    quotes: tuple[Quote, ...] = ()
    min_stay_nights: int | None = None
    max_stay_nights: int | None = None
    arrival_days: tuple[str, ...] = ()
    departure_days: tuple[str, ...] = ()
    photos: tuple[str, ...] = ()
    notes: str = ""
    raw_paths: tuple[str, ...] = ()

    @property
    def completeness(self) -> int:
        """Count of filled fields, used to pick a base record when merging."""
        total = 0
        for value in self.__dict__.values():
            if value not in (None, "", (), {}, 0):
                total += 1
        return total


@dataclass(frozen=True)
class Verdict:
    """A judged criterion's result for a listing, complex, or unit."""

    criterion: str
    level: str
    evidence: tuple[Evidence, ...]
    verified_at: dt.datetime
    verifier: str = ""
    slug: str = ""
    complex: str = ""
    unit: str = ""
    by_building: Mapping[str, str] = field(default_factory=dict)

    @property
    def scope(self) -> str:
        """Whether the verdict is for a ``listing``, a ``unit``, or a ``complex``."""
        if self.slug:
            return "listing"
        return "unit" if self.unit else "complex"


@dataclass(frozen=True)
class Measurement:
    """A measured value for a listing, such as minutes to a feature."""

    slug: str
    measure: str
    value: float | None
    unit: str
    source: str
    precision: str
    computed_at: dt.datetime
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Patch:
    """A correction applied over a listing's fields."""

    slug: str
    set: Mapping[str, Any]
    unset: tuple[str, ...]
    reason: str
    by: str
    at: dt.datetime


@dataclass(frozen=True)
class Screened:
    """A listing looked at and ruled out."""

    name: str
    url: str
    reason: str
    criterion: str
    evidence: str
    checked_at: dt.datetime
    total: float | None = None
    slug: str = ""


@dataclass(frozen=True)
class SearchRecord:
    """A search run on one site, with the filters used."""

    site: str
    url: str
    filters: Mapping[str, Any]
    criteria: tuple[str, ...]
    run_at: dt.datetime
    results: int
    agent_id: str = ""


SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MEASURE_UNITS = ("minutes", "count", "meters", "level", "mm")


def _slug(problems: schema.Problems, value: Any, path: str) -> str:
    if not isinstance(value, str) or not SLUG_RE.match(value):
        problems.add(path, f"slug must be lowercase letters, digits and hyphens, found {value!r}")
        return ""
    return value


def _datetime(
    problems: schema.Problems, data: Mapping[str, Any], key: str, path: str
) -> dt.datetime:
    where = schema.join(path, key)
    value = data.get(key)
    if value is None:
        problems.add(where, "required")
        return dt.datetime.min
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value)
        except ValueError:
            problems.add(where, f"expected an ISO date and time, found {value!r}")
            return dt.datetime.min
    else:
        problems.add(where, f"expected an ISO date and time, found {value!r}")
        return dt.datetime.min
    if parsed.tzinfo is None:
        problems.add(where, "needs a time zone offset, such as 2027-01-12T09:30:00+01:00")
    return parsed


def _text(problems: schema.Problems, data: Mapping[str, Any], key: str, path: str) -> str:
    return schema.read(problems, data, key, path, "str", "")


def _strings(problems: schema.Problems, raw: Any, path: str) -> tuple[str, ...]:
    items = schema.sequence(problems, raw, path)
    for index, item in enumerate(items):
        if not isinstance(item, str):
            problems.add(schema.join(path, index), f"expected text, found {item!r}")
    return tuple(item for item in items if isinstance(item, str))


def _weekdays(problems: schema.Problems, raw: Any, path: str) -> tuple[str, ...]:
    days = _strings(problems, raw, path)
    for index, day in enumerate(days):
        if day not in WEEKDAYS:
            problems.add(schema.join(path, index), f"expected a lowercase weekday, found {day!r}")
    return days


def _bedrooms(problems: schema.Problems, raw: Any, path: str) -> tuple[Bedroom, ...]:
    rooms = []
    keys = ("room", "beds", "quote", "building")
    for index, item in enumerate(schema.sequence(problems, raw, path)):
        room_path = schema.join(path, index)
        data = schema.mapping(problems, item, room_path, keys, ("room", "beds", "quote"))
        beds_path = schema.join(room_path, "beds")
        beds = []
        for bed_index, bed in enumerate(schema.sequence(problems, data.get("beds"), beds_path)):
            if isinstance(bed, str) and bed.strip():
                beds.append(bed)
            else:
                problems.add(schema.join(beds_path, bed_index), "expected text")
        rooms.append(
            Bedroom(
                room=_text(problems, data, "room", room_path),
                beds=tuple(beds),
                quote=_text(problems, data, "quote", room_path),
                building=schema.read(problems, data, "building", room_path, "str", "main"),
            )
        )
    return tuple(rooms)


def _graded_value(problems: schema.Problems, raw: Any, path: str) -> Graded:
    data = schema.mapping(problems, raw, path, ("level", "value", "quote"))
    level = data.get("level", data.get("value"))
    if level is None:
        problems.add(schema.join(path, "level"), "required")
    text = schema.read(problems, data, "quote", path, "str", "")
    if str(level).lower() != "unknown" and not text:
        problems.add(schema.join(path, "quote"), "required for a graded value")
    return Graded(level=str(level) if level is not None else "", quote=text)


def _quote(problems: schema.Problems, raw: Any, path: str) -> Quote:
    keys = (
        "kind",
        "currency",
        "quoted_at",
        "rent",
        "cleaning",
        "other_fees",
        "taxes",
        "total",
        "taxes_in_total",
        "rent_high",
        "nights",
        "url",
    )
    data = schema.mapping(problems, raw, path, keys, ("kind", "currency", "quoted_at"))
    kind = schema.choice(problems, data, "kind", path, QUOTE_KINDS, "inquiry_only")
    currency = schema.read(problems, data, "currency", path, "str", "")
    amounts: dict[str, float | None] = {}
    for name in ("rent", "cleaning", "other_fees", "taxes", "total", "rent_high"):
        value = schema.read(problems, data, name, path, "num", None)
        if value is not None and value < 0:
            problems.add(schema.join(path, name), "must not be negative")
        amounts[name] = float(value) if value is not None else None
    if (
        kind in ("booking_quote", "rate_table")
        and amounts["total"] is None
        and amounts["rent"] is None
    ):
        problems.add(path, f"a {kind} needs a total or a rent")
    if kind == "price_range":
        low, high = amounts["rent"], amounts["rent_high"]
        if low is None or high is None:
            problems.add(path, "a price_range needs rent (the low end) and rent_high")
        elif high < low:
            problems.add(schema.join(path, "rent_high"), "must not be below rent")
    return Quote(
        kind=kind,
        currency=currency,
        quoted_at=_datetime(problems, data, "quoted_at", path),
        taxes_in_total=schema.read(problems, data, "taxes_in_total", path, "bool", False),
        nights=schema.read(problems, data, "nights", path, "int", None),
        url=schema.read(problems, data, "url", path, "str", None),
        **amounts,
    )


_LISTING_KEYS = (
    "slug",
    "name",
    "url",
    "source",
    "fetched_at",
    "currency",
    "agent_id",
    "other_urls",
    "platform_ids",
    "property_type",
    "area",
    "region",
    "address",
    "complex",
    "unit",
    "location",
    "weather_station",
    "room_type",
    "max_occupancy",
    "bedrooms",
    "extra_sleeping",
    "cot",
    "breakfast_included",
    "meals_included",
    "passes_included",
    "floor",
    "lift",
    "registration_number",
    "graded",
    "availability",
    "quotes",
    "min_stay_nights",
    "max_stay_nights",
    "arrival_days",
    "departure_days",
    "photos",
    "notes",
    "raw_paths",
)

# Fields a patch may set; identity and provenance stay fixed
PATCHABLE = tuple(key for key in _LISTING_KEYS if key not in ("slug", "fetched_at"))


def _location(problems: schema.Problems, raw: Any, path: str) -> Location | None:
    if raw is None:
        return None
    keys = ("lat", "lng", "precision", "source")
    data = schema.mapping(problems, raw, path, keys, keys)
    lat = schema.read(problems, data, "lat", path, "num", 0.0)
    lng = schema.read(problems, data, "lng", path, "num", 0.0)
    if not -90 <= lat <= 90:
        problems.add(schema.join(path, "lat"), "must be between -90 and 90")
    if not -180 <= lng <= 180:
        problems.add(schema.join(path, "lng"), "must be between -180 and 180")
    return Location(
        float(lat),
        float(lng),
        schema.choice(problems, data, "precision", path, PRECISIONS, "unknown"),
        _text(problems, data, "source", path),
    )


def _cot(problems: schema.Problems, raw: Any, path: str) -> Cot | None:
    if raw is None:
        return None
    data = schema.mapping(problems, raw, path, ("status", "quote"), ("status",))
    status = schema.choice(problems, data, "status", path, COT_STATUSES, "unknown")
    text = _text(problems, data, "quote", path)
    if status != "unknown" and not text:
        problems.add(schema.join(path, "quote"), "required when the status is not unknown")
    return Cot(status, text)


def _availability(problems: schema.Problems, raw: Any, path: str) -> Availability | None:
    if raw is None:
        return None
    keys = ("status", "method", "evidence", "checked_at")
    data = schema.mapping(problems, raw, path, keys, keys)
    return Availability(
        status=schema.choice(problems, data, "status", path, AVAILABILITY_STATUSES, "unverified"),
        method=schema.choice(problems, data, "method", path, AVAILABILITY_METHODS, "inquiry_only"),
        evidence=_text(problems, data, "evidence", path),
        checked_at=_datetime(problems, data, "checked_at", path),
    )


def _platform_ids(problems: schema.Problems, raw: Any, path: str) -> dict[str, str]:
    if raw is None:
        return {}
    if isinstance(raw, dict) and all(
        isinstance(key, str) and isinstance(value, (str, int)) for key, value in raw.items()
    ):
        return {key: str(value) for key, value in raw.items()}
    problems.add(path, "expected a mapping of site to id")
    return {}


def parse_listing(raw: Any, path: str = "listing") -> Listing:
    """Validate one listing record.

    Parameters
    ----------
    raw : mapping
        The record as loaded from JSON.
    path : str, optional
        Name used as the prefix of problem paths.

    Returns
    -------
    Listing
        The validated record.

    Raises
    ------
    RecordError
        If any field is malformed. The error lists every problem.
    """
    problems = schema.Problems()
    data = schema.mapping(problems, raw, path, _LISTING_KEYS, ("slug", "name", "url", "source"))

    # An empty string means the same as a missing optional field
    data = {key: value for key, value in data.items() if value != ""}
    currency = schema.read(problems, data, "currency", path, "str", "")
    if currency and not (len(currency) == 3 and currency.isupper()):
        message = f"expected a three-letter code, found {currency!r}"
        problems.add(schema.join(path, "currency"), message)

    graded: dict[str, Graded] = {}
    graded_path = schema.join(path, "graded")
    raw_graded = data.get("graded")
    if isinstance(raw_graded, dict):
        for key, value in raw_graded.items():
            graded[str(key)] = _graded_value(problems, value, schema.join(graded_path, str(key)))
    elif raw_graded is not None:
        problems.add(graded_path, f"expected a mapping, found {type(raw_graded).__name__}")

    quotes_path = schema.join(path, "quotes")
    quotes = tuple(
        _quote(problems, item, schema.join(quotes_path, index))
        for index, item in enumerate(schema.sequence(problems, data.get("quotes"), quotes_path))
    )

    stays: dict[str, int | None] = {}
    for name in ("min_stay_nights", "max_stay_nights", "max_occupancy"):
        value = schema.read(problems, data, name, path, "int", None)
        if value is not None and value < 1:
            problems.add(schema.join(path, name), "must be 1 or more")
        stays[name] = value

    meals_path = schema.join(path, "meals_included")
    meals = _strings(problems, data.get("meals_included"), meals_path)
    for index, meal in enumerate(meals):
        if meal not in MEALS:
            problems.add(schema.join(meals_path, index), f"expected one of {', '.join(MEALS)}")

    listing = Listing(
        slug=_slug(problems, data.get("slug"), schema.join(path, "slug")),
        name=_text(problems, data, "name", path),
        url=_text(problems, data, "url", path),
        source=schema.choice(problems, data, "source", path, SOURCES, "other"),
        fetched_at=_datetime(problems, data, "fetched_at", path),
        currency=currency,
        agent_id=schema.read(problems, data, "agent_id", path, "str", ""),
        other_urls=_strings(problems, data.get("other_urls"), schema.join(path, "other_urls")),
        platform_ids=_platform_ids(
            problems, data.get("platform_ids"), schema.join(path, "platform_ids")
        ),
        property_type=schema.choice(problems, data, "property_type", path, PROPERTY_TYPES, "other"),
        area=schema.read(problems, data, "area", path, "str", ""),
        region=schema.read(problems, data, "region", path, "str", ""),
        address=schema.read(problems, data, "address", path, "str", ""),
        complex=schema.read(problems, data, "complex", path, "str", ""),
        unit=schema.read(problems, data, "unit", path, "str", ""),
        location=_location(problems, data.get("location"), schema.join(path, "location")),
        weather_station=_location(
            problems, data.get("weather_station"), schema.join(path, "weather_station")
        ),
        room_type=schema.read(problems, data, "room_type", path, "str", ""),
        max_occupancy=stays["max_occupancy"],
        bedrooms=_bedrooms(problems, data.get("bedrooms"), schema.join(path, "bedrooms")),
        extra_sleeping=_bedrooms(
            problems, data.get("extra_sleeping"), schema.join(path, "extra_sleeping")
        ),
        cot=_cot(problems, data.get("cot"), schema.join(path, "cot")),
        breakfast_included=schema.read(problems, data, "breakfast_included", path, "bool", None),
        meals_included=meals,
        passes_included=_strings(
            problems, data.get("passes_included"), schema.join(path, "passes_included")
        ),
        floor=_graded_value(problems, data["floor"], schema.join(path, "floor"))
        if data.get("floor") is not None
        else None,
        lift=_graded_value(problems, data["lift"], schema.join(path, "lift"))
        if data.get("lift") is not None
        else None,
        registration_number=schema.read(problems, data, "registration_number", path, "str", ""),
        graded=graded,
        availability=_availability(
            problems, data.get("availability"), schema.join(path, "availability")
        ),
        quotes=quotes,
        min_stay_nights=stays["min_stay_nights"],
        max_stay_nights=stays["max_stay_nights"],
        arrival_days=_weekdays(
            problems, data.get("arrival_days"), schema.join(path, "arrival_days")
        ),
        departure_days=_weekdays(
            problems, data.get("departure_days"), schema.join(path, "departure_days")
        ),
        photos=_strings(problems, data.get("photos"), schema.join(path, "photos")),
        notes=schema.read(problems, data, "notes", path, "str", ""),
        raw_paths=_strings(problems, data.get("raw_paths"), schema.join(path, "raw_paths")),
    )
    if problems.items:
        raise RecordError(problems.items)
    return listing


def parse_verdict(raw: Any, path: str = "verdict") -> Verdict:
    """Validate a verification, complex, or unit verdict.

    A verdict names a judged or graded criterion and the level the evidence
    supports. Unless the level is ``unknown``, it needs at least one quote and
    at least one independent source, meaning a source other than the listing's
    own description.

    Parameters
    ----------
    raw : mapping
        The record as loaded from JSON.
    path : str, optional
        Name used as the prefix of problem paths.

    Returns
    -------
    Verdict
        The validated verdict.

    Raises
    ------
    RecordError
        If the verdict is malformed or lacks the evidence its level needs.
    """
    problems = schema.Problems()
    keys = (
        "slug",
        "complex",
        "unit",
        "criterion",
        "level",
        "evidence",
        "verified_at",
        "verifier",
        "by_building",
    )
    data = schema.mapping(problems, raw, path, keys, ("criterion", "level", "evidence"))
    slug = schema.read(problems, data, "slug", path, "str", "")
    complex_name = schema.read(problems, data, "complex", path, "str", "")
    unit = schema.read(problems, data, "unit", path, "str", "")
    if not slug and not complex_name:
        problems.add(path, "needs a slug, or a complex (with an optional unit)")
    if slug and complex_name:
        problems.add(path, "give a slug or a complex, not both")
    if unit and not complex_name:
        problems.add(schema.join(path, "unit"), "a unit verdict also needs its complex")

    level = schema.read(problems, data, "level", path, "str", "")
    evidence = []
    evidence_path = schema.join(path, "evidence")
    for index, item in enumerate(schema.sequence(problems, data.get("evidence"), evidence_path)):
        item_path = schema.join(evidence_path, index)
        entry = schema.mapping(
            problems, item, item_path, ("quote", "source", "independent"), ("quote", "source")
        )
        evidence.append(
            Evidence(
                quote=_text(problems, entry, "quote", item_path),
                source=_text(problems, entry, "source", item_path),
                independent=schema.read(problems, entry, "independent", item_path, "bool", False),
            )
        )
    if level.lower() != "unknown":
        if not evidence:
            problems.add(evidence_path, "needs at least one quote unless the level is unknown")
        elif not any(item.independent for item in evidence):
            problems.add(
                evidence_path,
                "needs one independent source; a listing's own description does not count",
            )

    by_building: dict[str, str] = {}
    raw_buildings = data.get("by_building")
    if raw_buildings is not None:
        if isinstance(raw_buildings, dict) and all(
            isinstance(v, str) for v in raw_buildings.values()
        ):
            by_building = {str(k): v for k, v in raw_buildings.items()}
        else:
            problems.add(
                schema.join(path, "by_building"), "expected a mapping of building to level"
            )

    verdict = Verdict(
        criterion=schema.read(problems, data, "criterion", path, "str", ""),
        level=level,
        evidence=tuple(evidence),
        verified_at=_datetime(problems, data, "verified_at", path),
        verifier=schema.read(problems, data, "verifier", path, "str", ""),
        slug=slug,
        complex=complex_name,
        unit=unit,
        by_building=by_building,
    )
    if problems.items:
        raise RecordError(problems.items)
    return verdict


def parse_measurement(raw: Any, path: str = "measurement") -> Measurement:
    """Validate a measurement record.

    Parameters
    ----------
    raw : mapping
        The record as loaded from JSON.
    path : str, optional
        Name used as the prefix of problem paths.

    Returns
    -------
    Measurement
        The validated measurement. A null ``value`` means unknown.

    Raises
    ------
    RecordError
        If the record is malformed.
    """
    problems = schema.Problems()
    keys = ("slug", "measure", "value", "unit", "source", "precision", "computed_at", "detail")
    data = schema.mapping(
        problems, raw, path, keys, ("slug", "measure", "unit", "source", "computed_at")
    )
    detail = data.get("detail") or {}
    if not isinstance(detail, dict):
        problems.add(schema.join(path, "detail"), "expected a mapping")
        detail = {}
    measurement = Measurement(
        slug=_slug(problems, data.get("slug"), schema.join(path, "slug")),
        measure=_text(problems, data, "measure", path),
        value=schema.read(problems, data, "value", path, "num", None),
        unit=schema.choice(problems, data, "unit", path, MEASURE_UNITS, "minutes"),
        source=_text(problems, data, "source", path),
        precision=schema.choice(problems, data, "precision", path, PRECISIONS, "unknown"),
        computed_at=_datetime(problems, data, "computed_at", path),
        detail=detail,
    )
    if problems.items:
        raise RecordError(problems.items)
    return measurement


def parse_patch(raw: Any, path: str = "patch") -> Patch:
    """Validate one patch entry.

    Parameters
    ----------
    raw : mapping
        The entry as loaded from JSON.
    path : str, optional
        Name used as the prefix of problem paths.

    Returns
    -------
    Patch
        The validated patch.

    Raises
    ------
    RecordError
        If the entry is malformed or touches a field a patch may not change.
    """
    problems = schema.Problems()
    data = schema.mapping(
        problems,
        raw,
        path,
        ("slug", "set", "unset", "reason", "by", "at"),
        ("slug", "reason", "at"),
    )
    changes = data.get("set") or {}
    if not isinstance(changes, dict):
        problems.add(schema.join(path, "set"), "expected a mapping")
        changes = {}
    unset = _strings(problems, data.get("unset"), schema.join(path, "unset"))
    if not changes and not unset:
        problems.add(path, "needs set or unset")
    for key in [*changes, *unset]:
        if key not in PATCHABLE:
            problems.add(
                path, f"{key!r} cannot be patched; patchable fields: {', '.join(PATCHABLE)}"
            )
    patch = Patch(
        slug=_slug(problems, data.get("slug"), schema.join(path, "slug")),
        set=changes,
        unset=unset,
        reason=_text(problems, data, "reason", path),
        by=schema.read(problems, data, "by", path, "str", ""),
        at=_datetime(problems, data, "at", path),
    )
    if problems.items:
        raise RecordError(problems.items)
    return patch


def parse_screened(raw: Any, path: str = "screened") -> Screened:
    """Validate one screened-out entry.

    Every rejection names the criterion it failed and the evidence.

    Parameters
    ----------
    raw : mapping
        The entry as loaded from a JSON line.
    path : str, optional
        Name used as the prefix of problem paths.

    Returns
    -------
    Screened
        The validated entry.

    Raises
    ------
    RecordError
        If the entry is malformed.
    """
    problems = schema.Problems()
    keys = ("name", "url", "reason", "criterion", "evidence", "checked_at", "total", "slug")
    required = ("name", "url", "reason", "criterion", "evidence", "checked_at")
    data = schema.mapping(problems, raw, path, keys, required)
    screened = Screened(
        name=_text(problems, data, "name", path),
        url=_text(problems, data, "url", path),
        reason=_text(problems, data, "reason", path),
        criterion=_text(problems, data, "criterion", path),
        evidence=_text(problems, data, "evidence", path),
        checked_at=_datetime(problems, data, "checked_at", path),
        total=schema.read(problems, data, "total", path, "num", None),
        slug=schema.read(problems, data, "slug", path, "str", ""),
    )
    if problems.items:
        raise RecordError(problems.items)
    return screened


def parse_search(raw: Any, path: str = "search") -> SearchRecord:
    """Validate one search record.

    A search lists the filters it used and the criterion ids those filters
    stand for, so a spec change can flag which searches to rerun.

    Parameters
    ----------
    raw : mapping
        The record as loaded from JSON.
    path : str, optional
        Name used as the prefix of problem paths.

    Returns
    -------
    SearchRecord
        The validated record.

    Raises
    ------
    RecordError
        If the record is malformed.
    """
    problems = schema.Problems()
    keys = ("site", "url", "filters", "criteria", "run_at", "results", "agent_id")
    data = schema.mapping(
        problems, raw, path, keys, ("site", "url", "filters", "run_at", "results")
    )
    filters = data.get("filters")
    if filters is not None and not isinstance(filters, dict):
        problems.add(schema.join(path, "filters"), "expected a mapping of filter to value")
        filters = {}
    search = SearchRecord(
        site=_text(problems, data, "site", path),
        url=_text(problems, data, "url", path),
        filters=filters or {},
        criteria=_strings(problems, data.get("criteria"), schema.join(path, "criteria")),
        run_at=_datetime(problems, data, "run_at", path),
        results=schema.read(problems, data, "results", path, "int", 0),
        agent_id=schema.read(problems, data, "agent_id", path, "str", ""),
    )
    if problems.items:
        raise RecordError(problems.items)
    return search


def check_listing_against_spec(listing: Listing, spec: Spec) -> list[str]:
    """Return problems where a listing's graded fields disagree with the spec.

    Parameters
    ----------
    listing : Listing
        A validated listing.
    spec : Spec
        The trip spec.

    Returns
    -------
    list of str
        One message per graded field naming an unknown criterion or level.
    """
    problems = []
    by_id = {criterion.id: criterion for criterion in spec.criteria}
    for key, value in listing.graded.items():
        criterion = by_id.get(key)
        if criterion is None:
            problems.append(f"graded.{key}: no criterion with this id in the spec")
            continue
        labels = {level.label for level in criterion.levels}
        if labels and value.level != "unknown" and value.level not in labels:
            options = ", ".join(sorted(labels))
            problems.append(f"graded.{key}: {value.level!r} is not a level of {key} ({options})")
    return problems


def read_json(path: Path) -> Any:
    """Read a JSON file, raising ``RecordError`` for unreadable content.

    Parameters
    ----------
    path : path-like
        File to read.

    Returns
    -------
    object
        The decoded JSON value.

    Raises
    ------
    RecordError
        If the file is not valid JSON.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise RecordError([f"{path}: not valid JSON ({err})"]) from err


def measurement_to_dict(measurement: Measurement) -> dict[str, Any]:
    """Return a measurement as a JSON-ready mapping.

    Parameters
    ----------
    measurement : Measurement
        The measurement to write.

    Returns
    -------
    dict
        Fields that `parse_measurement` reads back.
    """
    return {
        "slug": measurement.slug,
        "measure": measurement.measure,
        "value": measurement.value,
        "unit": measurement.unit,
        "source": measurement.source,
        "precision": measurement.precision,
        "computed_at": measurement.computed_at.isoformat(timespec="seconds"),
        "detail": dict(measurement.detail),
    }
