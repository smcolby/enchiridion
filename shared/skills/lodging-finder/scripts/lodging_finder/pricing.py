"""Turn quotes into comparable all-in prices.

The newest quote per channel wins, then the cheapest valid channel. Tax and fee
rules from the spec add any tax a site's headline price leaves out. Currencies
convert at the rate recorded in the spec. Booking terms such as refundability
are out of scope.
"""

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass

from lodging_finder.records import Listing, Quote
from lodging_finder.spec import PriceBands, Spec

EXACT_KINDS = ("booking_quote", "rate_table")


@dataclass(frozen=True)
class Price:
    """A listing's all-in price in the report currency.

    ``total`` is the real price and ``deducted`` is that price after included
    meals and passes. A range has ``low`` and ``high`` instead of one number.
    """

    channel: str
    slug: str
    url: str
    quoted_at: dt.datetime
    total: float | None
    deductions: float
    low: float | None
    high: float | None
    estimated: bool
    nights: int
    month_minimum: bool
    original_currency: str
    original_total: float | None
    notes: tuple[str, ...] = ()

    @property
    def is_range(self) -> bool:
        """Whether the price is an unconfirmed range."""
        return self.total is None and self.low is not None

    @property
    def deducted(self) -> float | None:
        """Price after deductions, or the low end of a range."""
        if self.total is not None:
            return self.total - self.deductions
        return self.low - self.deductions if self.low is not None else None

    @property
    def worst_case(self) -> float | None:
        """Price used to test the budget: the total, or the high end of a range."""
        if self.total is not None:
            return self.total - self.deductions
        return self.high - self.deductions if self.high is not None else None


def deductions_for(listing: Listing, spec: Spec) -> tuple[float, list[str]]:
    """Return the value of included meals and passes.

    Parameters
    ----------
    listing : Listing
        The listing, with the meals and passes it includes.
    spec : Spec
        The trip spec with meal rates and pass prices.

    Returns
    -------
    total : float
        Value deducted in the report currency.
    notes : list of str
        What was deducted, and passes that could not be valued.
    """
    meals = list(listing.meals_included)
    if listing.breakfast_included and "breakfast" not in meals:
        meals.append("breakfast")
    total = 0.0
    notes: list[str] = []
    for meal in meals:
        value = spec.meal_value(meal)
        if value:
            total += value
            notes.append(f"{meal} included, worth {value:,.0f} {spec.budget.currency}")
    for pass_id in listing.passes_included:
        try:
            value = spec.pass_value(pass_id)
        except KeyError:
            notes.append(f"pass {pass_id!r} is not priced in the spec, so it is not deducted")
            continue
        if value:
            total += value
            notes.append(f"{pass_id} included, worth {value:,.0f} {spec.budget.currency}")
    return total, notes


def _rule_taxes(spec: Spec, rent: float, cleaning: float) -> float:
    ages = spec.party.guest_ages()
    return sum(
        rule.charge(rent=rent, cleaning=cleaning, ages=ages, nights=spec.trip.nights)
        for rule in spec.budget.taxes
        if not rule.included_in_headline
    )


def _all_in(
    quote: Quote, spec: Spec, rent: float | None = None
) -> tuple[float | None, bool, list[str]]:
    """Return the all-in amount for one quote, whether taxes were estimated, and notes."""
    budget = spec.budget

    def money(value: float | None) -> float | None:
        return None if value is None else budget.convert(value, quote.currency)

    total = money(quote.total)
    rent_amount = money(quote.rent) if rent is None else rent
    cleaning = money(quote.cleaning) or 0.0
    other = money(quote.other_fees) or 0.0
    itemized_taxes = money(quote.taxes)
    notes: list[str] = []

    if total is not None:
        if quote.taxes_in_total:
            return total, False, notes
        if itemized_taxes is not None:
            return total + itemized_taxes, False, notes
        base = rent_amount if rent_amount is not None else total - cleaning - other
        added = _rule_taxes(spec, max(base, 0.0), cleaning)
        notes.append("taxes were not itemized, so the spec's tax rules were added")
        return total + added, True, notes

    if rent_amount is None:
        return None, True, ["no total or rent to price"]
    subtotal = rent_amount + cleaning + other
    if quote.taxes_in_total:
        return subtotal, False, notes
    if itemized_taxes is not None:
        return subtotal + itemized_taxes, False, notes
    added = _rule_taxes(spec, rent_amount, cleaning)
    notes.append("priced from a rate table, with taxes from the spec's tax rules")
    return subtotal + added, True, notes


