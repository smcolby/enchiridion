"""Tests for pi-subagents wiring, package config, and rendered agent frontmatter."""

import json
from pathlib import Path

import pytest

from enchiridion import registry
from enchiridion.frontmatter import FRONTMATTER_RE, load_frontmatter

REPO = registry.REPO
PI_SETTINGS_JSON = REPO / "harnesses/pi/settings.json"
PI_AGENTS_DIR = REPO / "harnesses/pi/agents"
SHARED_AGENTS_DIR = REPO / "shared/agents"


def _agent_paths() -> list[Path]:
    return sorted(PI_AGENTS_DIR.glob("*.md"))


def test_pi_registry_wires_agents_directory_symlink() -> None:
    symlinks = registry.harnesses()["pi"]["symlinks"]

    assert ["harnesses/pi/agents", "~/.pi/agent/agents"] in symlinks
    assert PI_AGENTS_DIR.is_dir()


def test_pi_settings_registers_pi_subagents_package_prompts_and_rtk() -> None:
    settings = json.loads(PI_SETTINGS_JSON.read_text())

    assert "npm:pi-subagents" in settings["packages"]
    assert "__REPO__/harnesses/pi/agents" in settings["prompts"]
    assert "./extensions/rtk.ts" in settings["subagents"]["defaultSubagentOnlyExtensions"]
    assert (REPO / "harnesses/pi/extensions/rtk.ts").is_file()


def test_pi_rendered_agents_match_canonical_agent_count() -> None:
    canonical_stems = sorted(p.stem for p in SHARED_AGENTS_DIR.glob("*.md"))
    rendered_stems = sorted(p.stem for p in _agent_paths())

    assert rendered_stems == canonical_stems


@pytest.mark.parametrize("agent_path", _agent_paths(), ids=lambda p: p.name)
def test_pi_agent_frontmatter_satisfies_pi_subagents_contract(agent_path: Path) -> None:
    text = agent_path.read_text()
    match = FRONTMATTER_RE.match(text)

    assert match is not None, f"{agent_path.name}: missing YAML frontmatter"
    frontmatter, error = load_frontmatter(match.group(1))
    assert error is None, f"{agent_path.name}: {error}"
    assert isinstance(frontmatter, dict)
    name = frontmatter.get("name")
    description = frontmatter.get("description")
    assert isinstance(name, str)
    assert name.strip()
    assert isinstance(description, str)
    assert description.strip()
    assert frontmatter.get("inheritProjectContext") is True
    assert frontmatter.get("inheritGlobalContext") is True
    assert frontmatter.get("inheritSkills") is True
    assert "model" not in frontmatter
