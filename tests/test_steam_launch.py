"""The launch options of the entry in Steam, on stand-in files."""

import threading
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import write
from test_steam import home
from test_steam_look import Library, library, limit

from gamma_gui import cli
from gamma_gui.engine.launch import Launch, default_program
from gamma_gui.engine.organizer import windows_path
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import COMPONENTS
from gamma_gui.engine.steam_look import apply, prepare_options

__all__ = ["home", "library"]

GAME = '"moshortcut://Anomaly (DX11-AVX)"'
SIZE = "-w 1920 -h 1080 -W 1920 -H 1080"
# The text of the user who asked for this, with its double spaces.
EXAMPLE = f"gamescope {SIZE} -f  -- %command%  {GAME}"
PROGRAM = "Anomaly (DX11-AVX)"


@pytest.mark.parametrize(
    ("before", "scoped", "direct"),
    [
        ("", f"gamescope {SIZE} -m 1 -f -- %command%", f"%command% {GAME}"),
        ("%command%", f"gamescope {SIZE} -m 1 -f -- %command%", f"%command% {GAME}"),
        ("-foo", f"gamescope {SIZE} -m 1 -f -- %command% -foo", f"%command% {GAME} -foo"),
        (
            "MANGOHUD=1  mangohud %command%",
            f"MANGOHUD=1  gamescope {SIZE} -m 1 -f -- mangohud %command%",
            f"MANGOHUD=1  mangohud %command% {GAME}",
        ),
        (
            'A="b c" %command%  -x',
            f'A="b c" gamescope {SIZE} -m 1 -f -- %command%  -x',
            f'A="b c" %command% {GAME}  -x',
        ),
    ],
)
def test_a_switch_changes_only_its_part(before: str, scoped: str, direct: str) -> None:
    assert Launch(before).with_gamescope((1920, 1080)).text == scoped
    assert Launch(before).with_program(PROGRAM).text == direct
    # On and off gives the same start. A text without the command holds only arguments, as in Steam.
    normal = {"%command%": "", "-foo": "%command% -foo"}.get(before, before)
    assert Launch(scoped).without_gamescope().text == normal
    assert Launch(direct).with_program(None).text == normal


def test_a_switch_changes_only_its_part_of_a_full_text() -> None:
    example = Launch(EXAMPLE)
    assert (example.program, example.size) == (PROGRAM, (1920, 1080))
    assert example.with_program(None).text == f"gamescope {SIZE} -f  -- %command%"
    assert example.without_gamescope().text == f"%command%  {GAME}"
    assert example.with_gamescope((2560, 1440)).text == EXAMPLE.replace("1920", "2560").replace(
        "1080", "1440"
    )
    assert example.without_gamescope().with_program(None).text == ""

    # An own option goes with its part.
    hdr = Launch(
        "X=1 gamescope --output-width=800 -H600 --nested-width 800 -h 600 --hdr-enabled -- mangohud %command%"
    )
    assert hdr.size == (800, 600)
    assert hdr.without_gamescope().text == "X=1 mangohud %command%"
    assert hdr.with_gamescope((1280, 720)).text == (
        "X=1 gamescope --output-width=1280 -H720 --nested-width 1280 -h 720 --hdr-enabled -- mangohud %command%"
    )

    # Another program is on too, and only another choice replaces it.
    other = Launch('%command% "moshortcut://:Anomaly Launcher" -y')
    assert other.program == ":Anomaly Launcher"
    assert other.with_program(PROGRAM).text == f"%command% {GAME} -y"
    assert Launch("%command% moshortcut://Tool -y").with_program(None).text == "%command% -y"


@pytest.mark.parametrize(
    "options",
    [
        "-w 1280 -h 720 -W 1920 -H 1080",
        "-W 1920 -H 1080",
        "-f",
        "-w 1 -w 2 -h 1 -W 1 -H 1",
        "-w x -h 1 -W 1 -H 1",
        "-w 0 -h 1 -W 0 -H 1",
    ],
)
def test_an_own_size_stays(options: str) -> None:
    own = Launch(f"gamescope {options} -- %command%")
    assert own.has_gamescope
    assert own.size is None

    with pytest.raises(SteamError, match="own sizes"):
        own.with_gamescope((1920, 1080))

    assert own.without_gamescope().text == ""


