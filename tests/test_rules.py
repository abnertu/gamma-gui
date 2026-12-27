"""The rules that turn the definition of GAMMA and an archive into the files of a mod folder."""

import subprocess
import zipfile
from pathlib import Path

import pytest
from conftest import write

from gamma_gui.engine.archive import ArchiveFileError, list_archive
from gamma_gui.engine.definition import Definition, DefinitionError, read_definition
from gamma_gui.engine.plan import merge, plan_archive, read_fomod

MODDB = "https://www.moddb.com/addons/start/1"
HASH = "0123456789abcdef0123456789abcdef"


def line(title: str, *extra: str, url: str = MODDB, parts: str = "0", info: str = "https://info") -> str:
    return "\t".join([url, parts, " - Author", f" {title}", info, *extra])


def definition(*lines: str, names: str) -> Definition:
    return read_definition("\n".join([" Heading", *lines]), names)


def pack(folder: Path, name: str, files: dict[str, str], *options: str) -> Path:
    for path, text in files.items():
        write(folder / "content" / path, text.encode())

    command = ["7z", "a", *options, str(folder / name), "."]
    subprocess.run(command, cwd=folder / "content", check=True, capture_output=True)

    return folder / name


def planned(archive: Path, *parts: str, fomod: bytes | None = None) -> dict[str, str]:
    directives = read_fomod(fomod) if fomod else {}

    return {
        path: entry.name for path, entry in plan_archive(list_archive(archive), parts, directives).items()
    }


def test_a_line_belongs_to_the_full_name_before_the_title() -> None:
    result = definition(
        line("Sounds", url=f"{MODDB}0"),
        line("Sounds", url=f"{MODDB}1").replace(" - Author", " - Other"),
        line("Nowhere"),
        line("FDDA Redone Fixes"),
        line("Music", url="https://www.moddb.com/addons/start/222467", info="https://github.com/a/b"),
        line("Theme", url="https://www.moddb.com/addons/start/222467"),
        names="# note\r\n+1- Sounds - Other\r\n-2- Sounds - Someone\r\n+A_separator\r\n"
        "+FDDA Redone Fixes\r\n+Music - Author\r\n+Theme - Author\r\n+Own\r\n",
    )

    assert [(mod.folder, mod.url[-2:]) for mod in result.mods] == [
        ("1- Sounds - Other", "11"),
        ("2- Sounds - Someone", "10"),
        ("Theme - Author", "67"),
    ]
    assert result.separators == ["A_separator"]
    assert (result.states["1- Sounds - Other"], result.states["2- Sounds - Someone"]) == (True, False)


@pytest.mark.parametrize(
    ("extra", "name", "md5"),
    [
        ((), None, None),
        (("a.zip", HASH), "a.zip", HASH),
        ((f"a.zip {HASH}",), "a.zip", HASH),
        ((HASH,), None, HASH),
    ],
)
def test_a_line_can_name_the_file_and_its_hash(
    extra: tuple[str, ...], name: str | None, md5: str | None
) -> None:
    [mod] = definition(
        line("Mod", *extra, parts=r"\Main\Part:0 Core", info=" https://info"), names="+Mod"
    ).mods

    assert (mod.file_name, mod.md5, mod.info) == (name, md5, "https://info")
    assert mod.parts == ("Main/Part", "0 Core")


def test_an_archive_gives_only_its_game_folders(tmp_path: Path) -> None:
    files = {
        "gamedata/Configs/A.ltx": "keeps its case",
        "readme.txt": "no game file",
        "docs/gamedata/b.ltx": "no part of the mod",
        "Extra/GameData/Configs/B.LTX": "gets lowercase folders",
        "Extra/gamedata/configs/a.ltx": "wins over the root",
        "Extra/db": "a file, not a folder",
    }
    (tmp_path / "content/Extra/gamedata/empty").mkdir(parents=True)
    # Some authors give an archive a wrong extension.
    archive = pack(tmp_path, "mod.zip", files, "-t7z")
    assert planned(archive, "Extra", "Missing") == {
        "gamedata/Configs/A.ltx": "Extra/gamedata/configs/a.ltx",
        "gamedata/Configs/B.LTX": "Extra/GameData/Configs/B.LTX",
    }


