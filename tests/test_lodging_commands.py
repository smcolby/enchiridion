"""Tests for record intake and the screen, queue, and spec-diff commands."""

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from lodging_finder import cli, intake, project, records, site
from lodging_support import listing_dict, measurement_dict, quote_dict, spec_dict, verdict_dict

BEDS = [{"room": "Bedroom 1", "beds": ["king bed"], "quote": "1 king bed"}]


@pytest.fixture
def trip(tmp_path: Path) -> Path:
    created = project.init_project(tmp_path / "trip")
    raw = spec_dict()
    raw["criteria"] = [
        {
            "id": "pool",
            "kind": "graded",
            "label": "Pool",
            "levels": [
                {"label": "private", "class": "good", "points": 10},
                {"label": "none", "class": "bad", "points": 0, "reject": True},
            ],
        }
    ]
    created.spec_path.write_text(yaml.safe_dump(raw))
    return created.root


def _listing(slug: str, total: float, **fields: Any) -> dict[str, Any]:
    return listing_dict(
        slug=slug,
        name=slug,
        url=f"https://{slug}.example.com/",
        bedrooms=BEDS,
        max_occupancy=4,
        min_stay_nights=7,
        quotes=[quote_dict(total=total)],
        **fields,
    )


# Intake


def test_a_listing_is_validated_and_written_by_slug(trip: Path) -> None:
    path = intake.add_record(trip, "listing", _listing("alpha-house", 500))

    assert path == trip / "records" / "alpha-house.json"
    assert records.parse_listing(json.loads(path.read_text())).slug == "alpha-house"


def test_an_invalid_record_is_refused_and_nothing_is_written(trip: Path) -> None:
    with pytest.raises(records.RecordError):
        intake.add_record(trip, "listing", {"slug": "alpha-house", "name": "x"})

    assert list((trip / "records").iterdir()) == []


def test_an_existing_listing_must_be_corrected_with_a_patch(trip: Path) -> None:
    intake.add_record(trip, "listing", _listing("alpha-house", 500))

    with pytest.raises(intake.RecordExists, match="lodging.py patch"):
        intake.add_record(trip, "listing", _listing("alpha-house", 600))

    intake.add_record(trip, "listing", _listing("alpha-house", 600), replace=True)
    stored = json.loads((trip / "records/alpha-house.json").read_text())
    assert stored["quotes"][0]["total"] == 600


def test_verdicts_keep_their_history(trip: Path) -> None:
    first = verdict_dict("pool", "none", verified_at="2027-01-11T09:00:00+01:00")
    second = verdict_dict("pool", "private", verified_at="2027-01-12T09:00:00+01:00")

    one = intake.add_record(trip, "verdict", first)
    two = intake.add_record(trip, "verdict", second)

    assert one != two
    assert one.name.startswith("pool--alpha-house--")


def test_screened_entries_append_to_one_file_per_agent(trip: Path) -> None:
    entry = {
        "name": "Villa X",
        "url": "https://x.example.com",
        "reason": "no pool",
        "criterion": "pool",
        "evidence": "Amenities list no pool",
        "checked_at": "2027-01-12T10:00:00+01:00",
    }

    path = intake.add_record(trip, "screened", entry, agent="Agent 7")
    intake.add_record(trip, "screened", entry, agent="Agent 7")

    assert path.name == "agent-7.jsonl"
    assert len(path.read_text().splitlines()) == 2


def test_unknown_kinds_are_rejected(trip: Path) -> None:
    with pytest.raises(ValueError, match="unknown record kind"):
        intake.add_record(trip, "guess", {})


def test_add_command_reads_a_list_from_standard_input(
    trip: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = [_listing("one", 500), _listing("two", 520), {"slug": "bad"}]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))

    status = cli.main(["add", "listing", str(trip)])

    captured = capsys.readouterr()
    assert status == 1
    assert "Wrote records/one.json" in captured.out
    assert "Wrote records/two.json" in captured.out
    assert "item 2: listing.name: required" in captured.err


def test_add_command_reads_a_file(trip: Path, tmp_path: Path) -> None:
    source = tmp_path / "one.json"
    source.write_text(json.dumps(_listing("one", 500)))

    assert cli.main(["add", "listing", str(trip), "--file", str(source)]) == 0
    assert (trip / "records/one.json").is_file()


# Screen and queue


def _populate(trip: Path) -> None:
    intake.add_record(
        trip,
        "listing",
        _listing("good-house", 500, graded={"pool": {"level": "private", "quote": "Private pool"}}),
    )
    intake.add_record(trip, "listing", _listing("pricey-house", 900))
    intake.add_record(
        trip,
        "listing",
        _listing("no-pool-house", 500, graded={"pool": {"level": "none", "quote": "No pool"}}),
    )


