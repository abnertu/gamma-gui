"""A preset changes what it lists, nothing else, and can be undone."""

from pathlib import Path

import pytest
from conftest import AXR, USER, write
from menus import add_menus, load

from gamma_gui.core.catalog import Catalog, Skip
from gamma_gui.core.install import Install
from gamma_gui.core.presets import (
    Library,
    Preset,
    PresetError,
    UnsavedChangesError,
    differences,
    parse,
    stage,
)
from gamma_gui.core.settings import Key, Settings

QUALITY = "ssfx_module/ssr/quality_mcm"
PRESET = f"""
name = "Test"
[mcm]
"{QUALITY}" = "2"
"gone/key" = "1"
[options]
"video/basic/framelimit" = "144"
"player/damage" = "9"
"player/applied" = "true"
"player/title" = "設定"
[user]
fov = "90"
rs_v_sync = "off"
"""


@pytest.fixture
def catalog(install: Install) -> Catalog:
    add_menus(install)
    write(install.user_ltx, USER + b"rs_v_sync on\r\nssfx_ssr_quality 0\r\n")

    return load(install)


def files(install: Install) -> tuple[bytes, bytes]:
    return install.user_ltx.read_bytes(), install.axr_options.read_bytes()


def test_apply_lists_changes_saves_once_and_can_be_undone(install: Install, catalog: Catalog) -> None:
    before = files(install)
    plan = stage(catalog, parse(PRESET))

    assert files(install) == before
    assert {str(change.key): (change.old, change.new) for change in plan.changes} == {
        f"mcm:{QUALITY}": ("0", "2"),
        "user:ssfx_ssr_quality": ("0", "2"),
        "options:video/basic/framelimit": ("100", "144"),
        "user:r__framelimit": ("100", "144"),
        "user:fov": ("80.", "90"),
        # The preset names only the console command, and the option behind it follows.
        "options:video/basic/v_sync": ("true", "false"),
        "user:rs_v_sync": ("on", "off"),
    }
    assert {str(key): reason for key, reason in plan.skipped.items()} == {
        "mcm:gone/key": Skip.MISSING,
        "options:player/damage": Skip.INVALID,
        "options:player/applied": Skip.GAME_ONLY,
        # The encoding of the game has no such letters.
        "options:player/title": Skip.INVALID,
    }

    catalog.settings.save("preset Test")
    assert files(install) != before
    assert stage(catalog, parse(PRESET)).changes == []

    # A new start of the app.
    settings = Settings.load(install)
    [backup] = settings.backups.list()
    settings.restore(backup)
    assert files(install) == before


def test_an_option_wins_over_its_console_value(catalog: Catalog) -> None:
    text = f'name = "A"\n[mcm]\n"{QUALITY}" = "2"\n[user]\nssfx_ssr_quality = "9"\n'
    stage(catalog, parse(text))

    assert catalog.settings.get(Key("user", "ssfx_ssr_quality")) == "2"


def test_apply_does_not_mix_with_unsaved_changes(catalog: Catalog) -> None:
    catalog.settings.set(Key("user", "fov"), "70")

    with pytest.raises(UnsavedChangesError):
        stage(catalog, parse(PRESET))

    assert len(catalog.settings.changes()) == 1


def test_create_stores_the_ticked_changes(install: Install, catalog: Catalog) -> None:
    settings = catalog.settings
    catalog.change(catalog.option(Key("options", "video/basic/framelimit")), "60")
    catalog.change(catalog.option(Key("mcm", QUALITY)), "2")
    settings.set(Key("user", "fov"), "95")
    settings.save()
    # The game itself can write only the console value.
    write(install.user_ltx, install.user_ltx.read_bytes().replace(b"rs_v_sync on", b"rs_v_sync off"))
    settings.reload()

    found = differences(catalog, settings.backups.list()[0])
    assert {str(change.key): change.new for change in found} == {
        "options:video/basic/framelimit": "60",
        "options:video/basic/v_sync": "false",
        f"mcm:{QUALITY}": "2",
        "user:fov": "95",
    }

    library = Library()
    values = {change.key: change.new or "" for change in found if change.key.area != "user"}
    path = library.add(Preset('My "best" / 設定', "", values))
    assert path.parent == library.folder
    assert [preset.values for preset in Library().presets() if not preset.shipped] == [values]

    # The second name belongs to a preset of the app.
    for name in ('my "best" / 設定', "sss high"):
        with pytest.raises(FileExistsError):
            library.add(Preset(name, "", values))


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ('name = "A"\n[mcm]\nbroken\n', 3),
        ('name = "A"\n\n[mcm]\n"a/b" = 5\n', 4),
        ('name = "A"\n[wrong]\n"a" = "1"\n', 2),
        ('name = "A"\n[user]\nfov = "1\\n2"\n', 3),
        ('[user]\nfov = "1"\n', 1),
        ('name = ""\n[user]\nfov = "1"\n', 1),
        ('name = "A"\n', 1),
    ],
)
def test_import_rejects_a_malformed_file_with_its_line(tmp_path: Path, text: str, line: int) -> None:
    file = write(tmp_path / "bad.toml", text.encode())

    with pytest.raises(PresetError) as caught:
        Library().load(file)

    assert caught.value.line == line
    assert Library().presets() == [preset for preset in Library().presets() if preset.shipped]


def test_import_keeps_a_good_file(install: Install, tmp_path: Path) -> None:
    library = Library()
    library.load(write(tmp_path / "good.toml", PRESET.encode()))

    [preset] = [preset for preset in library.presets() if not preset.shipped]
    assert (preset.name, len(preset.values)) == ("Test", 8)
    assert files(install) == (USER, AXR)
