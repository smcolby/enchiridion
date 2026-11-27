"""Top picks and per-complex caps."""

from collections.abc import Sequence
from dataclasses import dataclass

from lodging_finder.facts import Facts
from lodging_finder.score import Scorecard
from lodging_finder.spec import Spec

FIT_LEVELS = ("great", "good", "tight")
TOP_PICKS = 5
CARDS_PER_COMPLEX = 3


@dataclass(frozen=True)
class Pick:
    """A chosen top pick."""

    slug: str
    complex: str
    match_score: float
    price: float | None


@dataclass(frozen=True)
class CapResult:
    """Cards kept per complex and the ones listed under "more at this complex"."""

    kept: tuple[str, ...]
    overflow: dict[str, tuple[str, ...]]


def ineligible_reasons(spec: Spec, card: Scorecard, facts: Facts) -> list[str]:
    """Return why a property cannot be a top pick, empty when it can.

    A pick must pass every rule, have its dates confirmed, carry a price within
    the limit (a flagged range counts), fit the party in its beds, and have a
    known result for every criterion that can rule a listing out.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    card : Scorecard
        The property's scorecard.
    facts : Facts
        The facts the card was scored from.

    Returns
    -------
    list of str
        One reason per failed requirement.
    """
    reasons = [f"ruled out on {result.id}" for result in card.rejections]
    if facts.availability.state != "open":
        reasons.append("dates are not confirmed open")
    price = facts.price
    worst = price.worst_case if price else None
    if worst is None:
        reasons.append("no price for the dates")
    elif worst > spec.budget.total_limit:
        reasons.append("price is above the limit")
    if facts.bed_plan.level not in FIT_LEVELS:
        reasons.append(f"bed fit is {facts.bed_plan.level}")
    if facts.occupancy_ok is False:
        reasons.append("stated occupancy is below the party size")

    # Criteria that can rule a place out must be confirmed before it is picked
    for criterion in spec.criteria:
        gate = criterion.required or any(level.reject for level in criterion.levels)
        result = card.result(criterion.id)
        if gate and result is not None and result.cls == "unknown":
            reasons.append(f"{criterion.id} is not confirmed")
    return reasons


def top_picks(
    spec: Spec,
    entries: Sequence[tuple[Scorecard, Facts]],
    limit: int = TOP_PICKS,
) -> list[Pick]:
    """Choose the best eligible properties, at most one per complex.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    entries : sequence of tuple
        Each property's scorecard and facts.
    limit : int, optional
        Most picks to return. Defaults to 5.

    Returns
    -------
    list of Pick
        Picks by match score, then lower price, then slug.
    """
    eligible = [
        (card, facts) for card, facts in entries if not ineligible_reasons(spec, card, facts)
    ]

    def order(entry: tuple[Scorecard, Facts]) -> tuple[float, float, str]:
        card, facts = entry
        price = facts.price.worst_case if facts.price else None
        return (-card.match_score, price if price is not None else float("inf"), card.slug)

    picks: list[Pick] = []
    used: set[str] = set()
    for card, facts in sorted(eligible, key=order):
        complex_name = facts.prop.complex.lower()
        if complex_name and complex_name in used:
            continue
        used.add(complex_name)
        price = facts.price.worst_case if facts.price else None
        picks.append(Pick(card.slug, facts.prop.complex, card.match_score, price))
        if len(picks) == limit:
            break
    return picks


def cap_per_complex(
    entries: Sequence[tuple[Scorecard, Facts]], cap: int = CARDS_PER_COMPLEX
) -> CapResult:
    """Limit cards per complex, listing the rest under the complex.

    Hotel room types of one hotel share a complex, so they are capped the same
    way.

    Parameters
    ----------
    entries : sequence of tuple
        Scorecards and facts, already in display order.
    cap : int, optional
        Cards shown per complex. Defaults to 3.

    Returns
    -------
    CapResult
        Kept slugs in display order and the overflow slugs per complex.
    """
    kept: list[str] = []
    overflow: dict[str, list[str]] = {}
    counts: dict[str, int] = {}
    for card, facts in entries:
        complex_name = facts.prop.complex
        if not complex_name:
            kept.append(card.slug)
            continue
        key = complex_name.lower()
        counts[key] = counts.get(key, 0) + 1
        if counts[key] <= cap:
            kept.append(card.slug)
        else:
            overflow.setdefault(complex_name, []).append(card.slug)
    return CapResult(tuple(kept), {name: tuple(slugs) for name, slugs in overflow.items()})
