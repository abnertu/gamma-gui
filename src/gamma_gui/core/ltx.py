"""Read and change the two settings files of the game and keep every other byte."""

import re
from abc import ABC, abstractmethod
from bisect import bisect_left
from pathlib import Path

_NEWLINE = "\r\n"


def _decode(data: bytes) -> str:
    # The game uses windows-1251. The error handler keeps the bytes that this encoding does not define.
    return data.decode("cp1251", "surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("cp1251", "surrogateescape")


def is_storable(text: str) -> bool:
    """Return whether the text fits in one line of a settings file."""
    try:
        _encode(text)
    except UnicodeEncodeError:
        return False

    # A line break in a value would add a line that the game reads as another setting.
    return not re.search(r"[\r\n]", text)


UNPRINTABLE = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def printable(text: str) -> str:
    """Return the text for the screen. What is no text, or controls a terminal or its direction, shows as a number."""
    return UNPRINTABLE.sub(_escape, text)


def printable_lines(text: str) -> str:
    """Return a text of several lines for the screen. Only the ends of its lines stay as they are."""
    return "\n".join(printable(line) for line in text.split("\n"))


def _escape(found: re.Match[str]) -> str:
    number = ord(found[0])

    # Python stands for a byte that is no text with a number from U+DC80.
    return f"\\x{number & 0xFF:02x}" if number < 0x100 or number >= 0xDC80 else f"\\u{number:04x}"


def restore(text: str, original: str) -> str:
    """Return an edited text of the screen in the form of the file. The parts of the original that show as a number come back."""
    for sign in set(UNPRINTABLE.findall(original)):
        text = text.replace(printable(sign), sign)

    return text


class LtxFile(ABC):
    """The lines of one file, with an index of the values by section and key."""

    def __init__(self, path: Path, data: bytes) -> None:
        self.path = path
        self.original = data
        self._lines = _decode(data).splitlines(keepends=True)
        self._index: dict[tuple[str, str], int] = {}
        self._reindex()

    @classmethod
    def read(cls, path: Path) -> LtxFile:
        """Read the file at the path."""
        return cls(path, path.read_bytes())

    def render(self) -> bytes:
        """Return the content with all changes."""
        return _encode("".join(self._lines))

    def keys(self, section: str = "") -> list[str]:
        """Return the keys of a section in file order."""
        return [key for name, key in self._index if name == section]

    def places(self) -> list[tuple[str, str]]:
        """Return the section and the key of each value."""
        return list(self._index)

    def get(self, section: str, key: str) -> str | None:
        """Return the value, or None if the file does not hold the key."""
        line = self._index.get((section, key))

        return None if line is None else self._value(self._lines[line], key)

    def set(self, section: str, key: str, value: str) -> None:
        """Change the value, or add the key at the place where the game would write it."""
        self.update({(section, key): value})

    def update(self, values: dict[tuple[str, str], str]) -> None:
        """Set many values, by section and key. One index update makes this fast for thousands of new keys."""
        if not all(is_storable(key + value) for (_, key), value in values.items()):
            raise ValueError("a setting is one line of text in the encoding of the game (windows-1251)")

        new = {}

        for (section, key), value in values.items():
            line = self._index.get((section, key))

            if line is None:
                new[section, key] = value
            elif self.get(section, key) != value:
                self._lines[line] = self._replace(self._lines[line], key, value)

        if new:
            self._insert(new)
            self._reindex()

    def remove(self, section: str, key: str) -> None:
        """Remove the line of the key."""
        line = self._index.get((section, key))

        if line is not None:
            del self._lines[line]
            self._reindex()

    @abstractmethod
    def _reindex(self) -> None: ...

    @abstractmethod
    def _value(self, line: str, key: str) -> str: ...

    @abstractmethod
    def _replace(self, line: str, key: str, value: str) -> str: ...

    @abstractmethod
    def _insert(self, values: dict[tuple[str, str], str]) -> None: ...


def _ending(line: str) -> str:
    return line[len(line.rstrip("\r\n")) :]


class ConsoleFile(LtxFile):
    """``user.ltx``: one console command on each line. A key binding has the key ``bind <action>``."""

    def _reindex(self) -> None:
        self._index = {}

        for number, line in enumerate(self._lines):
            words = line.split()

            if words:
                size = 2 if words[0] in ("bind", "bind_sec") else 1
                self._index["", " ".join(words[:size])] = number

    def _value(self, line: str, key: str) -> str:
        return line.strip()[len(key) :].strip()

    def _replace(self, line: str, key: str, value: str) -> str:
        return f"{key} {value}".rstrip() + _ending(line)

    def _insert(self, values: dict[tuple[str, str], str]) -> None:
        if self._lines and not _ending(self._lines[-1]):
            self._lines[-1] += _NEWLINE

        self._lines += [self._replace(_NEWLINE, key, value) for (_, key), value in values.items()]


class OptionsFile(LtxFile):
    """``axr_options.ltx``: sections with aligned ``key = value`` lines in byte order."""

    def _reindex(self) -> None:
        self._index = {}
        self._sections: dict[str, int] = {}
        section = ""

        for number, line in enumerate(self._lines):
            if header := re.match(r"\[([^]]+)\]", line):
                section = header[1]
                self._sections[section] = number
            elif "=" in line:
                self._index[section, line.split("=", 1)[0].strip()] = number

    def _value(self, line: str, key: str) -> str:
        return line.split("=", 1)[1].strip()

    def _replace(self, line: str, key: str, value: str) -> str:
        return (line.split("=", 1)[0] + f"= {value}").rstrip() + _ending(line)

    def _insert(self, values: dict[tuple[str, str], str]) -> None:
        added: dict[int, list[str]] = {}
        end: list[str] = []

        for section in dict.fromkeys(section for section, _ in values):
            present = self.keys(section)
            order = [_encode(key) for key in present]
            lines = [f"[{section}]{_NEWLINE}"]

            for key in sorted((key for name, key in values if name == section), key=_encode):
                line = self._replace(f"        {key:<32} ={_NEWLINE}", key, values[section, key])
                position = bisect_left(order, _encode(key))
                before = (
                    self._index[section, present[position - 1]] if position else self._sections.get(section)
                )

                if before is None:
                    lines.append(line)
                else:
                    added.setdefault(before, []).append(line)

            if section not in self._sections:
                end += [*lines, f" {_NEWLINE}"]

        self._lines = [
            text for number, line in enumerate(self._lines) for text in (line, *added.get(number, ()))
        ] + end
