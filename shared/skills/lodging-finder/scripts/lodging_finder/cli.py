"""Command-line interface for the lodging-finder engine."""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from lodging_finder import doctor
from lodging_finder.check import check_project
from lodging_finder.climate import run_climate
from lodging_finder.elevation import run_elevation
from lodging_finder.geocode import geocode_listing
from lodging_finder.merge import Property, group_listings, merge_group, stop_words_for
from lodging_finder.nearby import run_nearby
from lodging_finder.net import Fetcher, NetError
from lodging_finder.patch import add_patch, load_listings
from lodging_finder.project import SPEC_NAME, init_project
from lodging_finder.records import Location, RecordError
from lodging_finder.spec import Spec, SpecError, load_spec


def format_spec_summary(spec: Spec) -> str:
    """Summarize a spec the way the read-back needs it.

    Parameters
    ----------
    spec : Spec
        A validated spec.

    Returns
    -------
    str
        Multi-line summary of dates, party, budget bands, and tags.
    """
    trip, budget = spec.trip, spec.budget
    bands = budget.bands()
    proposal = spec.propose_tags()
    lines = [
        f"Trip: {trip.name}, {trip.arrival} to {trip.departure} ({trip.nights} nights, "
        f"arriving {trip.arrival_weekday})",
        f"Party: {spec.party.adults} adults, {spec.party.children} children, "
        f"{spec.party.infants} infants, in {len(spec.party.groups)} groups",
        f"Limit: {budget.total_limit:,.0f} {budget.currency} for the stay; green to "
        f"{bands.green:,.0f}, yellow to {bands.yellow:,.0f}, orange to {bands.orange:,.0f}",
        "Factors on: " + ", ".join(name for name, factor in spec.factors.items() if factor.enabled),
        "Tags: " + ", ".join(spec.tags),
    ]
    if spec.display.tags is None and proposal.overflow:
        lines.append("Qualifying but not proposed: " + ", ".join(proposal.overflow))
    placeholders = [rule.id for rule in budget.taxes if rule.placeholder]
    if placeholders:
        lines.append("Placeholder tax rates to replace: " + ", ".join(placeholders))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser with one subcommand per engine command.

    Returns
    -------
    argparse.ArgumentParser
        Parser for ``lodging.py``.
    """
    parser = argparse.ArgumentParser(prog="lodging.py", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="create an empty trip project folder")
    init.add_argument("folder", type=Path)

    commands.add_parser("doctor", help="check the Python environment")

    check = commands.add_parser("check-spec", help="validate a trip spec and summarize it")
    check.add_argument("path", type=Path, help="a trip.yaml file or a trip project folder")

    records = commands.add_parser("check-records", help="validate every record in a trip folder")
    records.add_argument("folder", type=Path)

    patch = commands.add_parser("patch", help="correct a listing record without editing JSON")
    patch.add_argument("folder", type=Path)
    patch.add_argument("slug")
    patch.add_argument(
        "--set",
        dest="changes",
        action="append",
        default=[],
        metavar="FIELD=JSON",
        help="field to replace; the value is JSON, or plain text when it is not valid JSON",
    )
    patch.add_argument("--unset", action="append", default=[], metavar="FIELD")
    patch.add_argument("--reason", required=True)
    patch.add_argument("--by", default="")

    geocode = commands.add_parser("geocode", help="locate listings that have no coordinates")
    geocode.add_argument("folder", type=Path)

    nearby = commands.add_parser("nearby", help="measure food, groceries, and spec features")
    nearby.add_argument("folder", type=Path)
    nearby.add_argument("--refresh", action="store_true", help="measure every listing again")
    nearby.add_argument("--only", nargs="*", default=[], metavar="SLUG")

    elevation = commands.add_parser("elevation", help="look up each listing's elevation")
    elevation.add_argument("folder", type=Path)
    elevation.add_argument("--refresh", action="store_true")

    climate = commands.add_parser("climate", help="read the trip window's weather history")
    climate.add_argument("folder", type=Path)
    return parser


def new_fetcher() -> Fetcher:
    """Return the fetcher the network commands use; tests replace this."""
    return Fetcher()


def _location_value(location: Location) -> dict[str, object]:
    return {
        "lat": location.lat,
        "lng": location.lng,
        "precision": location.precision,
        "source": location.source,
    }


def _parse_assignment(text: str) -> tuple[str, object]:
    field, separator, raw = text.partition("=")
    if not separator or not field:
        raise ValueError(f"expected FIELD=VALUE, found {text!r}")
    try:
        return field, json.loads(raw)
    except json.JSONDecodeError:
        return field, raw


def main(argv: Sequence[str] | None = None) -> int:
    """Run one engine command.

    Parameters
    ----------
    argv : sequence of str, optional
        Arguments after the program name. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    int
        Process exit status.
    """
    args = build_parser().parse_args(argv)

    # Dispatch to the chosen command
    if args.command == "doctor":
        checks = doctor.run_checks()
        print(doctor.format_report(checks))
        return doctor.exit_code(checks)

    if args.command == "check-spec":
        path = args.path.expanduser()
        spec_file = path / SPEC_NAME if path.is_dir() else path
        try:
            spec = load_spec(spec_file)
        except (OSError, SpecError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        print(format_spec_summary(spec))
        return 0

    if args.command == "check-records":
        report = check_project(args.folder.expanduser())
        counts = ", ".join(f"{count} {name}" for name, count in report.counts.items())
        print(f"Checked {counts}")
        for problem in report.problems:
            print(f"  {problem}", file=sys.stderr)
        return 0 if report.ok else 1

    if args.command == "patch":
        try:
            changes = dict(_parse_assignment(item) for item in args.changes)
            add_patch(
                args.folder.expanduser(),
                args.slug,
                changes=changes,
                unset=args.unset,
                reason=args.reason,
                by=args.by,
            )
        except (OSError, ValueError, RecordError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        print(f"Patched {args.slug}")
        return 0

    if args.command == "geocode":
        return _geocode(args.folder.expanduser())

    if args.command == "nearby":
        return _nearby(args.folder.expanduser(), args.refresh, args.only)

    if args.command == "elevation":
        return _elevation(args.folder.expanduser(), args.refresh)

    if args.command == "climate":
        return _climate(args.folder.expanduser())

    try:
        project = init_project(args.folder.expanduser())
    except FileExistsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"Created {project.root}")
    return 0


def _geocode(root: Path) -> int:
    """Geocode every listing without coordinates and patch the result in."""
    try:
        spec = load_spec(root / SPEC_NAME)
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    listings, problems = load_listings(root)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    fetcher = new_fetcher()
    done = missed = 0
    for listing in listings:
        if listing.location is not None:
            continue
        try:
            result = geocode_listing(listing, fetcher, spec.trip.country)
        except NetError as err:
            print(f"error: {err}", file=sys.stderr)
            return 1
        found = result.location
        if found is None:
            print(f"  {listing.slug}: {result.note}", file=sys.stderr)
            missed += 1
            continue
        add_patch(
            root,
            listing.slug,
            changes={"location": _location_value(found)},
            reason=result.note,
            by="lodging.py geocode",
        )
        done += 1
    print(f"Located {done} listings, {missed} not found")
    return 0 if not problems else 1


def _nearby(root: Path, refresh: bool, only: list[str]) -> int:
    """Measure listings and store the results."""
    try:
        spec = load_spec(root / SPEC_NAME)
    except (OSError, SpecError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    listings, problems = load_listings(root)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    properties = [merge_group(group) for group in group_listings(listings, stop_words_for(spec))]
    try:
        report = run_nearby(root, spec, properties, new_fetcher(), refresh=refresh, only=only)
    except NetError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(
        f"Measured {len(report.scored)}, kept {len(report.kept)}, "
        f"no location for {len(report.unlocated)}"
    )
    for slug in report.unlocated:
        print(f"  {slug}: no coordinates; run geocode or add a location", file=sys.stderr)
    return 0


def _load_properties(root: Path) -> tuple[Spec, list[Property]]:
    spec = load_spec(root / SPEC_NAME)
    listings, problems = load_listings(root)
    for problem in problems:
        print(f"  {problem}", file=sys.stderr)
    groups = group_listings(listings, stop_words_for(spec))
    return spec, [merge_group(group) for group in groups]


def _elevation(root: Path, refresh: bool) -> int:
    """Look up elevation for located properties."""
    try:
        _, properties = _load_properties(root)
        done = run_elevation(root, properties, new_fetcher(), refresh=refresh)
    except (OSError, SpecError, NetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"Looked up elevation for {len(done)} listings")
    return 0


def _climate(root: Path) -> int:
    """Read weather history for located properties and rate it."""
    try:
        spec, properties = _load_properties(root)
        done = run_climate(root, spec, properties, new_fetcher())
    except (OSError, SpecError, NetError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if not spec.factors["weather"].enabled:
        print("Weather is off in the spec; nothing to do")
    else:
        print(f"Rated weather for {len(done)} listings")
    return 0
