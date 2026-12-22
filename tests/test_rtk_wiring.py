"""Tests for cross-harness RTK hook wiring and wrapper behavior."""

import json
import os
import shlex
import shutil
import stat
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from enchiridion import registry

REPO = registry.REPO
ANTIGRAVITY_HOOK = REPO / "harnesses/antigravity/hooks/rtk-rewrite.sh"
ANTIGRAVITY_HOOKS_JSON = REPO / "harnesses/antigravity/hooks.json"
CLAUDE_SETTINGS_JSON = REPO / "harnesses/claude-code/settings.json"
COPILOT_HOOK = REPO / "harnesses/copilot/hooks/rtk-rewrite.sh"
COPILOT_HOOK_JSON = REPO / "harnesses/copilot/hooks/rtk-rewrite.json"
PI_EXTENSION = REPO / "harnesses/pi/extensions/rtk.ts"


def _install_fake_rtk(bin_dir: Path, body: str) -> Path:
    """Create an executable fake rtk script inside bin_dir."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    fake = bin_dir / "rtk"
    fake.write_text(f"#!/usr/bin/env bash\n{body}\n")
    fake.chmod(0o755)
    return fake


def _base_env(
    tmp_path: Path,
    extra_bin: Path | None = None,
    *,
    tools: tuple[str, ...] = ("bash", "jq", "cat", "touch"),
    include_home: bool = True,
) -> dict[str, str]:
    """Build an isolated environment with selected system tools and clean HOME."""
    tool_dir = tmp_path / "sysbin"
    tool_dir.mkdir(exist_ok=True)
    for tool in tools:
        resolved = shutil.which(tool)
        assert resolved is not None, f"required tool {tool} missing from PATH"
        link = tool_dir / tool
        if not link.exists():
            link.symlink_to(resolved)

    path_parts = [str(extra_bin)] if extra_bin is not None else []
    path_parts.append(str(tool_dir))
    env: dict[str, str] = {"PATH": os.pathsep.join(path_parts)}
    if include_home:
        env["HOME"] = str(tmp_path / "home")
    return env


def _run_script(
    script: Path,
    payload: str,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """Execute a hook script directly with raw stdin and explicit environment."""
    return subprocess.run(
        [str(script)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def _tool_payload(command_line: object) -> str:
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


def _find_node22() -> Path | None:
    """Locate a Node 22+ binary for executing the TypeScript pi extension."""
    candidates: list[Path] = []
    if resolved := shutil.which("node"):
        candidates.append(Path(resolved))
    candidates.extend(sorted((Path.home() / ".local/share/pi-node").glob("node-v*/bin/node")))
    for candidate in candidates:
        probe = subprocess.run(
            [str(candidate), "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.startswith("v"):
            major = int(probe.stdout.lstrip("v").split(".", 1)[0])
            if major >= 22:
                return candidate
    return None


def _run_pi_extension(tmp_path: Path, scenario: Mapping[str, Any]) -> dict[str, Any]:
    """Load and execute harnesses/pi/extensions/rtk.ts against a fake ExtensionAPI."""
    node = _find_node22()
    if node is None:
        pytest.skip("Node 22+ unavailable for executing TypeScript pi extension")

    # Provide the minimal @earendil-works/pi-coding-agent runtime shim in tmp_path
    pkg_dir = tmp_path / "node_modules/@earendil-works/pi-coding-agent"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.json").write_text(
        json.dumps(
            {"name": "@earendil-works/pi-coding-agent", "type": "module", "main": "index.mjs"}
        )
    )
    (pkg_dir / "index.mjs").write_text(
        "export function isToolCallEventType(toolName, event) {\n"
        "  return event && event.toolName === toolName;\n"
        "}\n"
    )

    ext_link = tmp_path / "rtk.ts"
    if not ext_link.exists():
        ext_link.symlink_to(PI_EXTENSION)

    runner = tmp_path / "runner.mjs"
    runner.write_text(
        """
import extension from "./rtk.ts";

const scenario = JSON.parse(process.env.SCENARIO);
const calls = [];
const warnings = [];
const handlers = new Map();

console.warn = (...args) => warnings.push(args.map(String).join(" "));

const pi = {
  async exec(cmd, args, opts) {
    calls.push({ cmd, args });
    if (args[0] === "--version") {
      if (scenario.versionThrows) throw new Error("ENOENT");
      return scenario.versionResult;
    }
    if (scenario.rewriteThrows) throw new Error("exec failed");
    return scenario.rewriteResult;
  },
  on(eventName, fn) {
    handlers.set(eventName, fn);
  },
};

await extension(pi);

