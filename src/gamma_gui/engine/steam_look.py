"""The name, the icon, the pictures and the launch options of the entry in Steam.

Steam keeps its library in memory and writes the file itself, so the app writes only while Steam is closed.
"""

import hashlib
import os
import re
import shutil
import tempfile
import time
import unicodedata
import zlib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from threading import Event

from gamma_gui.core.backups import state_folder
from gamma_gui.core.identity import pack_folder
from gamma_gui.engine.shortcuts import (
    SteamError,
    change_entry,
    integer,
    number_of,
    read_shortcuts,
    require_one,
)
from gamma_gui.engine.steam import Entry, steam_runs
from gamma_gui.engine.web import CancelledError

# Control characters, ends of lines, and halves of a character that no file can hold.
_BAD_SIGNS = {"Cc", "Zl", "Zp", "Cs"}
DEFAULT_NAME = "S.T.A.L.K.E.R. GAMMA"
_FILE_NAME = "ModOrganizer.exe"
ART = Path(__file__).parents[1] / "art"
# The pictures of Steam, with the end of their file names after the number of the entry.
PICTURES = {"cover": "p", "banner": "", "background": "_hero", "logo": "_logo"}
_FORMATS = (".png", ".jpg", ".jpeg", ".webp")
_MAXIMUM_SIZE = 20 * 1024 * 1024
_MAXIMUM_NAME = 200
_MAXIMUM_OPTIONS = 2000
_NEWEST_BACKUPS = 5
_POLL = 0.5
PROCESSES = Path("/proc")


class SteamOpenError(SteamError):
    """Steam started again before the write."""


@dataclass(frozen=True)
class Present:
    """What the entry has now."""

    name: str
    icon: Path | None
    pictures: dict[str, Path]
    # An old entry gets its number from its name, so the name has to stay.
    can_rename: bool


@dataclass(frozen=True)
class Look:
    """What the user wants. A part that is not there stays as it is."""

    name: str | None = None
    icon: Path | None = None
    pictures: dict[str, Path] = field(default_factory=dict)


@dataclass(frozen=True)
class Plan:
    """The changes of a look, with the content of the files, so that they can move before the write."""

    entry: Entry
    name: str | None
    icon: bytes | None
    pictures: dict[str, bytes]
    # Whether the user wants another name, but the entry cannot have one.
    keeps_name: bool = False
    # The new launch options, and the ones that the user saw.
    options: str | None = None
    old_options: str = ""

    @property
    def is_empty(self) -> bool:
        """Whether nothing changes."""
        return self.name is None and self.icon is None and self.options is None and not self.pictures


def hide_account(text: str) -> str:
    """Remove the number of the account, which is private."""
    return re.sub(r"userdata/\d+", "userdata/…", text)


def is_steam_open() -> bool:
    """Whether a process of Steam is left. It can still write its files at its end."""
    if steam_runs(PROCESSES):
        return True

    for folder in PROCESSES.glob("[0-9]*"):
        try:
            if folder.stat().st_uid == os.getuid() and (folder / "comm").read_text(
                "utf-8", "replace"
            ).strip() in ("steam", "steamwebhelper"):
                return True
        except OSError:
            # The process ended.
            continue

    return False


def _grid(entry: Entry) -> Path:
    if entry.file is None:
        raise SteamError("two accounts of Steam have this entry, and the app cannot tell which one you use")

    return entry.file.parent / "grid"


def _files(entry: Entry, part: str) -> list[Path]:
    """Return the files of one picture. More than one format can be there."""
    return [path for path in _places(entry, part) if path.is_file()]


def _places(entry: Entry, part: str) -> list[Path]:
    return [_grid(entry) / f"{entry.number}{PICTURES[part]}{ending}" for ending in _FORMATS]


def _links(entry: Entry, part: str) -> dict[Path, str]:
    """Return the pictures that are links, also without a target, with the text of each link."""
    return {path: os.readlink(path) for path in _places(entry, part) if path.is_symlink()}


def read_present(entry: Entry) -> Present:
    """Read the present look. This writes nothing."""
    pictures = {part: files[0] for part in PICTURES if (files := _files(entry, part))}
    own = [
        shortcut
        for file, shortcut in read_shortcuts(entry.root)
        if file == entry.file and number_of(shortcut) == entry.number
    ]
    require_one(len(own))
    icon = own[0].get("icon")
    path = Path(icon) if isinstance(icon, str) and icon else None
    # Steam shows nothing for an icon that is not there any more.
    path = path if path and path.is_file() else None

    return Present(str(own[0].get("appname", "")), path, pictures, bool(integer(own[0].get("appid"))))


def default_look(present: Present) -> Look:
    """Return the look of the app for each part that is still empty."""
    return Look(
        name=DEFAULT_NAME if present.name == _FILE_NAME and present.can_rename else None,
        icon=None if present.icon else ART / "icon.png",
        pictures={part: ART / f"{part}.png" for part in PICTURES if part not in present.pictures},
    )


