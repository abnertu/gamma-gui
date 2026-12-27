"""The complete content of one version of GAMMA: the source of each file in ``mods`` and ``anomaly``.

The order of the layers and the text of ``meta.ini`` derive from ``launcher/commands/install.py`` and
``launcher/mods/installer`` of gamma-launcher 3.1 by Mord3rca (GPL-3.0-only).
"""

import zlib
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from gamma_gui.core.errors import AppError
from gamma_gui.engine.archive import Entry, list_archive, read_entry
from gamma_gui.engine.definition import Definition, Mod, read_definition
from gamma_gui.engine.plan import FOMOD, merge, plan_archive, read_fomod
from gamma_gui.engine.repos import DEFINITION, GUNSLINGER, LARGE, REPOS, SETUP, Blob, Repo

LIST = "G.A.M.M.A/modpack_data/modpack_maker_list.txt"
STATES = "G.A.M.M.A/modpack_data/modlist.txt"
PATCHES = "G.A.M.M.A/modpack_patches"
ADDONS = "G.A.M.M.A/modpack_addons"
ANOMALY_ARCHIVE = "Anomaly-1.5.3-Full.2.7z"
GUNSLINGER_FOLDER = "312- Gunslinger Guns for Anomaly - Teivazcz & Gunslinger Team"
OPTIONS = "gamedata/configs/axr_options.ltx"
# The user, the game or ReShade write these files. The merge has its own rules for them.
_PERSONAL = ("appdata/user.ltx", "bin/reshade.ini")

_MOD_INI = """[General]
gameName=stalkeranomaly
modid=0
ignoredversion={name}
version={name}
newestversion={name}
category="-1,"
nexusFileStatus=1
installationFile={name}
repository=
comments=
notes=
nexusDescription=
url={url}
hasCustomURL=true
lastNexusQuery=
lastNexusUpdate=
nexusLastModified=2021-11-09T18:10:18Z
converted=false
validated=false
color=@Variant(\\0\\0\\0\\x43\\0\\xff\\xff\\0\\0\\0\\0\\0\\0\\0\\0)
tracked=0

[installedFiles]
1\\modid=0
1\\fileid=0
size=1
"""
_SEPARATOR_INI = """[General]
modid=0
version=
newestVersion=
category=0
installationFile=

[installedFiles]
size=0
"""


class UnknownVersionError(AppError):
    """The app does not know the installed version of GAMMA."""


@dataclass(frozen=True)
class Source:
    """Where the content of one file comes from."""

    kind: Literal["archive", "repo", "text"]
    # The name of the archive in the cache, or the name of the repository.
    holder: str
    # The name in the archive, the number of the content in the repository, or the text itself.
    key: str
    size: int
    # The CRC32 of a file of an archive or of a text.
    crc: int | None = None

    @property
    def digest(self) -> str:
        """A text that differs when the content differs."""
        return self.key if self.kind == "repo" else f"{self.crc}:{self.size}"


Files = dict[str, Source]


@dataclass(frozen=True)
class Layout:
    """All files of one version."""

    commits: dict[str, str]
    # The archive of each mod folder: its name in the cache.
    archives: dict[str, str]
    mods: dict[str, Files]
    # The files directly in the folder mods.
    loose: Files
    anomaly: Files
    # The mods whose archive is not in the cache.
    missing: list[str] = field(default_factory=list)


def is_personal(path: str) -> bool:
    """Whether a file of a mod or of Anomaly holds values of the user."""
    return path.casefold() in (OPTIONS, *_PERSONAL)


def text_source(text: str) -> Source:
    """Return the source of a file that the app writes itself."""
    return Source("text", "", text, len(text.encode()), zlib.crc32(text.encode()))


def _folders(files: Files) -> dict[str, Files]:
    found: dict[str, Files] = {}

    for path, source in files.items():
        folder, separator, inner = path.partition("/")

        if separator:
            found.setdefault(folder, {})[inner] = source

    return found


def _sources(repo: Repo, blobs: Mapping[str, Blob]) -> Files:
    return {path: Source("repo", repo.name, blob.sha, blob.size) for path, blob in blobs.items()}


def _gunslinger(files: Files) -> Files:
    found = {}

    for path, source in files.items():
        parts = path.split("/")

        for index, part in enumerate(parts[:-1]):
            if part == "gamedata":
                found["/".join(parts[index:])] = source

    return found


def archive_files(path: Path, parts: Iterable[str]) -> Files:
    """Return the files that a mod takes from its archive."""
    entries = list_archive(path)
    fomod = next((entry for entry in entries if entry.path == FOMOD), None)
    directives = read_fomod(read_entry(path, fomod)) if fomod else {}

    def source(entry: Entry) -> Source:
        return Source("archive", path.name, entry.name, entry.size, entry.crc)

    return {target: source(entry) for target, entry in plan_archive(entries, parts, directives).items()}


def read_mods(repo: Repo, commit: str) -> Definition:
    """Return the mods that a commit of the definition names."""
    return read_definition(repo.text(commit, LIST), repo.text(commit, STATES))


def build(cache: Path, commits: dict[str, str], archive_of: Callable[[Mod], str | None]) -> Layout:
    """Return the content of a version. ``archive_of`` names the file of a mod in the cache."""
    repos = {name: Repo(name, cache) for name in REPOS}
    trees = [
        (DEFINITION, ADDONS),
        (DEFINITION, PATCHES),
        (SETUP, "modpack_addons"),
        (SETUP, "modpack_patches"),
        (LARGE, ""),
        (GUNSLINGER, ""),
    ]
    definition = read_mods(repos[DEFINITION], commits[DEFINITION])
    archives = {mod.folder: name for mod in definition.mods if (name := archive_of(mod))}

    def from_archive(mod: Mod) -> Files:
        name = archives.get(mod.folder)

        if name is None or not (cache / name).is_file():
            return {}

        files = archive_files(cache / name, mod.parts)

        return files | {"meta.ini": text_source(_MOD_INI.format(name=name, url=mod.info or mod.url))}

    with ThreadPoolExecutor() as pool:
        blobs = pool.map(
            lambda tree: _sources(repos[tree[0]], repos[tree[0]].files(commits[tree[0]], tree[1])), trees
        )
        addons, patches, old_addons, old_patches, large, gunslinger = blobs
        base = {
            mod.folder: files
            for mod, files in zip(definition.mods, pool.map(from_archive, definition.mods), strict=True)
        }

    layers = [
        {name: {"meta.ini": text_source(_SEPARATOR_INI)} for name in definition.separators},
        base,
        _folders(large),
        {GUNSLINGER_FOLDER: _gunslinger(gunslinger)},
        _folders(old_addons),
        _folders(addons),
    ]
    names = {name for layer in layers for name in layer}
    anomaly = cache / ANOMALY_ARCHIVE
    original: Files = {}

    if anomaly.is_file():
        original = {
            entry.path: Source("archive", anomaly.name, entry.name, entry.size, entry.crc)
            for entry in list_archive(anomaly)
        }

    return Layout(
        commits,
        archives,
        {name: files for name in sorted(names) if (files := merge(layer.get(name, {}) for layer in layers))},
        {path: source for path, source in merge([old_addons, addons]).items() if "/" not in path},
        merge([original, old_patches, patches]),
        [mod.folder for mod in definition.mods if not base[mod.folder]],
    )
