"""Tests for rejection records, spec-change impact, and the gap work queue."""

import copy
import datetime as dt
from typing import Any

from lodging_finder import records, score, screen, validate
from lodging_finder.spec import parse_spec
from lodging_support import build, listing_dict, measurement_dict, quote_dict, spec_dict

NOW = dt.datetime(2027, 1, 12, 10, 0, tzinfo=dt.UTC)
GOOD: dict[str, Any] = {
    "bedrooms": [{"room": "Bedroom 1", "beds": ["king bed"], "quote": "1 king bed"}],
    "max_occupancy": 4,
    "min_stay_nights": 7,
    "quotes": [quote_dict(total=500)],
}


def _spec(**sections: Any) -> dict[str, Any]:
    raw = spec_dict()
    raw.update(copy.deepcopy(sections))
    return raw


def _criteria(*items: dict[str, Any]) -> list[dict[str, Any]]:
    return list(items)


GRADED = {
    "id": "pool",
    "kind": "graded",
    "label": "Pool",
    "weight": 4,
    "levels": [
        {"label": "private", "class": "good", "points": 10},
        {"label": "none", "class": "bad", "points": 0, "reject": True},
    ],
}
DISTANCE = {
    "id": "ride",
    "kind": "distance_to",
    "label": "Ride",
    "rule": {"feature": "restaurants", "mode": "car"},
    "scoring": {"steps": [{"limit": 15, "class": "good"}, {"limit": 20, "class": "okay"}]},
}


# Rejection records


def test_each_failed_criterion_gets_a_screened_entry_with_evidence() -> None:
    listing = listing_dict(**GOOD, graded={"pool": {"level": "none", "quote": "There is no pool"}})
    spec, facts = build(_spec(criteria=[GRADED]), [listing])

    entries = screen.screened_records(score.score_property(spec, facts), facts, NOW)

    assert len(entries) == 1
    entry = entries[0]
    assert entry.criterion == "pool"
    assert entry.slug == "alpha-house"
    assert entry.reason == "Pool is none"
    assert entry.evidence == "Pool: none"
    assert entry.total == 500


def test_a_kept_property_has_no_screened_entries() -> None:
    spec, facts = build(spec_dict(), [listing_dict(**GOOD)])

    assert screen.screened_records(score.score_property(spec, facts), facts, NOW) == []


# Spec changes


def _diff(old: dict[str, Any], new: dict[str, Any]) -> screen.SpecChange:
    return screen.diff_specs(parse_spec(old), parse_spec(new))


def test_identical_specs_change_nothing() -> None:
    change = _diff(spec_dict(), spec_dict())

    assert change.changed == frozenset()


def test_changing_dates_requeues_availability_and_price() -> None:
    new = spec_dict()
    new["trip"]["arrival"], new["trip"]["departure"] = "2027-06-12", "2027-06-19"

    change = _diff(spec_dict(), new)

    assert change.requeue == {"availability", "price"}


def test_changing_the_budget_only_rescores_price() -> None:
    new = spec_dict()
    new["budget"]["limit"]["amount"] = 100

    change = _diff(spec_dict(), new)

    assert change.requeue == frozenset()
    assert change.rescore == {"price"}


def test_changing_a_weight_rescores_without_requeue() -> None:
    old = _spec(criteria=[DISTANCE])
    heavier = copy.deepcopy(DISTANCE)
    heavier["weight"] = 9

    change = _diff(old, _spec(criteria=[heavier]))

    assert change.requeue == frozenset()
    assert change.rescore == {"ride"}


def test_changing_a_scoring_threshold_rescores() -> None:
    old = _spec(criteria=[DISTANCE])
    looser = copy.deepcopy(DISTANCE)
    looser["scoring"]["steps"][0]["limit"] = 20
    looser["scoring"]["steps"][1]["limit"] = 25

    change = _diff(old, _spec(criteria=[looser]))

    assert change.rescore == {"ride"}
    assert change.requeue == frozenset()


def test_changing_what_a_judged_criterion_claims_requeues_it() -> None:
    judged = {"id": "beach", "kind": "judged", "rule": {"claim": "On the sand"}}
    changed = {"id": "beach", "kind": "judged", "rule": {"claim": "Within 50 m of the sand"}}

    change = _diff(_spec(criteria=[judged]), _spec(criteria=[changed]))

    assert change.requeue == {"beach"}


def test_adding_a_criterion_requeues_it_and_removing_rescores() -> None:
    added = _diff(spec_dict(), _spec(criteria=[GRADED]))
    removed = _diff(_spec(criteria=[GRADED]), spec_dict())

    assert added.requeue == {"pool"}
    assert removed.rescore == {"pool"}
    assert removed.requeue == frozenset()


def test_moving_a_feature_requeues_criteria_that_cite_it() -> None:
    features = [{"id": "park", "osm": ["leisure=park"]}]
    crit = {**DISTANCE, "id": "park_walk", "rule": {"feature": "park", "mode": "car"}}
    moved = [{"id": "park", "osm": ["leisure=garden"]}]

    change = _diff(
        _spec(features=features, criteria=[crit]), _spec(features=moved, criteria=[crit])
    )

    assert change.requeue == {"park_walk"}


def test_switching_a_factor_on_requeues_and_off_rescores() -> None:
    off = _spec(factors={"weather": "off"})

    on_change = _diff(off, spec_dict())
    off_change = _diff(spec_dict(), off)

    assert on_change.requeue == {"weather"}
    assert off_change.rescore == {"weather"}