const registered = handlers.has("tool_call");
let finalEvent = null;
if (registered && scenario.event) {
  finalEvent = structuredClone(scenario.event);
  await handlers.get("tool_call")(finalEvent, { signal: undefined });
}

process.stdout.write(JSON.stringify({ registered, calls, warnings, finalEvent }));
"""
    )

    env = {
        **os.environ,
        "SCENARIO": json.dumps(scenario),
    }
    if scenario.get("rtkDisabled"):
        env["RTK_DISABLED"] = "1"
    else:
        env.pop("RTK_DISABLED", None)

    result = subprocess.run(
        [str(node), "--experimental-strip-types", "--preserve-symlinks", str(runner)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_antigravity_hook_script_is_executable() -> None:
    mode = ANTIGRAVITY_HOOK.stat().st_mode

    assert bool(mode & stat.S_IXUSR)


@pytest.mark.parametrize(
    ("exit_code", "rewritten"),
    [
        (0, "rtk git status"),
        (3, "rtk git status && rtk pytest"),
        (3, 'rtk grep "foo $BAR `baz`" src/'),
    ],
    ids=["allow-exit-0", "advisory-exit-3", "metacharacters-preserved"],
)
def test_antigravity_hook_rewrites_supported_commands(
    tmp_path: Path, exit_code: int, rewritten: str
) -> None:
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(
        fake_bin,
        f"printf '%s\\n' {shlex.quote(rewritten)}\nexit {exit_code}",
    )
    env = _base_env(tmp_path, fake_bin)

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("git status"), env)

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
        f"printf '%s' {shlex.quote(stdout)}\nexit {exit_code}",
    )
    env = _base_env(tmp_path, fake_bin)

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "not json",
        "[]",
        json.dumps({"toolCall": "not-an-object"}),
        json.dumps({"toolCall": {"args": "not-an-object"}}),
        json.dumps({"toolCall": {"name": "run_command", "args": {}}}),
        _tool_payload(123),
        _tool_payload(True),
        _tool_payload(["git", "status"]),
        _tool_payload({"cmd": "git status"}),
        _tool_payload("   "),
        _tool_payload("rtk git status"),
        _tool_payload("  rtk pytest"),
        _tool_payload("rtk\tstatus"),
        _tool_payload("\nrtk git status"),
        _tool_payload("rtk\n"),
        _tool_payload("rtk"),
    ],
    ids=[
        "empty-stdin",
        "malformed-json",
        "non-object-json",
        "non-object-toolCall",
        "non-object-args",
        "missing-command",
        "int-command",
        "bool-command",
        "list-command",
        "dict-command",
        "whitespace-command",
        "already-prefixed",
        "leading-space-prefixed",
        "tab-separated-prefixed",
        "leading-newline-prefixed",
        "trailing-newline-bare-rtk",
        "bare-rtk",
    ],
)
def test_antigravity_hook_skips_rtk_for_non_rewritable_inputs(tmp_path: Path, payload: str) -> None:
    marker = tmp_path / "called"
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, f"touch {shlex.quote(str(marker))}\nexit 0")
    env = _base_env(tmp_path, fake_bin)

    result = _run_script(ANTIGRAVITY_HOOK, payload, env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}
    assert not marker.exists()


def test_antigravity_hook_respects_rtk_disabled_env(tmp_path: Path) -> None:
    marker = tmp_path / "called"
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, f"touch {shlex.quote(str(marker))}\nexit 0")
    env = {**_base_env(tmp_path, fake_bin), "RTK_DISABLED": "1"}

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}
    assert not marker.exists()


def test_antigravity_hook_fails_open_when_rtk_is_missing(tmp_path: Path) -> None:
    env = _base_env(tmp_path)

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}


def test_antigravity_hook_fails_open_when_jq_is_missing(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, "printf 'rtk git status\\n'\nexit 0")
    env = _base_env(tmp_path, fake_bin, tools=("bash", "cat"))

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}


def test_antigravity_hook_handles_unset_home_under_nounset(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, "printf 'rtk git status\\n'\nexit 3")
    env = _base_env(tmp_path, fake_bin, include_home=False)

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "decision": "allow",
        "overwrite": {"CommandLine": "rtk git status"},
    }


def test_antigravity_hook_passes_double_dash_before_command(tmp_path: Path) -> None:
    args_file = tmp_path / "args.txt"
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(
        fake_bin,
        f"printf '%s\\n' \"$@\" > {shlex.quote(str(args_file))}\nexit 1",
    )
    env = _base_env(tmp_path, fake_bin)

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("-v --help"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {}
    assert args_file.read_text().splitlines() == ["rewrite", "--", "-v --help"]


@pytest.mark.parametrize(
    "subdir",
    [".local/bin", ".cargo/bin"],
    ids=["home-local-bin", "home-cargo-bin"],
)
def test_antigravity_hook_discovers_rtk_in_user_bin_dirs(tmp_path: Path, subdir: str) -> None:
    env = _base_env(tmp_path)
    _install_fake_rtk(
        tmp_path / "home" / subdir,
        "printf 'rtk git status\\n'\nexit 3",
    )

    result = _run_script(ANTIGRAVITY_HOOK, _tool_payload("git status"), env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "decision": "allow",
        "overwrite": {"CommandLine": "rtk git status"},
    }


def test_copilot_hook_script_is_executable() -> None:
    mode = COPILOT_HOOK.stat().st_mode

    assert bool(mode & stat.S_IXUSR)


def test_copilot_hook_delegates_payload_to_rtk(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    expected = '{"modifiedArgs":{"command":"rtk git status"}}'
    _install_fake_rtk(
        fake_bin,
        'if [ "$1" = "hook" ] && [ "$2" = "copilot" ]; then\n'
        f"  cat >/dev/null\n  printf '%s\\n' {shlex.quote(expected)}\n"
        "fi",
    )
    env = _base_env(tmp_path, fake_bin)
    payload = '{"toolName":"bash","toolArgs":"{\\"command\\":\\"git status\\"}"}'

    result = _run_script(COPILOT_HOOK, payload, env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"modifiedArgs": {"command": "rtk git status"}}


def test_copilot_hook_fails_open_when_rtk_is_missing(tmp_path: Path) -> None:
    env = _base_env(tmp_path)

    result = _run_script(COPILOT_HOOK, '{"toolName":"bash"}', env)

    assert result.returncode == 0
    assert result.stdout == ""


def test_copilot_hook_fails_open_when_rtk_errors(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, "exit 1")
    env = _base_env(tmp_path, fake_bin)

    result = _run_script(COPILOT_HOOK, '{"toolName":"bash"}', env)

    assert result.returncode == 0


def test_copilot_hook_respects_rtk_disabled_and_unset_home(tmp_path: Path) -> None:
    marker = tmp_path / "called"
    fake_bin = tmp_path / "bin"
    _install_fake_rtk(fake_bin, f"touch {shlex.quote(str(marker))}\nexit 0")
    env = {**_base_env(tmp_path, fake_bin, include_home=False), "RTK_DISABLED": "1"}

    result = _run_script(COPILOT_HOOK, '{"toolName":"bash"}', env)

    assert result.returncode == 0
    assert result.stdout == ""
    assert not marker.exists()


@pytest.mark.parametrize(
    "subdir",
    [".local/bin", ".cargo/bin"],
    ids=["home-local-bin", "home-cargo-bin"],
)
def test_copilot_hook_discovers_rtk_in_user_bin_dirs(tmp_path: Path, subdir: str) -> None:
    env = _base_env(tmp_path)
    _install_fake_rtk(
        tmp_path / "home" / subdir,
        'printf \'{"modifiedArgs":{"command":"rtk git status"}}\\n\'',
    )

    result = _run_script(COPILOT_HOOK, '{"toolName":"bash"}', env)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"modifiedArgs": {"command": "rtk git status"}}


@pytest.mark.parametrize(
    "scenario",
    [
        {"versionThrows": True},
        {"versionResult": {"code": 1, "killed": False, "stdout": ""}},
        {"versionResult": {"code": 0, "killed": True, "stdout": ""}},
        {"versionResult": {"code": 0, "killed": False, "stdout": "rust-type-kit 1.0.0"}},
        {"versionResult": {"code": 0, "killed": False, "stdout": "rtk 0.22.9"}},
    ],
    ids=["enoent-throw", "nonzero-exit", "timed-out", "non-rtk-banner", "old-version"],
)
def test_pi_extension_disables_on_invalid_version_probe(
    tmp_path: Path, scenario: dict[str, object]
) -> None:
    output = _run_pi_extension(tmp_path, scenario)

    assert output["registered"] is False
    assert output["warnings"]


@pytest.mark.parametrize(
    ("code", "rewritten"),
    [
        (0, "rtk git status"),
        (3, "rtk git status && rtk pytest"),
    ],
    ids=["allow-exit-0", "advisory-exit-3"],
)
def test_pi_extension_rewrites_bash_tool_calls(tmp_path: Path, code: int, rewritten: str) -> None:
    scenario = {
        "versionResult": {"code": 0, "killed": False, "stdout": "rtk 0.42.3\n"},
        "rewriteResult": {"code": code, "killed": False, "stdout": f"{rewritten}\n"},
        "event": {"toolName": "bash", "input": {"command": "git status"}},
    }

    output = _run_pi_extension(tmp_path, scenario)

    assert output["registered"] is True
    assert output["calls"][1] == {"cmd": "rtk", "args": ["rewrite", "--", "git status"]}
    assert output["finalEvent"]["input"]["command"] == rewritten


@pytest.mark.parametrize(
    ("event", "extra"),
    [
        ({"toolName": "read", "input": {"path": "README.md"}}, {}),
        ({"toolName": "bash", "input": {"command": "  rtk git status"}}, {}),
        ({"toolName": "bash", "input": {"command": "rtk\tstatus"}}, {}),
        ({"toolName": "bash", "input": {"command": "rtk"}}, {}),
        ({"toolName": "bash", "input": {"command": "git status"}}, {"rtkDisabled": True}),
    ],
    ids=["non-bash", "leading-space-rtk", "tab-rtk", "bare-rtk", "rtk-disabled"],
)
def test_pi_extension_skips_rewrite_invocation(
    tmp_path: Path, event: dict[str, object], extra: dict[str, object]
) -> None:
    scenario = {
        "versionResult": {"code": 0, "killed": False, "stdout": "rtk 0.42.3\n"},
        "rewriteResult": {"code": 0, "killed": False, "stdout": "rtk unexpected\n"},
        "event": event,
        **extra,
    }

    output = _run_pi_extension(tmp_path, scenario)

    assert output["registered"] is True
    assert len(output["calls"]) == 1
    assert output["finalEvent"] == event


@pytest.mark.parametrize(
    "rewrite_patch",
    [
        {"rewriteResult": {"code": 1, "killed": False, "stdout": ""}},
        {"rewriteResult": {"code": 2, "killed": False, "stdout": "rtk git status"}},
        {"rewriteResult": {"code": 0, "killed": True, "stdout": "rtk git status"}},
        {"rewriteResult": {"code": 3, "killed": False, "stdout": "git status\n"}},
        {"rewriteThrows": True},
    ],
    ids=["unsupported-1", "denied-2", "killed", "trimmed-equal", "exec-throws"],
)
def test_pi_extension_fails_open_when_rewrite_not_applied(
    tmp_path: Path, rewrite_patch: dict[str, object]
) -> None:
    original_event = {"toolName": "bash", "input": {"command": "  git status  "}}
    scenario = {
        "versionResult": {"code": 0, "killed": False, "stdout": "rtk 0.42.3\n"},
        "event": original_event,
        **rewrite_patch,
    }

    output = _run_pi_extension(tmp_path, scenario)

    assert output["registered"] is True
    assert output["finalEvent"] == original_event


def test_antigravity_registry_and_hooks_json_wire_rtk() -> None:
    symlinks = registry.harnesses()["antigravity"]["symlinks"]
    config = json.loads(ANTIGRAVITY_HOOKS_JSON.read_text())
    entry = config["rtk-rewrite"]["PreToolUse"][0]

    assert ["harnesses/antigravity/hooks.json", "~/.gemini/config/hooks.json"] in symlinks
    assert [
        "harnesses/antigravity/hooks/rtk-rewrite.sh",
        "~/.gemini/config/hooks/rtk-rewrite.sh",
    ] in symlinks
    assert entry["matcher"] == "run_command"
    assert entry["hooks"][0]["command"] == "~/.gemini/config/hooks/rtk-rewrite.sh"


def test_copilot_registry_and_hooks_json_wire_rtk() -> None:
    symlinks = registry.harnesses()["copilot"]["symlinks"]
    config = json.loads(COPILOT_HOOK_JSON.read_text())

    assert [
        "harnesses/copilot/hooks/rtk-rewrite.json",
        "~/.copilot/hooks/rtk-rewrite.json",
    ] in symlinks
    assert [
        "harnesses/copilot/hooks/rtk-rewrite.sh",
        "~/.copilot/hooks/rtk-rewrite.sh",
    ] in symlinks
    assert config["version"] == 1
    assert list(config["hooks"].keys()) == ["preToolUse"]
    assert config["hooks"]["preToolUse"][0]["bash"] == "~/.copilot/hooks/rtk-rewrite.sh"


def test_pi_registry_wires_rtk_extension() -> None:
    symlinks = registry.harnesses()["pi"]["symlinks"]

    assert ["harnesses/pi/extensions/rtk.ts", "~/.pi/agent/extensions/rtk.ts"] in symlinks
    assert PI_EXTENSION.is_file()


def test_claude_code_settings_wire_rtk_hook() -> None:
    settings = json.loads(CLAUDE_SETTINGS_JSON.read_text())
    entry = settings["hooks"]["PreToolUse"][0]

    assert entry["matcher"] == "Bash"
    assert entry["hooks"][0]["command"] == "rtk hook claude"
