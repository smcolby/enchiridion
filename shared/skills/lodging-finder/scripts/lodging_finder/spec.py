"""Load and validate ``trip.yaml``, the only input the engine reads about a trip.

The loader collects every problem it finds and raises one `SpecError` listing
them with dotted paths, so a spec can be fixed in one pass. Regional notes are
never read here; values the engine needs are copied into the spec with a
``source`` pointing back at the note.
"""

import datetime as dt
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

MODES = ("foot", "bike", "car", "transit")
MOVING_MODES = ("foot", "bike", "car")
TRANSIT_USES = ("main", "occasional")
LIMIT_UNITS = ("per_stay", "per_night", "per_person_night", "per_couple_night")
TAX_KINDS = ("percent", "per_person_night", "per_stay")
TAX_BASES = ("rent", "rent_cleaning")
PASS_UNITS = ("person", "person_day", "stay")
MEALS = ("breakfast", "lunch", "dinner")
PASS_RULES = ("purchase_price", "none")
DEDUCTION_PEOPLE = ("adults", "all")
MOBILITY = ("stairs", "steps", "distance")
LEVEL_CLASSES = ("good", "okay", "poor", "bad")
CRITERION_KINDS = (
    "check",
    "distance_to",
    "distance_away",
    "area",
    "graded",
    "judged",
    "display",
    "deduction",
    "off",
)
BUILTIN_CHECKS = ("availability", "party_fit", "drive_up")
BUILTIN_FACTORS = (
    "price",
    "availability",
    "beds",
    "type",
    "restaurants",
    "groceries",
    "transit",
    "weather",
)
DISPLAY_EXTRAS = ("elevation", "floor_lift", "registration_number")
MAX_TAGS = 8
ADULT_AGE = 18
INFANT_AGE = 1

# Price is shown as a colored band, never as a tag
TAG_EXCLUDED_FACTORS = ("price",)

DEFAULT_WEIGHTS = {
    "price": 5.0,
    "restaurants": 3.0,
    "groceries": 3.0,
    "weather": 2.0,
    "beds": 2.0,
    "availability": 2.0,
    "type": 1.0,
}
TRANSIT_WEIGHTS = {"main": 3.0, "occasional": 1.0}
DEFAULT_CRITERION_WEIGHT = 3.0

# Fallback minutes per mode for a feature that names none
DEFAULT_MINUTES = {"foot": 15, "bike": 15, "car": 30}
FOOD_MINUTES = {
    "restaurants": {"foot": 10, "bike": 10, "car": 5},
    "groceries": {"foot": 10, "bike": 10, "car": 15},
}
FOOD_OSM = {
    "restaurants": (
        "amenity=restaurant",
        "amenity=cafe",
        "amenity=fast_food",
        "amenity=food_court",
    ),
    "groceries": ("shop=supermarket", "shop=grocery", "shop=greengrocer", "shop=wholesale"),
}
FOOD_LABELS = {"restaurants": "Restaurants", "groceries": "Groceries"}

GREEN_FRACTION = 5 / 6
DEFAULT_WALK_KMH = 4.8
DEFAULT_BIKE_KMH = 15.0