def test_affected_listings_are_the_screened_ones_plus_kept_when_evidence_is_needed() -> None:
    screened = [
        records.Screened("A", "u", "r", "pool", "e", NOW, slug="rejected-pool"),
        records.Screened("B", "u", "r", "view", "e", NOW, slug="rejected-view"),
    ]
    rescore_only = screen.SpecChange(frozenset(), frozenset({"pool"}), ())
    requeue = screen.SpecChange(frozenset({"pool"}), frozenset(), ())

    assert screen.affected_listings(rescore_only, ["kept-1"], screened) == ["rejected-pool"]
    assert screen.affected_listings(requeue, ["kept-1"], screened) == ["kept-1", "rejected-pool"]


def test_searches_are_flagged_by_the_criteria_their_filters_stand_for() -> None:
    searches = [
        records.parse_search(
            {
                "site": "airbnb",
                "url": "u",
                "filters": {"pool": True},
                "criteria": ["pool"],
                "run_at": "2027-01-12T10:00:00+01:00",
                "results": 10,
            }
        ),
        records.parse_search(
            {
                "site": "vrbo",
                "url": "u",
                "filters": {},
                "criteria": ["view"],
                "run_at": "2027-01-12T10:00:00+01:00",
                "results": 10,
            }
        ),
    ]
    change = screen.SpecChange(frozenset({"pool"}), frozenset(), ())

    assert [search.site for search in screen.affected_searches(change, searches)] == ["airbnb"]


# Gaps


def _gaps(raw: dict[str, Any], listing: dict[str, Any], **kwargs: Any) -> list[validate.Gap]:
    spec, facts = build(raw, [listing], **kwargs)
    return validate.gaps_for(spec, score.score_property(spec, facts), facts)


def _fields(gaps: list[validate.Gap]) -> dict[str, str]:
    return {gap.field: gap.closer for gap in gaps}


def test_a_complete_listing_has_no_bed_price_or_date_gaps() -> None:
    gaps = _gaps(spec_dict(), listing_dict(**GOOD))

    assert {gap.field for gap in gaps} <= {"measurement"}


def test_missing_price_goes_to_an_agent_or_the_manager_when_inquiry_only() -> None:
    listing = listing_dict(**{**GOOD, "quotes": []})
    inquiry = listing_dict(
        **{**GOOD, "quotes": []},
        availability={
            "status": "available",
            "method": "inquiry_only",
            "evidence": "Contact form only",
            "checked_at": "2027-01-10T10:05:00+01:00",
        },
    )

    assert _fields(_gaps(spec_dict(), listing))["price"] == "agent"
    assert _fields(_gaps(spec_dict(), inquiry))["price"] == "manager"


def test_browser_only_platforms_send_gaps_to_the_browser() -> None:
    listing = listing_dict(
        **{**GOOD, "quotes": []}, url="https://www.vrbo.com/12345", source="vrbo"
    )

    assert _fields(_gaps(spec_dict(), listing))["price"] == "browser"


def test_estimated_taxes_on_airbnb_close_at_checkout() -> None:
    raw = spec_dict()
    raw["budget"]["taxes"] = [{"id": "t", "kind": "per_stay", "amount": 10, "source": "n"}]
    quote = quote_dict(total=500, taxes_in_total=False)
    listing = listing_dict(
        **{**GOOD, "quotes": [quote]}, url="https://www.airbnb.com/rooms/1", source="airbnb"
    )

    assert _fields(_gaps(raw, listing))["taxes"] == "checkout"


def test_cot_on_request_becomes_a_manager_question() -> None:
    raw = spec_dict()
    raw["party"]["groups"][0]["sleeping"]["cot"] = True
    listing = listing_dict(**GOOD, cot={"status": "on_request", "quote": "Cot on request"})

    gaps = _gaps(raw, listing)

    assert _fields(gaps)["cot"] == "manager"
    assert (
        "Is a cot or crib available for the stay, and is there a fee?"
        in validate.before_booking(gaps)
    )


def test_missing_registration_number_is_a_manager_question_when_shown() -> None:
    raw = spec_dict()
    raw["display"] = {"show": ["registration_number"]}

    gaps = _gaps(raw, listing_dict(**GOOD))

    assert _fields(gaps)["registration_number"] == "manager"
    assert "What is the registration number for this rental?" in validate.before_booking(gaps)


def test_unknown_judged_result_is_a_criterion_gap() -> None:
    judged = {
        "id": "beach",
        "kind": "judged",
        "label": "Beach",
        "rule": {"claim": "On the sand"},
        "levels": [{"label": "direct", "class": "good"}],
    }

    gaps = _gaps(_spec(criteria=[judged]), listing_dict(**GOOD))

    criterion_gaps = [gap for gap in gaps if gap.field == "criterion"]
    assert [gap.criterion for gap in criterion_gaps] == ["beach"]
    assert criterion_gaps[0].brief.startswith("Verify the criterion")


def test_unmeasured_distance_is_a_measurement_gap() -> None:
    gaps = _gaps(
        _spec(criteria=[DISTANCE]),
        listing_dict(**GOOD),
        measurements=[measurement_dict("alpha-house", "ride", None, precision="area")],
    )

    assert any(gap.field == "measurement" and gap.criterion == "ride" for gap in gaps)


def test_work_queue_groups_by_closer_in_a_fixed_order() -> None:
    gaps = [
        validate.Gap("b", "price", "d", "manager"),
        validate.Gap("a", "beds", "d", "agent"),
        validate.Gap("a", "cot", "d", "manager"),
    ]

    queue = validate.work_queue(gaps)

    assert list(queue) == ["agent", "browser", "manager", "checkout"]
    assert [(gap.slug, gap.field) for gap in queue["manager"]] == [("a", "cot"), ("b", "price")]
    assert queue["browser"] == []
