"""Run darktable-cli with isolated configuration and an in-memory library.

Concurrent darktable processes that share one configuration directory corrupt
each other's output (renders pick up stray color casts), so every worker gets
its own directory from a pool.

Each darktable process otherwise runs as many threads as the machine has cores,
so several workers at once oversubscribe it and leave it unresponsive. Workers
together get half the cores and run at reduced priority.
"""

import os
import queue
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MAC_CLI = Path("/Applications/darktable.app/Contents/MacOS/darktable-cli")
SIGMOID_WORKFLOW = "scene-referred (sigmoid)"
NICENESS = 10


class DarktableError(Exception):
    """darktable-cli failed or produced no output."""


def find_cli() -> Path | None:
    """Locate darktable-cli.

    Returns
    -------
    path or None
        ``$RAW_DEVELOP_DARKTABLE_CLI`` when set, else ``darktable-cli`` on the
        ``PATH``, else the macOS application bundle, or None when none exists.
    """
    override = os.environ.get("RAW_DEVELOP_DARKTABLE_CLI")
    if override:
        return Path(override)
    on_path = shutil.which("darktable-cli")
    if on_path:
        return Path(on_path)
    return MAC_CLI if MAC_CLI.exists() else None


def cli_version(cli: Path) -> str:
    """Return the first line of ``darktable-cli --version``.

    Parameters
    ----------
    cli : path-like
        darktable-cli executable.

    Returns
    -------
    str
        Version line, such as ``darktable 5.6.2``.
    """
    result = subprocess.run([str(cli), "--version"], capture_output=True, text=True, check=True)
    return result.stdout.splitlines()[0].strip()


def thread_budget(workers: int) -> int:
    """Return darktable threads per worker so all workers share half the cores.

    Parameters
    ----------
    workers : int
        Concurrent darktable processes.

    Returns
    -------
    int
        Threads for each process, at least 1.
    """
    return max(1, (os.cpu_count() or 2) // 2 // max(1, workers))


class Darktable:
    """A pool of darktable-cli workers, each with a private config directory.

    Parameters
    ----------
    cli : path-like
        darktable-cli executable.
    config_root : path-like
        Parent folder for per-worker configuration directories.
    workers : int
        Number of configuration directories, and so of safe concurrent renders.
    """

    def __init__(self, cli: Path, config_root: Path, workers: int) -> None:
        self.cli = cli
        self.threads = thread_budget(workers)
        nice = shutil.which("nice")
        self._prefix = [nice, "-n", str(NICENESS)] if nice else []
        self._configs: queue.Queue[Path] = queue.Queue()
        for i in range(workers):
            config = config_root / f"worker-{i}"
            config.mkdir(parents=True, exist_ok=True)
            self._configs.put(config)

    @contextmanager
    def _config(self) -> Iterator[Path]:
        config = self._configs.get()
        try:
            yield config
        finally:
            self._configs.put(config)

    def render(
        self,
        raw: Path,
        out: Path,
        sidecar: Path | None = None,
        size: int = 0,
        icc: str = "SRGB",
        workflow: str | None = None,
    ) -> None:
        """Render one RAW file.

        Parameters
        ----------
        raw : path-like
            Input RAW file.
        out : path-like
            Output file; the extension picks the format (``.jpg``, ``.pfm``).
        sidecar : path-like, optional
            History to apply. Without one, darktable reads ``<raw>.xmp`` when it
            exists and otherwise applies its default modules.
        size : int, optional
            Longest edge in pixels; 0 renders at full resolution.
        icc : str, optional
            Output color space name from ``darktable-cli --help icc-type``.
        workflow : str, optional
            Default-module workflow, used when darktable fills in the history.

        Raises
        ------
        DarktableError
            If darktable exits nonzero or writes no file.
        """
        out.parent.mkdir(parents=True, exist_ok=True)
        out.unlink(missing_ok=True)
        cmd = [*self._prefix, str(self.cli), str(raw)]
        if sidecar is not None:
            cmd.append(str(sidecar))
        cmd += [str(out), "--width", str(size), "--height", str(size), "--icc-type", icc]
        cmd += ["--hq", "true", "--upscale", "false", "--apply-custom-presets", "false"]
        with self._config() as config:
            cmd += ["--core", "--configdir", str(config), "--library", ":memory:"]
            cmd += ["-t", str(self.threads)]
            if workflow is not None:
                cmd += ["--conf", f"plugins/darkroom/workflow={workflow}"]
            cmd += ["--conf", "plugins/imageio/format/jpeg/quality=95"]
            result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if result.returncode != 0 or not out.exists():
            tail = (result.stderr or result.stdout).strip().splitlines()[-5:]
            raise DarktableError(f"darktable failed on {raw.name}: {' | '.join(tail)}")
