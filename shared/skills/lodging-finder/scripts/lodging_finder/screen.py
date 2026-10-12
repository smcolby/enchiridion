"""Rejection records and the effect of a spec change.

Every rejection records the criterion id it failed and the evidence. When the
spec changes, only the listings and searches that depend on a changed criterion
are re-queued.
"""

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from lodging_finder.facts import Facts
from lodging_finder.records import Screened, SearchRecord
from lodging_finder.score import Scorecard
from lodging_finder.spec import Criterion, Spec


@dataclass(frozen=True)
class SpecChange:
    """What a spec edit touches.

    ``requeue`` holds ids whose evidence or measurements must be gathered again.
    ``rescore`` holds ids whose rule changed but whose recorded evidence still
    applies, so a rebuild is enough.
    """

    requeue: frozenset[str]
    rescore: frozenset[str]
    reasons: tuple[str, ...]

    @property
    def changed(self) -> frozenset[str]:
        """Every id the edit touches."""
        return self.requeue | self.rescore


def screened_records(
    card: Scorecard,
    facts: Facts,
    checked_at: dt.datetime,
) -> list[Screened]:
    """Write one screened entry per criterion a property failed.

    Parameters
    ----------
    card : Scorecard
        The property's scorecard.
    facts : Facts
        The facts the card was scored from.
    checked_at : datetime
        When the property was screened, with a time zone.

    Returns
    -------
    list of Screened
        Empty when nothing ruled the property out. Each entry carries the
        criterion id, the reason, and the evidence behind it.
    """
    price = facts.price.worst_case if facts.price else None
    entries = []
    for result in card.rejections:
        entries.append(
            Screened(
                name=facts.prop.name,
                url=facts.prop.base.url,
                reason=result.reject_reason or f"{result.label}: {result.level}",
                criterion=result.id,
                evidence=result.evidence or result.detail,
                checked_at=checked_at,
                total=price,
                slug=card.slug,
            )
        )
    return entries


def _criterion_key(criterion: Criterion) -> tuple:
    """Return what defines the evidence a criterion needs, ignoring thresholds."""
    rule = {key: value for key, value in criterion.rule.items() if key != "max_minutes"}
    checks = rule.get("checks")
    if isinstance(checks, list):
        rule["checks"] = [
            {key: value for key, value in check.items() if key not in ("radius_m", "max_count")}
            if isinstance(check, dict)
            else check
            for check in checks
        ]
    return (
        criterion.kind,
        repr(sorted(rule.items(), key=lambda item: item[0])),
        tuple(level.label for level in criterion.levels),
        criterion.condition,
    )


def _refs(criterion: Criterion) -> set[str]:
    rule = criterion.rule
    refs = {str(rule[key]) for key in ("feature", "area") if rule.get(key)}
    for check in rule.get("checks") or []:
        if isinstance(check, dict) and check.get("feature"):
            refs.add(str(check["feature"]))
    return refs


