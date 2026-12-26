"""The app brings back the ReShade of GAMMA, and loses nothing that the user changed."""

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import write

from gamma_gui.core import reshade
from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import GameRunningError, RunningPrograms
from gamma_gui.core.install import Install
from gamma_gui.core.reinstall import Original
from gamma_gui.core.reshade import HiddenFilesError, Reshade, State

INI = b"[GENERAL]\r\nEffectSearchPaths=.\\reshade-shaders\\Shaders\\\r\nPresetPath=.\\Stock.ini\r\n"
EDITED = b"Techniques=Lut@LUT.fx\r\nEdited=1\r\n"
FILES = {
    "dxgi.dll": b"MZ",
    "d3d9.dll": b"MZ9",
    "Stock.ini": b"Techniques=Lut@LUT.fx\r\n",
    "Other.ini": b"Techniques=Tone@Tone.fx\r\n",
    "reshade-shaders/Shaders/LUT.fx": b"lut",
    "reshade-shaders/Shaders/PD80/Tone.fx": b"tone",
    "reshade-shaders/Textures/dummy": b"",
}
# These belong to the game and to other parts of GAMMA.
FOREIGN = {"AnomalyDX11.exe": b"exe", "sl.common.dll": b"sl", "alsoft.ini": b"[general]\n"}


@pytest.fixture(autouse=True)
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path / "built-in/reshade-presets/Zone.ini", b"Techniques=Z@Zone.fx\n")
    write(tmp_path / "built-in/reshade-shaders/Shaders/Zone.fx", b"zone")
    monkeypatch.setattr(reshade, "BUILT_IN", tmp_path / "built-in")
    monkeypatch.setattr(reshade, "running_programs", lambda: RunningPrograms(game=False, organizer=False))


@pytest.fixture
def copy(install: Install) -> Path:
    folder = install.gamma / ".Grok's Modpack Installer/G.A.M.M.A/modpack_patches/bin"

    for name, data in (FILES | FOREIGN | {"ReShade.ini": INI}).items():
        write(folder / name, data)

    return folder


@pytest.fixture
def folder(install: Install, copy: Path) -> Path:
    base = install.anomaly / "bin"

    for name, data in (FILES | {"ReShade.ini": INI}).items():
        write(base / name, data)

    for name in FOREIGN:
        write(base / name, b"changed")

    return base


def original(install: Install) -> Original:
    return Original(Reshade(install))


def tree(folder: Path) -> dict[str, bytes]:
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_check_lists_missing_and_changed_files(install: Install, folder: Path) -> None:
    Reshade(install).install("Zone")
    write(folder / "ReShade.ini", (folder / "ReShade.ini").read_bytes() + b"[INPUT]\r\nKeyMenu=1\r\n")
    write(folder / "reshade-presets/Stock.ini", EDITED)
    write(folder / "reshade-shaders/Shaders/Own.fx", b"own")
    found = original(install).check()
    assert (found.missing, found.changed) == ([], [])

    write(folder / "dxgi.dll", b"MZ new")
    write(folder / "Stock.ini", EDITED)
    write(folder / "ReShade.ini", b"")
    (folder / "d3d9.dll").unlink()
    (folder / "reshade-shaders/Shaders/PD80/Tone.fx").unlink()
    found = original(install).check()
    assert found.missing == ["d3d9.dll", "reshade-shaders/Shaders/PD80/Tone.fx"]
    assert found.changed == ["dxgi.dll", "ReShade.ini", "Stock.ini"]

    (folder / "ReShade.ini").unlink()
    assert "ReShade.ini" in original(install).check().missing


def test_a_name_in_another_case_is_the_same_file(install: Install, folder: Path) -> None:
    (folder / "reshade-shaders").rename(folder / "Reshade-Shaders")
    (folder / "Reshade-Shaders/Shaders/PD80/Tone.fx").unlink()
    work = original(install)
    assert work.check().missing == ["reshade-shaders/Shaders/PD80/Tone.fx"]

    work.add_missing()
    assert not (folder / "reshade-shaders").exists()
    assert (folder / "Reshade-Shaders/Shaders/PD80/Tone.fx").read_bytes() == b"tone"


