"""Shared validation helpers for the spec and record loaders.

Each loader collects problems with dotted paths and raises once, so a file can
be fixed in a single pass.
"""

import datetime as dt
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
REQUIRED: Any = object()


class Problems:
    """Collect problems with their paths."""

    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, path: str, message: str) -> None:
        """Record one problem under its dotted path."""
        self.items.append(f"{path}: {message}")


def join(path: str, key: str | int) -> str:
    """Extend a dotted path with a key or a list index."""
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else key


def mapping(
    problems: Problems,
    value: Any,
    path: str,
    allowed: Sequence[str],
    required: Sequence[str] = (),
) -> dict[str, Any]:
    """Return a mapping, flagging unknown keys and missing required ones."""
    if value is None:
        value = {}
    if not isinstance(value, dict):
        problems.add(path, f"expected a mapping, found {type(value).__name__}")
        return {}
    for key in value:
        if key not in allowed:
            problems.add(join(path, str(key)), f"unknown key; allowed keys: {', '.join(allowed)}")
    for key in required:
        if key not in value or value[key] is None:
            problems.add(join(path, key), "required")
    return value


def sequence(problems: Problems, value: Any, path: str) -> list[Any]:
    """Return a list value, treating a missing one as empty and flagging other types."""
    if value is None:
        return []
    if not isinstance(value, list):
        problems.add(path, f"expected a list, found {type(value).__name__}")
        return []
    return value


def is_number(value: Any) -> bool:
    """Return whether a value is an int or float, excluding booleans."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def coerce_date(value: Any) -> dt.date | None:
    """Return a date from a date object or ISO string, else None."""
    if isinstance(value, dt.datetime):
        return None
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            return None
    return None


KINDS: dict[str, tuple[Callable[[Any], bool], str]] = {
    "str": (lambda v: isinstance(v, str) and v.strip() != "", "a non-empty string"),
    "int": (lambda v: isinstance(v, int) and not isinstance(v, bool), "a whole number"),
    "num": (is_number, "a number"),
    "bool": (lambda v: isinstance(v, bool), "true or false"),
    "date": (lambda v: coerce_date(v) is not None, "a date such as 2027-08-16"),
}


def read(
    problems: Problems,
    data: Mapping[str, Any],
    key: str,
    path: str,
    kind: str,
    default: Any = REQUIRED,
) -> Any:
    """Read one typed value, returning ``default`` when absent.

    A missing key with no default records a problem and returns None. ``kind``
    is one of ``str``, ``int``, ``num``, ``bool`` or ``date``.
    """
    where = join(path, key)
    value = data.get(key)
    if value is None:
        if default is REQUIRED:
            if key not in data:
                problems.add(where, "required")
            else:
                problems.add(where, "must not be empty")
            return None
        return default
    check, expected = KINDS[kind]
    if not check(value):
        problems.add(where, f"expected {expected}, found {value!r}")
        return default if default is not REQUIRED else None
    if kind == "date":
        return coerce_date(value)
    return value


def choice(
    problems: Problems,
    data: Mapping[str, Any],
    key: str,
    path: str,
    choices: Sequence[str],
    default: Any = REQUIRED,
) -> Any:
    """Read a string that must be one of ``choices``."""
    value = read(problems, data, key, path, "str", default)
    if value is not None and value is not default and value not in choices:
        problems.add(join(path, key), f"expected one of {', '.join(choices)}, found {value!r}")
        return default if default is not REQUIRED else None
    return value


def identifier(problems: Problems, value: Any, path: str) -> str:
    """Return a lowercase identifier or record a problem and return an empty string."""
    if not isinstance(value, str) or not ID_RE.match(value):
        problems.add(path, f"id must be lowercase letters, digits and underscores, found {value!r}")
        return ""
    return value
