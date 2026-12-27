"""Add ReShade presets, shaders and textures to the game folder, select a preset, and take the files away again.

ReShade itself belongs to GAMMA. A manifest lists what the app added. It exists from before the first added
file until after the last removed file, so a stop at any time can be repaired or removed.
"""

import json
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field, fields
from enum import Enum, auto
from hashlib import sha256
from pathlib import Path, PurePosixPath

from gamma_gui.core.backups import state_folder
from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import GameRunningError, running_programs
from gamma_gui.core.identity import pack_folder
from gamma_gui.core.install import Install, InstallError, find_without_case
from gamma_gui.core.pending import require_idle
from gamma_gui.core.save import remove_leftover, replace_file

# The presets, shaders and textures that come with the app.
BUILT_IN = Path(__file__).parents[1] / "reshade"

PRESETS = "reshade-presets"
_KINDS = {
    "reshade-shaders/Shaders": {".fx", ".fxh"},
    "reshade-shaders/Textures": {".png", ".jpg", ".jpeg", ".bmp", ".tga", ".dds"},
}
_DEFINITION = re.compile(r'(\w+)="([^"]+)"')
_GENERAL = re.compile(rb"^(?:\xef\xbb\xbf)?\[GENERAL\](?:(?!^\[).)*", re.MULTILINE | re.DOTALL)
_TECHNIQUES = re.compile(rb"^Techniques=([^\r\n]*)", re.MULTILINE)


class HiddenFilesError(AppError):
    """A mod holds ReShade files, so the game does not read the files of the app."""


class State(Enum):
    """The state of the pack in the game folder."""

    NONE = auto()
    INSTALLED = auto()
    DAMAGED = auto()


@dataclass(frozen=True)
class ReshadePreset:
    """A preset that ReShade can load, with the shaders and textures that it needs and cannot find."""

    name: str
    path: Path
    missing: list[str]


@dataclass
class _Manifest:
    # The added files, relative to the folder bin, with the digest of their content.
    files: dict[str, str] = field(default_factory=dict)
    folders: list[str] = field(default_factory=list)
    # The presets that the folder reshade-presets had before. They belong to the user and stay.
    present: list[str] = field(default_factory=list)
    # None if ReShade.ini had no such line.
    before: str | None = ""
    selected: str = ""


def is_pack_file(name: str) -> bool:
    """Return whether a place in the folder bin is one of a preset, a shader or a texture."""
    folder, _, file = name.rpartition("/")

    if folder == PRESETS:
        return file.lower().endswith(".ini") and file.lower() != "reshade.ini"

    return any(
        name.startswith(f"{place}/") and Path(name).suffix.lower() in kinds for place, kinds in _KINDS.items()
    )


def has_techniques(data: bytes) -> bool:
    """Return whether the content has the line that each preset of ReShade has."""
    return _TECHNIQUES.search(data) is not None


def has_general(data: bytes) -> bool:
    """Return whether the content is a ReShade.ini that ReShade can use."""
    return _GENERAL.search(data) is not None


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def is_preset(path: Path) -> bool:
    """Return whether the file has the line that each preset of ReShade has."""
    return (
        path.suffix.lower() == ".ini"
        and path.name.lower() != "reshade.ini"
        and path.is_file()
        and has_techniques(path.read_bytes())
    )


def presets_in(folder: Path | None) -> list[Path]:
    """Return the presets directly in the folder."""
    files = folder.iterdir() if folder and folder.is_dir() else ()

    return sorted((path for path in files if is_preset(path)), key=lambda path: path.name.lower())


def _pack_files(folder: Path) -> Iterator[tuple[str, Path]]:
    """Return the files of a pack with their places in the folder bin."""
    for path in presets_in(find_without_case(folder, PRESETS)):
        yield f"{PRESETS}/{path.name}", path

    for place, suffixes in _KINDS.items():
        base = find_without_case(folder, place)

        for path in sorted(base.rglob("*")) if base else ():
            if path.suffix.lower() in suffixes and path.is_file():
                yield f"{place}/{path.relative_to(base or path)}", path