def test_repair_adds_only_missing_files(install: Install, folder: Path) -> None:
    write(folder / "Stock.ini", EDITED)
    before = tree(folder)
    (folder / "dxgi.dll").unlink()
    (folder / "reshade-shaders/Shaders/LUT.fx").unlink()

    assert original(install).add_missing() == ["dxgi.dll", "reshade-shaders/Shaders/LUT.fx"]
    assert tree(folder) == before

    # The repair of the app's own files adds none of GAMMA.
    Reshade(install).install("Zone")
    (folder / "dxgi.dll").unlink()
    (folder / "reshade-shaders/Shaders/Zone.fx").unlink()
    Reshade(install).repair()
    assert (folder / "reshade-shaders/Shaders/Zone.fx").exists()
    assert not (folder / "dxgi.dll").exists()


def damage(install: Install, folder: Path) -> None:
    write(folder / "dxgi.dll", b"MZ new")
    write(folder / "Stock.ini", EDITED)
    write(folder / "reshade-shaders/Shaders/LUT.fx", b"my lut")
    write(folder / "reshade-shaders/Shaders/Own.fx", b"own")
    (folder / "d3d9.dll").unlink()


def test_reinstall_restores_the_files_of_gamma(install: Install, folder: Path) -> None:
    game = Reshade(install)
    game.install("Zone")
    write(folder / "ReShade.ini", (folder / "ReShade.ini").read_bytes() + b"[INPUT]\r\nKeyMenu=1\r\n")
    ini = (folder / "ReShade.ini").read_bytes()
    damage(install, folder)
    (folder / "reshade-shaders/Shaders/Zone.fx").unlink()
    result = original(install).reinstall()
    now = tree(folder)

    assert now.items() >= (FILES | dict.fromkeys(FOREIGN, b"changed")).items()
    assert now["ReShade.ini"] == ini
    assert now["reshade-shaders/Shaders/Own.fx"] == b"own"
    assert now["reshade-shaders/Shaders/Zone.fx"] == b"zone"
    assert now["reshade-presets/Stock (edited).ini"] == EDITED
    assert result.folder
    assert tree(result.folder) == {"dxgi.dll": b"MZ new", "reshade-shaders/Shaders/LUT.fx": b"my lut"}
    assert (result.edited, result.inactive) == (["Stock (edited)"], None)

    game = Reshade(install)
    assert (game.state, game.selected) == (State.INSTALLED, "Zone")
    assert "Stock (edited)" in [preset.name for preset in game.presets()]
    assert "reshade-presets/Stock (edited).ini" in game.user_files()[0]

    # A second edit gets the next name, and the same content does not.
    write(folder / "Stock.ini", EDITED + b"More=1\r\n")
    write(folder / "Other.ini", FILES["Other.ini"] + b"More=1\r\n")
    assert original(install).reinstall().edited == ["Other (edited)", "Stock (edited 2)"]
    write(folder / "Stock.ini", EDITED)
    assert original(install).reinstall().edited == ["Stock (edited)"]


def test_reinstall_selects_an_edited_preset(install: Install, folder: Path) -> None:
    damage(install, folder)
    result = original(install).reinstall()
    game = Reshade(install)

    # Without the files of the app in the game, the folder of GAMMA gets no other preset.
    assert (result.inactive, game.selected, game.state) == ("Stock (edited)", "Stock", State.NONE)
    assert not (folder / "reshade-presets").exists()

    game.install("Stock (edited)")
    assert (folder / "reshade-presets/Stock (edited).ini").read_bytes() == EDITED

    # The user picks the file of GAMMA in the game and edits it there.
    write(folder / "Other.ini", FILES["Other.ini"] + b"More=1\r\n")
    write(folder / "ReShade.ini", INI.replace(b"Stock", b"Other"))
    result = original(install).reinstall()
    assert (result.inactive, Reshade(install).selected) == (None, "Other (edited)")


