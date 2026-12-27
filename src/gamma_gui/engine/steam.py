"""The entry of Mod Organizer in Steam: whether it is ready, how to add it, and how to start it.

The app reads only ``shortcuts.vdf`` and the folder of the prefix. Steam itself writes its files.
"""

import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from urllib.parse import quote

from gamma_gui.config import Config
from gamma_gui.core.install import Install
from gamma_gui.engine.shortcuts import SteamError, integer, number_of, read_shortcuts

# The game needs these Windows components. The list and its order come from the guide of v1ld.
COMPONENTS = ("d3dcompiler_47", "d3dx10", "d3dx11_43", "d3dx9", "dx8vb", "quartz", "vcrun2022")
# Its old file from Microsoft often fails, and the game works without it.
OPTIONAL = "cmd"
TOOLS = ("protontricks", "winetricks")

# Steam accepts a new entry only while this file exists, and deletes it then.
PERMISSION = Path("/tmp/addnonsteamgamefile")
_ROOTS = (".steam/root", ".steam/steam", ".local/share/Steam", ".steam/debian-installation")
_PREFIX_FILES = ("version", "config_info", "pfx/user.reg")
_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]+)|(.))")


class Organizer(Enum):
    """What the first start of Mod Organizer left behind."""

    NEW = "new"
    OTHER_FOLDER = "other folder"
    READY = "ready"


@dataclass(frozen=True)
class Entry:
    """One entry of the library for a program that is not from Steam."""

    root: Path
    number: int
    last_played: int = 0
    # The library with the entry. It is not there if two accounts have the entry and none is the last one used.
    file: Path | None = field(default=None, repr=False)

    @property
    def prefix(self) -> Path:
        """The folder that Proton makes at the first start."""
        return self.root / "steamapps/compatdata" / str(self.number)

    @property
    def address(self) -> str:
        """The address that starts the entry."""
        return f"steam://rungameid/{self.number << 32 | 0x02000000}"

    @property
    def is_ready(self) -> bool:
        """Whether Proton made the prefix."""
        return all((self.prefix / name).is_file() for name in _PREFIX_FILES)

    @property
    def proton(self) -> str:
        """The name of the Proton that made the prefix, or its version."""
        # The version is the same text for different kinds of Proton, so the path is better.
        found = re.search(r"/(?:common|compatibilitytools\.d)/([^/\n]+)/", _text(self.prefix / "config_info"))

        return found[1] if found else _text(self.prefix / "version").strip()

    @property
    def components(self) -> frozenset[str]:
        """The components that winetricks installed. It logs each one after its success."""
        return frozenset(line.strip() for line in _text(self.prefix / "pfx/winetricks.log").splitlines())


@dataclass(frozen=True)
class Setup:
    """The state of each step."""

    root: Path | None = None
    entry: Entry | None = None
    # How many entries of the library start this Mod Organizer.
    entries: int = 0
    # Whether the first start in Steam is done, and the Proton of it. Two states must differ after that start.
    has_prefix: bool = False
    proton: str = ""
    missing_tools: tuple[str, ...] = ()
    missing: tuple[str, ...] = COMPONENTS
    has_optional: bool = False
    organizer: Organizer = Organizer.NEW
    # The folder of the game that Mod Organizer uses, if it is another one.
    other_folder: str = ""

    @property
    def is_done(self) -> bool:
        """Whether no step is left. A missing optional component does not count."""
        return self.has_prefix and not self.missing and self.organizer is Organizer.READY

    @property
    def works_without(self) -> bool:
        """Whether Mod Organizer ran before without an entry of Steam, so that the user has another way."""
        return self.entry is None and self.organizer is Organizer.READY


def _text(path: Path) -> str:
    try:
        return path.read_text("utf-8", "replace")
    except OSError:
        return ""


def _is_program(command: str, program: Path) -> bool:
    try:
        return os.path.samefile(command.strip().strip('"'), program)
    except OSError, ValueError:
        return False


def find_entries(root: Path, install: Install) -> list[Entry]:
    """Return the entries that start Mod Organizer of this install, the best one first."""
    program = install.gamma / "ModOrganizer.exe"
    found: dict[int, Entry] = {}

    for file, shortcut in read_shortcuts(root):
        if not _is_program(str(shortcut.get("exe", "")), program):
            continue

        entry = Entry(root, number_of(shortcut), integer(shortcut.get("lastplaytime")), file)
        other = found.get(entry.number)

        # Two accounts can have the same number. The app changes only the library that is in use.
        if other and other.file != entry.file and other.last_played == entry.last_played:
            entry = replace(entry, file=None)
        elif other and other.last_played > entry.last_played:
            entry = other

        found[entry.number] = entry

    return sorted(found.values(), key=lambda entry: (entry.is_ready, entry.last_played), reverse=True)