def price_quote(listing: Listing, quote: Quote, spec: Spec) -> Price | None:
    """Price one quote for a listing.

    Parameters
    ----------
    listing : Listing
        The listing the quote belongs to.
    quote : Quote
        The quote to price.
    spec : Spec
        The trip spec.

    Returns
    -------
    Price or None
        None for an inquiry-only quote that carries no figure.

    Raises
    ------
    UnknownCurrencyError
        If the quote's currency has no rate in the spec.
    """
    if quote.kind == "inquiry_only":
        return None
    deductions, notes = deductions_for(listing, spec)
    month = bool(listing.min_stay_nights is not None and listing.min_stay_nights > spec.trip.nights)
    nights = quote.nights or (listing.min_stay_nights if month else None) or spec.trip.nights
    common = {
        "channel": listing.source,
        "slug": listing.slug,
        "url": quote.url or listing.url,
        "quoted_at": quote.quoted_at,
        "deductions": deductions,
        "nights": nights,
        "month_minimum": month,
        "original_currency": quote.currency,
    }

    if quote.kind == "price_range":
        low, _, _ = _all_in(quote, spec)
        high_quote = Quote(
            kind="rate_table",
            currency=quote.currency,
            quoted_at=quote.quoted_at,
            rent=quote.rent_high,
            cleaning=quote.cleaning,
            other_fees=quote.other_fees,
            taxes=quote.taxes,
            taxes_in_total=quote.taxes_in_total,
        )
        high, _, _ = _all_in(high_quote, spec)
        return Price(
            total=None,
            low=low,
            high=high,
            estimated=True,
            original_total=None,
            notes=(*notes, "unconfirmed price range"),
            **common,
        )

    amount, estimated, tax_notes = _all_in(quote, spec)
    if amount is None:
        return None
    return Price(
        total=amount,
        low=None,
        high=None,
        estimated=estimated,
        original_total=quote.total if quote.total is not None else None,
        notes=(*notes, *tax_notes),
        **common,
    )


def channel_prices(listings: Sequence[Listing], spec: Spec) -> list[Price]:
    """Return one price per channel, cheapest first.

    The newest quote on each channel is used. A channel whose newest quote was
    taken on a listing that is not available for the dates is left out, because
    newer information replaces older.

    Parameters
    ----------
    listings : sequence of Listing
        Listings that describe one property, one or more per channel.
    spec : Spec
        The trip spec.

    Returns
    -------
    list of Price
        Exact prices ordered by price after deductions, then unconfirmed ranges
        ordered by their low end.
    """
    newest: dict[str, tuple[Listing, Quote]] = {}
    for listing in listings:
        for quote in listing.quotes:
            current = newest.get(listing.source)
            if current is None or quote.quoted_at > current[1].quoted_at:
                newest[listing.source] = (listing, quote)

    exact: list[Price] = []
    ranges: list[Price] = []
    for listing, quote in newest.values():
        if listing.availability is None or listing.availability.status != "available":
            continue
        priced = price_quote(listing, quote, spec)
        if priced is None:
            continue
        if priced.is_range:
            ranges.append(priced)
        elif quote.kind in EXACT_KINDS:
            exact.append(priced)
    exact.sort(key=lambda price: (price.deducted or 0.0, price.channel))
    ranges.sort(key=lambda price: (price.low or 0.0, price.channel))
    return [*exact, *ranges]


def best_price(listings: Sequence[Listing], spec: Spec) -> Price | None:
    """Return the headline price: the cheapest valid channel.

    Parameters
    ----------
    listings : sequence of Listing
        Listings that describe one property.
    spec : Spec
        The trip spec.

    Returns
    -------
    Price or None
        The cheapest exact price, else the lowest unconfirmed range, else None.
    """
    prices = channel_prices(listings, spec)
    return prices[0] if prices else None


def classify(value: float | None, bands: PriceBands) -> str:
    """Return the price band for a value.

    Parameters
    ----------
    value : float or None
        Price after deductions.
    bands : PriceBands
        Band edges from the spec's budget.

    Returns
    -------
    str
        ``green``, ``yellow``, ``orange``, ``red``, ``over`` when above the limit,
        or ``unknown`` when there is no value.
    """
    if value is None:
        return "unknown"
    if value <= bands.green:
        return "green"
    if value <= bands.yellow:
        return "yellow"
    if value <= bands.orange:
        return "orange"
    if value <= bands.red:
        return "red"
    return "over"
