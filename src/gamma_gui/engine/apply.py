"""Write an update into the folders of the game.

The job file exists from before the first change until after the last one. A stopped update makes its plan
again from the disk, so it needs no list of finished steps. Each folder and file changes with a rename.

The steps of a new install and the content of ``settings.txt`` come from ``launcher/commands/install.py`` of
gamma-launcher 3.1 by Mord3rca (GPL-3.0-only).
"""

import fcntl
import json
import os
import shutil
import threading
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import running_programs
from gamma_gui.core.install import Install, InstallError, find_without_case
from gamma_gui.core.ltx import ConsoleFile, OptionsFile
from gamma_gui.core.pending import job_path, lock_path
from gamma_gui.core.save import replace_file, sync
from gamma_gui.core.settings import Settings
from gamma_gui.engine.archive import ArchiveFileError, extract
from gamma_gui.engine.changes import (
    BUILDERS,
    PROFILE,
    Personal,
    Plan,
    make_plan,
    merge_personal,
    options_folder,
    shipped_options,
)
from gamma_gui.engine.download import Wanted, download_folder
from gamma_gui.engine.layout import OPTIONS, Files, build
from gamma_gui.engine.organizer import VERSION, first_settings
from gamma_gui.engine.record import Record
from gamma_gui.engine.repos import DEFINITION, REPOS, SETUP, Blob, Repo
from gamma_gui.engine.space import require_space
from gamma_gui.engine.verify import REVISION, Comparer
from gamma_gui.engine.web import Client

STAGING = ".gamma-gui-update"
BACKUP = "gamma-gui-backup"
ORGANIZER_ARCHIVE = f"modorganizer-Mod.Organizer-{VERSION}.7z"
_COPY = ".Grok's Modpack Installer"

Progress = Callable[[str, int, int], None]


class ProgramRunningError(AppError):
    """The game or Mod Organizer runs, and both read and write the same files."""


class ApplyError(AppError):
    """The update cannot start or go on."""


class LostFilesError(ApplyError):
    """Files left the cache after the check, and the app cannot load them again."""

    def __init__(self, names: list[str], folders: list[str]) -> None:
        super().__init__("the cache does not hold these files any more: {}", ", ".join(names))
        # The mods that the user can skip instead.
        self.folders = folders


@dataclass
class Job:
    """What a stopped update needs to go on."""

    commits: dict[str, str]
    # The commits of the version before. A new install has none.
    before: dict[str, str]
    archives: dict[str, str]
    removed: list[str]
    skipped: list[str]
    # The name of the backup folder.
    date: str
    # Whether the update also writes the first personal files.
    first: bool = False
    # The new folders that are in place.
    done: list[str] = field(default_factory=list)
    # The archives that the update reads, with the values of ``Wanted``.
    files: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class Result:
    """What the update did."""

    revision: str
    # The backup folders that exist, and the bytes of their files.
    backups: list[Path] = field(default_factory=list)
    size: int = 0
    other_reshade: bool = False


def pending(identity: str) -> Job | None:
    """Return the update that did not finish, or None."""
    try:
        return Job(**json.loads(job_path(identity).read_bytes()))
    except FileNotFoundError:
        return None


def _require_closed() -> None:
    programs = running_programs()

    if programs.game:
        raise ProgramRunningError("close the game first")

    if programs.organizer:
        raise ProgramRunningError("close Mod Organizer 2 first")