def check_name(name: str) -> str:
    """Return the name without the spaces at its ends. Raise an error if Steam cannot show it."""
    name = name.strip()

    if (
        not name
        or len(name) > _MAXIMUM_NAME
        or any(unicodedata.category(sign) in _BAD_SIGNS for sign in name)
    ):
        raise SteamError("the name must be one line with 1 to {} characters", _MAXIMUM_NAME)

    return name


def _ending(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        return ".png"

    return ".jpg" if data.startswith(b"\xff\xd8\xff") else ""


def read_picture(path: Path) -> bytes:
    """Return the content of a picture that Steam can show."""
    try:
        # A read of a pipe or a device can wait or go on forever.
        if not path.is_file():
            raise SteamError("the picture is not readable: {}", hide_account(str(path)))

        with path.open("rb") as file:
            data = file.read(_MAXIMUM_SIZE + 1)
    except OSError as error:
        raise SteamError("the picture is not readable: {}", hide_account(str(path))) from error

    if len(data) > _MAXIMUM_SIZE:
        raise SteamError("the picture is larger than 20 MB: {}", hide_account(str(path)))

    if not _ending(data):
        raise SteamError("the file is no PNG or JPEG picture: {}", hide_account(str(path)))

    return data


def _content(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _icon_path(data: bytes) -> Path:
    # Steam sees another icon only under another path, and two entries can have different icons.
    return pack_folder().parent / "steam-icons" / f"{hashlib.sha256(data).hexdigest()[:16]}{_ending(data)}"


def with_name(plan: Plan, wanted: str | None) -> Plan:
    """Return the plan with another name. This reads no picture."""
    present = read_present(plan.entry)
    name = None if wanted is None else check_name(wanted)
    name = None if name == present.name else name

    return replace(
        plan,
        name=name if present.can_rename else None,
        keeps_name=name is not None and not present.can_rename,
    )


def prepare(entry: Entry, look: Look) -> Plan:
    """Read and check all parts of a look. Leave out what is there already."""
    present = read_present(entry)
    icon = None if look.icon is None else read_picture(look.icon)

    if icon is not None and present.icon == _icon_path(icon):
        icon = None

    pictures = {part: read_picture(path) for part, path in look.pictures.items()}

    pictures = {
        part: data
        for part, data in pictures.items()
        if part not in present.pictures or _content(present.pictures[part]) != data
    }

    return with_name(Plan(entry, None, icon, pictures), look.name)


def _read_options(entry: Entry) -> str:
    """Return the present launch options from the file."""
    own = [
        shortcut
        for file, shortcut in read_shortcuts(entry.root)
        if file == entry.file and number_of(shortcut) == entry.number
    ]
    require_one(len(own))
    options = own[0].get("launchoptions")

    if not isinstance(options, str):
        raise SteamError(
            "Steam has no field for the launch options of this entry yet. Set any launch option in its "
            "properties in Steam one time"
        )

    return options


def prepare_options(entry: Entry, text: str) -> Plan:
    """Check new launch options. ``entry`` holds the ones that the user saw."""
    # Without this, two accounts with the same entry give another reason.
    _grid(entry)
    text = text.strip()

    if len(text) > _MAXIMUM_OPTIONS or any(unicodedata.category(sign) in _BAD_SIGNS for sign in text):
        raise SteamError("the launch options must be one line with up to {} characters", _MAXIMUM_OPTIONS)

    _require_options(entry, entry.options)

    return Plan(
        entry,
        None,
        None,
        {},
        options=None if text == entry.options.strip() else text,
        old_options=entry.options,
    )


def _require_options(entry: Entry, seen: str) -> None:
    if _read_options(entry) != seen:
        raise SteamError("the launch options changed in Steam in the meantime. Look at them again")


def _require_closed() -> None:
    if is_steam_open():
        raise SteamOpenError("exit Steam first")


def _backup_number(folder: Path) -> int:
    number = folder.name.partition("_")[0]

    return int(number) if number.isdecimal() else 0


def _backups(store: Path) -> list[Path]:
    """Return the full backups in a folder, the oldest one first."""
    return sorted((text.parent for text in store.glob("*/where.txt")), key=_backup_number)


class _Writer:
    """Write one plan, or put all back."""

    def __init__(self, plan: Plan, file: Path) -> None:
        self._plan = plan
        self._file = file
        # The file can be a link to another place, and the link has to stay.
        self._target = file.resolve()
        self._grid = _grid(plan.entry)
        # Two accounts can have the same number, and the path keeps their backups apart.
        store = f"{plan.entry.number}-{zlib.crc32(os.fsencode(file)):08x}"
        self._store = state_folder() / "steam" / store
        # The clock can go back, so a number keeps the order of the backups.
        last = max((_backup_number(path) for path in _backups(self._store)), default=0)
        self.backup = self._store / f"{last + 1:06}_{datetime.now():%Y-%m-%d_%H-%M-%S-%f}"
        self._old = [path for part in plan.pictures for path in _files(plan.entry, part)]
        # A picture can be a link to the only copy of the user, so the app never writes through it.
        self._links = {
            path: text for part in plan.pictures for path, text in _links(plan.entry, part).items()
        }
        self._new: list[Path] = []
        self._parts: list[Path] = []
        self._removed: list[Path] = []

    def write(self) -> None:
        _require_closed()
        # Steam writes the file at its end, so only now it has its last content.
        before = self._file.read_bytes()
        icon = None if self._plan.icon is None else _icon_path(self._plan.icon)

        if self._plan.options is not None:
            _require_options(self._plan.entry, self._plan.old_options)

        after = change_entry(before, self._plan.entry.number, self._plan.name, icon, self._plan.options)

        try:
            self._save(before)

            # A stop of the computer in the middle of a write leaves such files.
            for path in [*self._grid.glob(".gamma-gui-*"), *self._target.parent.glob(".gamma-gui-*")]:
                path.unlink(missing_ok=True)

            if icon and self._plan.icon is not None:
                self._store_icon(icon, self._plan.icon)

            _require_closed()
            staged = {part: self._stage(self._grid, data) for part, data in self._plan.pictures.items()}
            library = self._stage(self._target.parent, after)
            library.chmod(self._target.stat().st_mode & 0o777)

            for part, source in staged.items():
                _require_closed()
                self._replace(part, source)

            _require_closed()

            if self._file.read_bytes() != before:
                raise SteamError("another program changed the library of Steam. Try again")

            library.replace(self._target)
        except BaseException as error:
            self._undo(error)
            raise

        self._remove_old_backups()

    def _save(self, library: bytes) -> None:
        self._store.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.backup.mkdir(mode=0o700)
        (self.backup / self._file.name).write_bytes(library)

        for path in self._old:
            shutil.copy2(path, self.backup / path.name)

        # A folder without this text is no full backup.
        text = f"{self._file.name} belongs into {self._file.parent}\nThe pictures belong into {self._grid}\n"
        text += "".join(f"{path.name} was a link to {target}\n" for path, target in self._links.items())
        (self.backup / "where.txt").write_text(text, "utf-8", "surrogateescape")

    def _store_icon(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)

        if not path.is_file() or path.read_bytes() != data:
            self._stage(path.parent, data).replace(path)

    def _stage(self, folder: Path, data: bytes) -> Path:
        folder.mkdir(exist_ok=True)

        with tempfile.NamedTemporaryFile(dir=folder, prefix=".gamma-gui-", delete=False) as part:
            self._parts.append(Path(part.name))
            part.write(data)
            part.flush()
            os.fsync(part.fileno())

        path = Path(part.name)
        path.chmod(0o644)

        return path

    def _replace(self, part: str, source: Path) -> None:
        for path in _places(self._plan.entry, part):
            if path in self._old or path in self._links:
                self._removed.append(path)
                path.unlink()

        ending = _ending(self._plan.pictures[part])
        target = self._grid / f"{self._plan.entry.number}{PICTURES[part]}{ending}"
        self._new.append(target)
        source.replace(target)

    def _undo(self, reason: BaseException) -> None:
        try:
            for path in [*self._parts, *self._new]:
                path.unlink(missing_ok=True)

            for path in self._removed:
                if path in self._links:
                    path.symlink_to(self._links[path])
                else:
                    shutil.copy2(self.backup / path.name, path)
        except OSError as error:
            raise SteamError(
                "the write failed, and the old pictures are not all back. They are in {}", self.backup
            ) from (reason if isinstance(reason, Exception) else error)

        # Nothing changed, so this backup would only push out a useful one.
        shutil.rmtree(self.backup, ignore_errors=True)

    def _remove_old_backups(self) -> None:
        for folder in _backups(self._store)[1:-_NEWEST_BACKUPS]:
            shutil.rmtree(folder, ignore_errors=True)


def _write(plan: Plan) -> Path:
    if plan.entry.file is None:
        raise SteamError("two accounts of Steam have this entry, and the app cannot tell which one you use")

    writer = _Writer(plan, plan.entry.file)

    try:
        writer.write()
    except OSError as error:
        raise SteamError("nothing was changed in Steam: {}", hide_account(str(error))) from error

    return writer.backup


def apply(plan: Plan, cancelled: Event, wait: Callable[[], None] = lambda: None) -> Path:
    """Wait for the end of Steam, then write all. Return the folder of the backup.

    ``wait`` gets one call if Steam is open. A cancel counts only during the wait.
    """
    told = False

    while True:
        while is_steam_open():
            if not told:
                wait()
                told = True

            if cancelled.wait(_POLL):
                raise CancelledError("the work was stopped")

        if cancelled.is_set():
            raise CancelledError("the work was stopped")

        with suppress(SteamOpenError):
            return _write(plan)

        time.sleep(_POLL)