class _Ini:
    """The lines of ReShade.ini that the app reads and the one line that it changes."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._path = folder / "ReShade.ini"

        if not self._path.is_file():
            raise InstallError("missing file: {}", self._path)

    def has(self, key: str) -> bool:
        return self._find(self._path.read_bytes(), key) is not None

    def get(self, key: str) -> str:
        found = self._find(self._path.read_bytes(), key)

        return found[1].decode("utf-8", "surrogateescape").strip() if found else ""

    def set_preset(self, value: str) -> None:
        data = self._path.read_bytes()
        line = value.encode("utf-8", "surrogateescape")

        if found := self._find(data, "PresetPath"):
            new = data[: found.start(1)] + line + data[found.end(1) :]
        elif header := re.search(rb"^(?:\xef\xbb\xbf)?\[GENERAL\][ \t]*\r?\n", data, re.MULTILINE):
            new = data[: header.end()] + b"PresetPath=" + line + b"\r\n" + data[header.end() :]
        else:
            new = b"[GENERAL]\r\nPresetPath=" + line + b"\r\n\r\n" + data

        if new != data:
            replace_file(self._path, new)

    def drop_preset(self) -> None:
        """Remove the line, for a file that did not have it."""
        data = self._path.read_bytes()

        if found := self._find(data, "PresetPath"):
            replace_file(self._path, data[: found.start()] + re.sub(rb"^\r?\n", b"", data[found.end() :]))

    def resolve(self, value: str) -> Path | None:
        """Return the Linux path of a path that ReShade wrote."""
        parts = value.replace("\\", "/")

        if parts[1:2] == ":":
            # Wine maps the drive Z to the root folder. Other drives are not known here.
            return find_without_case(Path("/"), parts[2:].strip("/")) if parts[0] in "zZ" else None

        return find_without_case(self._folder, os.path.normpath(parts)) if parts else None

    @staticmethod
    def _find(data: bytes, key: str) -> re.Match[bytes] | None:
        general = _GENERAL.search(data)

        if general is None:
            return None

        return re.compile(rb"^" + key.encode() + rb"=([^\r\n]*)", re.MULTILINE).search(
            data, general.start(), general.end()
        )


def added_files(anomaly: Path, identity: str) -> set[Path]:
    """Return the files that the app added to the game."""
    folder = find_without_case(anomaly, "bin") or anomaly / "bin"

    try:
        names = json.loads((state_folder() / "reshade" / f"{identity}.json").read_bytes())["files"]
    except FileNotFoundError:
        return set()

    return {path for name in names if (path := find_without_case(folder, name))}


class Reshade:
    """The ReShade files of one install."""

    def __init__(self, install: Install) -> None:
        self._install = install
        self.identity = install.identity
        self.install_copy = install.reshade_copy
        self.pack = pack_folder() / self.identity
        self._record = state_folder() / "reshade" / f"{self.identity}.json"
        self._bin = self.folder = find_without_case(install.anomaly, "bin") or install.anomaly / "bin"

        if self._record.exists() and self._inside():
            # The user can pick another preset in the game.
            manifest = self._load()

            if manifest.selected != self.selected:
                manifest.selected = self.selected or ""
                self._store(manifest)

    @property
    def installed(self) -> bool:
        """Whether the app added files to the game, also when some are missing now."""
        return self._record.exists()

    @property
    def state(self) -> State:
        """Whether the files of the pack are in the game folder."""
        if not self._record.exists():
            return State.NONE

        complete = all(find_without_case(self._bin, name) for name in self._load().files)

        return State.INSTALLED if complete and self._inside() else State.DAMAGED

    @property
    def selected(self) -> str | None:
        """The name of the preset that ReShade loads at the next start."""
        path = self._selected_path()

        return path.stem if path else None

    @property
    def selected_path(self) -> Path | None:
        """The file of the preset that ReShade loads at the next start."""
        return self._selected_path()

    @property
    def hidden_by(self) -> str | None:
        """The name of the mod whose ReShade files the game reads in place of these files."""
        return self._find_holder(())

    def _find_holder(self, others: Iterable[str]) -> str | None:
        names = ["ReShade.ini", PRESETS, *self._own(), *others]

        for folder in self._install.mod_folders():
            base = find_without_case(folder, "bin")

            if base and any(find_without_case(base, name) for name in names):
                return folder.name

        return None

    def presets(self) -> list[ReshadePreset]:
        """Return the presets that can be selected now."""
        folder = self._bin / PRESETS if self._record.exists() else self._bin
        effects = self._search("EffectSearchPaths", ".fx")
        textures = self._search("TextureSearchPaths", "")
        sources = {name: path.read_text("utf-8", "replace") for name, path in effects.items()}
        found = []

        for path in presets_in(folder):
            shaders, definitions = self._needs(path)
            used = [sources[name.lower()] for name in shaders if name.lower() in sources]
            missing = [name for name in shaders if name.lower() not in effects]
            missing += [
                file
                for macro, file in definitions.items()
                if file.lower() not in textures and any(macro in source for source in used)
            ]
            found.append(ReshadePreset(path.stem, path, missing))

        return found

    def import_pack(self, source: Path) -> None:
        """Copy the presets, shaders and textures of a folder, such as a mod, into the pack."""
        if self._record.exists():
            raise AppError("remove the ReShade files from the game before you import others")

        base = find_without_case(source, "bin") or source
        files = list(_pack_files(base))

        if not files:
            raise AppError("the folder has no ReShade presets, shaders or textures: {}", source)

        for name, path in files:
            data = path.read_bytes()
            stock = find_without_case(self._bin, path.name) if name.startswith(PRESETS) else None

            if stock is None or stock.read_bytes() != data:
                self._keep(name, data)

    @property
    def pack_size(self) -> int:
        """The number of files that the app can add."""
        return len(self._own())

    def install(self, preset: str | None = None) -> None:
        """Add the pack and copies of the presets of GAMMA, then select a preset or keep the active one."""
        self.require_access()
        ini = _Ini(self._bin)

        if self._record.exists():
            raise AppError("the ReShade files are already in the game")

        manifest = _Manifest(before=ini.get("PresetPath") if ini.has("PresetPath") else None)
        manifest.present = [f"{PRESETS}/{path.name}" for path in presets_in(self._bin / PRESETS)]
        sources = self._sources()
        names = {Path(name).stem: name for name in sources if name.startswith(PRESETS)}

        if not names:
            raise AppError("there is no ReShade preset to add")

        # Without a request, the active preset can be one that the app does not have.
        active = next((name for name in names if name.lower() == (self.selected or "").lower()), None)
        manifest.selected = self._find_preset(preset or active or next(iter(names), ""), names)

        for name, path in sources.items():
            present = find_without_case(self._bin, name)

            if present and path.is_relative_to(BUILT_IN) and not name.startswith(PRESETS):
                # GAMMA or the user has this shader or texture already.
                continue

            if present and name.startswith(PRESETS):
                # The user put this preset there.
                continue

            if present is None:
                manifest.files[name] = _digest(path.read_bytes())

            if present and present.read_bytes() != path.read_bytes():
                raise AppError("the game has another file with this name: {}", present)

        manifest.folders = self._new_folders(manifest.files)
        self._store(manifest)
        self._complete(manifest, sources)

    def add(self, preset: str) -> None:
        """Add the files that the game does not have yet, also to files from before, and select a preset."""
        if not self._record.exists():
            self.install(preset)
            return

        self.require_access()
        # Without the file, the select at the end would fail.
        _Ini(self._bin)
        manifest = self._load()
        sources = self._sources()
        known = {name.lower() for name in manifest.files}
        new = [
            name for name in sources if name.lower() not in known and not find_without_case(self._bin, name)
        ]
        names = {path.stem: path.name for path in presets_in(self._bin / PRESETS)}
        names |= {Path(name).stem: name for name in sources if name.startswith(PRESETS)}
        manifest.selected = self._find_preset(preset, names)
        manifest.files |= {name: _digest(sources[name].read_bytes()) for name in new}
        manifest.folders = sorted({*manifest.folders, *self._new_folders(new)})
        self._store(manifest)
        self._complete(manifest, sources)

    def complete(self, preset: str | None) -> None:
        """Add all files of the app that the game does not have, and keep the last preset without another one."""
        names = {name.lower() for name in self.present_presets()}
        last = self._load().selected

        if preset or last.lower() in names:
            self.add(preset or last)
        else:
            self.repair()

    def disown(self, names: Iterable[str]) -> None:
        """Forget that the app added these files. They then stay when the app takes its files away."""
        if not self._record.exists():
            return

        manifest = self._load()
        others = {name.lower() for name in names}
        files = {name: digest for name, digest in manifest.files.items() if name.lower() not in others}

        if files != manifest.files:
            manifest.files = files
            self._store(manifest)

    def store(self, name: str, data: bytes) -> None:
        """Add a file to the pack. The name is its place in the folder bin."""
        self._keep(name, data)

    def present_file(self, name: str) -> bytes | None:
        """Return the shader or texture that the game has, or would get from the app."""
        for folder in (self._bin, self.pack, BUILT_IN):
            if (path := find_without_case(folder, name)) and path.is_file():
                return path.read_bytes()

        return None

    def is_blocked(self, name: str) -> bool:
        """Return whether a file has the name of a folder of this file, or a folder the name of the file."""
        for folder in (self._bin, self.pack, BUILT_IN):
            path = find_without_case(folder, name)

            if path and path.is_dir():
                return True

            for parent in PurePosixPath(name).parents[:-1]:
                if (path := find_without_case(folder, str(parent))) and not path.is_dir():
                    return True

        return False

    def present_presets(self) -> dict[str, bytes]:
        """Return the content of each preset that the game has, or would get from the app, by name."""
        found = {f"{PRESETS}/{path.name}": path for path in presets_in(self._bin / PRESETS)}

        return {
            Path(name).stem: path.read_bytes()
            for name, path in self._merge(self._sources(), found).items()
            if name.startswith(PRESETS)
        }

    def user_files(self) -> tuple[dict[str, bytes], bool]:
        """Return the active preset and the files of the user, and whether all of them could be found.

        Only the copy of GAMMA tells which shaders in the game folder are from the user.
        """
        found = {name: path.read_bytes() for name, path in _pack_files(self.pack)}
        original = self._install.reshade_copy
        places = dict(_pack_files(self._bin)) if original else {}
        folders = [self._bin, self._bin / PRESETS]

        # The folder that the game uses comes last and wins.
        for folder in folders if self.installed else reversed(folders):
            places |= {f"{PRESETS}/{path.name}": path for path in presets_in(folder)}

        stock = {f"{PRESETS}/{path.name}": path for path in presets_in(original)}
        stock |= dict(_pack_files(original)) if original else {}
        known: dict[str, set[bytes]] = {}

        for name, path in [*stock.items(), *_pack_files(BUILT_IN)]:
            known.setdefault(name.lower(), set()).add(path.read_bytes())

        for name, path in places.items():
            data = path.read_bytes()

            if data not in known.get(name.lower(), set()):
                found = self._replace(found, name, data)

        # An import can meet another file with the name of the active preset, so the content goes along.
        if (active := self.selected_path) and is_preset(active):
            found = self._replace(found, f"{PRESETS}/{active.name}", active.read_bytes())

        return found, original is not None

    @staticmethod
    def _replace(files: dict[str, bytes], name: str, data: bytes) -> dict[str, bytes]:
        return {other: old for other, old in files.items() if other.lower() != name.lower()} | {name: data}

    def select(self, preset: str) -> None:
        """Make a preset the active one."""
        self.require_access()
        paths = {item.name: str(item.path.relative_to(self._bin)) for item in self.presets()}
        name = self._find_preset(preset, paths)
        _Ini(self._bin).set_preset(".\\" + paths[name].replace("/", "\\"))

        if self._record.exists():
            manifest = self._load()
            manifest.selected = name
            self._store(manifest)

    def repair(self) -> None:
        """Add the missing files again and select the last preset."""
        self.require_access()

        if self._record.exists():
            self._complete(self._load(), self._sources())

    def remove(self) -> None:
        """Take away what the app added. Edited and new presets go to the pack first."""
        if running_programs().game:
            raise GameRunningError

        require_idle(self.identity)

        if not self._record.exists():
            return

        manifest = self._load()
        remove_leftover(self._bin / "ReShade.ini")
        sources = {name.lower() for name in self._sources()}
        present = {name.lower() for name in manifest.present}

        for path in presets_in(self._bin / PRESETS):
            name = f"{PRESETS}/{path.name}"

            if name.lower() in present:
                continue

            if name.lower() not in sources or manifest.files.get(name) != _digest(path.read_bytes()):
                self._keep(name, path.read_bytes())

        # Without ReShade.ini, for example after the user deleted ReShade, only the added files are left to remove.
        if (self._bin / "ReShade.ini").is_file() and (self._inside() or self._selected_path() is None):
            if manifest.before is None:
                _Ini(self._bin).drop_preset()
            else:
                _Ini(self._bin).set_preset(manifest.before)

        for path in presets_in(self._bin / PRESETS):
            if f"{PRESETS}/{path.name}".lower() not in present:
                path.unlink()

        for name, digest in manifest.files.items():
            remove_leftover(self._bin / name)
            path = self._bin / name

            # Another content means that GAMMA brought its own file with this name.
            if path.is_file() and _digest(path.read_bytes()) == digest:
                path.unlink()

        for folder in sorted(manifest.folders, reverse=True):
            if (self._bin / folder).is_dir() and not any((self._bin / folder).iterdir()):
                (self._bin / folder).rmdir()

        self._record.unlink()

    def _complete(self, manifest: _Manifest, sources: dict[str, Path]) -> None:
        remove_leftover(self._bin / "ReShade.ini")

        for name in list(manifest.files):
            remove_leftover(self._bin / name)

            if find_without_case(self._bin, name):
                continue

            if name in sources:
                (self._bin / name).parent.mkdir(parents=True, exist_ok=True)
                replace_file(self._bin / name, sources[name].read_bytes())
            else:
                # Neither the pack nor GAMMA has the file any more.
                del manifest.files[name]

        self._store(manifest)
        names = {preset.name.lower() for preset in self.presets()}

        if manifest.selected.lower() in names:
            self.select(manifest.selected)
        elif names:
            self.select(self.presets()[0].name)

    def _new_folders(self, names: Iterable[str]) -> list[str]:
        folders = {str(parent) for name in names for parent in Path(name).parents if parent.name}

        return sorted(folder for folder in folders if not (self._bin / folder).exists())

    def _sources(self) -> dict[str, Path]:
        stock = {f"{PRESETS}/{path.name}": path for path in presets_in(self._bin)}

        return self._merge(stock, self._own())

    def _own(self) -> dict[str, Path]:
        """Return the files of the app and of the pack. A file of the pack wins, because the user chose it."""
        return self._merge(dict(_pack_files(BUILT_IN)), dict(_pack_files(self.pack)))

    @staticmethod
    def _merge(below: dict[str, Path], above: dict[str, Path]) -> dict[str, Path]:
        names = {name.lower() for name in above}

        return {name: path for name, path in below.items() if name.lower() not in names} | above

    def _keep(self, name: str, data: bytes) -> None:
        """Store a file in the pack. Each earlier version of a preset stays in a second folder."""
        target = find_without_case(self.pack, name) or self.pack / name
        old = target.read_bytes() if name.startswith(PRESETS) and target.exists() else data

        if old != data:
            folder = self.pack / "originals"
            original = folder / target.name
            number = 2

            while original.exists() and original.read_bytes() != old:
                original = folder / f"{target.stem} ({number}){target.suffix}"
                number += 1

            folder.mkdir(parents=True, exist_ok=True)
            replace_file(original, old)

        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(target, data)

    def require_access(self, others: Iterable[str] = ()) -> None:
        """Raise an error if the game runs, or if a mod holds files of the app or one of the other files."""
        if running_programs().game:
            raise GameRunningError

        require_idle(self.identity)

        if holder := self._find_holder(others):
            raise HiddenFilesError(
                "the game reads the ReShade files of {}. In Mod Organizer 2, turn it off or empty it", holder
            )

    def _find_preset(self, preset: str, names: dict[str, str]) -> str:
        for name in names:
            if name.lower() == preset.lower():
                return name

        raise AppError("no ReShade preset has the name {}", preset)

    def _selected_path(self) -> Path | None:
        try:
            ini = _Ini(self._bin)
        except InstallError:
            return None

        return ini.resolve(ini.get("PresetPath"))

    def _inside(self) -> bool:
        path = self._selected_path()

        return path is not None and path.parent.resolve() == (self._bin / PRESETS).resolve()

    def _search(self, key: str, suffix: str) -> dict[str, Path]:
        """Return the files that ReShade finds in the folders of a setting, with names in lower case."""
        try:
            ini = _Ini(self._bin)
        except InstallError:
            return {}

        found: dict[str, Path] = {}

        for value in ini.get(key).split(","):
            # Two stars at the end make ReShade search the folders below too.
            deep = value.endswith("**")
            folder = ini.resolve(value.removesuffix("**").rstrip("\\/"))

            if folder and folder.is_dir():
                paths = folder.rglob("*") if deep else folder.iterdir()
                found |= {
                    path.name.lower(): path
                    for path in paths
                    if path.name.lower().endswith(suffix) and path.is_file()
                }

        return found

    @staticmethod
    def _needs(path: Path) -> tuple[list[str], dict[str, str]]:
        """Return the shaders of a preset, and the files that it names in definitions such as ``NAME="a.png"``."""
        text = path.read_text("utf-8-sig", "replace")
        found = re.search(r"^Techniques=(.*)", text, re.MULTILINE)
        entries = found[1].split(",") if found else []
        shaders = sorted({entry.partition("@")[2].strip() for entry in entries if "@" in entry})
        active = {"", *(name.lower() for name in shaders)}
        section = ""
        definitions: dict[str, str] = {}

        for line in text.splitlines():
            if line.startswith("["):
                section = line.strip("[]").lower()
            elif line.startswith("PreprocessorDefinitions=") and section in active:
                definitions |= dict(_DEFINITION.findall(line))

        return shaders, definitions

    def _load(self) -> _Manifest:
        # A newer version of the app can add fields.
        names = {item.name for item in fields(_Manifest)}
        data = json.loads(self._record.read_bytes())

        return _Manifest(**{name: value for name, value in data.items() if name in names})

    def _store(self, manifest: _Manifest) -> None:
        self._record.parent.mkdir(parents=True, exist_ok=True)
        replace_file(self._record, (json.dumps(asdict(manifest), indent=2) + "\n").encode())
