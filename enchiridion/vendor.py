#!/usr/bin/env python3
"""Report and update vendored skill collections pinned as git submodules."""

import argparse
import subprocess
import sys
from enum import StrEnum
from pathlib import Path

from . import registry

REPO = registry.REPO


class PinState(StrEnum):
    """Classify a submodule checkout against the commit the catalog records."""

    PINNED = "pinned"
    UNINITIALIZED = "uninitialized"
    MODIFIED = "checkout differs from recorded commit"
    CONFLICT = "merge conflict"


def _git(cwd: Path, *arguments: str) -> str:
    """Run one git command and return its stripped standard output."""
    result = subprocess.run(
        ["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def pin_state(repo: Path, path: str) -> PinState:
    """Return how a submodule checkout compares with the recorded gitlink.

    Parameters
    ----------
    repo : pathlib.Path
        Superproject checkout root.
    path : str
        Submodule path relative to ``repo``.

    Returns
    -------
    PinState
        State decoded from the ``git submodule status`` prefix character.
    """
    line = subprocess.run(
        ["git", "submodule", "status", "--", path],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    prefixes = {"-": PinState.UNINITIALIZED, "+": PinState.MODIFIED, "U": PinState.CONFLICT}
    return prefixes.get(line[:1], PinState.PINNED)


def current_ref(checkout: Path) -> str:
    """Return the exact tag at HEAD, or the abbreviated commit when untagged."""
    try:
        return _git(checkout, "describe", "--tags", "--exact-match", "HEAD")
    except subprocess.CalledProcessError:
        return _git(checkout, "rev-parse", "--short", "HEAD")


def latest_remote_tag(checkout: Path) -> str | None:
    """Return the highest version tag published by the checkout's origin."""
    listing = _git(checkout, "ls-remote", "--tags", "--refs", "--sort=-v:refname", "origin")
    newest = next(iter(listing.splitlines()), None)
    return None if newest is None else newest.split("refs/tags/", 1)[1]


def checkout_ref(checkout: Path, ref: str | None = None) -> tuple[str, str]:
    """Fetch upstream tags and move the checkout to a release.

    Parameters
    ----------
    checkout : pathlib.Path
        Submodule working tree.
    ref : str, optional
        Tag or commit to check out. Defaults to the highest version tag.

    Returns
    -------
    tuple of (str, str)
        Commit before and after the move.

    Raises
    ------
    ValueError
        Raised when no ref is given and upstream publishes no tags.
    """
    _git(checkout, "fetch", "--quiet", "--tags", "origin")
    target = ref or next(iter(_git(checkout, "tag", "--sort=-v:refname").splitlines()), None)
    if target is None:
        raise ValueError(f"{checkout}: upstream publishes no tags; pass --ref")
    before = _git(checkout, "rev-parse", "HEAD")
    _git(checkout, "checkout", "--quiet", target)
    return before, _git(checkout, "rev-parse", "HEAD")


def _vendor_config(vendor: str) -> dict:
    """Return one vendor table or exit listing the declared vendors."""
    configs = registry.vendors()
    if vendor not in configs:
        sys.exit(f"Unknown vendor '{vendor}'; declared: {', '.join(sorted(configs)) or 'none'}")
    return configs[vendor]


def _skill_names(vendor: str, config: dict) -> set[str]:
    """Return the wired skill names one vendor currently provides."""
    return {skill.name for skill in registry.discover_vendored_skills({vendor: config}, REPO)}


def status() -> int:
    """Print each vendor's pin, checkout state, and newest upstream tag."""
    configs = registry.vendors()
    if not configs:
        print("No vendors declared in tools/harnesses.toml")
        return 0
    problems = 0
    for vendor, config in configs.items():
        checkout = REPO / config["path"]
        state = pin_state(REPO, config["path"])
        print(f"{vendor}  ({config['path']})")
        print(f"  state    {state}")
        problems += state is not PinState.PINNED
        if state is PinState.UNINITIALIZED:
            continue

        # Compare the pinned release with upstream without changing the checkout
        pinned = current_ref(checkout)
        print(f"  pinned   {pinned}")
        try:
            latest = latest_remote_tag(checkout)
        except subprocess.CalledProcessError:
            print("  latest   unreachable")
            continue
        if latest is None or latest == pinned:
            print(f"  latest   {latest or 'no tags'}")
            continue
        print(f"  latest   {latest}  (run: python -m enchiridion vendor update {vendor})")
    return 1 if problems else 0


def update(vendor: str, ref: str | None) -> int:
    """Move one vendor to a release and print what changed for review."""
    config = _vendor_config(vendor)
    checkout = REPO / config["path"]
    if pin_state(REPO, config["path"]) is PinState.UNINITIALIZED:
        _git(REPO, "submodule", "update", "--init", "--", config["path"])

    # Move the checkout and compare the skill inventory across the move
    names_before = _skill_names(vendor, config)
    try:
        before, after = checkout_ref(checkout, ref)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    if before == after:
        print(f"{vendor} already at {current_ref(checkout)}")
        return 0
    names_after = _skill_names(vendor, config)

    # Print the upstream history and per-file changes for review
    print(f"{vendor}: {before[:12]} -> {current_ref(checkout)}\n")
    print(_git(checkout, "log", "--oneline", f"{before}..{after}"))
    print()
    print(_git(checkout, "diff", "--stat", before, after))
    for label, names in (
        ("added", names_after - names_before),
        ("removed", names_before - names_after),
    ):
        if names:
            print(f"\nSkills {label}: {', '.join(sorted(names))}")

    print("\nNext steps:")
    print(f"  review: git -C {config['path']} diff {before[:12]} HEAD")
    print("  wire:   python -m enchiridion bootstrap")
    if names_before - names_after:
        print("  unlink removed skills from each harness skill directory")
    print(f"  commit: git add {config['path']} && git commit")
    return 0


def main() -> int:
    """Dispatch vendor status and update operations."""
    parser = argparse.ArgumentParser(description=__doc__)
    operations = parser.add_subparsers(dest="operation", required=True)
    operations.add_parser("status", help="show pinned and newest upstream releases")
    update_parser = operations.add_parser("update", help="move one vendor to a newer release")
    update_parser.add_argument("vendor", help="vendor table name in tools/harnesses.toml")
    update_parser.add_argument("--ref", help="tag or commit to pin (default: newest tag)")
    args = parser.parse_args()

    if args.operation == "status":
        return status()
    return update(args.vendor, args.ref)


if __name__ == "__main__":
    sys.exit(main())