def test_a_fomod_entry_moves_a_part(tmp_path: Path) -> None:
    fomod = rb"""<config><folder source="Options\Night" destination="gamedata\textures"/></config>"""
    archive = pack(tmp_path, "mod.7z", {"Options/Night/sky/a.dds": "a", "Options/Day/gamedata/b.dds": "b"})

    assert planned(archive, "Options/Night", "Options/Day", fomod=fomod) == {
        "gamedata/textures/sky/a.dds": "Options/Night/sky/a.dds",
        "gamedata/b.dds": "Options/Day/gamedata/b.dds",
    }


def test_a_backslash_separates_folders(tmp_path: Path) -> None:
    with zipfile.ZipFile(tmp_path / "mod.zip", "w") as file:
        file.writestr("Main\\gamedata\\a.ltx", "a")

    assert planned(tmp_path / "mod.zip", "Main") == {"gamedata/a.ltx": "Main\\gamedata\\a.ltx"}


def test_the_filter_of_the_anomaly_archive_is_known(tmp_path: Path) -> None:
    options = ["-m0=BCJ2", "-m1=LZMA:d16", "-m2=LZMA:d16", "-m3=LZMA:d16", "-mb0:1", "-mb0s1:2", "-mb0s2:3"]

    assert planned(pack(tmp_path, "mod.7z", {"db/a.db": "a"}, *options)) == {"db/a.db": "db/a.db"}


def test_a_later_layer_wins_also_in_another_case() -> None:
    assert merge([{"gamedata/UI/a": 1, "gamedata/b": 1}, {"gamedata/ui/A": 2, "gamedata/ui/c": 2}]) == {
        "gamedata/UI/a": 2,
        "gamedata/b": 1,
        "gamedata/UI/c": 2,
    }


@pytest.mark.parametrize(
    "bad",
    [
        line("Mod", url="https://example.org/a.zip"),
        line("Mod", url="http://github.com/a.zip"),
        line("Mod", url="https://github.com@example.org/a.zip"),
        line("Mod", parts="Main:../../outside"),
        line("Mod", f"../a.zip {HASH}"),
        "https://github.com/a\tb",
    ],
)
def test_an_unsafe_line_is_refused(bad: str) -> None:
    with pytest.raises(DefinitionError):
        definition(bad, names="+Mod")


@pytest.mark.parametrize("name", ["../Mod", "a/b", "C:", "..", "a\\b"])
def test_an_unsafe_mod_name_is_refused(name: str) -> None:
    with pytest.raises(DefinitionError):
        definition(names=f"+{name}")


@pytest.mark.parametrize("name", ["../a", "gamedata/../../a", "/etc/a", "..\\a", "C:\\a"])
def test_an_unsafe_archive_path_is_refused(tmp_path: Path, name: str) -> None:
    with zipfile.ZipFile(tmp_path / "mod.zip", "w") as file:
        file.writestr(name, "a")

    with pytest.raises(ArchiveFileError):
        list_archive(tmp_path / "mod.zip")


def test_an_unsafe_link_is_refused(tmp_path: Path) -> None:
    (tmp_path / "content/gamedata").mkdir(parents=True)
    (tmp_path / "content/gamedata/link").symlink_to("/etc")

    with pytest.raises(ArchiveFileError):
        list_archive(pack(tmp_path, "mod.7z", {}, "-snl"))


@pytest.mark.parametrize(
    "bad",
    [
        b'<config><folder source="a" destination="../b"/></config>',
        b'<!DOCTYPE a [<!ENTITY b "c">]><config><folder source="&b;" destination=""/></config>',
        b"<config>",
    ],
)
def test_an_unsafe_fomod_file_is_refused(bad: bytes) -> None:
    with pytest.raises(DefinitionError):
        read_fomod(bad)


def test_a_read_only_folder_is_not_a_file(tmp_path: Path) -> None:
    # A ZIP file marks each folder. A 7z file has only the attributes, "RD" for this one.
    (tmp_path / "content/gamedata/empty").mkdir(parents=True)
    (tmp_path / "content/gamedata/empty").chmod(0o555)

    assert planned(pack(tmp_path, "mod.7z", {"gamedata/a.ltx": "a"})) == {"gamedata/a.ltx": "gamedata/a.ltx"}
