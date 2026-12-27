"""The library of Steam for programs that are not from Steam: ``shortcuts.vdf``, in the binary format of Valve."""

import os
import struct
import zlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gamma_gui.core.errors import AppError

_MAP, _TEXT, _NUMBER, _FRACTION, _LONG, _END = 0, 1, 2, 3, 7, 8


class SteamError(AppError):
    """Steam or one of its tools cannot do what the user wants."""


def parse(data: bytes, start: int = 0) -> tuple[dict[str, Any], int]:
    """Read one map. Keys come in lowercase, because their case differs."""
    values: dict[str, Any] = {}

    while (kind := data[start]) != _END:
        end = data.index(0, start + 1)
        name = data[start + 1 : end].decode("utf-8", "replace").lower()
        start = end + 1

        if kind == _MAP:
            values[name], start = parse(data, start)
        elif kind == _TEXT:
            end = data.index(0, start)
            values[name] = os.fsdecode(data[start:end])
            start = end + 1
        elif kind in (_NUMBER, _FRACTION):
            values[name] = struct.unpack_from("<I", data, start)[0]
            start += 4
        elif kind == _LONG:
            values[name] = struct.unpack_from("<Q", data, start)[0]
            start += 8
        else:
            raise ValueError(f"unknown type {kind}")

    return values, start + 1


def read_shortcuts(root: Path) -> Iterator[tuple[Path, dict[str, Any]]]:
    """Return each entry with its file. One computer can have several accounts, each with a library."""
    for file in sorted(root.glob("userdata/*/config/shortcuts.vdf")):
        try:
            entries = parse(file.read_bytes())[0]["shortcuts"].values()
        except OSError, ValueError, LookupError, AttributeError, RecursionError, struct.error:
            continue

        yield from ((file, entry) for entry in entries if isinstance(entry, dict))


def integer(value: object) -> int:
    """Return a number of an entry. A broken file can hold a text or a map in this place."""
    return value if isinstance(value, int) else 0


def number_of(entry: dict[str, Any]) -> int:
    """Return the number that Steam uses for the prefix and the pictures of the entry."""
    if number := integer(entry.get("appid")):
        return number

    # An old entry has no number. Steam and protontricks calculate it in this way.
    text = f"{entry.get('exe', '')}{entry.get('appname', '')}"

    return zlib.crc32(os.fsencode(text)) | 0x80000000


@dataclass(frozen=True)
class _Value:
    # The names of the maps around the value, and its own name.
    path: tuple[bytes, ...]
    kind: int
    start: int
    end: int


def _locate(data: bytes, start: int, path: tuple[bytes, ...], found: list[_Value]) -> int:
    while (kind := data[start]) != _END:
        end = data.index(0, start + 1)
        inner = (*path, data[start + 1 : end].lower())
        start = end + 1

        if kind == _MAP:
            end = _locate(data, start, inner, found)
        elif kind == _TEXT:
            end = data.index(0, start) + 1
        elif kind in (_NUMBER, _FRACTION, _LONG):
            end = start + (8 if kind == _LONG else 4)
        else:
            raise ValueError(f"unknown type {kind}")

        found.append(_Value(inner, kind, start, end))
        start = end

    return start + 1


def _values(data: bytes) -> list[_Value]:
    """Return the place of each value. Raise an error if a part of the file has no clear meaning."""
    found: list[_Value] = []

    if _locate(data, 0, (), found) != len(data):
        raise ValueError("the file has more data after its end")

    if max(Counter(value.path for value in found).values(), default=0) > 1:
        raise ValueError("a name is there two times")

    return found


def require_one(count: int) -> None:
    """Raise an error if the entry is not in the library exactly one time."""
    if count == 0:
        raise SteamError("Mod Organizer 2 is not in the library of Steam any more")

    if count > 1:
        raise SteamError(
            "this entry is in the library of Steam more than one time. Remove the extra one in Steam"
        )


def _change(data: bytes, number: int, changes: dict[bytes, bytes]) -> bytes:
    values = _values(data)
    entries = parse(data)[0]["shortcuts"]
    names = [name for name, entry in entries.items() if number_of(entry) == number]
    require_one(len(names))
    own = (b"shortcuts", names[0].encode())
    targets = {value.path[-1]: value for value in values if value.path[:-1] == own and value.kind == _TEXT}

    if not changes.keys() <= targets.keys():
        raise ValueError("the entry has no name or no icon")

    result = data

    for name in sorted(changes, key=lambda name: targets[name].start, reverse=True):
        place = targets[name]
        result = result[: place.start] + changes[name] + b"\0" + result[place.end :]

    # Read the result again, because Steam loses the whole library if it cannot read the file.
    before = {value.path: data[value.start : value.end] for value in values if value.kind != _MAP}
    after = {value.path: result[value.start : value.end] for value in _values(result) if value.kind != _MAP}
    expected = before | {(*own, name): text + b"\0" for name, text in changes.items()}

    if list(after.items()) != list(expected.items()):
        raise ValueError("the new file differs in another place")

    return result


def change_entry(
    data: bytes, number: int, name: str | None = None, icon: Path | None = None, options: str | None = None
) -> bytes:
    """Return the file with a new name, icon or launch options of one entry. Each other byte stays."""
    changes = {}

    if name is not None:
        changes[b"appname"] = name.encode()

    if icon is not None:
        changes[b"icon"] = os.fsencode(icon)

    if options is not None:
        changes[b"launchoptions"] = os.fsencode(options)

    try:
        own = [entry for entry in _entries(data) if number_of(entry) == number]
        require_one(len(own))

        if name is not None and not integer(own[0].get("appid")):
            # Its number comes from the name, so a new name would lose the prefix.
            raise ValueError("the entry has no number of its own")

        return _change(data, number, changes)
    except (ValueError, LookupError, AttributeError, RecursionError, struct.error) as error:
        raise SteamError(
            "the app does not understand the library file of Steam, so it changes nothing"
        ) from error


def _entries(data: bytes) -> list[dict[str, Any]]:
    return [entry for entry in parse(data)[0]["shortcuts"].values() if isinstance(entry, dict)]
