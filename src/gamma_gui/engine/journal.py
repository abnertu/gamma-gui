"""The steps of a check, an update or an install, for a user who wants to see what happens."""

import time
from collections.abc import Callable
from dataclasses import dataclass

from gamma_gui.core.errors import explain
from gamma_gui.core.ltx import printable


@dataclass(frozen=True)
class Entry:
    """One step, with the English text and the values of its placeholders."""

    moment: float
    text: str
    values: tuple[object, ...]

    def show(self, translate: Callable[[str], str]) -> str:
        """Return the line in the language of the translator."""
        values = (
            explain(value, translate) if isinstance(value, Exception) else str(value) for value in self.values
        )
        clock = time.strftime("%H:%M:%S", time.localtime(self.moment))

        # Names of mods come from the internet, and one entry has to stay one line.
        return printable(f"{clock}  {translate(self.text).format(*values)}")


class Journal:
    """The entries since the last start. Each thread can add one, and another can read them."""

    def __init__(self) -> None:
        self.entries: list[Entry] = []

    def note(self, text: str, *values: object) -> None:
        """Add one entry."""
        self.entries.append(Entry(time.time(), text, values))

    def clear(self) -> None:
        """Begin again. A reader sees a new list, so that it can tell."""
        self.entries = []
