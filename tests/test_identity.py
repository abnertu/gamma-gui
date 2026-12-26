"""The backups and the ReShade record follow an install to another folder, and no order of steps loses them."""

import shutil
from pathlib import Path

import pytest

from gamma_gui.core.backups import state_folder
from gamma_gui.core.identity import pack_folder
from gamma_gui.core.install import Install
from gamma_gui.core.settings import Key, Settings


def save(root: Path, value: str) -> str:
    settings = Settings.load(Install.from_root(root))
    settings.set(Key("user", "fov"), value)
    settings.save()

    return settings.backups.list()[-1].name


def backups(root: Path, gamma: Path | None = None) -> list[str]:
    settings = Settings.load(Install(root / "anomaly", gamma or root / "gamma"))

    return [backup.name for backup in settings.backups.list()]


@pytest.fixture
def game(install: Install) -> Path:
    return install.anomaly.parent


def test_a_moved_install_keeps_its_records(game: Path, install: Install, tmp_path: Path) -> None:
    backup = save(game, "90")
    record = state_folder() / "reshade" / f"{install.identity}.json"
    record.parent.mkdir()
    record.write_text("{}")
    name = install.identity
    game.rename(tmp_path / "moved")

    assert backups(tmp_path / "moved") == [backup]
    assert Install.from_root(tmp_path / "moved").identity == name


@pytest.mark.parametrize("first", ["moved", "game"])
def test_a_new_install_at_the_old_place_takes_nothing_away(game: Path, tmp_path: Path, first: str) -> None:
    shutil.copytree(game, tmp_path / "later")
    old = save(game, "90")
    game.rename(tmp_path / "moved")
    (tmp_path / "later").rename(game)
    backups(tmp_path / first)
    save(game, "70")

    assert backups(tmp_path / "moved") == [old]


def test_two_installs_can_swap_places(game: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    shutil.copytree(game, other)
    one, two = save(game, "90"), save(other, "70")
    game.rename(tmp_path / "between")
    other.rename(game)
    (tmp_path / "between").rename(other)

    assert (backups(other), backups(game)) == ([one], [two])


def test_a_copy_starts_with_the_records_and_goes_its_own_way(game: Path, tmp_path: Path) -> None:
    backup = save(game, "90")
    pack = pack_folder() / Install.from_root(game).identity / "reshade-presets/Mine.ini"
    pack.parent.mkdir(parents=True)
    pack.write_text("mine")
    copy = tmp_path / "copy"
    shutil.copytree(game, copy)

    assert backups(copy) == [backup]
    assert (
        pack_folder() / Install.from_root(copy).identity / "reshade-presets/Mine.ini"
    ).read_text() == "mine"

    later = save(copy, "70")
    assert backups(game) == [backup]

    # A move can also be a copy whose original goes away later.
    shutil.rmtree(game)
    assert backups(copy) == [backup, later]


def test_the_gamma_folder_can_move_alone(game: Path, tmp_path: Path) -> None:
    backup = save(game, "90")
    (game / "gamma").rename(tmp_path / "gamma")
    (game / "gamma").mkdir()

    assert backups(game, tmp_path / "gamma") == [backup]
    # The next start does not make another copy.
    count = len(list((state_folder() / "backups").iterdir()))
    assert backups(game, tmp_path / "gamma") == [backup]
    assert len(list((state_folder() / "backups").iterdir())) == count


def test_two_gamma_folders_can_share_one_anomaly_folder(game: Path, tmp_path: Path) -> None:
    first = save(game, "90")
    shutil.copytree(game / "gamma", tmp_path / "gamma")
    names = [
        Install(game / "anomaly", folder).identity for folder in (tmp_path / "gamma", game / "gamma") * 2
    ]

    assert names[:2] == names[2:]
    assert backups(game) == [first]


@pytest.mark.parametrize("content", ["{broken", "[]", '{"a": ["x"], "b": 1, "c": null, "d": [1, 2]}'])
def test_a_damaged_list_does_not_stop_the_app(game: Path, content: str) -> None:
    backup = save(game, "90")
    (state_folder() / "installs.json").write_text(content)

    assert backups(game) == [backup]


def test_a_move_after_the_list_was_lost(game: Path, tmp_path: Path) -> None:
    backup = save(game, "90")
    (state_folder() / "installs.json").unlink()
    game.rename(tmp_path / "moved")

    assert backups(tmp_path / "moved") == [backup]


def test_a_copy_at_the_old_place_of_another_install(game: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    shutil.copytree(game, other)
    one, two = save(game, "90"), save(other, "70")
    game.rename(tmp_path / "moved")
    shutil.copytree(other, game)

    assert backups(game) == [two]
    save(game, "75")
    assert (backups(tmp_path / "moved"), backups(other)) == ([one], [two])


def test_a_wrong_folder_gets_no_file(install: Install) -> None:
    install.user_ltx.unlink()
    assert install.identity
    assert not (install.anomaly / "appdata/gamma-gui.id").exists()
