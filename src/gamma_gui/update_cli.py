"""The commands ``update`` and ``install``."""

import argparse
import signal
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from gamma_gui.config import Config
from gamma_gui.core.errors import AppError
from gamma_gui.core.install import Install
from gamma_gui.core.ltx import printable, printable_lines
from gamma_gui.engine.apply import LostFilesError, Result, Update, pending
from gamma_gui.engine.changes import Plan
from gamma_gui.engine.check import Check
from gamma_gui.engine.download import OtherFileError, download_folder
from gamma_gui.engine.install import NewInstall, new_cache
from gamma_gui.engine.moddb import ModDBStoppedError, TooManyRequestsError, clock_time
from gamma_gui.engine.space import by_disk, require_space
from gamma_gui.engine.verify import Comparer, open_cache
from gamma_gui.engine.web import CancelledError, Client

_STEPS = {
    "compare": "compared files",
    "repos": "repositories",
    "pages": "mods",
    "hashes": "checked downloads",
    "download": "MB",
    "organizer": "Mod Organizer",
    "build": "mod folders",
    "files": "single files",
}


def show_progress(step: str, done: int, total: int) -> None:
    if not sys.stderr.isatty():
        return

    size = 10**6 if step == "download" else 1
    end = "\n" if done == total else ""
    print(f"\r\033[K{_STEPS[step]}: {done // size} of {total // size}", end=end, file=sys.stderr)


@contextmanager
def _stop_on_interrupt(client: Client) -> Iterator[None]:
    """Let Ctrl+C end the work at the next safe place."""
    before = signal.signal(signal.SIGINT, lambda _number, _frame: client.cancelled.set())

    try:
        yield
    except AppError as error:
        # Ctrl+C also reaches git and 7z, and their failure is a result of it.
        if client.cancelled.is_set() and not isinstance(error, CancelledError):
            raise CancelledError("the work was stopped") from error

        raise
    finally:
        signal.signal(signal.SIGINT, before)


def agreed(question: str) -> bool:
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError, KeyboardInterrupt:
        print()

        return False


def _print_plan(check: Check, plan: Plan) -> None:
    groups = (
        ("new mod", plan.new),
        ("changed mod", plan.changed),
        ("removed mod, goes to the backup", plan.removed),
        ("file of Anomaly", list(plan.anomaly) if len(plan.anomaly) < 1000 else []),
        ("removed file of Anomaly", plan.obsolete),
        ("file that goes to the backup", _own(plan)),
    )

    for text, names in groups:
        for name in names:
            print(f"{text}: {printable(name)}")

    # The values are personal data, so only the keys appear.
    for merged in (plan.personal.user, plan.personal.options):
        for _, key in merged.changed if merged else ():
            print(f"new value of GAMMA: {printable(key)}")

        for _, key in merged.kept if merged else ():
            print(f"your value stays: {printable(key)}")

    _print_unread(check)

    if check.download_size:
        print(f"download: {check.download_size / 1e9:.1f} GB")

    needs = {
        check.install.gamma: plan.space(check.cache.folder),
        check.install.anomaly: sum(source.size for source in plan.anomaly.values()),
        check.cache.folder: check.download_size,
    }

    for path, size in by_disk(needs).items():
        print(f"space on the disk of {path}: about {size / 1e9:.1f} GB")


def _print_unread(check: Check) -> None:
    for problem in check.unread:
        print(f"not checked, the present file stays: {printable(problem.folder)}: {problem.reason}")
        print(f"  {problem.page}")

    limit = next((p.reason for p in check.unread if isinstance(p.reason, TooManyRequestsError)), None)

    if limit:
        when = f"after {clock_time(limit.until)}" if limit.until else "in some hours"
        print(f"the check of ModDB stopped early, because of too many requests. Try again {when}")
    elif any(isinstance(problem.reason, ModDBStoppedError) for problem in check.unread):
        print("the check of ModDB stopped early, because the site refused the app. Try again in some minutes")


def _take_files(check: Check, files: list[tuple[str, str]]) -> None:
    """Use the files that the user names, for the mods that need one."""
    for name, path in files:
        if any(problem.folder == name for problem in [*check.blocked, *check.unread]):
            check.take_file(name, Path(path))


def _own(plan: Plan) -> list[str]:
    return [
        "/".join(part for part in (folder or "Anomaly", path) if part not in ("", "/"))
        for folder, paths in plan.own.items()
        for path in paths
    ]


