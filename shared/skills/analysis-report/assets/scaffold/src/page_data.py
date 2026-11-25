"""Write and read the analysis results and provenance records the page is built from.

Each analysis step writes one JSON record to ``results/<name>.json`` with
sorted keys and a trailing newline, so a rerun with the same seed reproduces
the file byte for byte. NaN and infinity are rejected because JSON has no form
for them. Step 00 writes ``data/<table>.provenance.json`` beside each table it
imports.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
RESULTS_DIR = REPO / "results"
DATA_DIR = REPO / "data"


def write_result(name: str, record: dict[str, Any], results_dir: Path = RESULTS_DIR) -> Path:
    """Write one analysis record as JSON under the results directory.

    Parameters
    ----------
    name : str
        File stem, such as ``calibration``.
    record : dict
        JSON-serializable record with no NaN or infinite values.
    results_dir : path-like, optional
        Directory to write into. Defaults to ``results``.

    Returns
    -------
    pathlib.Path
        The file written.

    Raises
    ------
    ValueError
        If the record contains NaN or an infinite value.
    """
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"{name}.json"
    text = json.dumps(record, indent=2, sort_keys=True, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def read_result(name: str, results_dir: Path = RESULTS_DIR) -> dict[str, Any]:
    """Read one analysis record written by ``write_result``."""
    return json.loads((results_dir / f"{name}.json").read_text(encoding="utf-8"))


def read_provenance(data_dir: Path = DATA_DIR) -> dict[str, dict[str, Any]]:
    """Return each provenance record under the data directory, keyed by table stem.

    A page with no upstream repository has no records, so the mapping is empty.
    """
    suffix = ".provenance.json"
    return {
        path.name.removesuffix(suffix): json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(data_dir.glob(f"*{suffix}"))
    }


def round_floats(value: Any, digits: int) -> Any:
    """Round every float in a JSON-shaped value to a count of significant digits.

    The build rounds results once, where they enter the page, so noise in the
    last bits of a float does not change the page.

    Parameters
    ----------
    value : any
        A JSON-shaped value: a dict, list, float, or another scalar.
    digits : int
        Count of significant digits.

    Returns
    -------
    any
        The same shape with each float rounded; other values are unchanged.

    Examples
    --------
    >>> round_floats({"rho": 0.26161937, "n": 260}, 3)
    {'rho': 0.262, 'n': 260}
    """
    if isinstance(value, float):
        return float(f"{value:.{digits}g}")
    if isinstance(value, dict):
        return {key: round_floats(item, digits) for key, item in value.items()}
    if isinstance(value, list):
        return [round_floats(item, digits) for item in value]
    return value
