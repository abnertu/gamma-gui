"""The commands follow the rules of the menus."""

import pytest
from conftest import AXR, USER, write
from menus import BUILT_IN, add_script

from gamma_gui import cli
from gamma_gui.core import settings
from gamma_gui.core.guard import RunningPrograms
from gamma_gui.core.install import Install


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
