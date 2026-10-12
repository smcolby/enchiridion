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
