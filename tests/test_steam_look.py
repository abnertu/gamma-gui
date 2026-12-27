"""The name, the icon and the pictures of the entry in Steam, on stand-in files."""

import os
import shutil
import signal
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, tzinfo
from functools import partial
from pathlib import Path
from threading import Event

import pytest
from conftest import write
from test_steam import ACCOUNT, NUMBER, OTHER_ACCOUNT, Home, home

from gamma_gui import cli, steam_cli
from gamma_gui.core.backups import state_folder
from gamma_gui.core.identity import pack_folder
from gamma_gui.engine import steam_look
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import Adding, Entry, look
from gamma_gui.engine.steam_look import (
    ART,
    DEFAULT_NAME,
    Look,
    Plan,
    apply,
    check_name,
    default_look,
    prepare,
    read_present,
)
from gamma_gui.engine.web import CancelledError

__all__ = ["home"]

PNG = b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"
JPEG = b"\xff\xd8\xff\xe0"


def limit() -> Event:
    """Return a cancel that comes by itself, so that a fault gives a failure and no endless wait."""
    cancelled = Event()
    timer = threading.Timer(10, cancelled.set)
    timer.daemon = True
    timer.start()

    return cancelled


class Library:
    """A library with the entry of the test between two others."""

    def __init__(self, home: Home, processes: Path) -> None:
        self.home = home
        self.processes = processes
        self.file = home.root / "userdata" / ACCOUNT / "config/shortcuts.vdf"
        self.grid = self.file.parent / "grid"
        self.set(home.entry(AppName="ModOrganizer.exe", icon=""))

    def set(self, entry: dict[str, str | int]) -> None:
        first: dict[str, str | int] = {
            "appid": 5,
            "AppName": "Privé",
            "Exe": '"/private.exe"',
            "icon": "/a",
            "LastPlayTime": 3,
            "Long": 1 << 40,
        }
        last: dict[str, str | int] = {
            "appid": -9,
            "appname": "遊戲",
            "exe": '"/last.exe"',
            "Icon": "",
            "FlatpakAppID": "",
        }
        self.home.add(first, entry, last)

    @property
    def entry(self) -> Entry:
        found = look(self.home.install).entry
        assert found

        return found

    def picture(self, name: str, content: bytes) -> Path:
        return write(self.home.path / "pictures" / name, content)

    def start_steam(self, name: str = "steamwebhelper", number: int = 77) -> Path:
        return write(self.processes / str(number) / "comm", name.encode() + b"\n")

    def stop_steam(self) -> None:
        shutil.rmtree(self.processes / "77")

    def apply(self, wanted: Look) -> Path:
        return apply(prepare(self.entry, wanted), limit())

    def state(self) -> dict[str, bytes]:
        """Return each file of the account."""
        return {
            str(path.relative_to(self.file.parent)): path.read_bytes()
            for path in sorted(self.file.parent.rglob("*"))
            if path.is_file()
        }


