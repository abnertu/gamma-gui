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
        if not is_storable(key + value):
            raise ValueError("a setting is one line of text in the encoding of the game (windows-1251)")

        if self.get(section, key) == value:
            return

        line = self._index.get((section, key))

        if line is not None:
            self._lines[line] = self._replace(self._lines[line], key, value)
            return

        self._insert(section, key, value)
        self._reindex()

    @abstractmethod
    def _reindex(self) -> None: ...

    @abstractmethod
    def _value(self, line: str, key: str) -> str: ...

    @abstractmethod
    def _replace(self, line: str, key: str, value: str) -> str: ...

    @abstractmethod
    def _insert(self, section: str, key: str, value: str) -> None: ...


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

    def _insert(self, section: str, key: str, value: str) -> None:
        if self._lines and not _ending(self._lines[-1]):
            self._lines[-1] += _NEWLINE

        self._lines.append(self._replace(_NEWLINE, key, value))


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

    def _insert(self, section: str, key: str, value: str) -> None:
        line = self._replace(f"        {key:<32} ={_NEWLINE}", key, value)

        if section not in self._sections:
            self._lines += [f"[{section}]{_NEWLINE}", line, f" {_NEWLINE}"]
            return

        keys = self.keys(section)
        position = bisect_left([_encode(other) for other in keys], _encode(key))
        after = self._index[section, keys[position - 1]] if position else self._sections[section]
        self._lines.insert(after + 1, line)
