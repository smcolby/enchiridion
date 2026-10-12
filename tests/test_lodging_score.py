"""Tests for scoring, tags, picks, notes, and pick-note generation."""

import copy
from typing import Any

import pytest
from lodging_finder import notes, picknotes, picks, score, tags
from lodging_support import (
    build,
    listing_dict,
    measurement_dict,
    quote_dict,
    spec_dict,
    verdict_dict,
)

BEDROOMS = [
    {"room": "Bedroom 1", "beds": ["king bed"], "quote": "Bedroom 1: 1 king bed"},
]
GOOD = {
    "bedrooms": BEDROOMS,
    "max_occupancy": 4,
    "min_stay_nights": 7,
    "quotes": [quote_dict(total=500)],
}
BEACH = {
    "id": "beach",
    "kind": "judged",
    "label": "Beach access",
    "rule": {"claim": "Door opens onto sand"},
    "weight": 5,
    "levels": [
        {"label": "direct", "class": "good", "points": 10},
        {"label": "near", "class": "bad", "points": 0, "reject": True},
    ],
}


def _card(raw: dict[str, Any], listing: dict[str, Any] | None = None, **kwargs: Any) -> Any:
    spec, facts = build(raw, [listing or listing_dict(**GOOD)], **kwargs)
    return spec, facts, score.score_property(spec, facts)


def _cls(card: score.Scorecard, factor_id: str) -> str:
    result = card.result(factor_id)
    assert result is not None
    return result.cls


# Built-in factors


def test_price_band_becomes_the_price_class() -> None:
    _, _, card = _card(spec_dict())

    result = card.result("price")

    assert result is not None
    assert (result.cls, result.level) == ("good", "green")


def test_price_above_the_limit_rejects_with_the_criterion_id() -> None:
    listing = listing_dict(**{**GOOD, "quotes": [quote_dict(total=700)]})

    _, _, card = _card(spec_dict(), listing)

    assert card.rejected
    assert [item.id for item in card.rejections] == ["price"]
    assert "above the 630 limit" in card.rejections[0].reject_reason


def test_unpriced_listing_scores_unknown_price_without_rejection() -> None:
    listing = listing_dict(**{**GOOD, "quotes": []})

    _, _, card = _card(spec_dict(), listing)

    assert _cls(card, "price") == "unknown"
    assert not card.rejected


def test_closed_dates_reject_on_availability() -> None:
    listing = listing_dict(**{**GOOD, "min_stay_nights": 14})

    _, _, card = _card(spec_dict(), listing)

    assert [item.id for item in card.rejections] == ["availability"]


def test_a_party_that_does_not_fit_the_beds_rejects_on_beds() -> None:
    listing = listing_dict(
        **{**GOOD, "bedrooms": [{"room": "Studio", "beds": ["sofa bed"], "quote": "Sofa bed"}]}
    )
    raw = spec_dict()
    raw["party"]["groups"].append({"id": "b", "adults": 2, "sleeping": {"beds": [2]}})

    _, _, card = _card(raw, listing)

    assert "beds" in [item.id for item in card.rejections]


def test_switched_off_factors_are_absent_from_the_card() -> None:
    raw = spec_dict()
    raw["factors"] = {"weather": "off", "restaurants": "off"}

    _, _, card = _card(raw)

    assert card.result("weather") is None
    assert card.result("restaurants") is None
    assert card.result("groceries") is not None


def test_food_is_good_when_reachable_by_the_preferred_mode() -> None:
    raw = spec_dict()
    raw["travel"] = {"modes": ["foot", "car"]}
    measurements = [
        measurement_dict("alpha-house", "restaurants", 6, detail={"minutes": {"foot": 6, "car": 2}})
    ]

    _, _, card = _card(raw, measurements=measurements)

    result = card.result("restaurants")
    assert result is not None
    assert result.cls == "good"
    assert result.detail == "6 min on foot"


def test_food_reachable_only_by_car_is_okay_when_the_party_also_walks() -> None:
    raw = spec_dict()
    raw["travel"] = {"modes": ["foot", "car"]}
    measurements = [
        measurement_dict(
            "alpha-house", "restaurants", 3, detail={"minutes": {"foot": 25, "car": 3}}
        )
    ]

    _, _, card = _card(raw, measurements=measurements)

    assert _cls(card, "restaurants") == "okay"