@pytest.fixture
def library(home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Library:
    # A look at the real processes would find the Steam of the developer.
    processes = tmp_path / "processes"
    processes.mkdir()
    monkeypatch.setattr(steam_look, "PROCESSES", processes)
    monkeypatch.setattr(steam_look, "_POLL", 0.02)

    return Library(home, processes)


# The choices.


def test_the_choice_of_the_app_fills_only_what_is_empty(library: Library) -> None:
    write(library.grid / f"{NUMBER}p.jpg", JPEG)
    wanted = default_look(read_present(library.entry))
    assert wanted.name == DEFAULT_NAME
    assert wanted.icon == ART / "icon.png"
    assert set(wanted.pictures) == {"banner", "background", "logo"}

    icon = library.picture("own.png", PNG)
    library.set(library.home.entry(AppName="Own", icon=str(icon)))
    wanted = default_look(read_present(library.entry))
    assert (wanted.name, wanted.icon) == (None, None)

    # Steam shows nothing for an icon that is gone.
    icon.unlink()
    assert default_look(read_present(library.entry)).icon


def test_the_same_choice_again_changes_nothing(library: Library) -> None:
    wanted = Look("Own", library.picture("i.png", PNG), {"cover": library.picture("c.jpg", JPEG)})
    assert not prepare(library.entry, wanted).is_empty
    library.apply(wanted)
    assert prepare(library.entry, wanted).is_empty


def test_a_choice_of_a_name_can_have_each_sign_of_a_keyboard() -> None:
    name = "S.T.A.L.K.E.R.\u3000GAMMA\u00a0👨\u200d🚀"
    assert check_name(f"\u3000{name} ") == name


@pytest.mark.parametrize("name", ["", "  ", "a\nb", "a\0b", "a\u2028b", "a\udcffb", "x" * 201])
def test_a_choice_of_a_bad_name_is_refused(name: str) -> None:
    with pytest.raises(SteamError, match="one line"):
        check_name(name)


def test_a_choice_of_a_bad_picture_is_refused(library: Library) -> None:
    large = library.picture("large.png", PNG)

    with large.open("r+b") as file:
        file.truncate(21 * 1024 * 1024)

    # A read of a pipe without a writer never ends.
    pipe = library.home.path / "pipe.png"
    os.mkfifo(pipe)
    bad = [library.picture("text.png", b"text"), large, library.home.path / "missing.png", pipe]

    for path, reason in zip(bad, ("no PNG", "larger", "not readable", "not readable"), strict=True):
        with pytest.raises(SteamError, match=reason):
            prepare(library.entry, Look(pictures={"cover": path}))


# The wait for the end of Steam.


def test_the_wait_ends_with_steam_and_reads_its_last_file(library: Library) -> None:
    library.start_steam()
    plan = prepare(library.entry, Look("New"))
    before = library.state()
    waits: list[int] = []
    done: list[Path] = []
    thread = threading.Thread(target=lambda: done.append(apply(plan, limit(), lambda: waits.append(1))))
    thread.start()
    time.sleep(0.2)
    assert thread.is_alive()
    assert library.state() == before

    # Steam writes its library at its end.
    library.set(library.home.entry(AppName="ModOrganizer.exe", icon="", LastPlayTime=99))
    library.stop_steam()
    thread.join(5)
    assert done
    assert waits == [1]
    assert read_present(library.entry).name == "New"
    assert library.entry.last_played == 99


def test_the_wait_ends_without_a_write_after_a_cancel(library: Library) -> None:
    library.start_steam("steam")
    before = library.state()
    cancelled = Event()

    with pytest.raises(CancelledError):
        apply(prepare(library.entry, Look("New")), cancelled, cancelled.set)

    assert library.state() == before


def test_the_wait_knows_the_process_that_steam_noted(library: Library) -> None:
    write(library.home.path / ".steam/steam.pid", b"77")
    library.start_steam("steam.sh")
    cancelled = Event()

    with pytest.raises(CancelledError):
        apply(prepare(library.entry, Look("New")), cancelled, cancelled.set)


def test_no_wait_for_another_program_with_the_old_number_of_steam(library: Library) -> None:
    write(library.home.path / ".steam/steam.pid", b"88")
    library.start_steam("editor", 88)
    library.apply(Look("New"))
    assert read_present(library.entry).name == "New"


# The entry in the library.


def test_only_the_entry_changes(library: Library) -> None:
    before = library.file.read_bytes()
    library.file.chmod(0o640)
    library.apply(Look("Zone 遊戲", ART / "icon.png"))
    after = library.file.read_bytes()
    present = read_present(library.entry)
    assert present.name == "Zone 遊戲"
    assert present.icon
    assert library.entry.number == NUMBER
    back = after.replace("Zone 遊戲".encode(), b"ModOrganizer.exe", 1)
    assert back.replace(os.fsencode(present.icon), b"", 1) == before
    assert library.file.stat().st_mode & 0o777 == 0o640


def test_an_entry_with_a_number_from_its_name_keeps_the_name(library: Library) -> None:
    entry = library.home.entry(AppName="Old", icon="")
    del entry["appid"]
    library.set(entry)
    number = library.entry.number
    plan = prepare(library.entry, Look("New", ART / "icon.png"))
    assert plan.keeps_name
    apply(plan, limit())
    assert library.entry.number == number
    assert read_present(library.entry).icon

    # Also a plan that ignores the rule must not lose the prefix.
    with pytest.raises(SteamError, match="does not understand"):
        apply(Plan(library.entry, "New", None, {}), limit())


@pytest.mark.parametrize(
    "change",
    [
        lambda data: data + b"\0",
        lambda data: data.replace(b"\1icon\0\0\0tags", b"\0tags", 1),
        lambda data: data.replace(b"\1icon\0\0\0tags", b"\1icon\0\0\1ICON\0x\0\0tags", 1),
        lambda data: data.replace(b"\1icon\0\0\0tags", b"\1icon\0\0\5new\0\0tags", 1),
        lambda data: data[:-3],
    ],
)
def test_an_entry_in_an_unclear_file_stays(library: Library, change: Callable[[bytes], bytes]) -> None:
    plan = prepare(library.entry, Look("New", ART / "icon.png"))
    data = change(library.file.read_bytes())
    assert data != library.file.read_bytes()
    library.file.write_bytes(data)
    before = library.state()

    with pytest.raises(SteamError, match="does not understand"):
        apply(plan, limit())

    assert library.state() == before


def test_the_entry_of_the_account_in_use_changes(library: Library) -> None:
    other = library.home.root / "userdata" / OTHER_ACCOUNT / "config/shortcuts.vdf"
    library.home.add(library.home.entry(icon="", LastPlayTime=9), account=OTHER_ACCOUNT)
    before = library.state()
    library.apply(Look("New", pictures={"cover": ART / "icon.png"}))
    assert b"New" in other.read_bytes()
    assert (other.parent / f"grid/{NUMBER}p.png").is_file()
    assert library.state() == before

    # The order of the accounts does not matter.
    library.set(library.home.entry(icon="", LastPlayTime=20))
    library.apply(Look("Later"))
    assert b"Later" in library.file.read_bytes()
    assert b"Later" not in other.read_bytes()

    # No account is the last one used, so each write could be the wrong one.
    library.set(library.home.entry(icon="", LastPlayTime=9))

    with pytest.raises(SteamError, match="two accounts"):
        prepare(library.entry, Look("Newer"))


def test_an_entry_that_is_there_two_times_stays(library: Library) -> None:
    entry = library.home.entry(icon="")
    library.home.add(entry, entry)

    with pytest.raises(SteamError, match="more than one time"):
        prepare(library.entry, Look("New"))


@pytest.mark.parametrize("wanted", [Look("New"), Look(icon=ART / "icon.png")])
def test_an_entry_that_goes_away_during_the_wait_gives_the_reason(library: Library, wanted: Look) -> None:
    plan = prepare(library.entry, wanted)
    library.set(library.home.entry(appid=6))

    with pytest.raises(SteamError, match="not in the library of Steam any more"):
        apply(plan, limit())


def test_an_entry_behind_a_link_changes_and_the_link_stays(library: Library) -> None:
    real = library.home.path / "dotfiles/shortcuts.vdf"
    real.parent.mkdir()
    library.file.rename(real)
    library.file.symlink_to(real)
    library.apply(Look("New"))
    assert library.file.is_symlink()
    assert b"New" in real.read_bytes()


def test_a_value_with_a_fraction_does_not_stop_a_change(library: Library) -> None:
    data = library.file.read_bytes()
    place = data.index(b"\x01AppName")
    # A value of type 3 has four bytes, which are no whole number.
    before = data[:place] + b"\x03Scale\0\x00\x00\xc0\x3f" + data[place:]
    library.file.write_bytes(before)
    library.apply(Look(name="New"))
    assert library.file.read_bytes() == before.replace(
        b"\x01AppName\0GAMMA\0", b"\x01AppName\0New\0"
    ).replace(b"\x01AppName\0ModOrganizer.exe\0", b"\x01AppName\0New\0")


# The pictures.


def test_a_picture_replaces_only_the_one_that_the_user_chose(library: Library) -> None:
    write(library.grid / f"{NUMBER}p.jpg", JPEG)
    write(library.grid / f"{NUMBER}_hero.jpg", JPEG)
    write(library.grid / "5p.png", PNG)
    write(library.grid / f"{NUMBER}.json", b"{}")
    backup = library.apply(Look(pictures={"cover": library.picture("c.png", PNG)}))
    assert {path.name for path in library.grid.iterdir()} == {
        f"{NUMBER}p.png",
        f"{NUMBER}_hero.jpg",
        "5p.png",
        f"{NUMBER}.json",
    }
    assert (backup / f"{NUMBER}p.jpg").read_bytes() == JPEG

    # The present file itself is a valid choice for another place.
    library.apply(Look(pictures={"banner": library.grid / f"{NUMBER}p.png"}))
    assert (library.grid / f"{NUMBER}.png").read_bytes() == PNG


def test_a_failure_puts_a_linked_picture_back(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = write(tmp_path / "own/cover.png", PNG + b"own")
    links = {
        "cover": (library.grid / f"{NUMBER}p.png", str(own)),
        "banner": (library.grid / f"{NUMBER}.png", os.path.relpath(own, library.grid)),
        "logo": (library.grid / f"{NUMBER}_logo.png", "gone.png"),
    }
    library.grid.mkdir()

    for link, target in links.values():
        link.symlink_to(target)

    picture = library.picture("new.png", PNG + b"new")
    plan = prepare(library.entry, Look("New", None, dict.fromkeys(links, picture)))
    replace_file = Path.replace

    def replace(self: Path, target: Path) -> Path:
        # The library comes last, so all pictures are gone by then.
        if target.name == "shortcuts.vdf":
            raise OSError(28, "No space left on device", str(target))

        return replace_file(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", replace)

        with pytest.raises(SteamError, match="nothing was changed"):
            apply(plan, limit())

    assert {link: os.readlink(link) for link, _ in links.values()} == dict(links.values())

    backup = apply(plan, limit())
    assert [link.is_symlink() for link, _ in links.values()] == [False] * 3
    assert {link.read_bytes() for link, _ in links.values()} == {PNG + b"new"}
    assert own.read_bytes() == PNG + b"own"
    assert not (library.grid / "gone.png").exists()
    assert "gone.png" in (backup / "where.txt").read_text()


# The icon.


def test_the_icon_stays_after_the_file_is_gone(library: Library) -> None:
    first, second = library.picture("a.png", PNG + b"a"), library.picture("b.png", PNG + b"b")
    library.apply(Look(icon=first))
    first.unlink()
    old = read_present(library.entry).icon
    assert old
    assert old.read_bytes() == PNG + b"a"

    # Steam sees another icon only under another path.
    library.apply(Look(icon=second))
    assert read_present(library.entry).icon != old
    assert old.is_file()


# A failure at any stage, and the backups.


def test_a_failure_at_each_stage_puts_all_back(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    write(library.grid / f"{NUMBER}p.jpg", JPEG)
    write(library.grid / f"{NUMBER}_logo.png", PNG + b"old")
    pictures = {
        part: library.picture(f"{part}.png", PNG + part.encode()) for part in ("cover", "logo", "banner")
    }
    plan = prepare(library.entry, Look("New", ART / "icon.png", pictures))
    before = library.state()
    calls = [0]
    allowed = [0]
    replace_file = Path.replace

    def replace(self: Path, target: Path) -> Path:
        calls[0] += 1

        if calls[0] > allowed[0]:
            raise OSError(28, "No space left on device", str(target))

        return replace_file(self, target)

    monkeypatch.setattr(Path, "replace", replace)

    # The icon, three pictures and the library each move one time.
    for allowed[0] in range(5):
        calls[0] = 0

        with pytest.raises(SteamError, match="nothing was changed") as caught:
            apply(plan, limit())

        assert ACCOUNT not in str(caught.value)
        assert library.state() == before
        assert not list(state_folder().rglob("where.txt"))
        shutil.rmtree(pack_folder().parent / "steam-icons", ignore_errors=True)

    allowed[0], calls[0] = 5, 0
    apply(plan, limit())
    assert read_present(library.entry).name == "New"


def test_a_failure_of_the_backup_leaves_no_part_of_it(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(library.grid / f"{NUMBER}p.jpg", JPEG)
    plan = prepare(library.entry, Look("New", None, {"cover": library.picture("c.png", PNG)}))
    before = library.state()

    def copy(_source: Path, target: Path) -> Path:
        raise OSError(28, "No space left on device", str(target))

    monkeypatch.setattr(shutil, "copy2", copy)

    with pytest.raises(SteamError, match="nothing was changed"):
        apply(plan, limit())

    assert library.state() == before
    assert not list(state_folder().rglob("shortcuts.vdf"))


def test_a_failure_of_the_way_back_names_the_backup(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    cover = write(library.grid / f"{NUMBER}p.jpg", JPEG)
    plan = prepare(library.entry, Look("New", None, {"cover": library.picture("c.png", PNG)}))
    copy = shutil.copy2

    def replace(self: Path, target: Path) -> Path:
        raise OSError(28, "No space left on device", str(target))

    def copy_only_out(source: Path, target: Path) -> Path:
        if target == cover:
            raise OSError(28, "No space left on device", str(target))

        copy(source, target)

        return target

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(shutil, "copy2", copy_only_out)

    with pytest.raises(SteamError, match="not all back") as caught:
        apply(plan, limit())

    (backup,) = state_folder().rglob(cover.name)
    assert backup.read_bytes() == JPEG
    assert str(backup.parent) in str(caught.value)
    assert ACCOUNT not in str(caught.value)


def test_a_failure_by_a_start_of_steam_stops_before_the_next_picture(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    pictures = {part: library.picture(f"{part}.png", PNG + part.encode()) for part in ("cover", "logo")}
    plan = prepare(library.entry, Look(pictures=pictures))
    before = library.state()
    moved: list[Path] = []
    replace_file = Path.replace

    def replace(self: Path, target: Path) -> Path:
        moved.append(target)
        library.start_steam()

        return replace_file(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    cancelled = Event()

    with pytest.raises(CancelledError):
        apply(plan, cancelled, cancelled.set)

    assert len(moved) == 1
    assert library.state() == before


@pytest.mark.parametrize("case", ["steam", "file"])
def test_a_failure_before_the_last_write_puts_the_pictures_back(
    library: Library, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    write(library.grid / f"{NUMBER}p.png", PNG + b"old")
    plan = prepare(library.entry, Look("New", None, {"cover": library.picture("c.png", PNG)}))
    replace_file = Path.replace
    changed = library.file.read_bytes().replace(b"/private.exe", b"/another.exe")

    def replace(self: Path, target: Path) -> Path:
        result = replace_file(self, target)

        if target.parent == library.grid and case == "steam":
            library.start_steam()
        elif target.parent == library.grid:
            library.file.write_bytes(changed)

        return result

    monkeypatch.setattr(Path, "replace", replace)

    if case == "file":
        with pytest.raises(SteamError, match="another program"):
            apply(plan, limit())

        assert library.file.read_bytes() == changed
    else:
        # The app waits again, because Steam is open now.
        cancelled = Event()

        with pytest.raises(CancelledError):
            apply(plan, cancelled, cancelled.set)

        assert b"New" not in library.file.read_bytes()

    assert (library.grid / f"{NUMBER}p.png").read_bytes() == PNG + b"old"


def test_a_failure_later_finds_the_first_backup_of_each_entry(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Clock(datetime):
        """A clock that goes back by one day with each look."""

        days = 0

        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Clock:
            cls.days += 1

            return cls(2026, 12, 27 - cls.days, tzinfo=tz)

    monkeypatch.setattr(steam_look, "datetime", Clock)
    first = library.file.read_bytes()
    folders = [library.apply(Look(f"Name {number}")) for number in range(7)]
    assert [folder.is_dir() for folder in folders] == [True, False, True, True, True, True, True]
    assert (folders[0] / "shortcuts.vdf").read_bytes() == first
    assert str(library.file.parent) in (folders[0] / "where.txt").read_text()
    assert folders[0].stat().st_mode & 0o077 == 0
    assert folders[0].parent.stat().st_mode & 0o077 == 0

    library.set(library.home.entry(appid=6, icon=""))
    other = library.apply(Look("Other"))
    assert other.parent != folders[0].parent
    assert folders[0].is_dir()


# The command.


def run(monkeypatch: pytest.MonkeyPatch, library: Library, *arguments: str) -> int:
    root = str(library.home.install.anomaly.parent)
    monkeypatch.setattr("sys.argv", ["gamma-gui", "steam", "look", *arguments, "--root", root])

    return cli.main()


def test_the_command_shows_and_changes_the_look(
    library: Library, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = library.state()
    assert run(monkeypatch, library) == 0
    assert "name: ModOrganizer.exe\nicon: missing\ncover: missing" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda _question: "")
    assert run(monkeypatch, library, "--defaults") == 1
    assert library.state() == before

    cover = library.picture("own.png", PNG)
    assert run(monkeypatch, library, "--defaults", "--cover", str(cover), "--yes") == 0
    present = read_present(library.entry)
    assert present.name == DEFAULT_NAME
    assert present.pictures["cover"].read_bytes() == PNG
    assert present.pictures["logo"].read_bytes() == (ART / "logo.png").read_bytes()
    assert run(monkeypatch, library, "--defaults", "--yes") == 0
    text = "".join(capsys.readouterr())
    assert "nothing changes" in text
    assert ACCOUNT not in text
    assert "riv" not in text.replace("private", "")


def test_the_command_hides_the_account_in_an_error(
    library: Library, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    library.grid.write_text("a file in the place of the folder")
    assert run(monkeypatch, library, "--defaults", "--yes") == 1
    text = "".join(capsys.readouterr())
    assert "nothing was changed" in text
    assert "userdata/…" in text
    assert ACCOUNT not in text


BAD = "a\x1b[31m\udcffb"


@pytest.mark.parametrize(
    "arguments",
    [["look", "--cover", BAD], ["look", BAD], ["add"]],
    ids=["error", "wrong argument", "failed add"],
)
def test_the_command_shows_no_control_characters(
    library: Library,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arguments: list[str],
) -> None:
    root = library.home.install.anomaly.parent

    if arguments == ["add"]:
        root = root.rename(tmp_path / BAD)
        monkeypatch.setattr(steam_cli, "Adding", partial(Adding, limit=0.1, pause=0.02))

    monkeypatch.setattr("sys.argv", ["gamma-gui", "steam", *arguments, "--root", str(root)])

    try:
        assert cli.main() == 1
    except SystemExit as error:
        assert error.code == 2

    text = capsys.readouterr().err
    assert r"a\x1b[31m\xffb" in text
    assert "\x1b" not in text
    assert text.endswith("\n")


def test_the_command_waits_only_in_a_terminal(
    library: Library, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    library.start_steam()
    before = library.state()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert run(monkeypatch, library, "--name", "New", "--yes") == 1
    assert "exit Steam first" in capsys.readouterr().err

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    timer = threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGINT))
    timer.start()

    try:
        assert run(monkeypatch, library, "--name", "New", "--yes") == 130
    finally:
        # A late signal would end the whole test run.
        timer.cancel()

    assert "exit Steam now" in capsys.readouterr().out
    assert library.state() == before

    threading.Timer(0.3, library.stop_steam).start()
    assert run(monkeypatch, library, "--name", "New", "--yes") == 0
    assert read_present(library.entry).name == "New"
