"""The apply step of an update: the new files, the files of the user, and a stop at any place."""

import os
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import write
from site_server import serve
from test_update import GUNS, SOUNDS, TOOL, look, publish_second_version, quiet
from world import ADDONS, MCM, OPTIONS, PATCHES, World, options, pack, tree, user_ltx

from gamma_gui.core import reshade, settings
from gamma_gui.core.guard import RunningPrograms
from gamma_gui.core.pending import UpdatePendingError
from gamma_gui.core.reshade import Reshade
from gamma_gui.core.settings import Key, Settings
from gamma_gui.engine import apply
from gamma_gui.engine.apply import ApplyError, LostFilesError, ProgramRunningError, Result, Update, pending
from gamma_gui.engine.check import Check
from gamma_gui.engine.download import OtherFileError
from gamma_gui.engine.journal import Journal
from gamma_gui.engine.layout import GUNSLINGER_FOLDER
from gamma_gui.engine.repos import DEFINITION
from gamma_gui.engine.space import SpaceError
from gamma_gui.engine.verify import REVISION, Comparer
from gamma_gui.engine.web import CancelledError, Client
from gamma_gui.i18n import Translator

CLOSED = RunningPrograms(game=False, organizer=False)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    for module in (settings, reshade, apply):
        monkeypatch.setattr(module, "running_programs", lambda: CLOSED)

    with serve() as site:
        world = World(tmp_path, site)
        world.install_with_launcher()
        yield world


def start(world: World, check: Check | None = None, client: Client | None = None) -> Result:
    check = check or look(world)
    update = Update(check.comparer, client or Client(), quiet)

    return update.start(check.plan(), check.installed.record.commits)


def finish(world: World) -> Result:
    return Update(Comparer(world.install, world.files()), Client(), quiet).finish()


def change_as_user(world: World) -> None:
    """Change files of each kind, as a user does."""
    mods, anomaly = world.install.gamma / "mods", world.install.anomaly
    write(mods / SOUNDS / "gamedata/configs/sounds.ltx", b"mine")
    write(mods / SOUNDS / "gamedata/configs/extra.ltx", b"mine too")
    write(mods / "G.A.M.M.A. Own/gamedata/own.script", b"mine, and GAMMA has nothing new")
    write(mods / MCM / OPTIONS, options(**{"sounds/level": "9"}).encode())
    write(mods / "My mod/gamedata/a.ltx", b"mine")
    write(anomaly / "bin/game.exe", b"my game")
    write(anomaly / "bin/ReShade.ini", b"[GENERAL]\r\nPresetPath=.\\Mine.ini\r\n")
    write(anomaly / "appdata/user.ltx", user_ltx(fov="100.", hud_scale="2").encode())
    text = "# note\r\n+My mod\r\n" + "".join(
        f"{'-' if name == 'Large' else state}{name}\r\n" for name, state in world.states.items()
    )
    write(world.install.gamma / "profiles/G.A.M.M.A/modlist.txt", text.encode())


def result(world: World) -> dict[str, bytes]:
    """Return all files of the install without the dates in their names."""
    files = {}

    for path, data in tree(world.install.anomaly.parent).items():
        parts = path.split("/")

        if "gamma-gui-backup" in parts:
            del parts[parts.index("gamma-gui-backup") + 1]

        # The app marks the install at its first record, which is not a change of the game.
        if parts[-1] == "gamma-gui.id":
            continue

        if parts[1] != "downloads" and not parts[-1].startswith("modlist.txt."):
            files["/".join(parts)] = data

    return files


