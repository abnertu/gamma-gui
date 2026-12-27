"""The definition of GAMMA: which mods it has, and where each one comes from.

The rules derive from ``launcher/mods/__init__.py`` of gamma-launcher 3.1 by Mord3rca (GPL-3.0-only).
"""

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from gamma_gui.core.errors import AppError
from gamma_gui.core.ltx import printable

_HOSTS = {"moddb.com": "moddb", "www.moddb.com": "moddb", "github.com": "github"}
_MD5 = re.compile(r"[0-9a-f]{32}")
# The definition keeps these two lines for its own installer, and ships the files as addons.
_SKIPPED_NAME = "164- Hunger Thirst Sleep UI 0.71 - xcvb"
_SKIPPED_TITLE = "FDDA Redone Fixes"
# This start page gives a dummy file. With an info page on GitHub, a repository has the real files.
_DUMMY = "/addons/start/222467"


class DefinitionError(AppError):
    """The definition of GAMMA holds something that the app does not accept."""


@dataclass(frozen=True)
class Mod:
    """One mod of the list, with the folder that it goes to."""

    folder: str
    title: str
    url: str
    info: str
    # The folders of the archive that hold parts of the mod, besides its root.
    parts: tuple[str, ...] = ()
    file_name: str | None = None
    md5: str | None = None

    @property
    def host(self) -> str:
        """The site of the file: ``moddb`` or ``github``."""
        return _HOSTS[urlsplit(self.url).netloc]


@dataclass(frozen=True)
class Definition:
    """The mods to install, and the folders of Mod Organizer that only separate them."""

    mods: list[Mod]
    separators: list[str]
    # Each name and state of the shipped list, from the top of the file to its end.
    states: dict[str, bool] = field(default_factory=dict)


def is_safe(path: str) -> bool:
    """Whether a relative path stays inside its folder on each system."""
    return (
        bool(path)
        and not re.search(r'[\0-\x1f\\:*?"<>|]', path)
        and not {"", ".", ".."} & set(path.split("/"))
    )


def read_states(text: str) -> dict[str, bool]:
    """Return the state of each mod of a ``modlist.txt``."""
    lines = (line for line in text.lstrip("\ufeff").splitlines() if line[:1] in ("+", "-"))

    return {line[1:].strip(): line[0] == "+" for line in lines}


def _read_line(line: str) -> tuple[str, Mod]:
    fields = line.split("\t")

    if len(fields) < 4:
        raise DefinitionError("the list of GAMMA has an unknown line: {}", printable(line))

    url, places, author, title = fields[:4]
    parts = () if places == "0" else tuple(place.replace("\\", "/").strip("/") for place in places.split(":"))
    extra = " ".join(fields[5:]).split()
    md5 = next((value for value in extra if _MD5.fullmatch(value)), None)
    name = next((value for value in extra if value != md5), None)
    info = fields[4].strip() if len(fields) > 4 else ""

    if urlsplit(url).scheme != "https" or urlsplit(url).netloc not in _HOSTS:
        raise DefinitionError("the list of GAMMA names an unknown site: {}", printable(url))

    # Each file of GitHub is below an owner and a repository.
    if urlsplit(url).netloc == "github.com" and len(urlsplit(url).path.strip("/").split("/")) < 3:
        raise DefinitionError("the list of GAMMA has an unknown line: {}", printable(line))

    # An empty part means the root, which counts in any case.
    parts = tuple(part for part in parts if part)

    if not all(is_safe(part) for part in parts) or (name and (not is_safe(name) or "/" in name)):
        raise DefinitionError("the list of GAMMA names an unsafe path: {}", printable(line))

    return f"{title}{author}", Mod("", title.strip(), url, info, parts, name, md5)


def read_definition(list_text: str, states_text: str) -> Definition:
    """Match the lines of ``modpack_maker_list.txt`` with the names of ``modlist.txt``."""
    states = read_states(states_text)

    for name in states:
        if not is_safe(name) or "/" in name:
            raise DefinitionError("the list of GAMMA names an unsafe path: {}", printable(name))

    lines = [_read_line(line) for line in list_text.splitlines() if "\t" in line and not line.startswith(" ")]
    found: dict[str, Mod] = {}

    # The full name decides first. A title alone can be part of the name of another mod.
    for full in (True, False):
        for name in [name for name in states if name not in found]:
            for line in lines:
                if (line[0] if full else line[1].title) in name:
                    found[name] = line[1]
                    lines.remove(line)

                    break

    mods = [
        Mod(name, mod.title, mod.url, mod.info, mod.parts, mod.file_name, mod.md5)
        for name, mod in ((name, found.get(name)) for name in states)
        if mod is not None
        and "separator" not in name
        and name != _SKIPPED_NAME
        and mod.title != _SKIPPED_TITLE
        and not (_DUMMY in mod.url and "github.com" in mod.info)
    ]

    return Definition(mods, [name for name in states if "separator" in name], states)
