"""Find the files of one GAMMA install in the way that Mod Organizer 2 shows them to the game."""

import re
from dataclasses import dataclass
from pathlib import Path

from gamma_gui.core.errors import AppError
from gamma_gui.core.identity import identify


class InstallError(AppError):
    """The folders do not hold a usable GAMMA install."""


def find_without_case(folder: Path, relative: str) -> Path | None:
    """Find a file below the folder. The game runs on Windows rules, where case does not count."""
    exact = folder / relative

    if exact.exists():
        return exact

    current = folder

    for part in Path(relative).parts:
        try:
            match = next((entry for entry in current.iterdir() if entry.name.lower() == part.lower()), None)
        except OSError:
            return None

        if match is None:
            return None

        current = match

    return current


@dataclass(frozen=True)
class Install:
    """The two folders of an install."""

    anomaly: Path
    gamma: Path

    @classmethod
    def from_root(cls, root: Path) -> Install:
        """Return the install whose folders are ``anomaly`` and ``gamma`` below one root."""
        return cls(root / "anomaly", root / "gamma")

    @property
    def identity(self) -> str:
        """The name of the install in the folders of the app. It stays the same after a move."""
        return identify(self.anomaly, self.gamma)

    @property
    def reshade_copy(self) -> Path | None:
        """The folder with the ReShade files as GAMMA installs them, or None."""
        folder = find_without_case(
            self.gamma, ".Grok's Modpack Installer/G.A.M.M.A/modpack_patches/bin/dxgi.dll"
        )

        return folder.parent if folder else None

    @property
    def user_ltx(self) -> Path:
        """The file with the console commands."""
        return self._require(self.anomaly / "appdata/user.ltx")

    @property
    def axr_options(self) -> Path:
        """The copy of the options file that the game reads."""
        relative = "gamedata/configs/axr_options.ltx"
        path = self.find(relative)

        if path is None:
            raise InstallError("no enabled mod holds {}", relative)

        return path

    @property
    def mod_list(self) -> Path:
        """The file with the order and the switches of the mods in the selected profile."""
        settings = self._require(self.gamma / "ModOrganizer.ini").read_text("utf-8", "replace")
        profile = re.search(r"^selected_profile=(?:@ByteArray\((.*)\)|(.*?))\s*$", settings, re.MULTILINE)

        if profile is None:
            raise InstallError("Mod Organizer 2 has no selected profile")

        return self._require(self.gamma / "profiles" / (profile[1] or profile[2]) / "modlist.txt")

    def enabled_mods(self) -> list[str]:
        """Return the enabled mods. The first one wins over the others."""
        lines = self.mod_list.read_text("utf-8-sig").splitlines()

        return [line[1:].strip() for line in lines if line.startswith("+")]

    def find(self, relative: str) -> Path | None:
        """Return the copy of a file that the game reads, or None."""
        return next(
            (path for folder in self._folders() if (path := find_without_case(folder, relative))), None
        )

    def files(self, folder: str, suffix: str) -> list[Path]:
        """Return the files directly in a folder that the game reads. Each name appears one time."""
        found: dict[str, Path] = {}

        for base in self._folders():
            path = find_without_case(base, folder)

            for file in path.iterdir() if path and path.is_dir() else ():
                if file.suffix.lower() == suffix and file.is_file():
                    found.setdefault(file.name.lower(), file)

        return [found[name] for name in sorted(found)]

    def owner(self, file: Path) -> str:
        """Return the name of the mod that holds the file, or an empty text."""
        mods = self.gamma / "mods"

        return file.relative_to(mods).parts[0] if file.is_relative_to(mods) else ""

    def mod_folders(self) -> list[Path]:
        """Return the folders that hide files of the game. The first one wins."""
        mods = self.gamma / "mods"

        return [self.gamma / "overwrite", *(mods / name for name in self.enabled_mods())]

    def _folders(self) -> list[Path]:
        return [*self.mod_folders(), self.anomaly]

    @staticmethod
    def _require(path: Path) -> Path:
        if not path.is_file():
            raise InstallError("missing file: {}", path)

        return path
