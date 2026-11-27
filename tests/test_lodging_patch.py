"""Tests for the patch layer, atomic writes, and the record commands."""

import json
import threading
from pathlib import Path

import pytest
from lodging_finder import cli, locking, patch, project, records
from lodging_support import listing_dict


@pytest.fixture
def trip(tmp_path: Path) -> Path:
    created = project.init_project(tmp_path / "trip")
    path = created.root / "records/alpha-house.json"
    path.write_text(json.dumps(listing_dict(notes="original")))
    return created.root


def test_patch_overrides_a_field_without_touching_the_record(trip: Path) -> None:
    patch.add_patch(trip, "alpha-house", changes={"notes": "corrected"}, reason="typo")

    listing = patch.load_listing(trip, "alpha-house")

    assert listing.notes == "corrected"
    raw = json.loads((trip / "records/alpha-house.json").read_text())
    assert raw["notes"] == "original"


def test_patches_apply_in_the_order_added(trip: Path) -> None:
    patch.add_patch(trip, "alpha-house", changes={"notes": "first"}, reason="a")
    patch.add_patch(trip, "alpha-house", changes={"notes": "second"}, reason="b")

    assert patch.load_listing(trip, "alpha-house").notes == "second"
    assert len(patch.load_patches(trip, "alpha-house")) == 2


def test_unset_removes_a_field(trip: Path) -> None:
    patch.add_patch(trip, "alpha-house", changes={}, unset=["notes"], reason="clear")

    assert patch.load_listing(trip, "alpha-house").notes == ""


def test_patch_that_breaks_the_record_is_refused_and_not_written(trip: Path) -> None:
    with pytest.raises(records.RecordError):
        patch.add_patch(trip, "alpha-house", changes={"currency": "euro"}, reason="bad")

    assert not patch.patch_path(trip, "alpha-house").exists()


def test_patch_for_a_missing_record_fails(trip: Path) -> None:
    with pytest.raises(FileNotFoundError):
        patch.add_patch(trip, "ghost-house", changes={"notes": "x"}, reason="r")


def test_concurrent_patches_are_all_recorded(trip: Path) -> None:
    def worker(number: int) -> None:
        patch.add_patch(trip, "alpha-house", changes={"notes": f"n{number}"}, reason=f"r{number}")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    reasons = {entry["reason"] for entry in patch.load_patches(trip, "alpha-house")}
    assert reasons == {f"r{n}" for n in range(8)}


def test_apply_patches_does_not_mutate_the_input() -> None:
    record = {"notes": "a", "photos": ["x"]}

    patched = patch.apply_patches(record, [{"set": {"photos": ["y"]}}])

    assert patched["photos"] == ["y"]
    assert record["photos"] == ["x"]


def test_load_listings_reports_a_bad_patch_file(trip: Path) -> None:
    bad = trip / "patches/alpha-house.json"
    bad.write_text(
        json.dumps([{"slug": "alpha-house", "reason": "x", "at": "2027-01-01T00:00:00+00:00"}])
    )

    listings, problems = patch.load_listings(trip)

    assert listings == []
    assert any("needs set or unset" in p for p in problems)


def test_atomic_write_replaces_without_leftovers(tmp_path: Path) -> None:
    target = tmp_path / "out/file.json"

    locking.atomic_write(target, "one")
    locking.atomic_write(target, "two")

    assert target.read_text() == "two"
    assert [p.name for p in target.parent.iterdir()] == ["file.json"]


def test_file_lock_times_out_when_held(tmp_path: Path) -> None:
    lock = tmp_path / "x.lock"

    with locking.file_lock(lock):
        with pytest.raises(TimeoutError):
            with locking.file_lock(lock, timeout=0.2):
                pass


def test_patch_command_sets_json_and_text_values(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = cli.main(
        [
            "patch",
            str(trip),
            "alpha-house",
            "--set",
            "max_occupancy=6",
            "--set",
            "notes=checked by hand",
            "--reason",
            "listing page",
        ]
    )

    listing = patch.load_listing(trip, "alpha-house")
    assert status == 0
    assert listing.max_occupancy == 6
    assert listing.notes == "checked by hand"
    assert "Patched alpha-house" in capsys.readouterr().out


def test_patch_command_reports_a_refused_patch(
    trip: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = cli.main(
        ["patch", str(trip), "alpha-house", "--set", "source=nowhere", "--reason", "r"]
    )

    assert status == 1
    assert "listing.source: expected one of" in capsys.readouterr().err


def test_check_records_command(trip: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = cli.main(["check-records", str(trip)])

    assert status == 0
    assert "Checked 1 records" in capsys.readouterr().out
