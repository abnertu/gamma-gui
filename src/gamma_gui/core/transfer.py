"""Export all settings of an install, and import them into this or another install."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

from gamma_gui.core.archive import Archive, read_archive, write_archive
from gamma_gui.core.catalog import Catalog, Skip
from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import GameRunningError, running_programs
from gamma_gui.core.install import Install
from gamma_gui.core.ltx import ConsoleFile, OptionsFile
from gamma_gui.core.names import next_name
from gamma_gui.core.presets import Change, Library, Preset, UnsavedChangesError, file_name, parse
from gamma_gui.core.reshade import PRESETS, Reshade
from gamma_gui.core.save import ChangedOnDiskError
from gamma_gui.core.settings import Key, Settings

# Sections of axr_options.ltx with the state of the game, and not with settings.
_STATE = {"temp", "modded_exes"}

# Values that depend on the screen, the graphics card or the sound card. A wrong one can stop the game.
# Each command stands beside the options that hold a copy of it.
DEVICES: dict[str, list[str]] = {
    "vid_mode": ["options:video/basic/resolution"],
    "vid_monitor": [],
    "rs_screenmode": ["options:video/basic/screen_mode"],
    "rs_refresh_60hz": [],
    "rs_v_sync": ["options:video/advanced/v_sync"],
    "renderer": ["options:video/basic/renderer"],
    "r3_use_dx10_1": [],
    "r4_hdr10_on": [],
    "r__supersample": ["options:video/advanced/ssample"],
    "snd_device": ["options:sound/general/sound_device"],
    "ssfx_upscaler": ["mcm:ssfx_module/upscalers/upscaler_mcm"],
    "ssfx_upscaler_resolution": ["mcm:ssfx_module/upscalers/resolution_mcm"],
    "ssfx_upscaler_automipmap": ["mcm:ssfx_module/upscalers/automipmap_mcm"],
    "ssfx_upscaler_sharp": ["mcm:ssfx_module/upscalers/sharpness_mcm"],
    "ssfx_dlss_preset": ["mcm:ssfx_module/upscalers/dlsspreset_mcm"],
}
_DEVICE_KEYS = {Key("user", command) for command in DEVICES} | {
    Key.parse(path) for paths in DEVICES.values() for path in paths
}


@dataclass
class ImportPlan:
    """What an import changes, and what it leaves out."""

    # A new value of None removes a key binding.
    changes: list[Change] = field(default_factory=list)
    # Console commands that this install does not have.
    unknown: list[Key] = field(default_factory=list)
    # Values of the screen and the devices that stay as they are.
    devices: list[Change] = field(default_factory=list)
    # Imported values that need the attention of the user.
    marked: dict[Key, Skip] = field(default_factory=dict)
    # New preset files, by file name.
    presets: dict[str, bytes] = field(default_factory=dict)
    # New ReShade files for the storage of the app, by their place in the folder bin.
    files: dict[str, bytes] = field(default_factory=dict)
    # Shaders and textures that this install has with other content.
    kept: list[str] = field(default_factory=list)
    # The ReShade preset that was active, under the name that it has here.
    reshade: str | None = None
    # Whether the preset needs the files of the app in the game.
    needs_files: bool = False

    @property
    def empty(self) -> bool:
        """Whether the install has all values and files already."""
        return not (self.changes or self.presets or self.files)


@dataclass(frozen=True)
class ImportResult:
    """What an import did."""

    saved: bool
    # Why the ReShade part did not finish. A second import can finish it.
    reshade_error: Exception | None = None


def _require_closed_game() -> None:
    if running_programs().game:
        raise GameRunningError


def export_settings(install: Install, target: Path, replace_target: bool = False) -> bool:
    """Write the export. Return False if shaders of the user in the game folder could not be told apart."""
    settings = Settings.load(install)
    reshade = Reshade(install)
    files, complete = reshade.user_files()
    folder = Library().folder
    presets = {path.name: path.read_bytes() for path in sorted(folder.glob("*.toml")) if path.is_file()}
    archive = Archive(
        settings.user.original,
        settings.axr.original,
        presets,
        files,
        reshade.selected,
        reshade.installed,
    )
    write_archive(archive, target, replace_target)

    return complete


class Import:
    """One export, together with the install that takes it."""

    def __init__(self, catalog: Catalog, path: Path) -> None:
        self._catalog = catalog
        self._archive = read_archive(path)

    def plan(self, devices: bool = False) -> ImportPlan:
        """Return what the import changes. This writes nothing."""
        settings = self._catalog.settings

        if settings.changes():
            raise UnsavedChangesError

        settings.reload()

        try:
            return self._stage(devices)
        finally:
            settings.reload()

    def apply(self, shown: ImportPlan, devices: bool = False, reshade: bool = True) -> ImportResult:
        """Do what the plan shows, or raise an error if the files changed since then."""
        _require_closed_game()

        if self.plan(devices) != shown:
            raise ChangedOnDiskError("another program changed {}", self._catalog.settings.install.anomaly)

        # The new files replace nothing, so a second import can finish after a stop here.
        library, pack = Library(), Reshade(self._catalog.settings.install)

        for name, data in shown.presets.items():
            library.store(name, data)

        for name, data in shown.files.items():
            pack.store(name, data)

        settings = self._catalog.settings

        try:
            self._stage(devices)
            saved = settings.save("import")
        except Exception:
            settings.reload()
            raise

        if not (reshade and shown.reshade):
            return ImportResult(saved)

        # The last part, because it can fail alone: ReShade can be missing here.
        try:
            if shown.needs_files:
                pack.add(shown.reshade)
            else:
                pack.select(shown.reshade)
        except (AppError, OSError) as error:
            return ImportResult(saved, error)

        return ImportResult(saved)

    def _stage(self, devices: bool) -> ImportPlan:
        plan = ImportPlan()
        settings = self._catalog.settings
        values = dict(self._values(plan))

        for key in _DEVICE_KEYS & values.keys() if not devices else ():
            value, present = values.pop(key), settings.get(key)

            if value != present:
                plan.devices.append(Change(key, present, value))

        plan.devices.sort(key=lambda change: str(change.key))
        settings.update(values)
        self._remove_bindings()

        for key, old, new in sorted(settings.changes(), key=lambda change: change[0].area == "user"):
            plan.changes.append(Change(key, old, new))

            if new is not None and (reason := self._catalog.objection(key, new)):
                plan.marked[key] = reason

        self._plan_presets(plan)
        self._plan_reshade(plan)

        return plan

    def _values(self, plan: ImportPlan) -> Iterator[tuple[Key, str]]:
        """Return the values to set as they are. The rules of the options would make unequal copies equal."""
        settings = self._catalog.settings
        options = OptionsFile(Path(), self._archive.options)
        console = ConsoleFile(Path(), self._archive.user)

        for section, name in options.places():
            if section not in _STATE:
                yield Key(section, name), options.get(section, name) or ""

        for _, name in console.places():
            key = Key("user", name)

            # The game runs this file as a script, so an unknown command must not get in.
            if _is_binding(name) or settings.get(key) is not None:
                yield key, console.get("", name) or ""
            else:
                plan.unknown.append(key)

    def _remove_bindings(self) -> None:
        settings = self._catalog.settings
        wanted = {name for _, name in ConsoleFile(Path(), self._archive.user).places() if _is_binding(name)}

        for key in settings.keys("user") if wanted else ():
            if _is_binding(key.name) and key.name not in wanted:
                settings.remove(key)

    def _plan_presets(self, plan: ImportPlan) -> None:
        library = Library()
        present = library.presets()
        files = {path.name.casefold() for path in library.files()}
        names = {preset.name.casefold() for preset in present}
        contents = [(preset.description, preset.values) for preset in present]
        damaged = [
            path.read_bytes() for path, error in library.damaged.items() if not isinstance(error, OSError)
        ]

        def file_taken(stem: str) -> bool:
            return f"{stem}.toml".casefold() in files

        def title_taken(title: str) -> bool:
            return title.casefold() in names

        for file, data in self._archive.presets.items():
            preset = _parse(data)

            if data in damaged or (preset and (preset.description, preset.values) in contents):
                continue

            if preset is None:
                name = _first_free(Path(file).stem, file_taken) + ".toml"
            elif file.casefold() in files or preset.name.casefold() in names:
                title = next_name(preset.name, "imported", title_taken)
                # The file name of a long name is cut, so another name can lead to the same file.
                name = _first_free(Path(file_name(title)).stem, file_taken) + ".toml"
                data = replace(preset, name=title).render().encode()
                names.add(title.casefold())
            else:
                name = file
                names.add(preset.name.casefold())

            files.add(name.casefold())
            plan.presets[name] = data

    def _plan_reshade(self, plan: ImportPlan) -> None:
        reshade = Reshade(self._catalog.settings.install)
        present = reshade.present_presets()
        renamed: dict[str, str] = {}

        def taken(title: str) -> bool:
            return title.casefold() in {other.casefold() for other in present}

        for name, data in self._archive.reshade.items():
            if not name.startswith(PRESETS):
                other = reshade.present_file(name)

                if reshade.is_blocked(name) or other not in (None, data):
                    plan.kept.append(name)
                elif other is None:
                    plan.files[name] = data

                continue

            title = Path(name).stem
            equal = [other for other, content in present.items() if content == data]
            same = title if title in equal else next(iter(equal), None)

            if same is None:
                same = _first_free(title, taken)
                present[same] = data
                plan.files[f"{PRESETS}/{same}.ini"] = data

            renamed[title.casefold()] = same

        if selected := self._archive.selected:
            plan.reshade = renamed.get(selected.casefold(), selected)
            in_game = {preset.name.casefold() for preset in reshade.presets()}
            plan.needs_files = self._archive.added or plan.reshade.casefold() not in in_game


def _is_binding(name: str) -> bool:
    return name.startswith(("bind ", "bind_sec "))


def _parse(data: bytes) -> Preset | None:
    try:
        return parse(data.decode())
    except ValueError:
        return None


def _first_free(name: str, is_taken: Callable[[str], bool]) -> str:
    return next_name(name, "imported", is_taken) if is_taken(name) else name
