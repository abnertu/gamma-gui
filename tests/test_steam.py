"""The setup of Steam, with stand-ins for Steam and protontricks."""

import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path

import pytest
from conftest import write

from gamma_gui import cli, steam_cli
from gamma_gui.config import Config
from gamma_gui.core.guard import RunningPrograms
from gamma_gui.core.install import Install
from gamma_gui.engine import components, steam
from gamma_gui.engine.components import Installer, Report, SteamWork
from gamma_gui.engine.organizer import Organizer, windows_path
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import COMPONENTS, Adding, Entry, look

ACCOUNT, OTHER_ACCOUNT = "11223344", "55667788"
NUMBER = 3183997697

STEAM = """#!PYTHON
import os, pathlib, sys, urllib.parse
home = pathlib.Path(os.environ["HOME"])
with open(home / "steam.log", "a") as log: log.write(sys.argv[1] + "\\n")
answer = home / "answer.vdf"
if "addnonsteamgame" in sys.argv[1] and (home / "permission").exists() and answer.exists():
    (home / "permission").unlink()
    answer.rename(home / ".local/share/Steam/userdata/ACCOUNT/config/shortcuts.vdf")
""".replace("ACCOUNT", ACCOUNT).replace("PYTHON", sys.executable)

PROTONTRICKS = """#!PYTHON
import os, pathlib, subprocess, sys, time
home = pathlib.Path(os.environ["HOME"])
with open(home / "tool.log", "a") as log: log.write(" ".join(sys.argv[1:]) + "\\n")
(home / "tool.pid").write_text(str(os.getpid()))
if "wineserver -k" in sys.argv:
    if (home / "hung").exists(): time.sleep(60)
    sys.exit(0)
if "-c" in sys.argv:
    if (home / "broken").exists(): print("no Proton for userdata/ACCOUNT/config"); sys.exit(1)
    sys.exit(0)
name = sys.argv[-1]
if name == "quartz" and (home / "download").exists():
    folder = pathlib.Path(os.environ["W_CACHE"]) / "win7sp1"
    folder.mkdir(parents=True, exist_ok=True)
    for bits, size in ("X86", 563934504), ("X64", 947070088):
        with open(folder / f"windows6.1-KB976932-{bits}.exe", "wb") as file:
            for part in size // 2, size:
                file.truncate(part)
                time.sleep(0.4)
if (home / "slow").exists():
    prefix = home / ".local/share/Steam/steamapps/compatdata" / sys.argv[1] / "pfx"
    # A deaf child ignores the interrupt, as a program in the prefix can do.
    deaf = ["sh", "-c", "trap '' INT; sleep 60; true"] if (home / "deaf").exists() else ["sleep", "60"]
    # Such a child leaves the group and ends after the time in the file.
    stubborn = (home / "stubborn").exists()
    if stubborn: deaf = ["sleep", (home / "stubborn").read_text()]
    subprocess.Popen(deaf, env={**os.environ, "WINEPREFIX": str(prefix)}, start_new_session=stubborn)
    try:
        (home / "started").touch()
        time.sleep(60)
    except KeyboardInterrupt:
        (home / "interrupted").touch()
        raise
if (home / name).exists():
    # winetricks asks about a changed hash, unless -q is there.
    if "-q" not in sys.argv and input("Continue anyway? ") != "y": sys.exit(1)
number = next(value for value in sys.argv[1:] if value.isdecimal())
with open(pathlib.Path(os.environ["STEAM_DIR"]) / "steamapps/compatdata" / number / "pfx/winetricks.log", "a") as log: log.write(name + "\\n")
""".replace("ACCOUNT", ACCOUNT).replace("PYTHON", sys.executable)