def diff_specs(old: Spec, new: Spec) -> SpecChange:
    """Find which criteria and factors a spec edit touches.

    Parameters
    ----------
    old, new : Spec
        The spec before and after the edit.

    Returns
    -------
    SpecChange
        Ids to gather evidence for again, ids to rescore, and a reason for each.
    """
    requeue: set[str] = set()
    rescore: set[str] = set()
    reasons: list[str] = []

    def note(text: str) -> None:
        reasons.append(text)

    # Dates and guest counts change what every quote and calendar means
    dates = (
        old.trip.arrival,
        old.trip.departure,
        old.trip.check_arrival_day,
        old.trip.month_booking_ok,
    ) != (
        new.trip.arrival,
        new.trip.departure,
        new.trip.check_arrival_day,
        new.trip.month_booking_ok,
    )
    if dates:
        requeue |= {"availability", "price"}
        note("trip dates or arrival rules changed")
    guests = (old.party.adults, old.party.children, old.party.infants)
    if guests != (new.party.adults, new.party.children, new.party.infants):
        requeue |= {"availability", "price"}
        rescore.add("beds")
        note("guest counts changed")
    elif old.party != new.party:
        rescore |= {"beds", "price"}
        note("party details changed")

    # Travel modes and paces change what must be routed
    if old.travel.modes != new.travel.modes or (old.travel.walk_kmh, old.travel.bike_kmh) != (
        new.travel.walk_kmh,
        new.travel.bike_kmh,
    ):
        requeue |= {"restaurants", "groceries"}
        if "transit" in set(old.travel.modes) ^ set(new.travel.modes):
            requeue.add("transit")
        for criterion in new.criteria:
            if criterion.kind == "distance_to":
                requeue.add(criterion.id)
        note("travel modes or paces changed")
    if old.travel.drive_up_required != new.travel.drive_up_required:
        requeue.add("drive_up")
        note("drive-up requirement changed")

    if old.budget != new.budget:
        rescore.add("price")
        note("budget, taxes, or deductions changed")

    for name, factor in new.factors.items():
        before = old.factors[name]
        if factor.enabled and not before.enabled:
            requeue.add(name)
            note(f"{name} switched on")
        elif before.enabled and not factor.enabled:
            rescore.add(name)
            note(f"{name} switched off")
        elif factor.weight != before.weight:
            rescore.add(name)
            note(f"{name} weight changed")

    # Feature and area definitions reach every criterion that cites them
    moved: set[str] = set()
    thresholds: set[str] = set()
    for feature_id, feature in new.features.items():
        before_feature = old.features.get(feature_id)
        if before_feature is None or (before_feature.osm, before_feature.point) != (
            feature.osm,
            feature.point,
        ):
            moved.add(feature_id)
        elif before_feature.minutes != feature.minutes:
            thresholds.add(feature_id)
    for area_id, area in new.areas.items():
        if old.areas.get(area_id) != area:
            moved.add(area_id)
    for builtin in ("restaurants", "groceries"):
        if builtin in moved:
            requeue.add(builtin)
        elif builtin in thresholds:
            rescore.add(builtin)

    old_by_id = {criterion.id: criterion for criterion in old.criteria}
    new_by_id = {criterion.id: criterion for criterion in new.criteria}
    for criterion_id, criterion in new_by_id.items():
        before_criterion = old_by_id.get(criterion_id)
        if before_criterion is None:
            requeue.add(criterion_id)
            note(f"criterion {criterion_id} added")
        elif _criterion_key(before_criterion) != _criterion_key(criterion):
            requeue.add(criterion_id)
            note(f"criterion {criterion_id} changed what it checks")
        elif before_criterion != criterion:
            rescore.add(criterion_id)
            note(f"criterion {criterion_id} thresholds or scoring changed")
        refs = _refs(criterion)
        if refs & moved:
            requeue.add(criterion_id)
        elif refs & thresholds:
            rescore.add(criterion_id)
    for criterion_id in old_by_id.keys() - new_by_id.keys():
        rescore.add(criterion_id)
        note(f"criterion {criterion_id} removed")

    rescore -= requeue
    return SpecChange(frozenset(requeue), frozenset(rescore), tuple(reasons))


def affected_listings(
    change: SpecChange, kept: Sequence[str], screened: Sequence[Screened]
) -> list[str]:
    """Return the listings a spec change puts back in the queue.

    Parameters
    ----------
    change : SpecChange
        Result of `diff_specs`.
    kept : sequence of str
        Slugs of listings that passed.
    screened : sequence of Screened
        Rejections on record.

    Returns
    -------
    list of str
        Rejected listings whose failed criterion changed, and, when any evidence
        must be gathered again, every kept listing. A change that only rescoring
        can absorb leaves kept listings alone.
    """
    queued = {item.slug for item in screened if item.slug and item.criterion in change.changed}
    if change.requeue:
        queued |= set(kept)
    return sorted(queued)


def affected_searches(change: SpecChange, searches: Sequence[SearchRecord]) -> list[SearchRecord]:
    """Return the searches whose filters stand for a changed criterion.

    Parameters
    ----------
    change : SpecChange
        Result of `diff_specs`.
    searches : sequence of SearchRecord
        Search records on file.

    Returns
    -------
    list of SearchRecord
        Searches to rerun.
    """
    return [search for search in searches if set(search.criteria) & change.changed]


def rejected_by(screened: Sequence[Screened]) -> Mapping[str, set[str]]:
    """Group screened entries as slug to the criterion ids that failed."""
    grouped: dict[str, set[str]] = {}
    for item in screened:
        if item.slug:
            grouped.setdefault(item.slug, set()).add(item.criterion)
    return grouped