@pytest.mark.parametrize("data", [None, b"", b"[INPUT]\r\n"])
def test_reinstall_writes_a_damaged_ini(install: Install, folder: Path, data: bytes | None) -> None:
    Reshade(install).install("Zone")

    if data is None:
        (folder / "ReShade.ini").unlink()
    else:
        write(folder / "ReShade.ini", data)

    original(install).reinstall()
    assert (folder / "ReShade.ini").read_bytes() == INI.replace(b".\\Stock", b".\\reshade-presets\\Zone")
    assert Reshade(install).state is State.INSTALLED


def test_a_preset_without_techniques_goes_to_the_replaced_files(install: Install, folder: Path) -> None:
    write(folder / "Stock.ini", b"broken")
    result = original(install).reinstall()

    assert result.folder
    assert tree(result.folder) == {"Stock.ini": b"broken"}
    assert (result.edited, result.inactive) == ([], None)


@pytest.mark.parametrize("action", ["add_missing", "reinstall"])
def test_the_files_of_gamma_stay_after_a_remove(
    install: Install, folder: Path, tmp_path: Path, action: str
) -> None:
    """The app had to add a shader that GAMMA has too. After a reinstall, it belongs to GAMMA."""
    write(tmp_path / "built-in/reshade-shaders/Shaders/LUT.fx", b"lut")
    (folder / "reshade-shaders/Shaders/LUT.fx").unlink()
    Reshade(install).install("Zone")
    (folder / "reshade-shaders/Shaders/LUT.fx").unlink()
    getattr(original(install), action)()
    Reshade(install).remove()

    assert tree(folder).items() >= FILES.items()


CALLS = {"replace": 2, "unlink": 1, "write_bytes": 1}


def stop_at(monkeypatch: pytest.MonkeyPatch, number: int) -> Callable[[], int]:
    """Stop the app at the write, replace or delete with this number."""
    count = 0

    def wrap(name: str) -> Callable[..., Any]:
        real = getattr(Path, name)

        def call(path: Path, *values: Any, **options: Any) -> Any:
            nonlocal count
            count += 1

            if count == number:
                raise KeyboardInterrupt

            return real(path, *values, **options)

        return call

    for name in CALLS:
        monkeypatch.setattr(Path, name, wrap(name))

    return lambda: count


def stops(run: Callable[[pytest.MonkeyPatch, int], bool]) -> int:
    """Run with a stop at each step, until no step is left."""
    number = 1

    while run(pytest.MonkeyPatch(), number):
        number += 1

    return number - 1


def interrupted(patch: pytest.MonkeyPatch, number: int, action: Callable[[], object]) -> bool:
    with patch.context() as inner:
        stop_at(inner, number)

        try:
            action()
        except KeyboardInterrupt:
            return True

        return False


def reset(folder: Path, files: dict[str, bytes]) -> None:
    shutil.rmtree(folder, ignore_errors=True)

    for name, data in files.items():
        write(folder / name, data)


def test_repair_finishes_after_a_stop(install: Install, folder: Path) -> None:
    complete = tree(folder)
    names = ["dxgi.dll", "reshade-shaders/Shaders/LUT.fx"]

    def run(patch: pytest.MonkeyPatch, number: int) -> bool:
        reset(folder, {name: data for name, data in complete.items() if name not in names})
        stopped = interrupted(patch, number, original(install).add_missing)
        original(install).add_missing()
        assert tree(folder) == complete

        return stopped

    assert stops(run) >= 4


