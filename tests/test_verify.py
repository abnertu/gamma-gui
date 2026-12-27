"""The comparison of an install with the version of GAMMA that it holds."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import write
from site_server import serve
from world import MCM, OPTIONS, World, options, pack, tree

from gamma_gui.cli import main
from gamma_gui.engine.layout import GUNSLINGER_FOLDER, UnknownVersionError
from gamma_gui.engine.verify import Comparer, Comparison, Difference


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    with serve() as site:
        world = World(tmp_path, site)
        world.install_with_launcher()
        yield world


def compare(world: World) -> Comparison:
    return Comparer(world.install, world.files()).installed()


def test_an_untouched_install_has_no_differences(world: World) -> None:
    before = tree(world.install.anomaly.parent)
    result = compare(world)

    assert result.differences == {}
    assert result.layout.missing == []
    assert tree(world.install.anomaly.parent) == before


def test_each_kind_of_difference_is_found(world: World) -> None:
    mods, anomaly = world.install.gamma / "mods", world.install.anomaly
    write(world.cache / "sounds-old.zip", pack(world.sounds("0")))
    (mods / "2- Guns - Bo/gamedata/guns.ltx").unlink()
    (mods / GUNSLINGER_FOLDER / "gamedata/meshes/g.omf").unlink()
    write(mods / "1- Sounds - Ana/gamedata/configs/sounds.ltx", b"mine")
    write(mods / "1- Sounds - Ana/gamedata/configs/new.ltx", b"mine")
    write(mods / "1- Sounds - Ana/gamedata/Sounds/only0.ogg", b"0")
    write(mods / "G.A.M.M.A. Own/gamedata/own.script", b"own 0")
    write(anomaly / "bin/game.exe", b"game 0")
    write(anomaly / "bin/other.dll", b"mine")
    (anomaly / "appdata/Atmos_Warm.ltx").unlink()

    # These files change without a fault of the install.
    write(mods / MCM / OPTIONS, options(**{"sounds/level": "9"}).encode())
    write(anomaly / "appdata/user.ltx", b"fov 90.\r\n")
    write(anomaly / "appdata/console_history.txt", b"text")
    write(anomaly / "bin/ReShade.ini", b"[GENERAL]\r\n")
    write(anomaly / "bin/dxgi.log", b"text")
    write(anomaly / "fsgame.ltx", b"moved saves")
    write(mods / "2- Guns - Bo/meta.ini", b"[General]\ninstallationFile=guns.zip\ncomments=note\n")
    write(mods / "My own mod/gamedata/a.ltx", b"mine")
    (mods / "3- Tool - Cy/meta.ini").unlink()

    assert compare(world).differences == {
        "1- Sounds - Ana": Difference(
            old=["gamedata/Sounds/only0.ogg"], own=["gamedata/configs/new.ltx", "gamedata/configs/sounds.ltx"]
        ),
        "2- Guns - Bo": Difference(missing=["gamedata/guns.ltx"]),
        GUNSLINGER_FOLDER: Difference(missing=["gamedata/meshes/g.omf"]),
        "G.A.M.M.A. Own": Difference(old=["gamedata/own.script"]),
        "": Difference(missing=["appdata/Atmos_Warm.ltx"], old=["bin/game.exe"], own=["bin/other.dll"]),
    }


def test_a_name_in_another_case_is_the_same_file(world: World) -> None:
    folder = world.install.gamma / "mods/1- Sounds - Ana/gamedata"
    (folder / "Sounds").rename(folder / "sounds")

    assert compare(world).differences == {}


def test_a_mod_without_its_archive_is_named(world: World) -> None:
    (world.cache / "guns.zip").unlink()

    assert compare(world).layout.missing == ["2- Guns - Bo"]


@pytest.mark.parametrize("revision", ["Custom: 1234", "1" * 40, ""])
def test_an_unknown_version_is_refused(world: World, revision: str) -> None:
    write(world.install.gamma / ".Grok's Modpack Installer/revision.txt", revision.encode())

    with pytest.raises(UnknownVersionError):
        compare(world)


def test_the_command_lists_the_differences(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = world.install.anomaly.parent
    write(world.install.gamma / "mods/2- Guns - Bo/gamedata/guns.ltx", b"secret")
    before = tree(root)
    monkeypatch.setattr("sys.argv", ["gamma-gui", "verify", "--root", str(root)])

    assert main() == 0
    assert (
        capsys.readouterr().out.splitlines()[0] == "changed or added by you: 2- Guns - Bo/gamedata/guns.ltx"
    )
    assert tree(root) == before