def find_root() -> Path | None:
    """Return the folder of Steam from the settings of the app or from the usual places."""
    if chosen := Config.load().steam:
        folders = [Path(chosen).expanduser()]
    else:
        folders = [Path.home() / name for name in _ROOTS]

    return next((folder.resolve() for folder in folders if (folder / "steamapps").is_dir()), None)


def windows_path(path: Path) -> str:
    """Return a path in the form that a Windows program shows under Proton."""
    return "Z:" + str(path.absolute()).replace("/", "\\")


def _unescape(value: str) -> str:
    """Decode a value of the settings format of Qt."""
    value = value.strip().strip('"')
    packed = re.fullmatch(r"@ByteArray\((.*)\)", value)
    text = _ESCAPE.sub(
        lambda found: chr(int(found[1], 16)) if found[1] else found[2], packed[1] if packed else value
    )

    if packed:
        try:
            return text.encode("latin-1").decode("utf-8", "replace")
        except UnicodeEncodeError:
            # The file holds the letters themselves.
            return text

    return text


def _organizer(install: Install) -> tuple[Organizer, str]:
    found = re.search(r"^gamePath=(.+)$", _text(install.gamma / "ModOrganizer.ini"), re.MULTILINE)

    if found is None:
        return Organizer.NEW, ""

    folder = _unescape(found[1])
    path = Path(re.sub(r"^[zZ]:", "", folder.replace("\\", "/")))

    if str(path).casefold() == str(install.anomaly.absolute()).casefold():
        return Organizer.READY, ""

    try:
        same = os.path.samefile(path, install.anomaly)
    except OSError, ValueError:
        same = False

    return (Organizer.READY, "") if same else (Organizer.OTHER_FOLDER, folder)


def look(install: Install) -> Setup:
    """Read the state of each step. This writes nothing."""
    root = find_root()
    entries = find_entries(root, install) if root else []
    entry = entries[0] if entries else None
    present = entry.components if entry else frozenset()
    organizer, other = _organizer(install)

    return Setup(
        root=root if shutil.which("steam") or entry else None,
        entry=entry,
        entries=len(entries),
        has_prefix=entry is not None and entry.is_ready,
        proton=entry.proton if entry and entry.is_ready else "",
        missing_tools=tuple(name for name in TOOLS if shutil.which(name) is None),
        missing=tuple(name for name in COMPONENTS if name not in present),
        has_optional=OPTIONAL in present,
        organizer=organizer,
        other_folder=other,
    )


def steam_runs(proc: Path = Path("/proc")) -> bool:
    """Whether the window or the background part of Steam runs."""
    number = _text(Path.home() / ".steam/steam.pid").strip()

    return number.isdecimal() and _text(proc / number / "comm").startswith("steam")


def _open(address: str) -> None:
    if not steam_runs():
        # Without this, the command starts the whole program below the app, and the request can get lost.
        raise SteamError("start Steam first")

    try:
        subprocess.Popen(
            ["steam", address],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as error:
        raise SteamError("the program {} is missing", "steam") from error


def start(entry: Entry) -> None:
    """Start Mod Organizer in Steam."""
    _open(entry.address)


@dataclass
class Adding:
    """A request to Steam for a new entry."""

    install: Install
    root: Path
    # How long the entry can take before the user gets the instructions.
    limit: float = 30.0
    pause: float = 0.5
    stopped: Callable[[], bool] = field(default=lambda: False)

    def run(self) -> Entry | None:
        """Ask Steam for the entry and wait for it. Return None if it did not appear in time."""
        if entries := find_entries(self.root, self.install):
            return entries[0]

        made = self._permit()

        try:
            _open(f"steam://addnonsteamgame/{quote(str(self.install.gamma / 'ModOrganizer.exe'), safe='')}")
            end = time.monotonic() + self.limit

            while not self.stopped():
                if entries := find_entries(self.root, self.install):
                    return entries[0]

                if time.monotonic() >= end:
                    break

                time.sleep(self.pause)

            return None
        finally:
            if made:
                PERMISSION.unlink(missing_ok=True)

    def _permit(self) -> bool:
        try:
            PERMISSION.touch(exist_ok=False)
        except OSError:
            # It exists, or the folder is not writable. The wait shows whether Steam accepts the request.
            return False

        return True
