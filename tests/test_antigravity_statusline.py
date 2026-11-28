"""Tests for the Antigravity CLI statusline renderer."""

import json
import re
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "harnesses/antigravity/statusline.sh"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _run_statusline(payload: str) -> subprocess.CompletedProcess[str]:
    """Execute the statusline script with raw text on standard input."""
    return subprocess.run(
        ["bash", str(SCRIPT)],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )


def test_empty_stdin_exits_cleanly_without_output() -> None:
    result = _run_statusline("")

    assert result.returncode == 0
    assert result.stdout == ""


def test_renders_full_antigravity_payload(tmp_path: Path) -> None:
    project = tmp_path / "enchiridion"
    project.mkdir()
    payload = json.dumps(
        {
            "cwd": str(project),
            "model": {
                "id": "Gemini 4 Neon (High)",
                "display_name": "Gemini 4 Neon (High)",
                "effort": "high",
            },
            "vcs": {
                "type": "git",
                "branch": "add-antigravity-harness",
                "dirty": True,
            },
            "context_window": {
                "context_window_size": 1048576,
                "used_percentage": 25.0,
            },
            "quota": {
                "gemini-5h": {"remaining_fraction": 0.8},
                "gemini-weekly": {"remaining_fraction": 0.9},
            },
        }
    )

    result = _run_statusline(payload)

    assert result.returncode == 0
    plain = ANSI_RE.sub("", result.stdout.strip())
    assert "Gemini 4 Neon" in plain
    assert "(High)" not in plain
    assert "think:high" in plain
    assert "enchiridion" in plain
    assert "add-antigravity-harness*" in plain
    assert "██░░░░░░ 25.0%/1M" in plain
    assert "5h:█░░░░░ 20%" in plain
    assert "7d:█░░░░░ 10%" in plain


def test_preserves_model_parenthetical_when_effort_is_absent(tmp_path: Path) -> None:
    payload = json.dumps(
        {
            "cwd": str(tmp_path),
            "model": {"display_name": "Gemini 4 Neon (Medium)"},
        }
    )

    result = _run_statusline(payload)

    assert result.returncode == 0
    plain = ANSI_RE.sub("", result.stdout.strip())
    assert "Gemini 4 Neon (Medium)" in plain
    assert "think:" not in plain


@pytest.mark.parametrize(
    ("used_percentage", "expected_ansi"),
    [
        (50.0, "\x1b[38;2;255;251;150m"),
        (75.0, "\x1b[38;2;255;113;206m"),
        (95.0, "\x1b[38;2;255;60;60m"),
    ],
    ids=["normal", "warn-above-70", "error-above-90"],
)
def test_context_color_follows_warning_thresholds(
    used_percentage: float, expected_ansi: str
) -> None:
    payload = json.dumps(
        {
            "context_window": {
                "context_window_size": 200000,
                "used_percentage": used_percentage,
            }
        }
    )

    result = _run_statusline(payload)

    assert result.returncode == 0
    assert expected_ansi in result.stdout
    assert "/200k" in ANSI_RE.sub("", result.stdout)


@pytest.mark.parametrize(
    ("model_name", "expected_5h", "expected_7d"),
    [
        ("Gemini 4 Neon (High)", "5h:█░░░░░ 12%", "7d:██░░░░ 34%"),
        ("Claude Sonnet 4.6", "5h:███░░░ 50%", "7d:█████░ 80%"),
    ],
    ids=["gemini-pool", "third-party-pool"],
)
def test_quota_filters_to_active_model_pool(
    model_name: str, expected_5h: str, expected_7d: str
) -> None:
    payload = json.dumps(
        {
            "model": {"display_name": model_name},
            "quota": {
                "3p-5h": {"remaining_fraction": 0.50},
                "3p-weekly": {"remaining_fraction": 0.20},
                "gemini-5h": {"remaining_fraction": 0.88},
                "gemini-weekly": {"remaining_fraction": 0.66},
            },
        }
    )

    result = _run_statusline(payload)

    assert result.returncode == 0
    plain = ANSI_RE.sub("", result.stdout.strip())
    assert expected_5h in plain
    assert expected_7d in plain
    assert plain.count("5h:") == 1
    assert plain.count("7d:") == 1
