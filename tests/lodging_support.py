"""Builders shared by the lodging-finder tests."""

import copy
import json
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


class Seq:
    """Answers a route gives one per request, the last repeating."""

    def __init__(self, *answers: Any) -> None:
        self.answers = answers


class FakeTransport:
    """A transport that answers requests from a route table.

    Each route is ``(needle, answer)``. The first route whose needle appears in
    the request URL or form data answers. An answer is a ``RawResponse``, a
    JSON-able value, text, a callable taking the request, or a ``Seq`` consumed
    one item per request. An unmatched request fails the test.
    """

    def __init__(self, routes: list[tuple[str, Any]]) -> None:
        self.routes = routes
        self.calls: list[Any] = []
        self._counts: dict[int, int] = {}

    def __call__(self, request: Any) -> Any:
        from lodging_finder.net import RawResponse

        self.calls.append(request)
        haystack = request.url + "\n" + (request.data or "")
        for index, (needle, answer) in enumerate(self.routes):
            if needle not in haystack:
                continue
            if isinstance(answer, Seq):
                position = self._counts.get(index, 0)
                self._counts[index] = position + 1
                answer = answer.answers[min(position, len(answer.answers) - 1)]
            if callable(answer):
                answer = answer(request)
            if isinstance(answer, RawResponse):
                return answer
            if isinstance(answer, (dict, list)):
                answer = json.dumps(answer)
            return RawResponse(200, str(answer).encode())
        raise AssertionError(f"no route for {request.url} {request.data!r}")

    def count(self, needle: str) -> int:
        """Return how many requests matched a needle."""
        return sum(1 for call in self.calls if needle in call.url + (call.data or ""))


def make_fetcher(tmp_path: Any, transport: Any, start: float = 1_800_000_000.0) -> Any:
    """Return a fetcher over a temp cache with a fake clock, and its sleep log.

    Returns
    -------
    tuple
        ``(fetcher, sleeps, clock)`` where ``clock`` is a one-item list holding
        the current time so tests can advance it.
    """
    from lodging_finder.net import Cache, Fetcher

    sleeps: list[float] = []
    clock = [start]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    fetcher = Fetcher(
        Cache(tmp_path / "cache"),
        transport,
        sleep=sleep,
        now=lambda: clock[0],
        agent="lodging-finder/test",
    )
    return fetcher, sleeps, clock


def street(
    first_id: int,
    count: int,
    lat: float,
    lng: float,
    tags: dict[str, str],
    step: float = 0.0009,
) -> list[dict[str, Any]]:
    """Return nodes and one way along a north-south line.

    Nodes are about 100 m apart at the default step, and the way id is
    ``first_id + 1000``.
    """
    nodes = [
        {"type": "node", "id": first_id + index, "lat": lat + index * step, "lon": lng}
        for index in range(count)
    ]
    way = {
        "type": "way",
        "id": first_id + 1000,
        "nodes": [node["id"] for node in nodes],
        "tags": tags,
    }
    return [*nodes, way]
