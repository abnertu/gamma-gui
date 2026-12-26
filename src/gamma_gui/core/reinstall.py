"""Compare the ReShade in the game with the copy that GAMMA keeps, and bring its files back.

A record exists from before the first replaced file until after the last change, so a second run finishes a
stopped one in the same folder.
"""

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from gamma_gui.core.backups import state_folder
from gamma_gui.core.errors import AppError
from gamma_gui.core.install import find_without_case
from gamma_gui.core.names import next_name
from gamma_gui.core.reshade import PRESETS, Reshade, has_general, is_preset, presets_in
from gamma_gui.core.save import remove_leftover, replace_file

_LIBRARIES = ("d3d9.dll", "dxgi.dll")
_INI = "ReShade.ini"


@dataclass
class Check:
    """The files that differ from the copy of GAMMA, by their place in the folder bin."""

    missing: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Reinstalled:
    """What a reinstall did with the files that it replaced."""

    # The folder with the replaced files, or None if there are none.
    folder: Path | None
    # The edited presets of GAMMA, under their new names.
    edited: list[str]
    # The edited preset that was active, if ReShade cannot find it before the files of the app are in the game.
    inactive: str | None


@dataclass
class _Pending:
    folder: str
    edited: list[str] = field(default_factory=list)
    # The edited preset that was active, under its new name.
    active: str | None = None
    # The place of that preset in the folder bin.
    source: str | None = None


