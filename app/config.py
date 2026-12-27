"""Explicit root-relative local DB configuration. No environment URL override."""
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = PROJECT_ROOT / "data"


@dataclass(frozen=True)
class DatabaseTarget:
    """Use the default local database or an explicitly isolated test directory."""
    path: Path
    root: Path
    testing: bool = False

    def __post_init__(self):
        root, path = self.root, self.path
        if not root.is_absolute() or not path.is_absolute():
            raise ValueError("absolute canonical database paths required")
        if root != root.resolve() or path != path.resolve():
            raise ValueError("symlink or noncanonical database path")
        if path.parent != root or path.name != ("test.sqlite3" if self.testing else "opsintel.sqlite3"):
            raise ValueError("database must be the designated file in its root")
        if not root.is_dir():
            raise ValueError("database directory must already exist")
        if not self.testing and root != DATA_ROOT:
            raise ValueError("only the fresh project data directory is allowed")
        if self.testing and (root == PROJECT_ROOT or PROJECT_ROOT in root.parents):
            raise ValueError("test DB must be outside project root")
        if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
            raise ValueError("database must be a regular, non-hardlinked file")

    @classmethod
    def local(cls):
        if DATA_ROOT.is_symlink() or DATA_ROOT.resolve() != DATA_ROOT:
            raise ValueError("noncanonical data directory")
        DATA_ROOT.mkdir(exist_ok=True)
        return cls(DATA_ROOT / "opsintel.sqlite3", DATA_ROOT)

    @classmethod
    def temporary(cls, directory: Path):
        return cls(directory / "test.sqlite3", directory, testing=True)
