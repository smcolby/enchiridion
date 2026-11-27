"""Atomic file writes and a cross-process file lock."""

import contextlib
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

fcntl: ModuleType | None
try:
    import fcntl as _fcntl

    fcntl = _fcntl
except ImportError:  # pragma: no cover - platforms without fcntl
    fcntl = None

LOCK_TIMEOUT_SECONDS = 30.0
_POLL_SECONDS = 0.05


def atomic_write(path: Path, text: str) -> None:
    """Write a file so readers never see a partial result.

    Parameters
    ----------
    path : path-like
        Destination. Missing parent folders are created.
    text : str
        Full file contents.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def file_lock(path: Path, timeout: float = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
    """Hold an exclusive lock on a lock file across processes.

    Parameters
    ----------
    path : path-like
        Lock file. It is created when missing and left in place.
    timeout : float, optional
        Seconds to wait before giving up. Defaults to 30.

    Yields
    ------
    None
        Control while the lock is held.

    Raises
    ------
    TimeoutError
        If the lock is not acquired within ``timeout`` seconds.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    if fcntl is not None:
        with path.open("a") as stream:
            while True:
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as err:
                    if time.monotonic() >= deadline:
                        message = f"could not lock {path} within {timeout:g} seconds"
                        raise TimeoutError(message) from err
                    time.sleep(_POLL_SECONDS)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        return

    # Fall back to an exclusive-create marker where flock is unavailable
    marker = path.with_suffix(path.suffix + ".held")
    while True:
        try:
            os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError as err:
            if time.monotonic() >= deadline:
                message = f"could not lock {path} within {timeout:g} seconds"
                raise TimeoutError(message) from err
            time.sleep(_POLL_SECONDS)
    try:
        yield
    finally:
        marker.unlink(missing_ok=True)