def _print_blocked(check: Check, skip: list[str]) -> bool:
    """Name each mod that the app cannot get. Return whether there is one."""
    blocked = [problem for problem in check.blocked if problem.folder not in skip]

    for problem in blocked:
        print(printable_lines(f"no file: {problem.folder}: {problem.reason}"), file=sys.stderr)
        print(f"  {printable(problem.page)}", file=sys.stderr)

        if isinstance(problem.reason, OtherFileError):
            print("  to use this file anyway: --use-other NAME", file=sys.stderr)

        if problem.wanted is None:
            # Without the page, the app cannot know which file is right.
            print("  the app cannot recognize this file. Name it with --file NAME PATH", file=sys.stderr)

    if blocked:
        print(
            f"Download these files in the browser to {printable(str(download_folder()))} and run the command again, "
            "or leave a mod out with --skip NAME",
            file=sys.stderr,
        )

    return bool(blocked)


def _print_result(result: Result) -> None:
    print(f"version: {result.revision[:8]}")

    for folder in result.backups:
        print(f"backup: {folder}")

    if result.backups:
        print(f"size of the backup: {result.size / 1e9:.1f} GB")

    if result.other_reshade:
        print("GAMMA has a new ReShade.ini. Yours stays")


def _get_files(check: Check, client: Client, arguments: argparse.Namespace) -> bool:
    """Download all files. Return whether the update can start."""
    with _stop_on_interrupt(client):
        check.download(show_progress)
        _take_files(check, arguments.file)
        check.take_from(download_folder())

        for problem in [*check.blocked, *check.unread]:
            if problem.folder in arguments.use_other and isinstance(problem.reason, OtherFileError):
                check.use_other(problem.folder)

    return not _print_blocked(check, arguments.skip)


def _browser() -> bool:
    return Config.load().moddb_downloads == "browser"


def _finish(install: Install, client: Client, skip: list[str]) -> int:
    print("the last update did not finish. It goes on now")

    with _stop_on_interrupt(client):
        cache = open_cache(install, client, browser=_browser())

        try:
            _print_result(Update(Comparer(install, cache), client, show_progress).finish(skip))
        except LostFilesError as error:
            for folder in error.folders:
                print(f"no file: {printable(folder)}. To go on without it: --skip NAME", file=sys.stderr)

            raise

    return 0


def update(install: Install, arguments: argparse.Namespace) -> int:
    """Look for an update, and apply it after a question."""
    client = Client()
    cache = open_cache(install, client, browser=_browser())
    check = Check(install, cache)

    if pending(check.comparer.identity):
        if arguments.check:
            print("the last update did not finish. Run gamma-gui update to finish it")
            return 1

        return _finish(install, client, arguments.skip)

    with _stop_on_interrupt(client):
        check.compare(show_progress)
        is_new = check.fetch(show_progress)
        print(f"installed version: {check.installed.record.revision[:8]}")
        print(
            "GAMMA has a new version" if is_new else "GAMMA has no new version. Mods can still have new files"
        )
        check.find_files(show_progress)
        check.take_from(download_folder())
        # A named file can be the only thing that is new.
        _take_files(check, arguments.file)
        check.release(arguments.no_keep)
        plan = check.plan(keep=arguments.keep, preview=True)

    for name in check.kept:
        print(f"you keep a mod that GAMMA dropped: {printable(name)}. To let it go: --no-keep NAME")

    if plan.empty and not check.blocked:
        _print_unread(check)
        print("everything is up to date")

        return 0

    _print_plan(check, plan)

    if arguments.check:
        _print_blocked(check, arguments.skip)
        return 0

    if not arguments.yes and not agreed("Update now?"):
        return 1

    if not _get_files(check, client, arguments):
        return 1

    with _stop_on_interrupt(client):
        plan = check.plan(arguments.skip, arguments.keep)

        if plan.empty:
            print("everything is up to date")
        else:
            _print_result(
                Update(check.comparer, client, show_progress).start(plan, check.installed.record.commits)
            )

    return 0


def install(target: Install, arguments: argparse.Namespace) -> int:
    """Install GAMMA into two empty folders after a question."""
    client = Client()
    folder: Path = arguments.cache or target.gamma.parent / "gamma-launcher-cache"
    check = NewInstall(target, new_cache(folder, client, browser=_browser()))

    if pending(check.comparer.identity):
        result = _finish(target, client, arguments.skip)
        _finish_install(target)

        return result

    check.compare(show_progress)

    for path, size in by_disk(check.needs()).items():
        print(f"space on the disk of {path}: about {size / 1e9:.0f} GB")

    require_space(check.needs())

    if not arguments.yes and not agreed("Install now?"):
        return 1

    with _stop_on_interrupt(client):
        check.fetch(show_progress)
        check.find_files(show_progress)

    if not _get_files(check, client, arguments):
        return 1

    with _stop_on_interrupt(client):
        _print_result(Update(check.comparer, client, show_progress).start(check.plan(arguments.skip), {}))

    _finish_install(target)

    return 0


def _finish_install(target: Install) -> None:
    config = Config.load()

    if not (config.anomaly or config.gamma):
        config.anomaly, config.gamma = str(target.anomaly.resolve()), str(target.gamma.resolve())
        config.save()

    print("next: gamma-gui steam status")
