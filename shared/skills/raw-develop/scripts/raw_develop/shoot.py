"""Locate a shoot's folders and its cache.

A shoot is a folder holding ``raw/``. Sidecars sit next to the RAW files,
JPEGs go to ``jpeg/``, and decisions live in ``develop.yaml``. Probes,
measurements, and previews are regenerable and live in a cache outside the
photo library.
"""

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

RAW_EXTENSIONS = {".arw", ".cr2", ".cr3", ".dng", ".nef", ".orf", ".pef", ".raf", ".rw2", ".srw"}


@dataclass(frozen=True)
class Shoot:
    """Paths for one shoot.

    Attributes
    ----------
    root : path
        Shoot folder, the parent of ``raw/``.
    cache : path
        Regenerable working files for this shoot.
    """

    root: Path
    cache: Path

    @classmethod
    def at(cls, path: Path) -> "Shoot":
        """Resolve a shoot from its folder or its ``raw/`` folder.

        Parameters
        ----------
        path : path-like
            Shoot folder or its ``raw/`` subfolder.

        Returns
        -------
        Shoot
            Resolved paths, with the cache under ``$RAW_DEVELOP_CACHE`` or
            ``~/.cache/raw-develop``.

        Raises
        ------
        FileNotFoundError
            If no ``raw/`` folder is found.
        """
        root = path.resolve()
        if root.name == "raw":
            root = root.parent
        if not (root / "raw").is_dir():
            raise FileNotFoundError(f"no raw/ folder in {root}")
        base = Path(os.environ.get("RAW_DEVELOP_CACHE", Path.home() / ".cache/raw-develop"))
        digest = hashlib.sha256(str(root).encode()).hexdigest()[:8]
        return cls(root=root, cache=base / f"{root.name}-{digest}")

    @property
    def raw_dir(self) -> Path:
        """Return the folder of RAW files and their sidecars."""
        return self.root / "raw"

    @property
    def jpeg_dir(self) -> Path:
        """Return the folder for full-resolution JPEGs."""
        return self.root / "jpeg"

    @property
    def plan_path(self) -> Path:
        """Return the path of ``develop.yaml``."""
        return self.root / "develop.yaml"

    @property
    def preview_dir(self) -> Path:
        """Return the folder for review-size renders."""
        return self.cache / "preview"

    @property
    def sheet_dir(self) -> Path:
        """Return the folder for contact sheets."""
        return self.cache / "sheets"

    def raws(self) -> list[Path]:
        """Return the shoot's RAW files sorted by name."""
        return sorted(p for p in self.raw_dir.iterdir() if p.suffix.lower() in RAW_EXTENSIONS)

    def sidecar(self, raw: Path) -> Path:
        """Return the darktable sidecar path for a RAW file."""
        return raw.with_name(raw.name + ".xmp")