class Update:
    """One update of an install, or the rest of a stopped one."""

    def __init__(self, comparer: Comparer, client: Client, progress: Progress) -> None:
        self._comparer = comparer
        self._install: Install = comparer.install
        self._cache = comparer.folder
        self._client = client
        self._progress = progress
        self._note = client.journal.note
        self._mods = self._install.gamma / "mods"
        self._repos = {name: Repo(name, self._cache) for name in REPOS}
        self._job: Job
        self._failed = threading.Event()

    # The start and the end.

    def start(self, plan: Plan, before: dict[str, str]) -> Result:
        """Apply a plan. ``before`` holds the installed commits, and is empty for a new install."""
        with self._alone():
            if job_path(self._comparer.identity).exists():
                raise ApplyError("an update of GAMMA is not complete. Finish it first")

            _require_closed()
            self._require_place(plan)
            files = self._used_files(plan)

            if lost := [name for name in files if not (self._cache / name).is_file()]:
                raise LostFilesError(lost, self._users(plan.layout.archives, lost))

            if not before:
                self._link_downloads()

            self._job = Job(
                plan.layout.commits,
                before,
                plan.layout.archives,
                plan.removed,
                plan.skipped,
                datetime.now().strftime("%Y-%m-%d_%H-%M-%S"),
                first=not before,
                files=files,
            )
            self._save_job()

            return self._run(plan)

    def _save_job(self) -> None:
        replace_file(job_path(self._comparer.identity), json.dumps(asdict(self._job)).encode())

    @staticmethod
    def _used_files(plan: Plan) -> dict[str, dict[str, Any]]:
        parts = [plan.anomaly, *(plan.layout.mods[folder] for folder in plan.folders)]
        names = {source.holder for part in parts for source in part.values() if source.kind == "archive"}
        names |= {name for name in plan.files if name == ORGANIZER_ARCHIVE}
        # A mod whose archive is gone has no source that names it.
        names |= {
            name
            for folder in plan.layout.missing
            if folder in plan.folders and (name := plan.layout.archives.get(folder))
        }

        return {name: asdict(plan.files[name]) for name in sorted(names)}

    @staticmethod
    def _users(archives: dict[str, str], names: Iterable[str]) -> list[str]:
        wanted = set(names)

        return [folder for folder, name in archives.items() if name in wanted]

    def _restore_archives(self) -> None:
        """Load the files again that left the cache since the start of the update."""
        cache, lost = self._comparer.cache, []
        ready = {*self._job.skipped, *self._job.done}

        for name, values in self._job.files.items():
            users = self._users(self._job.archives, [name])

            if (self._cache / name).is_file() or (users and set(users) <= ready):
                continue

            if name == ORGANIZER_ARCHIVE and (self._install.gamma / "ModOrganizer.exe").exists():
                continue

            wanted = Wanted(**values)

            try:
                if found := cache.find(download_folder(), [wanted]):
                    cache.adopt(found[wanted], wanted)
                else:
                    cache.fetch(wanted, lambda done, total: self._progress("download", done, total or done))
            except AppError:
                self._client.check_cancelled()
                lost.append(name)

        if lost:
            raise LostFilesError(lost, self._users(self._job.archives, lost))

    def finish(self, skip: Iterable[str] = ()) -> Result:
        """Go on with a stopped update. ``skip`` names mods whose file nobody can load again."""
        with self._alone():
            job = pending(self._comparer.identity)

            if job is None:
                raise ApplyError("no update waits for its end")

            _require_closed()
            self._job = job

            if new := set(skip) - set(job.skipped):
                job.skipped = sorted({*job.skipped, *new})
                self._save_job()

            self._restore_archives()
            self._restore_swaps()

            return self._run(self._plan_again())

    @contextmanager
    def _alone(self) -> Iterator[None]:
        path = lock_path(self._comparer.identity)
        path.parent.mkdir(parents=True, exist_ok=True)

        with path.open("w") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ApplyError("another window or command updates this install") from None

            yield

    def _require_place(self, plan: Plan) -> None:
        gamma = self._install.gamma

        if self._mods.exists() and (
            self._mods.is_symlink() or self._mods.stat().st_dev != gamma.stat().st_dev
        ):
            raise ApplyError("the folder mods must be a plain folder on the disk of GAMMA: {}", self._mods)

        require_space(
            {
                gamma: plan.space(self._cache),
                self._install.anomaly: sum(source.size for source in plan.anomaly.values()),
            }
        )

    def _plan_again(self) -> Plan:
        archives = self._job.archives
        layout = build(self._cache, self._job.commits, lambda mod: archives.get(mod.folder))

        # Without its archive, a finished folder stays as it is. The next check looks at it again.
        for folder in {*self._job.skipped, *(set(self._job.done) & set(layout.missing))}:
            layout.mods.pop(folder, None)

        comparison = self._comparer.run(layout, Record.load(self._comparer.identity))
        removed = [folder for folder in self._job.removed if (self._mods / folder).is_dir()]

        return make_plan(self._install, layout, comparison, removed)

    def _run(self, plan: Plan) -> Result:
        if self._job.first:
            self._write_organizer()

        # The archive of Anomaly takes minutes on one core, so its files get ready beside the mods.
        with ThreadPoolExecutor(1) as pool:
            ready = pool.submit(self._stage_files, self._install.anomaly, plan.anomaly)

            try:
                self._build_folders(plan)

                for folder in plan.removed:
                    self._step()
                    self._carry_options(folder)
                    self._move(self._mods / folder, self._backup(self._install.gamma) / "mods" / folder)
                    self._note("GAMMA does not use {} any more. It is in the backup", folder)

                self._stage_files(self._install.gamma, plan.loose)
                self._place_files(self._mods, plan.loose, plan.own.get("/", []), [])
                self._progress("files", 0, len(plan.anomaly))
                ready.result()
                self._place_files(self._install.anomaly, plan.anomaly, plan.own.get("", []), plan.obsolete)
            finally:
                # After a failure, nobody needs the other files.
                self._failed.set()

        self._write_copy()
        self._step()
        self._note("Merging the settings")
        personal = self._write_personal()

        return self._complete(plan, personal)

    def _complete(self, plan: Plan, personal: Personal) -> Result:
        """Read the new files again, then drop the job."""
        self._note("Reading the new files again")
        # The files must be on the disk before the record says so.
        os.sync()
        revision = self._job.commits[DEFINITION]
        path = self._install.gamma / REVISION
        path.parent.mkdir(parents=True, exist_ok=True)
        replace_file(path, f"{revision}\n".encode())
        old = plan.comparison.record
        comparison = self._comparer.run(
            plan.layout, old, lambda done, total: self._progress("compare", done, total), installed=True
        )
        built = set(plan.folders)
        wrong = [folder for folder, found in comparison.differences.items() if folder in built and found]

        if wrong:
            raise ApplyError("these folders are not complete. Finish the update again: {}", ", ".join(wrong))

        comparison.record.save(self._comparer.identity)

        for name, commit in self._job.commits.items():
            self._repos[name].keep(self._comparer.identity, commit)

        for base in (self._install.gamma, self._install.anomaly):
            shutil.rmtree(base / STAGING, ignore_errors=True)

        job_path(self._comparer.identity).unlink()
        folders = [self._backup(base) for base in (self._install.gamma, self._install.anomaly)]
        found = [folder for folder in dict.fromkeys(folders) if folder.is_dir()]
        size = sum(file.stat().st_size for folder in found for file in folder.rglob("*") if file.is_file())

        return Result(revision, found, size, personal.other_reshade)

    # Common parts.

    def _step(self) -> None:
        """Stop between two changes if the user wants it, or if a program came up."""
        self._client.check_cancelled()
        _require_closed()

    def _is_stopped(self) -> bool:
        return self._client.cancelled.is_set() or self._failed.is_set()

    def _backup(self, base: Path) -> Path:
        return base / BACKUP / self._job.date

    @staticmethod
    def _move(source: Path, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)

        # A folder of the same name is there if the user stopped an update and put the mod back.
        while target.exists():
            target = target.with_name(f"{target.name} again")

        source.rename(target)

    def _keep(self, base: Path, places: Iterable[str], target: Path) -> None:
        """Copy files of the user to the backup. The original stays until the swap."""
        for place in places:
            source = find_without_case(base, place)

            if source is None:
                continue

            copy = target / place
            self._note("Your file goes to the backup: {}", copy)
            copy.parent.mkdir(parents=True, exist_ok=True)

            if source.is_file():
                shutil.copy2(source, copy)
            elif source.is_symlink():
                # The link leads to a folder or to nothing.
                copy.unlink(missing_ok=True)
                copy.symlink_to(os.readlink(source))

    # The parts of a new install.

    def _link_downloads(self) -> None:
        """Let Mod Organizer, gamma-launcher and a later update find the cache."""
        for folder in (self._install.anomaly, self._install.gamma):
            folder.mkdir(parents=True, exist_ok=True)

        link = self._install.gamma / "downloads"

        if link.is_symlink():
            link.unlink()

        link.symlink_to(self._cache, target_is_directory=True)

    def _write_organizer(self) -> None:
        gamma = self._install.gamma
        program = gamma / "ModOrganizer.exe"

        if program.exists():
            return

        self._progress("organizer", 0, 1)
        self._note("Unpacking {}", ORGANIZER_ARCHIVE)
        unpacked = gamma / STAGING / "organizer"
        unpacked.mkdir(parents=True)
        extract(self._cache / ORGANIZER_ARCHIVE, unpacked, (), self._is_stopped)

        # The program comes last, so its presence means that all others are there.
        for path in sorted(unpacked.iterdir(), key=lambda path: path.name == program.name):
            if not (gamma / path.name).exists():
                path.rename(gamma / path.name)

        self._progress("organizer", 1, 1)

    # The mod folders.

    def _restore_swaps(self) -> None:
        """Put a folder back that a stop left between its two renames."""
        old = self._install.gamma / STAGING / "old"

        for folder in old.iterdir() if old.is_dir() else ():
            if not (self._mods / folder.name).exists():
                folder.rename(self._mods / folder.name)

        for base in (self._install.gamma, self._install.anomaly):
            shutil.rmtree(base / STAGING, ignore_errors=True)

    def _build_folders(self, plan: Plan) -> None:
        self._mods.mkdir(parents=True, exist_ok=True)
        staging = self._install.gamma / STAGING

        for name in ("new", "old", "unpacked"):
            (staging / name).mkdir(parents=True, exist_ok=True)

        folders = plan.folders
        # A builder can be ahead of the swaps, but not by much, because each new folder needs space.
        with ThreadPoolExecutor(BUILDERS) as pool:
            for start in range(0, len(folders), BUILDERS * 2):
                part = folders[start : start + BUILDERS * 2]
                works = [pool.submit(self._build, folder, plan.layout.mods[folder]) for folder in part]

                try:
                    for number, (folder, work) in enumerate(zip(part, works, strict=True), start):
                        self._progress("build", number, len(folders))
                        work.result()
                        self._step()
                        self._swap(folder, plan.own.get(folder, []))
                        self._job.done.append(folder)
                        self._save_job()
                        self._note("Built {}", folder)
                finally:
                    for work in works:
                        work.cancel()

        self._progress("build", len(folders), len(folders))

    def _build(self, folder: str, files: Files) -> None:
        self._client.check_cancelled()
        target = self._install.gamma / STAGING / "new" / folder
        self._write_sources(files, target, self._install.gamma / STAGING / "unpacked" / folder)
        self._client.check_cancelled()

    def _write_sources(self, files: Files, target: Path, unpacked: Path, *, whole: bool = True) -> None:
        """Write files from their sources. ``unpacked`` is a new folder on the same disk."""
        target.mkdir(parents=True, exist_ok=True)
        blobs: dict[str, list[tuple[str, Path]]] = {}
        entries: dict[str, dict[str, list[Path]]] = {}

        for folder in {(target / path).parent for path in files}:
            folder.mkdir(parents=True, exist_ok=True)

        for path, source in files.items():
            match source.kind:
                case "text":
                    (target / path).write_text(source.key, "utf-8", newline="")
                case "repo":
                    blobs.setdefault(source.holder, []).append((source.key, target / path))
                case "archive":
                    entries.setdefault(source.holder, {}).setdefault(source.key, []).append(target / path)

        for name, targets in blobs.items():
            self._repos[name].write(targets)

        for name, wanted in entries.items():
            unpacked.mkdir(parents=True)
            self._note("Unpacking {}", name)
            extract(self._cache / name, unpacked, () if whole else wanted, self._is_stopped)

            for entry, places in wanted.items():
                for place in places[1:]:
                    shutil.copyfile(unpacked / entry, place)

                try:
                    (unpacked / entry).rename(places[0])
                except FileNotFoundError:
                    raise ArchiveFileError("the archive is damaged: {}", name) from None

                places[0].chmod(0o644)

            shutil.rmtree(unpacked)

    def _swap(self, folder: str, own: list[str]) -> None:
        present, staging = self._mods / folder, self._install.gamma / STAGING
        new, old = staging / "new" / folder, staging / "old" / folder

        if present.exists() or present.is_symlink():
            backup = self._backup(self._install.gamma) / "mods"
            self._keep(present, [path for path in own if path], backup / folder)

            if present.is_symlink():
                link = backup / f"{folder} (link)"
                link.parent.mkdir(parents=True, exist_ok=True)
                link.unlink(missing_ok=True)
                link.symlink_to(os.readlink(present))

            options = find_without_case(present, OPTIONS)

            if options:
                # The merge at the end changes this file, and nothing before it.
                self._copy_options(options, new)

            present.rename(old)

        new.rename(present)
        shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def _copy_options(options: Path, folder: Path) -> None:
        target = find_without_case(folder, OPTIONS) or folder / OPTIONS
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(options, target)

    def _carry_options(self, folder: str) -> None:
        """Give the options of the user to the folder that ships them now, before the old one goes away."""
        if options_folder(self._install) != folder:
            return

        place = shipped_options(self._repos[DEFINITION], self._job.commits[DEFINITION])

        if place:
            self._copy_options(self._install.axr_options, self._mods / place.split("/")[0])

    # The single files.

    def _stage_files(self, root: Path, files: Files) -> None:
        """Write files into the staging folder of a disk, without a change of the game."""
        staging = root / STAGING / "files"
        shutil.rmtree(staging, ignore_errors=True)
        # The archive of Anomaly has 17 GB, so only the wanted files come out of it.
        self._write_sources(files, staging, root / STAGING / "unpacked-files", whole=False)

    def _place_files(self, base: Path, files: Files, own: list[str], obsolete: list[str]) -> None:
        self._step()
        self._progress("files", 0, len(files))
        backup = self._backup(self._install.gamma) / "mods" if base == self._mods else self._backup(base)
        self._keep(base, own, backup)
        staging = (self._install.gamma if base == self._mods else base) / STAGING / "files"

        if files:
            self._note("Writing {} files into {}", len(files), base)

        for number, path in enumerate(files, 1):
            target = find_without_case(base, path) or base / path
            target.parent.mkdir(parents=True, exist_ok=True)
            self._replace(staging / path, target)
            self._progress("files", number, len(files))

        for path in obsolete:
            if (present := find_without_case(base, path)) and present.is_file():
                # The comparison found that this is a file of GAMMA.
                present.unlink()

    @staticmethod
    def _replace(source: Path, target: Path) -> None:
        if source.stat().st_dev != target.parent.stat().st_dev:
            # The user linked this folder to another disk, and a rename works only on one disk.
            near = target.with_name(f"{target.name}{STAGING}")
            shutil.copy2(source, near)
            source = near

        source.replace(target)

    def _write_copy(self) -> None:
        """Bring the copy of the definition up to date. ReShade repairs and gamma-launcher read it."""
        folder = self._install.gamma / _COPY
        before, after = self._copy_files(self._job.before), self._copy_files(self._job.commits)
        work: dict[str, list[tuple[str, Path]]] = {}

        for path, (repo, blob) in after.items():
            target = folder / path
            same = (
                before.get(path) == (repo, blob) and target.is_file() and target.stat().st_size == blob.size
            )

            if not same:
                target.parent.mkdir(parents=True, exist_ok=True)
                work.setdefault(repo, []).append((blob.sha, target))

        for repo, targets in work.items():
            self._repos[repo].write(targets)

        for path in before.keys() - after.keys():
            (folder / path).unlink(missing_ok=True)

    def _copy_files(self, commits: dict[str, str]) -> dict[str, tuple[str, Blob]]:
        if not commits:
            return {}

        setup = self._repos[SETUP].files(commits[SETUP])
        definition = self._repos[DEFINITION].files(commits[DEFINITION])

        return {f"G.A.M.M.A/{path}": (SETUP, blob) for path, blob in setup.items()} | {
            path: (DEFINITION, blob) for path, blob in definition.items()
        }

    # The personal files.

    def _write_personal(self) -> Personal:
        job = self._job
        versions = (self._install, self._repos, job.before, job.commits, job.removed)
        listed = merge_personal(*versions)
        assert listed.mod_list_path
        self._write_mod_list(listed.mod_list_path, listed.mod_list)
        # The list decides which options file the game reads, so it comes first.
        personal = merge_personal(*versions)
        settings = None if job.first else self._settings()

        if job.first:
            self._write_first(personal)
        elif settings:
            if personal.user:
                settings.user = self._changed(ConsoleFile, settings.user.path, personal.user.data)

            if personal.options:
                settings.axr = self._changed(OptionsFile, settings.axr.path, personal.options.data)

            settings.save("update of GAMMA", updating=True)
        else:
            for merged, path in (
                (personal.user, self._install.anomaly / "appdata/user.ltx"),
                (personal.options, personal.options_path),
            ):
                if merged and path and merged.data != path.read_bytes():
                    replace_file(path, merged.data)

        return personal

    def _settings(self) -> Settings | None:
        try:
            return Settings.load(self._install)
        except InstallError, OSError:
            # Mod Organizer did not run yet, so the app has no history of this install.
            return None

    @staticmethod
    def _changed[File: (ConsoleFile, OptionsFile)](kind: type[File], path: Path, data: bytes) -> File:
        file = kind(path, data)
        # The save compares the disk with the content from before the merge.
        file.original = path.read_bytes()

        return file

    def _write_first(self, personal: Personal) -> None:
        path = self._install.anomaly / "appdata/user.ltx"

        if personal.user:
            file = ConsoleFile(path, personal.user.data)
            # Wine shows the game in a window without this mode. gamma-launcher sets it too.
            file.set("", "rs_screenmode", "borderless")
            replace_file(path, file.render())

        path = self._install.gamma / "ModOrganizer.ini"
        settings = first_settings(self._install, PROFILE)

        if settings and not path.exists():
            replace_file(path, settings)

    def _write_mod_list(self, path: Path, text: str) -> None:
        data = text.encode()

        if path.is_file():
            if path.read_bytes() == data:
                return

            name = datetime.now().strftime("modlist.txt.%Y_%m_%d_%H_%M_%S")
            shutil.copy2(path, path.with_name(name))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            settings = "[General]\r\nLocalSaves=false\r\nLocalSettings=true\r\nAutomaticArchiveInvalidation=false\r\n"
            replace_file(path.with_name("settings.txt"), settings.encode())

        replace_file(path, data)
        sync(path.parent)
