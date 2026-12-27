"""Compare the files of an install with the version of GAMMA that it holds."""

import hashlib
import os
import re
import threading
import zlib
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from gamma_gui.core.backups import state_folder
from gamma_gui.core.identity import identify
from gamma_gui.core.install import Install
from gamma_gui.core.reshade import added_files
from gamma_gui.engine.archive import ArchiveFileError, list_archive
from gamma_gui.engine.definition import Mod, is_safe
from gamma_gui.engine.download import Cache
from gamma_gui.engine.layout import Files, Layout, Source, UnknownVersionError, build, is_personal
from gamma_gui.engine.moddb import ModDB
from gamma_gui.engine.record import Record, State
from gamma_gui.engine.repos import DEFINITION, REPOS, Repo
from gamma_gui.engine.web import CancelledError, Client

REVISION = ".Grok's Modpack Installer/revision.txt"
# The game and the user keep their own files beside these folders of Anomaly.
_CHECKED = ("bin", "db", "gamedata", "tools")
# Anomaly renames this file at its first start.
USED_UP = "appdata/user.ltx.update"
# Mod Organizer keeps its own notes in this file of each mod.
_MOD_FILE = "meta.ini"
_BLOCK = 1 << 20

Progress = Callable[[int, int], None]


@dataclass
class Difference:
    """The differences of one mod folder, or of the folder of Anomaly."""

    missing: list[str] = field(default_factory=list)
    # A file of GAMMA in another version.
    old: list[str] = field(default_factory=list)
    # A file that the user changed or added.
    own: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.missing or self.old or self.own)


@dataclass
class Comparison:
    """The result for an install, with the record that fits it."""

    layout: Layout
    record: Record
    # The differences by the name of the mod folder. Anomaly has the empty name.
    differences: dict[str, Difference]


def open_cache(install: Install, client: Client | None = None, *, browser: bool = False) -> Cache:
    """Return the downloads of an install. gamma-launcher makes this folder a link to its cache."""
    client = client or Client()
    moddb = ModDB(client, state_folder() / "moddb.json", browser=browser)

    return Cache((install.gamma / "downloads").resolve(), state_folder() / "downloads.json", client, moddb)


def _digests(path: Path, size: int, cancelled: threading.Event) -> tuple[int, str]:
    crc, sha = 0, hashlib.sha1(b"blob %d\0" % size, usedforsecurity=False)

    with path.open("rb") as file:
        while block := file.read(_BLOCK):
            if cancelled.is_set():
                raise CancelledError("the work was stopped")

            crc = zlib.crc32(block, crc)
            sha.update(block)

    return crc, sha.hexdigest()


def _same(source: Source, state: State) -> bool:
    if source.size != state.size:
        return False

    return source.key == state.sha if source.kind == "repo" else source.crc in (None, state.crc)


def installed_commits(install: Install, cache: Path, record: Record, identity: str) -> dict[str, str]:
    """Return the commits that the files of the install come from."""
    try:
        revision = (install.gamma / REVISION).read_text("utf-8", "replace").strip()
    except FileNotFoundError:
        raise UnknownVersionError("the folder of GAMMA does not name its version") from None

    repos = [Repo(name, cache) for name in REPOS]

    if (
        revision
        and revision == record.revision
        and all(repo.commit(record.commits[repo.name]) for repo in repos)
    ):
        return record.commits

    kept = {repo.name: commit for repo in repos if (commit := repo.kept(identity))}

    if revision and kept.get(DEFINITION) == revision and len(kept) == len(REPOS):
        # The record is gone, but the repositories still know the versions of this install.
        return kept

    # Only the definition has its version in the install. The launcher installs the others as the cache has them.
    commits = {repo.name: repo.commit() for repo in repos}
    commits[DEFINITION] = repos[0].commit(revision) if re.fullmatch(r"[0-9a-f]{40}", revision) else None
    found = {name: commit for name, commit in commits.items() if commit}

    if len(found) < len(REPOS):
        raise UnknownVersionError("the installed version of GAMMA is not known: {}", revision[:60])

    return found