def test_only_changed_folders_get_exactly_the_new_files(world: World) -> None:
    mods, anomaly = world.install.gamma / "mods", world.install.anomaly
    publish_second_version(world)
    kept = (mods / GUNSLINGER_FOLDER).stat().st_ino
    dropped = (
        world.install.gamma / ".Grok's Modpack Installer/G.A.M.M.A/modpack_patches/gamedata/configs/p.ltx"
    )
    write(dropped, b"p 1")
    first = start(world)

    assert (mods / GUNSLINGER_FOLDER).stat().st_ino == kept
    assert tree(mods / SOUNDS).keys() == {
        "meta.ini",
        "gamedata/configs/sounds.ltx",
        "gamedata/configs/patch.ltx",
        "gamedata/Sounds/a.ogg",
        "gamedata/Sounds/only2.ogg",
    }
    assert (mods / SOUNDS / "gamedata/configs/sounds.ltx").read_text() == "sounds 2"
    assert "installationFile=sounds-2.zip\n" in (mods / SOUNDS / "meta.ini").read_text()
    assert (mods / TOOL / "gamedata/tool.script").read_text() == "tool 2"
    assert (mods / "4- New - Di/gamedata/new.ltx").read_text() == "new"
    assert (mods / "Large/gamedata/textures/t.dds").read_text() == "large 2"
    assert (anomaly / "bin/game.exe").read_text() == "game 2"
    assert not (anomaly / "gamedata/configs/p.ltx").exists()
    copy = world.install.gamma / ".Grok's Modpack Installer"
    assert (copy / "G.A.M.M.A/modpack_patches/bin/game.exe").read_text() == "game 2"
    assert (copy / "G.A.M.M.A/modpack_patches/bin/dxgi.dll").read_text() == "reshade"
    assert not dropped.exists()
    assert (copy / "revision.txt").read_text() == f"{first.revision}\n"
    assert not list(world.install.gamma.glob(".gamma-gui-*"))

    before = {path: path.stat().st_mtime_ns for path in world.install.gamma.rglob("*") if path.is_file()}
    assert look(world).plan().empty
    assert {path: path.stat().st_mtime_ns for path in before} == before


def test_user_files_go_to_the_backup(world: World) -> None:
    mods, anomaly = world.install.gamma / "mods", world.install.anomaly
    change_as_user(world)
    publish_second_version(world)
    done = start(world)

    [gamma_backup, anomaly_backup] = done.backups
    assert tree(gamma_backup / "mods") == {
        f"{SOUNDS}/gamedata/configs/sounds.ltx": b"mine",
        f"{SOUNDS}/gamedata/configs/extra.ltx": b"mine too",
        f"{GUNS}/gamedata/guns.ltx": b"guns 1",
        f"{GUNS}/meta.ini": b"[General]\ninstallationFile=guns.zip\n",
    }
    assert tree(anomaly_backup) == {"bin/game.exe": b"my game"}
    assert done.size == sum(len(data) for path in done.backups for data in tree(path).values())
    assert (mods / "G.A.M.M.A. Own/gamedata/own.script").read_bytes() == b"mine, and GAMMA has nothing new"
    assert (mods / "My mod/gamedata/a.ltx").read_bytes() == b"mine"
    assert (anomaly / "bin/game.exe").read_text() == "game 2"


def test_personal_files_are_merged_and_the_history_undoes_it(world: World) -> None:
    change_as_user(world)
    publish_second_version(world)
    start(world)
    now = Settings.load(world.install)
    read = {name: now.get(Key.parse(name)) for name in ("user:fov", "user:snd_volume_eff", "user:hud_scale")}

    assert read == {"user:fov": "100.", "user:snd_volume_eff": "0.5", "user:hud_scale": "2"}
    assert now.get(Key.parse("mcm:sounds/level")) == "9"
    assert now.get(Key.parse("mcm:sounds/loud")) == "false"
    now.restore(now.backups.list()[-1])
    assert now.get(Key.parse("user:snd_volume_eff")) == "1."
    assert now.get(Key.parse("mcm:sounds/loud")) == "true"

    lines = (world.install.gamma / "profiles/G.A.M.M.A/modlist.txt").read_text().splitlines()
    assert lines == [
        "# note",
        "+My mod",
        "+G.A.M.M.A. Own",
        f"+{MCM}",
        f"-{TOOL}",
        f"+{SOUNDS}",
        "-Audio_separator",
        f"+{GUNSLINGER_FOLDER}",
        "-Large",
        "+4- New - Di",
    ]
    assert len(list((world.install.gamma / "profiles/G.A.M.M.A").glob("modlist.txt.*"))) == 1


