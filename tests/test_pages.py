"""What the settings page lists and what its search finds."""

import pytest
from conftest import write
from menus import add_menus, load

from gamma_gui.core.catalog import Option
from gamma_gui.core.install import Install
from gamma_gui.core.pages import build_sections, search
from gamma_gui.core.settings import Key

LABELS = b'<string id="ui_mm_video_basic_v_sync"><text>Vertical sync</text></string>'


def test_each_option_and_raw_value_has_one_place(install: Install) -> None:
    add_menus(install)
    catalog = load(install)
    pages = [page for section in build_sections(catalog, "Other") for page in section.pages]
    shown = [option.key for page in pages for option in page.options] + [
        key for page in pages for key in page.keys
    ]

    assert sorted(map(str, shown)) == sorted(
        str(key) for key in [*(option.key for option in catalog.options), *catalog.raw_keys()]
    )


@pytest.mark.parametrize(
    ("text", "first"),
    [
        ("vertical SYNC", "options:video/basic/v_sync"),
        ("rs_v_sync", "options:video/basic/v_sync"),
        ("ssr quality", "mcm:ssfx_module/ssr/quality_mcm"),
        ("values quality", "mcm:ssfx_module/ssr/quality_mcm"),
        ("bind_sec", "user:bind_sec left"),
    ],
)
def test_search_finds_label_key_and_mod(install: Install, text: str, first: str) -> None:
    add_menus(install)
    write(install.gamma / "mods/Values/gamedata/configs/text/eng/ui.xml", LABELS)
    results = search(build_sections(load(install), "Other"), text, 10)

    assert results
    entry = results[0].entry
    assert (entry.key if isinstance(entry, Option) else entry) == Key.parse(first)
    assert entry in results[0].page.options or entry in results[0].page.keys


def test_changes_are_listed_until_they_are_saved_or_dropped(install: Install) -> None:
    settings = load(install).settings
    fov = Key("user", "fov")
    settings.set(fov, "90")
    settings.set(Key("mcm", "Upper/first"), "2")

    assert settings.changes() == [(fov, "80.", "90"), (Key("mcm", "Upper/first"), "1", "2")]

    settings.save()
    assert settings.changes() == []

    settings.set(fov, "70")
    settings.reload()
    assert (settings.get(fov), settings.changes()) == ("90", [])
