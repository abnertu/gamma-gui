"""Named groups of values, stored as TOML files.

A preset names options and not file content. The rules of the catalog then set each place that the game reads.
"""

import json
import re
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from gamma_gui.config import config_path
from gamma_gui.core.backups import Backup
from gamma_gui.core.catalog import Catalog, GameOnlyError, Option
from gamma_gui.core.errors import AppError
from gamma_gui.core.settings import Key

_AREAS = ("options", "mcm", "user")
_SHIPPED = Path(__file__).parent.parent / "presets"


class PresetError(AppError, ValueError):
    """The text is not a preset."""

    def __init__(self, reason: str, *values: object, line: int) -> None:
        super().__init__(reason, *values)
        self.line = line

    def explain(self, translate: Callable[[str], str]) -> str:
        """Return the line and the reason."""
        return translate("line {}: {}").format(self.line, super().explain(translate))


class UnsavedChangesError(Exception):
    """Changes wait for a save, and a preset must not save them too."""


class Skip(Enum):
    """Why a value of a preset has no effect."""

    MISSING = "this install does not have it"
    GAME_ONLY = "it can only be changed in the game"
    INVALID = "the option does not accept the value"


@dataclass(frozen=True)
class Preset:
    """The values to set. The path is None for a preset that has no file yet."""

    name: str
    description: str
    values: dict[Key, str]
    path: Path | None = None

    @property
    def shipped(self) -> bool:
        """Whether the preset is a part of the app."""
        return self.path is not None and self.path.is_relative_to(_SHIPPED)

    def render(self) -> str:
        """Return the file content."""
        lines = [f"name = {_quote(self.name)}"]

        if self.description:
            lines.append(f"description = {_quote(self.description)}")

        for area in _AREAS:
            values = [(key.name, value) for key, value in self.values.items() if key.area == area]

            if values:
                lines += ["", f"[{area}]", *(f"{_quote(name)} = {_quote(value)}" for name, value in values)]

        return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Change:
    """One value before and after a change. An option shows the values of its menu."""

    key: Key
    old: str | None
    new: str


@dataclass(frozen=True)
class Plan:
    """What a preset changes, and what it cannot change."""

    changes: list[Change] = field(default_factory=list)
    skipped: dict[Key, Skip] = field(default_factory=dict)


def _quote(text: str) -> str:
    # JSON and TOML use the same escapes, except for this character.
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def _line_of(text: str, name: str) -> int:
    pattern = re.compile(
        rf"\s*\[?\s*(?:{re.escape(_quote(name))}|'{re.escape(name)}'|{re.escape(name)})\s*[\]=.]"
    )

    return next((number for number, line in enumerate(text.splitlines(), 1) if pattern.match(line)), 1)


def parse(text: str, path: Path | None = None) -> Preset:
    """Read a preset, or raise a PresetError that names the line."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise PresetError("the syntax is wrong ({})", error.msg, line=error.lineno) from None

    name, description = data.pop("name", None), data.pop("description", "")

    if not isinstance(name, str) or not name.strip():
        raise PresetError("the preset needs a name", line=_line_of(text, "name"))

    if not isinstance(description, str):
        raise PresetError("the description must be a text", line=_line_of(text, "description"))

    values = {}

    for area, entries in data.items():
        if area not in _AREAS or not isinstance(entries, dict):
            raise PresetError(
                "{} is not one of the groups {}", area, ", ".join(_AREAS), line=_line_of(text, area)
            )

        for key, value in entries.items():
            if not isinstance(value, str) or re.search(r"[\r\n]", key + value):
                raise PresetError("the value of {} must be one line in quotes", key, line=_line_of(text, key))

            values[Key(area, key)] = value

    if not values:
        raise PresetError("the preset has no values", line=1)

    return Preset(name.strip(), description, values, path)


class Library:
    """The presets of the app and of the user."""

    def __init__(self) -> None:
        self.folder = config_path().parent / "presets"
        # The files that are not presets, for example after a manual edit.
        self.damaged: dict[Path, Exception] = {}

    def presets(self) -> list[Preset]:
        """Return the presets of the app, then the presets of the user."""
        self.damaged = {}
        found = []

        for path in [*sorted(_SHIPPED.glob("*.toml")), *sorted(self.folder.glob("*.toml"))]:
            try:
                found.append(parse(path.read_text("utf-8"), path))
            except (OSError, ValueError) as error:
                self.damaged[path] = error

        return found

    def add(self, preset: Preset) -> Path:
        """Store a preset. Raise a FileExistsError if the name is in use."""
        slug = re.sub(r"[^\w]+", "-", preset.name.lower()).strip("-_")[:60] or "preset"
        path = self.folder / f"{slug}.toml"

        if path.name in {other.path.name for other in self.presets() if other.path}:
            raise FileExistsError(preset.name)

        self.folder.mkdir(parents=True, exist_ok=True)

        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(preset.render())

        return path

    def load(self, file: Path) -> Path:
        """Check a file from another place and store a copy."""
        try:
            text = file.read_text("utf-8")
        except UnicodeDecodeError as error:
            raise PresetError(
                "the file is not UTF-8 text", line=error.object.count(b"\n", 0, error.start) + 1
            ) from None

        return self.add(parse(text))


def _targets(catalog: Catalog, preset: Preset) -> Iterator[tuple[Key, Option | None, str]]:
    # An option can compute one part of a console value, so the options come after the console values.
    for key, value in sorted(preset.values.items(), key=lambda item: item[0].area != "user"):
        option = catalog.owner(key)

        yield key, option, catalog.from_file(option, key, value) if option else value


def is_active(catalog: Catalog, preset: Preset) -> bool:
    """Return whether the install has all values of the preset."""
    return all(
        (catalog.value(option) if option else catalog.settings.get(key)) == value
        for key, option, value in _targets(catalog, preset)
    )


def stage(catalog: Catalog, preset: Preset) -> Plan:
    """Set the values in memory and return the changes. The caller then saves or reloads the settings."""
    settings = catalog.settings

    if settings.changes():
        raise UnsavedChangesError

    settings.reload()
    old = {option.key: catalog.value(option) for _, option, _ in _targets(catalog, preset) if option}
    plan = Plan()

    for key, option, value in _targets(catalog, preset):
        try:
            if option:
                catalog.change(option, value)
            elif settings.get(key) is None:
                plan.skipped[key] = Skip.MISSING
            else:
                settings.set(key, value)
        except GameOnlyError:
            plan.skipped[key] = Skip.GAME_ONLY
        except ValueError:
            plan.skipped[key] = Skip.INVALID

    # The options come first, because the console values say little to a reader.
    for key, before, after in sorted(settings.changes(), key=lambda change: change[0].area == "user"):
        # A menu can show the console value while its own copy differs. Then only the copies explain the change.
        shown = old.get(key, before)
        plan.changes.append(Change(key, before if shown == after else shown, after or ""))

    return plan


def differences(catalog: Catalog, backup: Backup) -> list[Change]:
    """Return what a new preset can store: the options and raw values that changed since the backup."""
    settings = catalog.settings
    then = settings.reader(backup)
    found: dict[Key, Change] = {}

    for key in catalog.changed(backup):
        option = catalog.owner(key)

        if option is None:
            change = Change(key, then(key), settings.get(key) or "")
        elif option.game_only:
            continue
        else:
            change = Change(option.key, catalog.value(option, then), catalog.value(option) or "")

        # A preset is a UTF-8 file, and a console value can hold bytes that are no text.
        if change.old != change.new and change.new.isprintable():
            found[change.key] = change

    return list(found.values())
