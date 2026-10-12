"""Check that the Python environment can run the lodging-finder engine."""

import importlib.util
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass

MIN_PYTHON = (3, 11)
EXTRA_HINT = 'python -m pip install -e ".[lodging]"'


@dataclass(frozen=True)
class Check:
    """One environment check and its outcome.

    Attributes
    ----------
    name : str
        What was checked.
    ok : bool
        Whether the check passed.
    required : bool
        Whether a failure blocks the engine, as opposed to a missing optional feature.
    detail : str
        What to do about a failure, or what was found.
    """

    name: str
    ok: bool
    required: bool
    detail: str


def module_available(name: str) -> bool:
    """Return whether a top-level module can be imported.

    Parameters
    ----------
    name : str
        Top-level module name.

    Returns
    -------
    bool
        True when the import system can locate the module.
    """
    return importlib.util.find_spec(name) is not None


def run_checks(
    available: Callable[[str], bool] = module_available,
    version: tuple[int, int] | None = None,
    environ: Mapping[str, str] | None = None,
) -> list[Check]:
    """Run every environment check.

    Parameters
    ----------
    available : callable, optional
        Reports whether a module name can be imported. Defaults to the real import system.
    version : tuple of int, optional
        Interpreter ``(major, minor)``. Defaults to the running interpreter.
    environ : mapping, optional
        Environment variables. Defaults to ``os.environ``.

    Returns
    -------
    list of Check
        Required checks first, then optional ones.
    """
    major, minor = version or (sys.version_info.major, sys.version_info.minor)
    required_python = ".".join(str(part) for part in MIN_PYTHON)
    found_python = f"{major}.{minor}"

    # Build the required checks first so failures sort to the top of the report
    checks = [
        Check(
            "Python",
            (major, minor) >= MIN_PYTHON,
            True,
            f"{found_python} found"
            if (major, minor) >= MIN_PYTHON
            else f"{found_python} found, {required_python} or newer is required",
        ),
        Check(
            "PyYAML",
            available("yaml"),
            True,
            "found" if available("yaml") else "install with: python -m pip install pyyaml",
        ),
    ]

    # Report the optional extra per module so a partial install is visible
    for label, module, purpose in (
        ("Playwright", "playwright", "browser rendering and the visible browser pass"),
        ("Pillow", "PIL", "photo resizing"),
    ):
        found = available(module)
        detail = f"found ({purpose})" if found else f"missing, {purpose} unavailable; {EXTRA_HINT}"
        checks.append(Check(label, found, False, detail))

    # Map services ask for a user agent that names the tool and a contact
    env = os.environ if environ is None else environ
    contact = env.get("LODGING_FINDER_CONTACT", "").strip()
    checks.append(
        Check(
            "Contact",
            bool(contact),
            False,
            f"found ({contact})"
            if contact
            else "missing; set LODGING_FINDER_CONTACT to an email or URL for the user agent",
        )
    )
    return checks


def format_report(checks: list[Check]) -> str:
    """Render checks as one line each.

    Parameters
    ----------
    checks : list of Check
        Results from `run_checks`.

    Returns
    -------
    str
        Report text with an ``ok``, ``FAIL`` or ``skip`` marker per check.
    """
    lines = []
    for check in checks:
        marker = "ok" if check.ok else ("FAIL" if check.required else "skip")
        lines.append(f"{marker:<5}{check.name}: {check.detail}")
    return "\n".join(lines)


def exit_code(checks: list[Check]) -> int:
    """Return 1 when any required check failed, otherwise 0.

    Parameters
    ----------
    checks : list of Check
        Results from `run_checks`.

    Returns
    -------
    int
        Process exit status.
    """
    return int(any(check.required and not check.ok for check in checks))
