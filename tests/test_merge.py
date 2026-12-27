"""The merge of the personal files with a new version of GAMMA."""

from pathlib import Path

import pytest

from gamma_gui.core.ltx import ConsoleFile, LtxFile, OptionsFile
from gamma_gui.engine.merge import merge_mod_list, merge_values


def console(**values: str) -> LtxFile:
    return ConsoleFile(
        Path("user.ltx"), "".join(f"{key} {value}\r\n" for key, value in values.items()).encode()
    )


def test_values_of_the_user_stay_and_others_follow_gamma() -> None:
    base = console(same="1", tuned="1", mine="1", both="1", gone="1", gone_mine="1", deleted="1")
    mine = console(same="1", tuned="1", mine="5", both="5", gone="1", gone_mine="5", game="7", known="3")
    new = console(same="1", tuned="2", mine="1", both="2", added="4", known="9", deleted="1")
    result = merge_values(base, mine, new)

    assert result.data == (
        b"same 1\r\ntuned 2\r\nmine 5\r\nboth 5\r\ngone_mine 5\r\ngame 7\r\nknown 3\r\nadded 4\r\n"
    )
    assert {key for _, key in result.changed} == {"tuned", "gone", "added"}
    assert {key for _, key in result.kept} == {"both", "gone_mine", "known"}


@pytest.mark.parametrize(
    ("shipped", "written", "is_same"),
    [
        ("75", "75.", True),
        ("0.03", "0.0299999993", True),
        ("(3.3, 1.5)", "(3.30000019,1.5)", True),
        ("st_opt_low", "st_opt_high", False),
        ("0.03", "0.031", False),
        ("(1, 2)", "(1, 2, 3)", False),
        ("0", "", False),
    ],
)
def test_values_that_the_game_writes_in_another_form_are_not_changes(
    shipped: str, written: str, is_same: bool
) -> None:
    result = merge_values(console(a=shipped), console(a=written), console(a="99"))

    assert (result.data == b"a 99\r\n") is is_same


def test_values_of_mods_keep_the_form_of_the_file() -> None:
    def options(level: str, extra: bytes = b"") -> LtxFile:
        data = f"[mcm]\r\n        a/level                          = {level}\r\n".encode() + extra + b" \r\n"

        return OptionsFile(Path("axr_options.ltx"), data)

    mine = options("1", b"        a/name                           = \xcf\r\n")
    new = options("2", b"        a/new                            = 3\r\n")
    result = merge_values(options("1"), mine, new)

    assert result.data == (
        b"[mcm]\r\n        a/level                          = 2\r\n"
        b"        a/name                           = \xcf\r\n"
        b"        a/new                            = 3\r\n \r\n"
    )


def test_modlist_keeps_the_switches_and_mods_of_the_user() -> None:
    base = "+A\r\n+B\r\n-C\r\n+D\r\n+Old\r\n+OldKept\r\n"
    mine = "# note\r\n+Top\r\n+A\r\n-B\r\n-Mine\r\n+Mine2\r\n+C\r\n*Game\r\n+D\r\n-Found\r\n+Chosen\r\n+Old\r\n+OldKept\r\n"
    new = "+D\r\n-A\r\n+New\r\n+B\r\n-C\r\n+Found\r\n-Chosen\r\n"

    assert merge_mod_list(base, mine, new, removed=["Old"]).splitlines() == [
        "# note",
        "+Top",
        "+D",
        "-A",
        "+New",
        "-B",
        "-Mine",
        "+Mine2",
        "+C",
        "*Game",
        "+Found",
        # The user enabled this mod before GAMMA listed it.
        "+Chosen",
        "+OldKept",
    ]
