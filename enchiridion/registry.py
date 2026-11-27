#!/usr/bin/env python3
"""Load tools/harnesses.toml as the single source of harness topology.

Every command that needs harness wiring reads it through this module.
Placeholder substitution for generated files is defined once in
render_template(): bootstrap renders with it and doctor verifies against it,
so generator and verifier cannot disagree.
"""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .frontmatter import FRONTMATTER_RE, load_frontmatter
from .paths import discover_repo

REPO = discover_repo()
HOME = Path.home()
REGISTRY_PATH = REPO / "tools/harnesses.toml"


def load() -> dict:
    """Return the parsed registry TOML."""
    with REGISTRY_PATH.open("rb") as f:
        return tomllib.load(f)


def harnesses() -> dict[str, dict]:
    """Return the per-harness wiring table."""
    return load()["harnesses"]


def skills() -> list[str]:
    """Return shared skill names wired into every harness with a skill_dir."""
    return load().get("skills", [])


@dataclass(frozen=True)
class VendoredSkill:
    """Locate one upstream skill directory and the link name it deploys under."""

    name: str
    source: Path
    vendor: str
    description: str


def vendors() -> dict[str, dict]:
    """Return the vendored skill collection table."""
    return load().get("vendors", {})


def _skill_frontmatter(skill_file: Path) -> dict[str, Any]:
    """Parse a vendored SKILL.md frontmatter mapping or raise ValueError."""
    match = FRONTMATTER_RE.match(skill_file.read_text())
    if match is None:
        raise ValueError(f"{skill_file}: missing frontmatter")
    frontmatter, error = load_frontmatter(match.group(1))
    if frontmatter is None:
        raise ValueError(f"{skill_file}: {error}")
    return frontmatter


def discover_vendored_skills(
    configs: Mapping[str, Mapping[str, Any]], repo: Path
) -> list[VendoredSkill]:
    """Find vendored skills and key each by its frontmatter name.

    Upstream directory names need not match the frontmatter name, so the link
    name comes from frontmatter and the harness sees a matching pair.

    Parameters
    ----------
    configs : mapping
        Parsed ``[vendors.<name>]`` tables with ``path``, ``skills_glob``,
        and optional ``exclude`` keys.
    repo : pathlib.Path
        Checkout root that vendor paths are relative to.

    Returns
    -------
    list of VendoredSkill
        Skills sorted by vendor and directory, excluding listed names. An
        uninitialized submodule contributes no skills.

    Raises
    ------
    ValueError
        Raised when a vendored SKILL.md has no parseable frontmatter or no name.
    """
    found: list[VendoredSkill] = []
    for vendor, config in configs.items():
        root = repo / str(config["path"])
        excluded = set(config.get("exclude", []))
        for skill_file in sorted(root.glob(f"{config['skills_glob']}/SKILL.md")):
            frontmatter = _skill_frontmatter(skill_file)
            name = frontmatter.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError(f"{skill_file}: vendored skill has no name")
            if name in excluded:
                continue
            description = str(frontmatter.get("description") or "")
            found.append(VendoredSkill(name, skill_file.parent, vendor, description))
    return found


def vendored_skills() -> list[VendoredSkill]:
    """Return vendored skills declared by this checkout's registry."""
    return discover_vendored_skills(vendors(), REPO)


def resolve_skill_sources(
    shared: list[str], vendored: list[VendoredSkill], repo: Path
) -> dict[str, Path]:
    """Map every wired skill name to its source directory.

    Parameters
    ----------
    shared : list of str
        Registered shared skill names under ``shared/skills/``.
    vendored : list of VendoredSkill
        Discovered vendored skills.
    repo : pathlib.Path
        Checkout root.

    Returns
    -------
    dict of str to pathlib.Path
        Link name to source directory.

    Raises
    ------
    ValueError
        Raised when two skills would deploy under the same link name.
    """
    sources = {skill: repo / "shared/skills" / skill for skill in shared}
    for skill in vendored:
        if skill.name in sources:
            raise ValueError(
                f"vendored skill '{skill.name}' from {skill.vendor} collides with "
                f"{sources[skill.name]}; add it to the vendor's exclude list"
            )
        sources[skill.name] = skill.source
    return sources


def skill_sources() -> dict[str, Path]:
    """Return every shared and vendored skill this checkout wires."""
    return resolve_skill_sources(skills(), vendored_skills(), REPO)


def agent_configs() -> dict[str, dict]:
    """Return agent frontmatter rendering rules for harnesses that declare them."""
    return {h: conf["agents"] for h, conf in harnesses().items() if "agents" in conf}


def expand(p: str) -> Path:
    """Expand a registry path: '~/...' is home-relative, anything else repo-relative."""
    if p.startswith("~/"):
        return HOME / p[2:]
    return REPO / p


def render_template(src: Path) -> str:
    """Render a generated-file template, substituting machine-specific placeholders."""
    text = src.read_text()
    return text.replace("__REPO__", str(REPO)).replace("__HOME__", str(HOME))
