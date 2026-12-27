"""List and extract archives with ``7z``, which knows each format that mods use."""

import re
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from gamma_gui.core.errors import AppError
from gamma_gui.core.ltx import printable
from gamma_gui.engine.web import CancelledError


class ArchiveFileError(AppError):
    """An archive cannot be read, or it is not safe."""


@dataclass(frozen=True)
class Entry:
    """One file of an archive."""

    # The name in the archive. A backslash in it is part of the name.
    name: str
    size: int
    # The CRC32 of the content, or None if the archive does not have it.
    crc: int | None

    @property
    def path(self) -> str:
        """The path that the author meant. Some programs write a backslash between folders."""
        return self.name.replace("\\", "/")


def _run(*arguments: str | Path) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(["7z", *arguments], stdin=subprocess.DEVNULL, capture_output=True, check=False)
    except FileNotFoundError:
        raise ArchiveFileError("the program is not installed: {}", "7z") from None


def list_archive(path: Path) -> list[Entry]:
    """Return each file of an archive. Refuse a path that leaves the archive, and a link."""
    # The empty password keeps the program from a question about an encrypted archive.
    result = _run("l", "-slt", "-ba", "-p", "-sccUTF-8", "--", path)

    if result.returncode != 0:
        raise ArchiveFileError("the archive is damaged: {}", path.name)

    entries = []

    # 7z writes a name that is no UTF-8 with the same bytes to the disk, so the plan must keep them.
    for block in re.split(r"\n(?=Path = )", result.stdout.decode("utf-8", "surrogateescape")):
        fields = dict(re.findall(r"^([A-Z][\w ]*) = (.*)$", block, re.MULTILINE))

        # The attributes start with letters, such as "D" or "RD" for a folder.
        letters, _, mode = fields.get("Attributes", "").partition(" ")
        is_folder = "D" in letters or fields.get("Folder") == "+"

        if "Path" not in fields or is_folder:
            continue

        entry = Entry(
            fields["Path"],
            int(fields.get("Size") or 0),
            int(fields["CRC"], 16) if fields.get("CRC") else None,
        )
        parts = entry.path.split("/")

        if (
            # A 7z file shows a link only by its mode.
            mode.startswith("l")
            or fields.get("Symbolic Link")
            or fields.get("Hard Link")
            or ".." in parts
            or re.match(r"/|[A-Za-z]:", entry.path)
        ):
            raise ArchiveFileError(
                "the archive {} holds an unsafe path: {}", path.name, printable(entry.name)
            )

        entries.append(entry)

    return entries


def read_entry(path: Path, entry: Entry) -> bytes:
    """Return the content of one file."""
    result = _run("e", "-so", "-p", "-spd", "--", path, entry.name)

    if result.returncode != 0:
        raise ArchiveFileError("the archive is damaged: {}", path.name)

    return result.stdout


def extract(
    path: Path, folder: Path, names: Iterable[str] = (), stopped: Callable[[], bool] = lambda: False
) -> None:
    """Extract the archive, or only some entries, into an empty folder. Each file keeps the name of its entry.

    A large archive takes minutes, so ``stopped`` can end the work before that.
    """
    # The option "-spd" turns off the wildcards in names.
    command = ["7z", "x", "-y", "-p", "-spd", f"-o{folder}", "--", str(path), *names]

    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    except FileNotFoundError:
        raise ArchiveFileError("the program is not installed: {}", "7z") from None

    with process:
        while True:
            try:
                status = process.wait(0.2)
                break
            except subprocess.TimeoutExpired:
                if stopped():
                    process.terminate()
                    raise CancelledError("the work was stopped") from None

    if status != 0:
        raise ArchiveFileError("the archive is damaged: {}", path.name)


def is_intact(path: Path) -> bool:
    """Whether each file of the archive has the content that its CRC names."""
    return _run("t", "-p", "--", path).returncode == 0
