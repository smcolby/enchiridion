"""Tests for the lodging-finder trip spec: validation, budget, taxes, factors, tags."""

import copy
import datetime as dt
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from lodging_finder import cli, project, spec

REPO = Path(__file__).parents[1]
TRIP_SPEC_DOC = REPO / "shared/skills/lodging-finder/references/trip-spec.md"
EXAMPLES = dict(
    re.findall(r"<!-- example: (\w+) -->\n```yaml\n(.*?)```", TRIP_SPEC_DOC.read_text(), re.DOTALL)
)


def _base() -> dict[str, Any]:
    """Return a minimal valid spec: seven nights from a Saturday, EUR 630 in total."""
    return {
        "trip": {"name": "Test trip", "arrival": "2027-06-05", "departure": "2027-06-12"},
        "party": {"groups": [{"id": "a", "adults": 2, "sleeping": {"beds": [2]}}]},
        "travel": {"modes": ["car"]},
        "budget": {"currency": "EUR", "limit": {"amount": 90, "unit": "per_night"}},
    }


def _spec(**sections: Any) -> spec.Spec:
    raw = _base()
    for key, value in sections.items():
        raw[key] = value
    return spec.parse_spec(raw)


def _problems(raw: dict[str, Any]) -> list[str]:
    with pytest.raises(spec.SpecError) as caught:
        spec.parse_spec(raw)
    return caught.value.problems


def _with(path: str, value: Any) -> dict[str, Any]:
    """Return the base spec with a nested key replaced, creating parents as needed."""
    raw = copy.deepcopy(_base())
    node = raw
    *parents, leaf = path.split(".")
    for key in parents:
        node = node.setdefault(key, {})
    node[leaf] = value
    return raw


def _criterion(**fields: Any) -> dict[str, Any]:
    return {
        "id": "c",
        "kind": "graded",
        "levels": [
            {"label": "yes", "class": "good"},
            {"label": "no", "class": "poor"},
        ],
        **fields,
    }


# Documented examples


@pytest.mark.parametrize("name", ["hawaii", "hohe_tauern", "amsterdam"])
def test_documented_examples_load(name: str) -> None:
    loaded = spec.parse_spec(yaml.safe_load(EXAMPLES[name]))

    assert loaded.trip.nights > 0


def test_hohe_tauern_example_matches_the_mock_interview() -> None:
    loaded = spec.parse_spec(yaml.safe_load(EXAMPLES["hohe_tauern"]))

    assert loaded.trip.nights == 6
    assert loaded.trip.arrival_weekday == "monday"
    assert loaded.budget.total_limit == 5400
    assert loaded.budget.green_cutoff == 4500
    assert loaded.party.adults == 4
    assert loaded.party.infants == 1
    assert loaded.meal_value("breakfast") == 15 * 4 * 6


def test_amsterdam_example_matches_the_mock_interview() -> None:
    loaded = spec.parse_spec(yaml.safe_load(EXAMPLES["amsterdam"]))

    assert loaded.trip.nights == 7
    assert loaded.budget.total_limit == 2100
    assert loaded.budget.green_cutoff == 1750
    assert loaded.travel.transit_use == "occasional"
    assert loaded.factors["transit"].weight == 1
    assert not loaded.factors["weather"].enabled
    assert loaded.shows_floor_and_lift


# Trip dates


def test_nights_count_departure_as_last_day() -> None:
    loaded = _spec()

    assert loaded.trip.nights == 7
    assert loaded.trip.arrival == dt.date(2027, 6, 5)
    assert loaded.trip.arrival_weekday == "saturday"


def test_rejects_departure_before_arrival() -> None:
    raw = _with("trip.departure", "2027-06-01")

    assert "trip.departure: must be after trip.arrival" in _problems(raw)


def test_reports_every_problem_in_one_pass() -> None:
    raw = _base()
    raw["trip"]["colour"] = "red"
    raw["party"]["groups"][0]["adults"] = "two"
    raw["budget"]["limit"]["unit"] = "per_fortnight"

    problems = _problems(raw)

    assert any(p.startswith("trip.colour: unknown key") for p in problems)
    assert any(p.startswith("party.groups[0].adults: expected a whole number") for p in problems)
    assert any(p.startswith("budget.limit.unit: expected one of") for p in problems)


