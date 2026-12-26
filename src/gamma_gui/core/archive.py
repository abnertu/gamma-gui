"""The ZIP file with all settings: write it, and check it before the app uses any content."""

import json
import os
import re
import stat
import zipfile
import zlib
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path, PurePosixPath

from gamma_gui.core.errors import AppError
from gamma_gui.core.ltx import UNPRINTABLE, ConsoleFile, OptionsFile, printable
from gamma_gui.core.reshade import PRESETS, has_techniques, is_pack_file
from gamma_gui.core.save import sync

_FORMAT = 1
_USER = "settings/user.ltx"
_OPTIONS = "settings/axr_options.ltx"
_MANIFEST = "manifest.json"
_PRESETS = "presets/"
_RESHADE = "reshade/"
_MAXIMUM_SIZE = 512 * 1024 * 1024
_MAXIMUM_COUNT = 5000
_UNFINISHED = ".gamma-gui-export.tmp"


class ArchiveError(AppError):
    """The ZIP file cannot be used."""


@dataclass(frozen=True)
class Archive:
    """The checked content of one export."""

    user: bytes
    options: bytes
    # The preset files of the user, by file name.
    presets: dict[str, bytes] = field(default_factory=dict)
    # The ReShade files of the user, by their place in the folder bin.
    reshade: dict[str, bytes] = field(default_factory=dict)
    # The name of the active ReShade preset.
    selected: str | None = None
    # Whether the files of the app were in the game.
    added: bool = False


def _check_name(name: str) -> None:
    parts = name.split("/")
    unsafe = (
        any(part in ("", ".", "..") for part in parts)
        or re.search(r'[\\:*?"<>|]', name)
        or UNPRINTABLE.search(name)
    )
    known = (
        name in (_USER, _OPTIONS, _MANIFEST)
        or (name.startswith(_PRESETS) and len(parts) == 2 and name.endswith(".toml"))
        or (name.startswith(_RESHADE) and is_pack_file(name.removeprefix(_RESHADE)))
    )

    if unsafe or not known:
        raise ArchiveError("the file does not belong in an export: {}", printable(name))


def _read_entries(archive: zipfile.ZipFile) -> dict[str, bytes]:
    # A file manager adds entries for folders when the user packs the files again.
    entries = [entry for entry in archive.infolist() if not entry.is_dir()]

    if len(entries) > _MAXIMUM_COUNT or sum(entry.file_size for entry in entries) > _MAXIMUM_SIZE:
        raise ArchiveError("the export is too large")

    seen: set[str] = set()
    content = {}

    for entry in entries:
        name = entry.filename
        _check_name(name)

        if stat.S_ISLNK(entry.external_attr >> 16):
            raise ArchiveError("the export holds a link: {}", printable(name))

        # Windows and the game do not see a difference in case.
        if name.casefold() in seen:
            raise ArchiveError("the export holds two files with one name: {}", printable(name))

        seen.add(name.casefold())
        data = archive.read(entry)

        if name.startswith(f"{_RESHADE}{PRESETS}/") and not has_techniques(data):
            raise ArchiveError("the file is not a ReShade preset: {}", printable(name))

        content[name] = data

    for name in content:
        if any(str(parent).casefold() in seen for parent in PurePosixPath(name).parents):
            raise ArchiveError("the export holds two files with one name: {}", printable(name))

    return content


def _check_options(data: bytes) -> None:
    for section, key in OptionsFile(Path(_OPTIONS), data).places():
        # The app keeps the console commands under this name, and the game runs them.
        if section in ("", "user"):
            raise ArchiveError("the export holds an unknown section: {}", printable(section or key))


def read_archive(path: Path) -> Archive:
    """Read and check the whole file. Raise an ArchiveError that names the first problem."""
    try:
        file = path.open("rb")
    except OSError as error:
        raise ArchiveError("the file cannot be read: {}", error.strerror) from None

    try:
        # For a damaged file, the library also raises an OSError, because it seeks to a wrong place.
        with file, zipfile.ZipFile(file) as archive:
            content = _read_entries(archive)
    except zipfile.BadZipFile, zlib.error, RuntimeError, EOFError, ValueError, OSError:
        raise ArchiveError("the file is damaged, or it is not a ZIP file") from None

    for name in (_MANIFEST, _USER, _OPTIONS):
        if name not in content:
            raise ArchiveError("the export does not hold {}", printable(name))

    try:
        manifest = json.loads(content[_MANIFEST])
        number, selected, added = manifest["format"], manifest["reshade"], manifest["added"]
    except ValueError, KeyError, TypeError, RecursionError:
        raise ArchiveError("the file is damaged, or it is not a ZIP file") from None

    if number != _FORMAT:
        raise ArchiveError("a newer version of the app made this export")

    if not (
        selected is None or (isinstance(selected, str) and not UNPRINTABLE.search(selected))
    ) or not isinstance(added, bool):
        raise ArchiveError("the file is damaged, or it is not a ZIP file")

    _check_options(content[_OPTIONS])

    if not ConsoleFile(Path(_USER), content[_USER]).places():
        raise ArchiveError("the export does not hold {}", _USER)

    def below(folder: str) -> dict[str, bytes]:
        return {name.removeprefix(folder): data for name, data in content.items() if name.startswith(folder)}

    return Archive(content[_USER], content[_OPTIONS], below(_PRESETS), below(_RESHADE), selected, added)


def write_archive(archive: Archive, target: Path, replace: bool) -> None:
    """Write the file, check that an import accepts it, and only then give it its name."""
    manifest = {
        "format": _FORMAT,
        "app": version("gamma-gui"),
        "reshade": archive.selected,
        "added": archive.added,
    }
    files = {
        _MANIFEST: (json.dumps(manifest, indent=2) + "\n").encode(),
        _USER: archive.user,
        _OPTIONS: archive.options,
        **{_PRESETS + name: data for name, data in archive.presets.items()},
        **{_RESHADE + name: data for name, data in archive.reshade.items()},
    }

    # The library cannot write each name, so the check comes before it too.
    for name in files:
        _check_name(name)

    if target.exists() and not replace:
        raise ArchiveError("the file exists already: {}", target)

    # One fixed name for each folder, so that the next export removes what a stop left behind.
    temporary = target.with_name(_UNFINISHED)

    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as output:
            for name, data in files.items():
                output.writestr(name, data)

        read_archive(temporary)
        sync(temporary)

        if replace:
            temporary.replace(target)
        else:
            _rename_new(temporary, target)

        sync(target.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _rename_new(source: Path, target: Path) -> None:
    try:
        # Unlike a rename, a link never replaces a file.
        os.link(source, target)
    except FileExistsError:
        raise ArchiveError("the file exists already: {}", target) from None
    except OSError:
        # Some file systems, such as those of memory cards, have no links.
        if target.exists():
            raise ArchiveError("the file exists already: {}", target) from None

        source.rename(target)