def test_options_in_a_renamed_folder_are_merged(world: World) -> None:
    mods = world.install.gamma / "mods"
    (mods / MCM).rename(mods / "My values")
    write(mods / "My values" / OPTIONS, options(**{"sounds/level": "9"}).encode())
    path = world.install.gamma / "profiles/G.A.M.M.A/modlist.txt"
    path.write_bytes(path.read_bytes().replace(MCM.encode(), b"My values"))
    publish_second_version(world)
    start(world)

    # The game still reads the folder of the user, which now has the new value of GAMMA too.
    assert world.install.axr_options == mods / "My values" / OPTIONS
    now = Settings.load(world.install)
    assert (now.get(Key.parse("mcm:sounds/level")), now.get(Key.parse("mcm:sounds/loud"))) == ("9", "false")


def test_reshade_of_the_user_stays(world: World) -> None:
    folder = world.install.anomaly / "bin"
    write(folder / "reshade-presets/Mine.ini", b"Techniques=A@x.fx\n")
    Reshade(world.install).install("DeepZone")
    before = {name: data for name, data in tree(folder).items() if name not in ("game.exe",)}
    publish_second_version(world)
    patches = "G.A.M.M.A/modpack_patches/bin"
    changes: dict[str, str | None] = {
        f"{patches}/ReShade.ini": "[GENERAL]\r\nKeyMenu=1\r\n",
        # The app has a file at this place too.
        f"{patches}/reshade-presets/DeepZone.ini": "Techniques=B@x.fx\n",
    }
    world.publish(DEFINITION, changes)

    assert start(world).other_reshade
    assert {name: data for name, data in tree(folder).items() if name not in ("game.exe",)} == before
    assert Reshade(world.install).selected == "DeepZone"


class Stop(BaseException):
    """The process ends here."""


class Stopper:
    """End the work before the change with the given number."""

    def __init__(self) -> None:
        self.root = ""
        self.left: int | None = None
        self.count = 0
        sys.addaudithook(self._hook)

    def _hook(self, event: str, arguments: tuple[object, ...]) -> None:
        if not self.root:
            return

        if event == "open":
            is_change = isinstance(arguments[2], int) and bool(arguments[2] & 3)
            paths = arguments[:1]
        else:
            is_change = event in ("os.rename", "os.remove", "os.rmdir", "os.mkdir")
            paths = arguments[:2] if event == "os.rename" else arguments[:1]

        # Work inside the staging folder alone has no effect on the game.
        if not is_change or not any(self._counts(str(path)) for path in paths):
            return

        self.count += 1

        if self.left is not None and self.count > self.left:
            raise Stop

    def _counts(self, path: str) -> bool:
        return path.startswith(self.root) and apply.STAGING not in path

    def run(self, root: Path, work: Callable[[], object], left: int | None = None) -> int:
        """Run the work with a stop after some changes. Return the number of changes."""
        self.root, self.left, self.count = str(root), left, 0

        try:
            work()
        except Stop:
            pass
        finally:
            self.root = ""

        return self.count


STOPPER = Stopper()


