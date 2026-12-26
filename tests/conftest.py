"""A small synthetic install with the format quirks of the real files."""

from pathlib import Path

import pytest

from gamma_gui.core import reshade, settings, transfer
from gamma_gui.core.guard import RunningPrograms
from gamma_gui.core.install import Install

USER = (
    b"default_controls\r\nbind left kLEFT\r\nbind_sec left kA\r\nfov 80.\r\n"
    b"r__framelimit 100\r\nssfx_il (3.3, 1.5, 0.6, 5.)\r\nname \xcf\xf0\xe8\x98\r\n"
)
AXR = (
    b"[mcm]\r\n"
    b"        Upper/first                      = 1\r\n"
    b"        a/very/long/key/that/goes/past/the/column = true\r\n"
    b"        b/empty                          =\r\n"
    b" \r\n"
    b"[options]\r\n"
    b"        video/fov                        = 80\r\n"
    b" \r\n"
)
VALUES = "gamedata/configs/axr_options.ltx"
SCRIPTS = "gamedata/scripts"


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)

    return path


@pytest.fixture(autouse=True)
def config_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Install:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    # The developer can play while the tests run.
    for module in (settings, transfer, reshade):
        monkeypatch.setattr(module, "running_programs", lambda: RunningPrograms(game=False, organizer=False))

    root = tmp_path / "game"
    write(root / "anomaly/appdata/user.ltx", USER)
    write(root / "gamma/mods/Values" / VALUES, AXR)
    write(root / "gamma/ModOrganizer.ini", b"[General]\r\nselected_profile=@ByteArray(Main)\r\n")
    write(root / "gamma/profiles/Main/modlist.txt", b"# note\r\n+Values\r\n-Off\r\n")

    return Install.from_root(root)
