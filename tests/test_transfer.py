"""An export carries what the user made to another install, and damages nothing there."""

import json
import stat
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import AXR, USER, VALUES, write
from menus import BUILT_IN, add_script

from gamma_gui.core import archive, reshade, transfer
from gamma_gui.core.archive import ArchiveError
from gamma_gui.core.catalog import Catalog, Skip
from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import GameRunningError, RunningPrograms
from gamma_gui.core.install import Install
from gamma_gui.core.presets import Library, UnsavedChangesError, differences
from gamma_gui.core.reshade import Reshade
from gamma_gui.core.settings import Key, Settings
from gamma_gui.core.transfer import Import, ImportPlan, ImportResult, export_settings

INI = b"[GENERAL]\r\nEffectSearchPaths=.\\reshade-shaders\\Shaders\\\r\nPresetPath=.\\Stock.ini\r\n"
STOCK = b"Techniques=Lut@LUT.fx\r\n"
EDITED = b"Techniques=Lut@LUT.fx\r\nEdited=1\r\n"
COPY = ".Grok's Modpack Installer/G.A.M.M.A/modpack_patches/bin"
PRESET = b'name = "Mine"\n[mcm]\n"b/empty" = "1"\n'
FRAMELIMIT = b"        video/basic/framelimit           = "


class Side:
    """One computer with its own install and its own folders of the app."""

    def __init__(self, root: Path, patch: pytest.MonkeyPatch) -> None:
        self.root = root
        self._patch = patch
        self.install = Install.from_root(root / "game")
        self.bin = root / "game/anomaly/bin"
        self.use()
        write(
            self.install.anomaly / "appdata/user.ltx",
            USER + b"vid_mode 1920x1080\r\nrs_screenmode borderless\r\n",
        )
        write(
            root / "game/gamma/mods/Values" / VALUES,
            AXR.replace(b"[options]\r\n", b"[options]\r\n" + FRAMELIMIT + b"0\r\n"),
        )
        write(root / "game/gamma/ModOrganizer.ini", b"[General]\r\nselected_profile=@ByteArray(Main)\r\n")
        write(root / "game/gamma/profiles/Main/modlist.txt", b"+Values\r\n")
        add_script(self.install, "ui_options", BUILT_IN)

        for folder in (self.bin, root / "game/gamma" / COPY):
            write(folder / "dxgi.dll", b"MZ")
            write(folder / "ReShade.ini", INI)
            write(folder / "Stock.ini", STOCK)
            write(folder / "reshade-shaders/Shaders/LUT.fx", b"lut")

    def use(self) -> None:
        for name in ("CONFIG", "STATE", "DATA", "CACHE"):
            self._patch.setenv(f"XDG_{name}_HOME", str(self.root / name.lower()))

    def files(self) -> dict[str, bytes]:
        """The content of everything that an import can change."""
        folders = [self.root / "game", self.root / "config", self.root / "data"]

        return {
            str(path): path.read_bytes()
            for folder in folders
            for path in folder.rglob("*")
            if path.is_file() and path.name != "gamma-gui.id"
        }

    def change(self, old: bytes, new: bytes) -> None:
        for path in (self.install.user_ltx, self.install.axr_options):
            path.write_bytes(path.read_bytes().replace(old, new))

    def export(self) -> Path:
        self.use()
        target = self.root / "export.zip"
        target.unlink(missing_ok=True)
        export_settings(self.install, target)

        return target

    def open(self, file: Path) -> Import:
        self.use()

        return Import(Catalog.load(Settings.load(self.install)), file)

    def take(
        self, file: Path, devices: bool = False, reshade: bool = True
    ) -> tuple[ImportPlan, ImportResult]:
        work = self.open(file)
        plan = work.plan(devices)

        return plan, work.apply(plan, devices, reshade)


