"""A new install of a small GAMMA, and the commands for an install and an update."""

import hashlib
import os
import signal
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import write
from site_server import serve
from test_apply import CLOSED, STOPPER
from test_update import GUNS, SOUNDS, publish_second_version, quiet
from world import MCM, OPTIONS, World, pack, tree, user_ltx

from gamma_gui import cli, update_cli
from gamma_gui.config import Config
from gamma_gui.core import reshade, settings
from gamma_gui.core.install import Install
from gamma_gui.core.settings import Settings
from gamma_gui.engine import apply, install
from gamma_gui.engine.apply import ORGANIZER_ARCHIVE, Update, pending
from gamma_gui.engine.check import Check
from gamma_gui.engine.download import Cache, Wanted
from gamma_gui.engine.install import FolderError, NewInstall
from gamma_gui.engine.layout import ANOMALY_ARCHIVE
from gamma_gui.engine.organizer import Organizer, read_folder
from gamma_gui.engine.repos import DEFINITION
from gamma_gui.engine.verify import Comparer
from gamma_gui.engine.web import Client

ORGANIZER = {"ModOrganizer.exe": "program", "plugins/a.dll": "plugin"}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))

    for module in (settings, reshade, apply):
        monkeypatch.setattr(module, "running_programs", lambda: CLOSED)

    with serve() as site:
        world = World(tmp_path, site)
        anomaly = pack(
            {"appdata/user.ltx.update": "", "fsgame.ltx": "fs", "bin/game.exe": "game 0", "db/a.db": "db"}
        )
        site.files["/anomaly"], site.files["/organizer"] = anomaly, pack(ORGANIZER)
        base = tuple(
            Wanted(
                f"https://github.com{path}",
                "https://github.com/page",
                name,
                len(site.files[path]),
                hashlib.md5(site.files[path]).hexdigest(),
            )
            for path, name in (("/anomaly", ANOMALY_ARCHIVE), ("/organizer", ORGANIZER_ARCHIVE))
        )
        monkeypatch.setattr(install, "BASE", base)
        yield world