def test_food_by_car_is_good_for_a_car_only_party() -> None:
    measurements = [
        measurement_dict("alpha-house", "restaurants", 3, detail={"minutes": {"car": 3}})
    ]

    _, _, card = _card(spec_dict(), measurements=measurements)

    assert _cls(card, "restaurants") == "good"


def test_food_beyond_every_limit_is_poor_and_unmeasured_is_unknown() -> None:
    far = [
        measurement_dict(
            "alpha-house",
            "groceries",
            None,
            detail={"minutes": {"car": None}, "searched": {"car": True}},
        )
    ]
    none = [
        measurement_dict(
            "alpha-house",
            "groceries",
            None,
            detail={"minutes": {"car": None}, "searched": {"car": False}},
        )
    ]

    _, _, far_card = _card(spec_dict(), measurements=far)
    _, _, none_card = _card(spec_dict(), measurements=none)

    assert _cls(far_card, "groceries") == "poor"
    assert _cls(none_card, "groceries") == "unknown"


def test_transit_reads_the_class_from_its_measurement() -> None:
    raw = spec_dict()
    raw["travel"] = {"modes": ["foot", "transit"], "transit_use": "main"}
    measurements = [
        measurement_dict(
            "alpha-house", "transit", 4, detail={"class": "good", "summary": "Tram 5 min"}
        )
    ]

    _, _, card = _card(raw, measurements=measurements)

    result = card.result("transit")
    assert result is not None
    assert (result.cls, result.detail) == ("good", "Tram 5 min")


# Criteria


def _with_criteria(*criteria: dict[str, Any]) -> dict[str, Any]:
    raw = spec_dict()
    raw["criteria"] = [copy.deepcopy(item) for item in criteria]
    return raw


def test_judged_criterion_without_a_verdict_is_unknown() -> None:
    _, _, card = _card(_with_criteria(BEACH))

    assert _cls(card, "beach") == "unknown"
    assert not card.rejected


def test_the_listing_s_own_claim_does_not_settle_a_judged_criterion() -> None:
    listing = listing_dict(**GOOD, graded={"beach": {"level": "direct", "quote": "Beachfront!"}})

    _, _, card = _card(_with_criteria(BEACH), listing)

    assert _cls(card, "beach") == "unknown"


def test_verdict_sets_the_level_and_a_reject_level_rules_out() -> None:
    near = [verdict_dict("beach", "near")]

    _, _, card = _card(_with_criteria(BEACH), verdicts=near)

    assert [item.id for item in card.rejections] == ["beach"]
    assert card.rejections[0].reject_reason == "Beach access is near"


def test_graded_field_falls_back_to_the_listing_page() -> None:
    pool = {
        "id": "pool",
        "kind": "graded",
        "label": "Pool",
        "weight": 4,
        "levels": [
            {"label": "private", "class": "good", "points": 10},
            {"label": "none", "class": "bad", "points": 0},
        ],
    }
    listing = listing_dict(**GOOD, graded={"pool": {"level": "private", "quote": "Private pool"}})

    _, _, card = _card(_with_criteria(pool), listing)

    result = card.result("pool")
    assert result is not None
    assert (result.cls, result.fraction) == ("good", 1.0)


def test_unless_condition_waives_a_rejection() -> None:
    pool = {
        "id": "pool",
        "kind": "graded",
        "label": "Pool",
        "weight": 4,
        "unless": {"criterion": "beach", "levels": ["direct"]},
        "levels": [
            {"label": "private", "class": "good", "points": 10},
            {"label": "none", "class": "bad", "points": 0, "reject": True},
        ],
    }
    listing = listing_dict(**GOOD, graded={"pool": {"level": "none", "quote": "No pool"}})
    raw = _with_criteria(BEACH, pool)

    _, _, on_sand = _card(raw, listing, verdicts=[verdict_dict("beach", "direct")])
    _, _, off_sand = _card(raw, listing, verdicts=[verdict_dict("beach", "near")])

    assert "pool" not in [item.id for item in on_sand.rejections]
    assert "pool" in [item.id for item in off_sand.rejections]


def test_unless_condition_does_not_waive_when_the_other_level_is_unknown() -> None:
    pool = {
        "id": "pool",
        "kind": "graded",
        "unless": {"criterion": "beach", "levels": ["direct"]},
        "levels": [
            {"label": "private", "class": "good"},
            {"label": "none", "class": "bad", "reject": True},
        ],
    }
    listing = listing_dict(**GOOD, graded={"pool": {"level": "none", "quote": "No pool"}})

    _, _, card = _card(_with_criteria(BEACH, pool), listing)

    assert "pool" in [item.id for item in card.rejections]