def test_requires_core_sections() -> None:
    problems = _problems({})

    assert {
        "spec.trip: required",
        "spec.party: required",
        "spec.travel: required",
        "spec.budget: required",
    } <= set(problems)


# Budget


def test_limit_per_stay() -> None:
    raw = _with("budget.limit", {"amount": 500, "unit": "per_stay"})

    assert spec.parse_spec(raw).budget.total_limit == 500


def test_limit_per_night_multiplies_by_nights() -> None:
    assert _spec().budget.total_limit == 630


def test_limit_per_person_night_counts_adults_and_children_not_infants() -> None:
    raw = _base()
    raw["party"]["groups"][0].update(children=[5], infants=1)
    raw["party"]["groups"][0]["sleeping"]["beds"] = [2, 1]
    raw["budget"]["limit"] = {"amount": 20, "unit": "per_person_night"}

    assert spec.parse_spec(raw).budget.total_limit == 20 * 3 * 7


def test_limit_per_person_night_counts_infants_when_asked() -> None:
    raw = _base()
    raw["party"]["groups"][0].update(infants=1)
    raw["party"]["count_infants"] = True
    raw["budget"]["limit"] = {"amount": 20, "unit": "per_person_night"}

    assert spec.parse_spec(raw).budget.total_limit == 20 * 3 * 7


def test_limit_per_couple_night_counts_pairs_of_adults() -> None:
    raw = _base()
    raw["party"]["groups"].append({"id": "b", "adults": 2, "sleeping": {"beds": [2]}})
    raw["budget"]["limit"] = {"amount": 100, "unit": "per_couple_night"}

    assert spec.parse_spec(raw).budget.total_limit == 100 * 2 * 7


def test_limit_per_couple_night_rejects_an_odd_adult_count() -> None:
    raw = _base()
    raw["party"]["groups"][0]["adults"] = 3
    raw["party"]["groups"][0]["sleeping"]["beds"] = [3]
    raw["budget"]["limit"] = {"amount": 100, "unit": "per_couple_night"}

    assert any("per_couple_night needs an even number of adults" in p for p in _problems(raw))


def test_green_cutoff_defaults_to_five_sixths_of_the_limit() -> None:
    assert _spec().budget.green_cutoff == 525


def test_bands_split_the_span_above_green_into_thirds() -> None:
    bands = _spec().budget.bands()

    assert (bands.green, bands.yellow, bands.orange, bands.red) == (525, 560, 595, 630)


def test_green_cutoff_must_sit_below_the_limit() -> None:
    raw = _with("budget.green_cutoff", 700)

    assert any(p.startswith("budget.green_cutoff:") for p in _problems(raw))


def test_converts_quotes_at_the_recorded_rate() -> None:
    raw = _with(
        "budget.exchange_rates",
        [{"currency": "USD", "rate": 0.9, "date": "2027-05-01"}],
    )
    budget = spec.parse_spec(raw).budget

    assert budget.convert(100, "USD") == pytest.approx(90)
    assert budget.convert(100, "EUR") == 100
    assert budget.exchange_rates[0].date == dt.date(2027, 5, 1)


def test_conversion_without_a_rate_raises() -> None:
    with pytest.raises(spec.UnknownCurrencyError):
        _spec().budget.convert(100, "GBP")


def test_exchange_rate_needs_a_date() -> None:
    raw = _with("budget.exchange_rates", [{"currency": "USD", "rate": 0.9}])

    assert "budget.exchange_rates[0].date: required" in _problems(raw)


# Taxes


def _tax(**fields: Any) -> spec.TaxRule:
    entry = {"id": "t", "source": "regional-notes.md#tax", **fields}
    return spec.parse_spec(_with("budget.taxes", [entry])).budget.taxes[0]


def test_percent_tax_on_rent_only() -> None:
    rule = _tax(kind="percent", base="rent", amount=10)

    assert rule.charge(rent=1000, cleaning=100, ages=[18], nights=7) == pytest.approx(100)


def test_percent_tax_on_rent_plus_cleaning() -> None:
    rule = _tax(kind="percent", base="rent_cleaning", amount=10)

    assert rule.charge(rent=1000, cleaning=100, ages=[18], nights=7) == pytest.approx(110)