def test_reinstall_finishes_after_a_stop(install: Install, folder: Path, tmp_path: Path) -> None:
    Reshade(install).install("Zone")
    write(folder / "ReShade.ini", INI)
    damage(install, folder)
    states = [tmp_path / "state", tmp_path / "data", folder]
    start = [tree(place) for place in states]
    seen = set()

    def run(patch: pytest.MonkeyPatch, number: int) -> bool:
        for place, files in zip(states, start, strict=True):
            reset(place, files)

        stopped = interrupted(patch, number, original(install).reinstall)
        result = original(install).reinstall()
        game = Reshade(install)

        if result.folder is None:
            # The stop came after the last change, so the second run had nothing to do.
            assert not list((tmp_path / "state").rglob("*.pending"))
            seen.add("nothing left")
            result = result.__class__(next(iter(original(install).folders())), ["Stock (edited)"], None)

        assert result.folder
        assert tree(result.folder) == {"dxgi.dll": b"MZ new", "reshade-shaders/Shaders/LUT.fx": b"my lut"}
        assert len(original(install).folders()) == 1
        assert result.edited == ["Stock (edited)"]
        assert game.present_presets()["Stock (edited)"] == EDITED
        assert (game.state, game.selected) == (State.INSTALLED, "Stock (edited)")
        assert tree(folder).items() >= FILES.items()
        assert not [name for name in tree(folder) if name.endswith(".gamma-gui")]

        return stopped

    assert stops(run) >= 15


def stopped_reinstall(install: Install, folder: Path, last: bool) -> None:
    """Edit the active preset, then stop a reinstall after its record, or before the record goes away."""
    Reshade(install).install("Zone")
    write(folder / "ReShade.ini", INI)
    write(folder / "Stock.ini", EDITED)
    unlink, store = Path.unlink, Reshade.disown

    def stop_unlink(path: Path, missing_ok: bool = False) -> None:
        if path.suffix == ".pending":
            raise KeyboardInterrupt

        unlink(path, missing_ok)

    def stop_disown(*_: object) -> None:
        raise KeyboardInterrupt

    with pytest.MonkeyPatch().context() as patch, pytest.raises(KeyboardInterrupt):
        if last:
            patch.setattr(Path, "unlink", stop_unlink)
        else:
            patch.setattr(Reshade, "disown", stop_disown)

        original(install).reinstall()

    assert (Path.unlink, Reshade.disown) == (unlink, store)


def test_a_restored_file_after_a_stop_does_not_block(install: Install, folder: Path) -> None:
    stopped_reinstall(install, folder, last=False)
    write(folder / "Stock.ini", FILES["Stock.ini"])
    result = original(install).reinstall()

    assert (result.folder, result.edited, result.inactive) == (None, [], None)
    assert Reshade(install).state is State.INSTALLED


def test_a_choice_after_a_stop_stays(install: Install, folder: Path) -> None:
    stopped_reinstall(install, folder, last=True)
    Reshade(install).select("Zone")
    original(install).reinstall()

    assert Reshade(install).selected == "Zone"


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"[]",
        b'{"folder": "x", "edited": [], "later": 1}',
        b'{"folder": null, "edited": [], "active": null, "source": null}',
        b'{"folder": "../x", "edited": [], "active": null, "source": null}',
        b'{"folder": "x", "edited": [1], "active": null, "source": null}',
    ],
)
def test_a_damaged_record_does_not_block(install: Install, folder: Path, tmp_path: Path, data: bytes) -> None:
    stopped_reinstall(install, folder, last=False)
    next((tmp_path / "state").rglob("*.pending")).write_bytes(data)

    assert original(install).reinstall().edited == ["Stock (edited)"]
    assert (folder / "Stock.ini").read_bytes() == FILES["Stock.ini"]


def test_a_link_does_not_lead_out_of_the_game(install: Install, folder: Path, tmp_path: Path) -> None:
    outside = write(tmp_path / "mine/dxgi.dll", b"newer")
    (folder / "dxgi.dll").unlink()
    (folder / "dxgi.dll").symlink_to(outside)
    (folder / "d3d9.dll").unlink()
    (folder / "d3d9.dll").symlink_to(tmp_path / "gone")
    work = original(install)

    assert (work.check().missing, work.check().changed) == (["d3d9.dll"], ["dxgi.dll"])
    work.reinstall()
    assert outside.read_bytes() == b"newer"
    assert not (tmp_path / "gone").exists()
    assert tree(folder).items() >= FILES.items()
    assert not (folder / "dxgi.dll").is_symlink()