def _distance(**fields: Any) -> dict[str, Any]:
    return {
        "id": "ride",
        "kind": "distance_to",
        "label": "Ride to centre",
        "rule": {"feature": "restaurants", "mode": "car"},
        "weight": 4,
        **fields,
    }


@pytest.mark.parametrize(
    ("minutes", "cls", "fraction"),
    [(10, "good", 1.0), (15, "good", 1.0), (18, "okay", 0.6), (21, "bad", 0.0)],
)
def test_stepped_distance_scoring(minutes: float, cls: str, fraction: float) -> None:
    crit = _distance(
        scoring={
            "steps": [
                {"limit": 15, "class": "good", "points": 10},
                {"limit": 20, "class": "okay", "points": 6},
            ]
        }
    )
    measurements = [measurement_dict("alpha-house", "ride", minutes)]

    _, _, card = _card(_with_criteria(crit), measurements=measurements)

    result = card.result("ride")
    assert result is not None
    assert (result.cls, result.fraction) == (cls, pytest.approx(fraction))


def test_linear_distance_scoring_runs_between_best_and_worst() -> None:
    crit = _distance(scoring={"linear": {"best": 1, "worst": 11}})
    measurements = [measurement_dict("alpha-house", "ride", 6)]

    _, _, card = _card(_with_criteria(crit), measurements=measurements)

    result = card.result("ride")
    assert result is not None
    assert result.fraction == pytest.approx(0.5)
    assert result.cls == "okay"


def test_count_measure_scores_upward() -> None:
    crit = _distance(
        rule={"feature": "restaurants", "mode": "car", "measure": "count", "within_minutes": 30},
        scoring={
            "steps": [
                {"limit": 5, "class": "good", "points": 10},
                {"limit": 2, "class": "okay", "points": 6},
            ]
        },
    )

    results = []
    for count in (7, 3, 1):
        measurements = [measurement_dict("alpha-house", "ride", count, unit="count")]
        _, _, card = _card(_with_criteria(crit), measurements=measurements)
        results.append(_cls(card, "ride"))

    assert results == ["good", "okay", "bad"]


def test_required_distance_beyond_the_limit_rejects() -> None:
    crit = _distance(
        rule={"feature": "restaurants", "mode": "car", "max_minutes": 20}, required=True
    )
    measurements = [measurement_dict("alpha-house", "ride", 25)]

    _, _, card = _card(_with_criteria(crit), measurements=measurements)

    assert [item.id for item in card.rejections] == ["ride"]


def test_unmeasured_distance_is_unknown_and_never_rejects() -> None:
    crit = _distance(
        rule={"feature": "restaurants", "mode": "car", "max_minutes": 20}, required=True
    )
    measurements = [measurement_dict("alpha-house", "ride", None, precision="area")]

    _, _, card = _card(_with_criteria(crit), measurements=measurements)

    assert _cls(card, "ride") == "unknown"
    assert not card.rejected


def test_distance_away_counts_failed_checks() -> None:
    crit = {
        "id": "quiet",
        "kind": "distance_away",
        "label": "Quiet nights",
        "rule": {"checks": [{"feature": "restaurants", "radius_m": 300, "max_count": 0}]},
        "weight": 4,
    }
    classes = []
    for failed in (0, 1, 3):
        measurements = [measurement_dict("alpha-house", "quiet", failed, unit="count")]
        _, _, card = _card(_with_criteria(crit), measurements=measurements)
        classes.append(_cls(card, "quiet"))

    assert classes == ["good", "poor", "bad"]


def test_area_rule_inside_or_outside() -> None:
    spec_area = {"id": "centre", "polygon": [[1, 1], [1, 2], [2, 2]], "source": "n"}
    crit = {
        "id": "outside",
        "kind": "area",
        "label": "Outside the centre",
        "rule": {"area": "centre", "inside": False},
        "required": True,
    }
    raw = _with_criteria(crit)
    raw["areas"] = [spec_area]

    _, _, outside = _card(
        raw, measurements=[measurement_dict("alpha-house", "outside", 0, unit="level")]
    )
    _, _, inside = _card(
        raw, measurements=[measurement_dict("alpha-house", "outside", 1, unit="level")]
    )

    assert not outside.rejected
    assert [item.id for item in inside.rejections] == ["outside"]


