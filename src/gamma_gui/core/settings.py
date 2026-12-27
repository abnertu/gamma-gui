"""The settings of one install: both files as one unit with one save."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Self

from gamma_gui.core.backups import Backup, Backups
from gamma_gui.core.guard import GameRunningError, running_programs
from gamma_gui.core.install import Install
from gamma_gui.core.ltx import ConsoleFile, LtxFile, OptionsFile
from gamma_gui.core.pending import require_idle
from gamma_gui.core.save import Journal, require_unchanged

_USER = "user"


@dataclass(frozen=True)
class Key:
    """The place of one setting: ``user:<command>`` or ``<section>:<path>``."""

    area: str
    name: str

    @classmethod
    def parse(cls, text: str) -> Key:
        """Read the text form of a key."""
        area, separator, name = text.partition(":")

        if not (area and separator and name):
            raise ValueError(f"not a key: {text!r}. Write user:<command>, options:<path> or mcm:<path>")

        return cls(area, name)

    def __str__(self) -> str:
        return f"{self.area}:{self.name}"


class Settings:
    """The values of both files, and the changes that are not saved yet."""

    def __init__(self, install: Install) -> None:
        self.install = install
        self.backups = Backups(install.identity)
        self._journal = Journal(self.backups.folder / "journal.json")
        # Before the files are read: this removes what an interrupted save left behind.
        self._interrupted = self._journal.interrupted()
        self.user: LtxFile
        self.axr: LtxFile
        self._read()

    @classmethod
    def load(cls, install: Install) -> Self:
        """Read the settings files of the install."""
        return cls(install)

    @property
    def interrupted(self) -> Backup | None:
        """The backup from before a save that a crash stopped between the two files."""
        return next((backup for backup in self.backups.list() if backup.name == self._interrupted), None)

    def keys(self, area: str) -> list[Key]:
        """Return the keys of ``user``, ``options``, ``mcm`` or another section."""
        return [Key(area, name) for name in self._file(area).keys(self._section(area))]

    def get(self, key: Key) -> str | None:
        """Return the value, or None if the file does not hold the key."""
        return self._file(key.area).get(self._section(key.area), key.name)

    def set(self, key: Key, value: str) -> None:
        """Change a value in memory."""
        self._file(key.area).set(self._section(key.area), key.name, value)

    def update(self, values: dict[Key, str]) -> None:
        """Change many values in memory."""
        for file in self._files:
            file.update(
                {
                    (self._section(key.area), key.name): value
                    for key, value in values.items()
                    if self._file(key.area) is file
                }
            )

    def remove(self, key: Key) -> None:
        """Remove a value in memory. The game then uses its own default."""
        self._file(key.area).remove(self._section(key.area), key.name)

    def reader(self, backup: Backup) -> Callable[[Key], str | None]:
        """Return a function that gives the values of a backup."""
        user, axr = self._open(backup)

        return lambda key: (user if key.area == _USER else axr).get(self._section(key.area), key.name)

    def changes(self, since: Backup | None = None) -> list[tuple[Key, str | None, str | None]]:
        """Return each changed key with its value in the file, or in a backup, and its new value."""
        found = []

        for file, original in zip(self._files, self._open(since) if since else self._saved, strict=True):
            # A removed value is only in the original.
            for section, name in dict.fromkeys([*file.places(), *original.places()]):
                old, new = original.get(section, name), file.get(section, name)

                if old != new:
                    found.append((Key(section or _USER, name), old, new))

        return found

    def reload(self) -> None:
        """Read the files again and drop the changes that are not saved."""
        self._read()

    def save(self, reason: str = "", *, updating: bool = False) -> bool:
        """Back up and replace the changed files. Return False if nothing changed.

        Only an update of GAMMA itself passes ``updating``. All others wait for its end.
        """
        changes = {
            file.path: (file.original, data)
            for file in self._files
            if (data := file.render()) != file.original
        }

        if not changes:
            return False

        if running_programs().game:
            raise GameRunningError

        if not updating:
            require_idle(self.backups.folder.name)

        # Both files, because a preset can depend on a value in the file that does not change.
        require_unchanged({file.path: file.original for file in self._files})
        backup = self.backups.add({file.path.name: file.original for file in self._files}, reason)
        self._journal.replace(changes, backup.name)
        self._interrupted = None
        self._read()

        return True

    def restore(self, backup: Backup) -> None:
        """Put both files back. The current versions become a backup too."""
        self._read()
        restored = self._open(backup)

        for old, new in zip(self._files, restored, strict=True):
            new.original = old.original

        self.user, self.axr = restored

        try:
            self.save(f"restore {backup.name}")
        except Exception:
            # Otherwise the window would show values that no file holds.
            self._read()
            raise

    @property
    def _files(self) -> tuple[LtxFile, LtxFile]:
        return self.user, self.axr

    def _open(self, backup: Backup) -> tuple[LtxFile, LtxFile]:
        user, axr = (type(file)(file.path, backup.read(file.path.name)) for file in self._files)

        return user, axr

    def _read(self) -> None:
        self.user = ConsoleFile.read(self.install.user_ltx)
        self.axr = OptionsFile.read(self.install.axr_options)
        self._saved = (
            ConsoleFile(self.user.path, self.user.original),
            OptionsFile(self.axr.path, self.axr.original),
        )

    def _file(self, area: str) -> LtxFile:
        return self.user if area == _USER else self.axr

    @staticmethod
    def _section(area: str) -> str:
        return "" if area == _USER else area
