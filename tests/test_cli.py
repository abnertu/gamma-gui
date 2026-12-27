"""The commands follow the rules of the menus."""

from pathlib import Path

import pytest
from conftest import AXR, USER, write
from menus import BUILT_IN, add_script

from gamma_gui import cli
from gamma_gui.core import settings
from gamma_gui.core.guard import RunningPrograms
from gamma_gui.core.install import Install
from gamma_gui.core.presets import Library


@pytest.fixture(autouse=True)
def game_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "running_programs", lambda: RunningPrograms(game=False, organizer=False))


def run(monkeypatch: pytest.MonkeyPatch, install: Install, *arguments: str) -> int:
    root = str(install.anomaly.parent)
    monkeypatch.setattr("sys.argv", ["gamma-gui", *arguments, "--root", root])

    return cli.main()


def test_set_changes_both_copies_of_an_option(install: Install, monkeypatch: pytest.MonkeyPatch) -> None:
    add_script(install, "ui_options", BUILT_IN)
    copy = b"        video/basic/framelimit           = "
    write(install.axr_options, AXR.replace(b"[options]\r\n", b"[options]\r\n" + copy + b"0\r\n"))

    assert run(monkeypatch, install, "set", "user:r__framelimit", "144") == 0
    assert b"r__framelimit 144\r\n" in install.user_ltx.read_bytes()
    assert copy + b"144\r\n" in install.axr_options.read_bytes()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("user:r__framelimt", "100"),
        ("other:key", "1"),
        ("user:r__framelimit", "fast"),
        ("user:mouse_invert", "maybe"),
    ],
)
def test_set_refuses_what_the_game_does_not_know(
    install: Install, monkeypatch: pytest.MonkeyPatch, key: str, value: str
) -> None:
    entry = '{ id= "mouse_invert", type= "check", val= 1, cmd= "mouse_invert" },'
    group = f'{{ id= "control", gr={{ {{ id= "general", sh=true, gr={{ {entry} }} }}, }} }},'
    add_script(install, "ui_options", BUILT_IN.replace("  options = {\n", f"  options = {{ {group}\n", 1))
    write(install.user_ltx, USER + b"mouse_invert off\r\n")
    before = install.user_ltx.read_bytes(), install.axr_options.read_bytes()

    assert run(monkeypatch, install, "set", key, value) == 1
    assert (install.user_ltx.read_bytes(), install.axr_options.read_bytes()) == before


def test_import_flags(
    install: Install, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_script(install, "ui_options", BUILT_IN)
    # The name has a command for the terminal and a byte that is no text.
    exported = USER.replace(b"name \xcf\xf0\xe8\x98", b"name \x98\x1b[31m")
    write(install.user_ltx, exported + b"vid_mode 1x1\r\nother\x1b\x98 1\r\n")
    write(install.anomaly / "bin/Stock.ini", b"Techniques=\n")
    ini = write(install.anomaly / "bin/ReShade.ini", b"[GENERAL]\r\nPresetPath=.\\Stock.ini\r\n")
    file = str(tmp_path / "a.zip")
    assert run(monkeypatch, install, "export", file) == 0
    assert run(monkeypatch, install, "export", file) == 1

    other = USER.replace(b"fov 80.", b"fov 70.") + b"vid_mode 2x2\r\n"
    write(install.user_ltx, other)
    write(ini, ini.read_bytes().replace(b"Stock", b"Gone"))
    capsys.readouterr()

    assert run(monkeypatch, install, "import", file, "--preview") == 0
    output = capsys.readouterr().out
    assert "user:fov: 70. -> 80." in output
    assert "user:name: \u041f\u0440\u0438\\x98 -> \\x98\\x1b[31m\n" in output
    assert install.user_ltx.read_bytes() == other

    assert run(monkeypatch, install, "import", file, "--no-reshade") == 0
    # The values are personal data.
    output = capsys.readouterr().out
    assert "70." not in output
    assert "changed values of user: 2\n" in output
    assert "skipped, setting of a device: user:vid_mode\n" in output
    assert "skipped, unknown command: other\\x1b\\x98\n" in output
    assert install.user_ltx.read_bytes() == exported + b"vid_mode 2x2\r\n"
    assert b"Gone" in ini.read_bytes()

    assert run(monkeypatch, install, "import", file, "--devices") == 0
    assert install.user_ltx.read_bytes() == exported + b"vid_mode 1x1\r\n"
    assert b"Stock" in ini.read_bytes()


def test_reshade_reinstall(
    install: Install, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = install.anomaly / "bin"
    copy = install.gamma / ".Grok's Modpack Installer/G.A.M.M.A/modpack_patches/bin"

    for name, data in {
        "dxgi.dll": b"MZ",
        "d3d9.dll": b"MZ",
        "ReShade.ini": b"[GENERAL]\r\nPresetPath=.\\A.ini\r\n",
        "A.ini": b"Techniques=\n",
    }.items():
        write(copy / name, data)
        write(folder / name, data)

    write(folder / "dxgi.dll", b"other")
    (folder / "d3d9.dll").unlink()
    assert run(monkeypatch, install, "reshade", "status") == 0
    output = capsys.readouterr().out
    assert "missing file of ReShade: d3d9.dll\ndiffers from GAMMA: dxgi.dll\n" in output

    assert run(monkeypatch, install, "reshade", "add-missing") == 0
    assert "added: d3d9.dll" in capsys.readouterr().out
    assert (folder / "dxgi.dll").read_bytes() == b"other"

    assert run(monkeypatch, install, "reshade", "reinstall") == 0
    assert "replaced files: " in capsys.readouterr().out
    assert (folder / "dxgi.dll").read_bytes() == b"MZ"


def test_a_preset_replaces_a_value_that_is_no_text(
    install: Install, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # One letter in UTF-8 has a byte that the encoding of the game does not define.
    write(install.user_ltx, USER.replace(b"fov 80.", b"fov \xd0\x98"))
    write(Library().folder / "own.toml", b'name = "Own"\n[user]\nfov = "90"\n')
    assert run(monkeypatch, install, "preset", "apply", "Own") == 0
    assert "\\x98 -> 90" in capsys.readouterr().out
    assert b"fov 90\r\n" in install.user_ltx.read_bytes()
