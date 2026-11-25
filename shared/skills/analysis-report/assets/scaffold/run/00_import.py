"""Export the per-entity table this page needs from an upstream checkout.

The expensive work behind the page (training, sweeps) lives in an upstream
repository. This step reads the upstream's output table, selects the columns the
page needs, and writes them to data/entities.csv, sorted by key, with a
provenance record beside it: the source repository, its commit and dirty
flag, a SHA-256 of each input file, and the row count. The table and the record
are committed, so the later steps need no upstream checkout.

Adapt SOURCE_TABLE, COLUMNS, and KEY to the upstream, or delete this step when
the page has no upstream repository. When reading the table needs upstream
code, run this step with the upstream's interpreter and import those modules
inside main(), so this file still imports in this repository's environment:

    ~/repos/upstream/.venv/bin/python run/00_import.py --source ~/repos/upstream
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
OUT_PATH = REPO / "data" / "entities.csv"
PROVENANCE_PATH = OUT_PATH.with_suffix(".provenance.json")

# The upstream table, relative to the upstream root, and the columns the page reads
SOURCE_TABLE = Path("results/per_entity.csv")
COLUMNS: tuple[str, ...] = ("entity", "n", "metric")
KEY = "entity"


def _sha256(path: Path) -> str:
    """Return the hex SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git(source: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run a git command in the source checkout."""
    return subprocess.run(["git", *args], cwd=source, capture_output=True, text=True, check=False)


def _repository(source: Path) -> str:
    """Return the source's origin URL, or its directory name when it has no remote."""
    remote = _git(source, "remote", "get-url", "origin")
    return remote.stdout.strip() if remote.returncode == 0 else source.name


def export(source: Path, out_path: Path = OUT_PATH) -> dict[str, Any]:
    """Copy the page's columns from the upstream table and record where they came from.

    Parameters
    ----------
    source : path-like
        Root of the upstream git checkout.
    out_path : path-like, optional
        Table to write. Defaults to ``data/entities.csv``; the provenance record
        is written beside it.

    Returns
    -------
    dict
        The provenance record.

    Raises
    ------
    SystemExit
        If the source is not a git checkout or its table is missing a column.
    """
    head = _git(source, "rev-parse", "HEAD")
    if head.returncode != 0:
        raise SystemExit(f"{source}: not a git checkout")
    table = source / SOURCE_TABLE
    with table.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"{table}: missing columns {missing}")
        rows = sorted(({c: row[c] for c in COLUMNS} for row in reader), key=lambda r: r[KEY])

    # Write the table and a record of where it came from
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    dirty = _git(source, "status", "--porcelain", "--untracked-files=no").stdout.strip()
    provenance = {
        "source_repository": _repository(source),
        "source_commit": head.stdout.strip(),
        "source_dirty": bool(dirty),
        "inputs": {str(SOURCE_TABLE): _sha256(table)},
        "rows": len(rows),
        "sha256": _sha256(out_path),
    }
    record_path = out_path.with_suffix(".provenance.json")
    record_path.write_text(json.dumps(provenance, indent=2, sort_keys=True) + "\n", "utf-8")
    return provenance


def main(argv: list[str] | None = None) -> None:
    """Export the table from the checkout given on the command line."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--source", type=Path, required=True, help="upstream checkout")
    args = parser.parse_args(argv)
    provenance = export(args.source.expanduser().resolve())
    print(f"Wrote {provenance['rows']} rows to {OUT_PATH.relative_to(REPO)}")


if __name__ == "__main__":
    main()