@pytest.mark.parametrize(
    "text",
    [
        "%command% %command%",
        'A="b %command%',
        "gamescope -f -- gamescope -f -- %command%",
        "%command% moshortcut://a moshortcut://b",
        "gamescope -f %command%",
        "gamemoderun gamescope -f -- %command%",
        "moshortcut://a %command%",
        "%command% --x=moshortcut://a",
        'A="moshortcut://x" %command%',
        "%command% gamescope -f --",
        "cd /x; %command%",
        "%command% && echo",
        "%command% | tee a",
        "A=`b` %command%",
        "A=$(b) %command%",
        'A="$(b)" %command%',
        "%command% # moshortcut://a",
        'sh -c "%command%"',
    ],
)
def test_an_unclear_text_stays_whole(text: str) -> None:
    unclear = Launch(text)
    assert not unclear.is_clear

    changes: list[Callable[[], Launch]] = [
        lambda: unclear.with_program(PROGRAM),
        lambda: unclear.with_program(None),
        lambda: unclear.with_gamescope((1, 1)),
        unclear.without_gamescope,
    ]

    for change in changes:
        with pytest.raises(SteamError, match="change the text itself"):
            change()

    assert unclear.text == text


@pytest.mark.parametrize(
    "link", [r'"moshortcut://:a\$b"', r'"moshortcut://:a\`b"', r'"moshortcut://:a\"\\b"']
)
def test_a_program_with_odd_signs_stays_the_same(link: str) -> None:
    launch = Launch(f"%command% {link}")
    assert launch.with_program(None).with_program(launch.program).text == launch.text


# The write.


def set_options(library: Library, text: str = "") -> None:
    library.set(library.home.entry(LaunchOptions=text, icon=""))


def test_only_the_launch_options_of_the_entry_change(library: Library) -> None:
    set_options(library)
    before = library.file.read_bytes()
    library.start_steam()
    threading.Timer(0.3, library.stop_steam).start()
    backup = apply(prepare_options(library.entry, f" {EXAMPLE} "), limit())
    after = library.file.read_bytes()
    assert after == before.replace(b"\1LaunchOptions\0\0", b"\1LaunchOptions\0" + EXAMPLE.encode() + b"\0")
    assert library.entry.options == EXAMPLE
    assert (backup / "shortcuts.vdf").read_bytes() == before

    apply(prepare_options(library.entry, ""), limit())
    assert library.file.read_bytes() == before
    assert prepare_options(library.entry, "").is_empty


def test_a_newer_text_in_steam_stays(library: Library) -> None:
    set_options(library, "old")
    seen = library.entry
    plan = prepare_options(seen, "new")
    set_options(library, "newer")
    before = library.state()

    with pytest.raises(SteamError, match="in the meantime"):
        apply(plan, limit())

    with pytest.raises(SteamError, match="in the meantime"):
        prepare_options(seen, "new")

    assert library.state() == before


def test_an_entry_without_the_field_names_the_way(library: Library) -> None:
    before = library.state()

    with pytest.raises(SteamError, match="Set any launch option"):
        prepare_options(library.entry, "new")

    assert library.state() == before


@pytest.mark.parametrize("text", ["a\nb", "a\x1bb", "a\udcffb", "a\u2028b", "a" * 2001])
def test_a_bad_text_is_refused(library: Library, text: str) -> None:
    set_options(library)

    with pytest.raises(SteamError, match="one line with up to 2000"):
        prepare_options(library.entry, text)


# The command.


def ready(library: Library, *programs: str) -> None:
    """Finish all steps, with some programs in Mod Organizer."""
    home = library.home
    home.prefix(log="\n".join(COMPONENTS))
    titles = "".join(f"{number}\\title={name}\r\n" for number, name in enumerate(programs, 1))
    home.set_folder(f"@ByteArray({windows_path(home.install.anomaly)})".replace("\\", "\\\\"))
    file = home.install.gamma / "ModOrganizer.ini"
    file.write_bytes(file.read_bytes() + titles.encode())


