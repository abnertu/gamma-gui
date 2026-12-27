"""Recognize an install after its folders move, so that its backups and ReShade files stay with it.

The state folder lists the place of each known install. A small file in the game folder names the install.
An install that can be a copy gets its own name and a copy of the records. So a wrong guess loses nothing.
"""

import json
import os
import re
import shutil
from hashlib import sha256
from pathlib import Path

from gamma_gui.core.backups import state_folder
from gamma_gui.core.pending import job_path
from gamma_gui.core.save import replace_file

_MARKER = "appdata/gamma-gui.id"


def pack_folder() -> Path:
    """Return the folder with the imported and edited ReShade files of all installs."""
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"

    return Path(base) / "gamma-gui/reshade"


def _read_marker(anomaly: Path) -> str:
    try:
        return (anomaly / _MARKER).read_text("ascii").strip()
    except OSError, ValueError:
        return ""


def _read_places(path: Path) -> dict[str, list[str]]:
    try:
        data = json.loads(path.read_bytes())
    except OSError, ValueError:
        return {}

    # A damaged entry must not stop the app.
    return {
        name: place
        for name, place in (data.items() if isinstance(data, dict) else ())
        if isinstance(place, list) and len(place) == 2 and all(isinstance(part, str) for part in place)
    }


def _has_records(name: str) -> bool:
    record = state_folder() / "reshade" / f"{name}.json"

    return record.exists() or any(
        (base / name).is_dir()
        for base in (state_folder() / "backups", state_folder() / "installs", pack_folder())
    )


def _find(place: list[str], places: dict[str, list[str]]) -> tuple[str, str | None]:
    """Return the name of an install, and the name of the install whose records it starts with."""
    marker = _read_marker(Path(place[0]))
    names = [name for name, other in places.items() if other == place]
    known = names[0] if names else None

    if marker in places and (places[marker] == place or _read_marker(Path(places[marker][0])) != marker):
        # It is in its place, or its old place does not hold it any more.
        return marker, None

    if marker not in places and re.fullmatch(r"[0-9a-f]{12}", marker) and _has_records(marker):
        # The list of the places was lost.
        return marker, None

    if known and marker in places and places[marker][0] == place[0]:
        # Two folders gamma share this folder anomaly, and the marker names the other pair.
        return known, None

    if not marker and (busy := next((name for name in names if job_path(name).exists()), None)):
        # An update stopped before the marker was there. It must find its job again.
        return busy, None

    number = 0

    while (name := sha256("\n".join([*place, *["again"] * number]).encode()).hexdigest()[:12]) in places:
        number += 1

    # Without a marker, this is a new install at a known place, or the marker was deleted.
    return name, marker if marker in places else known


def _copy_records(source: str, name: str) -> None:
    # The unfinished update stays out, because it belongs to the files of one place.
    for folder in (state_folder() / "backups", pack_folder()):
        if (folder / source).is_dir():
            # The journal of an unfinished save names files of the other install.
            ignored = shutil.ignore_patterns("journal.json")
            shutil.copytree(folder / source, folder / name, dirs_exist_ok=True, ignore=ignored)

    record = state_folder() / "reshade" / f"{source}.json"

    if record.is_file():
        replace_file(record.with_name(f"{name}.json"), record.read_bytes())

    known = state_folder() / "installs" / source / "record.json"

    if known.is_file():
        # It names the installed versions. The files of the copy have other times, so the app reads them again.
        target = state_folder() / "installs" / name / "record.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_file(target, known.read_bytes())


def identify(anomaly: Path, gamma: Path, *, remember: bool = True) -> str:
    """Return a short name that differs between installs, and remember the place of the install.

    Without ``remember``, this writes nothing and returns the name that the install gets later.
    """
    place = [str(anomaly.resolve()), str(gamma.resolve())]
    path = state_folder() / "installs.json"
    places = _read_places(path)
    name, source = _find(place, places)

    if not remember or not (anomaly / "appdata/user.ltx").is_file():
        # A wrong folder gets no file.
        return name

    try:
        # The marker comes last. After a stop, the next start does the same steps again.
        if source:
            if not os.access(anomaly / "appdata", os.W_OK):
                return source

            _copy_records(source, name)

        if places.get(name) != place:
            path.parent.mkdir(parents=True, exist_ok=True)
            replace_file(path, (json.dumps(places | {name: place}, indent=2) + "\n").encode())

        if _read_marker(anomaly) != name:
            replace_file(anomaly / _MARKER, f"{name}\n".encode())
    except OSError:
        # Without write access, the app works, but it cannot recognize a move.
        return source or name

    return name
