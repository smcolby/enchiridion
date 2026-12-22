"""Tests for cross-harness RTK hook wiring and the Antigravity rewrite script."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from enchiridion import registry

REPO = Path(__file__).parents[1]
ANTIGRAVITY_HOOK = REPO / "harnesses/antigravity/hooks/rtk-rewrite.sh"
ANTIGRAVITY_HOOKS_JSON = REPO / "harnesses/antigravity/hooks.json"
CLAUDE_SETTINGS_JSON = REPO / "harnesses/claude-code/settings.json"
COPILOT_HOOK_JSON = REPO / "harnesses/copilot/hooks/rtk-rewrite.json"
PI_EXTENSION = REPO / "harnesses/pi/extensions/rtk.ts"


def _install_fake_rtk(bin_dir: Path, body: str) -> Path:
    """Create an executable fake rtk script inside bin_dir."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    fake = bin_dir / "rtk"
    fake.write_text(f"#!/usr/bin/env bash\n{body}\n")
    fake.chmod(0o755)
    return fake


def _base_env(tmp_path: Path, extra_bin: Path | None = None) -> dict[str, str]:
    """Build an isolated environment with jq available and a clean HOME."""
    tool_dir = tmp_path / "sysbin"
    tool_dir.mkdir(exist_ok=True)
    for tool in ("bash", "jq", "sed", "cat", "touch"):
        resolved = shutil.which(tool)
        assert resolved is not None, f"required tool {tool} missing from PATH"
        link = tool_dir / tool
        if not link.exists():
            link.symlink_to(resolved)

    path_parts = [str(extra_bin)] if extra_bin is not None else []
    path_parts.append(str(tool_dir))
    return {
        "HOME": str(tmp_path / "home"),
        "PATH": os.pathsep.join(path_parts),
    }