_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_OSM_RE = re.compile(r"^[a-z_:]+=[^\s=]+$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
_REQUIRED: Any = object()


class SpecError(ValueError):
    """Raised for an invalid trip spec, carrying every problem found.

    Attributes
    ----------
    problems : list of str
        One ``dotted.path: message`` entry per problem.
    """

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        lines = "\n".join(f"  {problem}" for problem in self.problems)
        super().__init__(f"invalid trip spec:\n{lines}")


class UnknownCurrencyError(ValueError):
    """Raised when a quote's currency has no exchange rate in the spec."""


@dataclass(frozen=True)
class Trip:
    """Dates and arrival handling."""

    name: str
    arrival: dt.date
    departure: dt.date
    check_arrival_day: bool
    month_booking_ok: bool

    @property
    def nights(self) -> int:
        """Number of nights, with the departure date as the last day."""
        return (self.departure - self.arrival).days

    @property
    def arrival_weekday(self) -> str:
        """Lowercase weekday name of the arrival date."""
        return _WEEKDAYS[self.arrival.weekday()]


@dataclass(frozen=True)
class Group:
    """One sleeping group in the party, such as a couple with a baby.

    ``beds`` lists how many people each required bed must take, so a couple is
    ``(2,)``. ``children`` holds ages. ``cot`` means a crib or cot is needed.
    """

    id: str
    label: str
    adults: int
    children: tuple[int, ...]
    infants: int
    beds: tuple[int, ...]
    cot: bool
    note: str = ""


@dataclass(frozen=True)
class BedEquivalent:
    """A local bed-type name and how many people it sleeps."""

    name: str
    sleeps: int
    source: str


@dataclass(frozen=True)
class Party:
    """Who is travelling and how the engine counts them."""

    groups: tuple[Group, ...]
    mobility: tuple[str, ...]
    count_infants: bool
    deduction_people: str
    bed_equivalents: tuple[BedEquivalent, ...]

    @property
    def adults(self) -> int:
        """Total adults."""
        return sum(group.adults for group in self.groups)

    @property
    def children(self) -> int:
        """Total children, not counting infants."""
        return sum(len(group.children) for group in self.groups)

    @property
    def infants(self) -> int:
        """Total infants."""
        return sum(group.infants for group in self.groups)

    @property
    def occupancy(self) -> int:
        """Guests counted toward occupancy and per-person limits."""
        return self.adults + self.children + (self.infants if self.count_infants else 0)

    @property
    def deduction_count(self) -> int:
        """People whose included meals and passes are deducted."""
        if self.deduction_people == "adults":
            return self.adults
        return self.adults + self.children + self.infants

    def guest_ages(self) -> list[int]:
        """Return one age per guest, using the adult and infant sentinels."""
        ages = [ADULT_AGE] * self.adults
        ages.extend(age for group in self.groups for age in group.children)
        ages.extend([INFANT_AGE] * self.infants)
        return ages


@dataclass(frozen=True)
class Travel:
    """How the party gets around, with the thresholds that follow from it."""

    modes: tuple[str, ...]
    transit_use: str | None
    drive_up_required: bool
    walk_kmh: float
    bike_kmh: float
    minutes: Mapping[str, int]


@dataclass(frozen=True)
class TaxRule:
    """A tax or fee, charged by one of three formulas."""

    id: str
    kind: str
    amount: float
    base: str | None
    exempt_under_age: int | None
    included_in_headline: bool
    placeholder: bool
    source: str

    def charge(self, *, rent: float, cleaning: float, ages: Sequence[int], nights: int) -> float:
        """Return the tax for one stay.

        Parameters
        ----------
        rent : float
            Rent for the whole stay in the report currency.
        cleaning : float
            Cleaning fee for the stay.
        ages : sequence of int
            Age of every guest, used for exemptions.
        nights : int
            Number of nights.

        Returns
        -------
        float
            Tax amount in the report currency.
        """
        if self.kind == "percent":
            base = rent + cleaning if self.base == "rent_cleaning" else rent
            return base * self.amount / 100
        if self.kind == "per_stay":
            return self.amount
        threshold = self.exempt_under_age
        payers = [age for age in ages if threshold is None or age >= threshold]
        return self.amount * len(payers) * nights


@dataclass(frozen=True)
class Pass:
    """A guest card or pass with a purchase price."""

    id: str
    label: str
    price: float
    per: str
    source: str


@dataclass(frozen=True)
class ExchangeRate:
    """Report-currency units per one unit of ``currency`` on ``date``."""

    currency: str
    rate: float
    date: dt.date
    source: str


@dataclass(frozen=True)
class PriceBands:
    """Upper edge of each price band; red ends at the budget limit."""

    green: float
    yellow: float
    orange: float
    red: float


@dataclass(frozen=True)
class Budget:
    """Limit, report currency, taxes, deductions, and exchange rates."""

    limit_amount: float
    limit_unit: str
    currency: str
    total_limit: float
    green_cutoff: float
    taxes: tuple[TaxRule, ...]
    meal_rates: Mapping[str, float]
    card_rule: str
    passes: tuple[Pass, ...]
    exchange_rates: tuple[ExchangeRate, ...]

    def bands(self) -> PriceBands:
        """Return green up to the cutoff, then thirds up to the limit."""
        step = (self.total_limit - self.green_cutoff) / 3
        return PriceBands(
            green=self.green_cutoff,
            yellow=self.green_cutoff + step,
            orange=self.green_cutoff + 2 * step,
            red=self.total_limit,
        )

    def convert(self, amount: float, currency: str) -> float:
        """Convert a quote to the report currency using the recorded rate.

        Parameters
        ----------
        amount : float
            Amount in ``currency``.
        currency : str
            Three-letter currency code of the quote.

        Returns
        -------
        float
            Amount in the report currency.

        Raises
        ------
        UnknownCurrencyError
            If ``currency`` differs from the report currency and has no rate.
        """
        if currency == self.currency:
            return amount
        for rate in self.exchange_rates:
            if rate.currency == currency:
                return amount * rate.rate
        raise UnknownCurrencyError(f"no exchange rate for {currency} in the spec")


@dataclass(frozen=True)
class Factor:
    """A built-in factor with its switch and weight."""

    name: str
    enabled: bool
    weight: float


@dataclass(frozen=True)
class Feature:
    """A mappable thing distances are measured to or away from."""

    id: str
    label: str
    osm: tuple[str, ...]
    point: tuple[float, float] | None
    minutes: Mapping[str, int]
    builtin: bool


@dataclass(frozen=True)
class Area:
    """A mapped boundary used by inside-or-outside rules."""

    id: str
    label: str
    relation: int | None
    polygon: tuple[tuple[float, float], ...]
    source: str


@dataclass(frozen=True)
class Level:
    """One level of a graded amenity or judged criterion."""

    label: str
    cls: str
    points: float
    reject: bool = False


@dataclass(frozen=True)
class Step:
    """One step of a stepped scoring rule."""

    limit: float
    cls: str
    points: float


@dataclass(frozen=True)
class Scoring:
    """A stepped or straight-line scoring rule.

    ``steps`` read lower-is-better for a nearest measure (value at most
    ``limit``) and higher-is-better for a count (value at least ``limit``).
    ``linear`` is ``(best, worst)``: full score at best, none at worst.
    """

    steps: tuple[Step, ...] = ()
    linear: tuple[float, float] | None = None


@dataclass(frozen=True)
class Condition:
    """Apply a criterion only when (or unless) another criterion has a level."""

    mode: str
    criterion: str
    levels: tuple[str, ...]


@dataclass(frozen=True)
class Criterion:
    """One entry of the spec's criteria list."""

    id: str
    kind: str
    label: str
    rule: Mapping[str, Any]
    weight: float
    required: bool
    levels: tuple[Level, ...]
    scoring: Scoring | None
    condition: Condition | None

    @property
    def scored(self) -> bool:
        """Whether the criterion contributes to the match score."""
        return self.weight > 0 and self.kind not in ("display", "deduction", "off", "check")

    @property
    def tag_eligible(self) -> bool:
        """Whether the criterion qualifies for a tag."""
        if self.kind in ("check", "deduction", "off"):
            return False
        if self.kind in ("judged", "display"):
            return bool(self.levels)
        return True


@dataclass(frozen=True)
class Display:
    """Tags, photo strip, and extra fields."""

    tags: tuple[str, ...] | None
    photo_strip: int
    show: tuple[str, ...]


@dataclass(frozen=True)
class TagProposal:
    """The tags to show and the qualifying factors left in the card details."""

    tags: tuple[str, ...]
    overflow: tuple[str, ...]


@dataclass(frozen=True)
class Spec:
    """A validated trip spec."""

    trip: Trip
    party: Party
    travel: Travel
    budget: Budget
    factors: Mapping[str, Factor]
    features: Mapping[str, Feature]
    areas: Mapping[str, Area]
    criteria: tuple[Criterion, ...]
    display: Display
    include_sources: tuple[str, ...]
    avoid_sources: tuple[str, ...]
    language: str
    audience: str
    raw: Mapping[str, Any] = field(repr=False, default_factory=dict)

    def criterion(self, criterion_id: str) -> Criterion:
        """Return a criterion by id, raising ``KeyError`` if absent."""
        for criterion in self.criteria:
            if criterion.id == criterion_id:
                return criterion
        raise KeyError(criterion_id)

    @property
    def shows_floor_and_lift(self) -> bool:
        """Whether floor and lift are shown and checked."""
        return bool(self.party.mobility) or "floor_lift" in self.display.show

    def meal_value(self, meal: str) -> float:
        """Return the deduction for one included meal across the stay."""
        rate = self.budget.meal_rates.get(meal, 0.0)
        return rate * self.party.deduction_count * self.trip.nights

    def pass_value(self, pass_id: str) -> float:
        """Return the deduction for one included pass, or 0 when passes are not deducted."""
        if self.budget.card_rule == "none":
            return 0.0
        for item in self.budget.passes:
            if item.id == pass_id:
                people = self.party.deduction_count
                if item.per == "person":
                    return item.price * people
                if item.per == "person_day":
                    return item.price * people * self.trip.nights
                return item.price
        raise KeyError(pass_id)

    def tag_candidates(self) -> list[tuple[str, float]]:
        """Return qualifying factors as ``(id, weight)`` ordered by weight, then spec order."""
        found: list[tuple[str, float]] = []
        for name, factor in self.factors.items():
            if factor.enabled and name not in TAG_EXCLUDED_FACTORS:
                found.append((name, factor.weight))
        for criterion in self.criteria:
            if criterion.tag_eligible:
                found.append((criterion.id, criterion.weight))
        return sorted(found, key=lambda item: -item[1])

    def propose_tags(self) -> TagProposal:
        """Propose the eight highest-weighted qualifying factors as tags."""
        ordered = [name for name, _ in self.tag_candidates()]
        return TagProposal(tuple(ordered[:MAX_TAGS]), tuple(ordered[MAX_TAGS:]))

    @property
    def tags(self) -> tuple[str, ...]:
        """Tags to show: the user's choice when present, else the proposal."""
        if self.display.tags is not None:
            return self.display.tags
        return self.propose_tags().tags


class _Problems:
    """Collect problems with their paths."""

    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, path: str, message: str) -> None:
        self.items.append(f"{path}: {message}")


