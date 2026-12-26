"""The contract between the menus of the game and the two settings files."""

import pytest
from conftest import AXR, USER, write
from menus import BUILT_IN, add_menus, add_script, load, option

from gamma_gui.core.catalog import GameOnlyError, InvalidValueError, Kind
from gamma_gui.core.install import Install
from gamma_gui.core.pages import build_sections
from gamma_gui.core.settings import Key


def test_both_files_get_the_value_in_their_own_form(install: Install) -> None:
    add_menus(install)
    write(install.user_ltx, USER + b"rs_v_sync on\r\nr3_msaa 2x\r\n")
    write(
        install.axr_options,
        AXR.replace(b"[options]\r\n", b"[options]\r\n        video/basic/framelimit           = 0\r\n")
        + b"[later]\r\n",
    )
    catalog = load(install)

    # The game shows the console value when the two copies differ.
    assert catalog.value(option(catalog, "options:video/basic/framelimit")) == "100"
    assert catalog.value(option(catalog, "options:video/basic/v_sync")) == "true"

    catalog.change(option(catalog, "options:video/basic/framelimit"), "144")
    catalog.change(option(catalog, "options:video/basic/v_sync"), "false")
    catalog.change(option(catalog, "options:video/basic/msaa"), "st_opt_off")
    # The user changed three options, although five values in the files differ.
    assert len(catalog.changed()) == 3
    catalog.settings.save()

    user, axr = install.user_ltx.read_bytes(), install.axr_options.read_bytes()
    assert b"r__framelimit 144\r\n" in user
    assert b"rs_v_sync off\r\n" in user
    assert b"r3_msaa st_opt_off\r\n" in user
    assert b"        video/basic/framelimit           = 144\r\n" in axr
    assert b"        video/basic/v_sync               = false\r\n" in axr


def test_game_only_options_cannot_be_changed(install: Install) -> None:
    add_menus(install)
    catalog = load(install)

    for path in ("options:player/name", "options:player/applied"):
        assert option(catalog, path).game_only
        with pytest.raises(GameOnlyError):
            catalog.change(option(catalog, path), "x")

    # The app knows the console command behind this one.
    assert not option(catalog, "options:video/basic/screen_mode").game_only
    catalog.change(option(catalog, "options:video/basic/screen_mode"), "2")
    catalog.settings.save()
    assert b"rs_screenmode borderless\r\n" in install.user_ltx.read_bytes()


@pytest.mark.parametrize(
    ("path", "bad", "good"),
    [
        ("options:player/damage", ("0.4", "2.1", "x", "", "nan"), "0.5"),
        ("options:video/basic/msaa", ("8x", ""), "2x"),
        ("options:video/basic/v_sync", ("on", "1"), "true"),
        ("mcm:ssfx_module/ssr/quality_mcm", ("1", "high"), "2"),
    ],
)
def test_limits_reject_a_value_outside(install: Install, path: str, bad: tuple[str, ...], good: str) -> None:
    add_menus(install)
    catalog = load(install)
    chosen = option(catalog, path)

    for value in bad:
        with pytest.raises(InvalidValueError):
            catalog.change(chosen, value)

    assert not catalog.settings.save()
    catalog.change(chosen, good)
    assert catalog.value(chosen) == good


def test_limits_keep_a_stored_value_outside(install: Install) -> None:
    add_menus(install)
    write(
        install.axr_options,
        AXR.replace(b"[options]\r\n", b"[options]\r\n        player/damage                    = 9\r\n"),
    )
    catalog = load(install)

    assert catalog.value(option(catalog, "options:player/damage")) == "9"
    assert not catalog.settings.save()


def test_restart_link_writes_the_console_value(install: Install) -> None:
    add_menus(install)
    write(install.user_ltx, USER + b"ssfx_ssr_quality 0\r\n")
    catalog = load(install)
    linked = option(catalog, "mcm:ssfx_module/ssr/quality_mcm")

    catalog.change(linked, "2")
    catalog.settings.save()

    assert b"ssfx_ssr_quality 2\r\n" in install.user_ltx.read_bytes()
    assert not linked.needs_second_start
    assert option(catalog, "mcm:ssfx_module/ssr/other_mcm").needs_second_start


def test_values_of_the_engine_are_not_invented(install: Install) -> None:
    add_script(
        install,
        "keys_mcm",
        """
        function on_mcm_load() return { id= "keys", sh=true, gr={
          { id= "throw", type= "list", val= 0, def= key_bindings.kUSE, content= {{tostring(key_bindings.kUSE),"use"}} },
          { id= "range", type= "track", val= 2, def= 1, min= 0, max= engine.limit() * 2 },
          { id= "slot" .. engine.slot(), type= "check", val= 1, def= true },
        }} end
        """,
    )
    catalog = load(install)
    throw, limit = (option(catalog, f"mcm:keys/{name}") for name in ("throw", "range"))

    assert (throw.kind, throw.choices, throw.default) == (Kind.TEXT, (), None)
    assert (limit.minimum, limit.maximum) == (0, None)
    assert len(catalog.options) == 2


def test_each_key_is_shown_one_time(install: Install) -> None:
    add_menus(install)
    catalog = load(install)
    raw = [str(key) for key in catalog.raw_keys()]

    assert "user:fov" in raw
    assert "options:video/fov" in raw
    assert "user:r__framelimit" not in raw
    assert len(raw) == len(set(raw))


def test_vertical_sensitivity_sits_below_the_sensitivity(install: Install) -> None:
    entry = (
        '{ id= "mouse_sens", type= "track", val= 2, cmd= "mouse_sens", min= 0.001, max= 0.6, step= 0.001 },'
    )
    entry += '{ id= "mouse_invert", type= "check", val= 1, cmd= "mouse_invert" },'
    group = f'{{ id= "control", gr={{ {{ id= "general", sh=true, gr={{ {entry} }} }}, }} }},'
    add_script(install, "ui_options", BUILT_IN.replace("  options = {\n", f"  options = {{ {group}\n", 1))
    write(install.user_ltx, USER + b"mouse_sens 0.026\r\nmouse_sens_vertical 1.\r\n")
    catalog = load(install)
    page = next(page for section in build_sections(catalog, "Other") for page in section.pages)
    vertical = option(catalog, "user:mouse_sens_vertical")

    assert [str(item.key) for item in page.options] == [
        "options:control/general/mouse_sens",
        "user:mouse_sens_vertical",
        "options:control/general/mouse_invert",
    ]
    assert vertical.key not in catalog.raw_keys()
    assert (catalog.value(vertical), vertical.default) == ("1", "1")

    for value in ("0.09", "3.1"):
        with pytest.raises(InvalidValueError):
            catalog.change(vertical, value)

    catalog.change(vertical, "1.33")
    assert catalog.changed() == [vertical.key]
    catalog.settings.save()
    assert b"mouse_sens 0.026\r\nmouse_sens_vertical 1.33\r\n" in install.user_ltx.read_bytes()

    write(install.user_ltx, USER + b"mouse_sens 0.026\r\n")
    assert Key("user", "mouse_sens_vertical") not in [item.key for item in load(install).options]