def test_per_person_night_tax_skips_exempt_ages() -> None:
    rule = _tax(kind="per_person_night", amount=2.5, exempt_under_age=15)

    charge = rule.charge(rent=0, cleaning=0, ages=[18, 18, 10, 1], nights=7)

    assert charge == pytest.approx(2.5 * 2 * 7)


def test_per_person_night_tax_without_exemption_charges_everyone() -> None:
    rule = _tax(kind="per_person_night", amount=2.5)

    assert rule.charge(rent=0, cleaning=0, ages=[18, 18, 10, 1], nights=7) == pytest.approx(70)


def test_per_stay_tax_is_flat() -> None:
    rule = _tax(kind="per_stay", amount=25)

    assert rule.charge(rent=900, cleaning=50, ages=[18, 18], nights=7) == 25


def test_percent_tax_requires_a_base() -> None:
    entry = {"id": "t", "kind": "percent", "amount": 10, "source": "n"}

    assert "budget.taxes[0].base: required" in _problems(_with("budget.taxes", [entry]))


def test_tax_exemption_only_applies_to_per_person_night() -> None:
    entry = {"id": "t", "kind": "per_stay", "amount": 10, "exempt_under_age": 12, "source": "n"}

    problems = _problems(_with("budget.taxes", [entry]))

    assert any("only per_person_night rules take an age exemption" in p for p in problems)


def test_tax_needs_a_source_note() -> None:
    entry = {"id": "t", "kind": "per_stay", "amount": 10}

    assert "budget.taxes[0].source: required" in _problems(_with("budget.taxes", [entry]))


# Deductions


def test_meal_value_counts_adults_for_each_night() -> None:
    raw = _with("budget.deductions", {"breakfast": 15})

    assert spec.parse_spec(raw).meal_value("breakfast") == 15 * 2 * 7


def test_meal_value_counts_everyone_when_asked() -> None:
    raw = _base()
    raw["party"]["groups"][0].update(children=[5])
    raw["party"]["groups"][0]["sleeping"]["beds"] = [2, 1]
    raw["party"]["deduction_people"] = "all"
    raw["budget"]["deductions"] = {"breakfast": 10}

    assert spec.parse_spec(raw).meal_value("breakfast") == 10 * 3 * 7


@pytest.mark.parametrize(
    ("per", "price", "expected"),
    [("person", 30, 60), ("person_day", 10, 140), ("stay", 50, 50)],
)
def test_pass_value_by_unit(per: str, price: float, expected: float) -> None:
    raw = _base()
    raw["budget"]["deductions"] = {"passes": "purchase_price"}
    raw["budget"]["passes"] = [{"id": "card", "price": price, "per": per, "source": "n"}]

    assert spec.parse_spec(raw).pass_value("card") == expected


def test_pass_value_is_zero_when_passes_are_not_deducted() -> None:
    raw = _base()
    raw["budget"]["passes"] = [{"id": "card", "price": 30, "per": "person", "source": "n"}]

    assert spec.parse_spec(raw).pass_value("card") == 0


# Party


def test_cot_adds_a_sleeping_place_for_a_child() -> None:
    raw = _base()
    raw["party"]["groups"][0].update(children=[2])
    raw["party"]["groups"][0]["sleeping"]["cot"] = True

    assert spec.parse_spec(raw).party.children == 1


def test_rejects_beds_that_cannot_hold_the_group() -> None:
    raw = _base()
    raw["party"]["groups"][0].update(children=[4])

    assert any("beds and cot take 2 but the group has 3 people" in p for p in _problems(raw))


def test_rejects_duplicate_group_ids() -> None:
    raw = _base()
    raw["party"]["groups"].append(copy.deepcopy(raw["party"]["groups"][0]))

    assert any("duplicate group id 'a'" in p for p in _problems(raw))


def test_mobility_needs_show_floor_and_lift() -> None:
    raw = _with("party.mobility", ["stairs"])

    assert spec.parse_spec(raw).shows_floor_and_lift
    assert not _spec().shows_floor_and_lift


def test_guest_ages_use_sentinels_for_adults_and_infants() -> None:
    raw = _base()
    raw["party"]["groups"][0].update(children=[7], infants=1)
    raw["party"]["groups"][0]["sleeping"]["beds"] = [2, 1]

    ages = spec.parse_spec(raw).party.guest_ages()

    assert sorted(ages) == [1, 7, 18, 18]