def test_match_score_is_a_weighted_average_with_unknown_at_half() -> None:
    crit = _distance(weight=5, scoring={"linear": {"best": 0, "worst": 10}})
    raw = _with_criteria(crit)
    raw["factors"] = {
        name: "off"
        for name in ("availability", "beds", "type", "restaurants", "groceries", "weather")
    }
    measurements = [measurement_dict("alpha-house", "ride", 0)]

    _, _, known = _card(raw, measurements=measurements)
    _, _, unknown = _card(raw)

    # Price is green (weight 5, fraction 1) and the ride either full (1) or unknown (0.5)
    assert known.match_score == 100.0
    assert unknown.match_score == 75.0


def test_rank_puts_rejected_cards_last() -> None:
    cheap = score.Scorecard("a", (), 40.0)
    best = score.Scorecard("b", (), 90.0)
    bad = score.Scorecard(
        "c",
        (score.FactorResult("x", "X", "check", "bad", "no", "", 0.0, 1, True, "r"),),
        99.0,
    )

    assert [card.slug for card in score.rank([cheap, bad, best])] == ["b", "a", "c"]


# Tags


def test_tags_follow_the_spec_order_on_every_card() -> None:
    raw = spec_dict()
    raw["display"] = {"tags": ["restaurants", "type", "beds"]}

    spec, _, card = _card(raw)

    assert [tag.id for tag in tags.card_tags(spec, card)] == ["restaurants", "type", "beds"]


def test_missing_tag_result_reads_unknown() -> None:
    raw = _with_criteria(BEACH)
    raw["display"] = {"tags": ["beach"]}

    spec, _, card = _card(raw)
    spec_tags = tags.card_tags(spec, card)

    assert spec_tags[0].cls == "unknown"


def test_swap_must_name_a_current_tag_and_a_qualifying_replacement() -> None:
    raw = spec_dict()
    raw["display"] = {"tags": ["type", "beds"]}
    spec, _, _ = _card(raw)

    assert tags.choose_tags(spec, swaps={"beds": "weather"}) == ("type", "weather")
    with pytest.raises(ValueError, match="not one of the current tags"):
        tags.choose_tags(spec, swaps={"restaurants": "weather"})
    with pytest.raises(ValueError, match="does not qualify"):
        tags.choose_tags(spec, swaps={"beds": "price"})


def test_order_must_name_exactly_the_chosen_tags() -> None:
    raw = spec_dict()
    raw["display"] = {"tags": ["type", "beds"]}
    spec, _, _ = _card(raw)

    assert tags.choose_tags(spec, order=["beds", "type"]) == ("beds", "type")
    with pytest.raises(ValueError, match="exactly the chosen tags"):
        tags.choose_tags(spec, order=["beds"])


# Picks


def test_a_confirmed_priced_place_is_eligible() -> None:
    spec, facts, card = _card(spec_dict())

    assert picks.ineligible_reasons(spec, card, facts) == []


def test_place_with_unverified_dates_is_not_a_pick() -> None:
    listing = listing_dict(
        **GOOD,
        availability={
            "status": "available",
            "method": "rate_table_only",
            "evidence": "Rate table",
            "checked_at": "2027-01-10T10:05:00+01:00",
        },
    )

    spec, facts, card = _card(spec_dict(), listing)

    assert "dates are not confirmed open" in picks.ineligible_reasons(spec, card, facts)


def test_unconfirmed_gate_criterion_blocks_a_pick() -> None:
    spec, facts, card = _card(_with_criteria(BEACH))

    assert "beach is not confirmed" in picks.ineligible_reasons(spec, card, facts)


def test_flagged_range_within_the_limit_can_be_picked() -> None:
    quote = quote_dict(kind="price_range", total=None, rent=400, rent_high=600, taxes_in_total=True)
    listing = listing_dict(**{**GOOD, "quotes": [quote]})

    spec, facts, card = _card(spec_dict(), listing)

    assert picks.ineligible_reasons(spec, card, facts) == []


