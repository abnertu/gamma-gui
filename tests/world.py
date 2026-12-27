"""A small GAMMA: its repositories, its mods on a local server, and an install that gamma-launcher made.

The files of the install are written by hand. So a wrong rule of the engine cannot hide in them.
"""

import io
import os
import subprocess
import zipfile
from pathlib import Path

from conftest import write
from site_server import Site

from gamma_gui.core.install import Install
from gamma_gui.engine.definition import Mod
from gamma_gui.engine.download import Cache
from gamma_gui.engine.layout import ANOMALY_ARCHIVE, GUNSLINGER_FOLDER
from gamma_gui.engine.moddb import ModDB
from gamma_gui.engine.repos import DEFINITION, GUNSLINGER, LARGE, SETUP

BRANCH = "/a/tool/archive/refs/heads/main.zip"
OPTIONS = "gamedata/configs/axr_options.ltx"
MCM = "MCM values"
DATA = "G.A.M.M.A/modpack_data"
ADDONS = "G.A.M.M.A/modpack_addons"
PATCHES = "G.A.M.M.A/modpack_patches"
_AUTHOR = {
    "GIT_AUTHOR_NAME": "a",
    "GIT_AUTHOR_EMAIL": "a",
    "GIT_COMMITTER_NAME": "a",
    "GIT_COMMITTER_EMAIL": "a",
}


def pack(files: dict[str, str]) -> bytes:
    """Return a ZIP file. The same files always give the same bytes."""
    data = io.BytesIO()

    with zipfile.ZipFile(data, "w") as file:
        for name, text in files.items():
            file.writestr(zipfile.ZipInfo(name), text)

    return data.getvalue()