def test_a_stop_at_any_change_can_be_finished(world: World, tmp_path: Path) -> None:
    change_as_user(world)
    publish_second_version(world)
    # The folder with the options of the user gets a new file, so the update builds it again.
    world.publish(DEFINITION, {f"{ADDONS}/{MCM}/gamedata/scripts/menu.script": "menu 2"})
    check = look(world)
    plan, before = check.plan(), check.installed.record.commits
    folders = [tmp_path / "game", tmp_path / "state"]
    personal = [world.install.anomaly / "appdata/user.ltx", world.install.gamma / "mods" / MCM / OPTIONS]
    original = [path.read_bytes() for path in personal]

    for folder in folders:
        shutil.copytree(folder, tmp_path / "saved" / folder.name, symlinks=True)

    def reset() -> None:
        for folder in folders:
            shutil.rmtree(folder)
            shutil.copytree(tmp_path / "saved" / folder.name, folder, symlinks=True)

    def run() -> None:
        Update(Comparer(world.install, world.files()), Client(), quiet).start(plan, before)

    untouched = result(world)
    total = STOPPER.run(tmp_path, run)
    wanted = result(world)
    assert total > 50
    states = []

    for left in range(total):
        reset()
        STOPPER.run(tmp_path, run, left)
        waits = pending(world.install.identity) is not None
        states.append(waits)

        if not waits:
            assert result(world) == (wanted if True in states else untouched), left
            continue

        if (world.install.gamma / REVISION).read_text() != f"{plan.layout.commits[DEFINITION]}\n":
            # The options of the mods come after the console commands, and both after all folders. Between two
            # renames of its folder, the options file is not in its place.
            changed = [
                path.exists() and path.read_bytes() != data
                for path, data in zip(personal, original, strict=True)
            ]
            assert changed[0] or not changed[1]
            assert not changed[0] or not list(world.install.gamma.glob("mods/2-*"))

        finish(world)
        assert result(world) == wanted, left
        assert not pending(world.install.identity)

    # The job exists from before the first change until after the last one.
    assert states == sorted(states[: states.index(True)]) + [True] * sum(states) + [False] * (
        total - states.index(True) - sum(states)
    )


