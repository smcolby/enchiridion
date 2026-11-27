"""Corrections layered over listing records without hand-editing JSON."""

import copy
import datetime as dt
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from lodging_finder.locking import atomic_write, file_lock
from lodging_finder.records import (
    Listing,
    Patch,
    RecordError,
    parse_listing,
    parse_patch,
    read_json,
)


def record_path(root: Path, slug: str) -> Path:
    """Return where a listing record lives."""
    return root / "records" / f"{slug}.json"


def patch_path(root: Path, slug: str) -> Path:
    """Return where a listing's patches live."""
    return root / "patches" / f"{slug}.json"


def load_patches(root: Path, slug: str) -> list[dict[str, Any]]:
    """Read a listing's patch entries in the order they were added.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    slug : str
        Listing slug.

    Returns
    -------
    list of dict
        Raw patch entries, empty when the listing has none.

    Raises
    ------
    RecordError
        If the patch file is not a JSON list.
    """
    path = patch_path(root, slug)
    if not path.is_file():
        return []
    entries = read_json(path)
    if not isinstance(entries, list):
        raise RecordError([f"{path}: expected a list of patches"])
    return entries


def apply_patches(
    record: Mapping[str, Any], entries: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """Return a record with every patch applied in order.

    Parameters
    ----------
    record : mapping
        The raw listing record.
    entries : iterable of mapping
        Raw patch entries, each already validated.

    Returns
    -------
    dict
        A new record; the input is not changed.
    """
    patched = copy.deepcopy(dict(record))
    for entry in entries:
        for key, value in (entry.get("set") or {}).items():
            patched[key] = copy.deepcopy(value)
        for key in entry.get("unset") or []:
            patched.pop(key, None)
    return patched


def load_listing(root: Path, slug: str) -> Listing:
    """Load one listing with its patches applied.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    slug : str
        Listing slug.

    Returns
    -------
    Listing
        The patched, validated listing.

    Raises
    ------
    RecordError
        If the record, a patch, or the patched result is malformed.
    FileNotFoundError
        If the record does not exist.
    """
    path = record_path(root, slug)
    raw = read_json(path)
    entries = load_patches(root, slug)
    for index, entry in enumerate(entries):
        parse_patch(entry, f"patch[{index}]")
    return parse_listing(apply_patches(raw, entries), "listing")


def load_listings(root: Path) -> tuple[list[Listing], list[str]]:
    """Load every listing in a project.

    Parameters
    ----------
    root : path-like
        Trip project folder.

    Returns
    -------
    listings : list of Listing
        Listings that loaded cleanly, in file order.
    problems : list of str
        One entry per file that did not, with the file name in front.
    """
    listings: list[Listing] = []
    problems: list[str] = []
    for path in sorted((root / "records").glob("*.json")):
        try:
            listings.append(load_listing(root, path.stem))
        except RecordError as err:
            problems.extend(f"{path.name}: {item}" for item in err.problems)
    return listings, problems


def add_patch(
    root: Path,
    slug: str,
    *,
    changes: Mapping[str, Any],
    unset: Sequence[str] = (),
    reason: str,
    by: str = "",
    now: dt.datetime | None = None,
) -> Patch:
    """Validate and append one patch under a lock.

    The patched record is parsed before anything is written, so a patch that
    would break the record is refused instead of failing at build time.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    slug : str
        Listing to patch.
    changes : mapping
        Fields to replace with new values.
    unset : sequence of str, optional
        Fields to remove.
    reason : str
        Why the patch is needed.
    by : str, optional
        Agent or person adding the patch.
    now : datetime, optional
        Timestamp to record; defaults to the current time with an offset.

    Returns
    -------
    Patch
        The recorded patch.

    Raises
    ------
    RecordError
        If the patch or the patched record is malformed.
    FileNotFoundError
        If the listing has no record file.
    """
    stamp = now or dt.datetime.now().astimezone()
    entry = {
        "slug": slug,
        "set": dict(changes),
        "unset": list(unset),
        "reason": reason,
        "at": stamp.isoformat(timespec="seconds"),
    }
    if by:
        entry["by"] = by
    patch = parse_patch(entry)
    path = patch_path(root, slug)
    with file_lock(path.with_suffix(".lock")):
        raw = read_json(record_path(root, slug))
        entries = [*load_patches(root, slug), entry]
        parse_listing(apply_patches(raw, entries), "listing")
        atomic_write(path, json.dumps(entries, indent=2, ensure_ascii=False) + "\n")
    return patch
