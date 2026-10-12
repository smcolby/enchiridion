"""Score a property against the spec.

Weights, stepped and straight-line rules, graded classes, and rejections all
come from the spec. A factor switched off in the spec never appears in a
scorecard. A rejection always names the criterion id it failed and the evidence.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from lodging_finder.facts import Facts
from lodging_finder.pricing import classify
from lodging_finder.records import Measurement
from lodging_finder.spec import MOVING_MODES, Criterion, Spec

CLASSES = ("good", "okay", "poor", "bad")
CLASS_FRACTION = {"good": 1.0, "okay": 0.65, "poor": 0.3, "bad": 0.0}
UNKNOWN_FRACTION = 0.5
BUILTIN_LABELS = {
    "price": "Price",
    "availability": "Dates",
    "beds": "Beds",
    "type": "Type",
    "restaurants": "Restaurants",
    "groceries": "Groceries",
    "transit": "Transit",
    "weather": "Weather",
}
_BED_CLASS = {"great": "good", "good": "good", "tight": "okay", "unknown": "unknown", "no": "bad"}
_AVAILABILITY_CLASS = {"open": "good", "unverified": "okay", "closed": "bad"}
_PRICE_CLASS = {"green": "good", "yellow": "okay", "orange": "poor", "red": "bad", "over": "bad"}
_WALK_WORDS = {"foot": "on foot", "bike": "by bike", "car": "by car"}


@dataclass(frozen=True)
class FactorResult:
    """One factor's outcome for one property.

    ``cls`` is good, okay, poor or bad, ``unknown`` when the fact is missing, or
    ``neutral`` for a factor shown without a judgment. ``fraction`` is the share
    of the factor's weight earned, or None when it is not scored.
    """

    id: str
    label: str
    kind: str
    cls: str
    level: str
    detail: str
    fraction: float | None
    weight: float
    rejected: bool = False
    reject_reason: str = ""
    evidence: str = ""


@dataclass(frozen=True)
class Scorecard:
    """Every factor result for a property, with its match score."""

    slug: str
    results: tuple[FactorResult, ...]
    match_score: float

    @property
    def rejections(self) -> tuple[FactorResult, ...]:
        """Results that rule the property out."""
        return tuple(result for result in self.results if result.rejected)

    @property
    def rejected(self) -> bool:
        """Whether any factor rules the property out."""
        return bool(self.rejections)

    def result(self, factor_id: str) -> FactorResult | None:
        """Return the result for a factor id, or None when it is not scored."""
        for result in self.results:
            if result.id == factor_id:
                return result
        return None


def _class_from_fraction(fraction: float) -> str:
    if fraction >= 0.75:
        return "good"
    if fraction >= 0.5:
        return "okay"
    if fraction >= 0.25:
        return "poor"
    return "bad"


def _unknown(factor_id: str, label: str, kind: str, weight: float, detail: str) -> FactorResult:
    return FactorResult(factor_id, label, kind, "unknown", "unknown", detail, None, weight)


def _food(
    factor_id: str, spec: Spec, measurement: Measurement | None, weight: float
) -> FactorResult:
    label = BUILTIN_LABELS[factor_id]
    if measurement is None:
        return _unknown(factor_id, label, "builtin", weight, "not measured")
    limits = spec.features[factor_id].minutes
    raw = measurement.detail.get("minutes") or {}
    reachable = []
    for mode in MOVING_MODES:
        minutes = raw.get(mode)
        if mode in limits and isinstance(minutes, (int, float)) and minutes <= limits[mode]:
            reachable.append((mode, float(minutes)))
    if reachable:
        mode, minutes = reachable[0]
        walking_preferred = "foot" in spec.travel.modes
        cls = "good" if mode == "foot" or not walking_preferred else "okay"
        detail = f"{minutes:g} min {_WALK_WORDS[mode]}"
        return FactorResult(
            factor_id, label, "builtin", cls, cls, detail, CLASS_FRACTION[cls], weight
        )
    searched = measurement.detail.get("searched") or {}
    if all(searched.get(mode) for mode in limits):
        return FactorResult(
            factor_id,
            label,
            "builtin",
            "poor",
            "poor",
            "none within the limits",
            CLASS_FRACTION["poor"],
            weight,
        )
    return _unknown(factor_id, label, "builtin", weight, "location too uncertain to measure")


def _classed_measure(
    factor_id: str, measurement: Measurement | None, weight: float
) -> FactorResult:
    label = BUILTIN_LABELS[factor_id]
    cls = measurement.detail.get("class") if measurement else None
    if cls not in CLASSES:
        return _unknown(factor_id, label, "builtin", weight, "not measured")
    detail = str(measurement.detail.get("summary", "")) if measurement else ""
    return FactorResult(factor_id, label, "builtin", cls, cls, detail, CLASS_FRACTION[cls], weight)


def _builtin_results(spec: Spec, facts: Facts) -> list[FactorResult]:
    results: list[FactorResult] = []
    for name, factor in spec.factors.items():
        if not factor.enabled:
            continue
        label = BUILTIN_LABELS[name]
        weight = factor.weight
        if name == "price":
            price = facts.price
            value = price.worst_case if price else None
            band = classify(value, spec.budget.bands())
            if band == "unknown":
                results.append(_unknown(name, label, "builtin", weight, "no price for the dates"))
                continue
            cls = _PRICE_CLASS[band]
            over = band == "over"
            limit_text = f"price is above the {spec.budget.total_limit:,.0f} limit"
            detail = f"{value:,.0f} {spec.budget.currency}"
            if price is not None and price.is_range:
                detail += " at the top of an unconfirmed range"
            results.append(
                FactorResult(
                    name,
                    label,
                    "builtin",
                    cls,
                    band,
                    detail,
                    CLASS_FRACTION[cls],
                    weight,
                    rejected=over,
                    reject_reason=limit_text if over else "",
                    evidence=detail,
                )
            )
        elif name == "availability":
            check = facts.availability
            cls = _AVAILABILITY_CLASS[check.state]
            closed = check.state == "closed"
            detail = "; ".join(check.reasons) or check.state
            results.append(
                FactorResult(
                    name,
                    label,
                    "builtin",
                    cls,
                    check.state,
                    detail,
                    CLASS_FRACTION[cls],
                    weight,
                    rejected=closed,
                    reject_reason=detail if closed else "",
                    evidence=detail,
                )
            )
        elif name == "beds":
            plan = facts.bed_plan
            cls = _BED_CLASS[plan.level]
            no_fit = plan.level == "no" or facts.occupancy_ok is False
            fraction = None if cls == "unknown" else CLASS_FRACTION[cls]
            reason = ""
            if plan.level == "no":
                reason = "the beds cannot hold the party: " + plan.summary
            elif facts.occupancy_ok is False:
                reason = "stated maximum occupancy is below the party size"
            if plan.unplaced:
                concise = "no bed for " + ", ".join(plan.unplaced)
            elif plan.compromises:
                concise = "; ".join(plan.compromises)
            else:
                concise = "every group has its beds"
            results.append(
                FactorResult(
                    name,
                    label,
                    "builtin",
                    "bad" if no_fit else cls,
                    plan.level,
                    concise,
                    0.0 if no_fit else fraction,
                    weight,
                    rejected=no_fit,
                    reject_reason=reason,
                    evidence=plan.summary,
                )
            )
        elif name == "type":
            listing = facts.prop.base
            detail = listing.room_type or listing.property_type
            results.append(
                FactorResult(name, label, "builtin", "neutral", detail, detail, None, weight)
            )
        elif name in ("restaurants", "groceries"):
            results.append(_food(name, spec, facts.measures.get(name), weight))
        else:
            results.append(_classed_measure(name, facts.measures.get(name), weight))
    return results


def _applies(criterion: Criterion, levels: Mapping[str, str]) -> bool:
    condition = criterion.condition
    if condition is None:
        return True
    target = levels.get(condition.criterion)
    matches = target in condition.levels
    return matches if condition.mode == "when" else not matches


def _scoring_result(
    criterion: Criterion, value: float | None, measure: str
) -> tuple[str, float | None, str]:
    """Return class, fraction, and detail for a numeric value under a scoring rule."""
    if value is None:
        return "unknown", None, "not measured"
    scoring = criterion.scoring
    unit = "" if criterion.rule.get("measure") == "count" else " min"
    text = f"{value:g}{unit}"
    if scoring is None:
        return "good", 1.0, text
    if scoring.linear is not None:
        best, worst = scoring.linear
        fraction = (worst - value) / (worst - best)
        fraction = min(max(fraction, 0.0), 1.0)
        return _class_from_fraction(fraction), fraction, text
    counting = measure == "count"
    top = max((step.points for step in scoring.steps), default=0.0)
    for step in scoring.steps:
        if (value >= step.limit) if counting else (value <= step.limit):
            fraction = step.points / top if top else CLASS_FRACTION[step.cls]
            return step.cls, fraction, text
    return "bad", 0.0, text


def _criterion_result(
    criterion: Criterion, facts: Facts, levels: Mapping[str, str], spec: Spec
) -> FactorResult | None:
    kind, label, weight = criterion.kind, criterion.label, criterion.weight
    applies = _applies(criterion, levels)

    def done(
        cls: str, level: str, detail: str, fraction: float | None, reject: bool, reason: str = ""
    ) -> FactorResult:
        rejected = reject and applies
        return FactorResult(
            criterion.id,
            label,
            kind,
            cls,
            level,
            detail,
            fraction,
            weight,
            rejected=rejected,
            reject_reason=reason if rejected else "",
            evidence=detail,
        )

    if kind in ("deduction", "off"):
        return None

    if kind == "check":
        check = str(criterion.rule.get("check"))
        if check == "availability":
            state = facts.availability.state
            cls = _AVAILABILITY_CLASS[state]
            return done(
                cls,
                state,
                "; ".join(facts.availability.reasons) or state,
                CLASS_FRACTION[cls],
                state == "closed",
                "the trip dates are not available",
            )
        if check == "party_fit":
            plan = facts.bed_plan
            cls = _BED_CLASS[plan.level]
            fraction = None if cls == "unknown" else CLASS_FRACTION[cls]
            return done(
                cls,
                plan.level,
                plan.summary,
                fraction,
                plan.level == "no",
                "the beds cannot hold the party",
            )
        level = levels.get("drive_up", "unknown")
        if level == "unknown":
            return _unknown(criterion.id, label, kind, weight, "drive-up access not recorded")
        ok = level.lower() in ("yes", "true", "drive_up")
        return done(
            "good" if ok else "bad",
            level,
            f"drive-up access: {level}",
            1.0 if ok else 0.0,
            not ok,
            "no drive-up access",
        )

    if kind == "distance_to":
        measurement = facts.measures.get(criterion.id)
        value = measurement.value if measurement else None
        measure = str(criterion.rule.get("measure", "nearest"))
        cls, fraction, detail = _scoring_result(criterion, value, measure)
        limit = criterion.rule.get("max_minutes")
        over = (
            value is not None
            and measure == "nearest"
            and isinstance(limit, (int, float))
            and value > limit
        )
        if over and criterion.scoring is None:
            cls, fraction = "bad", 0.0
        if cls == "unknown":
            return _unknown(criterion.id, label, kind, weight, detail)
        return done(
            cls,
            cls,
            detail,
            fraction,
            criterion.required and over,
            f"{detail} is beyond the {limit} minute limit",
        )

    if kind == "distance_away":
        measurement = facts.measures.get(criterion.id)
        value = measurement.value if measurement else None
        if value is None:
            return _unknown(
                criterion.id, label, kind, weight, "not measured or location too uncertain"
            )
        failed = int(value)
        cls = "good" if failed == 0 else "poor" if failed == 1 else "bad"
        detail = "no check failed" if failed == 0 else f"{failed} check(s) failed"
        return done(
            cls, cls, detail, CLASS_FRACTION[cls], criterion.required and failed > 0, detail
        )

    if kind == "area":
        measurement = facts.measures.get(criterion.id)
        value = measurement.value if measurement else None
        if value is None:
            return _unknown(
                criterion.id, label, kind, weight, "location too uncertain for a boundary check"
            )
        wanted = bool(criterion.rule.get("inside", True))
        ok = bool(value) == wanted
        where = "inside" if value else "outside"
        return done(
            "good" if ok else "bad",
            where,
            f"{where} the area",
            1.0 if ok else 0.0,
            criterion.required and not ok,
            f"the listing is {where} {label}",
        )

    # Graded, judged, and display criteria read a level label
    level = levels.get(criterion.id)
    if level is None:
        return _unknown(criterion.id, label, kind, weight, "not yet recorded")
    if not criterion.levels:
        ok = level.lower() in ("yes", "true")
        cls = "good" if ok else "bad"
        return done(cls, level, f"{label}: {level}", CLASS_FRACTION[cls], False)
    match = next((item for item in criterion.levels if item.label == level), None)
    if match is None:
        return _unknown(criterion.id, label, kind, weight, f"level {level!r} is not in the spec")
    top = max((item.points for item in criterion.levels), default=0.0)
    fraction = match.points / top if top > 0 else CLASS_FRACTION[match.cls]
    return done(
        match.cls,
        match.label,
        f"{label}: {match.label}",
        fraction,
        match.reject,
        f"{label} is {match.label}",
    )


def score_property(spec: Spec, facts: Facts) -> Scorecard:
    """Score one property.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    facts : Facts
        Facts from `build_facts`.

    Returns
    -------
    Scorecard
        One result per enabled built-in factor and per criterion, plus the
        weighted match score from 0 to 100. Unknown results count as
        ``UNKNOWN_FRACTION`` so a place with unverified claims ranks below one
        with confirmed good ones.
    """
    results = _builtin_results(spec, facts)
    for criterion in spec.criteria:
        result = _criterion_result(criterion, facts, facts.levels, spec)
        if result is not None:
            results.append(result)

    earned = total = 0.0
    for result in results:
        if result.weight <= 0 or result.cls == "neutral":
            continue
        fraction = UNKNOWN_FRACTION if result.fraction is None else result.fraction
        earned += result.weight * fraction
        total += result.weight
    match = round(100 * earned / total, 1) if total else 0.0
    return Scorecard(facts.prop.slug, tuple(results), match)


def rank(cards: Sequence[Scorecard]) -> list[Scorecard]:
    """Order scorecards from best match to worst, rejected ones last.

    Parameters
    ----------
    cards : sequence of Scorecard
        Scorecards to order.

    Returns
    -------
    list of Scorecard
        Kept cards by descending match score, then the rejected cards.
    """
    return sorted(cards, key=lambda card: (card.rejected, -card.match_score, card.slug))
