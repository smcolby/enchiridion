"""Command-line entry point for the raw-develop skill.

Run as ``python <skill-dir>/scripts/develop.py <command>``. The script puts its
own folder on the import path, so it also works under ``python -I``.
"""

import sys
from pathlib import Path


def _run() -> int:
    """Import the package from this folder and run its command line."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from raw_develop.cli import main

    return main()


if __name__ == "__main__":
    raise SystemExit(_run())
