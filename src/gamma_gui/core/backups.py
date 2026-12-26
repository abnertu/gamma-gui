"""Keep the earlier versions of the settings files of one install."""

import json
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_NEWEST = 30


def state_folder() -> Path:
    """Return the folder for data that the app keeps between two starts."""
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"

    return Path(base) / "gamma-gui"


@dataclass(frozen=True)
class Backup:
    """The settings files at one point in time."""

    folder: Path

    @property
    def name(self) -> str:
        """The date and time of the backup."""
        return self.folder.name

    @property
    def reason(self) -> str:
        """The change that the backup came before."""
        return str(json.loads((self.folder / "backup.json").read_text("utf-8"))["reason"])

    def read(self, name: str) -> bytes:
        """Return the content of one file of the backup."""
        return (self.folder / name).read_bytes()


class Backups:
    """The backups of one install, oldest first."""

    def __init__(self, identity: str) -> None:
        self.folder = state_folder() / "backups" / identity

    def list(self) -> list[Backup]:
        """Return all complete backups."""
        return [Backup(file.parent) for file in sorted(self.folder.glob("[0-9]*/backup.json"))]

    def add(self, files: dict[str, bytes], reason: str) -> Backup:
        """Store the files, then remove old backups. The first backup and the newest ones stay."""
        name = datetime.now().strftime("%Y-%m-%d_%H-%M-%S-%f")
        temporary = self.folder / f".{name}"
        temporary.mkdir(parents=True)

        for file, data in files.items():
            (temporary / file).write_bytes(data)

        (temporary / "backup.json").write_text(json.dumps({"reason": reason}) + "\n", "utf-8")
        folder = temporary.rename(self.folder / name)

        for old in self.list()[1:-_NEWEST]:
            shutil.rmtree(old.folder)

        return Backup(folder)