def installed_archive(install: Install, cache: Cache, record: Record) -> Callable[[Mod], str | None]:
    """Return a function that names the file of the cache that a mod folder comes from."""

    def find(mod: Mod) -> str | None:
        names = [record.archives.get(mod.folder)]

        try:
            text = (install.gamma / "mods" / mod.folder / "meta.ini").read_text("utf-8", "replace")
            names += [
                line.removeprefix("installationFile=").strip()
                for line in text.splitlines()
                if line.startswith("installationFile=")
            ]
        except OSError:
            pass

        # The addons of GAMMA replace some of these files, and name a file that nobody else has.
        names.append(cache.known_name(mod))
        usable = (
            name
            for name in names
            if name and is_safe(name) and "/" not in name and (cache.folder / name).is_file()
        )

        return next(usable, None)

    return find


def _walk(folder: Path, *, follow: bool = False) -> Iterator[Path]:
    """Return the files and links below a folder. ``follow`` looks behind links to folders."""
    for place, folders, names in folder.walk(follow_symlinks=follow):
        if place != folder and place.is_symlink() and _is_loop(place, folder):
            folders.clear()
            continue

        for name in names:
            path = place / name

            # A link that leads to no file is still something that the user made.
            if path.is_file() or path.is_symlink():
                yield path


def _is_loop(link: Path, root: Path) -> bool:
    above = [parent for parent in link.parents if parent.is_relative_to(root)]

    return link.resolve() in {parent.resolve() for parent in above}


def _disk(install: Install) -> Iterator[tuple[str, str, Path]]:
    """Return each file that GAMMA can own: its folder in the layout, its path there, and the file."""
    mods = install.gamma / "mods"

    for folder in mods.iterdir() if mods.is_dir() else ():
        if folder.is_dir():
            for path in _walk(folder):
                yield folder.name, path.relative_to(folder).as_posix(), path
        else:
            yield "/", folder.name, folder

    for name in _CHECKED:
        # The files of GAMMA stay in their places here, also behind a link.
        for path in _walk(install.anomaly / name, follow=True):
            yield "", path.relative_to(install.anomaly).as_posix(), path

    # The game writes into this folder too, so only its own files directly in it can be ours.
    for path in (install.anomaly / "appdata").iterdir() if (install.anomaly / "appdata").is_dir() else ():
        if path.is_file():
            yield "", f"appdata/{path.name}", path


