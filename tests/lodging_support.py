"""Builders shared by the lodging-finder tests."""

import copy
from typing import Any

from lodging_finder.spec import Spec, parse_spec


def spec_dict(**budget: Any) -> dict[str, Any]:
    """Return a minimal valid spec: seven nights, two adults, EUR 630 in total."""
    raw: dict[str, Any] = {
        "trip": {"name": "Test trip", "arrival": "2027-06-05", "departure": "2027-06-12"},
        "party": {"groups": [{"id": "a", "adults": 2, "sleeping": {"beds": [2]}}]},
        "travel": {"modes": ["car"]},
        "budget": {"currency": "EUR", "limit": {"amount": 90, "unit": "per_night"}},
    }
    raw["budget"].update(budget)
    return raw


def make_spec(**budget: Any) -> Spec:
    """Parse the minimal spec with budget keys replaced."""
    return parse_spec(spec_dict(**budget))


def listing_dict(**fields: Any) -> dict[str, Any]:
    """Return a minimal valid listing record with fields replaced."""
    raw: dict[str, Any] = {
        "slug": "alpha-house",
        "name": "Alpha House",
        "url": "https://example.com/alpha",
        "source": "agency",
        "fetched_at": "2027-01-10T10:00:00+01:00",
        "currency": "EUR",
        "availability": {
            "status": "available",
            "method": "booking_quote",
            "evidence": "Quote page showed the exact dates",
            "checked_at": "2027-01-10T10:05:00+01:00",
        },
    }
    raw.update(copy.deepcopy(fields))
    return raw


def quote_dict(**fields: Any) -> dict[str, Any]:
    """Return a booking quote with fields replaced."""
    raw: dict[str, Any] = {
        "kind": "booking_quote",
        "currency": "EUR",
        "quoted_at": "2027-01-10T10:05:00+01:00",
        "total": 1000,
        "taxes_in_total": True,
    }
    raw.update(fields)
    return raw


def build(
    spec_raw: dict[str, Any],
    listings: list[dict[str, Any]],
    verdicts: list[dict[str, Any]] | None = None,
    measurements: list[dict[str, Any]] | None = None,
) -> Any:
    """Parse a spec and listings and return the first property's spec and facts.

    Returns
    -------
    tuple
        ``(spec, facts)`` where facts cover all listings merged as one property.
    """
    from lodging_finder import facts, merge, records

    spec = parse_spec(spec_raw)
    parsed = [records.parse_listing(item) for item in listings]
    prop = merge.merge_group(parsed)
    verdict_objects = [records.parse_verdict(item) for item in verdicts or []]
    measure_objects = [records.parse_measurement(item) for item in measurements or []]
    return spec, facts.build_facts(prop, spec, verdict_objects, measure_objects)


def measurement_dict(slug: str, measure: str, value: float | None, **fields: Any) -> dict[str, Any]:
    """Return a measurement record with fields replaced."""
    raw: dict[str, Any] = {
        "slug": slug,
        "measure": measure,
        "value": value,
        "unit": "minutes",
        "source": "routing",
        "precision": "house",
        "computed_at": "2027-01-11T09:00:00+01:00",
    }
    raw.update(fields)
    return raw


def verdict_dict(criterion: str, level: str, **fields: Any) -> dict[str, Any]:
    """Return a verdict with one independent quote, fields replaced."""
    raw: dict[str, Any] = {
        "slug": "alpha-house",
        "criterion": criterion,
        "level": level,
        "evidence": [
            {
                "quote": "Review: we stepped onto the sand",
                "source": "https://reviews.example/1",
                "independent": True,
            }
        ],
        "verified_at": "2027-01-11T09:00:00+01:00",
    }
    raw.update(fields)
    return raw
