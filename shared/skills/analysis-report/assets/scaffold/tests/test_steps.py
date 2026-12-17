"""Tests that every step imports in this environment and that step 00 records provenance."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

RUN = Path(__file__).resolve().parents[1] / "run"
STEPS = sorted(RUN.glob("*.py"))


def _load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"step_{path.stem}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("path", STEPS, ids=[p.name for p in STEPS])
def test_step_imports_and_documents_itself(path):
    module = _load(path)

    assert module.__doc__
    assert callable(module.main)


def test_steps_are_numbered_without_gaps():
    numbers = [int(p.name[:2]) for p in STEPS]

    assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def upstream(tmp_path: Path) -> Path:
    """Return a committed upstream checkout with an unsorted per-entity table."""
    root = tmp_path / "upstream"
    table = root / "results" / "per_entity.csv"
    table.parent.mkdir(parents=True)
    table.write_text("entity,n,metric,extra\nbeta,80,0.3,x\nalpha,100,0.4,y\n")
    _git(root, "init", "--quiet")
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "Add table")
    return root


def test_import_keeps_page_columns_sorted_by_key(upstream, tmp_path):
    step = _load(RUN / "00_import.py")
    out = tmp_path / "data" / "entities.csv"

    step.export(upstream, out)

    assert out.read_text() == "entity,n,metric\nalpha,100,0.4\nbeta,80,0.3\n"


def test_import_records_commit_inputs_and_rows(upstream, tmp_path):
    step = _load(RUN / "00_import.py")
    out = tmp_path / "data" / "entities.csv"

    step.export(upstream, out)
    record = json.loads((tmp_path / "data" / "entities.provenance.json").read_text())

    assert record["source_repository"] == "upstream"
    assert len(record["source_commit"]) == 40
    assert record["source_dirty"] is False
    assert list(record["inputs"]) == ["results/per_entity.csv"]
    assert record["rows"] == 2


def test_import_marks_a_dirty_checkout(upstream, tmp_path):
    step = _load(RUN / "00_import.py")
    (upstream / "results" / "per_entity.csv").write_text("entity,n,metric\nalpha,1,0.1\n")

    record = step.export(upstream, tmp_path / "entities.csv")

    assert record["source_dirty"] is True


def test_build_step_is_deterministic_and_results_exist():
    build_step = _load(STEPS[-1])
    results_dir = RUN.parent / "results"
    for stem in build_step.RESULTS:
        assert (results_dir / f"{stem}.json").is_file()

    first = build_step.build()
    second = build_step.build()

    assert first.startswith("<!doctype html>")
    assert first == second
