"""The app adds the ReShade files, and takes away exactly what it added."""

import json
from functools import partial
from pathlib import Path

import pytest
from conftest import write

from gamma_gui.core import reshade
from gamma_gui.core.backups import state_folder
from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import GameRunningError, RunningPrograms
from gamma_gui.core.install import Install
from gamma_gui.core.reshade import HiddenFilesError, Reshade, State

INI = b"\xef\xbb\xbf[APP]\r\nPresetPath=y\r\n\r\n[GENERAL]\r\nEffectSearchPaths=.\\reshade-shaders\\Shaders\\PD80\\,.\\reshade-shaders\\Shaders\\\r\n"
INI += b"PresetPath=.\\Stock.ini\r\nStartupPresetPath=\r\n\r\n[INPUT]\r\nPresetPath=x\r\n\r\n"
STOCK = b"Techniques=Lut@LUT.fx,Tone@Tone.fx\r\n"
ZONE = b"PreprocessorDefinitions=\nTechniques=Clear@Clear.fx,Lut@LUT.fx\n\n[Clear.fx]\nAmount=1\n"


@pytest.fixture
def built_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The files that come with the app. Most tests need none."""
    folder = tmp_path / "built-in"
    monkeypatch.setattr(reshade, "BUILT_IN", folder)

    return folder


@pytest.fixture
def game(install: Install, built_in: Path, monkeypatch: pytest.MonkeyPatch) -> Reshade:
    monkeypatch.setattr(reshade, "running_programs", lambda: RunningPrograms(game=False, organizer=False))
    folder = install.anomaly / "bin"
    write(folder / "ReShade.ini", INI)
    write(folder / "Stock.ini", STOCK)
    write(folder / "alsoft.ini", b"[general]\n")
    write(folder / "reshade-shaders/Shaders/LUT.fx", b"lut")
    write(folder / "reshade-shaders/Shaders/PD80/Tone.fx", b"tone")

    return Reshade(install)


@pytest.fixture
def mod(install: Install) -> Path:
    folder = install.gamma / "mods/Off"
    write(folder / "bin/ReShade.ini", INI)
    write(folder / "bin/reshade-presets/Zone.ini", ZONE)
    write(folder / "bin/reshade-presets/Stock.ini", STOCK)
    write(folder / "bin/reshade-shaders/Shaders/Clear.fx", b"clear")
    write(folder / "bin/reshade-shaders/Shaders/Clear.fxh", b"header")
    write(folder / "bin/reshade-shaders/Textures/zone.png", b"\x89PNG")
    write(folder / "bin/reshade-shaders/Shaders/run.exe", b"MZ")

    return folder


def tree(folder: Path) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_import_copies_only_the_pack(game: Reshade, mod: Path) -> None:
    before = tree(mod)
    game.import_pack(mod)

    assert tree(mod) == before
    assert set(tree(game.pack)) == {
        "reshade-presets/Zone.ini",
        "reshade-shaders/Shaders/Clear.fx",
        "reshade-shaders/Shaders/Clear.fxh",
        "reshade-shaders/Textures/zone.png",
    }


def test_import_keeps_an_edited_preset(game: Reshade, mod: Path) -> None:
    edited = ZONE + b"Edited=1\n"
    write(game.pack / "reshade-presets/zone.ini", edited)
    game.import_pack(mod)

    assert (game.pack / "reshade-presets/zone.ini").read_bytes() == ZONE
    assert (game.pack / "originals/zone.ini").read_bytes() == edited

    for version in (b"A=1\n", b"A=2\n"):
        write(game.pack / "reshade-presets/zone.ini", ZONE + version)
        game.import_pack(mod)

    assert {path.read_bytes() for path in (game.pack / "originals").iterdir()} == {
        edited,
        ZONE + b"A=1\n",
        ZONE + b"A=2\n",
    }

    game.install("Zone")

    with pytest.raises(AppError):
        game.import_pack(mod)


def test_import_refuses_a_folder_without_a_pack(game: Reshade, tmp_path: Path) -> None:
    with pytest.raises(AppError):
        game.import_pack(write(tmp_path / "other/readme.txt", b"").parent)


def test_install_adds_files_and_changes_one_line(game: Reshade, mod: Path, install: Install) -> None:
    before = tree(install.anomaly / "bin")
    game.import_pack(mod)
    game.install("Zone")
    after = tree(install.anomaly / "bin")

    assert after.pop("ReShade.ini") == INI.replace(b".\\Stock.ini", b".\\reshade-presets\\Zone.ini")
    assert {name: data for name, data in after.items() if name in before} == {
        name: data for name, data in before.items() if name != "ReShade.ini"
    }
    assert set(after) - set(before) == {*tree(game.pack), "reshade-presets/Stock.ini"}
    assert (game.state, game.selected) == (State.INSTALLED, "Zone")


def test_install_stops_before_a_file_with_other_content(game: Reshade, mod: Path, install: Install) -> None:
    write(install.anomaly / "bin/reshade-shaders/Shaders/clear.fx", b"other")
    before = tree(install.anomaly / "bin")
    game.import_pack(mod)

    with pytest.raises(AppError, match=r"clear\.fx"):
        game.install("Zone")

    assert tree(install.anomaly / "bin") == before


def test_select_changes_one_line_and_names_missing_shaders(game: Reshade, install: Install) -> None:
    write(install.anomaly / "bin/Paid.ini", b"Techniques=A@Solaris.fx,Lut@LUT.fx\n")
    # ReShade does not search the folders below a search path.
    write(install.anomaly / "bin/reshade-shaders/Shaders/Other/Solaris.fx", b"")
    assert {preset.name: preset.missing for preset in game.presets()} == {"Stock": [], "Paid": ["Solaris.fx"]}

    game.select("Paid")

    assert (install.anomaly / "bin/ReShade.ini").read_bytes() == INI.replace(b"Stock", b"Paid")
    assert Reshade(install).selected == "Paid"


@pytest.mark.parametrize(
    "form", ["{bin}\\reshade-presets\\Zone.ini", ".\\RESHADE-presets\\zone.INI", "reshade-presets/Zone.ini"]
)
def test_select_in_the_game_counts(game: Reshade, mod: Path, install: Install, form: str) -> None:
    game.import_pack(mod)
    game.install("Stock")
    folder = install.anomaly / "bin"
    path = form.format(bin="Z:" + str(folder).replace("/", "\\"))
    (folder / "ReShade.ini").write_bytes(INI.replace(b".\\Stock.ini", path.encode()))

    game = Reshade(install)
    assert (game.state, game.selected) == (State.INSTALLED, "Zone")

    # Later, GAMMA restores its own file. The choice from the game is the last one.
    (folder / "ReShade.ini").write_bytes(INI)
    game.repair()
    assert game.selected == "Zone"


def test_select_waits_for_the_game(
    game: Reshade, mod: Path, install: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    game.import_pack(mod)
    before = tree(install.anomaly / "bin")
    monkeypatch.setattr(reshade, "running_programs", lambda: RunningPrograms(game=True, organizer=True))

    for action in (partial(game.select, "Stock"), partial(game.install, "Zone"), game.repair, game.remove):
        with pytest.raises(GameRunningError):
            action()

    assert tree(install.anomaly / "bin") == before


def test_remove_restores_the_folder_and_keeps_edits(game: Reshade, mod: Path, install: Install) -> None:
    before = tree(install.anomaly / "bin")
    game.import_pack(mod)
    game.install("Zone")
    edited = install.anomaly / "bin/reshade-presets/Zone.ini"
    edited.write_bytes(ZONE.replace(b"Amount=1", b"Amount=2"))
    own = write(install.anomaly / "bin/reshade-presets/Mine.ini", b"Techniques=Lut@LUT.fx\n")

    # A new start of the app.
    game = Reshade(install)
    game.remove()

    assert tree(install.anomaly / "bin") == before
    assert not own.parent.exists()
    assert game.state is State.NONE
    assert b"Amount=2" in (game.pack / "reshade-presets/Zone.ini").read_bytes()
    # The user made this one in the game.
    assert (game.pack / "reshade-presets/Mine.ini").exists()


def test_repair_after_an_update_of_gamma(game: Reshade, mod: Path, install: Install) -> None:
    folder = install.anomaly / "bin"
    game.import_pack(mod)
    game.install("Zone")
    (folder / "reshade-presets/Zone.ini").write_bytes(ZONE + b"Edited=1\n")
    (folder / "ReShade.ini").write_bytes(INI)
    (folder / "reshade-shaders/Shaders/Clear.fx").unlink()

    game = Reshade(install)
    assert game.state is State.DAMAGED
    game.repair()

    assert (Reshade(install).state, game.selected) == (State.INSTALLED, "Zone")
    assert (folder / "reshade-shaders/Shaders/Clear.fx").read_bytes() == b"clear"
    assert (folder / "reshade-presets/Zone.ini").read_bytes() == ZONE + b"Edited=1\n"


def test_remove_leaves_files_that_gamma_replaced(game: Reshade, mod: Path, install: Install) -> None:
    game.import_pack(mod)
    game.install("Zone")
    shader = install.anomaly / "bin/reshade-shaders/Shaders/Clear.fx"
    shader.write_bytes(b"from gamma")
    game.repair()
    game.remove()

    assert shader.read_bytes() == b"from gamma"


@pytest.mark.parametrize("finish", ["repair", "remove"])
@pytest.mark.parametrize("stop", range(1, 9))
def test_repair_or_remove_after_a_stop(
    game: Reshade, mod: Path, install: Install, monkeypatch: pytest.MonkeyPatch, stop: int, finish: str
) -> None:
    before = tree(install.anomaly / "bin")
    game.import_pack(mod)
    calls = 0
    replace = Path.replace

    def stopping(path: Path, target: Path) -> Path:
        nonlocal calls
        calls += 1

        if calls == stop:
            raise KeyboardInterrupt

        return replace(path, target)

    monkeypatch.setattr(Path, "replace", stopping)

    with pytest.raises(KeyboardInterrupt):
        game.install("Zone")

    monkeypatch.undo()
    monkeypatch.setenv("XDG_DATA_HOME", str(game.pack.parents[2]))
    monkeypatch.setenv("XDG_STATE_HOME", str(install.anomaly.parents[1] / "state"))
    monkeypatch.setattr(reshade, "running_programs", lambda: RunningPrograms(game=False, organizer=False))
    game = Reshade(install)

    if finish == "remove" or game.state is State.NONE:
        game.remove()
        assert tree(install.anomaly / "bin") == before
    else:
        game.repair()
        assert (game.state, game.selected) == (State.INSTALLED, "Zone")


@pytest.mark.parametrize("stop", range(1, 6))
def test_remove_finishes_after_a_stop(
    game: Reshade, mod: Path, install: Install, monkeypatch: pytest.MonkeyPatch, stop: int
) -> None:
    before = tree(install.anomaly / "bin")
    game.import_pack(mod)
    game.install("Zone")
    calls = 0
    unlink = Path.unlink

    def stopping(path: Path, missing_ok: bool = False) -> None:
        nonlocal calls
        calls += not missing_ok

        if calls == stop and not missing_ok:
            raise KeyboardInterrupt

        unlink(path, missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", stopping)

        with pytest.raises(KeyboardInterrupt):
            game.remove()

    game = Reshade(install)
    assert game.state is State.DAMAGED
    game.remove()
    assert tree(install.anomaly / "bin") == before


@pytest.mark.parametrize("name", ["ReShade.ini", "reshade-presets/A.ini", "reshade-shaders/Shaders/Clear.fx"])
@pytest.mark.parametrize("holder", ["mods/Values", "overwrite"])
def test_hidden_files_are_not_changed(
    game: Reshade, mod: Path, install: Install, holder: str, name: str
) -> None:
    game.import_pack(mod)
    before = tree(install.anomaly / "bin")
    write(install.gamma / holder / "bin" / name, INI)

    assert game.hidden_by == Path(holder).name

    for action in (partial(game.select, "Stock"), partial(game.install, "Stock"), game.repair):
        with pytest.raises(HiddenFilesError):
            action()

    assert tree(install.anomaly / "bin") == before


def test_remove_keeps_the_presets_that_were_there(game: Reshade, mod: Path, install: Install) -> None:
    folder = install.anomaly / "bin"
    write(folder / "reshade-presets/Mine.ini", STOCK)
    write(folder / "reshade-presets/Zone.ini", ZONE)
    write(folder / "ReShade.ini", INI.replace(b"PresetPath=.\\Stock.ini\r\n", b""))
    before = tree(folder)
    game.import_pack(mod)
    game.install()
    assert game.state is State.INSTALLED

    game.remove()
    assert tree(folder) == before
    assert not (game.pack / "reshade-presets/Mine.ini").exists()

    # An edit of the user does not stop the next install, and stays.
    write(folder / "reshade-presets/Zone.ini", STOCK)
    before = tree(folder)
    game.install()
    game.remove()
    assert tree(folder) == before


def test_a_record_of_a_newer_version_still_works(game: Reshade, mod: Path, install: Install) -> None:
    before = tree(install.anomaly / "bin")
    game.import_pack(mod)
    game.install("Zone")
    record = next(state_folder().glob("reshade/*.json"))
    record.write_text(json.dumps(json.loads(record.read_text()) | {"later": 1}))

    Reshade(install).remove()
    assert tree(install.anomaly / "bin") == before


def test_install_works_with_an_active_preset_that_the_app_does_not_have(
    game: Reshade, mod: Path, install: Install
) -> None:
    write(install.anomaly / "bin/mine/Mine.ini", ZONE)
    write(install.anomaly / "bin/ReShade.ini", INI.replace(b".\\Stock.ini", b".\\mine\\Mine.ini"))
    game.import_pack(mod)
    game.install()

    assert game.state is State.INSTALLED
    game.remove()
    assert Reshade(install).selected == "Mine"


def test_remove_works_without_reshade(game: Reshade, mod: Path, install: Install) -> None:
    game.import_pack(mod)
    before = tree(install.anomaly / "bin")
    game.install("Zone")
    (install.anomaly / "bin/ReShade.ini").unlink()

    Reshade(install).remove()
    del before["ReShade.ini"]
    assert tree(install.anomaly / "bin") == before


def test_a_pack_wins_over_a_preset_of_gamma(game: Reshade, install: Install) -> None:
    write(game.pack / "reshade-presets/Stock.ini", ZONE)
    game.install("Stock")

    assert (install.anomaly / "bin/reshade-presets/Stock.ini").read_bytes() == ZONE
    assert (install.anomaly / "bin/Stock.ini").read_bytes() == STOCK


def test_a_folder_with_the_name_of_a_shader_is_no_shader(game: Reshade, install: Install) -> None:
    shaders = install.anomaly / "bin/reshade-shaders/Shaders"
    (shaders / "Tone.fx").mkdir()
    (shaders / "Gone.fx").symlink_to("nothing")

    assert [preset.missing for preset in game.presets()] == [[]]


def test_install_adds_the_built_in_files(game: Reshade, mod: Path, built_in: Path, install: Install) -> None:
    write(built_in / "reshade-presets/ZONE.ini", b"Techniques=A@A.fx\n")
    write(built_in / "reshade-presets/Own.ini", b"Techniques=A@A.fx,B@LUT.fx\n")
    write(built_in / "reshade-shaders/Shaders/A.fx", b"a")
    write(built_in / "reshade-shaders/Shaders/lut.fx", b"another version")
    before = tree(install.anomaly / "bin")
    game.import_pack(mod)
    game.install("Own")
    after = tree(install.anomaly / "bin")

    # The preset of the user wins, and a shader of the game stays.
    assert after["reshade-presets/Zone.ini"] == ZONE
    assert "reshade-presets/ZONE.ini" not in after
    assert after["reshade-shaders/Shaders/LUT.fx"] == b"lut"
    assert "reshade-shaders/Shaders/lut.fx" not in after
    assert [preset.missing for preset in game.presets() if preset.name == "Own"] == [[]]

    game.remove()
    assert tree(install.anomaly / "bin") == before


def test_missing_names_a_texture_only_when_a_shader_uses_it(game: Reshade, install: Install) -> None:
    folder = install.anomaly / "bin"
    write(
        folder / "ReShade.ini",
        INI.replace(b"PresetPath=.", b"TextureSearchPaths=.\\Tex\\\r\nPresetPath=.", 1),
    )
    write(folder / "reshade-shaders/Shaders/LUT.fx", b"source = LUT_NAME")
    write(folder / "Tex/Here.png", b"")
    top = b'PreprocessorDefinitions=LUT_NAME="gone.png",OTHER="unused.png"\nTechniques=L@LUT.fx\n'
    write(folder / "Gone.ini", top)
    write(folder / "Here.ini", top + b'[LUT.fx]\nPreprocessorDefinitions=LUT_NAME="here.PNG"\n')
    write(
        folder / "Mixed.ini",
        top.replace(b"gone", b"here") + b'[Tone.fx]\nPreprocessorDefinitions=LUT_NAME="x.png"\n',
    )
    write(
        folder / "Off.ini", top.replace(b"L@LUT.fx", b"T@Tone.fx") + b"[LUT.fx]\nPreprocessorDefinitions=0\n"
    )

    assert {preset.name: preset.missing for preset in game.presets()} == {
        "Gone": ["gone.png"],
        "Here": [],
        "Mixed": [],
        "Off": [],
        "Stock": [],
    }


def test_missing_names_nothing_that_the_app_ships(
    game: Reshade, install: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each Zone preset gets its shaders and textures from the app or from GAMMA."""
    monkeypatch.setattr(reshade, "BUILT_IN", Path(reshade.__file__).parents[1] / "reshade")
    folder = install.anomaly / "bin"
    textures = b"[GENERAL]\r\nTextureSearchPaths=.\\reshade-shaders\\Textures\\\r\n"
    write(folder / "ReShade.ini", INI.replace(b"[GENERAL]\r\n", textures))

    # GAMMA has these.
    for name in ("02_Bloom", "04_Color_Balance", "04_Contrast_Brightness_Saturation", "06_Film_Grain"):
        write(folder / f"reshade-shaders/Shaders/PD80/PD80_{name}.fx", b"")

    write(folder / "reshade-shaders/Shaders/qUINT_deband.fx", b"")
    game.install("DeepZone")

    assert {preset.name: preset.missing for preset in game.presets() if "Zone" in preset.name} == {
        "CineZone": [],
        "ClearZone": [],
        "DeepZone": [],
        "OptimalZone": [],
        "VividZone": [],
    }
