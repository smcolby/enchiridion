"""Command-line interface for the lodging-finder engine."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from lodging_finder import doctor

PROJECT_DIRS = ("records", "patches", "screened", "searches", "queue", "site", "scripts")
NOTES_STUB = "# Regional notes\n"


def init_project(target: Path) -> Path:
    """Create an empty trip project folder.

    Parameters
    ----------
    target : path-like
        Folder to create. It may exist only when it is empty.

    Returns
    -------
    Path
        The project folder.

    Raises
    ------
    FileExistsError
        If the folder already holds files.
    """
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"{target} is not empty")

    # Lay out the working folders and the regional notes file
    for name in PROJECT_DIRS:
        (target / name).mkdir(parents=True, exist_ok=True)
    (target / "regional-notes.md").write_text(NOTES_STUB)
    return target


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

    try:
        project = init_project(args.folder.expanduser())
    except FileExistsError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"Created {project}")
    return 0
