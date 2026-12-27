"""The command ``steam``."""

import argparse
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from gamma_gui.core.install import Install
from gamma_gui.core.ltx import printable
from gamma_gui.engine.components import Installer
from gamma_gui.engine.steam import OPTIONAL, Adding, Organizer, Setup, SteamError, look, windows_path
from gamma_gui.engine.web import CancelledError
from gamma_gui.update_cli import agreed


@contextmanager
def _on_interrupt(action: Callable[[], None]) -> Iterator[None]:
    """Let Ctrl+C end the tool first. The tool runs outside the group of the terminal."""
    before = signal.signal(signal.SIGINT, lambda _number, _frame: action())

    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


def _print_state(install: Install, setup: Setup) -> None:
    print(f"Steam: {'found' if setup.root else 'missing'}")

    for name in setup.missing_tools:
        print(f"missing program: {name}")

    print(f"entry in the library: {'found' if setup.entry else 'missing'}")

    if setup.entries > 1:
        print(f"entries for the same program: {setup.entries}. The app uses the one that you played")

    if setup.has_prefix:
        print(f"started with: {printable(setup.proton)}")
    else:
        print("started with: never started")

    print(f"missing components: {', '.join(setup.missing) or 'none'}")

    if not setup.has_optional:
        print(f"missing optional component: {OPTIONAL}")

    match setup.organizer:
        case Organizer.READY:
            print("Mod Organizer: ready")
        case Organizer.OTHER_FOLDER:
            print(f"Mod Organizer: uses another folder of the game: {printable(setup.other_folder)}")
        case Organizer.NEW:
            print("Mod Organizer: not set up")
            print(f"  instance: portable, {install.gamma.absolute()}")
            print(f"  folder of the game: {windows_path(install.anomaly)}")


def _add(install: Install, setup: Setup) -> int:
    if setup.root is None:
        raise SteamError("Steam is not installed")

    stopped = False

    def stop() -> None:
        nonlocal stopped
        stopped = True

    with _on_interrupt(stop):
        entry = Adding(install, setup.root, stopped=lambda: stopped).run()

    if stopped:
        raise CancelledError("the work was stopped")

    if entry is None:
        program = install.gamma.absolute() / "ModOrganizer.exe"
        print(
            f"Steam did not add the entry. Select Add a Game > Add a Non-Steam Game in Steam, then {program}",
            file=sys.stderr,
        )

        return 1

    print("Mod Organizer 2 is in the library of Steam")

    return 0


def _install_components(setup: Setup, arguments: argparse.Namespace) -> int:
    if setup.entry is None or not setup.has_prefix:
        raise SteamError("start Mod Organizer 2 in Steam one time first")

    if not setup.missing and (setup.has_optional or not arguments.optional):
        print("all components are there")
        return 0

    print(f"missing components: {', '.join(setup.missing) or OPTIONAL}")
    print("vcrun2022 can have another hash than winetricks knows, because Microsoft changes the file")

    if "quartz" in setup.missing:
        print("quartz opens two small windows. Confirm them")

    if not arguments.yes and not agreed("Install now?"):
        return 1

    installer = Installer(setup.entry)

    with _on_interrupt(installer.cancelled.set):
        report = installer.run(
            lambda name: print(f"component: {name}", flush=True), optional=arguments.optional
        )

    for name, text in report.failed.items():
        note = " The game works without it" if name == OPTIONAL else ""
        print(f"failed: {name}.{note}\n{text}", file=sys.stderr)

    if report.error:
        raise report.error

    if report.stopped:
        raise CancelledError("the work was stopped")

    return 1 if report.failed.keys() - {OPTIONAL} else 0


def run(install: Install, arguments: argparse.Namespace) -> int:
    """Show or do the steps of Steam."""
    setup = look(install)

    match arguments.action:
        case "add":
            return _add(install, setup)
        case "components":
            return _install_components(setup, arguments)
        case _:
            _print_state(install, setup)

            return 0
