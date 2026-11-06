#!/usr/bin/env python3
"""Install or repair live wiring declared by the harness registry."""

import argparse
import subprocess
import sys
from pathlib import Path

from . import registry
from .diagnostics import Status
from .live import (
    HarnessWiring,
    collect_harness_wiring,
    reconcile_generated,
    reconcile_symlink,
)
from .registry import REPO, render_template

WIRING = collect_harness_wiring(registry.harnesses(), REPO, registry.expand)


def link(src: Path, dst: Path) -> None:
    """Create or repair a symlink dst -> src, idempotently."""
    result, changed = reconcile_symlink(src, dst)
    if result.status is Status.ERROR:
        print(f"  ERROR {dst}: {result.summary}; resolve manually")
        return
    action = "link" if changed else "ok"
    print(f"  {action:<4} {dst} → {src}")


def generate(src: Path, dst: Path) -> None:
    """Render a template to dst, writing only if the content changed."""
    result, changed = reconcile_generated(src, dst, render_template)
    if result.status is Status.ERROR:
        print(f"  ERROR {dst}: {result.summary}; resolve manually")
        return
    action = "gen" if changed else "ok"
    print(f"  {action:<4} {dst}")


def wire_harness(wiring: HarnessWiring) -> None:
    """Wire one harness's declared symlinks and generated files."""
    if not wiring.is_installed:
        print(f"  SKIP {wiring.name}: {wiring.root} not found")
        return
    print(f"Wiring {wiring.name}...")
    for source, target in wiring.symlinks:
        link(source, target)
    for source, target in wiring.generated:
        generate(source, target)


def ensure_vendors() -> None:
    """Initialize vendored submodules that have no checkout yet."""
    for vendor, config in registry.vendors().items():
        path = REPO / config["path"]
        if path.is_dir() and any(path.iterdir()):
            continue
        print(f"  init vendor '{vendor}' at {config['path']}")
        subprocess.run(
            ["git", "submodule", "update", "--init", "--", config["path"]],
            cwd=REPO,
            check=True,
        )


def wire_skill(skill: str, sources: dict[str, Path]) -> None:
    """Symlink one shared or vendored skill into every installed harness's skill directory."""
    src = sources.get(skill)
    if src is None or not src.is_dir():
        print(f"  WARN skill '{skill}' has no source directory. Skipping")
        return
    for wiring in WIRING.values():
        if wiring.skill_dir is None or not wiring.is_installed:
            continue
        link(src, wiring.skill_dir / skill)
    print(f"  skill '{skill}' wired")


def _skill_sources() -> dict[str, Path]:
    """Resolve skill sources or exit with the collision message."""
    try:
        return registry.skill_sources()
    except ValueError as error:
        sys.exit(f"Cannot wire skills: {error}")


def wire_only(target: str) -> None:
    """Re-wire the single registry entry whose live path matches target."""
    selected = Path(target).expanduser().absolute()
    for wiring in WIRING.values():
        for source, live_path in wiring.symlinks:
            if live_path == selected:
                link(source, selected)
                return
        for source, live_path in wiring.generated:
            if live_path == selected:
                generate(source, selected)
                return
    sys.exit(f"No registry entry has live path {selected}")


def main() -> None:
    """Wire all harnesses and registered skills."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", metavar="PATH", help="re-wire a single live file")
    parser.add_argument(
        "--skill", metavar="NAME", help="wire one shared or vendored skill into all harnesses"
    )
    args = parser.parse_args()

    if args.skill:
        ensure_vendors()
        wire_skill(args.skill, _skill_sources())
        return
    if args.only:
        wire_only(args.only)
        return

    print("=== enchiridion bootstrap ===")
    print(f"Repo: {REPO}\n")

    for wiring in WIRING.values():
        wire_harness(wiring)
        print()

    ensure_vendors()
    sources = _skill_sources()
    for skill in sources:
        wire_skill(skill, sources)
    print()

    print("=== Manual steps required ===")
    print("  1. Update the loki gateway baseUrl in shared/models/loki.json")
    print("  2. Create ~/.pi/agent/auth.json with API keys (never committed)")
    print()
    print("Run 'python -m enchiridion verify' to confirm congruence.")


if __name__ == "__main__":
    main()
