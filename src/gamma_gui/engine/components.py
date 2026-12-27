"""Install the Windows components into the prefix of Steam with protontricks, in the background."""

import contextlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
from typing import IO

from gamma_gui.core.guard import running_programs
from gamma_gui.core.install import Install
from gamma_gui.core.ltx import printable
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import COMPONENTS, OPTIONAL, Adding, Entry, look
from gamma_gui.engine.steam_look import Plan, apply
from gamma_gui.engine.web import CancelledError

_LINES = 8
_POLL = 0.1
# The only large files: two service packs of Windows 7, of which quartz needs one library each.
_LARGE_FILES = {
    "win7sp1/windows6.1-KB976932-X86.exe": 563_934_504,
    "win7sp1/windows6.1-KB976932-X64.exe": 947_070_088,
}

# The loaded and the total bytes of a running download, or nothing.
Loaded = tuple[int, int] | None


@dataclass
class Report:
    """What one run did."""

    # The last lines of the output of each component that failed.
    failed: dict[str, str] = field(default_factory=dict)
    stopped: bool = False
    # Why the run ended early, such as a start of the game. The components before it keep their result.
    error: SteamError | None = None


def _last_lines(file: IO[bytes]) -> str:
    file.seek(0)
    lines = [printable(line.strip()) for line in file.read().decode("utf-8", "replace").splitlines()]
    # The runtime of Steam prints a note about its container before each command.
    lines = [line for line in lines if line and not line.startswith("pressure-vessel-wrap")]

    # The number of the account is private.
    return re.sub(r"userdata/\d+", "userdata/…", "\n".join(lines[-_LINES:]))


def _cache() -> Path:
    """Return the cache of winetricks, from the same variables that it reads."""
    if folder := os.environ.get("W_CACHE"):
        return Path(folder)

    if folder := os.environ.get("WINETRICKS_DIR"):
        return Path(folder) / "cache"

    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "winetricks"


def _read_loaded() -> Loaded:
    """Return how much of the large files is there, while one of them is on its way."""
    loaded, runs = 0, False

    for name, total in _LARGE_FILES.items():
        path = _cache() / name

        try:
            size = path.stat().st_size
        except OSError:
            continue

        # aria2c can reserve the whole space at the start, so the size says nothing beside its file.
        if path.with_name(f"{path.name}.aria2").exists():
            return None

        runs = runs or 0 < size < total
        loaded += size

    return (loaded, sum(_LARGE_FILES.values())) if runs else None