def run(monkeypatch: pytest.MonkeyPatch, library: Library, *arguments: str) -> int:
    root = str(library.home.install.anomaly.parent)
    monkeypatch.setattr("sys.argv", ["gamma-gui", "steam", "launch", *arguments, "--root", root])

    try:
        return cli.main()
    except SystemExit as error:
        return int(error.code or 0)


def test_a_switch_needs_its_program(
    library: Library, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    set_options(library)
    before = library.state()
    assert run(monkeypatch, library, "--direct", "--yes") == 1
    assert "first finish the steps" in capsys.readouterr().err

    ready(library, "Anomaly Launcher")
    assert run(monkeypatch, library, "--direct", "--yes") == 1
    assert "Start it one time" in capsys.readouterr().err

    ready(library, PROGRAM)
    assert run(monkeypatch, library, "--direct", "Anomaly (DX8)", "--yes") == 1
    assert "no such program of the game: Anomaly (DX8)" in capsys.readouterr().err
    assert run(monkeypatch, library, "--gamescope", "1920x1080", "--yes") == 1
    assert "gamescope is missing" in capsys.readouterr().err
    assert library.state() == before

    # Without the programs, both can still turn off.
    set_options(library, EXAMPLE)
    (library.home.install.gamma / "ModOrganizer.ini").unlink()
    assert run(monkeypatch, library, "--no-direct", "--no-gamescope", "--yes") == 0
    assert library.entry.options == ""


@pytest.mark.parametrize(
    ("flags", "programs", "chosen"),
    [
        ("sse avx avx2", ["Anomaly (DX11)", PROGRAM], PROGRAM),
        ("sse", [PROGRAM, "Anomaly (DX10)", "Anomaly (DX11)"], "Anomaly (DX11)"),
        ("sse", [PROGRAM, "Anomaly (DX9-AVX)", "Anomaly (DX9)"], "Anomaly (DX9)"),
        ("sse", [PROGRAM], None),
    ],
)
def test_the_program_fits_the_processor(
    monkeypatch: pytest.MonkeyPatch, flags: str, programs: list[str], chosen: str | None
) -> None:
    read = Path.read_text
    text = f"processor\t: 0\nflags\t\t: fpu {flags} xsave\n"
    monkeypatch.setattr(
        Path, "read_text", lambda self, *a, **k: text if str(self) == "/proc/cpuinfo" else read(self, *a, **k)
    )
    assert default_program(programs) == chosen


def test_the_command_asks_before_the_change(
    library: Library, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    set_options(library, "-foo")
    ready(library, PROGRAM)
    write(library.home.path / "bin/gamescope", b"#!/bin/sh\n").chmod(0o755)
    before = library.state()
    both = ("--direct", "--gamescope", "1920x1080")
    wanted = f"gamescope {SIZE} -m 1 -f -- %command% {GAME} -foo"
    monkeypatch.setattr("builtins.input", lambda _question: "")
    assert run(monkeypatch, library) == 0
    assert run(monkeypatch, library, *both) == 1
    assert f"launch options: -foo\nlaunch options: -foo -> {wanted}\n" in capsys.readouterr().out

    for refused in (
        ("--text", "x", "--direct"),
        ("--text", "x", "--no-gamescope"),
        ("--direct", "--no-direct"),
        ("--gamescope", "1920x1080", "--no-gamescope"),
        ("--gamescope", "0x5"),
        ("--gamescope", "wide"),
    ):
        assert run(monkeypatch, library, *refused, "--yes") != 0, refused

    assert library.state() == before
    assert run(monkeypatch, library, *both, "--yes") == 0
    assert library.entry.options == wanted
    assert run(monkeypatch, library, *both, "--yes") == 0
    assert "nothing changes" in capsys.readouterr().out

    # A program that is on stays, if the user names no other one. Spaces at the ends are no change.
    other = f' gamescope {SIZE} -f -- %command% "moshortcut://Anomaly (DX9)" '
    set_options(library, other)
    assert run(monkeypatch, library, *both, "--yes") == 0
    assert library.entry.options == other
    assert run(monkeypatch, library, "--text", "", "--yes") == 0
    assert library.entry.options == ""
