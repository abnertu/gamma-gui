"""An update of a small GAMMA, from the first look to the last file."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import write
from site_server import serve
from world import ADDONS, BRANCH, MCM, OPTIONS, PATCHES, World, options, pack, tree, user_ltx

from gamma_gui.engine import web
from gamma_gui.engine.check import Check, NotReadyError
from gamma_gui.engine.definition import DefinitionError
from gamma_gui.engine.layout import ANOMALY_ARCHIVE, GUNSLINGER_FOLDER
from gamma_gui.engine.repos import DEFINITION, LARGE

SOUNDS, GUNS, TOOL = "1- Sounds - Ana", "2- Guns - Bo", "3- Tool - Cy"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    with serve() as site:
        world = World(tmp_path, site)
        world.install_with_launcher()
        yield world


def quiet(_step: str, _done: int, _total: int) -> None:
    """Show no progress."""


def look(world: World, *, load: bool = True) -> Check:
    check = Check(world.install, world.files(), str(world.origin))
    check.compare(quiet)
    check.fetch(quiet)
    check.find_files(quiet)

    if load:
        check.download(quiet)

    return check


def publish_second_version(world: World) -> None:
    """Change one mod of each kind, add one, and remove one."""
    world.site.add(1, "sounds-2.zip", pack(world.sounds("2")))
    world.site.files[BRANCH] = pack({"tool-main/gamedata/tool.script": "tool 2"})
    info = world.site.add(4, "new.zip", pack({"gamedata/new.ltx": "new"}))
    world.lines["New"] = f"https://www.moddb.com/addons/start/4\t0\t - Di\t New\t{info}"
    del world.lines["Guns"]
    del world.states[GUNS]
    world.states["4- New - Di"] = "+"
    world.publish(LARGE, {"Large/gamedata/textures/t.dds": "large 2"})
    world.publish(
        DEFINITION,
        {
            f"{ADDONS}/{MCM}/{OPTIONS}": options(**{"sounds/loud": "false", "sounds/level": "7"}),
            f"{PATCHES}/appdata/user.ltx": user_ltx(fov="80.", snd_volume_eff="0.5"),
            f"{PATCHES}/bin/game.exe": "game 2",
            f"{PATCHES}/gamedata/configs/p.ltx": None,
            **world.definition(),
        },
    )


def test_a_check_writes_nothing_and_lists_the_changes(world: World) -> None:
    publish_second_version(world)
    root = world.install.anomaly.parent
    before = {path: data for path, data in tree(root).items() if not path.startswith("gamma/downloads")}
    check = look(world, load=False)

    assert [mod.folder for mod, _ in check.missing] == [SOUNDS, "4- New - Di"]
    known = len(world.site.files["/addons/mirror/1/1/abc"]) + len(world.site.files["/addons/mirror/4/1/abc"])
    assert check.download_size == known

    with pytest.raises(NotReadyError):
        check.plan()

    check.download(quiet)
    plan = check.plan()
    assert plan.new == ["4- New - Di"]
    assert plan.changed == [SOUNDS, TOOL, "Large"]
    assert plan.removed == [GUNS]
    assert list(plan.anomaly) == ["bin/game.exe"]
    assert plan.obsolete == ["gamedata/configs/p.ltx"]
    assert plan.space(world.cache) > 0
    assert plan.personal.user
    assert {key for _, key in plan.personal.user.changed} == {"fov", "snd_volume_eff"}
    after = {path: data for path, data in tree(root).items() if not path.startswith("gamma/downloads")}
    assert after == before


def test_no_new_version_gives_an_empty_plan(world: World) -> None:
    assert look(world).plan().empty
    # The second look knows all files from its record.
    assert look(world).plan().empty


def test_a_new_version_without_new_files_is_no_empty_plan(world: World) -> None:
    world.publish(DEFINITION, {"README.md": "text"})
    plan = look(world).plan()

    # The install has to name the new version.
    assert not plan.empty
    assert plan.folders == []


def test_a_preview_counts_a_mod_that_waits_for_its_file(world: World) -> None:
    write(world.install.gamma / "mods" / SOUNDS / "gamedata/configs/sounds.ltx", b"mine")
    (world.cache / "guns.zip").unlink()
    world.site.add(1, "sounds-2.zip", pack(world.sounds("2")))
    plan = look(world, load=False).plan(preview=True)

    assert plan.changed == [SOUNDS, GUNS]
    # The new version replaces this file, so the user has to know it before the download.
    assert plan.own[SOUNDS] == ["gamedata/configs/sounds.ltx"]
    assert plan.removed == []
    assert plan.space(world.cache) > 0


def test_a_mod_of_an_older_version_is_removed_and_a_mod_of_the_user_stays(world: World) -> None:
    publish_second_version(world)
    world.states["9- Older - Ed"] = "+"
    world.publish(DEFINITION, {**world.definition(), f"{ADDONS}/Older addon/gamedata/a.ltx": "a"})
    del world.states["9- Older - Ed"]
    world.publish(DEFINITION, {**world.definition(), f"{ADDONS}/Older addon/gamedata/a.ltx": None})

    for name in ("9- Older - Ed", "Older addon", "My mod"):
        write(world.install.gamma / "mods" / name / "gamedata/a.ltx", b"a")

    assert look(world).plan().removed == [GUNS, "9- Older - Ed", "Older addon"]
    assert look(world).plan(keep=[GUNS]).removed == ["9- Older - Ed", "Older addon"]


def test_a_page_that_is_gone_keeps_the_present_file(world: World) -> None:
    publish_second_version(world)
    world.site.faults = {"/mods/m/addons/1": 403, "/mods/m/addons/4": 404}
    check = look(world)

    assert [problem.folder for problem in check.unread] == [SOUNDS]
    assert [problem.folder for problem in check.blocked] == ["4- New - Di"]

    with pytest.raises(NotReadyError, match="4- New - Di"):
        check.plan()

    plan = check.plan(skip=["4- New - Di"])
    assert plan.new == []
    assert SOUNDS not in plan.changed


def test_a_new_check_asks_again_after_a_refusal(world: World) -> None:
    world.site.faults = {"/mods/m/addons/1": 429}
    check = look(world)
    assert [problem.folder for problem in check.unread] == [SOUNDS]

    # The window keeps the cache, and its state must not outlive the check.
    world.site.faults = {}
    check.find_files(quiet)
    assert check.unread == []


def test_a_check_begins_with_the_mods_that_the_last_one_missed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish_second_version(world)
    world.site.faults = {"/mods/m/addons/4": 429}
    look(world, load=False)
    world.site.faults = {}
    later = web.now() + 3601
    monkeypatch.setattr("gamma_gui.engine.moddb.now", lambda: later)
    world.site.log.clear()
    look(world, load=False)

    pages = [path for path in world.site.log if path.startswith("/mods/")]
    assert pages == ["/mods/m/addons/4", "/mods/m/addons/1"]


def test_only_a_file_that_is_gone_gives_way_to_the_present_one(world: World) -> None:
    publish_second_version(world)
    world.site.faults = {"/addons/mirror/4/1/abc": 500, "/addons/mirror/1/1/abc": 404}
    check = look(world)

    assert [problem.folder for problem in check.unread] == [SOUNDS]
    assert [problem.folder for problem in check.blocked] == ["4- New - Di"]
    # The page names the new file, but only the old one exists.
    assert SOUNDS not in check.plan(skip=["4- New - Di"]).changed

    # A fault of the site can end soon, so the user decides about it.
    world.site.faults = {"/addons/mirror/1/1/abc": 500}
    assert [problem.folder for problem in look(world).blocked] == [SOUNDS]


def test_a_skipped_mod_keeps_its_folder(world: World) -> None:
    (world.cache / "sounds.zip").unlink()
    world.site.faults = {"/mods/m/addons/1": 404}
    # The addons of GAMMA still have files for this folder.
    check = look(world)

    assert [problem.folder for problem in check.blocked] == [SOUNDS]
    plan = check.plan(skip=[SOUNDS])
    assert SOUNDS not in [*plan.changed, *plan.removed]


def test_a_file_from_the_browser_completes_the_check(world: World, tmp_path: Path) -> None:
    publish_second_version(world)
    world.site.faults = {"/addons/start/4": 403}
    check = look(world)
    write(tmp_path / "Downloads/any name", world.site.files["/addons/mirror/4/1/abc"])

    assert check.take_from(tmp_path / "Downloads") == ["4- New - Di"]
    assert check.plan().new == ["4- New - Di"]


def test_a_takeover_repairs_only_files_of_gamma(world: World) -> None:
    mods = world.install.gamma / "mods"
    write(mods / "G.A.M.M.A. Own/gamedata/own.script", b"own 0")
    write(mods / SOUNDS / "gamedata/configs/sounds.ltx", b"mine")
    (mods / GUNSLINGER_FOLDER / "gamedata/meshes/g.omf").unlink()

    # Without a new version, a changed file of the user is no reason to build its mod again.
    assert look(world).plan().changed == [GUNSLINGER_FOLDER, "G.A.M.M.A. Own"]


def test_a_run_of_the_launcher_after_the_record_is_seen(world: World) -> None:
    look(world)
    world.publish(DEFINITION, {f"{ADDONS}/G.A.M.M.A. Own/gamedata/own.script": "own 2"})
    world.fetch()
    commit = Check(world.install, world.files(), str(world.origin)).repos[DEFINITION].commit()
    write(world.install.gamma / ".Grok's Modpack Installer/revision.txt", f"{commit}\n".encode())
    write(world.install.gamma / "mods/G.A.M.M.A. Own/gamedata/own.script", b"own 2")
    plan = look(world).plan()

    assert plan.empty
    assert plan.comparison.record.revision == commit


def test_the_installed_versions_survive_a_new_history(world: World) -> None:
    check = look(world)
    before = check.installed.record.commits[DEFINITION]
    folder = world.origin / "Grokitach" / DEFINITION
    # The authors replace the whole history, and git later drops what no branch has.
    world._git(folder, "checkout", "-q", "--orphan", "again")
    world._git(folder, "commit", "-q", "-m", "a")
    world._git(folder, "branch", "-M", "again", "main")
    look(world)
    bare = world.cache / f"{DEFINITION}.git"
    world._git(bare, "-c", "gc.pruneExpire=now", "gc", "-q", "--prune=now")

    assert Check(world.install, world.files(), str(world.origin)).repos[DEFINITION].commit(before) == before
    plan = look(world).plan()
    assert not plan.folders
    assert not plan.removed


def test_a_dropped_patch_gives_the_file_of_anomaly_back(world: World) -> None:
    world.publish(DEFINITION, {f"{PATCHES}/bin/game.exe": None})
    plan = look(world).plan()

    assert plan.anomaly["bin/game.exe"].holder == ANOMALY_ARCHIVE
    assert plan.obsolete == []


def test_the_installed_versions_survive_a_lost_record(world: World) -> None:
    before = look(world).installed.record.commits
    world.publish(LARGE, {"Large/gamedata/textures/t.dds": "large 2"})
    look(world)

    for record in (world.cache.parent / "state").rglob("record.json"):
        record.unlink()

    check = look(world)
    assert check.installed.record.commits == before
    assert check.plan().changed == ["Large"]


@pytest.mark.parametrize("address", ["https://github.com/a", "https://github.com/a/b"])
def test_an_incomplete_address_is_named(world: World, address: str) -> None:
    world.lines["Tool"] = f"{address}\ttool-main\t - Cy\t Tool\thttps://github.com/a/tool"
    world.publish(DEFINITION, world.definition())

    with pytest.raises(DefinitionError, match="unknown line"):
        look(world)


def test_a_stopped_start_of_a_repository_is_completed(world: World) -> None:
    (world.cache / f"{LARGE}.git/HEAD").unlink()
    check = Check(world.install, world.files(), str(world.origin))
    check.repos[LARGE].fetch()

    assert check.repos[LARGE].commit()
