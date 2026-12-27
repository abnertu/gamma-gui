"""One update or install in the background, with a state that a window can show at any time."""

import time
from collections import deque
from collections.abc import Callable, Iterable
from enum import Enum
from pathlib import Path
from threading import Thread

from gamma_gui.core.errors import AppError
from gamma_gui.core.install import Install
from gamma_gui.engine.apply import Result, Update, pending
from gamma_gui.engine.changes import Plan
from gamma_gui.engine.check import Check
from gamma_gui.engine.download import Cache, download_folder
from gamma_gui.engine.install import NewInstall
from gamma_gui.engine.journal import Journal
from gamma_gui.engine.verify import Comparer
from gamma_gui.engine.web import CancelledError

# The speed is the mean of these seconds.
_WINDOW = 4.0


class Phase(Enum):
    """What the user can do now."""

    IDLE = "idle"
    WORKING = "working"
    # A check is complete, and the user decides.
    FOUND = "found"
    # The last update stopped, and only its end is possible.
    UNFINISHED = "unfinished"
    DONE = "done"


class Speed:
    """The bytes per second of the last moments."""

    def __init__(self) -> None:
        self._points: deque[tuple[float, int]] = deque()

    def add(self, done: int, moment: float) -> None:
        """Note how many bytes are there."""
        self._points.append((moment, done))

        while moment - self._points[0][0] > _WINDOW:
            self._points.popleft()

    @property
    def value(self) -> float:
        """The bytes per second, or 0 if it is not known yet."""
        (start, first), (end, last) = self._points[0], self._points[-1]

        return (last - first) / (end - start) if end > start else 0.0


class Work:
    """Run one step at a time in a thread. ``changed`` gets a call from that thread after each step."""

    def __init__(
        self,
        install: Install,
        make_cache: Callable[[], Cache],
        changed: Callable[[], None],
        *,
        new: bool = False,
    ) -> None:
        """Prepare the work for an install. ``new`` means that its folders are empty."""
        self.install = install
        self.is_new = new
        self._make_cache = make_cache
        self.changed = changed
        self._cache: Cache | None = None
        self.check: Check | None = None
        self.plan: Plan | None = None
        self.result: Result | None = None
        self.error: Exception | None = None
        # The present step with its finished and total parts.
        self.progress: tuple[str, int, int] = ("compare", 0, 0)
        self.speed = Speed()
        # Whether the definition has a new version. A check knows this long before its end.
        self.new_version: bool | None = None
        # Whether the step writes to the game, so that a stop leaves an unfinished update.
        self.writes = False
        self.phase = self._resting_phase()

    @property
    def cache(self) -> Cache:
        """The downloads of the install."""
        if self._cache is None:
            self._cache = self._make_cache()

        return self._cache

    def _resting_phase(self) -> Phase:
        if self._is_pending():
            return Phase.UNFINISHED

        return Phase.IDLE if self.plan is None else Phase.FOUND

    def _is_pending(self) -> bool:
        return pending(Comparer(self.install, self.cache).identity) is not None

    def _show(self, step: str, done: int, total: int) -> None:
        if step != self.progress[0]:
            self.speed = Speed()

        self.speed.add(done, time.monotonic())
        self.progress = (step, done, total)

    @property
    def journal(self) -> Journal:
        """The steps since the last check, or since the start of an install."""
        return self.cache.client.journal

    def _start(self, step: Callable[[], Phase]) -> None:
        self.phase, self.error, self.writes = Phase.WORKING, None, False
        self.cache.client.cancelled.clear()

        def run() -> None:
            try:
                phase = step()
                self.journal.note("Finished")
            except Exception as error:
                # git and 7z can fail as a result of the stop. Any other failure must reach the window.
                stopped = isinstance(error, CancelledError) or self.cache.client.cancelled.is_set()
                self.error = None if stopped else error
                phase = self._resting_phase()
                self.journal.note(*(("Stopped",) if stopped else ("Stopped by an error: {}", error)))

            self.writes = False
            self.phase = phase
            self.changed()

        Thread(target=run, daemon=True).start()

    def cancel(self) -> None:
        """Stop at the next safe place."""
        self.cache.client.cancelled.set()

    def look(self, make_check: Callable[[Install, Cache], Check] = Check) -> None:
        """Look for an update."""

        def step() -> Phase:
            self.plan, self.result, self.new_version = None, None, None
            check = make_check(self.install, self.cache)
            check.compare(self._show)
            self.new_version = check.fetch(self._show)
            check.find_files(self._show)
            check.take_from(download_folder())
            self.check, self.plan = check, check.plan(preview=True)

            return Phase.FOUND

        self.journal.clear()
        self.journal.note("The check for updates starts")
        self._start(step)

    def update(self, skip: set[str], keep: set[str], started: Callable[[], None] = lambda: None) -> None:
        """Download the files, then apply the update if each mod has one."""

        def step() -> Phase:
            assert self.check

            return self._update(self.check, skip, keep, started)

        self.journal.note("The update starts")
        self._start(step)

    def _update(self, check: Check, skip: set[str], keep: set[str], started: Callable[[], None]) -> Phase:
        check.download(self._show)
        check.take_from(download_folder())

        if any(problem.folder not in skip for problem in check.blocked):
            self.plan = check.plan(keep=keep, preview=True)

            return Phase.FOUND

        plan = check.plan(skip, keep)
        self.writes = True
        # From here on, a stop leaves an unfinished update and no empty folders.
        self.is_new = False
        started()
        update = Update(check.comparer, self.cache.client, self._show)
        self.result = update.start(plan, check.installed.record.commits)
        self.plan = self.check = None

        return Phase.DONE

    def make(
        self, started: Callable[[], None], make_check: Callable[[Install, Cache], Check] = NewInstall
    ) -> None:
        """Install GAMMA into the empty folders."""

        def step() -> Phase:
            check = make_check(self.install, self.cache)
            check.compare(self._show)
            check.fetch(self._show)
            check.find_files(self._show)
            self.check = check

            return self._update(check, set(), set(), started)

        self.journal.clear()
        self.journal.note("The install starts")
        self._start(step)

    def finish(self, skip: Iterable[str] = ()) -> None:
        """Go on with an update that stopped, without some mods."""

        def step() -> Phase:
            self.writes = True
            comparer = Comparer(self.install, self.cache)
            self.result = Update(comparer, self.cache.client, self._show).finish(skip)
            self.plan = self.check = None

            return Phase.DONE

        self.journal.note("The rest of the update starts")
        self._start(step)

    def release(self, folder: str) -> None:
        """Take back the choice to keep a mod."""

        def step() -> Phase:
            assert self.check
            self.check.release([folder])
            self.plan = self.check.plan(preview=True)

            return Phase.FOUND

        self._start(step)

    def use_other(self, folder: str) -> None:
        """Take the file of a mod although it differs from the page."""

        def step() -> Phase:
            assert self.check
            self.check.use_other(folder)
            self.plan = self.check.plan(preview=True)

            return Phase.FOUND

        self._start(step)

    def take_file(self, folder: str, path: Path) -> None:
        """Copy the file that the user picked for a mod."""

        def step() -> Phase:
            if self.check is None:
                raise AppError("check for updates again")

            self.check.take_file(folder, path)
            self.plan = self.check.plan(preview=True)

            return Phase.FOUND

        self._start(step)
