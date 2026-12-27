"""The settings file of Mod Organizer 2: which folder of the game it names, and its first content."""

import os
import re
from enum import Enum
from pathlib import Path

from gamma_gui.core.install import Install

VERSION = "2.5.2"
_FILE = "ModOrganizer.ini"
_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]+)|(.))")
# Windows separates its search paths with ";", so Mod Organizer does not find its own libraries in such a folder.
_FORBIDDEN = re.compile(r'[\x00-\x1f"*?<>|\\:;]')
_DIGITS = frozenset(b"0123456789abcdefABCDEF")


class Organizer(Enum):
    """What the settings file of Mod Organizer says."""

    NEW = "new"
    OTHER_FOLDER = "other folder"
    READY = "ready"


def windows_path(path: Path) -> str:
    """Return a path in the form that a Windows program shows under Proton."""
    return "Z:" + str(path.absolute()).replace("/", "\\")


def _read(install: Install) -> str:
    try:
        return (install.gamma / _FILE).read_text("utf-8", "replace")
    except OSError:
        return ""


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


def _escape(value: str) -> str:
    """Encode a path for the settings format of Qt."""
    text, after_number = "", False

    for byte in value.encode():
        # Qt reads each hex digit after a number as a part of it.
        after_number = byte > 0x7E or (after_number and byte in _DIGITS)
        text += f"\\x{byte:x}" if after_number else chr(byte).replace("\\", r"\\")

    # Without the quotes, a comma makes a list of the value.
    return f'"@ByteArray({text})"'


def read_folder(install: Install) -> tuple[Organizer, str]:
    """Return whether Mod Organizer uses the folder of the game, and the name of another folder."""
    found = re.search(r"^gamePath=(.+)$", _read(install), re.MULTILINE)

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


def did_run(install: Install) -> bool:
    """Whether Mod Organizer ran with its settings file. The first content has no list of programs."""
    return "\n[customExecutables]" in _read(install)


def read_programs(install: Install) -> list[str]:
    """Return the names of the game's own programs that Mod Organizer can start."""
    return re.findall(r"^\d+\\title=(Anomaly \(DX[\w-]+\))\s*$", _read(install), re.MULTILINE)


def first_settings(install: Install, profile: str) -> bytes | None:
    """Return the settings that spare the user the questions of the first start.

    Return None for a folder that a Windows program cannot use.
    """
    for folder in (install.anomaly, install.gamma):
        if any(_FORBIDDEN.search(part) for part in folder.absolute().parts[1:]):
            return None

    try:
        value = _escape(windows_path(install.anomaly))
    except UnicodeEncodeError:
        # The name of the folder is no text.
        return None

    lines = (
        "[General]",
        "gameName=STALKER Anomaly",
        f"selected_profile=@ByteArray({profile})",
        f"gamePath={value}",
        # Without the version, Mod Organizer takes the file for an old one and asks about its categories.
        f"version={VERSION}",
        "first_start=false",
    )

    return "".join(f"{line}\r\n" for line in lines).encode()
