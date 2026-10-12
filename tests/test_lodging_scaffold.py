"""Tests for the lodging-finder skill scaffold: entry script, init, and doctor."""

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from lodging_finder import cli, doctor, project

REPO = Path(__file__).parents[1]
SKILL = REPO / "shared/skills/lodging-finder"
ENTRY = SKILL / "scripts/lodging.py"

# Names and settings that belong to the Hawaii search, never to the generic engine
HAWAII_TERMS = re.compile(
    r"hawaii|oahu|maui|kauai|honolulu|kihei|countrycodes=us|2027-03-27|2027-04-04|3/27|4/26",
    re.IGNORECASE,
)


def _everything_available(name: str) -> bool:
    return True


def _only(*names: str):
    def available(name: str) -> bool:
        return name in names

    return available


def test_skill_frontmatter_names_the_directory() -> None:
    text = (SKILL / "SKILL.md").read_text()
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match is not None

    frontmatter = yaml.safe_load(match.group(1))

    assert frontmatter["name"] == "lodging-finder"
    assert frontmatter["description"]


def test_init_creates_project_folders(tmp_path: Path) -> None:
    target = tmp_path / "trips/hohe-tauern"

    project.init_project(target)

    for name in project.PROJECT_DIRS:
        assert (target / name).is_dir()
    assert (target / "regional-notes.md").read_text() == "# Regional notes\n"


def test_init_accepts_an_existing_empty_folder(tmp_path: Path) -> None:
    project.init_project(tmp_path)

    assert (tmp_path / "records").is_dir()


def test_init_refuses_a_folder_with_files(tmp_path: Path) -> None:
    (tmp_path / "notes.txt").write_text("keep")

    with pytest.raises(FileExistsError):
        project.init_project(tmp_path)

    assert (tmp_path / "notes.txt").read_text() == "keep"
    assert not (tmp_path / "records").exists()


def test_main_init_reports_a_non_empty_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "notes.txt").write_text("keep")

    status = cli.main(["init", str(tmp_path)])

    assert status == 1
    assert "not empty" in capsys.readouterr().err


def test_doctor_passes_when_required_modules_exist() -> None:
    checks = doctor.run_checks(available=_only("yaml"), version=(3, 11), environ={})

    assert doctor.exit_code(checks) == 0
    optional = {check.name: check.ok for check in checks if not check.required}
    assert optional == {"Playwright": False, "Pillow": False, "Contact": False}


def test_doctor_reports_the_user_agent_contact() -> None:
    environ = {"LODGING_FINDER_CONTACT": "trips@example.org"}

    checks = doctor.run_checks(available=_only("yaml"), version=(3, 11), environ=environ)

    contact = next(check for check in checks if check.name == "Contact")
    assert contact.ok
    assert "trips@example.org" in contact.detail


def test_doctor_fails_without_pyyaml() -> None:
    checks = doctor.run_checks(available=_only("playwright", "PIL"), version=(3, 12))

    assert doctor.exit_code(checks) == 1
    assert "FAIL" in doctor.format_report(checks)


def test_doctor_fails_on_an_old_interpreter() -> None:
    checks = doctor.run_checks(available=_everything_available, version=(3, 10))

    assert doctor.exit_code(checks) == 1
    assert "3.10 found, 3.11 or newer is required" in doctor.format_report(checks)


def test_doctor_names_the_extra_when_optional_modules_are_missing() -> None:
    checks = doctor.run_checks(available=_only("yaml"), version=(3, 11))

    report = doctor.format_report(checks)

    assert 'pip install -e ".[lodging]"' in report
    assert "skip" in report


def test_entry_script_runs_under_isolated_mode(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-I", str(ENTRY), "init", str(tmp_path / "trip")],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "trip/records").is_dir()


def test_package_holds_no_hawaii_constants() -> None:
    offenders = [
        f"{path.relative_to(REPO)}:{number}"
        for path in (SKILL / "scripts").rglob("*.py")
        for number, line in enumerate(path.read_text().splitlines(), start=1)
        if HAWAII_TERMS.search(line)
    ]

    assert offenders == []