# Travel-mode defaults


def test_default_minutes_follow_the_modes_in_use() -> None:
    loaded = _spec(travel={"modes": ["foot", "car"]})

    assert dict(loaded.travel.minutes) == {"foot": 15, "car": 30}
    assert dict(loaded.features["restaurants"].minutes) == {"foot": 10, "car": 5}
    assert dict(loaded.features["groceries"].minutes) == {"foot": 10, "car": 15}


def test_no_car_drops_the_drive_limits() -> None:
    loaded = _spec(travel={"modes": ["foot", "bike"]})

    assert "car" not in loaded.travel.minutes
    assert "car" not in loaded.features["restaurants"].minutes
    assert dict(loaded.features["restaurants"].minutes) == {"foot": 10, "bike": 10}


def test_minutes_override_a_default() -> None:
    loaded = _spec(travel={"modes": ["foot"], "minutes": {"foot": 25}})

    assert loaded.travel.minutes["foot"] == 25


def test_minutes_for_an_unused_mode_are_rejected() -> None:
    raw = _with("travel", {"modes": ["foot"], "minutes": {"car": 30}})

    assert "travel.minutes.car: given but car is not in travel.modes" in _problems(raw)


def test_transit_mode_requires_a_use() -> None:
    raw = _with("travel", {"modes": ["foot", "transit"]})

    assert any(p.startswith("travel.transit_use: required") for p in _problems(raw))


def test_transit_use_without_the_mode_is_rejected() -> None:
    raw = _with("travel", {"modes": ["foot"], "transit_use": "main"})

    assert "travel.transit_use: given but transit is not in travel.modes" in _problems(raw)


@pytest.mark.parametrize(("use", "weight"), [("main", 3), ("occasional", 1)])
def test_transit_weight_follows_the_answer(use: str, weight: float) -> None:
    loaded = _spec(travel={"modes": ["foot", "transit"], "transit_use": use})

    assert loaded.factors["transit"].enabled
    assert loaded.factors["transit"].weight == weight
    assert loaded.factors["transit"].weight <= loaded.factors["restaurants"].weight


def test_no_transit_mode_switches_the_factor_off() -> None:
    assert not _spec().factors["transit"].enabled


def test_forcing_transit_on_without_the_mode_is_rejected() -> None:
    raw = _with("factors", {"transit": {"enabled": True}})

    assert "factors.transit: transit is not in travel.modes" in _problems(raw)


# Built-in factors


@pytest.mark.parametrize("setting", [False, "off", {"enabled": False}])
def test_factor_can_be_switched_off(setting: Any) -> None:
    loaded = _spec(factors={"weather": setting})

    assert not loaded.factors["weather"].enabled
    assert "weather" not in {name for name, _ in loaded.tag_candidates()}


def test_factor_weight_can_be_overridden() -> None:
    loaded = _spec(factors={"restaurants": {"weight": 6}})

    assert loaded.factors["restaurants"].weight == 6


def test_unknown_factor_is_rejected() -> None:
    problems = _problems(_with("factors", {"parking": "on"}))

    assert any(p.startswith("factors.parking: unknown key") for p in problems)


# Criteria


def test_graded_amenity_needs_two_levels() -> None:
    crit = _criterion(levels=[{"label": "yes", "class": "good"}])

    assert any("needs at least two levels" in p for p in _problems(_with("criteria", [crit])))


def test_unknown_is_never_a_level() -> None:
    crit = _criterion(
        levels=[{"label": "yes", "class": "good"}, {"label": "Unknown", "class": "poor"}]
    )

    assert any("unknown is always available" in p for p in _problems(_with("criteria", [crit])))


def test_level_class_must_be_one_of_four() -> None:
    crit = _criterion(levels=[{"label": "yes", "class": "great"}, {"label": "no", "class": "bad"}])

    assert any(
        "levels[0].class: expected one of good, okay, poor, bad" in p
        for p in _problems(_with("criteria", [crit]))
    )


def test_graded_levels_keep_order_and_reject_flags() -> None:
    crit = _criterion(
        levels=[
            {"label": "private", "class": "good", "points": 10},
            {"label": "none", "class": "bad", "reject": True},
        ]
    )

    levels = _spec(criteria=[crit]).criteria[0].levels

    assert [level.label for level in levels] == ["private", "none"]
    assert [level.reject for level in levels] == [False, True]


