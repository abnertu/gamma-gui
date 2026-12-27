"""Find out what an update changes. Nothing here writes into the folders of the game."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from gamma_gui.core.errors import AppError
from gamma_gui.core.install import Install
from gamma_gui.engine.changes import (
    Plan,
    add_waiting,
    make_plan,
    merge_personal,
    options_folder,
    shipped_options,
)
from gamma_gui.engine.definition import Mod, read_states
from gamma_gui.engine.download import Cache, OtherFileError, Wanted, WrongFileError
from gamma_gui.engine.layout import ADDONS, ANOMALY_ARCHIVE, STATES, Layout, build, read_mods
from gamma_gui.engine.repos import DEFINITION, REPOS, Repo
from gamma_gui.engine.space import require_space
from gamma_gui.engine.verify import Comparer, Comparison
from gamma_gui.engine.web import GoneError, WebError

# This file gets no new version, so the app knows its content.
ANOMALY = Wanted(
    "https://www.moddb.com/downloads/start/277404",
    "https://www.moddb.com/mods/stalker-anomaly/downloads/stalker-anomaly-153",
    ANOMALY_ARCHIVE,
    9742156148,
    "d6bce51a4e6d98f9610ef0aa967ba964",
)

Progress = Callable[[str, int, int], None]


class NotReadyError(AppError):
    """The update cannot start yet."""


@dataclass
class Problem:
    """A mod whose present file is not certain or not there."""

    folder: str
    # The page that the user can open.
    page: str
    reason: Exception
    # The file that the mod needs, if its page was readable.
    wanted: Wanted | None = None


class Check:
    """One look for an update, in steps that the user can follow."""

    def __init__(self, install: Install, cache: Cache, site: str = "https://github.com") -> None:
        """Use the repositories of ``site``."""
        self.install = install
        self.cache = cache
        self.repos = {name: Repo(name, cache.folder, site, cache.client.cancelled) for name in REPOS}
        self.comparer = Comparer(install, cache)
        self._note = cache.client.journal.note
        self.installed: Comparison
        self.commits: dict[str, str] = {}
        self.mods: list[Mod] = []
        self.wanted: dict[str, Wanted] = {}
        # The mods that keep their present file, because their page was not readable.
        self.unread: list[Problem] = []
        # The mods that the update cannot get.
        self.blocked: list[Problem] = []
        self.missing: list[tuple[Mod, Wanted]] = []
        # The files of a new install that belong to no mod.
        self.extra: list[tuple[Mod, Wanted]] = []

    def compare(self, progress: Progress) -> None:
        """Look at the installed files first. A later fetch can drop the versions that they come from."""
        self._note("Comparing the installed files with the downloads")
        self.installed = self.comparer.installed(lambda done, total: progress("compare", done, total))
        self.installed.record.save(self.comparer.identity)
        self._note(
            "Compared {} files. Folders with differences: {}",
            len(self.installed.record.files),
            len(self.installed.differences),
        )

        for name, commit in self.installed.record.commits.items():
            self.repos[name].keep(self.comparer.identity, commit)

    def fetch(self, progress: Progress) -> bool:
        """Load the present definition. Return whether it differs from the installed one."""
        for number, repo in enumerate(self.repos.values()):
            progress("repos", number, len(self.repos))
            self._note("Loading {} from GitHub", repo.name)
            repo.fetch()

        progress("repos", len(self.repos), len(self.repos))
        self.commits = {name: commit for name, repo in self.repos.items() if (commit := repo.commit())}
        self.mods = read_mods(self.repos[DEFINITION], self.commits[DEFINITION]).mods
        self._note("GAMMA has version {} with {} mods", self.commits[DEFINITION][:8], len(self.mods))

        return self.commits != self.installed.record.commits

    def _known_archive(self, mod: Mod) -> str | None:
        name = self.installed.layout.archives.get(mod.folder)

        return name if name and (self.cache.folder / name).is_file() else None

    def find_files(self, progress: Progress) -> None:
        """Ask the sites for the present file of each mod, and compare it with the cache."""
        self.wanted, self.unread, self.blocked, self.missing = {}, [], [], []
        problems = []
        self.cache.start_run()

        # A site can stop a check at any page, so the next check begins with the rest.
        for number, mod in enumerate(sorted(self.mods, key=self.cache.last_try)):
            progress("pages", number, len(self.mods))

            try:
                self.wanted[mod.folder] = present = self.cache.wanted(mod)
                self._note("Checked {}: {}", mod.folder, present.name)
            except WebError as error:
                self._note("Not checked: {}: {}", mod.folder, error)
                problems.append((mod, Problem(mod.folder, mod.info or mod.url, error)))

        progress("pages", len(self.mods), len(self.mods))
        names = [wanted.name for wanted in [*self.wanted.values(), *(wanted for _, wanted in self.extra)]]
        self.cache.hash_all(names, lambda done, total: progress("hashes", done, total or done))

        self.missing = [(mod, wanted) for mod, wanted in self.extra if not self.cache.has(wanted)]

        for mod in self.mods:
            if wanted := self.wanted.get(mod.folder):
                try:
                    if self.cache.has(wanted):
                        continue

                    if mod.host == "github" and wanted.md5 is None:
                        # Only the content of such a file tells whether it is new. These files are small.
                        self.cache.fetch(wanted)
                    else:
                        self.missing.append((mod, wanted))
                except (WebError, WrongFileError) as error:
                    problems.append((mod, Problem(mod.folder, wanted.page, error, wanted)))

        for mod, problem in problems:
            (self.unread if self._known_archive(mod) else self.blocked).append(problem)

        for mod, wanted in self.missing:
            self._note("New file for {}: {}", mod.folder, wanted.name)

    @property
    def download_size(self) -> int:
        """The bytes to download. A file of GitHub has no known size."""
        return sum({wanted.name: wanted.size or 0 for _, wanted in self.missing}.values())

    def download(self, progress: Progress) -> None:
        """Get the missing files. A file that fails does not stop the others."""
        done, total = 0, self.download_size
        require_space({self.cache.folder: total})
        waiting, self.missing = self.missing, []

        for mod, wanted in waiting:
            before = done

            def show(part: int, _: int | None, before: int = before) -> None:
                progress("download", before + part, max(total, before + part))

            try:
                # Two mods can come from one file.
                if not self.cache.has(wanted):
                    self.cache.fetch(wanted, show)
            except AppError as error:
                self.cache.client.check_cancelled()
                self._note("No file for {}: {}", mod.folder, error)
                problem = Problem(mod.folder, wanted.page, error, wanted)
                # The old file is good enough only if the site does not have the new one.
                (self.unread if self._usable_after(error, mod) else self.blocked).append(problem)

            done = before + (wanted.size or 0)

    def _usable_after(self, error: AppError, mod: Mod) -> bool:
        return isinstance(error, GoneError) and self._known_archive(mod) is not None

    def take_from(self, folder: Path) -> list[str]:
        """Copy the files that the user downloaded in the browser. Return the names of their mods."""
        found = self.cache.find(folder, [problem.wanted for problem in self.blocked if problem.wanted])

        for wanted, path in found.items():
            self.cache.adopt(path, wanted)

        done = [problem.folder for problem in self.blocked if problem.wanted in found]
        self.blocked = [problem for problem in self.blocked if problem.wanted not in found]

        return done

    def take_file(self, folder: str, path: Path) -> None:
        """Copy the file that the user picked for a mod."""
        problems, problem = self._find_problem(folder)
        mod = next(
            mod for mod, _ in [*((mod, None) for mod in self.mods), *self.extra] if mod.folder == folder
        )
        # Without a readable page, the user alone knows which file is right.
        wanted = problem.wanted or Wanted(mod.url, problem.page, path.name)

        try:
            self.cache.adopt(path, wanted)
        except OtherFileError as error:
            problems[problems.index(problem)] = replace(problem, reason=error)

            return

        self.wanted[folder] = wanted
        problems.remove(problem)

    def use_other(self, folder: str) -> None:
        """Take the file of a mod although it differs from the page."""
        problems, problem = self._find_problem(folder)
        assert problem.wanted
        self.cache.use_other(problem.wanted)
        self.wanted[folder] = problem.wanted
        problems.remove(problem)

    def _find_problem(self, folder: str) -> tuple[list[Problem], Problem]:
        problems = next(
            problems
            for problems in (self.blocked, self.unread)
            if any(problem.folder == folder for problem in problems)
        )

        return problems, next(problem for problem in problems if problem.folder == folder)

    def plan(self, skip: Iterable[str] = (), keep: Iterable[str] = (), *, preview: bool = False) -> Plan:
        """Compare the present files with the new version.

        ``skip`` names mods without a file. ``keep`` names removed mods that the user wants to have.
        A ``preview`` is also possible before the download. It leaves out the mods that nobody can get.
        """
        record = self.installed.record

        if not preview and set(keep) - set(record.kept):
            # The next check must not ask again.
            record.kept = sorted({*record.kept, *keep})
            record.save(self.comparer.identity)

        blocked = {problem.folder for problem in self.blocked}
        extra = {mod.folder for mod, _ in self.extra}
        skipped = blocked & set(skip) - extra
        waiting = {mod.folder: wanted.size or 0 for mod, wanted in self.missing}

        if preview:
            skipped = blocked
        elif waiting or blocked - skipped:
            raise NotReadyError(
                "these mods have no file yet: {}", ", ".join(sorted(blocked - skipped) or waiting)
            )

        old = {problem.folder for problem in self.unread} | waiting.keys()

        def archive_of(mod: Mod) -> str | None:
            wanted = self.wanted.get(mod.folder)

            return self._known_archive(mod) if mod.folder in old or wanted is None else wanted.name

        layout = build(self.cache.folder, self.commits, archive_of)

        for folder in skipped:
            layout.mods.pop(folder, None)

        comparison = self.comparer.run(layout, self.installed.record)
        removed = self._removed(layout, skipped | set(keep) | waiting.keys())
        plan = make_plan(self.install, layout, comparison, removed)
        plan.skipped = sorted(skipped)
        before = self.installed.record.commits
        plan.other_version = before != self.commits
        plan.personal = merge_personal(self.install, self.repos, before, self.commits, removed)
        plan.files = self._files(layout)
        add_waiting(plan, self.install, {name: size for name, size in waiting.items() if name not in extra})

        return plan

    @property
    def kept(self) -> list[str]:
        """The mods that the user kept after GAMMA dropped them."""
        mods = self.install.gamma / "mods"
        shipped = read_states(self.repos[DEFINITION].text(self.commits[DEFINITION], STATES))

        return [name for name in self.installed.record.kept if (mods / name).is_dir() and name not in shipped]

    def release(self, names: Iterable[str]) -> None:
        """Take back the choice to keep a mod. The next plan lists it as removed again."""
        record = self.installed.record

        if rest := set(names) & set(record.kept):
            record.kept = sorted(set(record.kept) - rest)
            record.save(self.comparer.identity)

    def _files(self, layout: Layout) -> dict[str, Wanted]:
        """Return the address, size and hash of each archive."""
        mods = {mod.folder: mod for mod in self.mods}
        found = {wanted.name: wanted for wanted in [ANOMALY, *(wanted for _, wanted in self.extra)]}

        for folder, name in layout.archives.items():
            wanted = self.wanted.get(folder)

            if wanted is None or wanted.name != name:
                wanted = Wanted(mods[folder].url, mods[folder].info or mods[folder].url, name)

            path = self.cache.folder / name

            if path.is_file():
                wanted = replace(wanted, size=path.stat().st_size, md5=self.cache.md5(name))

            found[name] = wanted

        return found

    def _removed(self, layout: Layout, keep: set[str]) -> list[str]:
        """Return the folders of the disk that GAMMA shipped before, and does not ship now."""
        mods = self.install.gamma / "mods"
        present = {path.name for path in mods.iterdir() if path.is_dir()} if mods.is_dir() else set()
        rest = present - layout.mods.keys() - keep - set(self.installed.record.kept)
        options = options_folder(self.install)

        if options and shipped_options(self.repos[DEFINITION], self.commits[DEFINITION]) is None:
            # Without a new place for the options of the user, their old folder has to stay.
            rest.discard(options)

        known = rest & self.installed.layout.mods.keys()

        if rest - known:
            known |= rest & self._shipped_before()

        return sorted(known)

    def _shipped_before(self) -> set[str]:
        repo = self.repos[DEFINITION]
        names = {
            name for text in repo.history(STATES) for name in read_states(text.decode("utf-8", "replace"))
        }

        return names | repo.past_folders(ADDONS)