def test_screen_writes_one_entry_per_failed_criterion(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _populate(trip)

    status = cli.main(["screen", str(trip)])

    lines = [json.loads(line) for line in (trip / "screened/engine.jsonl").read_text().splitlines()]
    assert status == 0
    assert {(line["slug"], line["criterion"]) for line in lines} == {
        ("pricey-house", "price"),
        ("no-pool-house", "pool"),
    }
    assert all(line["evidence"] for line in lines)
    assert "1 kept, 2 ruled out" in capsys.readouterr().out
    assert cli.main(["check-records", str(trip)]) == 0


def test_queue_groups_gaps_by_closer(trip: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _populate(trip)

    status = cli.main(["queue", str(trip)])

    queue = json.loads((trip / "queue/work-queue.json").read_text())
    assert status == 0
    assert set(queue) == {"agent", "browser", "manager", "checkout"}
    slugs = {gap["slug"] for items in queue.values() for gap in items}
    assert slugs == {"good-house"}
    assert any(gap["brief"] for items in queue.values() for gap in items)
    assert "agent:" in capsys.readouterr().out


# Spec changes


def test_spec_diff_needs_a_previous_build(trip: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = cli.main(["spec-diff", str(trip)])

    assert status == 1
    assert "spec-built.yaml" in capsys.readouterr().err


def test_build_keeps_the_spec_it_was_built_from(trip: Path) -> None:
    _populate(trip)

    site.build_report(trip)

    assert (trip / "queue/spec-built.yaml").read_text() == (trip / "trip.yaml").read_text()


def test_spec_diff_lists_listings_and_searches_a_change_puts_back(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _populate(trip)
    cli.main(["screen", str(trip)])
    intake.add_record(
        trip,
        "search",
        {
            "site": "airbnb",
            "url": "https://airbnb.example.com/s",
            "filters": {"amenities": 7},
            "criteria": ["pool"],
            "run_at": "2027-01-12T10:00:00+01:00",
            "results": 20,
        },
    )
    site.build_report(trip)
    capsys.readouterr()

    raw = yaml.safe_load((trip / "trip.yaml").read_text())
    raw["criteria"][0]["levels"][1]["reject"] = False
    raw["criteria"][0]["levels"][0]["points"] = 8
    (trip / "trip.yaml").write_text(yaml.safe_dump(raw))

    status = cli.main(["spec-diff", str(trip)])

    out = capsys.readouterr().out
    assert status == 0
    assert "Rescore only: pool" in out
    assert "no-pool-house" in out
    assert "good-house" not in out
    assert "Rerun search: airbnb" in out


def test_spec_diff_reports_no_change(trip: Path, capsys: pytest.CaptureFixture[str]) -> None:
    site.build_report(trip)
    capsys.readouterr()

    assert cli.main(["spec-diff", str(trip)]) == 0
    assert "No change that affects the search" in capsys.readouterr().out


def test_measurements_survive_a_rebuild(trip: Path) -> None:
    _populate(trip)
    path = trip / "measurements" / "good-house.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        json.dumps(
            [
                measurement_dict(
                    "good-house",
                    "restaurants",
                    3,
                    detail={"minutes": {"car": 3}, "searched": {"car": True}},
                )
            ]
        )
    )

    built = site.build_report(trip)

    assert built.is_file()
    assert path.is_file()


# Tags, pick notes, and duplicate notes


def test_tags_command_refuses_an_order_that_changes_the_tags(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = yaml.safe_load((trip / "trip.yaml").read_text())
    raw["display"] = {"tags": ["type", "beds"]}
    (trip / "trip.yaml").write_text(yaml.safe_dump(raw))

    status = cli.main(["tags", str(trip), "--order", "beds,weather"])

    assert status == 1
    assert "exactly the chosen tags" in capsys.readouterr().err


def test_tags_command_applies_a_swap(trip: Path, capsys: pytest.CaptureFixture[str]) -> None:
    raw = yaml.safe_load((trip / "trip.yaml").read_text())
    raw["display"] = {"tags": ["type", "beds"]}
    (trip / "trip.yaml").write_text(yaml.safe_dump(raw))

    status = cli.main(["tags", str(trip), "--swap", "beds=weather", "--order", "weather,type"])

    out = capsys.readouterr().out
    assert status == 0
    assert out.index("- weather") < out.index("- type")
    assert "Qualifying but not shown" in out


def test_pick_notes_command_prints_one_note_per_pick(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _populate(trip)

    status = cli.main(["pick-notes", str(trip)])

    out = capsys.readouterr().out
    assert status == 0
    assert "## 1. good-house (good-house)" in out
    assert "Beds:" in out
    assert "Price: 500 EUR all in" in out
    assert "pricey-house" not in out


def test_pick_notes_command_says_when_nothing_qualifies(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    intake.add_record(trip, "listing", _listing("pricey-house", 900))

    assert cli.main(["pick-notes", str(trip)]) == 0
    assert "No property meets every rule yet" in capsys.readouterr().out


def test_check_records_notes_listings_that_became_one_property_after_a_patch(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    intake.add_record(trip, "listing", _listing("one", 500))
    intake.add_record(trip, "listing", _listing("two", 520))
    cli.main(
        [
            "patch",
            str(trip),
            "two",
            "--set",
            'other_urls=["https://one.example.com/"]',
            "--reason",
            "the same house under a second listing",
        ]
    )
    capsys.readouterr()

    status = cli.main(["check-records", str(trip)])

    out = capsys.readouterr().out
    assert status == 0
    assert "note: same property listed more than once: one, two" in out
