"""Tests for the pi wiki-ops health-check extension and registry wiring."""

import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from enchiridion import registry

REPO = registry.REPO
WIKI_EXTENSION = REPO / "harnesses/pi/extensions/wiki-ops.ts"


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


def _make_wiki(root: Path) -> Path:
    """Create minimal wiki markers (wiki/, index.md, tools/health-check.sh)."""
    (root / "wiki/entities").mkdir(parents=True)
    (root / "index.md").write_text("# Index\n")
    tools = root / "tools"
    tools.mkdir(parents=True)
    (tools / "health-check.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    return root


def _run_wiki_extension(tmp_path: Path, scenario: Mapping[str, Any]) -> dict[str, Any]:
    """Load and execute harnesses/pi/extensions/wiki-ops.ts against a fake ExtensionAPI."""
    node = _find_node22()
    if node is None:
        pytest.skip("Node 22+ unavailable for executing TypeScript pi extension")

    ext_link = tmp_path / "wiki-ops.ts"
    if not ext_link.exists():
        ext_link.symlink_to(WIKI_EXTENSION)

    runner = tmp_path / "runner.mjs"
    runner.write_text(
        """
import extension from "./wiki-ops.ts";

const scenario = JSON.parse(process.env.SCENARIO);
const calls = [];
const warnings = [];
const handlers = new Map();

console.warn = (...args) => warnings.push(args.map(String).join(" "));

const pi = {
  async exec(cmd, args, opts) {
    calls.push({ cmd, args, timeout: opts?.timeout });
    if (scenario.execThrows) throw new Error("exec failed");
    return scenario.execResult;
  },
  on(eventName, fn) {
    handlers.set(eventName, fn);
  },
};

await extension(pi);

const events = Array.from(handlers.keys());
if (handlers.has("agent_end") && scenario.cwd !== undefined) {
  await handlers.get("agent_end")({ type: "agent_end", messages: [] }, { cwd: scenario.cwd });
}

process.stdout.write(JSON.stringify({ events, calls, warnings }));
"""
    )

    env = {**os.environ, "SCENARIO": json.dumps(scenario)}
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


def test_pi_registry_wires_wiki_ops_extension() -> None:
    symlinks = registry.harnesses()["pi"]["symlinks"]

    assert ["harnesses/pi/extensions/wiki-ops.ts", "~/.pi/agent/extensions/wiki-ops.ts"] in symlinks
    assert WIKI_EXTENSION.is_file()


def test_extension_hooks_agent_end_not_turn_end(tmp_path: Path) -> None:
    output = _run_wiki_extension(tmp_path, {})

    assert output["events"] == ["agent_end"]


def test_extension_skips_exec_outside_wiki_repo(tmp_path: Path) -> None:
    other = tmp_path / "other-repo"
    other.mkdir()

    output = _run_wiki_extension(
        tmp_path,
        {
            "cwd": str(other),
            "execResult": {"code": 0, "killed": False, "stdout": "advisory: noisy\n"},
        },
    )

    assert output["calls"] == []
    assert output["warnings"] == []


@pytest.mark.parametrize(
    "missing",
    ["wiki", "index.md", "tools/health-check.sh"],
    ids=["missing-wiki-dir", "missing-index", "missing-health-check"],
)
def test_extension_requires_all_wiki_markers(tmp_path: Path, missing: str) -> None:
    wiki = _make_wiki(tmp_path / "partial-wiki")
    target = wiki / missing
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()

    output = _run_wiki_extension(
        tmp_path,
        {
            "cwd": str(wiki),
            "execResult": {"code": 0, "killed": False, "stdout": "advisory: should not run\n"},
        },
    )

    assert output["calls"] == []
    assert output["warnings"] == []


@pytest.mark.parametrize(
    "subpath",
    [".", "wiki/entities"],
    ids=["wiki-root", "nested-subdir"],
)
def test_extension_runs_health_check_and_warns_inside_wiki(tmp_path: Path, subpath: str) -> None:
    wiki = _make_wiki(tmp_path / "my-wiki")
    cwd = (wiki / subpath).resolve()
    expected_script = str((wiki / "tools/health-check.sh").resolve())

    output = _run_wiki_extension(
        tmp_path,
        {
            "cwd": str(cwd),
            "execResult": {"code": 0, "killed": False, "stdout": "advisory: check links\n"},
        },
    )

    assert output["calls"] == [{"cmd": "bash", "args": [expected_script], "timeout": 5000}]
    assert output["warnings"] == ["advisory: check links"]


@pytest.mark.parametrize(
    "exec_patch",
    [
        {"execResult": {"code": 0, "killed": False, "stdout": "   \n"}},
        {"execResult": {"code": 0, "killed": True, "stdout": "advisory: stale\n"}},
        {"execThrows": True},
    ],
    ids=["empty-output", "killed", "exec-throws"],
)
def test_extension_fails_open_silently(tmp_path: Path, exec_patch: dict[str, object]) -> None:
    wiki = _make_wiki(tmp_path / "my-wiki")

    output = _run_wiki_extension(tmp_path, {"cwd": str(wiki), **exec_patch})

    assert output["warnings"] == []
