"""Top-pick notes generated from record fields with a fixed template.

The template covers layout, feature evidence, price and deductions, and
caveats, so the LLM is left only a condensing pass.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from lodging_finder.facts import Facts, resolve_level
from lodging_finder.records import Verdict
from lodging_finder.score import Scorecard
from lodging_finder.spec import Spec

QUOTE_LIMIT = 140
EVIDENCE_KINDS = ("judged", "graded", "distance_to", "distance_away", "area")


@dataclass(frozen=True)
class NoteItem:
    """One line of a pick note, tagged with its section."""

    kind: str
    text: str


def _short(text: str, limit: int = QUOTE_LIMIT) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "..."


def _verdict_quote(facts: Facts, criterion_id: str, verdicts: Sequence[Verdict]) -> str:
    slugs = {listing.slug for listing in facts.prop.channels}
    complex_name = facts.prop.complex.lower()
    candidates = [
        verdict
        for verdict in verdicts
        if verdict.criterion == criterion_id
        and (verdict.slug in slugs or (complex_name and verdict.complex.lower() == complex_name))
    ]
    for verdict in sorted(candidates, key=lambda item: item.verified_at, reverse=True):
        for item in verdict.evidence:
            if item.independent:
                return f' "{_short(item.quote)}" ({item.source})'
    return ""


def pick_note(
    spec: Spec, card: Scorecard, facts: Facts, verdicts: Sequence[Verdict] = ()
) -> list[NoteItem]:
    """Build the note items for one top pick.

    Parameters
    ----------
    spec : Spec
        The trip spec.
    card : Scorecard
        The pick's scorecard.
    facts : Facts
        The facts the card was scored from.
    verdicts : sequence of Verdict, optional
        Verdicts, used to quote the independent evidence behind a strength.

    Returns
    -------
    list of NoteItem
        Layout, then feature evidence, then price, then caveats.
    """
    items: list[NoteItem] = []
    plan = facts.bed_plan

    # Layout comes straight from the bed plan
    items.append(NoteItem("layout", f"Beds: {plan.summary}"))

    # Strengths are the scored features that came out good or okay
    for result in card.results:
        if result.kind not in EVIDENCE_KINDS or result.cls not in ("good", "okay"):
            continue
        if result.weight <= 0:
            continue
        quote = _verdict_quote(facts, result.id, verdicts)
        items.append(NoteItem("evidence", f"{result.label}: {result.detail}.{quote}"))

    # Price shows the real total and, when deducted, the value taken off
    price = facts.price
    currency = spec.budget.currency
    if price is not None and price.total is not None:
        text = f"Price: {price.total:,.0f} {currency} all in"
        if price.deductions:
            text += (
                f"; {price.deducted:,.0f} {currency} after deducting {price.deductions:,.0f} "
                "for included meals and passes"
            )
        if price.month_minimum:
            text += f"; books {price.nights} nights"
        items.append(NoteItem("price", text))
    elif price is not None and price.low is not None and price.high is not None:
        items.append(
            NoteItem(
                "price",
                f"Price: unconfirmed, between {price.low:,.0f} and {price.high:,.0f} {currency}",
            )
        )

    # Caveats keep what is estimated, unknown, or a compromise in view
    if price is not None and price.estimated and not price.is_range:
        items.append(NoteItem("caveat", "Taxes are estimated from the spec's rules, not itemized."))
    if any(rule.placeholder for rule in spec.budget.taxes):
        items.append(NoteItem("caveat", "A tax rate in the spec is a placeholder."))
    for note in plan.compromises:
        items.append(NoteItem("caveat", note.capitalize() + "."))
    if facts.availability.state == "unverified":
        reasons = "; ".join(facts.availability.reasons) or "dates not confirmed"
        items.append(NoteItem("caveat", f"Dates: {reasons}."))
    for result in card.results:
        if result.cls == "unknown" and result.weight > 0 and result.id not in ("price",):
            items.append(NoteItem("caveat", f"{result.label} is not confirmed."))
    return items


def render_note(items: Sequence[NoteItem]) -> str:
    """Join note items into one text block, one item per line.

    Parameters
    ----------
    items : sequence of NoteItem
        Items from `pick_note`.

    Returns
    -------
    str
        The note, ready for a condensing pass.
    """
    return "\n".join(item.text for item in items)


def level_for(facts: Facts, criterion_id: str, verdicts: Sequence[Verdict]) -> str | None:
    """Return the level a verdict gives a criterion for the property, or None."""
    return resolve_level(facts.prop, criterion_id, verdicts)
