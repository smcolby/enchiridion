"""Tests for quote pricing, tax rules, currency, deductions, and channel choice."""

from typing import Any

import pytest
from lodging_finder import availability, pricing, records
from lodging_finder.spec import parse_spec
from lodging_support import listing_dict, make_spec, quote_dict, spec_dict

TAX_PERCENT = {
    "id": "tax",
    "kind": "percent",
    "base": "rent_cleaning",
    "amount": 10,
    "source": "regional-notes.md#tax",
}


def _listing(**fields: Any) -> records.Listing:
    return records.parse_listing(listing_dict(**fields))


def _price(listing: records.Listing, spec: Any = None) -> pricing.Price:
    spec = spec or make_spec()
    result = pricing.best_price([listing], spec)
    assert result is not None
    return result


def test_total_with_taxes_included_is_used_as_quoted() -> None:
    listing = _listing(quotes=[quote_dict(total=1000, taxes_in_total=True)])

    price = _price(listing, make_spec(taxes=[TAX_PERCENT]))

    assert price.total == 1000
    assert not price.estimated


def test_missing_tax_is_added_from_the_spec_rules() -> None:
    quote = quote_dict(total=1000, rent=900, cleaning=100, taxes_in_total=False)

    price = _price(_listing(quotes=[quote]), make_spec(taxes=[TAX_PERCENT]))

    assert price.total == pytest.approx(1100)
    assert price.estimated


def test_itemized_taxes_are_added_and_not_estimated() -> None:
    quote = quote_dict(total=1000, taxes=120, taxes_in_total=False)

    price = _price(_listing(quotes=[quote]), make_spec(taxes=[TAX_PERCENT]))

    assert price.total == 1120
    assert not price.estimated


def test_rate_table_adds_cleaning_fees_and_per_person_tax() -> None:
    rule = {
        "id": "city_tax",
        "kind": "per_person_night",
        "amount": 2.5,
        "source": "regional-notes.md#city-tax",
    }
    quote = quote_dict(
        kind="rate_table", total=None, rent=1000, cleaning=100, other_fees=50, taxes_in_total=False
    )

    price = _price(_listing(quotes=[quote]), make_spec(taxes=[rule]))

    # Two adults for seven nights at 2.5 each adds 35
    assert price.total == pytest.approx(1185)
    assert price.estimated


def test_rule_that_sites_already_include_is_not_added_again() -> None:
    rule = {**TAX_PERCENT, "included_in_headline": True}
    quote = quote_dict(total=1000, rent=900, cleaning=100, taxes_in_total=False)

    price = _price(_listing(quotes=[quote]), make_spec(taxes=[rule]))

    assert price.total == 1000


def test_quotes_convert_at_the_recorded_rate() -> None:
    rates = [{"currency": "USD", "rate": 0.9, "date": "2027-01-01"}]
    listing = _listing(currency="USD", quotes=[quote_dict(currency="USD", total=1000)])

    price = _price(listing, make_spec(exchange_rates=rates))

    assert price.total == pytest.approx(900)
    assert price.original_currency == "USD"
    assert price.original_total == 1000


def test_newest_quote_on_a_channel_wins() -> None:
    older = quote_dict(total=900, quoted_at="2027-01-10T10:00:00+01:00")
    newer = quote_dict(total=1100, quoted_at="2027-01-12T10:00:00+01:00")

    price = _price(_listing(quotes=[newer, older]))

    assert price.total == 1100


def test_cheapest_valid_channel_is_the_headline() -> None:
    airbnb = _listing(
        slug="a", source="airbnb", url="https://airbnb.com/1", quotes=[quote_dict(total=1200)]
    )
    vrbo = _listing(
        slug="b", source="vrbo", url="https://vrbo.com/1", quotes=[quote_dict(total=1100)]
    )

    prices = pricing.channel_prices([airbnb, vrbo], make_spec())

    assert [(price.channel, price.total) for price in prices] == [("vrbo", 1100), ("airbnb", 1200)]


def test_unavailable_channel_is_left_out() -> None:
    unavailable = {
        "status": "unavailable",
        "method": "calendar",
        "evidence": "Calendar shows the dates booked",
        "checked_at": "2027-01-12T10:00:00+01:00",
    }
    airbnb = _listing(
        slug="a", source="airbnb", url="https://airbnb.com/1", quotes=[quote_dict(total=1200)]
    )
    vrbo = _listing(
        slug="b",
        source="vrbo",
        url="https://vrbo.com/1",
        quotes=[quote_dict(total=1100)],
        availability=unavailable,
    )

    best = pricing.best_price([airbnb, vrbo], make_spec())

    assert best is not None
    assert best.channel == "airbnb"


def test_included_breakfast_is_deducted_and_both_prices_kept() -> None:
    listing = _listing(breakfast_included=True, quotes=[quote_dict(total=1000)])

    price = _price(listing, make_spec(deductions={"breakfast": 15}))

    # Two adults for seven nights at 15 is 210
    assert price.total == 1000
    assert price.deductions == 210
    assert price.deducted == 790


def test_included_pass_is_deducted_at_purchase_price() -> None:
    passes = [{"id": "card", "price": 30, "per": "person", "source": "n"}]
    listing = _listing(passes_included=["card"], quotes=[quote_dict(total=1000)])

    price = _price(listing, make_spec(passes=passes, deductions={"passes": "purchase_price"}))

    assert price.deductions == 60


def test_unpriced_pass_is_noted_not_deducted() -> None:
    listing = _listing(passes_included=["ghost"], quotes=[quote_dict(total=1000)])

    price = _price(listing, make_spec(deductions={"passes": "purchase_price"}))

    assert price.deductions == 0
    assert any("'ghost' is not priced in the spec" in note for note in price.notes)


