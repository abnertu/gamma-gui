"""The contract of the settings files: the app changes what the user changed and nothing else."""

import pytest
from conftest import AXR, USER

from gamma_gui.core.install import Install
from gamma_gui.core.ltx import OptionsFile, printable, restore
from gamma_gui.core.save import ChangedOnDiskError
from gamma_gui.core.settings import Key, Settings


@pytest.mark.parametrize(
    ("key", "value", "old", "new"),
    [
        ("user:fov", "90", b"fov 80.\r\n", b"fov 90\r\n"),
        ("user:bind left", "kQ", b"bind left kLEFT\r\n", b"bind left kQ\r\n"),
        (
            "mcm:b/empty",
            "x",
            b"b/empty                          =\r\n",
            b"b/empty                          = x\r\n",
        ),
        (
            "options:video/fov",
            "",
            b"video/fov                        = 80\r\n",
            b"video/fov                        =\r\n",
        ),
        (
            "mcm:a/very/long/key/that/goes/past/the/column",
            "false",
            b"/column = true\r\n",
            b"/column = false\r\n",
        ),
        # The game writes the keys of a section in byte order.
        (
            "mcm:b/added",
            "2",
            b"        b/empty ",
            b"        b/added                          = 2\r\n        b/empty ",
        ),
        ("options:zoom", "1", b"= 80\r\n", b"= 80\r\n        zoom                             = 1\r\n"),
        ("user:new_command", "1", USER[-8:], USER[-8:] + b"new_command 1\r\n"),
    ],
)
def test_save_preserves_everything_else(
    install: Install, key: str, value: str, old: bytes, new: bytes
) -> None:
    settings = Settings.load(install)
    settings.save()
    assert (settings.user.path.read_bytes(), settings.axr.path.read_bytes()) == (USER, AXR)

    settings.set(Key.parse(key), value)
    settings.save()

    before, path = (USER, settings.user.path) if key.startswith("user:") else (AXR, settings.axr.path)
    assert before.count(old) == 1
    assert path.read_bytes() == before.replace(old, new)


def test_save_refuses_a_file_that_was_changed_on_disk(install: Install) -> None:
    settings = Settings.load(install)
    settings.set(Key.parse("user:fov"), "90")
    settings.set(Key.parse("options:video/fov"), "90")
    settings.axr.path.write_bytes(AXR.replace(b"= 80", b"= 70"))

    with pytest.raises(ChangedOnDiskError):
        settings.save()

    assert settings.user.path.read_bytes() == USER
    assert b"= 70" in settings.axr.path.read_bytes()


def test_many_new_keys_get_the_same_places_as_one_after_the_other(install: Install) -> None:
    keys = ["zz/last", "a/first", "a/second", "Upper/z", "b/a", "m/\u0436"]
    new = (
        {("mcm", key): "1" for key in keys} | {("other", key): "2" for key in keys} | {("options", "a"): "3"}
    )
    one, many = OptionsFile.read(install.axr_options), OptionsFile.read(install.axr_options)

    for (section, key), value in new.items():
        one.set(section, key, value)

    many.update(new)
    assert many.render() == one.render()


def test_an_edit_on_the_screen_keeps_the_bytes_that_are_no_text(install: Install) -> None:
    settings = Settings.load(install)
    key = Key("user", "name")
    current = settings.get(key) or ""
    shown = printable(current)
    assert shown == "\u041f\u0440\u0438\\x98"
    settings.set(key, restore(f"{shown}!", current))
    assert settings.user.render() == USER.replace(b"\x98\r\n", b"\x98!\r\n")