def _run_hook(
    payload: str,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """Execute the Antigravity RTK PreToolUse hook with raw stdin."""
    return subprocess.run(
        [str(ANTIGRAVITY_HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _tool_payload(command_line: str) -> str:
    """Serialize a minimal Antigravity PreToolUse payload for run_command."""
    return json.dumps(
        {
            "toolCall": {
                "id": "toolu_01",
                "name": "run_command",
                "args": {"CommandLine": command_line},
            },
            "stepIdx": 1,
        }
    )


def test_antigravity_hook_script_is_executable() -> None:
    mode = ANTIGRAVITY_HOOK.stat().st_mode

    assert bool(mode & stat.S_IXUSR)


@pytest.mark.parametrize(
    ("exit_code", "rewritten"),
    [
        (0, "rtk git status"),
        (3, "rtk git status && rtk pytest"),
    ],
    ids=["allow-exit-0", "advisory-exit-3"],
)
def test_antigravity_hook_rewrites_supported_commands(
    tmp_path: Path, exit_code: int, rewritten: str
) -> None:
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(
        fake_bin,
        f'printf "%s\\n" "{rewritten}"\nexit {exit_code}',
    )
    env = _base_env(tmp_path, fake_bin)

    result = _run_hook(_tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "decision": "allow",
        "overwrite": {"CommandLine": rewritten},
    }


@pytest.mark.parametrize(
    ("exit_code", "stdout"),
    [
        (1, ""),
        (2, "rtk git status"),
        (3, ""),
        (3, "git status"),
    ],
    ids=["unsupported-exit-1", "denied-exit-2", "empty-output", "unchanged-output"],
)
def test_antigravity_hook_passes_through_unrewritten_results(
    tmp_path: Path, exit_code: int, stdout: str
) -> None:
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(
        fake_bin,
        f'printf "%s" "{stdout}"\nexit {exit_code}',
    )
    env = _base_env(tmp_path, fake_bin)

    result = _run_hook(_tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "not json",
        "[]",
        json.dumps({"toolCall": {"name": "run_command", "args": {}}}),
        _tool_payload("   "),
        _tool_payload("rtk git status"),
        _tool_payload("  rtk pytest"),
        _tool_payload("rtk"),
    ],
    ids=[
        "empty-stdin",
        "malformed-json",
        "non-object-json",
        "missing-command",
        "whitespace-command",
        "already-prefixed",
        "leading-space-prefixed",
        "bare-rtk",
    ],
)
def test_antigravity_hook_skips_rtk_for_non_rewritable_inputs(tmp_path: Path, payload: str) -> None:
    marker = tmp_path / "called"
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, f'touch "{marker}"\nexit 0')
    env = _base_env(tmp_path, fake_bin)

    result = _run_hook(payload, env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}
    assert not marker.exists()


def test_antigravity_hook_respects_rtk_disabled_env(tmp_path: Path) -> None:
    marker = tmp_path / "called"
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, f'touch "{marker}"\nexit 0')
    env = {**_base_env(tmp_path, fake_bin), "RTK_DISABLED": "1"}

    result = _run_hook(_tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}
    assert not marker.exists()


def test_antigravity_hook_fails_open_when_rtk_is_missing(tmp_path: Path) -> None:
    env = _base_env(tmp_path)

    result = _run_hook(_tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}


def test_antigravity_hook_passes_double_dash_before_command(tmp_path: Path) -> None:
    args_file = tmp_path / "args.txt"
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(
        fake_bin,
        f'printf "%s\\n" "$@" > "{args_file}"\nexit 1',
    )
    env = _base_env(tmp_path, fake_bin)

    result = _run_hook(_tool_payload("-v --help"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}
    assert args_file.read_text().splitlines() == ["rewrite", "--", "-v --help"]


def test_antigravity_hook_finds_rtk_in_home_local_bin(tmp_path: Path) -> None:
    env = _base_env(tmp_path)
    _install_fake_rtk(
        tmp_path / "home/.local/bin",
        'printf "rtk git status\\n"\nexit 3',
    )

    result = _run_hook(_tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "decision": "allow",
        "overwrite": {"CommandLine": "rtk git status"},
    }


def test_all_harnesses_declare_rtk_wiring() -> None:
    harnesses = registry.harnesses()

    assert ["harnesses/pi/extensions/rtk.ts", "~/.pi/agent/extensions/rtk.ts"] in harnesses["pi"][
        "symlinks"
    ]
    assert PI_EXTENSION.is_file()

    assert [
        "harnesses/copilot/hooks/rtk-rewrite.json",
        "~/.copilot/hooks/rtk-rewrite.json",
    ] in harnesses["copilot"]["symlinks"]
    copilot_config = json.loads(COPILOT_HOOK_JSON.read_text())
    assert copilot_config["version"] == 1
    assert copilot_config["hooks"]["preToolUse"][0]["bash"] == "rtk hook copilot"
    assert copilot_config["hooks"]["PreToolUse"][0]["command"] == "rtk hook copilot"

    assert ["harnesses/antigravity/hooks.json", "~/.gemini/config/hooks.json"] in harnesses[
        "antigravity"
    ]["symlinks"]
    assert [
        "harnesses/antigravity/hooks/rtk-rewrite.sh",
        "~/.gemini/config/hooks/rtk-rewrite.sh",
    ] in harnesses["antigravity"]["symlinks"]
    antigravity_config = json.loads(ANTIGRAVITY_HOOKS_JSON.read_text())
    entry = antigravity_config["rtk-rewrite"]["PreToolUse"][0]
    assert entry["matcher"] == "run_command"
    hook_cmd = entry["hooks"][0]["command"]
    assert (ANTIGRAVITY_HOOKS_JSON.parent / hook_cmd).resolve() == ANTIGRAVITY_HOOK.resolve()

    claude_settings = json.loads(CLAUDE_SETTINGS_JSON.read_text())
    claude_entry = claude_settings["hooks"]["PreToolUse"][0]
    assert claude_entry["matcher"] == "Bash"
    assert claude_entry["hooks"][0]["command"] == "rtk hook claude"
