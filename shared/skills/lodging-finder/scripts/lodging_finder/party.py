"""Bed planner: fit the party's sleeping groups into a listing's beds.

The planner searches over groups and rooms. Each group's beds are split into
needs (a couple, one child, two children sharing). A need takes one bed with
enough places or two beds in one room. The search minimizes unplaced needs,
then compromises, then the number of buildings used, then groups split across
rooms. A cot goes with its group and never takes a bed.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from lodging_finder.records import Listing
from lodging_finder.spec import BedEquivalent, Group, Party

_COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_COUNT_RE = re.compile(r"^\s*(\d+|one|two|three|four|five|six)\s*x?\s+", re.IGNORECASE)
_EXTRA_RE = re.compile(
    r"sofa|couch|sleeper|futon|daybed|day bed|trundle|murphy|air mattress|rollaway|pull-?out",
    re.IGNORECASE,
)
_BIG_RE = re.compile(r"king|queen", re.IGNORECASE)
_FULL_RE = re.compile(r"full|double|matrimonial", re.IGNORECASE)
_TWIN_RE = re.compile(r"twin|single", re.IGNORECASE)
_CRIB_RE = re.compile(
    r"crib|pack[- ]?and[- ]?play|pack[- ]?n[- ]?play|travel cot|cot\b|playpen", re.IGNORECASE
)
_SEARCH_LIMIT = 200_000


@dataclass(frozen=True)
class Bed:
    """One bed in a room."""

    label: str
    kind: str
    sleeps: int
    room: str
    building: str


@dataclass(frozen=True)
class Room:
    """A room with its beds, inside a building."""

    name: str
    building: str
    beds: tuple[Bed, ...]


@dataclass(frozen=True)
class Placement:
    """A need placed on beds, with the compromise it implies if any."""

    group: str
    role: str
    people: int
    beds: tuple[str, ...]
    room: str
    building: str
    compromise: str = ""


@dataclass(frozen=True)
class BedPlan:
    """The result of fitting the party into a listing.

    ``level`` is ``great`` when every need sits on an ideal bed and every cot
    is confirmed, ``good`` with one compromise, ``tight`` with more, ``no``
    when a need has no bed, and ``unknown`` when the layout is missing or has
    beds that could not be read.
    """

    level: str
    placements: tuple[Placement, ...]
    unplaced: tuple[str, ...]
    compromises: tuple[str, ...]
    buildings: tuple[str, ...]
    rooms_booked: int | None
    summary: str


@dataclass
class _Best:
    cost: tuple[int, int, int, int] | None = None
    placements: tuple["Placement", ...] = ()
    unplaced: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Need:
    group: str
    role: str
    people: int


def classify_bed(text: str, equivalents: Sequence[BedEquivalent] = ()) -> list[tuple[str, int]]:
    """Map one listed bed description to ``(kind, sleeps)`` pairs.

    Parameters
    ----------
    text : str
        A bed as listed, such as ``"2 queen beds"`` or ``"twin over twin bunk"``.
    equivalents : sequence of BedEquivalent, optional
        Local bed-type names from the spec and how many people each sleeps.

    Returns
    -------
    list of tuple
        One pair per physical bed. Kinds are ``big`` (king or queen), ``full``,
        ``twin``, ``extra`` (sofa and other fold-out beds), ``crib`` and
        ``unknown``. Unknown beds sleep zero.
    """
    lowered = text.lower()
    match = _COUNT_RE.match(lowered)
    count = 1
    if match:
        token = match.group(1)
        count = int(token) if token.isdigit() else _COUNT_WORDS[token]

    # Local names win over the generic words
    for equivalent in equivalents:
        if equivalent.name.lower() in lowered:
            kind = "big" if equivalent.sleeps >= 2 else "twin"
            return [(kind, equivalent.sleeps)] * count
    if _CRIB_RE.search(lowered):
        return [("crib", 0)] * count
    if _EXTRA_RE.search(lowered):
        sleeps = 2 if (_BIG_RE.search(lowered) or _FULL_RE.search(lowered)) else 1
        return [("extra", sleeps)] * count
    if "bunk" in lowered:
        lower = ("full", 2) if _FULL_RE.search(lowered) or _BIG_RE.search(lowered) else ("twin", 1)
        return [lower, ("twin", 1)] * count
    if _BIG_RE.search(lowered):
        return [("big", 2)] * count
    if _FULL_RE.search(lowered):
        return [("full", 2)] * count
    if _TWIN_RE.search(lowered):
        return [("twin", 1)] * count
    return [("unknown", 0)] * count


def rooms_from_listing(
    listing: Listing, equivalents: Sequence[BedEquivalent] = (), building: str | None = None
) -> list[Room]:
    """Build planner rooms from a listing's bedrooms and extra sleeping spots.

    Parameters
    ----------
    listing : Listing
        The listing with its bedroom list.
    equivalents : sequence of BedEquivalent, optional
        Local bed-type names from the spec.
    building : str, optional
        Building label to use for every room, such as the unit name when several
        units are booked together. Defaults to each bedroom's own building.

    Returns
    -------
    list of Room
        Bedrooms first, then extra sleeping spots.
    """
    rooms = []
    for bedroom in (*listing.bedrooms, *listing.extra_sleeping):
        where = building or bedroom.building
        beds = tuple(
            Bed(text, kind, sleeps, bedroom.room, where)
            for text in bedroom.beds
            for kind, sleeps in classify_bed(text, equivalents)
        )
        rooms.append(Room(bedroom.room, where, beds))
    return rooms


def _needs(group: Group) -> list[_Need]:
    people = ["adult"] * group.adults + ["child"] * len(group.children)
    needs = []
    for size in group.beds:
        if not people:
            break
        taken, people = people[:size], people[size:]
        role = "adult" if "adult" in taken else "child"
        needs.append(_Need(group.id, role, len(taken)))
    return needs


def _judge(need: _Need, beds: Sequence[Bed]) -> str:
    kinds = [bed.kind for bed in beds]
    if "extra" in kinds:
        return f"{need.group}: {need.role} on a sofa or extra bed"
    if need.role == "adult" and need.people == 2:
        if kinds == ["big"]:
            return ""
        if kinds == ["full"]:
            return f"{need.group}: couple on a double bed"
        return f"{need.group}: couple on separate beds"
    return ""


def _options(
    need: _Need, rooms: Sequence[Room], beds: Sequence[Bed], used: frozenset[int]
) -> list[tuple[str, tuple[int, ...]]]:
    options: list[tuple[str, tuple[int, ...]]] = []
    for room in rooms:
        indexes = [
            i
            for i, bed in enumerate(beds)
            if bed.room == room.name and bed.building == room.building and i not in used
        ]
        seen: set[tuple] = set()
        for i in indexes:
            signature = (beds[i].kind, beds[i].sleeps)
            if beds[i].sleeps >= need.people and signature not in seen:
                seen.add(signature)
                options.append((room.name, (i,)))
        pair_seen: set[tuple] = set()
        for a in range(len(indexes)):
            for b in range(a + 1, len(indexes)):
                i, j = indexes[a], indexes[b]
                total = beds[i].sleeps + beds[j].sleeps
                if need.people < 2 or total < need.people:
                    continue
                # A pair is wasteful when either bed alone would do
                if beds[i].sleeps >= need.people or beds[j].sleeps >= need.people:
                    continue
                key = tuple(
                    sorted([(beds[i].kind, beds[i].sleeps), (beds[j].kind, beds[j].sleeps)])
                )
                if key not in pair_seen:
                    pair_seen.add(key)
                    options.append((room.name, (i, j)))
    return options


def plan_party(
    party: Party,
    rooms: Sequence[Room],
    cot: str | None = None,
    rooms_booked: int | None = None,
) -> BedPlan:
    """Fit the party's groups into rooms.

    Parameters
    ----------
    party : Party
        The spec's party.
    rooms : sequence of Room
        Rooms available to the booking, across every unit and building.
    cot : str, optional
        Listing cot status: ``yes``, ``on_request``, ``no`` or ``unknown``.
    rooms_booked : int, optional
        Number of rooms booked, recorded on the plan for hotel stays.

    Returns
    -------
    BedPlan
        The best plan found.
    """
    beds = [bed for room in rooms for bed in room.beds if bed.kind not in ("crib", "unknown")]
    has_unknown = any(bed.kind == "unknown" for room in rooms for bed in room.beds)
    needs = sorted(
        (need for group in party.groups for need in _needs(group)),
        key=lambda need: (need.role != "adult", -need.people, need.group),
    )

    if not rooms:
        return BedPlan("unknown", (), (), (), (), rooms_booked, "Bed layout not listed")

    best = _Best()
    visited = [0]

    def search(
        index: int,
        used: frozenset[int],
        owners: dict[str, str],
        chosen: list[Placement],
        unplaced: list[str],
        compromises: int,
    ) -> None:
        visited[0] += 1
        cost = best.cost
        if cost is not None and (len(unplaced), compromises) > cost[:2]:
            return
        if visited[0] > _SEARCH_LIMIT and cost is not None:
            return
        if index == len(needs):
            buildings = len({placement.building for placement in chosen})
            splits = 0
            for group in party.groups:
                rooms_used = {p.room for p in chosen if p.group == group.id}
                splits += max(len(rooms_used) - 1, 0)
            candidate = (len(unplaced), compromises, buildings, splits)
            if cost is None or candidate < cost:
                best.cost = candidate
                best.placements = tuple(chosen)
                best.unplaced = tuple(unplaced)
            return
        need = needs[index]
        options = []
        for room_name, picked in _options(need, rooms, beds, used):
            chosen_beds = [beds[i] for i in picked]
            text = _judge(need, chosen_beds)
            building = chosen_beds[0].building
            key = f"{building}/{room_name}"
            owner = owners.get(key)
            if need.role == "adult" and owner not in (None, need.group):
                continue
            if need.role == "child" and owner not in (None, need.group) and not text:
                text = f"{need.group}: children in another family's room"
            options.append((bool(text), picked, room_name, building, key, text))
        options.sort(key=lambda option: (option[0], option[2]))
        for has_text, picked, room_name, building, key, text in options:
            chosen_beds = [beds[i] for i in picked]
            placement = Placement(
                need.group,
                need.role,
                need.people,
                tuple(bed.label for bed in chosen_beds),
                room_name,
                building,
                text,
            )
            next_owners = owners
            if need.role == "adult" and key not in owners:
                next_owners = {**owners, key: need.group}
            search(
                index + 1,
                used | frozenset(picked),
                next_owners,
                [*chosen, placement],
                unplaced,
                compromises + int(has_text),
            )
        search(
            index + 1, used, owners, chosen, [*unplaced, f"{need.group} ({need.role})"], compromises
        )

    search(0, frozenset(), {}, [], [], 0)
    placements, unplaced = best.placements, best.unplaced

    # Add cot notes, which are the same whichever beds were chosen
    notes = [placement.compromise for placement in placements if placement.compromise]
    for group in party.groups:
        if group.cot and cot != "yes":
            state = {
                "on_request": "cot on request",
                "no": "no cot listed",
            }.get(cot or "", "cot not confirmed")
            notes.append(f"{group.id}: {state}")

    buildings = tuple(sorted({placement.building for placement in placements}))
    if unplaced:
        level = "unknown" if has_unknown else "no"
    elif len(notes) == 0:
        level = "great"
    elif len(notes) == 1:
        level = "good"
    else:
        level = "tight"
    return BedPlan(
        level=level,
        placements=placements,
        unplaced=unplaced,
        compromises=tuple(notes),
        buildings=buildings,
        rooms_booked=rooms_booked,
        summary=_summary(level, placements, unplaced, notes),
    )


def _summary(
    level: str, placements: Sequence[Placement], unplaced: Sequence[str], notes: Sequence[str]
) -> str:
    parts = [
        f"{placement.group} in {placement.room} ({', '.join(placement.beds)})"
        for placement in placements
    ]
    text = f"{level}: " + "; ".join(parts) if parts else level
    if unplaced:
        text += "; no bed for " + ", ".join(unplaced)
    if notes:
        text += "; " + "; ".join(notes)
    return text


def plan_hotel(
    party: Party,
    room_beds: Sequence[str],
    equivalents: Sequence[BedEquivalent] = (),
    cot: str | None = None,
    max_rooms: int = 6,
) -> BedPlan:
    """Find the fewest copies of one room type that fit the party.

    Parameters
    ----------
    party : Party
        The spec's party.
    room_beds : sequence of str
        Beds of the room type as listed.
    equivalents : sequence of BedEquivalent, optional
        Local bed-type names from the spec.
    cot : str, optional
        Listing cot status.
    max_rooms : int, optional
        Most rooms to try. Defaults to 6.

    Returns
    -------
    BedPlan
        The plan for the smallest number of rooms that places every need, or
        the plan at ``max_rooms`` when none does.
    """
    plan = BedPlan("unknown", (), (), (), (), None, "Bed layout not listed")
    for count in range(1, max_rooms + 1):
        rooms = [
            Room(
                f"Room {number}",
                "main",
                tuple(
                    Bed(text, kind, sleeps, f"Room {number}", "main")
                    for text in room_beds
                    for kind, sleeps in classify_bed(text, equivalents)
                ),
            )
            for number in range(1, count + 1)
        ]
        plan = plan_party(party, rooms, cot, rooms_booked=count)
        if plan.level not in ("no", "unknown"):
            return plan
    return plan


def fits_occupancy(listing: Listing, party: Party) -> bool | None:
    """Return whether the listing's stated maximum occupancy holds the party.

    Parameters
    ----------
    listing : Listing
        The listing.
    party : Party
        The spec's party.

    Returns
    -------
    bool or None
        None when the listing states no maximum.
    """
    if listing.max_occupancy is None:
        return None
    return listing.max_occupancy >= party.occupancy
