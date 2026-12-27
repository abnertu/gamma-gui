"""Each text of the window has a Traditional Chinese entry that takes the same values."""

import ast
import errno
from pathlib import Path

import pytest
from conftest import write

import gamma_gui
from gamma_gui.core.errors import explain
from gamma_gui.core.install import Install, InstallError
from gamma_gui.core.presets import Library, PresetError
from gamma_gui.i18n import _TRADITIONAL_CHINESE as CHINESE
from gamma_gui.i18n import Translator

SOURCE = Path(gamma_gui.__file__).parent
# The position of the text in each call that shows it.
CALLS = {"translate": 0, "_translate": 0, "_button": 0, "_icon": 1, "InstallError": 0, "MissingToolError": 0}
CALLS |= {
    "AppError": 0,
    "ArchiveError": 0,
    "ArchiveFileError": 0,
    "DefinitionError": 0,
    "WebError": 0,
    "RepoError": 0,
    "ApplyError": 0,
    "__init__": 0,
    "SpaceError": 0,
    "FolderError": 0,
    "ProgramRunningError": 0,
    "UpdatePendingError": 0,
    "NotReadyError": 0,
    "UnknownVersionError": 0,
    "GoneError": 0,
    "SteamError": 0,
    "SteamOpenError": 0,
    "SteamClosedError": 0,
    "_step": 0,
    "CancelledError": 0,
    "ModDBStoppedError": 0,
    "BrowserOnlyError": 0,
    "WrongFileError": 0,
    "HiddenFilesError": 0,
    "_do": 1,
    "note": 0,
    "_note": 0,
    "PresetError": 0,
    "ChangedOnDiskError": 0,
}


def shown_texts() -> set[str]:
    texts = {preset.description for preset in Library().presets() if preset.shipped}

    # The command line is English only.
    for file in set(SOURCE.rglob("*.py")) - {SOURCE / "cli.py"}:
        for node in ast.walk(ast.parse(file.read_text("utf-8"))):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                arguments = node.args[CALLS[name] : CALLS[name] + 1] if name in CALLS else []
            elif isinstance(node, ast.Dict) and (file.parent.name == "ui" or file.name == "errors.py"):
                arguments = node.values
            else:
                continue

            for argument in arguments:
                parts = [argument.body, argument.orelse] if isinstance(argument, ast.IfExp) else [argument]
                texts |= {
                    part.value
                    for part in parts
                    if isinstance(part, ast.Constant) and isinstance(part.value, str)
                }

    return texts


def test_each_shown_text_has_an_entry() -> None:
    assert shown_texts() - set(CHINESE) == set()
    assert {text for text, entry in CHINESE.items() if text.count("{}") != entry.count("{}")} == set()


def test_errors_are_translated(install: Install, tmp_path: Path) -> None:
    chinese, english = Translator("zh_TW"), Translator("en")
    (install.gamma / "ModOrganizer.ini").unlink()

    with pytest.raises(InstallError) as missing:
        install.enabled_mods()

    path = install.gamma / "ModOrganizer.ini"
    assert explain(missing.value, chinese) == f"找不到檔案：{path}"
    assert explain(missing.value, english) == str(missing.value) == f"missing file: {path}"

    with pytest.raises(PresetError) as malformed:
        Library().load(write(tmp_path / "bad.toml", b'name = "A"\n[wrong]\n'))

    assert explain(malformed.value, chinese).startswith("第 2 行：")
    assert (
        explain(OSError(errno.ENOSPC, "No space left on device", "a.ltx"), chinese) == "磁碟空間不足：a.ltx"
    )
