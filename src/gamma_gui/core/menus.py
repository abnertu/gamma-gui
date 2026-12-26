"""Read the option menus of the game and of the mods without the game.

A menu is Lua code of a mod. Each one runs in its own sandbox, with a limit for time and memory.
"""

import json
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from gamma_gui.core.errors import AppError
from gamma_gui.core.install import Install

BUILT_IN = "ui_options"
_READER = Path(__file__).with_name("menus.lua")
_SECONDS = 3
_MEMORY = 512 * 1024 * 1024
_WORKERS = 8


@dataclass(frozen=True)
class Menu:
    """The result of one menu script. The options and groups are in the form that ``menus.lua`` prints."""

    script: str
    mod: str
    error: str | None
    groups: dict[str, str | None]
    options: list[dict[str, Any]]


class MissingToolError(AppError):
    """A program that the sandbox needs is not installed."""


def _command(scripts: Path, name: str) -> list[str]:
    for tool in ("bwrap", "luajit", "prlimit"):
        if shutil.which(tool, path="/usr/bin") is None:
            raise MissingToolError("install {}. The app reads mod menus only inside a sandbox", tool)

    return [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        *("--ro-bind", "/usr", "/usr"),
        *("--symlink", "usr/lib", "/lib"),
        *("--symlink", "usr/lib64", "/lib64"),
        *("--ro-bind", str(scripts), "/scripts"),
        *("--ro-bind", str(_READER), "/menus.lua"),
        *("/usr/bin/prlimit", f"--as={_MEMORY}", "--core=0"),
        *("/usr/bin/luajit", "/menus.lua", "/scripts", name, "builtin" if name == BUILT_IN else "mods"),
    ]


def _text(value: Any) -> Any:
    """Decode the text, which the reader prints as one character for each byte."""
    if isinstance(value, str):
        data = value.encode("latin-1", "replace")

        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp1251", "replace")

    if isinstance(value, list):
        return [_text(item) for item in value]

    if isinstance(value, dict):
        return {key: _text(item) for key, item in value.items()}

    return value


def _run(scripts: Path, name: str) -> dict[str, Any]:
    try:
        process = subprocess.run(
            _command(scripts, name),
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=_SECONDS,
            check=False,
        )
        result = _text(json.loads(process.stdout))
    except subprocess.TimeoutExpired:
        return {"error": "the script did not end in time", "temporary": True}
    except ValueError:
        return {"error": "the script used too much memory or stopped the reader", "temporary": True}

    return result if isinstance(result, dict) else {"error": "no menu", "temporary": True}


class _Cache:
    """Store the result of a menu with the content of each script that it asked for."""

    def __init__(self, digests: dict[str, str]) -> None:
        base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
        self._folder = Path(base) / "gamma-gui" / "menus"
        self._digests = digests
        self._reader = sha256(_READER.read_bytes()).hexdigest()

    def _state(self, names: list[str]) -> dict[str, str | None]:
        # A script that is missing now can exist later, so its absence is part of the state.
        return {name: self._digests.get(name.lower()) for name in names}

    def get(self, name: str) -> dict[str, Any] | None:
        try:
            entry = json.loads((self._folder / f"{name}.json").read_text("utf-8"))
            result: dict[str, Any] = entry["result"]
            fresh = entry["reader"] == self._reader and entry["scripts"] == self._state(result["asked"])
        except OSError, ValueError, KeyError, TypeError:
            return None

        return result if fresh else None

    def put(self, name: str, result: dict[str, Any]) -> None:
        # A slow computer can stop a good script, so such a result counts only once.
        if result.get("temporary"):
            return

        self._folder.mkdir(parents=True, exist_ok=True)
        entry = {"reader": self._reader, "scripts": self._state(result["asked"]), "result": result}
        temporary = self._folder / f".{name}.tmp"
        temporary.write_text(json.dumps(entry), "utf-8")
        temporary.replace(self._folder / f"{name}.json")


def read_menus(install: Install) -> list[Menu]:
    """Read the built-in menu and the menu of each enabled mod."""
    files = {file.stem.lower(): file for file in install.files("gamedata/scripts", ".script")}
    content = {name: file.read_bytes() for name, file in files.items()}
    names = [
        name
        for name, data in content.items()
        # The rule of the Mod Configuration Menu: the name ends in mcm. The search only saves time.
        if name == BUILT_IN or (name.endswith("mcm") and re.search(rb"\bon_mcm_load\b", data))
    ]
    cache = _Cache({name: sha256(data).hexdigest() for name, data in content.items()})
    results = {name: cache.get(name) for name in names}
    missing = [name for name, result in results.items() if result is None]

    if missing:
        with TemporaryDirectory(prefix="gamma-gui-") as folder:
            for name, data in content.items():
                (Path(folder) / f"{name}.script").write_bytes(data)

            with ThreadPoolExecutor(_WORKERS) as executor:
                for name, result in zip(
                    missing, executor.map(lambda name: _run(Path(folder), name), missing), strict=True
                ):
                    results[name] = result
                    cache.put(name, result)

    return [
        Menu(
            script=name,
            mod=install.owner(files[name]),
            error=result.get("error"),
            groups={path: text for path, text in result.get("groups", [])},
            options=result.get("options", []),
        )
        for name, result in results.items()
        if result is not None
    ]