def tree(folder: Path) -> dict[str, bytes]:
    """Return the content of each file below a folder."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()
    }


def user_ltx(**values: str) -> str:
    """Return a file with console commands."""
    commands = {"fov": "75.", "r__framelimit": "0", "snd_volume_eff": "1.", **values}

    return "".join(f"{name} {value}\r\n" for name, value in commands.items())


def options(**values: str) -> str:
    """Return a file with options of mods."""
    rows = {"sounds/loud": "true", "sounds/level": "5", **values}

    return (
        "[mcm]\r\n" + "".join(f"        {name:<32} = {value}\r\n" for name, value in rows.items()) + " \r\n"
    )


class World:
    """The published state of GAMMA, and one install."""

    def __init__(self, folder: Path, site: Site) -> None:
        self.origin = folder / "origin"
        self.site = site
        self.cache = folder / "cache"
        self.install = Install.from_root(folder / "game")
        self.lines = {
            "Sounds": f"https://www.moddb.com/addons/start/1\tMain\t - Ana\t Sounds\t{self._moddb(1, 'sounds.zip', self.sounds())}",
            "Guns": f"https://www.moddb.com/addons/start/2\t0\t - Bo\t Guns\t{self._moddb(2, 'guns.zip', {'gamedata/guns.ltx': 'guns 1'})}",
            "Tool": f"https://github.com{BRANCH}\ttool-main\t - Cy\t Tool\thttps://github.com/a/tool",
        }
        self.states = {
            "G.A.M.M.A. Own": "+",
            MCM: "+",
            "3- Tool - Cy": "-",
            "2- Guns - Bo": "+",
            "1- Sounds - Ana": "+",
            "Audio_separator": "-",
            GUNSLINGER_FOLDER: "+",
            "Large": "+",
        }
        site.files[BRANCH] = pack({"tool-main/gamedata/tool.script": "tool 1"})
        self._first_commits()

    @staticmethod
    def sounds(version: str = "1") -> dict[str, str]:
        """Return the content of the archive of the mod Sounds."""
        return {
            "Main/gamedata/configs/sounds.ltx": f"sounds {version}",
            "Main/gamedata/Sounds/a.ogg": "a",
            f"Main/gamedata/Sounds/only{version}.ogg": version,
            "readme.txt": "text",
        }

    def _moddb(self, number: int, name: str, files: dict[str, str]) -> str:
        return self.site.add(number, name, pack(files))

    def publish(self, repo: str, files: dict[str, str | None]) -> str:
        """Commit changed files to a repository and return the number of the commit."""
        folder = self.origin / "Grokitach" / repo

        if not folder.exists():
            folder.mkdir(parents=True)
            self._git(folder, "init", "-q", "-b", "main")

        for path, text in files.items():
            if text is None:
                (folder / path).unlink()
            else:
                write(folder / path, text.encode())

        self._git(folder, "add", "-A")
        self._git(folder, "commit", "-q", "--allow-empty", "-m", "a")

        return self._git(folder, "rev-parse", "HEAD")

    @staticmethod
    def _git(folder: Path, *arguments: str) -> str:
        command = ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *arguments]
        result = subprocess.run(
            command, cwd=folder, check=True, capture_output=True, env=os.environ | _AUTHOR
        )

        return result.stdout.decode().strip()

    def definition(self) -> dict[str, str | None]:
        """Return the two list files for the present lines and states."""
        return {
            f"{DATA}/modpack_maker_list.txt": "\n".join([" Heading", *self.lines.values(), ""]),
            f"{DATA}/modlist.txt": "".join(f"{state}{name}\r\n" for name, state in self.states.items()),
        }

    def _first_commits(self) -> None:
        self.publish(
            SETUP,
            {
                "modpack_addons/G.A.M.M.A. Own/gamedata/setup.script": "setup",
                "modpack_addons/G.A.M.M.A. Own/gamedata/own.script": "hidden by the definition",
                "modpack_patches/bin/dxgi.dll": "reshade",
                "modpack_patches/bin/reshade-shaders/Shaders/x.fx": "shader",
            },
        )
        self.publish(LARGE, {"Large/gamedata/textures/t.dds": "large", "README.md": "text"})
        self.publish(GUNSLINGER, {"pack/gamedata/meshes/g.omf": "gunslinger"})
        self.publish(DEFINITION, {f"{ADDONS}/G.A.M.M.A. Own/gamedata/own.script": "own 0"})
        self.publish(
            DEFINITION,
            {
                "G.A.M.M.A_definition_version.txt": "1",
                f"{ADDONS}/G.A.M.M.A. Own/gamedata/own.script": "own 1",
                f"{ADDONS}/{MCM}/{OPTIONS}": options(),
                f"{ADDONS}/1- Sounds - Ana/gamedata/configs/patch.ltx": "patch",
                f"{ADDONS}/notes.txt": "notes",
                f"{PATCHES}/appdata/user.ltx": user_ltx(),
                f"{PATCHES}/appdata/Atmos_Warm.ltx": "warm",
                f"{PATCHES}/bin/ReShade.ini": "[GENERAL]\r\nPresetPath=.\\GAMMA.ini\r\n",
                f"{PATCHES}/bin/game.exe": "game 1",
                f"{PATCHES}/gamedata/configs/p.ltx": "p 1",
                **self.definition(),
            },
        )

    def files(self, folder: Path | None = None) -> Cache:
        """Return the cache of the app with the local server in place of the sites."""
        client = self.site.client()
        state = Path(os.environ["XDG_STATE_HOME"]) / "gamma-gui"

        return Cache(
            folder or self.cache,
            state / "downloads.json",
            client,
            ModDB(client, state / "moddb.json", pause=0),
        )

    def fetch(self) -> None:
        """Put the present repositories and files into the cache, as gamma-launcher does."""
        from gamma_gui.engine.repos import REPOS, Repo

        for name in REPOS:
            Repo(name, self.cache, str(self.origin)).fetch()

        write(self.cache / "sounds.zip", self.site.files["/addons/mirror/1/1/abc"])
        write(self.cache / "guns.zip", self.site.files["/addons/mirror/2/1/abc"])
        write(self.cache / "tool-main.zip", self.site.files[BRANCH])
        write(
            self.cache / ANOMALY_ARCHIVE,
            pack({"fsgame.ltx": "fs", "bin/game.exe": "game 0", "db/a.db": "db"}),
        )

    def expected_mods(self) -> dict[str, str]:
        """Return the files of the first version in the folder mods."""
        return {
            "1- Sounds - Ana/gamedata/configs/sounds.ltx": "sounds 1",
            "1- Sounds - Ana/gamedata/configs/patch.ltx": "patch",
            "1- Sounds - Ana/gamedata/Sounds/a.ogg": "a",
            "1- Sounds - Ana/gamedata/Sounds/only1.ogg": "1",
            "2- Guns - Bo/gamedata/guns.ltx": "guns 1",
            "3- Tool - Cy/gamedata/tool.script": "tool 1",
            "G.A.M.M.A. Own/gamedata/own.script": "own 1",
            "G.A.M.M.A. Own/gamedata/setup.script": "setup",
            f"{MCM}/{OPTIONS}": options(),
            "Large/gamedata/textures/t.dds": "large",
            f"{GUNSLINGER_FOLDER}/gamedata/meshes/g.omf": "gunslinger",
            "notes.txt": "notes",
        }

    def expected_anomaly(self) -> dict[str, str]:
        """Return the files of the first version in the folder of Anomaly."""
        return {
            "fsgame.ltx": "fs",
            "db/a.db": "db",
            "bin/game.exe": "game 1",
            "bin/dxgi.dll": "reshade",
            "bin/ReShade.ini": "[GENERAL]\r\nPresetPath=.\\GAMMA.ini\r\n",
            "bin/reshade-shaders/Shaders/x.fx": "shader",
            "gamedata/configs/p.ltx": "p 1",
            "appdata/user.ltx": user_ltx(),
            "appdata/Atmos_Warm.ltx": "warm",
        }

    def install_with_launcher(self) -> None:
        """Write the first version by hand, with the traces that gamma-launcher leaves."""
        self.fetch()
        gamma, anomaly = self.install.gamma, self.install.anomaly
        archives = {
            "1- Sounds - Ana": "sounds.zip",
            "2- Guns - Bo": "guns.zip",
            "3- Tool - Cy": "tool-main.zip",
        }

        for path, text in self.expected_mods().items():
            write(gamma / "mods" / path, text.encode())

        for path, text in self.expected_anomaly().items():
            write(anomaly / path, text.encode())

        for name, archive in archives.items():
            write(gamma / "mods" / name / "meta.ini", f"[General]\ninstallationFile={archive}\n".encode())

        write(gamma / "mods/Audio_separator/meta.ini", b"[General]\n")
        (gamma / "downloads").symlink_to(self.cache)
        revision = self._git(self.origin / "Grokitach" / DEFINITION, "rev-parse", "HEAD")
        write(gamma / ".Grok's Modpack Installer/revision.txt", f"{revision}\n".encode())
        write(gamma / "ModOrganizer.ini", b"[General]\r\nselected_profile=@ByteArray(G.A.M.M.A)\r\n")
        states = "".join(f"{state}{name}\r\n" for name, state in self.states.items())
        write(gamma / "profiles/G.A.M.M.A/modlist.txt", f"# note\r\n{states}".encode())


def mod(world: World, name: str) -> Mod:
    """Return a mod of the list by its title."""
    fields = world.lines[name].split("\t")

    return Mod(name, name, fields[0], fields[4])