def pack(entries: list[dict[str, str | int]]) -> bytes:
    """Write entries in the binary format of Valve."""
    data = b"\0shortcuts\0"

    for number, entry in enumerate(entries):
        data += b"\0%d\0" % number

        for key, value in entry.items():
            if isinstance(value, int) and value > 0xFFFFFFFF:
                data += b"\7" + key.encode() + b"\0" + struct.pack("<Q", value)
            elif isinstance(value, int):
                data += b"\2" + key.encode() + b"\0" + struct.pack("<I", value & 0xFFFFFFFF)
            else:
                data += b"\1" + key.encode() + b"\0" + os.fsencode(value) + b"\0"

        data += b"\0tags\0\x08\x08"

    return data + b"\x08\x08"


class Home:
    """A home folder with Steam and an install of GAMMA."""

    def __init__(self, path: Path, install: Install) -> None:
        self.path = path
        self.install = install
        self.root = path / ".local/share/Steam"
        self.program = write(install.gamma / "ModOrganizer.exe", b"program")
        (self.root / "steamapps").mkdir(parents=True)

        for name, text in (("steam", STEAM), ("protontricks", PROTONTRICKS), ("winetricks", "#!/bin/sh\n")):
            write(path / "bin" / name, text.encode()).chmod(0o755)

        # No other program is in reach, so that a fault of the code never starts the real tools.
        for name in ("env", "sh", "sleep"):
            (path / "bin" / name).symlink_to(shutil.which(name) or name)

    def entry(self, **values: str | int) -> dict[str, str | int]:
        return {"appid": NUMBER - 2**32, "AppName": "GAMMA", "Exe": f'"{self.program}"', **values}

    def add(self, *entries: dict[str, str | int], account: str = ACCOUNT) -> None:
        write(self.root / "userdata" / account / "config/shortcuts.vdf", pack(list(entries)))

    def prefix(self, number: int = NUMBER, log: str = "") -> Entry:
        entry = Entry(self.root, number)
        write(entry.prefix / "version", b"11.0-100\n")
        write(entry.prefix / "config_info", b"11.0-100\n/x/steamapps/common/Proton 11.0/files/lib/\n")
        write(entry.prefix / "pfx/user.reg", b"registry")

        if log:
            write(entry.prefix / "pfx/winetricks.log", log.encode())

        return entry

    def set_folder(self, value: str) -> None:
        text = (
            f"[General]\r\nselected_profile=@ByteArray(Main)\r\ngamePath={value}\r\n[customExecutables]\r\n"
        )
        write(self.install.gamma / "ModOrganizer.ini", text.encode())

    def calls(self, name: str) -> list[str]:
        file = self.path / f"{name}.log"

        return file.read_text().splitlines() if file.exists() else []


@pytest.fixture
def home(install: Install, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Home]:
    path = tmp_path / "home"
    home = Home(path, install)
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.setenv("PATH", str(path / "bin"))
    monkeypatch.setattr(steam, "PERMISSION", path / "permission")
    monkeypatch.setattr(components, "running_programs", lambda: RunningPrograms(game=False, organizer=False))
    # Steam counts as running only if a process of this name has the noted number.
    program = write(path / "run/steam", b"#!/bin/sh\nread _\n")
    program.chmod(0o755)
    process = subprocess.Popen([program], stdin=subprocess.PIPE)
    write(path / ".steam/steam.pid", b"%d\n" % process.pid)

    yield home

    process.communicate()


def test_the_state_of_each_step(home: Home) -> None:
    (home.install.gamma / "ModOrganizer.ini").unlink()
    setup = look(home.install)
    assert (setup.root, setup.entry, setup.organizer) == (home.root, None, Organizer.NEW)

    # The entry of another install has a program of the same name.
    other = write(home.path / "other/ModOrganizer.exe", b"program")
    home.add({"appid": 5, "AppName": "Other", "exe": f'"{other}"'}, home.entry())
    setup = look(home.install)
    assert setup.entry
    assert setup.entry.number == NUMBER
    assert not setup.has_prefix

    # The names in the log are similar, but no line has the name of a component.
    home.prefix(log="d3dx9_43\nd3dx11_43\nremove_mono internal\nvcrun2022\n")
    setup = look(home.install)
    assert setup.has_prefix
    assert setup.entry
    assert setup.entry.proton == "Proton 11.0"
    assert setup.missing == tuple(name for name in COMPONENTS if name not in ("d3dx11_43", "vcrun2022"))

    home.prefix(log="\n".join(COMPONENTS))
    home.set_folder(f"@ByteArray({windows_path(home.install.anomaly)})".replace("\\", "\\\\"))
    setup = look(home.install)
    assert setup.is_done
    assert not setup.has_optional


