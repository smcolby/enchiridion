"""Gather the facts that scoring needs for one property."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from lodging_finder import party as party_mod
from lodging_finder import pricing
from lodging_finder.availability import AvailabilityCheck, check_availability
from lodging_finder.merge import Property
from lodging_finder.records import Listing, Measurement, Verdict, parse_verdict, read_json
from lodging_finder.spec import Spec

_STATE_ORDER = {"open": 0, "unverified": 1, "closed": 2}


@dataclass(frozen=True)
class Facts:
    """Everything known about one property when it is scored.

    ``levels`` maps a criterion id to the level label found for it, and holds
    only criteria with a known level. ``measures`` maps a measure name (a
    criterion id, or ``restaurants``, ``groceries``, ``transit``, ``weather``)
    to its newest measurement.
    """

    prop: Property
    price: pricing.Price | None
    availability: AvailabilityCheck
    bed_plan: party_mod.BedPlan
    levels: Mapping[str, str]
    measures: Mapping[str, Measurement]
    occupancy_ok: bool | None


def _newest(verdicts: Sequence[Verdict]) -> Verdict | None:
    return max(verdicts, key=lambda verdict: verdict.verified_at, default=None)


def _buildings(listing: Listing) -> set[str]:
    return {room.building for room in (*listing.bedrooms, *listing.extra_sleeping)} | {listing.unit}


def resolve_level(prop: Property, criterion_id: str, verdicts: Sequence[Verdict]) -> str | None:
    """Return the level a verdict supports for a property, or None.

    A listing verdict beats a unit verdict, which beats a complex verdict. The
    newest verdict wins within one scope. A complex verdict's ``by_building``
    entry is used when it matches the property's building or unit.

    Parameters
    ----------
    prop : Property
        The merged property.
    criterion_id : str
        Criterion to resolve.
    verdicts : sequence of Verdict
        All verdicts in the project.

    Returns
    -------
    str or None
        The level label, or None when no verdict covers the property.
    """
    own = [v for v in verdicts if v.criterion == criterion_id]
    slugs = {listing.slug for listing in prop.channels}
    base = prop.base

    listing_level = _newest([v for v in own if v.slug in slugs])
    if listing_level is not None:
        return listing_level.level
    if not base.complex:
        return None
    in_complex = [v for v in own if v.complex.lower() == base.complex.lower()]
    unit_level = _newest([v for v in in_complex if v.unit and v.unit == base.unit])
    if unit_level is not None:
        return unit_level.level
    complex_level = _newest([v for v in in_complex if not v.unit])
    if complex_level is None:
        return None
    for building in _buildings(base):
        if building in complex_level.by_building:
            return complex_level.by_building[building]
    return complex_level.level


def _listing_field(prop: Property, name: str) -> str | None:
    for listing in prop.channels:
        graded = listing.graded.get(name)
        if graded is not None and graded.level.lower() != "unknown":
            return graded.level
        special = {"floor": listing.floor, "lift": listing.lift}.get(name)
        if special is not None and special.level.lower() != "unknown":
            return special.level
        if name == "registration_number" and listing.registration_number:
            return listing.registration_number
    return None


def best_availability(prop: Property, spec: Spec) -> AvailabilityCheck:
    """Return the most favorable availability across a property's channels.

    Parameters
    ----------
    prop : Property
        The merged property.
    spec : Spec
        The trip spec.

    Returns
    -------
    AvailabilityCheck
        An open channel if any, else an unverified one, else the first closed.
    """
    checks = [check_availability(listing, spec) for listing in prop.channels]
    return min(checks, key=lambda check: _STATE_ORDER[check.state])


def plan_beds(listing: Listing, spec: Spec) -> party_mod.BedPlan:
    """Fit the party into one listing, as a house or as a hotel room type.

    Parameters
    ----------
    listing : Listing
        The listing with its bedrooms.
    spec : Spec
        The trip spec.

    Returns
    -------
    BedPlan
        A hotel or B&B with a room type books as many copies as the party needs.
    """
    equivalents = spec.party.bed_equivalents
    cot = listing.cot.status if listing.cot else None
    if listing.property_type in ("hotel", "bnb") and listing.bedrooms:
        return party_mod.plan_hotel(spec.party, listing.bedrooms[0].beds, equivalents, cot)
    rooms = party_mod.rooms_from_listing(listing, equivalents)
    return party_mod.plan_party(spec.party, rooms, cot)


def build_facts(
    prop: Property,
    spec: Spec,
    verdicts: Sequence[Verdict] = (),
    measurements: Sequence[Measurement] = (),
) -> Facts:
    """Collect the facts used to score a property.

    Parameters
    ----------
    prop : Property
        The merged property.
    spec : Spec
        The trip spec.
    verdicts : sequence of Verdict, optional
        Verdicts for any listing, unit, or complex.
    measurements : sequence of Measurement, optional
        Measurements for any listing. The newest per property and measure wins.

    Returns
    -------
    Facts
        Facts ready for `score_property`. A judged criterion's level comes only
        from verdicts; a graded or display field falls back to what the
        listing's pages recorded.
    """
    levels: dict[str, str] = {}
    for criterion in spec.criteria:
        if criterion.kind not in ("graded", "judged", "display"):
            continue
        level = resolve_level(prop, criterion.id, verdicts)
        if level is None and criterion.kind != "judged":
            field = str(criterion.rule.get("field") or criterion.id)
            level = _listing_field(prop, criterion.id) or _listing_field(prop, field)
        if level is not None and level.lower() != "unknown":
            levels[criterion.id] = level
    drive_up = _listing_field(prop, "drive_up")
    if drive_up is not None:
        levels["drive_up"] = drive_up

    slugs = {listing.slug for listing in prop.channels}
    measures: dict[str, Measurement] = {}
    for measurement in sorted(measurements, key=lambda m: m.computed_at):
        if measurement.slug in slugs:
            measures[measurement.measure] = measurement

    return Facts(
        prop=prop,
        price=pricing.best_price(prop.channels, spec),
        availability=best_availability(prop, spec),
        bed_plan=plan_beds(prop.base, spec),
        levels=levels,
        measures=measures,
        occupancy_ok=party_mod.fits_occupancy(prop.base, spec.party),
    )


def load_verdicts(root: Path) -> list[Verdict]:
    """Load every verdict in a project's ``verifications`` folder.

    Parameters
    ----------
    root : path-like
        Trip project folder.

    Returns
    -------
    list of Verdict
        Verdicts in file order. A file may hold one verdict or a list.

    Raises
    ------
    RecordError
        If a verdict is malformed.
    """
    found: list[Verdict] = []
    for path in sorted((root / "verifications").glob("*.json")):
        value = read_json(path)
        items = value if isinstance(value, list) else [value]
        for index, item in enumerate(items):
            found.append(parse_verdict(item, f"{path.name}[{index}]"))
    return found
