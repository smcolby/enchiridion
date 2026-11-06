"""Tests for vendored skill discovery and skill link-name resolution."""

from pathlib import Path

import pytest

from enchiridion.registry import VendoredSkill, discover_vendored_skills, resolve_skill_sources

CONFIG = {"upstream": {"path": "vendor/upstream", "skills_glob": "skills/*", "exclude": []}}


def _write_skill(repo: Path, directory: str, frontmatter: str) -> Path:
    """Create one vendored SKILL.md under the fake upstream checkout."""
    skill_dir = repo / "vendor/upstream/skills" / directory
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n\n# Body\n")
    return skill_dir


def test_discovery_uses_frontmatter_name_for_link(tmp_path: Path) -> None:
    source = _write_skill(tmp_path, "uniprot_database", "name: uniprot-database\ndescription: d")

    found = discover_vendored_skills(CONFIG, tmp_path)

    assert found == [VendoredSkill("uniprot-database", source, "upstream", "d")]


def test_discovery_skips_excluded_names(tmp_path: Path) -> None:
    _write_skill(tmp_path, "kept_skill", "name: kept-skill\ndescription: d")
    _write_skill(tmp_path, "dropped_skill", "name: dropped-skill\ndescription: d")
    config = {"upstream": {**CONFIG["upstream"], "exclude": ["dropped-skill"]}}

    found = discover_vendored_skills(config, tmp_path)

    assert [skill.name for skill in found] == ["kept-skill"]


def test_discovery_of_uninitialized_submodule_is_empty(tmp_path: Path) -> None:
    (tmp_path / "vendor/upstream").mkdir(parents=True)

    assert discover_vendored_skills(CONFIG, tmp_path) == []


def test_discovery_rejects_skill_without_name(tmp_path: Path) -> None:
    _write_skill(tmp_path, "anonymous", "description: d")

    with pytest.raises(ValueError, match="has no name"):
        discover_vendored_skills(CONFIG, tmp_path)


def test_skill_sources_map_vendored_link_to_upstream_directory(tmp_path: Path) -> None:
    source = tmp_path / "vendor/upstream/skills/pdb_database"
    vendored = [VendoredSkill("pdb-database", source, "upstream", "d")]

    sources = resolve_skill_sources(["rules"], vendored, tmp_path)

    assert sources == {"rules": tmp_path / "shared/skills/rules", "pdb-database": source}


def test_skill_sources_reject_vendored_collision_with_shared(tmp_path: Path) -> None:
    vendored = [VendoredSkill("rules", tmp_path / "vendor/x", "upstream", "d")]

    with pytest.raises(ValueError, match="collides"):
        resolve_skill_sources(["rules"], vendored, tmp_path)