class Installer:
    """Run protontricks for one component after the other."""

    def __init__(self, entry: Entry, *, patience: float = 10.0) -> None:
        """``patience`` is the time that a stopped tool gets to clean up."""
        self._entry = entry
        self._patience = patience
        self.cancelled = Event()

    def run(
        self,
        show: Callable[[str], None] = lambda _name: None,
        *,
        optional: bool = False,
        watch: Callable[[Loaded], None] = lambda _loaded: None,
    ) -> Report:
        """Install the missing components. ``optional`` asks for the optional one, also alone.

        ``watch`` gets the size of a large download again and again, and nothing when it ends.
        """
        present = self._entry.components
        names = [name for name in COMPONENTS if name not in present]

        if (names or optional) and OPTIONAL not in present:
            names.append(OPTIONAL)

        report = Report()

        if not names:
            return report

        if shutil.which("protontricks") is None:
            raise SteamError("the program {} is missing", "protontricks")

        self._require_closed()

        with tempfile.TemporaryFile() as output:
            # This does nothing in the prefix, so a failure concerns each component.
            if self._call(output, "-c", "true", str(self._entry.number)) and not self.cancelled.is_set():
                raise SteamError("protontricks cannot use the entry of Steam: {}", _last_lines(output))

        for name in names:
            if self.cancelled.is_set():
                break

            try:
                self._require_closed()
            except SteamError as error:
                report.error = error
                break

            show(name)

            with tempfile.TemporaryFile() as output:
                # The file of vcrun2022 changes under its address, so only here a changed hash is fine.
                # Without -q, winetricks asks about a changed hash, gets no answer and stops.
                quiet = ["-q"] if name == "vcrun2022" else []
                look_at = (lambda: watch(_read_loaded())) if name == "quartz" else None
                self._call(output, str(self._entry.number), *quiet, name, watch=look_at)
                watch(None)

                if name not in self._entry.components and not self.cancelled.is_set():
                    report.failed[name] = _last_lines(output)

        report.stopped = self.cancelled.is_set()

        return report

    def _require_closed(self) -> None:
        programs = running_programs()

        if programs.game or programs.organizer:
            raise SteamError("close the game and Mod Organizer 2 first")

    def _start(self, output: IO[bytes] | int, *arguments: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen(
            # A program that a script starts can ignore SIGINT, and its children would too.
            ["env", "--default-signal=INT", "protontricks", *arguments],
            env={**os.environ, "STEAM_DIR": str(self._entry.root)},
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def _call(self, output: IO[bytes], *arguments: str, watch: Callable[[], None] | None = None) -> int:
        tool = self._start(output, *arguments)

        while True:
            try:
                return tool.wait(_POLL)
            except subprocess.TimeoutExpired:
                if self.cancelled.is_set():
                    self._stop(tool)
                elif watch:
                    watch()

    def _stop(self, tool: subprocess.Popen[bytes]) -> None:
        os.killpg(tool.pid, signal.SIGINT)

        with contextlib.suppress(subprocess.TimeoutExpired):
            tool.wait(self._patience)

        self._wait_for_end()

        # A part of the group can stay after its first program.
        self._kill(tool)
        programs = running_programs()

        if self._is_used() and not (programs.game or programs.organizer):
            tool = self._start(
                subprocess.DEVNULL,
                "--no-background-wineserver",
                "-c",
                "wineserver -k",
                str(self._entry.number),
            )

            with contextlib.suppress(subprocess.TimeoutExpired):
                tool.wait(self._patience * 3)

            self._kill(tool)

    def _kill(self, tool: subprocess.Popen[bytes]) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(tool.pid, signal.SIGKILL)

        tool.wait()

    def _wait_for_end(self) -> None:
        end = time.monotonic() + self._patience

        while self._is_used() and time.monotonic() < end:
            time.sleep(_POLL)

    def _is_used(self) -> bool:
        """Whether a process still has this prefix."""
        mark = os.fsencode(self._entry.prefix)

        for file in Path("/proc").glob("[0-9]*/environ"):
            try:
                if mark in file.read_bytes():
                    return True
            except OSError:
                # The process ended, or belongs to another user.
                continue

        return False


class SteamWork:
    """One step for Steam in the background. A window can look at its state at any time."""

    def __init__(self, install: Install) -> None:
        """Prepare the steps of an install."""
        self.install = install
        # What runs now: "add", "look", "launch", the name of a component, or nothing.
        self.step = ""
        self.report: Report | None = None
        self.loaded: Loaded = None
        self.error: Exception | None = None
        # The folder with the old files after a change of the entry, and whether it changed the launch options.
        self.backup: Path | None = None
        self.changed_options = False
        # Whether Steam did not add the entry in time.
        self.by_hand = False
        self._cancelled = Event()

    def _run(self, step: str, action: Callable[[], None]) -> None:
        if self.step:
            return

        self.step, self.report, self.error, self.backup = step, None, None, None
        self._cancelled = Event()

        def work() -> None:
            try:
                action()
            except CancelledError:
                # The user knows.
                pass
            except Exception as error:
                # Any failure must reach the window.
                self.error = error

            self.step = ""

        Thread(target=work, daemon=True).start()

    def add(self) -> None:
        """Ask Steam for the entry."""

        def action() -> None:
            setup = look(self.install)

            if setup.root is None:
                raise SteamError("Steam is not installed")

            self.by_hand = False
            adding = Adding(self.install, setup.root, stopped=self._cancelled.is_set)
            self.by_hand = adding.run() is None and not self._cancelled.is_set()

        self._run("add", action)

    def install_components(self, *, optional: bool = False) -> None:
        """Install the missing components."""

        def show(name: str) -> None:
            self.step = name

        def watch(loaded: Loaded) -> None:
            self.loaded = loaded

        def action() -> None:
            setup = look(self.install)

            if setup.entry is None or not setup.has_prefix:
                raise SteamError("start Mod Organizer 2 in Steam one time first")

            installer = Installer(setup.entry)
            installer.cancelled = self._cancelled
            self.report = installer.run(show, optional=optional, watch=watch)
            self.error = self.report.error

        self._run("components", action)

    def apply_look(self, plan: Plan) -> None:
        """Wait for the end of Steam, then write the look or the launch options."""

        def action() -> None:
            backup = apply(plan, self._cancelled)
            self.changed_options = plan.options is not None
            self.backup = backup

        self._run("look" if plan.options is None else "launch", action)

    def cancel(self) -> None:
        """Stop the step."""
        self._cancelled.set()