@pytest.fixture(autouse=True)
def built_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "built-in"
    write(folder / "reshade-presets/Zone.ini", b"Techniques=Z@Zone.fx\n")
    write(folder / "reshade-shaders/Shaders/Zone.fx", b"zone")
    monkeypatch.setattr(reshade, "BUILT_IN", folder)

    for module in (transfer, reshade, __import__("gamma_gui.core.settings", fromlist=["settings"])):
        monkeypatch.setattr(module, "running_programs", lambda: RunningPrograms(game=False, organizer=False))


@pytest.fixture
def old(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Side:
    return Side(tmp_path / "old", monkeypatch)


@pytest.fixture
def new(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Side:
    return Side(tmp_path / "new", monkeypatch)


def repack(file: Path, **entries: bytes | None) -> Path:
    """Copy an export with other content. None removes an entry."""
    changed = {name.replace("__", "/"): data for name, data in entries.items()}
    target = file.with_name("changed.zip")

    with zipfile.ZipFile(file) as source, zipfile.ZipFile(target, "w") as output:
        content = {name: source.read(name) for name in source.namelist()} | changed

        for name, data in content.items():
            if data is not None:
                output.writestr(name, data)

    return target


def test_export_holds_what_the_user_made(old: Side) -> None:
    old.use()
    write(Library().folder / "mine.toml", PRESET)
    write(Library().folder / "broken.toml", b"name = ")
    game = Reshade(old.install)
    game.install("Zone")
    write(old.bin / "reshade-presets/Zone.ini", EDITED)
    write(old.bin / "reshade-shaders/Shaders/Own.fx", b"own")

    with zipfile.ZipFile(old.export()) as file:
        content = {name: file.read(name) for name in file.namelist()}

    manifest = content.pop("manifest.json")
    assert content == {
        "settings/user.ltx": old.install.user_ltx.read_bytes(),
        "settings/axr_options.ltx": old.install.axr_options.read_bytes(),
        "presets/mine.toml": PRESET,
        "presets/broken.toml": b"name = ",
        "reshade/reshade-presets/Zone.ini": EDITED,
        "reshade/reshade-shaders/Shaders/Own.fx": b"own",
    }
    assert json.loads(manifest)["reshade"] == "Zone"
    assert str(old.root).encode() not in manifest


def test_export_leaves_out_what_an_import_refuses(old: Side) -> None:
    old.use()
    write(Library().folder / "mine.toml", PRESET)
    write(Library().folder / "MINE.toml", PRESET)

    with pytest.raises(ArchiveError, match=r"(?i)mine\.toml"):
        old.export()

    assert not list(old.root.glob("*.zip"))
    assert not list(old.root.glob(".*"))


def test_export_replaces_no_file(old: Side, monkeypatch: pytest.MonkeyPatch) -> None:
    old.use()
    target = write(old.root / "export.zip", b"mine")

    with pytest.raises(ArchiveError):
        export_settings(old.install, target)

    target.unlink()
    check = archive.read_archive

    def meanwhile(path: Path) -> archive.Archive:
        write(target, b"mine")

        return check(path)

    monkeypatch.setattr(archive, "read_archive", meanwhile)

    with pytest.raises(ArchiveError):
        export_settings(old.install, target)

    assert target.read_bytes() == b"mine"


def test_import_writes_after_the_preview(old: Side, new: Side) -> None:
    old.use()
    write(Library().folder / "mine.toml", PRESET)
    old.change(b"fov 80.", b"fov 95.")
    old.change(b"name \xcf", b"name \x98")
    file = old.export()
    before = new.files()
    work = new.open(file)
    plan = work.plan()

    assert new.files() == before
    assert {str(change.key): change.old for change in plan.changes} == {
        "user:fov": "80.",
        "user:name": "\u041f\u0440\u0438\udc98",
    }
    assert list(plan.presets) == ["mine.toml"]

    work.apply(plan)
    assert b"fov 95.\r\n" in new.install.user_ltx.read_bytes()
    assert (Library().folder / "mine.toml").read_bytes() == PRESET

    settings = Settings.load(new.install)
    assert len(settings.backups.list()) == 1
    settings.restore(settings.backups.list()[0])
    assert new.install.user_ltx.read_bytes() == before[str(new.install.user_ltx)]


def test_import_keeps_unsaved_changes(old: Side, new: Side) -> None:
    file = old.export()
    new.use()
    catalog = Catalog.load(Settings.load(new.install))
    catalog.settings.set(Key("user", "fov"), "70")

    with pytest.raises(UnsavedChangesError):
        Import(catalog, file).plan()

    assert catalog.settings.get(Key("user", "fov")) == "70"


def test_import_keeps_each_stored_value(old: Side) -> None:
    """The two copies of the frame limit differ, and stay different."""
    file = old.export()
    before = old.files()
    old.change(b"r__framelimit 100", b"r__framelimit 60")
    old.change(FRAMELIMIT + b"0", FRAMELIMIT + b"60")
    old.change(b"1920x1080", b"800x600")
    old.take(file, devices=True)

    assert {path: data for path, data in old.files().items() if path in before} == before


def test_import_adds_keys_and_replaces_bindings(old: Side, new: Side) -> None:
    old.change(b"[mcm]\r\n", b"[mcm]\r\n        a/added                          = 5\r\n")
    old.change(b"[options]\r\n", b"[temp]\r\n        state = 1\r\n \r\n[options]\r\n")
    old.change(b"bind left kLEFT\r\nbind_sec left kA\r\n", b"bind left kQ\r\nbind jump kSPACE\r\n")
    file = old.export()
    new.change(b"[mcm]\r\n", b"[mcm]\r\n        a/own                            = 6\r\n")
    plan, _ = new.take(file)
    settings = Settings.load(new.install)

    assert settings.get(Key("mcm", "a/added")) == "5"
    assert settings.get(Key("mcm", "a/own")) == "6"
    assert settings.get(Key("temp", "state")) is None
    assert [key.name for key in settings.keys("user") if key.name.startswith("bind")] == [
        "bind left",
        "bind jump",
    ]
    assert {str(change.key): change.new for change in plan.changes if change.key.area == "user"} == {
        "user:bind left": "kQ",
        "user:bind_sec left": None,
        "user:bind jump": "kSPACE",
    }

    # A preset cannot remove a binding, so it does not offer one.
    found = differences(Catalog.load(settings), settings.backups.list()[0])
    assert "bind_sec left" not in [change.key.name for change in found]


def test_import_without_bindings_leaves_them(old: Side, new: Side) -> None:
    old.change(b"bind left kLEFT\r\nbind_sec left kA\r\n", b"")
    new.take(old.export())

    assert new.install.user_ltx.read_bytes().count(b"bind") == 2


def test_import_skips_unknown_commands(old: Side, new: Side) -> None:
    old.change(b"fov 80.\r\n", b"fov 80.\r\nquit\r\ncfg_load other\r\n")
    before = new.files()
    plan, _ = new.take(old.export())

    assert [key.name for key in plan.unknown] == ["quit", "cfg_load"]
    assert new.install.user_ltx.read_bytes() == before[str(new.install.user_ltx)]


def test_device_values_need_the_switch(old: Side, new: Side) -> None:
    old.change(b"1920x1080", b"800x600")
    resolution = b"        video/basic/resolution           = 800x600\r\n"
    old.change(b"[options]\r\n", b"[options]\r\n" + resolution)
    file = old.export()
    plan, _ = new.take(file)

    assert {str(change.key) for change in plan.devices} == {"user:vid_mode", "options:video/basic/resolution"}
    assert b"vid_mode 1920x1080" in new.install.user_ltx.read_bytes()
    assert resolution not in new.install.axr_options.read_bytes()

    new.take(file, devices=True)
    assert b"vid_mode 800x600" in new.install.user_ltx.read_bytes()
    assert resolution in new.install.axr_options.read_bytes()


def test_import_keeps_both_versions(old: Side, new: Side) -> None:
    old.use()
    write(Library().folder / "mine.toml", PRESET)
    write(Library().folder / "other.toml", PRESET.replace(b"Mine", b"SSS High").replace(b'"1"', b'"2"'))
    write(old.bin / "Stock.ini", EDITED)
    file = old.export()
    new.use()
    own = PRESET.replace(b'"1"', b'"7"')
    write(Library().folder / "mine.toml", own)
    write(
        Library().folder / "mine-imported.toml",
        PRESET.replace(b"Mine", b"Mine (imported)").replace(b'"1"', b'"8"'),
    )
    new.take(file)
    found = {
        preset.name: preset.values[Key("mcm", "b/empty")]
        for preset in Library().presets()
        if not preset.shipped
    }

    assert found == {
        "Mine": "7",
        "Mine (imported)": "8",
        "Mine (imported 2)": "1",
        "SSS High (imported)": "2",
    }
    assert (new.bin / "Stock.ini").read_bytes() == STOCK
    assert Reshade(new.install).present_presets()["Stock (imported)"] == EDITED

    before = new.files()
    plan, result = new.take(file)
    assert plan.empty
    assert not result.saved
    assert new.files() == before


def link(file: Path) -> Path:
    target = file.with_name("link.zip")

    with zipfile.ZipFile(file) as source, zipfile.ZipFile(target, "w") as output:
        for name in source.namelist():
            output.writestr(name, source.read(name))

        entry = zipfile.ZipInfo("presets/link.toml")
        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
        output.writestr(entry, "/etc/passwd")

    return target


def twice(file: Path) -> Path:
    target = file.with_name("twice.zip")
    target.write_bytes(file.read_bytes())

    with zipfile.ZipFile(target, "a") as output, pytest.warns(UserWarning):
        output.writestr("manifest.json", b"{}")

    return target


def cut(file: Path) -> Path:
    return write(file.with_name("cut.zip"), file.read_bytes()[:-40])


MANIFEST = b'{"format": 1, "reshade": null, "added": false}'
UNSAFE: dict[str, Callable[[Path], Path]] = {
    "cut": cut,
    "link": link,
    "twice": twice,
    "format": lambda file: repack(file, **{"manifest.json": MANIFEST.replace(b"1", b"2")}),
    "manifest": lambda file: repack(file, **{"manifest.json": None}),
    "manifest-list": lambda file: repack(file, **{"manifest.json": b"[]"}),
    "settings": lambda file: repack(file, **{"settings/user.ltx": None}),
    "empty": lambda file: repack(file, **{"settings/user.ltx": b""}),
    "unknown": lambda file: repack(file, **{"other.txt": b""}),
    "outside": lambda file: repack(file, **{"presets/../../x.toml": b""}),
    "outside-shader": lambda file: repack(file, **{"reshade/reshade-shaders/Shaders/../../../x.fx": b""}),
    "absolute": lambda file: repack(file, **{"/x.toml": b""}),
    "deep-manifest": lambda file: repack(file, **{"manifest.json": b"[" * 200000}),
    "file-and-folder": lambda file: repack(
        file,
        **{"reshade/reshade-shaders/Shaders/a.fx": b"", "reshade/reshade-shaders/Shaders/A.fx/b.fx": b""},
    ),
    "no-preset": lambda file: repack(file, **{"reshade/reshade-presets/x.ini": b"[a]\n"}),
    "terminal-command": lambda file: repack(file, **{"presets/a\x9b31m.toml": b""}),
    "text-direction": lambda file: repack(file, **{"presets/a\u202e.toml": b""}),
    "preset-name": lambda file: repack(
        file, **{"manifest.json": MANIFEST.replace(b"null", b'"a\\u001b[31m"')}
    ),
    "case": lambda file: repack(file, **{"presets/a.toml": b"", "presets/A.toml": b""}),
    "program": lambda file: repack(file, **{"reshade/reshade-shaders/Shaders/x.dll": b""}),
    "ini": lambda file: repack(file, **{"reshade/reshade-presets/ReShade.ini": b"Techniques=\n"}),
    "user-section": lambda file: repack(file, **{"settings/axr_options.ltx": b"[user]\r\nquit = 1\r\n"}),
    "no-section": lambda file: repack(file, **{"settings/axr_options.ltx": b"quit = 1\r\n"}),
}


@pytest.mark.parametrize("kind", UNSAFE)
def test_import_rejects_unsafe_files(old: Side, new: Side, kind: str) -> None:
    file = UNSAFE[kind](old.export())
    before = new.files()

    with pytest.raises(ArchiveError):
        new.take(file)

    assert new.files() == before


def test_import_rejects_a_large_file(old: Side, new: Side, monkeypatch: pytest.MonkeyPatch) -> None:
    file = old.export()
    monkeypatch.setattr(archive, "_MAXIMUM_SIZE", 100)

    with pytest.raises(ArchiveError, match="large"):
        new.open(file)


def test_import_waits_for_the_game(old: Side, new: Side, monkeypatch: pytest.MonkeyPatch) -> None:
    old.use()
    write(Library().folder / "mine.toml", PRESET)
    monkeypatch.setattr(transfer, "running_programs", lambda: RunningPrograms(game=True, organizer=True))
    # The export works. No value differs, and only a preset is new.
    file = old.export()
    before = new.files()

    with pytest.raises(GameRunningError):
        new.take(file)

    assert new.files() == before


@pytest.mark.parametrize("ready", [False, True])
def test_import_adds_and_selects_the_reshade_preset(old: Side, new: Side, ready: bool) -> None:
    old.use()
    Reshade(old.install).install("Zone")
    write(old.bin / "reshade-presets/Zone.ini", EDITED)
    write(old.bin / "reshade-shaders/Shaders/Own.fx", b"own")
    write(old.bin / "reshade-shaders/Textures/own.png", b"png")
    file = old.export()
    new.use()

    if ready:
        Reshade(new.install).install("Stock")

    before = new.files()
    plan = new.open(file).plan()
    assert (plan.reshade, plan.needs_files) == ("Zone (imported)", True)
    new.take(file, reshade=False)
    assert {path: data for path, data in new.files().items() if path in before} == before

    _, result = new.take(file)
    game = Reshade(new.install)
    assert result.reshade_error is None
    assert (game.selected, game.state) == ("Zone (imported)", reshade.State.INSTALLED)
    assert (new.bin / "reshade-presets/Zone (imported).ini").read_bytes() == EDITED
    assert (new.bin / "reshade-shaders/Shaders/Own.fx").read_bytes() == b"own"

    game.remove()
    assert not (new.bin / "reshade-shaders/Textures").exists()
    assert {path: data for path, data in new.files().items() if "/bin/" in path} == {
        path: data.replace(b".\\reshade-presets\\Stock", b".\\Stock")
        for path, data in before.items()
        if "/bin/" in path and "reshade-presets" not in path and "Zone.fx" not in path
    }


def test_import_selects_the_same_content_under_another_name(old: Side, new: Side) -> None:
    write(old.bin / "Stock.ini", EDITED)
    file = old.export()
    new.use()
    write(Reshade(new.install).pack / "reshade-presets/Mine.ini", EDITED)
    _, result = new.take(file)

    assert result.reshade_error is None
    assert Reshade(new.install).selected == "Mine"


def test_import_only_selects_a_preset_of_gamma(old: Side, new: Side) -> None:
    write(new.bin / "Other.ini", b"Techniques=\n")
    write(new.bin / "ReShade.ini", INI.replace(b"Stock", b"Other"))
    _, result = new.take(old.export())

    assert result.reshade_error is None
    assert Reshade(new.install).selected == "Stock"
    assert not (new.bin / "reshade-presets").exists()


@pytest.mark.parametrize("problem", ["ini", "mod", "preset"])
def test_import_without_reshade_keeps_the_rest(old: Side, new: Side, problem: str) -> None:
    old.use()
    Reshade(old.install).install("Zone")
    old.change(b"fov 80.", b"fov 95.")
    file = old.export()

    if problem == "preset":
        # An active preset whose file is gone cannot be in the export.
        manifest = b'{"format": 1, "reshade": "Gone", "added": true}'
        file = repack(file, **{"manifest.json": manifest, "reshade/reshade-presets/Zone.ini": None})

    hidden = new.install.gamma / "overwrite/bin/ReShade.ini"

    if problem == "ini":
        (new.bin / "ReShade.ini").unlink()
    elif problem == "mod":
        write(hidden, INI)

    _, result = new.take(file)
    assert isinstance(result.reshade_error, AppError)
    assert b"fov 95." in new.install.user_ltx.read_bytes()

    if problem == "ini":
        write(new.bin / "ReShade.ini", INI)
    elif problem == "preset":
        write(new.bin / "Gone.ini", STOCK)
    else:
        hidden.unlink()

    _, result = new.take(file)
    assert result.reshade_error is None
    assert Reshade(new.install).selected == ("Gone" if problem == "preset" else "Zone")


def test_preview_marks_special_values(old: Side, new: Side) -> None:
    lines = (
        b"        player/damage                    = 9\r\n        player/name                      = x\r\n"
    )
    old.change(b"[options]\r\n", b"[options]\r\n" + lines)
    plan = new.open(old.export()).plan()

    assert plan.marked == {
        Key("options", "player/damage"): Skip.INVALID,
        Key("options", "player/name"): Skip.GAME_ONLY,
    }
    assert {change.key.name for change in plan.changes} >= {"player/damage", "player/name"}


def test_import_adds_a_preset_that_the_game_does_not_have(old: Side, new: Side) -> None:
    """The user copied a preset of the app by hand, so the export has no record of added files."""
    write(old.bin / "Zone.ini", b"Techniques=Z@Zone.fx\n")
    write(old.bin / "ReShade.ini", INI.replace(b"Stock", b"Zone"))
    _, result = new.take(old.export())

    assert result.reshade_error is None
    assert Reshade(new.install).selected == "Zone"
    assert (new.bin / "reshade-shaders/Shaders/Zone.fx").exists()


def test_export_without_the_copy_of_gamma(old: Side) -> None:
    write(old.bin / "reshade-shaders/Shaders/Own.fx", b"own")
    (old.root / "game/gamma" / COPY / "dxgi.dll").unlink()
    old.use()
    target = old.root / "export.zip"

    assert not export_settings(old.install, target)

    with zipfile.ZipFile(target) as file:
        assert not [name for name in file.namelist() if name.endswith(".fx")]


def test_export_holds_the_preset_that_the_game_uses(old: Side) -> None:
    """Without the files of the app, the game reads the preset beside ReShade.ini."""
    write(old.bin / "Stock.ini", EDITED)
    write(old.bin / "reshade-presets/Stock.ini", b"Techniques=\nUnused=1\n")
    write(old.bin / "Other.ini", EDITED)
    write(old.bin / "reshade-presets/Other.ini", b"Techniques=\nUnused=1\n")

    with zipfile.ZipFile(old.export()) as file:
        assert file.read("reshade/reshade-presets/Stock.ini") == EDITED
        assert file.read("reshade/reshade-presets/Other.ini") == EDITED


def test_import_selects_the_content_of_the_export(old: Side, new: Side) -> None:
    write(new.bin / "Stock.ini", EDITED)
    _, result = new.take(old.export())
    game = Reshade(new.install)

    assert result.reshade_error is None
    assert game.selected_path
    assert game.selected_path.read_bytes() == STOCK
    assert (new.bin / "Stock.ini").read_bytes() == EDITED


@pytest.mark.parametrize("length", [58, 80])
def test_import_finds_a_file_name_for_a_long_name(old: Side, new: Side, length: int) -> None:
    preset = PRESET.replace(b"Mine", b"b" * length)

    for number in range(3):
        old.use()
        write(Library().folder / "long.toml", preset.replace(b'"1"', b'"%d"' % number))
        new.take(old.export())

    values = {preset.values[Key("mcm", "b/empty")] for preset in Library().presets() if not preset.shipped}
    assert values == {"0", "1", "2"}


def test_import_keeps_files_that_the_app_cannot_read_or_that_differ(old: Side, new: Side) -> None:
    old.use()
    write(Library().folder / "broken.toml", b"name = ")
    write(old.bin / "reshade-shaders/Shaders/Own.fx", b"own")
    file = old.export()
    new.use()
    write(Library().folder / "broken.toml", b"other = ")
    (Library().folder / "folder.toml").mkdir()
    write(new.bin / "reshade-shaders/Shaders/Own.fx", b"mine")
    plan, _ = new.take(file)

    assert plan.kept == ["reshade-shaders/Shaders/Own.fx"]
    assert (new.bin / "reshade-shaders/Shaders/Own.fx").read_bytes() == b"mine"
    assert not list(Reshade(new.install).pack.rglob("*.fx"))
    assert (Library().folder / "broken.toml").read_bytes() == b"other = "
    assert (Library().folder / "broken (imported).toml").read_bytes() == b"name = "


def test_import_names_a_damaged_file(old: Side, new: Side) -> None:
    """Python raises many kinds of errors for damaged ZIP files."""
    data = old.export().read_bytes()
    messages = set()

    for place in range(0, len(data), 3):
        for change in (0xFF, 0x80):
            broken = bytearray(data)
            broken[place] ^= change

            try:
                archive.read_archive(write(old.root / "broken.zip", bytes(broken)))
            except ArchiveError as error:
                messages.add(str(error))

    assert "the file is damaged, or it is not a ZIP file" in messages


def test_a_stop_leaves_no_cut_preset(old: Side, new: Side, monkeypatch: pytest.MonkeyPatch) -> None:
    old.use()
    write(Library().folder / "mine.toml", PRESET)
    file = old.export()
    work = new.open(file)
    plan = work.plan()

    def stop(*_: object) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(Path, "replace", stop)
        work.apply(plan)

    assert not Library().files()[-1].name.startswith("mine")
    new.take(file)
    assert (Library().folder / "mine.toml").read_bytes() == PRESET


def test_a_message_holds_no_command_for_the_terminal(old: Side) -> None:
    file = repack(old.export(), **{"presets/\x1b[31mred.toml": b""})

    with pytest.raises(ArchiveError) as error:
        archive.read_archive(file)

    assert str(error.value).endswith("presets/\\x1b[31mred.toml")


def test_export_names_a_file_whose_name_is_no_text(old: Side) -> None:
    old.use()
    write(Library().folder / "a\udcff.toml", PRESET)

    with pytest.raises(ArchiveError, match=r"a\\xff\.toml"):
        old.export()


def test_import_leaves_out_a_file_below_a_file(old: Side, new: Side) -> None:
    """The one install has a folder where the other one has a shader."""
    old.use()
    Reshade(old.install).install("Zone")
    write(old.bin / "reshade-shaders/Shaders/Own.fx/x.fx", b"x")
    write(old.bin / "reshade-shaders/Shaders/Own2.fx", b"y")
    file = old.export()
    write(new.bin / "reshade-shaders/Shaders/Own.fx", b"mine")
    write(new.bin / "reshade-shaders/Shaders/Own2.fx/y.fx", b"mine")
    plan, result = new.take(file)

    assert result.reshade_error is None
    assert sorted(plan.kept) == ["reshade-shaders/Shaders/Own.fx/x.fx", "reshade-shaders/Shaders/Own2.fx"]
    assert Reshade(new.install).state is reshade.State.INSTALLED