def _join(path: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else key


def _mapping(
    problems: _Problems,
    value: Any,
    path: str,
    allowed: Sequence[str],
    required: Sequence[str] = (),
) -> dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        problems.add(path, f"expected a mapping, found {type(value).__name__}")
        return {}
    for key in value:
        if key not in allowed:
            problems.add(_join(path, str(key)), f"unknown key; allowed keys: {', '.join(allowed)}")
    for key in required:
        if key not in value or value[key] is None:
            problems.add(_join(path, key), "required")
    return value


def _sequence(problems: _Problems, value: Any, path: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        problems.add(path, f"expected a list, found {type(value).__name__}")
        return []
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _coerce_date(value: Any) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return None
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


_KINDS: dict[str, tuple[Callable[[Any], bool], str]] = {
    "str": (lambda v: isinstance(v, str) and v.strip() != "", "a non-empty string"),
    "int": (lambda v: isinstance(v, int) and not isinstance(v, bool), "a whole number"),
    "num": (_is_number, "a number"),
    "bool": (lambda v: isinstance(v, bool), "true or false"),
    "date": (lambda v: _coerce_date(v) is not None, "a date such as 2027-08-16"),
}


def _read(
    problems: _Problems,
    mapping: Mapping[str, Any],
    key: str,
    path: str,
    kind: str,
    default: Any = _REQUIRED,
) -> Any:
    where = _join(path, key)
    value = mapping.get(key)
    if value is None:
        if default is _REQUIRED:
            if key not in mapping:
                problems.add(where, "required")
            else:
                problems.add(where, "must not be empty")
            return None
        return default
    check, expected = _KINDS[kind]
    if not check(value):
        problems.add(where, f"expected {expected}, found {value!r}")
        return default if default is not _REQUIRED else None
    if kind == "date":
        return _coerce_date(value)
    return value


def _choice(
    problems: _Problems,
    mapping: Mapping[str, Any],
    key: str,
    path: str,
    choices: Sequence[str],
    default: Any = _REQUIRED,
) -> Any:
    value = _read(problems, mapping, key, path, "str", default)
    if value is not None and value is not default and value not in choices:
        problems.add(_join(path, key), f"expected one of {', '.join(choices)}, found {value!r}")
        return default if default is not _REQUIRED else None
    return value


def _identifier(problems: _Problems, value: Any, path: str) -> str:
    if not isinstance(value, str) or not _ID_RE.match(value):
        problems.add(path, f"id must be lowercase letters, digits and underscores, found {value!r}")
        return ""
    return value


def _parse_trip(problems: _Problems, raw: Any) -> Trip:
    path = "trip"
    keys = ("name", "arrival", "departure", "check_arrival_day", "month_booking_ok")
    data = _mapping(problems, raw, path, keys, ("name", "arrival", "departure"))
    name = _read(problems, data, "name", path, "str") or ""
    arrival = _read(problems, data, "arrival", path, "date")
    departure = _read(problems, data, "departure", path, "date")
    if arrival and departure and departure <= arrival:
        problems.add("trip.departure", "must be after trip.arrival")
    placeholder = dt.date.min
    return Trip(
        name=name,
        arrival=arrival or placeholder,
        departure=departure or placeholder,
        check_arrival_day=_read(problems, data, "check_arrival_day", path, "bool", True),
        month_booking_ok=_read(problems, data, "month_booking_ok", path, "bool", False),
    )


def _parse_group(problems: _Problems, raw: Any, path: str) -> Group:
    keys = ("id", "label", "adults", "children", "infants", "sleeping")
    data = _mapping(problems, raw, path, keys, ("id", "adults", "sleeping"))
    group_id = _identifier(problems, data.get("id"), _join(path, "id"))
    adults = _read(problems, data, "adults", path, "int")
    infants = _read(problems, data, "infants", path, "int", 0)
    children: list[int] = []
    for index, age in enumerate(_sequence(problems, data.get("children"), _join(path, "children"))):
        if not isinstance(age, int) or isinstance(age, bool) or not 0 <= age < ADULT_AGE:
            problems.add(
                _join(_join(path, "children"), index), f"expected an age under 18, found {age!r}"
            )
        else:
            children.append(age)
    for label, value in (("adults", adults), ("infants", infants)):
        if isinstance(value, int) and value < 0:
            problems.add(_join(path, label), "must not be negative")

    sleeping_path = _join(path, "sleeping")
    sleeping = _mapping(
        problems, data.get("sleeping"), sleeping_path, ("beds", "cot", "note"), ("beds",)
    )
    beds: list[int] = []
    for index, size in enumerate(
        _sequence(problems, sleeping.get("beds"), _join(sleeping_path, "beds"))
    ):
        if not isinstance(size, int) or isinstance(size, bool) or size < 1:
            problems.add(
                _join(_join(sleeping_path, "beds"), index),
                f"expected a bed size of 1 or more, found {size!r}",
            )
        else:
            beds.append(size)

    # A cot takes one child, so it adds a sleeping place; infants are not counted
    cot = _read(problems, sleeping, "cot", sleeping_path, "bool", False)
    people = (adults or 0) + len(children)
    places = sum(beds) + (1 if cot else 0)
    if beds and places < people:
        problems.add(
            sleeping_path + ".beds",
            f"beds and cot take {places} but the group has {people} people beyond infants",
        )
    return Group(
        id=group_id,
        label=_read(problems, data, "label", path, "str", group_id),
        adults=adults or 0,
        children=tuple(children),
        infants=infants or 0,
        beds=tuple(beds),
        cot=cot,
        note=_read(problems, sleeping, "note", sleeping_path, "str", ""),
    )


def _parse_party(problems: _Problems, raw: Any) -> Party:
    path = "party"
    keys = ("groups", "mobility", "count_infants", "deduction_people", "bed_equivalents")
    data = _mapping(problems, raw, path, keys, ("groups",))
    groups = [
        _parse_group(problems, item, _join(_join(path, "groups"), index))
        for index, item in enumerate(_sequence(problems, data.get("groups"), "party.groups"))
    ]
    if not groups and "groups" in data:
        problems.add("party.groups", "needs at least one group")
    seen: set[str] = set()
    for group in groups:
        if group.id and group.id in seen:
            problems.add("party.groups", f"duplicate group id {group.id!r}")
        seen.add(group.id)

    mobility: list[str] = []
    for index, item in enumerate(_sequence(problems, data.get("mobility"), "party.mobility")):
        if item not in MOBILITY:
            problems.add(
                _join("party.mobility", index),
                f"expected one of {', '.join(MOBILITY)}, found {item!r}",
            )
        else:
            mobility.append(item)

    equivalents: list[BedEquivalent] = []
    for index, item in enumerate(
        _sequence(problems, data.get("bed_equivalents"), "party.bed_equivalents")
    ):
        eq_path = _join("party.bed_equivalents", index)
        entry = _mapping(
            problems, item, eq_path, ("name", "sleeps", "source"), ("name", "sleeps", "source")
        )
        sleeps = _read(problems, entry, "sleeps", eq_path, "int", 0)
        if entry and sleeps < 1:
            problems.add(_join(eq_path, "sleeps"), "must be 1 or more")
        equivalents.append(
            BedEquivalent(
                name=_read(problems, entry, "name", eq_path, "str", ""),
                sleeps=sleeps,
                source=_read(problems, entry, "source", eq_path, "str", ""),
            )
        )
    return Party(
        groups=tuple(groups),
        mobility=tuple(mobility),
        count_infants=_read(problems, data, "count_infants", path, "bool", False),
        deduction_people=_choice(
            problems, data, "deduction_people", path, DEDUCTION_PEOPLE, "adults"
        ),
        bed_equivalents=tuple(equivalents),
    )


def _parse_travel(problems: _Problems, raw: Any) -> Travel:
    path = "travel"
    keys = ("modes", "transit_use", "drive_up_required", "walk_kmh", "bike_kmh", "minutes")
    data = _mapping(problems, raw, path, keys, ("modes",))
    modes: list[str] = []
    for index, item in enumerate(_sequence(problems, data.get("modes"), "travel.modes")):
        if item not in MODES:
            problems.add(
                _join("travel.modes", index), f"expected one of {', '.join(MODES)}, found {item!r}"
            )
        elif item not in modes:
            modes.append(item)
    if not modes and "modes" in data:
        problems.add("travel.modes", "needs at least one mode")

    # Transit needs an answer on how much it is used, and only then
    transit_use = _choice(problems, data, "transit_use", path, TRANSIT_USES, None)
    if "transit" in modes and transit_use is None:
        problems.add(
            "travel.transit_use",
            f"required when transit is a mode; one of {', '.join(TRANSIT_USES)}",
        )
    if "transit" not in modes and transit_use is not None:
        problems.add("travel.transit_use", "given but transit is not in travel.modes")

    # Defaults cover only the modes the party uses, so drive limits drop out without a car
    minutes = {mode: DEFAULT_MINUTES[mode] for mode in MOVING_MODES if mode in modes}
    overrides = _mapping(problems, data.get("minutes"), "travel.minutes", MOVING_MODES)
    for mode, value in overrides.items():
        if mode not in modes:
            problems.add(_join("travel.minutes", mode), f"given but {mode} is not in travel.modes")
        elif not isinstance(value, int) or isinstance(value, bool) or value < 1:
            problems.add(
                _join("travel.minutes", mode),
                f"expected whole minutes of 1 or more, found {value!r}",
            )
        else:
            minutes[mode] = value
    return Travel(
        modes=tuple(modes),
        transit_use=transit_use,
        drive_up_required=_read(problems, data, "drive_up_required", path, "bool", False),
        walk_kmh=_read(problems, data, "walk_kmh", path, "num", DEFAULT_WALK_KMH),
        bike_kmh=_read(problems, data, "bike_kmh", path, "num", DEFAULT_BIKE_KMH),
        minutes=minutes,
    )


def _parse_tax(problems: _Problems, raw: Any, path: str) -> TaxRule:
    keys = (
        "id",
        "kind",
        "amount",
        "base",
        "exempt_under_age",
        "included_in_headline",
        "placeholder",
        "source",
    )
    data = _mapping(problems, raw, path, keys, ("id", "kind", "amount", "source"))
    kind = _choice(problems, data, "kind", path, TAX_KINDS, "percent")
    base = None
    if kind == "percent":
        base = _choice(problems, data, "base", path, TAX_BASES)
    elif "base" in data:
        problems.add(_join(path, "base"), "only percent rules take a base")
    exempt = data.get("exempt_under_age")
    if exempt is not None and kind != "per_person_night":
        problems.add(
            _join(path, "exempt_under_age"), "only per_person_night rules take an age exemption"
        )
        exempt = None
    elif exempt is not None and (
        not isinstance(exempt, int) or isinstance(exempt, bool) or exempt < 0
    ):
        problems.add(_join(path, "exempt_under_age"), f"expected an age, found {exempt!r}")
        exempt = None
    amount = _read(problems, data, "amount", path, "num", 0.0)
    if amount < 0:
        problems.add(_join(path, "amount"), "must not be negative")
    return TaxRule(
        id=_identifier(problems, data.get("id"), _join(path, "id")),
        kind=kind,
        amount=float(amount),
        base=base,
        exempt_under_age=exempt,
        included_in_headline=_read(problems, data, "included_in_headline", path, "bool", False),
        placeholder=_read(problems, data, "placeholder", path, "bool", False),
        source=_read(problems, data, "source", path, "str", ""),
    )


def _parse_budget(problems: _Problems, raw: Any, trip: Trip, party: Party) -> Budget:
    path = "budget"
    keys = ("currency", "limit", "green_cutoff", "taxes", "deductions", "passes", "exchange_rates")
    data = _mapping(problems, raw, path, keys, ("currency", "limit"))
    currency = _read(problems, data, "currency", path, "str", "")
    if currency and not _CURRENCY_RE.match(currency):
        problems.add(
            "budget.currency", f"expected a three-letter code such as EUR, found {currency!r}"
        )

    limit = _mapping(
        problems, data.get("limit"), "budget.limit", ("amount", "unit"), ("amount", "unit")
    )
    amount = _read(problems, limit, "amount", "budget.limit", "num", 0.0)
    unit = _choice(problems, limit, "unit", "budget.limit", LIMIT_UNITS, "per_stay")
    if limit and amount <= 0:
        problems.add("budget.limit.amount", "must be above zero")

    # Convert the limit to a whole-stay total
    nights = max(trip.nights, 0)
    total = 0.0
    if unit == "per_stay":
        total = amount
    elif unit == "per_night":
        total = amount * nights
    elif unit == "per_person_night":
        total = amount * party.occupancy * nights
    elif unit == "per_couple_night":
        if party.adults < 2 or party.adults % 2:
            problems.add(
                "budget.limit.unit",
                f"per_couple_night needs an even number of adults, found {party.adults}",
            )
        total = amount * (party.adults // 2) * nights

    green = data.get("green_cutoff")
    if green is None:
        green_cutoff = round(total * GREEN_FRACTION, 2)
    elif not _is_number(green) or not 0 < green < total:
        problems.add(
            "budget.green_cutoff",
            f"expected a number between 0 and the total limit {total:g}, found {green!r}",
        )
        green_cutoff = 0.0
    else:
        green_cutoff = float(green)

    taxes = [
        _parse_tax(problems, item, _join("budget.taxes", index))
        for index, item in enumerate(_sequence(problems, data.get("taxes"), "budget.taxes"))
    ]

    ded_path = "budget.deductions"
    deductions = _mapping(problems, data.get("deductions"), ded_path, (*MEALS, "passes"))
    meal_rates = {}
    for meal in MEALS:
        if meal in deductions:
            rate = _read(problems, deductions, meal, ded_path, "num", 0.0)
            if rate < 0:
                problems.add(_join(ded_path, meal), "must not be negative")
            meal_rates[meal] = float(rate)
    passes = []
    for index, item in enumerate(_sequence(problems, data.get("passes"), "budget.passes")):
        pass_path = _join("budget.passes", index)
        entry = _mapping(
            problems,
            item,
            pass_path,
            ("id", "label", "price", "per", "source"),
            ("id", "price", "source"),
        )
        passes.append(
            Pass(
                id=_identifier(problems, entry.get("id"), _join(pass_path, "id")),
                label=_read(problems, entry, "label", pass_path, "str", entry.get("id") or ""),
                price=float(_read(problems, entry, "price", pass_path, "num", 0.0)),
                per=_choice(problems, entry, "per", pass_path, PASS_UNITS, "person"),
                source=_read(problems, entry, "source", pass_path, "str", ""),
            )
        )

    rates = []
    for index, item in enumerate(
        _sequence(problems, data.get("exchange_rates"), "budget.exchange_rates")
    ):
        rate_path = _join("budget.exchange_rates", index)
        entry = _mapping(
            problems,
            item,
            rate_path,
            ("currency", "rate", "date", "source"),
            ("currency", "rate", "date"),
        )
        rate_currency = _read(problems, entry, "currency", rate_path, "str", "")
        if rate_currency and not _CURRENCY_RE.match(rate_currency):
            problems.add(
                _join(rate_path, "currency"),
                f"expected a three-letter code, found {rate_currency!r}",
            )
        rate = _read(problems, entry, "rate", rate_path, "num", 0.0)
        if entry and rate <= 0:
            problems.add(_join(rate_path, "rate"), "must be above zero")
        rates.append(
            ExchangeRate(
                currency=rate_currency,
                rate=float(rate),
                date=_read(problems, entry, "date", rate_path, "date", dt.date.min),
                source=_read(
                    problems,
                    entry,
                    "source",
                    rate_path,
                    "str",
                    "ECB euro foreign exchange reference rate",
                ),
            )
        )
    return Budget(
        limit_amount=float(amount),
        limit_unit=unit,
        currency=currency,
        total_limit=float(total),
        green_cutoff=green_cutoff,
        taxes=tuple(taxes),
        meal_rates=meal_rates,
        card_rule=_choice(problems, deductions, "passes", ded_path, PASS_RULES, "none"),
        passes=tuple(passes),
        exchange_rates=tuple(rates),
    )


def _parse_factors(problems: _Problems, raw: Any, travel: Travel) -> dict[str, Factor]:
    data = _mapping(problems, raw, "factors", BUILTIN_FACTORS)
    factors: dict[str, Factor] = {}
    for name in BUILTIN_FACTORS:
        if name == "transit":
            enabled = "transit" in travel.modes
            weight = TRANSIT_WEIGHTS.get(travel.transit_use or "", 0.0)
        else:
            enabled = True
            weight = DEFAULT_WEIGHTS[name]
        setting = data.get(name)
        path = _join("factors", name)

        # Accept on or off shorthand (YAML reads bare off as false) or a mapping
        if setting is None:
            pass
        elif isinstance(setting, bool):
            if setting and name == "transit" and not enabled:
                problems.add(path, "transit is not in travel.modes")
            enabled = enabled and setting
        elif setting in ("on", "off"):
            if setting == "on" and name == "transit" and not enabled:
                problems.add(path, "transit is not in travel.modes")
            enabled = enabled and setting == "on"
        else:
            entry = _mapping(problems, setting, path, ("enabled", "weight"))
            on = _read(problems, entry, "enabled", path, "bool", True)
            if on and name == "transit" and not enabled:
                problems.add(path, "transit is not in travel.modes")
            enabled = enabled and on
            if "weight" in entry:
                weight = float(_read(problems, entry, "weight", path, "num", weight))
                if weight < 0:
                    problems.add(_join(path, "weight"), "must not be negative")
        factors[name] = Factor(name, enabled, weight)
    return factors


def _parse_features(problems: _Problems, raw: Any, travel: Travel) -> dict[str, Feature]:
    features: dict[str, Feature] = {}

    # Always measure restaurants and groceries, with defaults per travel mode
    for name in FOOD_OSM:
        minutes = {
            mode: FOOD_MINUTES[name][mode] for mode in MOVING_MODES if mode in travel.minutes
        }
        features[name] = Feature(name, FOOD_LABELS[name], FOOD_OSM[name], None, minutes, True)

    for index, item in enumerate(_sequence(problems, raw, "features")):
        path = _join("features", index)
        data = _mapping(problems, item, path, ("id", "label", "osm", "point", "minutes"), ("id",))
        feature_id = _identifier(problems, data.get("id"), _join(path, "id"))
        builtin = features.get(feature_id)
        if feature_id in features and not builtin:
            problems.add(_join(path, "id"), f"duplicate feature id {feature_id!r}")

        osm: list[str] = []
        for tag_index, tag in enumerate(_sequence(problems, data.get("osm"), _join(path, "osm"))):
            if not isinstance(tag, str) or not _OSM_RE.match(tag):
                problems.add(
                    _join(_join(path, "osm"), tag_index),
                    f"expected a key=value map tag, found {tag!r}",
                )
            else:
                osm.append(tag)
        point = None
        raw_point = data.get("point")
        if raw_point is not None:
            if (
                isinstance(raw_point, list)
                and len(raw_point) == 2
                and all(_is_number(part) for part in raw_point)
                and -90 <= raw_point[0] <= 90
                and -180 <= raw_point[1] <= 180
            ):
                point = (float(raw_point[0]), float(raw_point[1]))
            else:
                problems.add(
                    _join(path, "point"), f"expected [latitude, longitude], found {raw_point!r}"
                )
        if not builtin and not osm and point is None:
            problems.add(path, "needs osm tags or a point")
        if osm and point is not None:
            problems.add(path, "give osm tags or a point, not both")

        # Fall back through the feature's own minutes, then the trip's defaults
        base = dict(builtin.minutes) if builtin else dict(travel.minutes)
        overrides = _mapping(problems, data.get("minutes"), _join(path, "minutes"), MOVING_MODES)
        for mode, value in overrides.items():
            if mode not in travel.modes:
                problems.add(
                    _join(_join(path, "minutes"), mode), f"given but {mode} is not in travel.modes"
                )
            elif not isinstance(value, int) or isinstance(value, bool) or value < 1:
                problems.add(
                    _join(_join(path, "minutes"), mode),
                    f"expected whole minutes of 1 or more, found {value!r}",
                )
            else:
                base[mode] = value
        label = _read(
            problems, data, "label", path, "str", builtin.label if builtin else feature_id
        )
        features[feature_id] = Feature(
            feature_id,
            label,
            tuple(osm) or (builtin.osm if builtin else ()),
            point,
            base,
            builtin is not None,
        )
    return features


def _parse_areas(problems: _Problems, raw: Any) -> dict[str, Area]:
    areas: dict[str, Area] = {}
    for index, item in enumerate(_sequence(problems, raw, "areas")):
        path = _join("areas", index)
        data = _mapping(
            problems, item, path, ("id", "label", "relation", "polygon", "source"), ("id", "source")
        )
        area_id = _identifier(problems, data.get("id"), _join(path, "id"))
        if area_id in areas:
            problems.add(_join(path, "id"), f"duplicate area id {area_id!r}")

        relation = data.get("relation")
        polygon: list[tuple[float, float]] = []
        raw_polygon = data.get("polygon")
        if relation is not None and raw_polygon is not None:
            problems.add(path, "give a relation id or a polygon, not both")
        elif relation is None and raw_polygon is None:
            problems.add(path, "needs an OpenStreetMap relation id or explicit polygon coordinates")
        if relation is not None and (
            not isinstance(relation, int) or isinstance(relation, bool) or relation < 1
        ):
            problems.add(_join(path, "relation"), f"expected a relation id, found {relation!r}")
            relation = None
        if raw_polygon is not None:
            points = _sequence(problems, raw_polygon, _join(path, "polygon"))
            for point in points:
                if (
                    isinstance(point, list)
                    and len(point) == 2
                    and all(_is_number(part) for part in point)
                ):
                    polygon.append((float(point[0]), float(point[1])))
                else:
                    problems.add(
                        _join(path, "polygon"),
                        f"expected [latitude, longitude] pairs, found {point!r}",
                    )
                    break
            if len(polygon) < 3:
                problems.add(_join(path, "polygon"), "needs at least three points")
        areas[area_id] = Area(
            area_id,
            _read(problems, data, "label", path, "str", area_id),
            relation,
            tuple(polygon),
            _read(problems, data, "source", path, "str", ""),
        )
    return areas


def _parse_levels(problems: _Problems, raw: Any, path: str) -> tuple[Level, ...]:
    levels = []
    labels: set[str] = set()
    for index, item in enumerate(_sequence(problems, raw, path)):
        level_path = _join(path, index)
        data = _mapping(
            problems, item, level_path, ("label", "class", "points", "reject"), ("label", "class")
        )
        label = _read(problems, data, "label", level_path, "str", "")
        if label.lower() == "unknown":
            problems.add(
                _join(level_path, "label"), "unknown is always available; do not list it as a level"
            )
        if label in labels:
            problems.add(_join(level_path, "label"), f"duplicate level {label!r}")
        labels.add(label)
        levels.append(
            Level(
                label=label,
                cls=_choice(problems, data, "class", level_path, LEVEL_CLASSES, "okay"),
                points=float(_read(problems, data, "points", level_path, "num", 0.0)),
                reject=_read(problems, data, "reject", level_path, "bool", False),
            )
        )
    return tuple(levels)


def _parse_scoring(problems: _Problems, raw: Any, path: str, measure: str) -> Scoring:
    data = _mapping(problems, raw, path, ("steps", "linear"))
    if ("steps" in data) == ("linear" in data):
        problems.add(path, "give exactly one of steps or linear")
        return Scoring()
    if "linear" in data:
        pair = data["linear"]
        if not (
            isinstance(pair, dict)
            and set(pair) == {"best", "worst"}
            and all(_is_number(value) for value in pair.values())
        ):
            problems.add(_join(path, "linear"), "expected a mapping with numeric best and worst")
            return Scoring()
        if pair["best"] == pair["worst"]:
            problems.add(_join(path, "linear"), "best and worst must differ")
            return Scoring()
        return Scoring(linear=(float(pair["best"]), float(pair["worst"])))

    steps = []
    for index, item in enumerate(_sequence(problems, data["steps"], _join(path, "steps"))):
        step_path = _join(_join(path, "steps"), index)
        entry = _mapping(
            problems, item, step_path, ("limit", "class", "points"), ("limit", "class")
        )
        steps.append(
            Step(
                limit=float(_read(problems, entry, "limit", step_path, "num", 0.0)),
                cls=_choice(problems, entry, "class", step_path, LEVEL_CLASSES, "okay"),
                points=float(_read(problems, entry, "points", step_path, "num", 0.0)),
            )
        )
    if len(steps) < 2:
        problems.add(_join(path, "steps"), "needs at least two steps")

    # Nearest values improve downward, so limits ascend; counts improve upward, so they descend
    limits = [step.limit for step in steps]
    ascending = measure != "count"
    ordered = sorted(limits) if ascending else sorted(limits, reverse=True)
    if limits != ordered or len(set(limits)) != len(limits):
        direction = "ascending" if ascending else "descending"
        problems.add(_join(path, "steps"), f"limits must be unique and {direction}")
    return Scoring(steps=tuple(steps))


# Allowed and required rule keys per criterion kind
_RULE_KEYS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "check": (("check",), ("check",)),
    "distance_to": (
        ("feature", "mode", "max_minutes", "measure", "within_minutes"),
        ("feature", "mode"),
    ),
    "distance_away": (("checks",), ("checks",)),
    "area": (("area", "inside"), ("area", "inside")),
    "graded": (("field",), ()),
    "judged": (("claim",), ("claim",)),
    "display": (("field",), ()),
    "deduction": (("meal",), ("meal",)),
    "off": ((), ()),
}


def _parse_criterion(problems: _Problems, raw: Any, path: str) -> Criterion:
    keys = (
        "id",
        "kind",
        "label",
        "rule",
        "weight",
        "required",
        "levels",
        "scoring",
        "when",
        "unless",
    )
    data = _mapping(problems, raw, path, keys, ("id", "kind"))
    criterion_id = _identifier(problems, data.get("id"), _join(path, "id"))
    kind = _choice(problems, data, "kind", path, CRITERION_KINDS, "off")
    allowed, required = _RULE_KEYS[kind]
    rule_path = _join(path, "rule")
    rule = _mapping(problems, data.get("rule"), rule_path, allowed, required)

    # Check the rule values that name other things or carry numbers
    if kind == "check":
        _choice(problems, rule, "check", rule_path, BUILTIN_CHECKS, "availability")
    elif kind == "deduction":
        _choice(problems, rule, "meal", rule_path, (*MEALS, "pass"), "breakfast")
    elif kind == "judged":
        _read(problems, rule, "claim", rule_path, "str", "")
    elif kind == "area":
        _read(problems, rule, "inside", rule_path, "bool", True)
    elif kind == "distance_to":
        measure = _choice(problems, rule, "measure", rule_path, ("nearest", "count"), "nearest")
        _choice(problems, rule, "mode", rule_path, MODES, "foot")
        if measure == "count" and "within_minutes" not in rule:
            problems.add(_join(rule_path, "within_minutes"), "required for a count measure")
        if measure == "nearest" and "within_minutes" in rule:
            problems.add(
                _join(rule_path, "within_minutes"), "only a count measure takes within_minutes"
            )
        if "max_minutes" in rule and not _is_number(rule["max_minutes"]):
            problems.add(_join(rule_path, "max_minutes"), "expected minutes")
    elif kind == "distance_away":
        checks = _sequence(problems, rule.get("checks"), _join(rule_path, "checks"))
        if "checks" in rule and not checks:
            problems.add(_join(rule_path, "checks"), "needs at least one check")
        for index, item in enumerate(checks):
            check_path = _join(_join(rule_path, "checks"), index)
            entry = _mapping(
                problems,
                item,
                check_path,
                ("feature", "radius_m", "max_count"),
                ("feature", "radius_m"),
            )
            radius = _read(problems, entry, "radius_m", check_path, "num", 0)
            if entry and radius <= 0:
                problems.add(_join(check_path, "radius_m"), "must be above zero")
            count = _read(problems, entry, "max_count", check_path, "int", 0)
            if count < 0:
                problems.add(_join(check_path, "max_count"), "must not be negative")

    # Levels, scoring, and weight apply to some kinds only
    levels = _parse_levels(problems, data.get("levels"), _join(path, "levels"))
    if kind == "graded" and len(levels) < 2:
        problems.add(_join(path, "levels"), "a graded amenity needs at least two levels")
    if levels and kind not in ("graded", "judged", "display"):
        problems.add(_join(path, "levels"), f"{kind} criteria take no levels")
    if any(level.reject for level in levels) and kind == "display":
        problems.add(_join(path, "levels"), "display criteria cannot rule out listings")

    scoring = None
    if "scoring" in data:
        if kind != "distance_to":
            problems.add(_join(path, "scoring"), "only distance_to criteria take a scoring rule")
        else:
            scoring = _parse_scoring(
                problems,
                data["scoring"],
                _join(path, "scoring"),
                str(rule.get("measure", "nearest")),
            )

    if kind == "distance_to" and scoring is None and "max_minutes" not in rule:
        problems.add(path, "distance_to needs a scoring rule or a max_minutes")

    unscored = ("display", "deduction", "off", "check")
    if kind in unscored:
        if "weight" in data:
            problems.add(_join(path, "weight"), f"{kind} criteria are not scored")
        weight = 0.0
    else:
        weight = float(_read(problems, data, "weight", path, "num", DEFAULT_CRITERION_WEIGHT))
        if weight < 0:
            problems.add(_join(path, "weight"), "must not be negative")

    gate_kinds = ("check", "distance_to", "distance_away", "area")
    if "required" in data and kind not in gate_kinds:
        problems.add(
            _join(path, "required"),
            "only check, distance and area criteria can be required; use reject on levels",
        )
    required_flag = _read(problems, data, "required", path, "bool", kind == "check")

    # A condition names another criterion; its levels are checked once all are parsed
    condition = None
    if "when" in data and "unless" in data:
        problems.add(path, "give when or unless, not both")
    for mode in ("when", "unless"):
        if mode in data:
            cond_path = _join(path, mode)
            entry = _mapping(
                problems, data[mode], cond_path, ("criterion", "levels"), ("criterion", "levels")
            )
            labels = [
                item
                for item in _sequence(problems, entry.get("levels"), _join(cond_path, "levels"))
                if isinstance(item, str)
            ]
            condition = Condition(
                mode, _read(problems, entry, "criterion", cond_path, "str", ""), tuple(labels)
            )
    return Criterion(
        id=criterion_id,
        kind=kind,
        label=_read(problems, data, "label", path, "str", criterion_id),
        rule=rule,
        weight=weight,
        required=required_flag,
        levels=levels,
        scoring=scoring,
        condition=condition,
    )


def _check_references(
    problems: _Problems,
    criteria: Sequence[Criterion],
    features: Mapping[str, Feature],
    areas: Mapping[str, Area],
    travel: Travel,
) -> None:
    by_id: dict[str, Criterion] = {}
    for index, criterion in enumerate(criteria):
        path = _join("criteria", index)
        if criterion.id in BUILTIN_FACTORS:
            problems.add(
                _join(path, "id"), f"{criterion.id!r} is a built-in factor; choose another id"
            )
        if criterion.id in by_id:
            problems.add(_join(path, "id"), f"duplicate criterion id {criterion.id!r}")
        by_id[criterion.id] = criterion

    for index, criterion in enumerate(criteria):
        path = _join(_join("criteria", index), "rule")
        rule = criterion.rule
        if criterion.kind == "distance_to":
            if rule.get("feature") not in features:
                problems.add(_join(path, "feature"), f"unknown feature {rule.get('feature')!r}")
            mode = rule.get("mode")
            if mode and mode not in travel.modes:
                problems.add(_join(path, "mode"), f"{mode} is not in travel.modes")
        elif criterion.kind == "distance_away":
            for check_index, check in enumerate(rule.get("checks") or []):
                feature = check.get("feature") if isinstance(check, dict) else None
                if feature not in features:
                    problems.add(
                        _join(_join(path, "checks"), check_index) + ".feature",
                        f"unknown feature {feature!r}",
                    )
        elif criterion.kind == "area" and rule.get("area") not in areas:
            problems.add(_join(path, "area"), f"unknown area {rule.get('area')!r}")

        condition = criterion.condition
        if condition:
            target = by_id.get(condition.criterion)
            cond_path = _join(_join("criteria", index), condition.mode)
            if target is None:
                problems.add(cond_path, f"unknown criterion {condition.criterion!r}")
            elif target.id == criterion.id:
                problems.add(cond_path, "a criterion cannot depend on itself")
            else:
                known = {level.label for level in target.levels}
                for label in condition.levels:
                    if known and label not in known:
                        problems.add(
                            _join(cond_path, "levels"), f"{label!r} is not a level of {target.id}"
                        )


def _parse_display(problems: _Problems, raw: Any) -> Display:
    data = _mapping(problems, raw, "display", ("tags", "photo_strip", "show"))
    tags = None
    if "tags" in data:
        tags = []
        for index, item in enumerate(_sequence(problems, data["tags"], "display.tags")):
            if not isinstance(item, str):
                problems.add(_join("display.tags", index), f"expected an id, found {item!r}")
            elif item in tags:
                problems.add(_join("display.tags", index), f"duplicate tag {item!r}")
            else:
                tags.append(item)
        if len(tags) > MAX_TAGS:
            problems.add("display.tags", f"at most {MAX_TAGS} tags, found {len(tags)}")
    strip = _read(problems, data, "photo_strip", "display", "int", 0)
    if strip < 0:
        problems.add("display.photo_strip", "must not be negative")
    show = []
    for index, item in enumerate(_sequence(problems, data.get("show"), "display.show")):
        if item not in DISPLAY_EXTRAS:
            problems.add(
                _join("display.show", index),
                f"expected one of {', '.join(DISPLAY_EXTRAS)}, found {item!r}",
            )
        else:
            show.append(item)
    return Display(
        tags=tuple(tags) if tags is not None else None, photo_strip=strip, show=tuple(show)
    )


def _strings(problems: _Problems, raw: Any, path: str) -> tuple[str, ...]:
    items = _sequence(problems, raw, path)
    for index, item in enumerate(items):
        if not isinstance(item, str):
            problems.add(_join(path, index), f"expected text, found {item!r}")
    return tuple(item for item in items if isinstance(item, str))


_TOP_LEVEL = (
    "trip",
    "party",
    "travel",
    "budget",
    "factors",
    "criteria",
    "features",
    "areas",
    "display",
    "sources",
    "output",
)


def parse_spec(raw: Any) -> Spec:
    """Validate a parsed ``trip.yaml`` mapping.

    Parameters
    ----------
    raw : mapping
        The YAML document as loaded by PyYAML.

    Returns
    -------
    Spec
        The validated spec.

    Raises
    ------
    SpecError
        If any part of the spec is invalid. The error lists every problem.
    """
    problems = _Problems()
    data = _mapping(problems, raw, "spec", _TOP_LEVEL, ("trip", "party", "travel", "budget"))
    trip = _parse_trip(problems, data.get("trip"))
    party = _parse_party(problems, data.get("party"))
    travel = _parse_travel(problems, data.get("travel"))
    budget = _parse_budget(problems, data.get("budget"), trip, party)
    factors = _parse_factors(problems, data.get("factors"), travel)
    features = _parse_features(problems, data.get("features"), travel)
    areas = _parse_areas(problems, data.get("areas"))
    criteria = [
        _parse_criterion(problems, item, _join("criteria", index))
        for index, item in enumerate(_sequence(problems, data.get("criteria"), "criteria"))
    ]
    _check_references(problems, criteria, features, areas, travel)
    display = _parse_display(problems, data.get("display"))

    sources = _mapping(problems, data.get("sources"), "sources", ("include", "avoid"))
    output = _mapping(problems, data.get("output"), "output", ("language", "audience"))
    spec = Spec(
        trip=trip,
        party=party,
        travel=travel,
        budget=budget,
        factors=factors,
        features=features,
        areas=areas,
        criteria=tuple(criteria),
        display=display,
        include_sources=_strings(problems, sources.get("include"), "sources.include"),
        avoid_sources=_strings(problems, sources.get("avoid"), "sources.avoid"),
        language=_read(problems, output, "language", "output", "str", "en"),
        audience=_read(problems, output, "audience", "output", "str", "self"),
        raw=data if isinstance(data, dict) else {},
    )

    # Tags must name something that qualifies for a tag
    if display.tags is not None:
        eligible = {name for name, _ in spec.tag_candidates()}
        for index, tag in enumerate(display.tags):
            if tag not in eligible:
                problems.add(
                    _join("display.tags", index),
                    f"{tag!r} does not qualify for a tag; "
                    f"qualifying ids: {', '.join(sorted(eligible))}",
                )
    if problems.items:
        raise SpecError(problems.items)
    return spec


def load_spec(path: Path) -> Spec:
    """Load and validate a ``trip.yaml`` file.

    Parameters
    ----------
    path : path-like
        Location of the YAML file.

    Returns
    -------
    Spec
        The validated spec.

    Raises
    ------
    SpecError
        If the YAML cannot be parsed or the spec is invalid.
    """
    try:
        raw = yaml.safe_load(path.read_text())
    except yaml.YAMLError as err:
        raise SpecError([f"{path}: not valid YAML ({err})"]) from err
    return parse_spec(raw)
