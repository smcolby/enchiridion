"""Turn missing facts into a work queue sorted by who can close each gap."""

from collections.abc import Sequence
from dataclasses import dataclass

from lodging_finder.facts import Facts
from lodging_finder.platforms import platform_for
from lodging_finder.score import Scorecard
from lodging_finder.spec import Spec

CLOSERS = ("agent", "browser", "manager", "checkout")

# Brief stubs say what an agent must do to close each kind of gap
BRIEF_STUBS = {
    "price": "Find a dated quote for the exact trip dates and guests, and record it as a quote.",
    "taxes": "Read the itemized taxes on the quote or checkout page and record them in the quote.",
    "availability": "Check the calendar or a dated quote for the nights and record the method.",
    "min_stay": "Find the minimum stay and the arrival and departure days, and record them.",
    "beds": "List every bedroom with its beds exactly as listed, each with a quote from the page.",
    "sleeps": "Record the stated maximum occupancy and whether children or infants count.",
    "cot": "Find whether a crib or cot is listed, and quote the line.",
    "registration_number": "Find the registration or license number the listing shows.",
    "floor_lift": "Find the floor and whether there is a lift, each with a quote.",
    "photo": "Save a photo for the card.",
    "criterion": "Verify the criterion with independent evidence and write a verdict.",
    "measurement": "Find a house-level location so the measurement can run.",
}
_MANAGER_QUESTIONS = {
    "price": "What is the total for the trip dates, including cleaning, fees and taxes?",
    "availability": "Is it free for the trip dates, with these arrival and departure days?",
    "cot": "Is a cot or crib available for the stay, and is there a fee?",
    "registration_number": "What is the registration number for this rental?",
    "floor_lift": "Which floor is the unit on, and is there a lift?",
    "min_stay": "What is the minimum stay, and which arrival days are possible?",
}


@dataclass(frozen=True)
class Gap:
    """One missing fact and who can close it."""

    slug: str
    field: str
    detail: str
    closer: str
    criterion: str = ""

    @property
    def brief(self) -> str:
        """Return the brief stub for this kind of gap."""
        return BRIEF_STUBS.get(self.field, "")


def _closer(facts: Facts, default: str = "agent", inquiry_to_manager: bool = False) -> str:
    listings = facts.prop.channels
    if inquiry_to_manager and any(
        listing.availability and listing.availability.method == "inquiry_only"
        for listing in listings
    ):
        return "manager"
    platforms = [platform_for(listing.url) for listing in listings]
    if platforms and all(platform is not None and platform.browser for platform in platforms):
        return "browser"
    return default


def gaps_for(spec: Spec, card: Scorecard, facts: Facts) -> list[Gap]:
    """List the missing facts for one property.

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
    list of Gap
        One entry per gap, each with the party that can close it: an agent, the
        visible browser, the property's manager, or the checkout page.
    """
    slug = card.slug
    base = facts.prop.base
    gaps: list[Gap] = []

    def add(field: str, detail: str, closer: str, criterion: str = "") -> None:
        gaps.append(Gap(slug, field, detail, closer, criterion))

    # Price and taxes
    price = facts.price
    if price is None:
        add("price", "no price for the dates", _closer(facts, inquiry_to_manager=True))
    elif price.is_range:
        add("price", "an unconfirmed range, not a dated quote", "manager")
    elif price.estimated:
        at_checkout = any(
            (found := platform_for(listing.url)) is not None and found.taxes_at_checkout
            for listing in facts.prop.channels
        )
        add(
            "taxes",
            "taxes estimated from the spec's tax rules",
            "checkout" if at_checkout else _closer(facts),
        )

    # Dates and stay rules
    if facts.availability.state != "open":
        detail = "; ".join(facts.availability.reasons) or facts.availability.state
        if facts.availability.state == "unverified":
            add("availability", detail, _closer(facts, inquiry_to_manager=True))
    if base.min_stay_nights is None and not (
        base.availability and base.availability.method == "booking_quote"
    ):
        add("min_stay", "minimum stay and arrival day not stated", _closer(facts))

    # Beds, occupancy, and cot
    if facts.bed_plan.level == "unknown":
        add("beds", "bed layout missing or not readable", _closer(facts))
    if base.max_occupancy is None:
        add("sleeps", "maximum occupancy not stated", _closer(facts))
    if any(group.cot for group in spec.party.groups):
        status = base.cot.status if base.cot else "unknown"
        if status == "unknown":
            add("cot", "crib or cot policy not stated", _closer(facts))
        elif status in ("on_request", "no"):
            add("cot", f"cot is {status.replace('_', ' ')}", "manager")

    # Fields the spec asks to show
    if "registration_number" in spec.display.show and not any(
        listing.registration_number for listing in facts.prop.channels
    ):
        add("registration_number", "no registration number on the listing", "manager")
    if spec.shows_floor_and_lift and base.floor is None:
        add("floor_lift", "floor and lift not stated", "manager")
    if spec.display.photo_strip > 0 and not any(listing.photos for listing in facts.prop.channels):
        add("photo", "no photo", _closer(facts))

    # Unknown results that a verification or a measurement can settle
    for result in card.results:
        if result.cls != "unknown" or result.weight <= 0:
            continue
        if result.id in ("price", "availability", "beds", "type"):
            continue
        if result.kind in ("distance_to", "distance_away", "area") or result.id in (
            "restaurants",
            "groceries",
            "transit",
            "weather",
        ):
            add("measurement", f"{result.label}: {result.detail}", "agent", result.id)
        else:
            add("criterion", f"{result.label}: {result.detail}", _closer(facts), result.id)
    return gaps


def work_queue(gaps: Sequence[Gap]) -> dict[str, list[Gap]]:
    """Group gaps by closer, in the order agent, browser, manager, checkout.

    Parameters
    ----------
    gaps : sequence of Gap
        Gaps across all properties.

    Returns
    -------
    dict
        Closer to its gaps, sorted by field and slug. Every closer is present.
    """
    queue: dict[str, list[Gap]] = {closer: [] for closer in CLOSERS}
    for gap in gaps:
        queue[gap.closer].append(gap)
    for items in queue.values():
        items.sort(key=lambda gap: (gap.field, gap.slug, gap.criterion))
    return queue


def before_booking(gaps: Sequence[Gap]) -> list[str]:
    """Return the questions for a property's manager, one per gap they can close.

    Parameters
    ----------
    gaps : sequence of Gap
        Gaps for one property.

    Returns
    -------
    list of str
        Questions ready to send, without duplicates, in gap order.
    """
    questions: list[str] = []
    for gap in gaps:
        if gap.closer != "manager":
            continue
        question = _MANAGER_QUESTIONS.get(gap.field)
        if question and question not in questions:
            questions.append(question)
    return questions
