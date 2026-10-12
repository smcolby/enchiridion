"""Write records through validation, so agents never edit JSON by hand."""

import json
import re
from pathlib import Path
from typing import Any

from lodging_finder import records
from lodging_finder.locking import atomic_write, file_lock

KINDS = ("listing", "verdict", "screened", "search")


class RecordExists(FileExistsError):
    """A listing record with this slug already exists; correct it with a patch."""


def slugify(text: str) -> str:
    """Return text as lowercase letters, digits, and hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"


def _stamp(value: Any) -> str:
    return re.sub(r"[^0-9]", "", value.isoformat(timespec="seconds"))[:14]


def add_record(
    root: Path,
    kind: str,
    raw: Any,
    *,
    agent: str = "agent",
    replace: bool = False,
) -> Path:
    """Validate a record and write it to the right place in the trip folder.

    Parameters
    ----------
    root : path-like
        Trip project folder.
    kind : str
        ``listing``, ``verdict``, ``screened`` or ``search``.
    raw : mapping
        The record as loaded from JSON.
    agent : str, optional
        Name used for the screened file, one per agent.
    replace : bool, optional
        Overwrite an existing listing record. Prefer ``patch`` for corrections.

    Returns
    -------
    Path
        The file written or appended to.

    Raises
    ------
    RecordError
        If the record is malformed. Nothing is written.
    RecordExists
        If a listing with the same slug exists and ``replace`` is false.
    ValueError
        For an unknown kind.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown record kind {kind!r}; expected one of {', '.join(KINDS)}")

    if kind == "listing":
        listing = records.parse_listing(raw)
        path = root / "records" / f"{listing.slug}.json"
        if path.exists() and not replace:
            raise RecordExists(
                f"{path.name} exists; correct it with `lodging.py patch`, or add --replace "
                "to overwrite the original record"
            )
        atomic_write(path, json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
        return path

    if kind == "verdict":
        verdict = records.parse_verdict(raw)
        scope = verdict.slug or "--".join(
            slugify(part) for part in (verdict.complex, verdict.unit) if part
        )
        name = f"{slugify(verdict.criterion)}--{slugify(scope)}--{_stamp(verdict.verified_at)}.json"
        path = root / "verifications" / name
        atomic_write(path, json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
        return path

    if kind == "screened":
        records.parse_screened(raw)
        path = root / "screened" / f"{slugify(agent)}.jsonl"
        with file_lock(path.with_suffix(".lock")):
            existing = path.read_text(encoding="utf-8") if path.is_file() else ""
            atomic_write(path, existing + json.dumps(raw, ensure_ascii=False) + "\n")
        return path

    search = records.parse_search(raw)
    name = f"{slugify(search.site)}-{_stamp(search.run_at)}.json"
    path = root / "searches" / name
    atomic_write(path, json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
    return path
