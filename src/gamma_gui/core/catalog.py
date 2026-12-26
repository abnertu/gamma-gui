"""All options with their labels, limits and places in the settings files."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from gamma_gui.core.backups import Backup
from gamma_gui.core.labels import read_labels
from gamma_gui.core.ltx import is_storable
from gamma_gui.core.menus import BUILT_IN, Menu, read_menus
from gamma_gui.core.rules import (
    CONSOLE_CHOICES,
    CONSOLE_LINKS,
    CONSOLE_OPTIONS,
    STORED_ONLY,
    ConsoleLink,
    ConsoleOption,
)
from gamma_gui.core.settings import Key, Settings


class InvalidValueError(ValueError):
    """The value is outside the limits of the option."""


class GameOnlyError(Exception):
    """Code of the game applies this option, and the app does not know how."""


class Kind(Enum):
    """The kind of control that fits an option."""

    SWITCH = "switch"
    NUMBER = "number"
    CHOICE = "choice"
    KEY = "key"
    TEXT = "text"


@dataclass(frozen=True)
class Choice:
    """One entry of a fixed list."""

    value: str
    label: str


@dataclass(frozen=True)
class Option:
    """One option of a menu. Values are texts: ``true`` or ``false`` for a switch, digits for a number."""

    key: Key
    kind: Kind
    label: str
    hint: str
    groups: tuple[str, ...]
    mod: str
    default: str | None
    minimum: float | None
    maximum: float | None
    step: float | None
    choices: tuple[Choice, ...]
    console: Key | None
    link: ConsoleLink | None
    game_only: bool
    restart: bool
    available: bool
    # The place in the menus of an option that no menu of the game shows.
    shown_at: Key | None = None

    @property
    def path(self) -> str:
        """The path of the option in its menu."""
        return self.key.name

    @property
    def place(self) -> Key:
        """The menu and the path that decide the page of the option."""
        return self.shown_at or self.key

    @property
    def needs_second_start(self) -> bool:
        """Whether the game uses a change only after it started, loaded a game and started again."""
        return self.restart and self.console is None and self.link is None


def _number(text: str | None) -> float | None:
    try:
        value = float(text or "")
    except ValueError:
        return None

    return value if math.isfinite(value) else None


def _format(value: float) -> str:
    return f"{value:.10g}"


def _text(value: Any) -> str | None:
    match value:
        case None:
            return None
        case bool():
            return "true" if value else "false"
        case int() | float():
            return _format(value)
        case _:
            return str(value)


class _Labels:
    """The naming rules of the two menus."""

    def __init__(self, texts: dict[str, str], built_in: bool) -> None:
        self._texts = texts
        self._prefix = "ui_mm_" if built_in else "ui_mcm_"

    def get(self, name: str) -> str | None:
        return self._texts.get(name.lower())

    def group(self, path: str, text: str | None) -> str:
        name = path.rsplit("/", 1)[-1]

        return (text and (self.get(text) or text)) or self.get(f"{self._prefix}menu_{name}") or name

    def option(self, path: str, hint: str | None) -> tuple[str, str]:
        name = self._prefix + (hint or path.replace("/", "_"))
        label = (self.get(name) or path.rsplit("/", 1)[-1]).replace("\n", " ")

        return label, self.get(f"{name}_desc") or ""

    def choice(self, path: str, label: str, plain: bool) -> str:
        names = (
            [label]
            if plain
            else [f"{self._prefix}{path.replace('/', '_')}_lst_{label}", f"{self._prefix}lst_{label}", label]
        )

        return next((text for name in names if (text := self.get(name))), label)


def _kind(entry: dict[str, Any], choices: tuple[Choice, ...]) -> Kind:
    match entry["type"]:
        case "check":
            return Kind.SWITCH
        case "key_bind":
            return Kind.KEY
        case "list" | "radio_h" | "radio_v":
            return Kind.CHOICE if choices else Kind.TEXT
        case _:
            return Kind.NUMBER if entry["val"] == 2 else Kind.TEXT


def _option(menu: Menu, entry: dict[str, Any], labels: _Labels) -> Option:
    built_in = menu.script == BUILT_IN
    path = entry["path"]
    parts = path.split("/")
    parents = ["/".join(parts[:size]) for size in range(1, len(parts))]
    label, hint = labels.option(path, entry["hint"])
    choices = tuple(
        Choice(text, labels.choice(path, _text(name) or text, entry["no_str"]))
        for value, name in entry["content"] or []
        if (text := _text(value)) is not None
    )
    applied_by_code = entry["curr"] or (entry["functor"] and path not in STORED_ONLY)

    return Option(
        key=Key("options" if built_in else "mcm", path),
        kind=_kind(entry, choices),
        label=label,
        hint=hint,
        groups=tuple(labels.group(parent, menu.groups.get(parent)) for parent in parents),
        mod=menu.mod,
        default=_text(entry["def"]),
        minimum=_number(_text(entry["min"])),
        maximum=_number(_text(entry["max"])),
        step=_number(_text(entry["step"])),
        choices=choices,
        console=Key("user", entry["cmd"]) if entry["cmd"] else None,
        link=None if built_in else CONSOLE_LINKS.get(path),
        game_only=bool(built_in and applied_by_code and path not in CONSOLE_CHOICES),
        restart=entry["restart"],
        available=entry["available"],
    )


def _console_option(rule: ConsoleOption, neighbor: Option) -> Option:
    return replace(
        neighbor,
        key=Key("user", rule.command),
        kind=Kind.NUMBER,
        label=rule.label,
        hint=rule.hint,
        default=_format(rule.default),
        minimum=rule.minimum,
        maximum=rule.maximum,
        step=rule.step,
        choices=(),
        console=None,
        link=None,
        game_only=False,
        restart=False,
        shown_at=Key("options", f"{neighbor.path.rpartition('/')[0]}/{rule.command}"),
    )


class Skip(Enum):
    """Why a value has no effect, or needs attention."""

    MISSING = "this install does not have it"
    GAME_ONLY = "it can only be changed in the game"
    INVALID = "the option does not accept the value"


class Catalog:
    """The options of an install together with their current values."""

    def __init__(self, settings: Settings, menus: list[Menu], labels: dict[str, str]) -> None:
        self.settings = settings
        self.failed = {menu.script: menu.error for menu in menus if menu.error}
        self.options: list[Option] = []
        self._by_key: dict[Key, Option] = {}

        for menu in menus:
            names = _Labels(labels, menu.script == BUILT_IN)

            for entry in menu.options:
                option = _option(menu, entry, names)

                # Two menus can declare one path. The game stores one value for both.
                if option.key not in self._by_key:
                    self._by_key[option.key] = option
                    self.options.append(option)

        for rule in CONSOLE_OPTIONS:
            neighbor = self._by_key.get(Key("options", rule.after))
            key = Key("user", rule.command)

            # An engine without the command does not write the line.
            if neighbor and settings.get(key) is not None:
                self._by_key[key] = _console_option(rule, neighbor)
                self.options.insert(self.options.index(neighbor) + 1, self._by_key[key])

        self._by_console = {option.console: option for option in self.options if option.console}

        for path, (command, _) in CONSOLE_CHOICES.items():
            if owner := self._by_key.get(Key("options", path)):
                self._by_console[Key("user", command)] = owner

    @classmethod
    def load(cls, settings: Settings) -> Catalog:
        """Read the menus and the labels of the install."""
        return cls(settings, read_menus(settings.install), read_labels(settings.install))

    def option(self, key: Key) -> Option:
        """Return the option that a key belongs to."""
        return self._by_key[key]

    def stored(self, option: Option) -> bool:
        """Return whether a file holds a value of the option."""
        return any(self.settings.get(key) is not None for key in self._keys(option))

    def owner(self, key: Key) -> Option | None:
        """Return the option of a key. The key of its console command counts too."""
        return self._by_key.get(key) or self._by_console.get(key)

    def from_file(self, option: Option, key: Key, text: str) -> str:
        """Return the menu form of a value that has the form of the file."""
        if option.kind is Kind.SWITCH and text.lower() not in ("true", "false", "on", "off", "1", "0"):
            # The check of the option then refuses it.
            return text

        if key == option.key or option.path not in CONSOLE_CHOICES:
            return self._normalize(option, text)

        return next((value for value, name in CONSOLE_CHOICES[option.path][1].items() if name == text), text)

    def value(self, option: Option, read: Callable[[Key], str | None] | None = None) -> str | None:
        """Return the current value, or the default if the game never wrote the option.

        Another source of values, such as a backup, can take the place of the settings.
        """
        read = read or self.settings.get

        if option.path in CONSOLE_CHOICES and option.key.area == "options":
            command, values = CONSOLE_CHOICES[option.path]
            current = read(Key("user", command))

            return next((value for value, name in values.items() if name == current), None)

        # The menu of the game shows the console value too.
        for key in self._keys(option):
            if (text := read(key)) is not None:
                return self._normalize(option, text)

        return option.default

    def change(self, option: Option, value: str) -> None:
        """Check a value, then set it in each place that the game reads."""
        if option.game_only:
            raise GameOnlyError(option.path)

        self._check(option, value)

        if option.path in CONSOLE_CHOICES and option.key.area == "options":
            command, values = CONSOLE_CHOICES[option.path]
            self.settings.set(Key("user", command), values[value])

            return

        self.settings.set(option.key, value)

        if option.console:
            self.settings.set(option.console, self._console_form(option, option.console, value))

        if option.link:
            target = Key("user", option.link.command)
            current = self.settings.get(target)
            number = {"true": 1.0, "false": 0.0}.get(value, _number(value))

            # Without the line, the engine starts with its own default, and the script sets the value later.
            if current is not None and number is not None:
                self.settings.set(target, option.link.update(current, number))

    def objection(self, key: Key, text: str) -> Skip | None:
        """Return why the menu would not store a value of the file, or None."""
        option = self.owner(key)

        if option is None:
            return None

        if option.game_only:
            return Skip.GAME_ONLY

        try:
            self._check(option, self.from_file(option, key, text))
        except InvalidValueError:
            return Skip.INVALID

        return None

    def changed(self, since: Backup | None = None) -> list[Key]:
        """Return the options and raw values that differ from the files, or from a backup. A console value that follows an option does not count."""
        keys = [key for key, _, _ in self.settings.changes(since)]
        followers = set()

        for option in (self._by_key[key] for key in keys if key in self._by_key):
            followers |= {option.console, Key("user", option.link.command) if option.link else None}

        return [key for key in keys if key not in followers]

    def raw_keys(self) -> list[Key]:
        """Return the keys of the files that no option covers."""
        covered = {key for option in self.options for key in self._keys(option)}
        covered |= {Key("user", command) for command, _ in CONSOLE_CHOICES.values()}

        return [
            key
            for area in ("user", "options", "mcm")
            for key in self.settings.keys(area)
            if key not in covered
        ]

    @staticmethod
    def _keys(option: Option) -> list[Key]:
        return [option.console, option.key] if option.console else [option.key]

    @staticmethod
    def _normalize(option: Option, text: str) -> str:
        if option.kind is Kind.SWITCH:
            return "true" if text.lower() in ("true", "on", "1") else "false"

        number = _number(text)

        if option.kind is Kind.CHOICE:
            # The files can write a number as 2, 2. or 2.0.
            same = (
                choice.value
                for choice in option.choices
                if number is not None and _number(choice.value) == number
            )

            return next(same, text)

        return _format(number) if option.kind is Kind.NUMBER and number is not None else text

    @staticmethod
    def _check(option: Option, value: str) -> None:
        match option.kind:
            case Kind.SWITCH:
                valid = value in ("true", "false")
            case Kind.CHOICE:
                valid = any(choice.value == value for choice in option.choices)
            case Kind.KEY:
                valid = re.fullmatch(r"-?\d+", value) is not None
            case Kind.NUMBER:
                number = _number(value)
                low = -math.inf if option.minimum is None else option.minimum
                high = math.inf if option.maximum is None else option.maximum
                valid = number is not None and low <= number <= high
            case Kind.TEXT:
                valid = is_storable(value)

        if not valid:
            raise InvalidValueError(f"{option.path} does not accept {value!r}")

    def _console_form(self, option: Option, console: Key, value: str) -> str:
        if option.kind is not Kind.SWITCH:
            return value

        # Some commands use words and some use digits. The file shows which form this command has.
        on, off = ("1", "0") if self.settings.get(console) in ("0", "1") else ("on", "off")

        return on if value == "true" else off
