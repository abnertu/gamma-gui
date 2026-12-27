"""The command ``steam``."""

import argparse
import re
import signal
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import Event

from gamma_gui.core.install import Install
from gamma_gui.core.ltx import printable, printable_lines
from gamma_gui.engine.components import Installer, Loaded
from gamma_gui.engine.launch import Launch, Size, choose_program, require_gamescope
from gamma_gui.engine.organizer import Organizer, windows_path
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import OPTIONAL, Adding, Setup, look
from gamma_gui.engine.steam_look import (
    PICTURES,
    Look,
    Plan,
    apply,
    default_look,
    prepare,
    prepare_options,
    read_present,
)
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
            "Steam did not add the entry. Select Add a Game > Add a Non-Steam Game in Steam, then "
            f"{printable(str(program))}",
            file=sys.stderr,
        )

        return 1

    print("Mod Organizer 2 is in the library of Steam")

    return 0


def _show_loaded() -> Callable[[Loaded], None]:
    """Return a function that shows the size of a download in one line of the terminal."""
    shown = ""

    def show(loaded: Loaded) -> None:
        nonlocal shown
        text = f"quartz: {loaded[0] / 1e6:.0f} of {loaded[1] / 1e6:.0f} MB" if loaded else ""

        if text != shown and sys.stderr.isatty():
            print(f"\r\033[K{text}", end="", flush=True, file=sys.stderr)

        shown = text

    return show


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
            lambda name: print(f"component: {name}", flush=True),
            optional=arguments.optional,
            watch=_show_loaded(),
        )

    for name, text in report.failed.items():
        note = " The game works without it" if name == OPTIONAL else ""
        print(printable_lines(f"failed: {name}.{note}\n{text}"), file=sys.stderr)

    if report.error:
        raise report.error

    if report.stopped:
        raise CancelledError("the work was stopped")

    return 1 if report.failed.keys() - {OPTIONAL} else 0


def _change_look(setup: Setup, arguments: argparse.Namespace) -> int:
    if setup.entry is None:
        raise SteamError("Mod Organizer 2 is not in the library of Steam any more")

    present = read_present(setup.entry)
    base = default_look(present) if arguments.defaults else Look()
    chosen = {part: path for part in PICTURES if (path := getattr(arguments, part)) is not None}
    wanted = Look(
        base.name if arguments.name is None else arguments.name,
        arguments.icon or base.icon,
        {**base.pictures, **chosen},
    )

    if wanted == Look() and not arguments.defaults:
        print(f"name: {printable(present.name)}")
        print(f"icon: {'found' if present.icon else 'missing'}")

        for part in PICTURES:
            print(f"{part}: {'found' if part in present.pictures else 'missing'}")

        return 0

    plan = prepare(setup.entry, wanted)

    if plan.keeps_name:
        print("the name stays, because this old entry would lose its prefix with another one")

    if plan.is_empty:
        print("nothing changes")
        return 0

    if plan.name is not None:
        print(f"name: {printable(present.name)} -> {printable(plan.name)}")

    for part in [*(["icon"] if plan.icon else []), *plan.pictures]:
        is_new = part not in present.pictures and not (part == "icon" and present.icon)
        print(f"{part}: {'new' if is_new else 'replaced'}")

    return _write(plan, arguments)


def _write(plan: Plan, arguments: argparse.Namespace) -> int:
    """Ask, wait for the end of Steam, and write."""
    if not arguments.yes and not agreed("Change this in Steam now?"):
        return 1

    def wait() -> None:
        if not sys.stdin.isatty():
            raise SteamError("exit Steam first")

        print("exit Steam now (Steam > Exit). The change comes after that", flush=True)

    cancelled = Event()

    with _on_interrupt(cancelled.set):
        backup = apply(plan, cancelled, wait)

    print(f"the change is there at the next start of Steam. Backup: {backup}")

    return 0


def parse_size(text: str) -> Size:
    """Read a size such as ``1920x1080``."""
    found = re.fullmatch(r"([1-9][0-9]{2,4})x([1-9][0-9]{2,4})", text)

    if found is None:
        raise argparse.ArgumentTypeError("write the size as 1920x1080")

    return int(found[1]), int(found[2])


def _change_launch(install: Install, setup: Setup, arguments: argparse.Namespace) -> int:
    if setup.entry is None:
        raise SteamError("Mod Organizer 2 is not in the library of Steam any more")

    old = setup.entry.options
    launch = Launch(old)
    has_switch = arguments.direct is not None or arguments.gamescope
    has_switch = has_switch or arguments.no_direct or arguments.no_gamescope

    if arguments.text is not None:
        if has_switch:
            raise ValueError("use --text without the other options")

        launch = Launch(arguments.text)
    elif not has_switch:
        print(f"launch options: {printable(old) or 'none'}")

        return 0

    # Without a name, a program that is on already stays.
    if arguments.direct or (arguments.direct is not None and not launch.program):
        launch = launch.with_program(choose_program(install, setup, arguments.direct))
    elif arguments.no_direct:
        launch = launch.with_program(None)

    if arguments.gamescope:
        require_gamescope()
        launch = launch.with_gamescope(arguments.gamescope)
    elif arguments.no_gamescope:
        launch = launch.without_gamescope()

    plan = prepare_options(setup.entry, launch.text)

    if plan.options is None:
        print("nothing changes")

        return 0

    print(f"launch options: {printable(old) or 'none'} -> {printable(plan.options) or 'none'}")

    return _write(plan, arguments)


def run(install: Install, arguments: argparse.Namespace) -> int:
    """Show or do the steps of Steam."""
    setup = look(install)

    match arguments.action:
        case "add":
            return _add(install, setup)
        case "components":
            return _install_components(setup, arguments)
        case "look":
            return _change_look(setup, arguments)
        case "launch":
            return _change_launch(install, setup, arguments)
        case _:
            _print_state(install, setup)

            return 0