def test_the_state_with_several_accounts_and_entries(home: Home, tmp_path: Path) -> None:
    (tmp_path / "link").symlink_to(home.install.gamma)
    old = f'"{tmp_path / "link/ModOrganizer.exe"}"'
    # An entry of an old Steam has no number, and its keys have another case.
    home.add({"appname": "Old", "exe": old, "LastPlayTime": 5}, account=OTHER_ACCOUNT)
    home.add(home.entry(appid=7, LastPlayTime=8), home.entry(LastPlayTime=9))
    assert (setup := look(home.install)).entry
    assert (setup.entry.number, setup.entries) == (NUMBER, 3)

    number = zlib.crc32(f"{old}Old".encode()) | 0x80000000
    home.prefix(number)
    assert (setup := look(home.install)).entry
    assert setup.entry.number == number


@pytest.mark.parametrize(
    "data", [b"", b"\0shortcuts", b"\0" * 9000, b"\0shortcuts\0\1a\0b\0\x08\x08", b"\x09a\0"]
)
def test_the_state_with_a_broken_file(home: Home, data: bytes) -> None:
    write(home.root / "userdata" / ACCOUNT / "config/shortcuts.vdf", data)
    home.add(home.entry(), account=OTHER_ACCOUNT)

    assert look(home.install).entries == 1


def test_the_state_with_values_of_another_type(home: Home) -> None:
    home.add(home.entry(appid="abc", LastPlayTime="never"))

    assert (entry := look(home.install).entry)
    assert entry.number == zlib.crc32(f'"{home.program}"GAMMA'.encode()) | 0x80000000


