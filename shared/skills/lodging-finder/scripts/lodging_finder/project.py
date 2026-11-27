"""Per-trip project folder: where a trip's spec, notes, records, and report live."""

from dataclasses import dataclass
from pathlib import Path

from lodging_finder.spec import Spec, load_spec

PROJECT_DIRS = (
    "records",
    "patches",
    "verifications",
    "measurements",
    "screened",
    "searches",
    "queue",
    "site",
    "scripts",
)
NOTES_STUB = "# Regional notes\n"
SPEC_NAME = "trip.yaml"
NOTES_NAME = "regional-notes.md"


@dataclass(frozen=True)
class Project:
    """A trip project folder."""

    root: Path

    @property
    def spec_path(self) -> Path:
        """Location of ``trip.yaml``."""
        return self.root / SPEC_NAME

    @property
    def notes_path(self) -> Path:
        """Location of ``regional-notes.md``."""
        return self.root / NOTES_NAME

    def load_spec(self) -> Spec:
        """Load and validate the project's spec.

        Returns
        -------
        Spec
            The validated spec.

        Raises
        ------
        FileNotFoundError
            If the folder has no ``trip.yaml`` yet.
        SpecError
            If the spec is invalid.
        """
        if not self.spec_path.is_file():
            raise FileNotFoundError(
                f"{self.spec_path} does not exist; confirm the read-back to write it"
            )
        return load_spec(self.spec_path)


def init_project(target: Path) -> Project:
    """Create an empty trip project folder.

    Parameters
    ----------
    target : path-like
        Folder to create. It may exist only when it is empty.

    Returns
    -------
    Project
        The new project.

    Raises
    ------
    FileExistsError
        If the folder already holds files.
    """
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"{target} is not empty")

    # Lay out the working folders and the regional notes file
    for name in PROJECT_DIRS:
        (target / name).mkdir(parents=True, exist_ok=True)
    (target / NOTES_NAME).write_text(NOTES_STUB)
    return Project(target)