def test_a_running_program_stops_the_update(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    publish_second_version(world)
    before = result(world)
    monkeypatch.setattr(apply, "running_programs", lambda: RunningPrograms(game=False, organizer=True))
    check = look(world)

    with pytest.raises(ProgramRunningError, match="Mod Organizer"):
        start(world, check)

    assert result(world) == before
    answers = iter([CLOSED, CLOSED, CLOSED])
    game = RunningPrograms(game=True, organizer=False)
    monkeypatch.setattr(apply, "running_programs", lambda: next(answers, game))

    with pytest.raises(ProgramRunningError, match="game"):
        start(world, check)

    # The merge did not happen, because a program came up between two folders.
    assert (world.install.anomaly / "appdata/user.ltx").read_text() == user_ltx().replace("\r\n", "\n")
    monkeypatch.setattr(apply, "running_programs", lambda: CLOSED)
    finish(world)
    assert look(world).plan().empty


def test_a_cancelled_update_can_be_finished(world: World) -> None:
    publish_second_version(world)
    check, client = look(world), Client()

    def cancel(step: str, done: int, _: int) -> None:
        if (step, done) == ("build", 1):
            client.cancelled.set()

    with pytest.raises(CancelledError):
        Update(check.comparer, client, cancel).start(check.plan(), check.installed.record.commits)

    finish(world)
    assert look(world).plan().empty


def test_not_ready_without_space_or_a_plain_folder(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    publish_second_version(world)
    before = result(world)
    check = look(world)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "disk_usage", lambda _path: SimpleNamespace(free=10))

        with pytest.raises(SpaceError, match="too little space"):
            start(world, check)

    assert result(world) == before
    assert pending(world.install.identity) is None
    mods = world.install.gamma / "mods"
    mods.rename(world.install.gamma / "elsewhere")
    mods.symlink_to(world.install.gamma / "elsewhere")

    with pytest.raises(ApplyError, match="plain folder"):
        start(world, check)


def test_lock_refuses_other_writes_until_the_end(world: World, tmp_path: Path) -> None:
    publish_second_version(world)
    look(world)
    STOPPER.run(tmp_path, lambda: start(world), 30)
    assert pending(world.install.identity)
    now = Settings.load(world.install)
    now.set(Key.parse("user:fov"), "90")

    with pytest.raises(UpdatePendingError):
        now.save()

    with pytest.raises(UpdatePendingError):
        Reshade(world.install).install("DeepZone")

    with pytest.raises(ApplyError, match="not complete"):
        start(world)

    # A copy of the folders is another install, and it has no unfinished update.
    shutil.copytree(tmp_path / "game", tmp_path / "copy", symlinks=True)
    copy = type(world.install).from_root(tmp_path / "copy")
    assert copy.identity != world.install.identity
    assert pending(copy.identity) is None


def test_an_update_locks_out_a_second_one(world: World) -> None:
    publish_second_version(world)
    check = look(world)
    errors = []

    def second(step: str, done: int, _: int) -> None:
        if (step, done) == ("build", 1):
            with pytest.raises(ApplyError, match="another window") as error:
                finish(world)

            errors.append(error)

    Update(check.comparer, Client(), second).start(check.plan(), check.installed.record.commits)
    assert len(errors) == 1


def stop_after_the_job(world: World, root: Path) -> None:
    """End an update before its first new folder."""
    check = look(world)
    STOPPER.run(root, lambda: start(world, check), 6)
    assert pending(world.install.identity)


def test_options_in_any_folder_survive_its_new_build(world: World) -> None:
    # The new files of this mod have no folder for the options.
    mine = options(**{"sounds/level": "9"}).encode()
    write(world.install.gamma / "mods" / TOOL / OPTIONS, mine)
    publish_second_version(world)
    start(world)

    assert (world.install.gamma / "mods" / TOOL / OPTIONS).read_bytes() == mine
    assert (world.install.gamma / "mods" / TOOL / "gamedata/tool.script").read_text() == "tool 2"


@pytest.mark.parametrize("new_place", ["New values", None])
def test_options_survive_when_gamma_drops_their_folder(world: World, new_place: str | None) -> None:
    write(world.install.gamma / "mods" / MCM / OPTIONS, options(**{"sounds/level": "9"}).encode())
    del world.states[MCM]
    changes: dict[str, str | None] = {f"{ADDONS}/{MCM}/{OPTIONS}": None}

    if new_place:
        world.states[new_place] = "+"
        changes[f"{ADDONS}/{new_place}/{OPTIONS}"] = options(**{"sounds/loud": "false", "sounds/level": "7"})

    world.publish(DEFINITION, changes | world.definition())
    start(world)

    now = Settings.load(world.install)
    assert now.get(Key.parse("mcm:sounds/level")) == "9"
    assert now.axr.path == world.install.gamma / "mods" / (new_place or MCM) / OPTIONS


def test_a_lost_archive_is_loaded_again_or_left_out(world: World, tmp_path: Path) -> None:
    publish_second_version(world)
    stop_after_the_job(world, tmp_path)
    (world.cache / "sounds-2.zip").unlink()
    (world.cache / "new.zip").unlink()
    world.site.faults = {"/addons/mirror/4/1/abc": 404}

    with pytest.raises(LostFilesError, match=r"new\.zip") as error:
        finish(world)

    assert error.value.folders == ["4- New - Di"]
    update = Update(Comparer(world.install, world.files()), Client(), quiet)
    update.finish(error.value.folders)
    mods = world.install.gamma / "mods"
    assert (mods / SOUNDS / "gamedata/configs/sounds.ltx").read_text() == "sounds 2"
    assert not (mods / "4- New - Di").exists()
    world.site.faults = {}
    assert look(world).plan().new == ["4- New - Di"]


def test_a_finished_folder_needs_no_archive(world: World) -> None:
    publish_second_version(world)
    check, client = look(world), Client()

    def cancel(step: str, done: int, _: int) -> None:
        if (step, done) == ("build", 1):
            client.cancelled.set()

    with pytest.raises(CancelledError):
        Update(check.comparer, client, cancel).start(check.plan(), check.installed.record.commits)

    sounds = world.install.gamma / "mods" / SOUNDS / "gamedata/configs/sounds.ltx"
    assert sounds.read_text() == "sounds 2"
    (world.cache / "sounds-2.zip").unlink()
    world.site.faults = {"/addons/mirror/1/1/abc": 404}
    finish(world)
    assert sounds.read_text() == "sounds 2"


def test_an_archive_lost_before_the_start_changes_nothing(world: World) -> None:
    publish_second_version(world)
    check = look(world)
    plan, before = check.plan(), result(world)
    (world.cache / "new.zip").unlink()

    with pytest.raises(LostFilesError):
        Update(check.comparer, Client(), quiet).start(plan, check.installed.record.commits)

    assert result(world) == before
    assert pending(world.install.identity) is None


def test_a_name_that_is_no_text_is_installed(world: World) -> None:
    data = pack({"gamedata/cafX.ltx": "a", "gamedata/guns.ltx": "guns 2"}).replace(b"cafX", b"caf\xe9")
    world.lines["Guns"] = world.lines["Guns"].replace("addons/2", "addons/9").replace("start/2", "start/9")
    world.site.add(9, "guns-2.zip", data)
    world.publish(DEFINITION, world.definition())
    start(world)

    names = os.listdir(os.fsencode(world.install.gamma / "mods" / GUNS / "gamedata"))
    assert sorted(names) == [b"caf\xe9.ltx", b"guns.ltx"]
    assert look(world).plan().empty


def test_links_of_the_user_do_not_stop_an_update(world: World, tmp_path: Path) -> None:
    mods, shaders = world.install.gamma / "mods", world.install.anomaly / "bin/reshade-shaders"
    outside = write(tmp_path / "outside/gamedata/a.ltx", b"mine").parents[1]
    (mods / "Linked mod").symlink_to(outside)
    (mods / SOUNDS / "gamedata/nothing").symlink_to(tmp_path / "nothing")
    (mods / SOUNDS / "gamedata/folder").symlink_to(outside)
    shaders.rename(tmp_path / "shaders")
    shaders.symlink_to(tmp_path / "shaders")
    assert look(world).plan().empty
    # The app reads a page again only after an hour.
    (tmp_path / "state/gamma-gui/moddb.json").unlink()
    publish_second_version(world)
    done = start(world)

    assert (mods / "Linked mod").readlink() == outside
    assert shaders.readlink() == tmp_path / "shaders"
    assert (shaders / "Shaders/x.fx").read_text() == "shader"
    backup = done.backups[0] / "mods" / SOUNDS / "gamedata"
    assert ((backup / "nothing").readlink(), (backup / "folder").readlink()) == (
        tmp_path / "nothing",
        outside,
    )
    assert tree(outside) == {"gamedata/a.ltx": b"mine"}
    assert look(world).plan().empty


def test_files_of_gamma_behind_links_are_updated(world: World, tmp_path: Path) -> None:
    mods, shaders = world.install.gamma / "mods", world.install.anomaly / "bin/reshade-shaders"
    (mods / SOUNDS).rename(tmp_path / "sounds")
    (mods / SOUNDS).symlink_to(tmp_path / "sounds")
    write(tmp_path / "sounds/gamedata/mine.ltx", b"mine")
    shaders.rename(tmp_path / "shaders")
    shaders.symlink_to(tmp_path / "shaders")

    # Two links to a folder above double the ways at each level, so the app must not follow them.
    for name in ("loop", "again"):
        (tmp_path / "shaders" / name).symlink_to(tmp_path / "shaders")

    assert look(world).plan().empty
    (tmp_path / "state/gamma-gui/moddb.json").unlink()
    publish_second_version(world)
    world.publish(DEFINITION, {f"{PATCHES}/bin/reshade-shaders/Shaders/x.fx": "shader 2"})
    done = start(world)

    assert shaders.is_symlink()
    assert (tmp_path / "shaders/Shaders/x.fx").read_text() == "shader 2"
    assert (mods / SOUNDS / "gamedata/configs/sounds.ltx").read_text() == "sounds 2"
    backup = done.backups[0] / "mods"
    assert (backup / f"{SOUNDS} (link)").readlink() == tmp_path / "sounds"
    assert (backup / SOUNDS / "gamedata/mine.ltx").read_bytes() == b"mine"
    assert (tmp_path / "sounds/gamedata/configs/sounds.ltx").read_text() == "sounds 1"
    assert look(world).plan().empty


def test_a_file_that_the_user_copied_from_a_mod_is_not_lost(world: World) -> None:
    write(world.cache / "from the browser.zip", pack({"gamedata/copied.ltx": "copied"}))
    places = [world.install.anomaly, world.install.gamma / "mods" / SOUNDS]

    for place in places:
        write(place / "gamedata/copied.ltx", b"copied")

    check = look(world)
    plan = check.plan()
    assert plan.obsolete == []
    assert plan.own[SOUNDS] == ["gamedata/copied.ltx"]
    done = start(world, check)
    assert (places[0] / "gamedata/copied.ltx").read_bytes() == b"copied"
    assert tree(done.backups[0]) == {f"mods/{SOUNDS}/gamedata/copied.ltx": b"copied"}


def test_settings_wait_from_the_last_look_of_an_update(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    publish_second_version(world)
    check = look(world)
    now = Settings.load(world.install)
    now.set(Key.parse("user:fov"), "90")
    errors = []

    def save(_path: object) -> SimpleNamespace:
        # The update looks at the space before it writes its job.
        with pytest.raises(UpdatePendingError) as error:
            now.save()

        errors.append(error)

        return SimpleNamespace(free=10)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "disk_usage", save)

        with pytest.raises(SpaceError):
            start(world, check)

    assert errors
    now.save()
    assert Settings.load(world.install).get(Key.parse("user:fov")) == "90"


def test_the_journal_names_each_step_and_the_reason_of_a_failure(world: World) -> None:
    publish_second_version(world)
    change_as_user(world)
    world.site.faults = {"/addons/mirror/4/1/abc": 404}
    check = look(world)
    client = check.cache.client
    Update(check.comparer, client, quiet).start(check.plan(["4- New - Di"]), check.installed.record.commits)
    english = [entry.show(str)[10:] for entry in client.journal.entries]

    for line in (
        f"New file for {SOUNDS}: sounds-2.zip",
        "Downloaded and checked: sounds-2.zip",
        f"Built {SOUNDS}",
        f"GAMMA does not use {GUNS} any more. It is in the backup",
        "Reading the new files again",
    ):
        assert line in english

    assert english.index("Downloaded and checked: sounds-2.zip") < english.index(f"Built {SOUNDS}")
    chinese = [entry.show(Translator("zh_TW")) for entry in client.journal.entries]
    # The reason is an error with its own text, so it needs its own translation.
    assert any(line[10:].startswith("4- New - Di 沒有檔案：") and "the site" not in line for line in chinese)


def test_an_entry_of_the_journal_stays_one_line() -> None:
    journal = Journal()
    journal.note("Built {}", "a\nb\udc98")
    assert journal.entries[0].show(str)[10:] == "Built a\\x0ab\\x98"


@pytest.mark.parametrize("chosen", [False, True])
def test_a_file_that_differs_from_the_page_is_installed_on_request(
    world: World, tmp_path: Path, *, chosen: bool
) -> None:
    publish_second_version(world)
    folder, other = "4- New - Di", pack({"gamedata/new.ltx": "another file"})

    if chosen:
        world.site.faults = {"/addons/start/4": 403}
        check = look(world)
        check.take_file(folder, write(tmp_path / "picked.zip", other))
    else:
        world.site.files["/addons/mirror/4/1/abc"] = other
        check = look(world)

    assert [problem.folder for problem in check.blocked if isinstance(problem.reason, OtherFileError)] == [
        folder
    ]
    check.use_other(folder)
    assert check.blocked == []
    start(world, check)
    assert (world.install.gamma / "mods" / folder / "gamedata/new.ltx").read_text() == "another file"
    # The next check must not load the same file again.
    world.site.faults = {}
    assert look(world).plan().empty
