"""Simulate a toy per-entity metric so the scaffold page builds; replace this step.

Writes results/example.json: for each entity, the observation count n, the metric
m (the mean of n simulated values), the spread of those values, and the
z-score of m against a reference value with whether it falls inside the
reference range. Sections 2 to 5 of the starter page read it. The draw is
seeded, so a rerun reproduces the file.
"""

from __future__ import annotations

import math
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import page_data

SEED = 7
REFERENCE_VALUE = 0.4
REFERENCE_RANGE = (-1.96, 1.96)
SPREAD = 0.2

# Observation count and true metric of each toy entity
ENTITIES = {"alpha": (100, 0.42), "beta": (80, 0.33)}


def main() -> None:
    """Draw the toy values, summarize each entity, and write the record."""
    rng = random.Random(SEED)
    summaries = {}
    for key, (n, true_metric) in ENTITIES.items():
        values = [rng.gauss(true_metric, SPREAD) for _ in range(n)]

        # Compare the entity's mean with the reference value in standard errors
        m = statistics.fmean(values)
        sd = statistics.stdev(values)
        z = (m - REFERENCE_VALUE) / (sd / math.sqrt(n))
        summaries[key] = {
            "n": n,
            "m": m,
            "sd": sd,
            "z": z,
            "inside": REFERENCE_RANGE[0] <= z <= REFERENCE_RANGE[1],
        }
    record = {
        "seed": SEED,
        "reference_value": REFERENCE_VALUE,
        "range": list(REFERENCE_RANGE),
        "n_total": sum(s["n"] for s in summaries.values()),
        "entities": summaries,
    }
    path = page_data.write_result("example", record)
    print(f"Wrote {path.relative_to(page_data.REPO)}")


if __name__ == "__main__":
    main()
