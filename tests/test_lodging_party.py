"""Tests for the bed planner: classification, fit levels, cots, buildings, and hotels."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from lodging_finder import party, records
from lodging_finder.spec import BedEquivalent, parse_spec
from lodging_support import listing_dict

DOC = (
    Path(__file__).parents[1] / "shared/skills/lodging-finder/references/trip-spec.md"
).read_text()
EXAMPLES = dict(re.findall(r"<!-- example: (\w+) -->\n```yaml\n(.*?)```", DOC, re.DOTALL))
HAWAII = parse_spec(yaml.safe_load(EXAMPLES["hawaii"])).party
TAUERN = parse_spec(yaml.safe_load(EXAMPLES["hohe_tauern"])).party


def _rooms(*specs: tuple[str, list[str]], building: str = "main") -> list[party.Room]:
    rooms = []
    for name, beds in specs:
        built = tuple(
            party.Bed(text, kind, sleeps, name, building)
            for text in beds
            for kind, sleeps in party.classify_bed(text)
        )
        rooms.append(party.Room(name, building, built))
    return rooms


# Bed classification


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("King bed", [("big", 2)]),
        ("2 queen beds", [("big", 2), ("big", 2)]),
        ("one full bed", [("full", 2)]),
        ("Double bed", [("full", 2)]),
        ("two single beds", [("twin", 1), ("twin", 1)]),
        ("twin over twin bunk", [("twin", 1), ("twin", 1)]),
        ("full over twin bunk", [("full", 2), ("twin", 1)]),
        ("queen sofa bed", [("extra", 2)]),
        ("sofa bed", [("extra", 1)]),
        ("pack and play", [("crib", 0)]),
        ("Travel cot", [("crib", 0)]),
        ("hammock", [("unknown", 0)]),
    ],
)
def test_classify_bed(text: str, expected: list[tuple[str, int]]) -> None:
    assert party.classify_bed(text) == expected


def test_local_bed_names_come_from_the_spec() -> None:
    equivalents = [BedEquivalent("Ehebett", 2, "regional-notes.md#bed-types")]

    assert party.classify_bed("Ehebett", equivalents) == [("big", 2)]
    assert party.classify_bed("Ehebett") == [("unknown", 0)]


# Fit levels


def test_four_families_fit_a_five_bedroom_house() -> None:
    rooms = _rooms(
        ("Primary", ["king"]),
        ("Bedroom 2", ["queen"]),
        ("Bedroom 3", ["queen"]),
        ("Bunk room", ["twin over twin bunk"]),
        ("Twin room", ["2 twin beds"]),
        ("Bedroom 6", ["queen"]),
    )

    plan = party.plan_party(HAWAII, rooms)

    assert plan.level == "great"
    assert plan.unplaced == ()
    assert plan.buildings == ("main",)
    assert len(plan.placements) == 6


def test_couple_on_a_double_is_a_compromise() -> None:
    rooms = _rooms(("Room 1", ["king bed"]), ("Room 2", ["double bed"]))

    plan = party.plan_party(TAUERN, rooms, cot="yes")

    assert plan.level == "good"
    assert plan.compromises == ("couple_b: couple on a double bed",)


def test_two_big_beds_and_a_listed_cot_is_great() -> None:
    rooms = _rooms(("Room 1", ["king bed"]), ("Room 2", ["queen bed"]))

    assert party.plan_party(TAUERN, rooms, cot="yes").level == "great"


def test_cot_on_request_counts_as_a_compromise() -> None:
    rooms = _rooms(("Room 1", ["king bed"]), ("Room 2", ["queen bed"]))

    plan = party.plan_party(TAUERN, rooms, cot="on_request")

    assert plan.level == "good"
    assert plan.compromises == ("couple_a: cot on request",)


def test_unconfirmed_cot_is_noted() -> None:
    rooms = _rooms(("Room 1", ["king bed"]), ("Room 2", ["queen bed"]))

    plan = party.plan_party(TAUERN, rooms, cot=None)

    assert plan.compromises == ("couple_a: cot not confirmed",)


def test_two_compromises_make_the_fit_tight() -> None:
    rooms = _rooms(("Room 1", ["double bed"]), ("Room 2", ["double bed"]))

    plan = party.plan_party(TAUERN, rooms, cot="yes")

    assert plan.level == "tight"
    assert len(plan.compromises) == 2


def test_a_missing_bed_means_no_fit() -> None:
    rooms = _rooms(("Room 1", ["king bed"]))

    plan = party.plan_party(TAUERN, rooms, cot="yes")

    assert plan.level == "no"
    assert len(plan.unplaced) == 1


def test_unreadable_beds_make_the_fit_unknown() -> None:
    rooms = _rooms(("Room 1", ["king bed"]), ("Room 2", ["mystery arrangement"]))

    plan = party.plan_party(TAUERN, rooms, cot="yes")

    assert plan.level == "unknown"


def test_no_bedroom_list_is_unknown() -> None:
    assert party.plan_party(TAUERN, []).level == "unknown"


def test_children_can_use_a_bunk_room_with_no_adult_owner() -> None:
    rooms = _rooms(
        ("Room 1", ["king bed"]),
        ("Room 2", ["queen bed"]),
        ("Room 3", ["queen bed"]),
        ("Room 4", ["queen bed"]),
        ("Bunks", ["twin over twin bunk"]),
        ("Twins", ["2 twin beds"]),
    )

    plan = party.plan_party(HAWAII, rooms)

    kid_rooms = {p.room for p in plan.placements if p.role == "child"}
    assert kid_rooms <= {"Bunks", "Twins", "Room 1", "Room 2", "Room 3", "Room 4"}
    assert plan.level == "great"


def test_a_sofa_bed_is_a_compromise_for_adults() -> None:
    rooms = _rooms(("Room 1", ["king bed"]), ("Living room", ["queen sofa bed"]))

    plan = party.plan_party(TAUERN, rooms, cot="yes")

    assert plan.level == "good"
    assert plan.compromises == ("couple_b: adult on a sofa or extra bed",)


def test_groups_stay_in_one_building_when_they_can() -> None:
    building_x = _rooms(("Bedroom 1", ["king bed"]), building="X")
    building_y = _rooms(("Bedroom 1", ["king bed"]), ("Bedroom 2", ["queen bed"]), building="Y")

    plan = party.plan_party(TAUERN, [*building_x, *building_y], cot="yes")

    assert plan.buildings == ("Y",)


def test_rooms_in_two_buildings_are_used_when_one_cannot_hold_everyone() -> None:
    building_x = _rooms(("Bedroom 1", ["king bed"]), building="X")
    building_y = _rooms(("Bedroom 1", ["queen bed"]), building="Y")

    plan = party.plan_party(TAUERN, [*building_x, *building_y], cot="yes")

    assert plan.level == "great"
    assert plan.buildings == ("X", "Y")


# Hotels and listings


def test_hotel_books_the_fewest_rooms_that_fit() -> None:
    plan = party.plan_hotel(TAUERN, ["queen bed"], cot="yes")

    assert plan.rooms_booked == 2
    assert plan.level == "great"


def test_hotel_with_a_double_room_fits_in_one_room_for_one_couple() -> None:
    one_couple = parse_spec(
        {
            "trip": {"name": "T", "arrival": "2027-06-05", "departure": "2027-06-12"},
            "party": {"groups": [{"id": "a", "adults": 2, "sleeping": {"beds": [2]}}]},
            "travel": {"modes": ["car"]},
            "budget": {"currency": "EUR", "limit": {"amount": 90, "unit": "per_night"}},
        }
    ).party

    plan = party.plan_hotel(one_couple, ["king bed"])

    assert plan.rooms_booked == 1


def test_rooms_from_a_listing_use_its_bedrooms_and_equivalents() -> None:
    listing = records.parse_listing(
        listing_dict(
            bedrooms=[
                {"room": "Zimmer 1", "beds": ["Ehebett"], "quote": "1 Ehebett", "building": "Haus"}
            ],
            extra_sleeping=[{"room": "Wohnzimmer", "beds": ["sofa bed"], "quote": "Schlafsofa"}],
        )
    )

    rooms = party.rooms_from_listing(listing, [BedEquivalent("Ehebett", 2, "n")])

    assert [room.name for room in rooms] == ["Zimmer 1", "Wohnzimmer"]
    assert rooms[0].beds[0].kind == "big"
    assert rooms[0].building == "Haus"


@pytest.mark.parametrize(("limit", "expected"), [(4, True), (3, False), (None, None)])
def test_occupancy_check_counts_adults_and_not_infants(
    limit: int | None, expected: bool | None
) -> None:
    fields: dict[str, Any] = {} if limit is None else {"max_occupancy": limit}
    listing = records.parse_listing(listing_dict(**fields))

    assert party.fits_occupancy(listing, TAUERN) is expected