@pytest.fixture
def commands(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """Let the commands use the local sites, a small need for space, and no page of the real world."""
    monkeypatch.setattr(update_cli, "open_cache", lambda *_, **__: world.files())
    monkeypatch.setattr(update_cli, "new_cache", lambda *_, **__: world.files())
    monkeypatch.setattr(update_cli, "Check", lambda target, cache: Check(target, cache, str(world.origin)))
    monkeypatch.setattr(update_cli, "NewInstall", lambda target, cache: new_install(world, cache))
    monkeypatch.setattr(install, "GAMMA_SIZE", 10**6)
    monkeypatch.setattr(install, "ANOMALY_SIZE", 10**6)
    monkeypatch.setattr(install, "CACHE_SIZE", 10**6)
    monkeypatch.setattr(update_cli, "download_folder", lambda: world.cache.parent / "Downloads")

    return world


def new_install(world: World, cache: Cache | None = None) -> NewInstall:
    return NewInstall(world.install, cache or world.files(), str(world.origin), install.BASE)


def run(monkeypatch: pytest.MonkeyPatch, world: World, *arguments: str) -> int:
    root = str(world.install.anomaly.parent)
    monkeypatch.setattr("sys.argv", ["gamma-gui", *arguments, "--root", root])

    return cli.main()


def installed(world: World) -> dict[str, bytes]:
    files = tree(world.install.anomaly.parent)

    return {
        path: data
        for path, data in files.items()
        if not path.startswith("gamma/downloads/") and not path.endswith("gamma-gui.id")
    }


def make(world: World) -> None:
    check = new_install(world)

    for step in (check.compare, check.fetch, check.find_files, check.download):
        step(quiet)

    Update(check.comparer, Client(), quiet).start(check.plan(), {})


def test_a_new_install_equals_the_published_files(world: World) -> None:
    make(world)
    gamma, anomaly = world.install.gamma, world.install.anomaly
    mods = {
        path: data.decode() for path, data in tree(gamma / "mods").items() if not path.endswith("meta.ini")
    }

    assert mods == world.expected_mods()
    wanted = world.expected_anomaly()
    user = user_ltx() + "rs_screenmode borderless\r\n"
    assert {path: data.decode() for path, data in tree(anomaly).items()} == wanted | {
        "appdata/user.ltx": user,
        # The launcher of Anomaly uses this file up at its first start.
        "appdata/user.ltx.update": "",
    }
    assert {name: (gamma / name).read_text() for name in ORGANIZER} == ORGANIZER
    assert (gamma / "downloads").resolve() == world.cache
    lines = (gamma / "profiles/G.A.M.M.A/modlist.txt").read_text().splitlines()
    assert [line for line in lines if not line.startswith("#")] == [
        f"{state}{name}" for name, state in world.states.items()
    ]
    assert "LocalSettings=true" in (gamma / "profiles/G.A.M.M.A/settings.txt").read_text()
    assert not list(gamma.glob("gamma-gui-backup"))

    comparison = Comparer(world.install, world.files()).installed(lambda _done, _total: None)
    assert comparison.differences == {}


def test_a_new_install_needs_no_first_choice(world: World, tmp_path: Path) -> None:
    world.install = Install.from_root(tmp_path / "Spiele, éa 'x'")
    make(world)
    # The way of Qt: quotes around a comma, bytes of UTF-8 as numbers, and also the hex digit after them.
    folder = "Z:" + str(tmp_path).replace("/", r"\\") + r"\\Spiele, \xc3\xa9\x61 'x'\\anomaly"
    text = (
        "[General]\r\ngameName=STALKER Anomaly\r\nselected_profile=@ByteArray(G.A.M.M.A)\r\n"
        f'gamePath="@ByteArray({folder})"\r\nversion=2.5.2\r\nfirst_start=false\r\n'
    )
    assert (world.install.gamma / "ModOrganizer.ini").read_bytes() == text.encode()
    assert read_folder(world.install)[0] is Organizer.READY
    assert Settings.load(world.install).axr.path == world.install.gamma / "mods" / MCM / OPTIONS


@pytest.mark.parametrize("name", ["a;b", "a:b", "a\\b", "a?"])
def test_a_folder_that_windows_cannot_use_keeps_the_steps_by_hand(
    world: World, tmp_path: Path, name: str
) -> None:
    world.install = Install.from_root(tmp_path / name)
    make(world)
    assert not (world.install.gamma / "ModOrganizer.ini").exists()


def test_an_update_leaves_the_file_of_mod_organizer_alone(
    commands: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    make(commands)
    file = commands.install.gamma / "ModOrganizer.ini"
    data = file.read_bytes().replace(b"2.5.2", b"2.6.0") + b"\r\n[customExecutables]\r\nsize=0\n"
    file.write_bytes(data)
    publish_second_version(commands)

    assert run(monkeypatch, commands, "update", "--yes") == 0
    assert file.read_bytes() == data


def test_an_update_works_before_the_first_start_of_mod_organizer(
    commands: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    make(commands)
    # An earlier version of the app did not write this file.
    (commands.install.gamma / "ModOrganizer.ini").unlink()
    options = commands.install.gamma / "mods" / MCM / OPTIONS
    options.write_bytes(options.read_bytes().replace(b"= 5", b"= 9"))
    publish_second_version(commands)

    assert run(monkeypatch, commands, "update", "--yes") == 0
    assert b"sounds/level                     = 9" in options.read_bytes()
    assert b"sounds/loud                      = false" in options.read_bytes()
    text = (commands.install.anomaly / "appdata/user.ltx").read_text()
    assert "fov 80.\n" in text
    assert "rs_screenmode borderless\n" in text
    assert "+4- New - Di" in (commands.install.gamma / "profiles/G.A.M.M.A/modlist.txt").read_text()
    assert not (commands.install.gamma / "ModOrganizer.ini").exists()


def test_a_folder_with_other_content_is_refused(world: World, tmp_path: Path) -> None:
    write(world.install.gamma / "save.txt", b"mine")

    with pytest.raises(FolderError, match="not empty"):
        make(world)

    assert tree(world.install.gamma) == {"save.txt": b"mine"}
    inside = Install(tmp_path / "a", tmp_path / "b")

    with pytest.raises(FolderError, match="must not be in"):
        NewInstall(inside, world.files(tmp_path / "b/cache")).compare(quiet)


@pytest.mark.parametrize("left", [*range(20), 35, 50])
def test_a_stopped_install_goes_on(world: World, tmp_path: Path, left: int) -> None:
    root = world.install.anomaly.parent
    check = new_install(world)

    for step in (check.compare, check.fetch, check.find_files, check.download):
        step(quiet)

    plan = check.plan()
    total = STOPPER.run(tmp_path, lambda: Update(check.comparer, Client(), quiet).start(plan, {}), left)
    assert total == left + 1

    if pending(Comparer(world.install, world.files()).identity):
        Update(Comparer(world.install, world.files()), Client(), quiet).finish()
    else:
        assert not [path for path in tree(root) if not path.startswith("gamma/downloads/")]
        make(world)

    assert {path: data.decode() for path, data in tree(world.install.gamma / "mods").items()}.items() >= (
        world.expected_mods().items()
    )
    assert (world.install.gamma / "plugins/a.dll").read_text() == "plugin"
    assert (world.install.gamma / "ModOrganizer.exe").read_text() == "program"
    assert b"borderless" in (world.install.anomaly / "appdata/user.ltx").read_bytes()
    assert read_folder(world.install)[0] is Organizer.READY
    assert Comparer(world.install, world.files()).installed(lambda _done, _total: None).differences == {}


def test_the_install_command(
    commands: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("builtins.input", lambda _question: "n")
    assert run(monkeypatch, commands, "install") == 1
    assert "space on the disk" in capsys.readouterr().out
    assert not commands.install.gamma.exists()

    monkeypatch.setattr("builtins.input", lambda _question: "y")
    assert run(monkeypatch, commands, "install") == 0
    assert "next: " in capsys.readouterr().out
    assert Config.load().gamma == str(commands.install.gamma)
    assert run(monkeypatch, commands, "verify") == 0
    assert "folders with differences: 0" in capsys.readouterr().out


def test_the_update_command_lists_the_work_without_values(
    commands: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    commands.install_with_launcher()
    assert run(monkeypatch, commands, "update", "--check") == 0
    assert "everything is up to date" in capsys.readouterr().out
    user = commands.install.anomaly / "appdata/user.ltx"
    user.write_bytes(user_ltx(snd_volume_eff="0.123").encode())
    publish_second_version(commands)
    # The app reads a page again only after an hour.
    (commands.cache.parent / "state/gamma-gui/moddb.json").unlink()
    before = installed(commands)

    assert run(monkeypatch, commands, "update", "--check") == 0
    text = capsys.readouterr().out
    assert installed(commands) == before

    for line in (
        "GAMMA has a new version",
        "new mod: 4- New - Di",
        f"changed mod: {SOUNDS}",
        f"removed mod, goes to the backup: {GUNS}",
        "file of Anomaly: bin/game.exe",
        "new value of GAMMA: fov",
        "your value stays: snd_volume_eff",
        "download: ",
        "space on the disk of ",
    ):
        assert line in text

    assert "0.123" not in text
    assert "80." not in text

    # Without an answer, nothing starts.
    monkeypatch.setattr("builtins.input", lambda _question: "")
    assert run(monkeypatch, commands, "update") == 1
    assert installed(commands) == before

    assert run(monkeypatch, commands, "update", "--yes", "--keep", GUNS) == 0
    assert (commands.install.gamma / "mods" / GUNS / "gamedata/guns.ltx").exists()
    text = capsys.readouterr().out
    assert "backup: " in text
    assert "0.123" not in text

    # The user has to say it only one time, and can change their mind.
    assert run(monkeypatch, commands, "update", "--check") == 0
    text = capsys.readouterr().out
    assert "everything is up to date" in text
    assert f"you keep a mod that GAMMA dropped: {GUNS}" in text
    assert run(monkeypatch, commands, "update", "--yes", "--no-keep", GUNS) == 0
    assert not (commands.install.gamma / "mods" / GUNS).exists()


def test_the_update_command_skips_only_what_the_user_names(
    commands: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    commands.install_with_launcher()
    publish_second_version(commands)
    commands.site.faults = {"/addons/mirror/4/1/abc": 404}
    monkeypatch.setattr(update_cli, "download_folder", lambda: commands.cache.parent / "a\x1b[31m")
    before = installed(commands)

    assert run(monkeypatch, commands, "update", "--yes") == 1
    text = capsys.readouterr().err
    assert r"/a\x1b[31m and" in text
    assert "no file: 4- New - Di" in text
    assert "https://www.moddb.com/mods/m/addons/4" in text
    assert installed(commands) == before

    # The skip of a mod that has its file has no effect.
    assert run(monkeypatch, commands, "update", "--yes", "--skip", "4- New - Di", "--skip", SOUNDS) == 0
    mods = commands.install.gamma / "mods"
    assert not (mods / "4- New - Di").exists()
    assert (mods / SOUNDS / "gamedata/configs/sounds.ltx").read_text() == "sounds 2"

    # The next look asks for it again.
    commands.site.faults = {}
    assert run(monkeypatch, commands, "update", "--yes") == 0
    assert (mods / "4- New - Di/gamedata/new.ltx").read_text() == "new"


def test_ctrl_c_stops_the_update_command(
    commands: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    commands.install_with_launcher()
    publish_second_version(commands)

    def interrupt(step: str, done: int, _total: int) -> None:
        if (step, done) == ("build", 1):
            os.kill(os.getpid(), signal.SIGINT)

    before = signal.getsignal(signal.SIGINT)

    with monkeypatch.context() as patch:
        patch.setattr(update_cli, "show_progress", interrupt)
        assert run(monkeypatch, commands, "update", "--yes") == 130

    assert signal.getsignal(signal.SIGINT) is before
    assert "Run the command again" in capsys.readouterr().err
    assert run(monkeypatch, commands, "update", "--check") == 1
    assert run(monkeypatch, commands, "update") == 0
    capsys.readouterr()
    assert run(monkeypatch, commands, "update", "--check") == 0
    assert "everything is up to date" in capsys.readouterr().out


def test_a_picked_file_counts_for_a_page_that_nobody_can_read(world: World, tmp_path: Path) -> None:
    world.install_with_launcher()
    publish_second_version(world)
    world.site.faults = {"/mods/m/addons/4": 403}
    check = Check(world.install, world.files(), str(world.origin))

    for step in (check.compare, check.fetch, check.find_files, check.download):
        step(quiet)

    write(tmp_path / "new file.zip", world.site.files["/addons/mirror/4/1/abc"])
    check.take_file("4- New - Di", tmp_path / "new file.zip")
    assert check.blocked == []
    Update(check.comparer, Client(), quiet).start(check.plan(), check.installed.record.commits)
    assert (world.install.gamma / "mods/4- New - Di/gamedata/new.ltx").read_text() == "new"
    assert (tmp_path / "new file.zip").exists()


def test_a_dropped_patch_stays_without_the_archive_of_anomaly(world: World) -> None:
    world.install_with_launcher()
    (world.cache / ANOMALY_ARCHIVE).unlink()
    world.publish(DEFINITION, {"G.A.M.M.A/modpack_patches/bin/game.exe": None})
    check = Check(world.install, world.files(), str(world.origin))

    for step in (check.compare, check.fetch, check.find_files):
        step(quiet)

    # The archive could hold another version of this file, and the game needs it.
    assert check.plan().obsolete == []


def test_the_command_takes_a_named_file(
    commands: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    commands.install_with_launcher()
    publish_second_version(commands)
    commands.site.faults = {"/mods/m/addons/4": 403}
    file = write(tmp_path / "from browser.zip", commands.site.files["/addons/mirror/4/1/abc"])

    assert run(monkeypatch, commands, "update", "--yes") == 1
    assert "--file NAME PATH" in capsys.readouterr().err
    assert run(monkeypatch, commands, "update", "--yes", "--file", "4- New - Di", str(file)) == 0
    assert (commands.install.gamma / "mods/4- New - Di/gamedata/new.ltx").read_text() == "new"


def test_the_command_takes_a_named_file_for_a_mod_that_keeps_its_old_one(
    commands: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    commands.install_with_launcher()
    commands.site.faults = {"/mods/m/addons/1": 403}
    file = write(tmp_path / "from browser.zip", pack(commands.sounds("2")))

    # Nothing else is new, so only the named file starts the update.
    assert run(monkeypatch, commands, "update", "--yes", "--file", SOUNDS, str(file)) == 0
    sounds = commands.install.gamma / "mods" / SOUNDS / "gamedata/configs/sounds.ltx"
    assert sounds.read_text() == "sounds 2"
    capsys.readouterr()

    # The next check keeps the file, and tells why it knows no newer one.
    assert run(monkeypatch, commands, "update", "--check") == 0
    text = capsys.readouterr().out
    assert "everything is up to date" in text
    assert f"{SOUNDS}: the site refuses the app" in text
