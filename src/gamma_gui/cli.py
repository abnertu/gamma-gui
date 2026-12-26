"""The command line. Without a command, the desktop app starts."""

import argparse
import sys
from pathlib import Path

from gamma_gui.config import Config
from gamma_gui.core.catalog import Catalog, GameOnlyError
from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import GameRunningError, running_programs
from gamma_gui.core.install import Install, InstallError
from gamma_gui.core.presets import Library, stage
from gamma_gui.core.reshade import Reshade
from gamma_gui.core.save import ChangedOnDiskError
from gamma_gui.core.settings import Key, Settings


def build_parser() -> argparse.ArgumentParser:
    """Return the parser. The reference documentation comes from it too."""
    parser = argparse.ArgumentParser(
        prog="gamma-gui", description="Configure S.T.A.L.K.E.R. GAMMA without starting the game."
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    root = argparse.ArgumentParser(add_help=False)
    root.add_argument(
        "--root",
        type=Path,
        help="folder that holds the folders anomaly and gamma (default: the folders from the app)",
    )

    commands.add_parser("status", parents=[root], help="show the running programs and the settings files")
    get = commands.add_parser("get", parents=[root], help="print one value")
    get.add_argument("key", help="user:<command>, options:<path> or mcm:<path>")
    change = commands.add_parser("set", parents=[root], help="change one value")
    change.add_argument("key", help="user:<command>, options:<path> or mcm:<path>")
    change.add_argument("value", help="the new value: true or false for a switch")
    catalog = commands.add_parser("catalog", parents=[root], help="list the options of all menus")
    catalog.add_argument(
        "--summary", action="store_true", help="print only the counts and the menus that failed"
    )
    preset = commands.add_parser("preset", help="work with groups of values")
    actions = preset.add_subparsers(dest="action", metavar="ACTION", required=True)
    actions.add_parser("list", help="list the presets")

    for name, text in (
        ("show", "list the changes of a preset"),
        ("apply", "list the changes, then save them"),
    ):
        actions.add_parser(name, parents=[root], help=text).add_argument("name", help="name of the preset")

    actions.add_parser("import", help="check a preset file and store a copy").add_argument("file", type=Path)
    shaders = commands.add_parser("reshade", help="work with the ReShade presets and shaders")
    steps = shaders.add_subparsers(dest="action", metavar="ACTION", required=True)
    steps.add_parser("status", parents=[root], help="show the presets and the state of the files")
    pack = steps.add_parser("import", parents=[root], help="copy presets, shaders and textures into the app")
    pack.add_argument("folder", type=Path, help="folder of a mod or of a game")

    for name, text in (
        ("install", "add the files of the app to the game and select a preset"),
        ("select", "select a preset"),
    ):
        steps.add_parser(name, parents=[root], help=text).add_argument("name", help="name of the preset")

    steps.add_parser("repair", parents=[root], help="add missing files again and select the last preset")
    steps.add_parser("remove", parents=[root], help="take the added files out of the game")
    commands.add_parser("backups", parents=[root], help="list the backups, oldest first")
    restore = commands.add_parser("restore", parents=[root], help="put both settings files back")
    restore.add_argument("backup", help="name of a backup")

    return parser


def _install(root: Path | None) -> Install:
    if root is not None:
        return Install.from_root(root)

    config = Config.load()

    if not (config.anomaly and config.gamma):
        raise InstallError("no install is configured. Give --root")

    return Install(Path(config.anomaly), Path(config.gamma))


def _status(install: Install) -> None:
    programs = running_programs()
    print(f"game: {'running' if programs.game else 'closed'}")
    print(f"Mod Organizer: {'running' if programs.organizer else 'closed'}")
    settings = Settings.load(install)
    print(f"console settings: {settings.user.path}")
    print(f"game and mod options: {settings.axr.path}")

    if settings.interrupted:
        print(f"the last save did not finish. Restore the backup {settings.interrupted.name}")


def _catalog(settings: Settings, summary: bool) -> None:
    catalog = Catalog.load(settings)

    if not summary:
        for option in catalog.options:
            print(f"{option.key}  [{option.mod}] {' > '.join((*option.groups, option.label))}")

        return

    own = [option for option in catalog.options if not option.game_only]
    raw = catalog.raw_keys()
    print(
        f"menus with options: {len({(option.key.area, option.path.split('/')[0]) for option in catalog.options})} groups"
    )
    print(f"options: {len(catalog.options)}")
    print(f"  changed only in the game: {len(catalog.options) - len(own)}")
    print(f"  stored in a file: {sum(catalog.stored(option) for option in own)} of {len(own)}")
    print(f"  need a second start: {sum(option.needs_second_start for option in own)}")
    print(f"values without a menu: {len(raw)}")

    for script, error in sorted(catalog.failed.items()):
        print(f"no menu from {script}: {error}")


def _set(settings: Settings, key: Key, value: str) -> None:
    catalog = Catalog.load(settings)

    if option := catalog.owner(key):
        catalog.change(option, catalog.from_file(option, key, value))
    elif settings.get(key) is None:
        raise ValueError(f"the files do not hold {key}")
    else:
        settings.set(key, value)

    settings.save(f"set {key}")


def _preset(arguments: argparse.Namespace) -> None:
    library = Library()

    match arguments.action:
        case "list":
            for preset in library.presets():
                print(f"{preset.name}  {preset.description}".rstrip())

            for path, error in library.damaged.items():
                print(f"{path}: {error}", file=sys.stderr)
        case "import":
            try:
                print(library.load(arguments.file))
            except FileExistsError as error:
                raise ValueError(f"a preset has the name {error}") from None
        case action:
            _apply(arguments.name, _install(arguments.root), library, save=action == "apply")


def _apply(name: str, install: Install, library: Library, save: bool) -> None:
    preset = next((item for item in library.presets() if item.name.lower() == name.lower()), None)

    if preset is None:
        raise ValueError(f"no preset has the name {name}")

    catalog = Catalog.load(Settings.load(install))
    plan = stage(catalog, preset)

    for change in plan.changes:
        print(f"{change.key}: {change.old} -> {change.new}")

    for key, reason in plan.skipped.items():
        print(f"{key}: skipped, {reason.value}")

    if save and catalog.settings.save(f"preset {preset.name}"):
        print(f"saved. To undo: gamma-gui restore {catalog.settings.backups.list()[-1].name}")
    elif not plan.changes:
        print("nothing to change")


def _reshade(arguments: argparse.Namespace) -> None:
    reshade = Reshade(_install(arguments.root))

    match arguments.action:
        case "import":
            reshade.import_pack(arguments.folder)
        case "install":
            reshade.install(arguments.name)
        case "select":
            reshade.select(arguments.name)
        case "repair":
            reshade.repair()
        case "remove":
            reshade.remove()

    print(f"files of the app: {reshade.state.name.lower()}")

    if holder := reshade.hidden_by:
        print(f"the game reads the ReShade files of {holder}")

    for preset in reshade.presets():
        mark = "*" if preset.name == reshade.selected else " "
        missing = f"  missing: {', '.join(preset.missing)}" if preset.missing else ""
        print(f"{mark} {preset.name}{missing}")


def _run(arguments: argparse.Namespace) -> None:
    if arguments.command == "preset":
        _preset(arguments)
        return

    if arguments.command == "reshade":
        _reshade(arguments)
        return

    install = _install(arguments.root)

    if arguments.command == "status":
        _status(install)
        return

    settings = Settings.load(install)

    match arguments.command:
        case "get":
            value = settings.get(Key.parse(arguments.key))

            if value is None:
                raise ValueError(f"the files do not hold {arguments.key}")

            print(value)
        case "set":
            _set(settings, Key.parse(arguments.key), arguments.value)
        case "catalog":
            _catalog(settings, arguments.summary)
        case "backups":
            for backup in settings.backups.list():
                print(f"{backup.name}  before: {backup.reason}")
        case "restore":
            match [backup for backup in settings.backups.list() if backup.name == arguments.backup]:
                case [backup]:
                    settings.restore(backup)
                case _:
                    raise ValueError(f"no backup has the name {arguments.backup}")


def main() -> int:
    """Run one command, or start the desktop app."""
    arguments = build_parser().parse_args()

    if arguments.command is None:
        # Only the desktop app needs GTK and a display.
        from gamma_gui.app import run

        return run()

    try:
        _run(arguments)
    except GameRunningError:
        print(
            "gamma-gui: close the game first. It would overwrite the change when it closes", file=sys.stderr
        )
        return 1
    except ChangedOnDiskError as error:
        print(f"gamma-gui: {error}. Run the command again", file=sys.stderr)
        return 1
    except GameOnlyError as error:
        print(f"gamma-gui: change {error} in the game. Code of the game applies it", file=sys.stderr)
        return 1
    except (AppError, ValueError, OSError) as error:
        print(f"gamma-gui: {error}", file=sys.stderr)
        return 1

    return 0
