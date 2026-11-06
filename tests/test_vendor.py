"""Tests for vendored submodule release pinning."""

import subprocess
from pathlib import Path

import pytest

from enchiridion import vendor


def _git(cwd: Path, *arguments: str) -> str:
    """Run git with a fixed identity so commits work on any machine."""
    result = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def tagged_clone(tmp_path: Path) -> Path:
    """Return a clone of an upstream whose tags sort differently as text and versions."""
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    _git(upstream, "init", "--quiet")
    for tag in ("v1.9.0", "v1.10.0", "v1.2.0"):
        (upstream / "VERSION").write_text(tag)
        _git(upstream, "add", "VERSION")
        _git(upstream, "commit", "--quiet", "-m", tag)
        _git(upstream, "tag", tag)
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "--quiet", str(upstream), str(clone))
    _git(clone, "checkout", "--quiet", "v1.2.0")
    return clone


def test_checkout_ref_defaults_to_highest_version_tag(tagged_clone: Path) -> None:
    before, after = vendor.checkout_ref(tagged_clone)

    assert before != after
    assert vendor.current_ref(tagged_clone) == "v1.10.0"


def test_checkout_ref_honors_explicit_tag(tagged_clone: Path) -> None:
    vendor.checkout_ref(tagged_clone, "v1.9.0")

    assert vendor.current_ref(tagged_clone) == "v1.9.0"


def test_latest_remote_tag_sorts_by_version(tagged_clone: Path) -> None:
    assert vendor.latest_remote_tag(tagged_clone) == "v1.10.0"