def test_month_minimum_prices_the_longer_booking() -> None:
    listing = _listing(min_stay_nights=30, quotes=[quote_dict(total=4000)])

    price = _price(listing)

    assert price.month_minimum
    assert price.nights == 30


def test_price_range_is_unconfirmed_and_tests_the_budget_at_its_high_end() -> None:
    quote = quote_dict(
        kind="price_range", total=None, rent=800, rent_high=1000, taxes_in_total=False
    )

    price = _price(_listing(quotes=[quote]))

    assert price.is_range
    assert price.total is None
    assert (price.low, price.high) == (800, 1000)
    assert price.worst_case == 1000
    assert price.estimated


def test_exact_price_beats_a_range_even_when_dearer() -> None:
    exact = _listing(
        slug="a", source="airbnb", url="https://airbnb.com/1", quotes=[quote_dict(total=1500)]
    )
    ranged = _listing(
        slug="b",
        source="vrbo",
        url="https://vrbo.com/1",
        quotes=[quote_dict(kind="price_range", total=None, rent=500, rent_high=700)],
    )

    best = pricing.best_price([ranged, exact], make_spec())

    assert best is not None
    assert best.total == 1500


def test_inquiry_only_quote_has_no_price() -> None:
    listing = _listing(quotes=[quote_dict(kind="inquiry_only", total=None)])

    assert pricing.best_price([listing], make_spec()) is None


def test_unknown_currency_raises() -> None:
    listing = _listing(currency="GBP", quotes=[quote_dict(currency="GBP", total=1000)])

    with pytest.raises(Exception, match="no exchange rate for GBP"):
        pricing.best_price([listing], make_spec())


@pytest.mark.parametrize(
    ("value", "band"),
    [
        (525, "green"),
        (526, "yellow"),
        (560, "yellow"),
        (595, "orange"),
        (630, "red"),
        (631, "over"),
        (None, "unknown"),
    ],
)
def test_price_bands(value: float | None, band: str) -> None:
    assert pricing.classify(value, make_spec().budget.bands()) == band


# Availability against the trip dates


def _check(**fields: Any) -> availability.AvailabilityCheck:
    return availability.check_availability(_listing(**fields), make_spec())


def test_open_with_a_strong_method() -> None:
    result = _check()

    assert result.state == "open"
    assert result.passes


def test_rate_table_availability_is_unverified() -> None:
    result = _check(
        availability={
            "status": "available",
            "method": "rate_table_only",
            "evidence": "Rate table lists the week",
            "checked_at": "2027-01-10T10:05:00+01:00",
        }
    )

    assert result.state == "unverified"
    assert result.passes


def test_unavailable_dates_close_the_listing() -> None:
    result = _check(
        availability={
            "status": "unavailable",
            "method": "calendar",
            "evidence": "Booked",
            "checked_at": "2027-01-10T10:05:00+01:00",
        }
    )

    assert result.state == "closed"
    assert "the trip dates are unavailable" in result.reasons


def test_arrival_day_rule_is_checked_against_the_trip_weekday() -> None:
    result = _check(arrival_days=["saturday"])

    # The base trip arrives on a Saturday
    assert result.state == "open"

    spec = parse_spec(
        {**spec_dict(), "trip": {"name": "T", "arrival": "2027-06-07", "departure": "2027-06-14"}}
    )
    closed = availability.check_availability(_listing(arrival_days=["saturday"]), spec)

    assert closed.state == "closed"
    assert closed.reasons == ("arrivals only on saturday; the trip arrives on monday",)


def test_arrival_day_check_can_be_switched_off() -> None:
    raw = spec_dict()
    raw["trip"]["arrival"], raw["trip"]["departure"] = "2027-06-07", "2027-06-14"
    raw["trip"]["check_arrival_day"] = False

    result = availability.check_availability(_listing(arrival_days=["saturday"]), parse_spec(raw))

    assert result.state == "open"


def test_departure_day_rule_is_checked() -> None:
    result = _check(departure_days=["sunday"])

    assert result.state == "closed"
    assert "departures only on sunday; the trip departs on saturday" in result.reasons


def test_minimum_stay_above_the_trip_closes_the_listing() -> None:
    result = _check(min_stay_nights=14)

    assert result.state == "closed"
    assert result.reasons == ("minimum stay is 14 nights; the trip is 7",)


def test_minimum_stay_is_allowed_when_a_longer_booking_is_acceptable() -> None:
    raw = spec_dict()
    raw["trip"]["month_booking_ok"] = True

    result = availability.check_availability(_listing(min_stay_nights=30), parse_spec(raw))

    assert result.state == "open"
    assert result.month_minimum


def test_maximum_stay_below_the_trip_closes_the_listing() -> None:
    assert _check(max_stay_nights=5).state == "closed"


def test_missing_availability_is_unverified() -> None:
    raw = listing_dict()
    del raw["availability"]

    result = availability.check_availability(records.parse_listing(raw), make_spec())

    assert result.state == "unverified"


def test_rate_table_marked_all_inclusive_gets_no_added_tax() -> None:
    rule = {"id": "t", "kind": "per_stay", "amount": 50, "source": "regional-notes.md#tax"}
    quote = quote_dict(kind="rate_table", total=None, rent=1000, cleaning=100, taxes_in_total=True)

    price = _price(_listing(quotes=[quote]), make_spec(taxes=[rule]))

    assert price.total == 1100
    assert not price.estimated