def test_criterion_id_cannot_shadow_a_built_in_factor() -> None:
    crit = _criterion(id="price")

    assert any("is a built-in factor" in p for p in _problems(_with("criteria", [crit])))


def test_duplicate_criterion_ids_are_rejected() -> None:
    problems = _problems(_with("criteria", [_criterion(), _criterion()]))

    assert any("duplicate criterion id 'c'" in p for p in problems)


def test_levels_are_rejected_on_a_distance_criterion() -> None:
    crit = {
        "id": "d",
        "kind": "distance_to",
        "rule": {"feature": "restaurants", "mode": "car", "max_minutes": 5},
        "levels": [{"label": "a", "class": "good"}],
    }

    assert any(
        "distance_to criteria take no levels" in p for p in _problems(_with("criteria", [crit]))
    )


def test_display_criteria_are_not_scored() -> None:
    crit = {"id": "d", "kind": "display", "weight": 2}

    assert any("display criteria are not scored" in p for p in _problems(_with("criteria", [crit])))


def test_off_criteria_are_kept_and_ignored() -> None:
    loaded = _spec(criteria=[{"id": "x", "kind": "off"}])

    assert not loaded.criteria[0].scored
    assert not loaded.criteria[0].tag_eligible


# Conditional rules


def _pool_with_condition(**condition: Any) -> list[dict[str, Any]]:
    beach = {
        "id": "beach",
        "kind": "judged",
        "rule": {"claim": "on the sand"},
        "levels": [{"label": "direct", "class": "good"}, {"label": "near", "class": "bad"}],
    }
    return [beach, _criterion(id="pool", **condition)]


def test_condition_links_to_another_criterion_level() -> None:
    criteria = _pool_with_condition(unless={"criterion": "beach", "levels": ["direct"]})

    pool = _spec(criteria=criteria).criteria[1]

    assert pool.condition is not None
    assert (pool.condition.mode, pool.condition.criterion) == ("unless", "beach")
    assert pool.condition.levels == ("direct",)


def test_condition_on_an_unknown_criterion_is_rejected() -> None:
    criteria = _pool_with_condition(when={"criterion": "ghost", "levels": ["x"]})

    assert any("unknown criterion 'ghost'" in p for p in _problems(_with("criteria", criteria)))


def test_condition_on_an_unknown_level_is_rejected() -> None:
    criteria = _pool_with_condition(unless={"criterion": "beach", "levels": ["sandy"]})

    assert any(
        "'sandy' is not a level of beach" in p for p in _problems(_with("criteria", criteria))
    )


def test_condition_cannot_use_both_when_and_unless() -> None:
    cond = {"criterion": "beach", "levels": ["direct"]}
    criteria = _pool_with_condition(when=cond, unless=cond)

    assert any("give when or unless, not both" in p for p in _problems(_with("criteria", criteria)))


# Scoring rules


def _distance(**fields: Any) -> dict[str, Any]:
    return {
        "id": "d",
        "kind": "distance_to",
        "rule": {"feature": "restaurants", "mode": "car"},
        **fields,
    }


def test_stepped_scoring_for_nearest_values_ascends() -> None:
    steps = [{"limit": 5, "class": "good"}, {"limit": 15, "class": "okay"}]

    scoring = _spec(criteria=[_distance(scoring={"steps": steps})]).criteria[0].scoring

    assert scoring is not None
    assert [step.limit for step in scoring.steps] == [5, 15]


def test_stepped_scoring_for_nearest_values_rejects_descending_limits() -> None:
    steps = [{"limit": 15, "class": "good"}, {"limit": 5, "class": "okay"}]

    problems = _problems(_with("criteria", [_distance(scoring={"steps": steps})]))

    assert any("limits must be unique and ascending" in p for p in problems)


def test_stepped_scoring_for_counts_descends() -> None:
    steps = [{"limit": 5, "class": "good"}, {"limit": 1, "class": "okay"}]
    crit = _distance(
        rule={"feature": "restaurants", "mode": "car", "measure": "count", "within_minutes": 10},
        scoring={"steps": steps},
    )

    assert _spec(criteria=[crit]).criteria[0].scoring is not None


