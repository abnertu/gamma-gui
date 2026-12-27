"""What an update changes: the folders to build, the single files to write, and the merged personal files."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from gamma_gui.core.install import Install, InstallError, find_without_case
from gamma_gui.core.ltx import ConsoleFile, OptionsFile
from gamma_gui.engine.archive import list_archive
from gamma_gui.engine.download import Wanted
from gamma_gui.engine.layout import (
    ADDONS,
    ANOMALY_ARCHIVE,
    OPTIONS,
    PATCHES,
    STATES,
    Files,
    Layout,
    is_personal,
)
from gamma_gui.engine.merge import Merged, merge_mod_list, merge_values
from gamma_gui.engine.repos import DEFINITION, SETUP, Repo
from gamma_gui.engine.verify import USED_UP, Comparison, Difference

# Building several folders at the same time keeps all processors busy.
BUILDERS = 4
# The profile of Mod Organizer that a new install gets.
PROFILE = "G.A.M.M.A"


@dataclass
class Personal:
    """The merged personal files."""

    user: Merged | None = None
    options: Merged | None = None
    options_path: Path | None = None
    mod_list: str = ""
    mod_list_path: Path | None = None
    # Whether GAMMA ships another ReShade.ini now. The file of the user stays.
    other_reshade: bool = False


@dataclass
class Plan:
    """Everything that the apply step does."""

    layout: Layout
    # The present state of all files, compared with the new version.
    comparison: Comparison
    new: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    # The mods that the user skips. Their folders stay as they are.
    skipped: list[str] = field(default_factory=list)
    # The files of Anomaly and the loose files of mods to write, and those to remove.
    anomaly: Files = field(default_factory=dict)
    loose: Files = field(default_factory=dict)
    obsolete: list[str] = field(default_factory=list)
    # The files of the user that go to the backup, by their path below the folder of the mod or of Anomaly.
    own: dict[str, list[str]] = field(default_factory=dict)
    personal: Personal = field(default_factory=Personal)
    # The size of the download of each mod whose new file is not in the cache yet.
    waiting: dict[str, int] = field(default_factory=dict)
    # Whether the repositories have other commits than the install.
    other_version: bool = False
    # The address of each archive, for an update that has to load one again after a stop.
    files: dict[str, Wanted] = field(default_factory=dict)

    @property
    def folders(self) -> list[str]:
        """The mod folders to build."""
        return sorted([*self.new, *self.changed])

    @property
    def empty(self) -> bool:
        """Whether the install already equals the new version."""
        work = (self.new, self.changed, self.removed, self.anomaly, self.loose, self.obsolete)

        return not (self.other_version or any(work))

    def space(self, cache: Path) -> int:
        """Return the bytes that the apply step needs on the disk of the mods."""
        archives = {
            name
            for folder in self.folders
            if (name := self.layout.archives.get(folder)) and (cache / name).is_file()
        }
        sizes = sorted(sum(entry.size for entry in list_archive(cache / name)) for name in archives)
        files = (
            source.size for folder in self.folders for source in self.layout.mods.get(folder, {}).values()
        )

        # Some archives are unpacked beside their new folders at the same time.
        # A file that is not there yet has no known content. Most archives give less than three times their size.
        return sum(files) + sum(sizes[-BUILDERS:]) + 3 * sum(self.waiting.values())


def add_waiting(plan: Plan, install: Install, waiting: dict[str, int]) -> None:
    """Add the mods whose files are not there yet, for a plan that only informs."""
    plan.waiting = waiting

    for folder in sorted(waiting.keys() - set(plan.folders)):
        present = (install.gamma / "mods" / folder).is_dir()
        (plan.changed if present else plan.new).append(folder)

        if folder in plan.comparison.differences:
            plan.own[folder] = _own_files(install, plan.comparison, folder)


def make_plan(install: Install, layout: Layout, comparison: Comparison, removed: Iterable[str]) -> Plan:
    """Turn the differences to a version into the work of an update."""
    plan = Plan(layout, comparison, removed=sorted(removed))
    mods = install.gamma / "mods"
    present = {path.name for path in mods.iterdir() if path.is_dir()} if mods.is_dir() else set()

    for folder, files in layout.mods.items():
        if folder not in present:
            plan.new.append(folder)
        elif _needs_build(comparison, folder, files):
            plan.changed.append(folder)
            plan.own[folder] = _own_files(install, comparison, folder)

    _compare_files(install, plan)

    return plan


def _is_unclear(comparison: Comparison, place: str) -> bool:
    """Whether a content of GAMMA or of an archive is at a place where the installed version has no file.

    An older version can have left it, or the user copied it there from a mod in the cache.
    """
    return not comparison.record.files[place].shipped


def _own_files(install: Install, comparison: Comparison, folder: str) -> list[str]:
    """Return the files of a mod folder to back up. An empty path means that the folder itself is a link."""
    difference = comparison.differences.get(folder, Difference())
    unclear = [path for path in difference.old if _is_unclear(comparison, f"{folder}/{path}")]
    link = [""] if (install.gamma / "mods" / folder).is_symlink() else []

    return [*link, *difference.own, *unclear]


def _needs_build(comparison: Comparison, folder: str, files: Files) -> bool:
    difference = comparison.differences.get(folder)

    if difference is None:
        return False

    replaced = (_is_replaced(comparison, f"{folder}/{path}", files, path) for path in difference.own)

    return bool(difference.missing or difference.old) or any(replaced)


def _is_replaced(comparison: Comparison, place: str, files: Files, path: str) -> bool:
    """Whether GAMMA has a new content at the place of a file of the user."""
    source = next((files[name] for name in files if name.casefold() == path.casefold()), None)

    return source is not None and source.digest != comparison.record.files[place].shipped


def _compare_files(install: Install, plan: Plan) -> None:
    """Find the single files to write in Anomaly and directly in the folder mods."""
    for folder, files, target in (
        ("", plan.layout.anomaly, plan.anomaly),
        ("/", plan.layout.loose, plan.loose),
    ):
        base = install.anomaly if folder == "" else install.gamma / "mods"
        is_first = not find_without_case(base, "appdata/user.ltx")

        if (
            folder == ""
            and is_first
            and (marker := next((p for p in files if p.casefold() == USED_UP), None))
        ):
            # It comes before the file that ends this case, so that a stopped install gets it too.
            target[marker] = files[marker]

        # A comparison does not count a missing personal file, but a new install needs it.
        target |= {
            path: source
            for path, source in files.items()
            if is_personal(path) and not find_without_case(base, path)
        }
        difference = plan.comparison.differences.get(folder)

        if difference is None:
            continue

        by_name = {path.casefold(): path for path in files}
        own = [
            path for path in difference.own if _is_replaced(plan.comparison, f"{folder}/{path}", files, path)
        ]
        unclear = [path for path in difference.old if _is_unclear(plan.comparison, f"{folder}/{path}")]
        plan.own[folder] = own + [path for path in unclear if path.casefold() in by_name]
        # Without the archive of Anomaly, nobody knows whether a dropped patch hid a file of Anomaly.
        complete = any(source.holder == ANOMALY_ARCHIVE for source in files.values())

        for path in [*difference.missing, *difference.old, *own]:
            name = by_name.get(path.casefold())

            if name is not None:
                target[name] = files[name]
            elif folder == "" and complete and path not in unclear:
                plan.obsolete.append(path)


def _shipped(repos: dict[str, Repo], commits: dict[str, str], path: str) -> bytes | None:
    """Return a shipped file of a version. The definition wins over the older setup."""
    for name, place in ((DEFINITION, path), (SETUP, path.removeprefix("G.A.M.M.A/"))):
        if name in commits and Path(place).name in repos[name].files(commits[name], str(Path(place).parent)):
            return repos[name].read(commits[name], place)

    return None


def shipped_options(repo: Repo, commit: str | None) -> str | None:
    """Return the place of the options file below the addons of a version."""
    files = repo.files(commit, ADDONS) if commit else {}

    return next((path for path in files if path.casefold().endswith(f"/{OPTIONS}")), None)


def options_folder(install: Install) -> str | None:
    """Return the mod folder with the options file that the game reads."""
    try:
        return install.owner(install.axr_options) or None
    except InstallError, OSError:
        return None


def merge_personal(
    install: Install,
    repos: dict[str, Repo],
    before: dict[str, str],
    after: dict[str, str],
    removed: Iterable[str],
) -> Personal:
    """Merge the personal files. ``before`` is empty for a new install."""
    personal = Personal()
    path = install.anomaly / "appdata/user.ltx"
    old, new = (_shipped(repos, commits, f"{PATCHES}/appdata/user.ltx") for commits in (before, after))

    if path.is_file() and new is not None:
        personal.user = merge_values(
            ConsoleFile(path, old or b""), ConsoleFile.read(path), ConsoleFile(path, new)
        )

    ini = [_shipped(repos, commits, f"{PATCHES}/bin/ReShade.ini") for commits in (before, after)]
    personal.other_reshade = bool(before) and ini[0] != ini[1]
    repo = repos[DEFINITION]
    places = [shipped_options(repo, commits.get(DEFINITION)) for commits in (before, after)]
    personal.options_path = target = _present_options(install, places[0] or places[1])

    if target and places[1]:
        old = repo.read(before[DEFINITION], f"{ADDONS}/{places[0]}") if places[0] else b""
        new = repo.read(after[DEFINITION], f"{ADDONS}/{places[1]}")
        personal.options = merge_values(
            OptionsFile(target, old), OptionsFile.read(target), OptionsFile(target, new)
        )

    shipped = repo.text(after[DEFINITION], STATES)
    # A new install starts with the shipped list.
    base = repo.text(before[DEFINITION], STATES) if before else shipped
    personal.mod_list_path = mod_list = _mod_list(install)
    present = mod_list.read_bytes().decode("utf-8") if mod_list.is_file() else base
    personal.mod_list = merge_mod_list(base, present, shipped, removed)

    return personal


def _present_options(install: Install, shipped: str | None) -> Path | None:
    """Return the options file that the game reads, which can be in a renamed folder."""
    try:
        return install.axr_options
    except InstallError, OSError:
        path = install.gamma / "mods" / shipped if shipped else None

        return path if path and path.is_file() else None


def _mod_list(install: Install) -> Path:
    try:
        return install.mod_list
    except InstallError, OSError:
        # Mod Organizer makes its settings file at its first start.
        return install.gamma / "profiles" / PROFILE / "modlist.txt"
