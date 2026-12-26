"""Replace files so that a stop at any time leaves each file complete."""

import json
import os
import shutil
from hashlib import sha256
from pathlib import Path

from gamma_gui.core.errors import AppError


class ChangedOnDiskError(AppError):
    """Another program changed a file after the app read it."""


def require_unchanged(files: dict[Path, bytes]) -> None:
    """Raise an error if a file on disk differs from the content that the app read."""
    for path, data in files.items():
        if not path.exists() or path.read_bytes() != data:
            raise ChangedOnDiskError("another program changed {}", path)


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _temporary(path: Path) -> Path:
    return path.with_name(f".{path.name}.gamma-gui")


def sync(path: Path) -> None:
    """Wait until a file or the names in a folder are on the disk."""
    descriptor = os.open(path, os.O_RDONLY)

    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def replace_file(path: Path, data: bytes) -> None:
    """Write the new content beside the file, then swap the two in one step."""
    path = path.resolve()
    temporary = _temporary(path)
    temporary.write_bytes(data)

    if path.exists():
        shutil.copymode(path, temporary)

    sync(temporary)
    temporary.replace(path)
    sync(path.parent)


def remove_leftover(path: Path) -> None:
    """Remove what a stopped ``replace_file`` left beside the file."""
    _temporary(path).unlink(missing_ok=True)


class Journal:
    """Record a save of several files, so that the next start can see whether it finished."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def replace(self, changes: dict[Path, tuple[bytes, bytes]], backup: str) -> None:
        """Replace each file. A change maps a path to its old content and its new content."""
        files = {str(path): [_digest(old), _digest(new)] for path, (old, new) in changes.items()}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        replace_file(self._path, json.dumps({"backup": backup, "files": files}).encode())

        for path, (_, new) in changes.items():
            replace_file(path, new)

        self._path.unlink()

    def interrupted(self) -> str | None:
        """Return the backup of a save that replaced only some of its files, or None."""
        try:
            entry = json.loads(self._path.read_bytes())
        except FileNotFoundError:
            return None

        states = set()

        for name, digests in entry["files"].items():
            path = Path(name)
            _temporary(path.resolve()).unlink(missing_ok=True)
            digest = _digest(path.read_bytes()) if path.exists() else None
            states.add(digests.index(digest) if digest in digests else None)

        if states == {0, 1}:
            return str(entry["backup"])

        self._path.unlink()

        return None