class Comparer:
    """Compare one install. Files that did not change since the record are not read again."""

    def __init__(self, install: Install, cache: Cache) -> None:
        self.install = install
        self.cache = cache
        self.folder = cache.folder
        self._cancelled = cache.client.cancelled
        # A comparison writes nothing into the game, also when the app does not know the install yet.
        self.identity = identify(install.anomaly, install.gamma, remember=False)

    def _state(self, path: Path, known: State | None) -> State:
        # What GAMMA has at this place does not depend on the content of the file.
        shipped = known.shipped if known else ""

        if not path.is_file():
            text = f"link {os.readlink(path)}"

            return State(0, path.lstat().st_ctime_ns, 0, text, ours=False, shipped=shipped)

        status = path.stat()

        if known and (known.size, known.time) == (status.st_size, status.st_ctime_ns):
            return known

        crc, sha = _digests(path, status.st_size, self._cancelled)

        return State(status.st_size, status.st_ctime_ns, crc, sha, ours=False, shipped=shipped)

    def _made_by_gamma(self, states: list[State]) -> None:
        """Mark each content that any version of a repository or an archive of the cache holds."""
        shas = {state.sha for state in states}
        known = {sha for name in REPOS for sha in Repo(name, self.folder).known(shas)} if shas else set()
        rest = [state for state in states if state.sha not in known]
        contents: set[tuple[int, int | None]] = set()

        if rest:
            files = [
                path for path in self.folder.iterdir() if path.is_file() and not path.name.startswith(".")
            ]

            def content(path: Path) -> set[tuple[int, int | None]]:
                try:
                    return {(entry.size, entry.crc) for entry in list_archive(path)}
                except ArchiveFileError:
                    return set()

            with ThreadPoolExecutor() as pool:
                contents = set().union(*pool.map(content, files))

        for state in states:
            state.ours = state.sha in known or (state.size, state.crc) in contents

    def run(
        self,
        layout: Layout,
        record: Record,
        progress: Progress = lambda _done, _total: None,
        *,
        installed: bool = False,
    ) -> Comparison:
        """Compare all files with a layout. ``installed`` means that the files come from this layout."""
        mine = added_files(self.install.anomaly, self.identity)
        found = [
            (folder, inner, path)
            for folder, inner, path in _disk(self.install)
            if not path.name.lower().endswith(".log") and path not in mine
        ]
        names = {id(path): f"{folder}/{inner}" for folder, inner, path in found}
        done = 0

        with ThreadPoolExecutor(8) as pool:
            states = []

            for state in pool.map(
                lambda item: self._state(item[2], record.files.get(names[id(item[2])])), found
            ):
                states.append(state)
                done += 1

                if done % 500 == 0 or done == len(found):
                    progress(done, len(found))

        expected: dict[str, Files] = {"": layout.anomaly, "/": layout.loose, **layout.mods}
        wanted = {
            folder: {path.casefold(): (path, source) for path, source in files.items()}
            for folder, files in expected.items()
        }
        differences: dict[str, Difference] = {}
        seen: dict[str, set[str]] = {folder: set() for folder in expected}
        unknown: list[tuple[str, str, State]] = []

        for (folder, inner, _), state in zip(found, states, strict=True):
            if folder not in wanted:
                # The user made this mod.
                continue

            path, source = wanted[folder].get(inner.casefold(), (inner, None))

            if installed:
                state.shipped = source.digest if source else ""

            seen[folder].add(inner.casefold())

            if state.is_link:
                differences.setdefault(folder, Difference()).own.append(inner)
            elif is_personal(path) or path == _MOD_FILE:
                state.ours = path == _MOD_FILE
            elif source is None and folder == "" and path.startswith("appdata/"):
                state.ours = False
            elif source is not None and _same(source, state):
                state.ours = True
            else:
                unknown.append((folder, inner, state))

        # The ReShade files of the app stay, also at a place where GAMMA has a file now.
        for own_file in mine:
            seen[""].add(own_file.relative_to(self.install.anomaly).as_posix().casefold())

        self._made_by_gamma([state for _, _, state in unknown])

        for folder, inner, state in unknown:
            difference = differences.setdefault(folder, Difference())
            (difference.old if state.ours else difference.own).append(inner)

        for folder, files in wanted.items():
            for key, (path, _) in files.items():
                skipped = is_personal(path) or key in (USED_UP, _MOD_FILE) or key.endswith(".log")

                if key not in seen[folder] and not skipped and not (folder == "" and self._exists(path)):
                    differences.setdefault(folder, Difference()).missing.append(path)

        places = {names[id(path)]: state for (_, _, path), state in zip(found, states, strict=True)}
        revision = layout.commits[DEFINITION]

        new_record = Record(revision, layout.commits, layout.archives, places, record.kept)

        return Comparison(layout, new_record, differences)

    def _exists(self, path: str) -> bool:
        # Files beside the checked folders of Anomaly, such as fsgame.ltx, belong to the user after the install.
        return "/" not in path and (self.install.anomaly / path).exists()

    def installed(self, progress: Progress = lambda _done, _total: None) -> Comparison:
        """Compare the install with the version that it names."""
        record = Record.load(self.identity)
        commits = installed_commits(self.install, self.folder, record, self.identity)

        if commits != record.commits:
            record = Record(files=record.files, kept=record.kept)

        layout = build(self.folder, commits, installed_archive(self.install, self.cache, record))

        return self.run(layout, record, progress, installed=True)