def test_add_asks_steam_and_waits_for_the_entry(
    home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adding = Adding(home.install, home.root, limit=0.3, pause=0.02)
    (home.root / "userdata" / ACCOUNT / "config").mkdir(parents=True)
    assert adding.run() is None
    # Nothing of a failed request stays for a later program.
    assert not (home.path / "permission").exists()

    write(home.path / "answer.vdf", pack([home.entry()]))
    adding.limit = 10
    assert (entry := adding.run())
    assert entry.number == NUMBER
    requests = home.calls("steam")
    assert len(requests) == 2
    assert requests[1].startswith("steam://addnonsteamgame/%2F")

    # A second entry would only confuse. A request would fail here, because no program is in reach.
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert adding.run() == entry


def test_add_keeps_the_permission_of_another_program(home: Home) -> None:
    write(home.path / "permission", b"")
    assert Adding(home.install, home.root, limit=0.1, pause=0.02).run() is None
    assert (home.path / "permission").exists()


def test_add_needs_a_running_steam(home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A request would give another error, because no program is in reach.
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    write(home.path / ".steam/steam.pid", b"%d" % os.getpid())

    with pytest.raises(SteamError, match="start Steam first"):
        Adding(home.install, home.root).run()


def test_the_prefix_counts_only_when_it_is_complete(home: Home) -> None:
    home.add(home.entry())
    before = look(home.install)
    entry = home.prefix()
    # The page draws again only if the state differs.
    assert look(home.install) != before

    for name in ("version", "config_info", "pfx/user.reg"):
        (entry.prefix / name).rename(entry.prefix / "away")
        assert not look(home.install).has_prefix
        (entry.prefix / "away").rename(entry.prefix / name)

    assert look(home.install).has_prefix


def test_a_start_without_a_prefix_opens_the_entry(home: Home) -> None:
    # The real Steam started Mod Organizer with this pair of numbers.
    steam.start(Entry(home.root, 2370576855))
    end = time.monotonic() + 5

    while not (calls := home.calls("steam")) and time.monotonic() < end:
        time.sleep(0.02)

    assert calls == ["steam://rungameid/10181550064913088512"]


@pytest.fixture
def answers() -> Iterator[None]:
    """Give the tests an input that accepts each question, so that an inherited input has an effect."""
    before = os.dup(0)
    source, target = os.pipe()
    os.write(target, b"y\n" * 20)
    os.dup2(source, 0)

    yield

    os.dup2(before, 0)

    for number in (before, source, target):
        os.close(number)


@pytest.mark.usefixtures("answers")
def test_each_missing_component_is_installed_alone(home: Home) -> None:
    entry = home.prefix(log="d3dx9\n")
    # The hash of these two files changed.
    (home.path / "quartz").touch()
    (home.path / "vcrun2022").touch()
    shown: list[str] = []
    report = Installer(entry).run(shown.append)

    assert shown == [*(name for name in COMPONENTS if name != "d3dx9"), "cmd"]
    # Only the file of Microsoft with a changing content may have another hash.
    assert list(report.failed) == ["quartz"]
    assert "Continue anyway?" in report.failed["quartz"]
    assert entry.components == {*COMPONENTS, "cmd"} - {"quartz"}

    (home.path / "quartz").unlink()
    (home.path / "tool.log").unlink()
    assert Installer(entry).run().failed == {}
    assert home.calls("tool") == [f"-c true {NUMBER}", f"{NUMBER} quartz"]


def test_a_missing_optional_component_starts_no_run(home: Home) -> None:
    entry = home.prefix(log="\n".join(COMPONENTS))
    Installer(entry).run()
    assert home.calls("tool") == []

    Installer(entry).run(optional=True)
    assert home.calls("tool")[-1] == f"{NUMBER} cmd"


def test_a_general_fault_stops_before_the_first_component(home: Home) -> None:
    entry = home.prefix()
    (home.path / "broken").touch()

    with pytest.raises(SteamError, match="no Proton") as caught:
        Installer(entry).run()

    assert ACCOUNT not in str(caught.value)
    assert len(home.calls("tool")) == 1


def test_a_running_program_stops_the_components(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = home.prefix()
    (home.path / COMPONENTS[0]).touch()

    def show(_name: str) -> None:
        # The user starts Mod Organizer during the first component.
        set_running(monkeypatch)

    report = Installer(entry).run(show)
    assert "close the game" in str(report.error)
    # The result of the component before it stays.
    assert list(report.failed) == [COMPONENTS[0]]
    assert len(home.calls("tool")) == 2

    with pytest.raises(SteamError, match="close the game"):
        Installer(entry).run()


def set_running(monkeypatch: pytest.MonkeyPatch) -> None:
    programs = RunningPrograms(game=False, organizer=True)
    monkeypatch.setattr(components, "running_programs", lambda: programs)


def used(entry: Entry) -> list[Path]:
    """Return the processes of the prefix."""
    mark = f"WINEPREFIX={entry.prefix}/pfx".encode()

    return [file.parent for file in Path("/proc").glob("[0-9]*/environ") if mark in _environment(file)]


def cancel(home: Home, installer: Installer, before: Callable[[], None] = lambda: None) -> Report:
    """Cancel a run after the tool started its child."""

    def wait() -> None:
        while not (home.path / "started").exists():
            time.sleep(0.02)

        # The shell of a deaf child needs a moment to ignore the signal.
        time.sleep(0.2)
        before()
        installer.cancelled.set()

    (home.path / "slow").touch()
    threading.Thread(target=wait, daemon=True).start()

    return installer.run()


def test_a_cancel_ends_the_tool_and_its_children(home: Home) -> None:
    entry = home.prefix()
    # An app that a script starts in the background ignores the interrupt, and the tool must not.
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)

    try:
        report = cancel(home, Installer(entry))
    finally:
        signal.signal(signal.SIGINT, before)

    assert report.stopped
    assert report.failed == {}
    # The tool had the chance to remove its files.
    assert (home.path / "interrupted").exists()
    assert used(entry) == []
    assert not any("wineserver" in call for call in home.calls("tool"))


def test_a_cancel_ends_a_child_that_ignores_the_interrupt(home: Home) -> None:
    entry = home.prefix()
    (home.path / "deaf").touch()
    assert cancel(home, Installer(entry, patience=0.5)).stopped
    end = time.monotonic() + 3

    while left := used(entry):
        assert time.monotonic() < end, left
        time.sleep(0.02)


@pytest.mark.parametrize("case", ["stays", "hung", "running", "ends"])
def test_a_cancel_stops_the_wineserver_only_if_it_stays(
    home: Home, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    entry = home.prefix()
    (home.path / "stubborn").write_text("1" if case == "ends" else "60")

    if case == "hung":
        # Also the command that ends the wineserver can hang.
        (home.path / "hung").touch()

    # The wineserver belongs to Mod Organizer too, if the user started it.
    before = partial(set_running, monkeypatch) if case == "running" else lambda: None

    try:
        assert cancel(home, Installer(entry, patience=8 if case == "ends" else 0.3), before).stopped
        call = f"--no-background-wineserver -c wineserver -k {NUMBER}"
        assert (home.calls("tool")[-1] == call) is (case in ("stays", "hung"))
        # No call of the tool stays, also not one that hangs.
        assert not Path("/proc", (home.path / "tool.pid").read_text()).exists()
    finally:
        for process in used(entry):
            os.kill(int(process.name), signal.SIGKILL)


def wait_for(work: SteamWork) -> None:
    end = time.monotonic() + 10

    while work.step:
        assert time.monotonic() < end
        time.sleep(0.02)


def test_the_work_allows_no_second_step_while_one_is_running(home: Home) -> None:
    work = SteamWork(home.install)
    work.install_components()
    wait_for(work)
    assert "one time first" in str(work.error)

    home.add(home.entry())
    entry = home.prefix()
    (home.path / "slow").touch()
    work.install_components()

    while not (home.path / "started").exists():
        time.sleep(0.02)

    work.install_components()
    work.add()
    assert work.step == COMPONENTS[0]
    work.cancel()
    wait_for(work)
    assert work.error is None
    assert work.report
    assert work.report.stopped
    assert len([call for call in home.calls("tool") if "-c" not in call]) == 1
    assert used(entry) == []


def test_a_program_that_is_running_later_stops_the_work_with_a_reason(
    home: Home, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home.add(home.entry())
    home.prefix()
    answers: Iterator[bool] = iter([])

    def programs() -> RunningPrograms:
        # Mod Organizer starts after the look before the run and the one before the first component.
        return RunningPrograms(game=False, organizer=next(answers, True))

    monkeypatch.setattr(components, "running_programs", programs)
    work = SteamWork(home.install)
    answers = iter([False, False])
    work.install_components()
    wait_for(work)
    assert "close the game" in str(work.error)
    assert work.report

    answers = iter([False, False])
    assert run(monkeypatch, home, "components", "--yes") == 1
    assert "close the game" in capsys.readouterr().err


def test_the_work_shows_the_way_by_hand_after_a_failed_add(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(components, "Adding", partial(Adding, limit=0.1, pause=0.02))
    work = SteamWork(home.install)
    work.add()
    wait_for(work)
    assert work.by_hand
    assert work.error is None


def _environment(file: Path) -> bytes:
    try:
        return file.read_bytes()
    except OSError:
        return b""


def test_the_folder_of_the_organizer(home: Home, tmp_path: Path) -> None:
    anomaly = tmp_path / "遊戲/Anomaly 1"
    write(anomaly / "a", b"")
    install = Install(anomaly, home.install.gamma)
    shown = windows_path(anomaly)
    assert shown == f"Z:{anomaly}".replace("/", "\\")
    escaped = "".join(chr(b) if b < 128 else f"\\x{b:x}" for b in shown.replace("\\", "\\\\").encode())

    for value in (
        f"@ByteArray({escaped})",
        shown.replace("\\", "\\\\"),
        f"@ByteArray({shown.lower()})".replace("\\", "\\\\"),
        shown.replace("\\", "/"),
    ):
        home.set_folder(value)
        assert look(install).organizer is Organizer.READY, value

    home.set_folder(r"@ByteArray(Z:\\other\\GAMMA)")
    setup = look(install)
    assert (setup.organizer, setup.other_folder) == (Organizer.OTHER_FOLDER, r"Z:\other\GAMMA")


def test_a_missing_program_is_named(home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    setup = look(home.install)
    assert setup.root is None
    assert setup.missing_tools == ("protontricks", "winetricks")

    with pytest.raises(SteamError, match="protontricks is missing"):
        Installer(home.prefix()).run()

    # The user can name another folder of Steam.
    monkeypatch.setenv("PATH", str(home.path / "bin"))
    home.root.rename(tmp_path / "Steam")
    assert look(home.install).root is None
    config = Config.load()
    config.steam = str(tmp_path / "Steam")
    config.save()
    assert look(home.install).root == tmp_path / "Steam"


def run(monkeypatch: pytest.MonkeyPatch, home: Home, *arguments: str) -> int:
    root = str(home.install.anomaly.parent)
    monkeypatch.setattr("sys.argv", ["gamma-gui", "steam", *arguments, "--root", root])

    return cli.main()


def test_the_command_does_the_steps(
    home: Home, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home.add({"appid": 5, "AppName": "Private", "exe": '"/private.exe"'})
    assert run(monkeypatch, home, "components", "--yes") == 1
    write(home.path / "answer.vdf", pack([home.entry()]))
    assert run(monkeypatch, home, "add") == 0
    assert run(monkeypatch, home, "status") == 0
    entry = home.prefix()

    # Without an answer, nothing starts.
    monkeypatch.setattr("builtins.input", lambda _question: "")
    assert run(monkeypatch, home, "components") == 1
    assert entry.components == frozenset()

    (home.path / "broken").touch()
    assert run(monkeypatch, home, "components", "--yes") == 1
    (home.path / "broken").unlink()

    # The optional component can fail.
    (home.path / "cmd").touch()
    assert run(monkeypatch, home, "components", "--yes") == 0
    assert entry.components == set(COMPONENTS)
    text = "".join(capsys.readouterr())
    assert "started with: never started" in text
    assert "no Proton" in text
    assert "failed: cmd" in text
    assert ACCOUNT not in text
    assert "rivate" not in text


def test_the_size_of_a_running_download_is_shown(
    home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cache = tmp_path / "winetricks"
    monkeypatch.setenv("W_CACHE", str(cache))
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    home.add(home.entry())
    entry = home.prefix(log="".join(f"{name}\n" for name in COMPONENTS if name != "quartz"))
    (home.path / "download").touch()

    assert run(monkeypatch, home, "components", "--yes") == 0
    shown = re.findall(r"quartz: (\d+ of \d+) MB", capsys.readouterr().err)
    # Between the files and after them, winetricks unpacks. Nothing is on its way then.
    assert shown == ["282 of 1511", "1037 of 1511"]

    # This tool can reserve the whole space at the start, so the size of the file says nothing.
    for name in ("X86", "X64"):
        write(cache / f"win7sp1/windows6.1-KB976932-{name}.exe.aria2", b"")

    (entry.prefix / "pfx/winetricks.log").unlink()
    assert run(monkeypatch, home, "components", "--yes") == 0
    assert "of 1511" not in capsys.readouterr().err


def test_the_command_ends_when_steam_does_not_answer(
    home: Home, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(steam_cli, "Adding", partial(Adding, limit=0.1, pause=0.02))
    assert run(monkeypatch, home, "add") == 1
    assert str(home.program) in capsys.readouterr().err


def test_the_command_stops_the_tool_after_ctrl_c(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    home.add(home.entry())
    entry = home.prefix()
    (home.path / "slow").touch()

    def interrupt() -> None:
        while not (home.path / "started").exists():
            time.sleep(0.02)

        os.kill(os.getpid(), signal.SIGINT)

    threading.Thread(target=interrupt, daemon=True).start()
    assert run(monkeypatch, home, "components", "--yes") == 130
    assert used(entry) == []
