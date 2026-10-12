"""Command-line interface for the lodging-finder engine."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from lodging_finder import doctor
from lodging_finder.project import SPEC_NAME, init_project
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
    return parser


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

    try:
        project = init_project(args.folder.expanduser())
    except FileExistsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"Created {project.root}")
    return 0
