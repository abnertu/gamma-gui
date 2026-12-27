"""The free space of the disks, asked before the work starts."""

import shutil
from collections.abc import Mapping
from pathlib import Path

from gamma_gui.core.errors import AppError


class SpaceError(AppError):
    """A disk has too little space."""


def _existing(path: Path) -> Path:
    while not path.exists():
        path = path.parent

    return path


def _free(path: Path) -> int:
    return shutil.disk_usage(path).free


def by_disk(needs: Mapping[Path, int]) -> dict[Path, int]:
    """Add the bytes of the folders that are on one disk. The first folder names the disk."""
    disks: dict[int, Path] = {}
    found: dict[Path, int] = {}

    for path, size in needs.items():
        first = disks.setdefault(_existing(path).stat().st_dev, path)
        found[first] = found.get(first, 0) + size

    return found


def require_space(needs: Mapping[Path, int]) -> None:
    """Raise an error if a disk cannot take the bytes of its folders."""
    for path, size in by_disk(needs).items():
        if _free(_existing(path)) < size:
            raise SpaceError(
                "the disk of {} has too little space: the work needs {} GB", path, f"{size / 1e9:.1f}"
            )
