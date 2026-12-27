"""The settings of the app itself, stored in ``$XDG_CONFIG_HOME/gamma-gui/config.json``."""

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from gamma_gui.i18n import DEFAULT_LANGUAGE, LANGUAGES

# The ways to get a file from ModDB. The first one is the default.
DOWNLOADS = ("automatic", "browser")


def config_path() -> Path:
    """Return the path of the configuration file."""
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"

    return Path(base) / "gamma-gui" / "config.json"


@dataclass
class Config:
    """The settings that the user can change in the app."""

    # The help texts go to the reference documentation.
    language: str = field(
        default=DEFAULT_LANGUAGE,
        metadata={"help": f"Language of the window: {' or '.join(f'`{code}`' for code in LANGUAGES)}."},
    )
    anomaly: str = field(
        default="", metadata={"help": "Folder of Anomaly. If it is empty, the window asks for it."}
    )
    gamma: str = field(
        default="",
        metadata={"help": "Folder of GAMMA with `ModOrganizer.exe`. If it is empty, the window asks for it."},
    )
    steam: str = field(
        default="",
        metadata={
            "help": "Folder of Steam, which holds `steamapps`. If it is empty, the app looks in the usual places."
        },
    )
    moddb_downloads: str = field(
        default=DOWNLOADS[0],
        metadata={
            "help": "How an update gets the files of ModDB. With `automatic`, the app downloads them. "
            "With `browser`, you download each one in the browser, as `robots.txt` of ModDB asks."
        },
    )

    @classmethod
    def load(cls) -> Config:
        """Read the file. A missing or damaged file gives the defaults."""
        try:
            data = json.loads(config_path().read_text(encoding="utf-8"))
        except OSError, ValueError:
            return cls()

        if not isinstance(data, dict):
            return cls()

        names = {item.name for item in fields(cls)}
        config = cls(
            **{name: value for name, value in data.items() if name in names and isinstance(value, str)}
        )

        if config.language not in LANGUAGES:
            config.language = DEFAULT_LANGUAGE

        if config.moddb_downloads not in DOWNLOADS:
            config.moddb_downloads = DOWNLOADS[0]

        return config

    def save(self) -> None:
        """Replace the file in one step, so that a crash cannot leave half of it."""
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
