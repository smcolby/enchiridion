"""Command-line entry point for the lodging-finder skill.

Run as ``python <skill-dir>/scripts/lodging.py <command>``. The script puts its
own folder on the import path, so it also works under ``python -I``.
"""

import sys
from pathlib import Path


def _run() -> int:
    """Import the package from this folder and run its command line."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from lodging_finder.cli import main

    return main()


if __name__ == "__main__":
    raise SystemExit(_run())