def test_stepped_scoring_for_counts_rejects_ascending_limits() -> None:
    steps = [{"limit": 1, "class": "okay"}, {"limit": 5, "class": "good"}]
    crit = _distance(
        rule={"feature": "restaurants", "mode": "car", "measure": "count", "within_minutes": 10},
        scoring={"steps": steps},
    )

    assert any("unique and descending" in p for p in _problems(_with("criteria", [crit])))


def test_linear_scoring_keeps_best_and_worst() -> None:
    crit = _distance(scoring={"linear": {"best": 1, "worst": 10}})

    scoring = _spec(criteria=[crit]).criteria[0].scoring

    assert scoring is not None
    assert scoring.linear == (1.0, 10.0)


def test_linear_scoring_needs_distinct_ends() -> None:
    crit = _distance(scoring={"linear": {"best": 5, "worst": 5}})

    assert any("best and worst must differ" in p for p in _problems(_with("criteria", [crit])))


def test_scoring_takes_steps_or_linear_not_both() -> None:
    both = {
        "steps": [{"limit": 1, "class": "good"}, {"limit": 2, "class": "okay"}],
        "linear": {"best": 1, "worst": 2},
    }

    assert any(
        "exactly one of steps or linear" in p
        for p in _problems(_with("criteria", [_distance(scoring=both)]))
    )


def test_distance_needs_scoring_or_a_maximum() -> None:
    assert any(
        "needs a scoring rule or a max_minutes" in p
        for p in _problems(_with("criteria", [_distance()]))
    )


def test_count_measure_needs_a_window() -> None:
    crit = _distance(
        rule={"feature": "restaurants", "mode": "car", "measure": "count"},
        scoring={"linear": {"best": 5, "worst": 0}},
    )

    assert any(
        "within_minutes: required for a count measure" in p
        for p in _problems(_with("criteria", [crit]))
    )


def test_scoring_is_rejected_on_other_kinds() -> None:
    crit = _criterion(scoring={"linear": {"best": 1, "worst": 2}})

    assert any(
        "only distance_to criteria take a scoring rule" in p
        for p in _problems(_with("criteria", [crit]))
    )


def test_distance_mode_must_be_in_use() -> None:
    crit = _distance(rule={"feature": "restaurants", "mode": "bike"}, max_minutes=5)
    crit["rule"]["max_minutes"] = 5

    assert any("bike is not in travel.modes" in p for p in _problems(_with("criteria", [crit])))


# Features and areas


def test_distance_to_an_undefined_feature_is_rejected() -> None:
    crit = _distance(rule={"feature": "beach", "mode": "car", "max_minutes": 5})

    assert any("unknown feature 'beach'" in p for p in _problems(_with("criteria", [crit])))


def test_feature_needs_tags_or_a_point() -> None:
    problems = _problems(_with("features", [{"id": "beach"}]))

    assert "features[0]: needs osm tags or a point" in problems


def test_feature_cannot_give_tags_and_a_point() -> None:
    entry = {"id": "beach", "osm": ["natural=beach"], "point": [1.0, 2.0]}

    assert any(
        "give osm tags or a point, not both" in p for p in _problems(_with("features", [entry]))
    )


def test_feature_tags_must_be_key_value_pairs() -> None:
    entry = {"id": "beach", "osm": ["beach"]}

    assert any("expected a key=value map tag" in p for p in _problems(_with("features", [entry])))


def test_builtin_feature_accepts_overrides() -> None:
    loaded = _spec(features=[{"id": "restaurants", "minutes": {"car": 8}}])

    assert loaded.features["restaurants"].minutes["car"] == 8
    assert loaded.features["restaurants"].osm[0] == "amenity=restaurant"


def test_area_needs_a_boundary() -> None:
    entry = {"id": "centre", "source": "n"}

    assert any(
        "needs an OpenStreetMap relation id or explicit polygon" in p
        for p in _problems(_with("areas", [entry]))
    )


def test_area_needs_a_source() -> None:
    entry = {"id": "centre", "relation": 12345}

    assert "areas[0].source: required" in _problems(_with("areas", [entry]))


def test_area_accepts_a_relation_id() -> None:
    entry = {"id": "centre", "relation": 12345, "source": "n"}

    assert _spec(areas=[entry]).areas["centre"].relation == 12345


