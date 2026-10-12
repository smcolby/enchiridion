"""Validate every record in a trip project."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from lodging_finder import records
from lodging_finder.merge import duplicate_groups, merge_group
from lodging_finder.patch import load_listings
from lodging_finder.project import SPEC_NAME
from lodging_finder.spec import Spec, SpecError, load_spec


@dataclass
class CheckReport:
    """Counts of checked files and the problems found."""

    counts: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Whether every record passed."""
        return not self.problems


def _check_json_files(
    report: CheckReport, root: Path, folder: str, parse, spec: Spec | None = None
) -> None:
    count = 0
    for path in sorted((root / folder).glob("*.json")):
        count += 1
        try:
            value = records.read_json(path)
            items = value if isinstance(value, list) else [value]
            for index, item in enumerate(items):
                parsed = parse(
                    item, f"{path.name}[{index}]" if isinstance(value, list) else path.name
                )
                if spec is not None and isinstance(parsed, records.Verdict):
                    ids = {criterion.id for criterion in spec.criteria}
                    if parsed.criterion not in ids:
                        report.problems.append(
                            f"{path.name}: criterion {parsed.criterion!r} is not in the spec"
                        )
        except records.RecordError as err:
            report.problems.extend(err.problems)
    report.counts[folder] = count


def check_project(root: Path) -> CheckReport:
    """Validate listings, patches, verdicts, measurements, screened, and searches.

    Parameters
    ----------
    root : path-like
        Trip project folder.

    Returns
    -------
    CheckReport
        File counts per folder and every problem found. When ``trip.yaml``
        exists, graded fields and verdicts are also checked against it.
    """
    report = CheckReport()
    spec: Spec | None = None
    spec_file = root / SPEC_NAME
    if spec_file.is_file():
        try:
            spec = load_spec(spec_file)
        except SpecError as err:
            report.problems.extend(f"{SPEC_NAME}: {item}" for item in err.problems)

    listings, problems = load_listings(root)
    report.counts["records"] = len(list((root / "records").glob("*.json")))
    report.problems.extend(problems)

    # After corrections, listings that now share a URL or platform id are one property
    singles = [merge_group([listing]) for listing in listings]
    for cluster in duplicate_groups(singles):
        report.notes.append("same property listed more than once: " + ", ".join(cluster))
    if spec is not None:
        for listing in listings:
            report.problems.extend(
                f"{listing.slug}: {item}"
                for item in records.check_listing_against_spec(listing, spec)
            )

    _check_json_files(report, root, "verifications", records.parse_verdict, spec)
    _check_json_files(report, root, "measurements", records.parse_measurement)
    _check_json_files(report, root, "searches", records.parse_search)

    # Parse each screened line on its own so one bad line names its position
    screened = 0
    for path in sorted((root / "screened").glob("*.jsonl")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            screened += 1
            where = f"{path.name}:{number}"
            try:
                records.parse_screened(json.loads(line), where)
            except json.JSONDecodeError as err:
                report.problems.append(f"{where}: not valid JSON ({err})")
            except records.RecordError as err:
                report.problems.extend(err.problems)
    report.counts["screened"] = screened
    return report
