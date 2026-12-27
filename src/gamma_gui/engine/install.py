"""Install GAMMA into two empty folders. It is an update of an install without files.

The addresses and the steps come from ``launcher/commands/install.py`` of gamma-launcher
(GPL-3.0-only, Mord3rca).
"""

from collections.abc import Callable
from pathlib import Path

from gamma_gui.core.backups import state_folder
from gamma_gui.core.errors import AppError
from gamma_gui.core.install import Install
from gamma_gui.engine.apply import ORGANIZER_ARCHIVE
from gamma_gui.engine.check import ANOMALY, Check
from gamma_gui.engine.definition import Mod
from gamma_gui.engine.download import Cache, Wanted
from gamma_gui.engine.layout import Layout
from gamma_gui.engine.moddb import ModDB
from gamma_gui.engine.organizer import VERSION
from gamma_gui.engine.record import Record
from gamma_gui.engine.verify import Comparison
from gamma_gui.engine.web import Client

# The bytes that a complete install takes, with a reserve for the next versions.
ANOMALY_SIZE, GAMMA_SIZE, CACHE_SIZE = 20 * 10**9, 95 * 10**9, 65 * 10**9

# This file gets no new version either.
BASE = (
    ANOMALY,
    Wanted(
        "https://github.com/ModOrganizer2/modorganizer/releases/download/"
        f"v{VERSION}/Mod.Organizer-{VERSION}.7z",
        f"https://github.com/ModOrganizer2/modorganizer/releases/tag/v{VERSION}",
        ORGANIZER_ARCHIVE,
        149660212,
        "b223ce1297107adbabb3fbaa3769eb2b",
    ),
)


class FolderError(AppError):
    """A folder cannot take a new install."""


def new_cache(folder: Path, client: Client, *, browser: bool = False) -> Cache:
    """Return the cache for a new install, which has no link to it yet."""
    moddb = ModDB(client, state_folder() / "moddb.json", browser=browser)

    return Cache(folder.resolve(), state_folder() / "downloads.json", client, moddb)


def _require_empty(install: Install, cache: Path) -> None:
    for folder in (install.anomaly, install.gamma):
        # The link is the first thing that an install writes, so a stop can leave it alone in the folder.
        if folder.exists() and any(path.name != "downloads" for path in folder.iterdir()):
            raise FolderError("the folder is not empty: {}", folder)

        if cache.is_relative_to(folder.resolve()):
            raise FolderError("the folder for the downloads must not be in {}", folder)

    if install.anomaly.resolve() == install.gamma.resolve():
        raise FolderError("Anomaly and GAMMA need two folders")


class NewInstall(Check):
    """The steps of a new install, which are the steps of an update."""

    def __init__(
        self,
        install: Install,
        cache: Cache,
        site: str = "https://github.com",
        base: tuple[Wanted, ...] = BASE,
    ) -> None:
        """Use the repositories of ``site`` and the files ``base``."""
        super().__init__(install, cache, site)
        self.extra = [(Mod(wanted.name, wanted.name, wanted.url, wanted.page), wanted) for wanted in base]

    def compare(self, progress: Callable[[str, int, int], None]) -> None:
        """Look whether the folders are empty."""
        _require_empty(self.install, self.cache.folder)
        self.installed = Comparison(Layout({}, {}, {}, {}, {}, []), Record(), {})

    def needs(self) -> dict[Path, int]:
        """Return about how many bytes each folder needs, without the files that the cache holds."""
        folder = self.cache.folder
        present = (
            sum(path.stat().st_size for path in folder.iterdir() if path.is_file()) if folder.is_dir() else 0
        )

        return {
            self.install.anomaly: ANOMALY_SIZE,
            self.install.gamma: GAMMA_SIZE,
            folder: max(CACHE_SIZE - present, 0),
        }