def test_area_polygon_needs_three_points() -> None:
    entry = {"id": "centre", "polygon": [[1.0, 2.0], [1.5, 2.5]], "source": "n"}

    assert any("needs at least three points" in p for p in _problems(_with("areas", [entry])))


def test_area_rule_must_name_a_known_area() -> None:
    crit = {"id": "a", "kind": "area", "rule": {"area": "centre", "inside": False}}

    assert any("unknown area 'centre'" in p for p in _problems(_with("criteria", [crit])))


# Tags


def test_proposed_tags_follow_weight_order() -> None:
    loaded = _spec(criteria=[_criterion(id="amenity", weight=9)])

    ordered = [name for name, _ in loaded.tag_candidates()]

    assert ordered == [
        "amenity",
        "restaurants",
        "groceries",
        "availability",
        "beds",
        "weather",
        "type",
    ]


def test_price_never_qualifies_for_a_tag() -> None:
    assert "price" not in {name for name, _ in _spec().tag_candidates()}


def test_tag_proposal_stops_at_eight_and_lists_the_rest() -> None:
    criteria = [_criterion(id=f"c{index}", weight=4) for index in range(4)]

    proposal = _spec(criteria=criteria).propose_tags()

    assert len(proposal.tags) == 8
    assert proposal.tags[:4] == ("c0", "c1", "c2", "c3")
    assert proposal.overflow == ("weather", "type")


def test_explicit_tags_override_the_proposal() -> None:
    loaded = _spec(display={"tags": ["type", "restaurants"]})

    assert loaded.tags == ("type", "restaurants")


def test_explicit_tags_must_qualify() -> None:
    problems = _problems(_with("display.tags", ["price"]))

    assert any(p.startswith("display.tags[0]: 'price' does not qualify") for p in problems)


def test_tags_cannot_name_a_switched_off_factor() -> None:
    raw = _with("factors", {"weather": "off"})
    raw["display"] = {"tags": ["weather"]}

    assert any("'weather' does not qualify" in p for p in _problems(raw))


def test_at_most_eight_tags() -> None:
    criteria = [_criterion(id=f"c{index}") for index in range(5)]
    raw = _with("criteria", criteria)
    raw["display"] = {"tags": [f"c{i}" for i in range(5)] + ["type", "beds", "restaurants"]}
    raw["display"]["tags"].append("groceries")

    assert any("at most 8 tags" in p for p in _problems(raw))


def test_display_criterion_qualifies_only_with_levels() -> None:
    plain = {"id": "elevation", "kind": "display"}
    graded = {
        "id": "floor",
        "kind": "display",
        "levels": [{"label": "ground", "class": "good"}, {"label": "upper", "class": "okay"}],
    }

    candidates = {name for name, _ in _spec(criteria=[plain, graded]).tag_candidates()}

    assert "floor" in candidates
    assert "elevation" not in candidates


# Files, project, and command


def test_project_without_a_spec_says_so(tmp_path: Path) -> None:
    created = project.init_project(tmp_path / "trip")

    with pytest.raises(FileNotFoundError, match="trip.yaml"):
        created.load_spec()


def test_project_loads_its_spec(tmp_path: Path) -> None:
    created = project.init_project(tmp_path / "trip")
    created.spec_path.write_text(yaml.safe_dump(_base()))

    assert created.load_spec().trip.name == "Test trip"


def test_invalid_yaml_is_a_spec_error(tmp_path: Path) -> None:
    path = tmp_path / "trip.yaml"
    path.write_text("trip: [unclosed")

    with pytest.raises(spec.SpecError, match="not valid YAML"):
        spec.load_spec(path)


def test_check_spec_summarizes_a_valid_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    created = project.init_project(tmp_path / "trip")
    created.spec_path.write_text(EXAMPLES["hohe_tauern"])

    status = cli.main(["check-spec", str(created.root)])

    out = capsys.readouterr().out
    assert status == 0
    assert "6 nights, arriving monday" in out
    assert "5,400 EUR" in out
    assert "Placeholder tax rates to replace: tourist_tax" in out


def test_check_spec_lists_problems_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "trip.yaml"
    path.write_text(yaml.safe_dump({"trip": {"name": "x"}}))

    status = cli.main(["check-spec", str(path)])

    err = capsys.readouterr().err
    assert status == 1
    assert "trip.arrival: required" in err
    assert "spec.party: required" in err
