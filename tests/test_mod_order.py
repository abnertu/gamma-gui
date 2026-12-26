"""The app must edit the copy of a file that the game reads."""

import pytest
from conftest import AXR, VALUES, write

from gamma_gui.core.install import Install


@pytest.mark.parametrize(
    ("mod_list", "extra", "expected"),
    [
        ("+Values", (), "mods/Values"),
        ("+Mine\n-Values", ("mods/Mine",), "mods/Mine"),
        ("+Mine\n+Values", ("mods/Mine",), "mods/Mine"),
        ("+Values\n+Mine", ("mods/Mine",), "mods/Values"),
        ("-Mine\n+Values", ("mods/Mine",), "mods/Values"),
        ("+Values", ("overwrite",), "overwrite"),
    ],
)
def test_the_winning_copy_is_used(
    install: Install, mod_list: str, extra: tuple[str, ...], expected: str
) -> None:
    write(install.gamma / "profiles/Main/modlist.txt", mod_list.encode())

    for folder in extra:
        write(install.gamma / folder / VALUES, AXR)

    assert install.find(VALUES) == install.gamma / expected / VALUES


def test_names_match_without_case_as_on_windows(install: Install) -> None:
    other = "GameData/Configs/AXR_Options.ltx"
    write(install.gamma / "overwrite" / other, AXR)

    assert install.find(VALUES) == install.gamma / "overwrite" / other