class Original:
    """The ReShade files of GAMMA for one install."""

    def __init__(self, reshade: Reshade) -> None:
        self._reshade = reshade
        self._bin = reshade.folder
        self._copy = reshade.install_copy
        base = state_folder() / "reshade"
        self._replaced = base / "replaced" / reshade.identity
        self._record = base / f"{reshade.identity}.pending"

    @property
    def available(self) -> bool:
        """Whether GAMMA's copy is there."""
        return self._copy is not None

    def folders(self) -> list[Path]:
        """Return the folders with replaced files, the oldest first."""
        return sorted(self._replaced.iterdir()) if self._replaced.is_dir() else []

    def check(self) -> Check:
        """Return the missing and the changed files. The list is empty without the copy of GAMMA."""
        found = Check()

        for name, source in self._files().items():
            path = self._place(name)

            if path.is_dir():
                found.changed.append(name)
            elif not path.is_file():
                # Nothing is there, or a link without a target.
                found.missing.append(name)
            elif name == _INI:
                # ReShade writes this file all the time, so only a file that it cannot use counts.
                if not has_general(path.read_bytes()):
                    found.changed.append(name)
            elif path.read_bytes() != source.read_bytes():
                found.changed.append(name)

        return found

    def add_missing(self) -> list[str]:
        """Add the missing files, and change no other file. Return what was added."""
        self._require_access()
        missing = self.check().missing
        # They belong to GAMMA now, so the app does not take them away.
        self._reshade.disown(missing)

        for name in missing:
            self._write(name)

        return missing

    def reinstall(self) -> Reinstalled:
        """Make each file equal to the copy of GAMMA, and keep what the user changed."""
        self._require_access()
        found = self.check()
        pending = self._start()
        folder = self._replaced / pending.folder
        self._reshade.disown(self._files())

        for name in self._files():
            remove_leftover(self._place(name))

        for name in found.changed:
            path = self._place(name)

            if self._is_edited_preset(name):
                self._keep_preset(pending, name, path.read_bytes())
            else:
                self._keep_file(folder, name, path.read_bytes())

            self._write(name)

        for name in found.missing:
            self._write(name)

        # After a stop, the user can have restored a file or picked another preset.
        present = {name.casefold() for name in self._reshade.present_presets()}
        edited = [name for name in pending.edited if name.casefold() in present]
        still = pending.source is not None and self._is_active(self._place(pending.source))
        active = pending.active if still and pending.active in edited else None
        installed = self._reshade.installed

        if installed:
            self._reshade.complete(active)

        self._record.unlink()

        return Reinstalled(folder if folder.is_dir() else None, edited, None if installed else active)

    def _files(self) -> dict[str, Path]:
        """Return the files that belong to ReShade. The folder holds programs and other libraries too."""
        if self._copy is None:
            return {}

        presets = {path.name: path for path in presets_in(self._copy)}
        shaders = {
            str(path.relative_to(self._copy)): path
            for path in (self._copy / "reshade-shaders").rglob("*")
            if path.is_file()
        }
        files = {name: self._copy / name for name in (*_LIBRARIES, _INI)} | presets | shaders

        return dict(
            sorted((item for item in files.items() if item[1].is_file()), key=lambda item: item[0].lower())
        )

    def _require_access(self) -> None:
        if self._copy is None:
            raise AppError("the copy of ReShade that GAMMA keeps is missing")

        self._reshade.require_access(self._files())

        for name in self._files():
            path = self._place(name)

            for folder in path.parents:
                if folder == self._bin:
                    break

                if folder.is_symlink() and not self._holds(folder):
                    raise AppError("the app does not write through a link to another folder: {}", folder)

            parent = next(folder for folder in path.parents if folder.exists())

            if path.is_dir() or not parent.is_dir():
                raise AppError(
                    "a file and a folder have the same name: {}", path if path.is_dir() else parent
                )

    def _holds(self, link: Path) -> bool:
        """Return whether the target of a link is a folder of the game."""
        return link.is_dir() and link.resolve().is_relative_to(self._bin.resolve())

    def _place(self, name: str) -> Path:
        """Return the path of a file in the game, also when a folder has its name in another case."""
        if path := find_without_case(self._bin, name):
            return path

        parent, _, file = name.rpartition("/")

        return self._place(parent) / file if parent else self._bin / file

    def _write(self, name: str) -> None:
        path = self._place(name)
        path.parent.mkdir(parents=True, exist_ok=True)

        if path.is_symlink():
            # The target is outside the game, so only the link goes away.
            path.unlink()

        replace_file(path, self._files()[name].read_bytes())

    def _start(self) -> _Pending:
        if pending := self._load():
            return pending

        pending = _Pending(datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f"))
        self._store(pending)

        return pending

    def _load(self) -> _Pending | None:
        """Return the record of a stopped reinstall. A damaged one counts as none, so that it blocks nothing."""
        try:
            data = json.loads(self._record.read_bytes())
            pending = _Pending(data["folder"], data["edited"], data["active"], data["source"])
            valid = (
                re.fullmatch(r"[\d_-]+", pending.folder)
                and all(isinstance(name, str) for name in pending.edited)
                and all(isinstance(name, str | None) for name in (pending.active, pending.source))
            )
        except FileNotFoundError, ValueError, KeyError, TypeError:
            return None

        return pending if valid else None

    def _store(self, pending: _Pending) -> None:
        self._record.parent.mkdir(parents=True, exist_ok=True)
        replace_file(self._record, json.dumps(asdict(pending)).encode())

    def _is_active(self, path: Path) -> bool:
        # ReShade.ini can hold a full path, and the user can open the install through a link.
        selected = self._reshade.selected_path

        return selected is not None and selected.resolve() == path.resolve()

    def _is_edited_preset(self, name: str) -> bool:
        return name != _INI and "/" not in name and is_preset(self._place(name))

    def _edited_name(self, title: str, data: bytes) -> str:
        present = {name.casefold(): content for name, content in self._reshade.present_presets().items()}

        return next_name(title, "edited", lambda name: present.get(name.casefold(), data) != data)

    def _keep_preset(self, pending: _Pending, name: str, data: bytes) -> None:
        title = self._edited_name(self._place(name).stem, data)

        if title not in pending.edited:
            pending.edited.append(title)

        if self._is_active(self._place(name)):
            pending.active, pending.source = title, name

        # The record comes first, because a second run finds the file replaced already.
        self._store(pending)

        self._reshade.store(f"{PRESETS}/{title}.ini", data)

    @staticmethod
    def _keep_file(folder: Path, name: str, data: bytes) -> None:
        target = folder / name

        if target.exists() and target.read_bytes() != data:
            target = target.with_name(
                next_name(target.name, "second", lambda other: target.with_name(other).exists())
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(target, data)