@pytest.mark.parametrize("name", ["dxgi.dll", "reshade-shaders"])
@pytest.mark.parametrize("action", ["add_missing", "reinstall"])
def test_a_wrong_kind_of_file_is_named(install: Install, folder: Path, name: str, action: str) -> None:
    if name == "dxgi.dll":
        (folder / name).unlink()
        write(folder / name / "x", b"")
    else:
        shutil.rmtree(folder / name)
        write(folder / name, b"")

    before = tree(folder)
    assert original(install).check()

    with pytest.raises(AppError, match=name):
        getattr(original(install), action)()

    assert tree(folder) == before


@pytest.mark.parametrize("action", ["add_missing", "reinstall"])
@pytest.mark.parametrize("reason", ["game", "mod", "library", "copy"])
def test_reinstall_changes_nothing_when_blocked(
    install: Install, folder: Path, copy: Path, monkeypatch: pytest.MonkeyPatch, action: str, reason: str
) -> None:
    damage(install, folder)
    error: type[Exception] = HiddenFilesError

    if reason == "game":
        monkeypatch.setattr(reshade, "running_programs", lambda: RunningPrograms(game=True, organizer=True))
        error = GameRunningError
    elif reason == "mod":
        write(install.gamma / "overwrite/bin/ReShade.ini", INI)
    elif reason == "library":
        write(install.gamma / "overwrite/bin/dxgi.dll", b"MZ")
    else:
        (copy / "dxgi.dll").unlink()
        error = AppError
        assert not original(install).available
        assert original(install).check().missing == []

    before = tree(folder)

    with pytest.raises(error):
        getattr(original(install), action)()

    assert tree(folder) == before


@pytest.mark.parametrize("action", ["add_missing", "reinstall"])
@pytest.mark.parametrize("target", [True, False])
def test_a_link_to_another_folder_is_named(
    install: Install, folder: Path, tmp_path: Path, action: str, target: bool
) -> None:
    write(folder / "dxgi.dll", b"changed")
    (folder / "d3d9.dll").unlink()
    (folder / "reshade-shaders").rename(tmp_path / "shared")
    write(tmp_path / "shared/Shaders/LUT.fx", b"my shared lut")
    (folder / "reshade-shaders").symlink_to(tmp_path / ("shared" if target else "gone"))
    before = tree(folder)

    with pytest.raises(AppError, match="reshade-shaders"):
        getattr(original(install), action)()

    assert tree(folder) == before
    assert (tmp_path / "shared/Shaders/LUT.fx").read_bytes() == b"my shared lut"


def test_an_edit_after_a_stop_is_the_active_one(install: Install, folder: Path) -> None:
    Reshade(install).install("Zone")
    write(folder / "ReShade.ini", INI)
    write(folder / "Stock.ini", EDITED)
    store = Reshade.store

    def stop(game: Reshade, name: str, data: bytes) -> None:
        store(game, name, data)
        raise KeyboardInterrupt

    with pytest.MonkeyPatch().context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(Reshade, "store", stop)
        original(install).reinstall()

    write(folder / "Stock.ini", EDITED + b"More=1\r\n")
    original(install).reinstall()
    game = Reshade(install)

    assert game.selected_path
    assert game.selected_path.read_bytes() == EDITED + b"More=1\r\n"


def test_a_path_through_a_link_is_the_same_preset(install: Install, folder: Path, tmp_path: Path) -> None:
    write(folder / "Stock.ini", EDITED)
    place = str(folder / "Stock.ini").replace("/", "\\").encode()
    write(folder / "ReShade.ini", INI.replace(b".\\Stock.ini", b"Z:" + place))
    root = install.anomaly.parent
    (tmp_path / "link").symlink_to(root)
    linked = Install(tmp_path / "link" / install.anomaly.name, tmp_path / "link" / install.gamma.name)

    assert original(linked).reinstall().inactive == "Stock (edited)"
