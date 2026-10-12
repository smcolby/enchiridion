"""Tests for lodging-finder record schemas and the project record check."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from lodging_finder import check, project, records
from lodging_finder.spec import parse_spec
from lodging_support import listing_dict, quote_dict, spec_dict


def _problems(parse: Any, raw: dict[str, Any]) -> list[str]:
    with pytest.raises(records.RecordError) as caught:
        parse(raw)
    return caught.value.problems


# Listings


def test_minimal_listing_parses() -> None:
    listing = records.parse_listing(listing_dict())

    assert listing.slug == "alpha-house"
    assert listing.availability is not None
    assert listing.availability.status == "available"
    assert listing.quotes == ()


def test_listing_problems_are_reported_together() -> None:
    raw = {"slug": "Bad Slug", "name": "x", "source": "carrier-pigeon", "fetched_at": "yesterday"}

    problems = _problems(records.parse_listing, raw)

    assert any(p.startswith("listing.url: required") for p in problems)
    assert any("slug must be lowercase" in p for p in problems)
    assert any(p.startswith("listing.source: expected one of") for p in problems)
    assert any(p.startswith("listing.fetched_at: expected an ISO date") for p in problems)


def test_timestamps_need_an_offset() -> None:
    raw = listing_dict(fetched_at="2027-01-10T10:00:00")

    problems = _problems(records.parse_listing, raw)

    assert any("needs a time zone offset" in p for p in problems)


def test_unknown_fields_are_rejected() -> None:
    problems = _problems(records.parse_listing, listing_dict(sleeps=12))

    assert any(p.startswith("listing.sleeps: unknown key") for p in problems)


def test_currency_is_a_three_letter_code() -> None:
    problems = _problems(records.parse_listing, listing_dict(currency="euro"))

    assert any(p.startswith("listing.currency: expected a three-letter code") for p in problems)


def test_bedroom_needs_a_quote() -> None:
    raw = listing_dict(bedrooms=[{"room": "Bedroom 1", "beds": ["queen"]}])

    assert "listing.bedrooms[0].quote: required" in _problems(records.parse_listing, raw)


def test_bedrooms_keep_beds_and_quote() -> None:
    raw = listing_dict(bedrooms=[{"room": "Bedroom 1", "beds": ["queen"], "quote": "1 queen bed"}])

    listing = records.parse_listing(raw)

    assert listing.bedrooms[0].beds == ("queen",)
    assert listing.bedrooms[0].building == "main"


def test_graded_value_needs_a_quote_unless_unknown() -> None:
    bad = listing_dict(graded={"pool": {"level": "private"}})
    ok = listing_dict(graded={"pool": {"level": "unknown"}})

    assert "listing.graded.pool.quote: required for a graded value" in _problems(
        records.parse_listing, bad
    )
    assert records.parse_listing(ok).graded["pool"].level == "unknown"


def test_floor_and_lift_carry_quotes() -> None:
    raw = listing_dict(
        floor={"value": 3, "quote": "Third floor, no lift"},
        lift={"value": "no", "quote": "Third floor, no lift"},
    )

    listing = records.parse_listing(raw)

    assert listing.floor is not None
    assert listing.floor.level == "3"
    assert listing.lift is not None
    assert listing.lift.level == "no"


def test_cot_status_needs_a_quote_unless_unknown() -> None:
    bad = listing_dict(cot={"status": "yes"})
    ok = listing_dict(cot={"status": "unknown"})

    assert any(
        "required when the status is not unknown" in p
        for p in _problems(records.parse_listing, bad)
    )
    cot = records.parse_listing(ok).cot
    assert cot is not None
    assert cot.status == "unknown"


def test_arrival_days_must_be_weekdays() -> None:
    problems = _problems(records.parse_listing, listing_dict(arrival_days=["Sat"]))

    assert any(
        p.startswith("listing.arrival_days[0]: expected a lowercase weekday") for p in problems
    )


def test_availability_needs_every_field() -> None:
    raw = listing_dict(availability={"status": "available"})

    problems = _problems(records.parse_listing, raw)

    assert "listing.availability.method: required" in problems
    assert "listing.availability.checked_at: required" in problems


def test_location_precision_must_be_known() -> None:
    raw = listing_dict(location={"lat": 1.0, "lng": 2.0, "precision": "roughly", "source": "card"})

    problems = _problems(records.parse_listing, raw)

    assert any(p.startswith("listing.location.precision: expected one of house") for p in problems)


# Quotes


def test_booking_quote_needs_a_total_or_rent() -> None:
    raw = listing_dict(quotes=[quote_dict(total=None)])

    problems = _problems(records.parse_listing, raw)

    assert any("a booking_quote needs a total or a rent" in p for p in problems)


def test_price_range_needs_both_ends() -> None:
    raw = listing_dict(quotes=[quote_dict(kind="price_range", total=None, rent=900)])

    problems = _problems(records.parse_listing, raw)

    assert any("a price_range needs rent (the low end) and rent_high" in p for p in problems)


def test_price_range_high_cannot_be_below_low() -> None:
    quote = quote_dict(kind="price_range", total=None, rent=900, rent_high=800)

    problems = _problems(records.parse_listing, listing_dict(quotes=[quote]))

    assert any("rent_high: must not be below rent" in p for p in problems)


def test_negative_amounts_are_rejected() -> None:
    problems = _problems(records.parse_listing, listing_dict(quotes=[quote_dict(total=-5)]))

    assert any("quotes[0].total: must not be negative" in p for p in problems)


# Verdicts


def _verdict(**fields: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "slug": "alpha-house",
        "criterion": "beach",
        "level": "direct",
        "evidence": [
            {
                "quote": "Steps from the lawn to the sand",
                "source": "https://reviews.example/1",
                "independent": True,
            }
        ],
        "verified_at": "2027-01-11T09:00:00+01:00",
    }
    raw.update(fields)
    return raw


def test_verdict_with_independent_evidence_parses() -> None:
    verdict = records.parse_verdict(_verdict())

    assert verdict.scope == "listing"
    assert verdict.evidence[0].independent


def test_verdict_needs_an_independent_source() -> None:
    evidence = [{"quote": "Listing says beachfront", "source": "listing", "independent": False}]

    problems = _problems(records.parse_verdict, _verdict(evidence=evidence))

    assert any("needs one independent source" in p for p in problems)


def test_verdict_needs_a_quote_unless_unknown() -> None:
    assert any(
        "needs at least one quote" in p
        for p in _problems(records.parse_verdict, _verdict(evidence=[]))
    )
    assert records.parse_verdict(_verdict(level="unknown", evidence=[])).level == "unknown"


def test_verdict_scope_is_a_listing_or_a_complex() -> None:
    both = _verdict(complex="Sunset Towers")
    neither = _verdict(slug=None)
    unit_only = _verdict(slug=None, unit="B506")

    assert any("not both" in p for p in _problems(records.parse_verdict, both))
    assert any("needs a slug, or a complex" in p for p in _problems(records.parse_verdict, neither))
    assert any("also needs its complex" in p for p in _problems(records.parse_verdict, unit_only))


def test_unit_verdict_scope() -> None:
    verdict = records.parse_verdict(_verdict(slug=None, complex="Sunset Towers", unit="B506"))

    assert verdict.scope == "unit"


# Patches, screened, searches, measurements


def test_patch_cannot_change_identity() -> None:
    entry = {
        "slug": "alpha-house",
        "set": {"slug": "other"},
        "reason": "x",
        "at": "2027-01-12T10:00:00+01:00",
    }

    assert any("'slug' cannot be patched" in p for p in _problems(records.parse_patch, entry))


def test_patch_needs_a_change_and_a_reason() -> None:
    entry = {"slug": "alpha-house", "at": "2027-01-12T10:00:00+01:00"}

    problems = _problems(records.parse_patch, entry)

    assert "patch: needs set or unset" in problems
    assert "patch.reason: required" in problems


def test_screened_entry_names_the_failed_criterion() -> None:
    entry = {
        "name": "Villa X",
        "url": "https://example.com/x",
        "reason": "across the road from the sand",
        "evidence": "Photo caption: 'cross the road to the beach'",
        "checked_at": "2027-01-12T10:00:00+01:00",
    }

    assert "screened.criterion: required" in _problems(records.parse_screened, entry)


def test_search_record_keeps_filters_and_criterion_ids() -> None:
    raw = {
        "site": "airbnb",
        "url": "https://example.com/s",
        "filters": {"amenities": ["pool"]},
        "criteria": ["pool"],
        "run_at": "2027-01-12T10:00:00+01:00",
        "results": 40,
    }

    search = records.parse_search(raw)

    assert search.filters == {"amenities": ["pool"]}
    assert search.criteria == ("pool",)


def test_measurement_allows_an_unknown_value() -> None:
    raw = {
        "slug": "alpha-house",
        "measure": "ride_to_dam",
        "value": None,
        "unit": "minutes",
        "source": "routing",
        "computed_at": "2027-01-12T10:00:00+01:00",
        "precision": "area",
    }

    assert records.parse_measurement(raw).value is None


# Spec cross-checks and the project check


def test_graded_fields_must_match_spec_levels() -> None:
    spec_raw = {
        "id": "pool",
        "kind": "graded",
        "levels": [{"label": "private", "class": "good"}, {"label": "none", "class": "bad"}],
    }
    raw = spec_dict()
    raw["criteria"] = [spec_raw]
    spec = parse_spec(raw)
    listing = records.parse_listing(
        listing_dict(
            graded={
                "pool": {"level": "heated", "quote": "Heated pool"},
                "sauna": {"level": "yes", "quote": "Sauna"},
            }
        )
    )

    problems = records.check_listing_against_spec(listing, spec)

    assert any("'heated' is not a level of pool" in p for p in problems)
    assert any("graded.sauna: no criterion with this id" in p for p in problems)


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def test_check_project_counts_and_reports_problems(tmp_path: Path) -> None:
    created = project.init_project(tmp_path / "trip")
    _write(created.root / "records/alpha-house.json", listing_dict())
    _write(created.root / "records/beta-house.json", listing_dict(slug="beta-house", url=None))
    (created.root / "screened/agency.jsonl").write_text("not json\n")

    report = check.check_project(created.root)

    assert report.counts["records"] == 2
    assert report.counts["screened"] == 1
    assert any(p.startswith("beta-house.json: listing.url") for p in report.problems)
    assert any(p.startswith("agency.jsonl:1: not valid JSON") for p in report.problems)
    assert not report.ok


def test_check_project_flags_verdicts_for_unknown_criteria(tmp_path: Path) -> None:
    created = project.init_project(tmp_path / "trip")
    created.spec_path.write_text(yaml.safe_dump(spec_dict()))
    _write(created.root / "verifications/v1.json", _verdict(criterion="ghost"))

    report = check.check_project(created.root)

    assert any("criterion 'ghost' is not in the spec" in p for p in report.problems)