def test_one_pick_per_complex_and_best_score_first() -> None:
    from lodging_finder import facts as facts_mod
    from lodging_finder import merge, records
    from lodging_finder.spec import parse_spec

    spec = parse_spec(spec_dict())
    entries = []
    for slug, complex_name, total in (
        ("a-one", "Sunset Towers", 600),
        ("a-two", "Sunset Towers", 300),
        ("b-one", "Palm Court", 500),
        ("c-one", "", 450),
    ):
        raw = listing_dict(
            **{
                **GOOD,
                "slug": slug,
                "name": slug,
                "url": f"https://example.com/{slug}",
                "complex": complex_name,
                "quotes": [quote_dict(total=total)],
            }
        )
        prop = merge.merge_group([records.parse_listing(raw)])
        facts = facts_mod.build_facts(prop, spec)
        entries.append((score.score_property(spec, facts), facts))

    chosen = picks.top_picks(spec, entries, limit=5)

    # Same match inside a complex, so the cheaper one wins; ties break on price
    assert [pick.slug for pick in chosen][0] in ("a-two", "b-one", "c-one")
    assert sum(1 for pick in chosen if pick.complex == "Sunset Towers") == 1
    assert len(chosen) == 3


def test_cap_per_complex_lists_the_rest_as_more_at_this_complex() -> None:
    from lodging_finder import facts as facts_mod
    from lodging_finder import merge, records
    from lodging_finder.spec import parse_spec

    spec = parse_spec(spec_dict())
    entries = []
    for number in range(5):
        raw = listing_dict(
            **{
                **GOOD,
                "slug": f"hotel-room-{number}",
                "name": f"Room {number}",
                "url": f"https://example.com/{number}",
                "complex": "Grand Hotel",
            }
        )
        prop = merge.merge_group([records.parse_listing(raw)])
        facts = facts_mod.build_facts(prop, spec)
        entries.append((score.score_property(spec, facts), facts))

    result = picks.cap_per_complex(entries, cap=3)

    assert result.kept == ("hotel-room-0", "hotel-room-1", "hotel-room-2")
    assert result.overflow == {"Grand Hotel": ("hotel-room-3", "hotel-room-4")}


# Notes


def test_note_items_split_at_sentence_breaks() -> None:
    assert notes.note_items("First one. Second one! Third?") == [
        "First one.",
        "Second one!",
        "Third?",
    ]


def test_note_items_keep_quoted_and_parenthetical_text_whole() -> None:
    text = (
        'Page says "Steps to the sand. Quiet street." '
        "Crib on request (ask first. Fee applies). Done."
    )

    assert notes.note_items(text) == [
        'Page says "Steps to the sand. Quiet street."',
        "Crib on request (ask first. Fee applies).",
        "Done.",
    ]


def test_note_items_of_nothing_is_empty() -> None:
    assert notes.note_items(None) == []
    assert notes.note_items("   ") == []


def test_pick_note_follows_the_fixed_template() -> None:
    raw = _with_criteria(BEACH)
    raw["budget"]["deductions"] = {"breakfast": 15}
    listing = listing_dict(**GOOD, breakfast_included=True)
    verdicts = [verdict_dict("beach", "direct")]

    spec, facts, card = _card(raw, listing, verdicts=verdicts)
    items = picknotes.pick_note(spec, card, facts, [])
    from lodging_finder import records

    items_with_quotes = picknotes.pick_note(
        spec, card, facts, [records.parse_verdict(v) for v in verdicts]
    )

    kinds = [item.kind for item in items]
    assert kinds[0] == "layout"
    assert kinds.index("evidence") < kinds.index("price")
    price_line = next(item.text for item in items if item.kind == "price")
    assert price_line == (
        "Price: 500 EUR all in; 290 EUR after deducting 210 for included meals and passes"
    )
    evidence_line = next(item.text for item in items_with_quotes if item.kind == "evidence")
    assert 'Review: we stepped onto the sand" (https://reviews.example/1)' in evidence_line


def test_pick_note_lists_unknowns_and_estimates_as_caveats() -> None:
    raw = _with_criteria(BEACH)
    raw["budget"]["taxes"] = [
        {"id": "t", "kind": "per_stay", "amount": 10, "placeholder": True, "source": "n"}
    ]
    quote = quote_dict(total=500, taxes_in_total=False)
    listing = listing_dict(**{**GOOD, "quotes": [quote]})

    spec, facts, card = _card(raw, listing)
    texts = [item.text for item in picknotes.pick_note(spec, card, facts) if item.kind == "caveat"]

    assert "Taxes are estimated from the spec's rules, not itemized." in texts
    assert "A tax rate in the spec is a placeholder." in texts
    assert "Beach access is not confirmed." in texts
