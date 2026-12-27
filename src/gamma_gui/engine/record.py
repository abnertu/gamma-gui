"""What the app knows about the files of an install, so that it finds each change of the user."""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from gamma_gui.core.backups import state_folder
from gamma_gui.core.save import replace_file

# A higher number makes the app compare all files again.
RULES = 1


@dataclass
class State:
    """One file on the disk, as the app saw it last."""

    size: int
    # The time of the last change of the file or its place. 7z sets the other time to the one in the archive,
    # which can be the same for two versions.
    time: int
    crc: int
    sha: str
    # Whether GAMMA made this content. Otherwise the user did.
    ours: bool
    # The content that the installed version has at this place, or an empty text.
    shipped: str = ""

    @property
    def is_link(self) -> bool:
        """Whether this is a link that leads to no file. Only a user makes one."""
        return self.sha.startswith("link ")


@dataclass
class Record:
    """The versions and files of one install."""

    # The commit in revision.txt, and the commits of all repositories.
    revision: str = ""
    commits: dict[str, str] = field(default_factory=dict)
    # The name of the archive of each mod folder.
    archives: dict[str, str] = field(default_factory=dict)
    # Each file by its path below the folder that holds anomaly and gamma/mods.
    files: dict[str, State] = field(default_factory=dict)
    # The mods that the user kept when GAMMA dropped them. They belong to the user now.
    kept: list[str] = field(default_factory=list)
    rules: int = RULES

    @staticmethod
    def path(identity: str) -> Path:
        """Return the place of the record of an install."""
        return state_folder() / "installs" / identity / "record.json"

    @classmethod
    def load(cls, identity: str) -> Record:
        """Read the record. A missing, damaged or old one gives an empty record."""
        try:
            data = json.loads(cls.path(identity).read_bytes())
            files = {path: State(*values) for path, values in data.pop("files").items()}
            record = cls(**data, files=files)
        except OSError, ValueError, TypeError, KeyError, AttributeError:
            return cls()

        return record if record.rules == RULES else cls()

    def save(self, identity: str) -> None:
        """Replace the record."""
        path = self.path(identity)
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = {name: list(asdict(state).values()) for name, state in self.files.items()}
        data = {
            "revision": self.revision,
            "commits": self.commits,
            "archives": self.archives,
            "files": rows,
            "kept": self.kept,
            "rules": self.rules,
        }
        replace_file(path, json.dumps(data).encode())
