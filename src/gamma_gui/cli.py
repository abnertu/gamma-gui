"""The command line. Without a command, the desktop app starts."""

import argparse
import shlex
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn, override

from gamma_gui import steam_cli, update_cli
from gamma_gui.config import Config
from gamma_gui.core.catalog import Catalog, GameOnlyError
from gamma_gui.core.errors import AppError
from gamma_gui.core.guard import GameRunningError, running_programs
from gamma_gui.core.install import Install, InstallError
from gamma_gui.core.ltx import printable, printable_lines
from gamma_gui.core.presets import Library, stage
from gamma_gui.core.reinstall import Original, Reinstalled
from gamma_gui.core.reshade import Reshade
from gamma_gui.core.save import ChangedOnDiskError
from gamma_gui.core.settings import Key, Settings
from gamma_gui.core.transfer import Import, export_settings
from gamma_gui.engine.verify import Comparer, open_cache
from gamma_gui.engine.web import CancelledError


class _Parser(argparse.ArgumentParser):
    """A parser whose errors cannot control the terminal. The parsers of the commands are of this kind too."""

    @override
    def error(self, message: str) -> NoReturn:
        super().error(printable_lines(message))


def build_parser() -> argparse.ArgumentParser:
    """Return the parser. The reference documentation comes from it too."""
    parser: argparse.ArgumentParser = _Parser(
        prog="gamma-gui",
        description="Install, update and configure S.T.A.L.K.E.R. GAMMA without starting the game.",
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
    steps.add_parser(
        "add-missing", parents=[root], help="add the missing ReShade files from the copy that GAMMA keeps"
    )
    steps.add_parser(
        "reinstall", parents=[root], help="replace the changed ReShade files too, and keep the old ones"
    )
    steps.add_parser("remove", parents=[root], help="take the added files out of the game")
    commands.add_parser(
        "verify",
        parents=[root],
        help="compare the files of GAMMA and Anomaly with their version, without a change",
    )
    _add_updates(commands, root)
    export = commands.add_parser("export", parents=[root], help="write all settings to one ZIP file")
    export.add_argument("file", type=Path, help="path of the new file")
    load = commands.add_parser("import", parents=[root], help="read all settings from an export")
    load.add_argument("file", type=Path, help="path of the export")
    load.add_argument("--preview", action="store_true", help="only list each change")
    load.add_argument(
        "--devices",
        action="store_true",
        help="also import the settings of the screen, graphics and sound devices",
    )
    load.add_argument(
        "--no-reshade", action="store_true", help="do not add ReShade files to the game or select a preset"
    )
    _add_steam(commands, root)
    commands.add_parser("backups", parents=[root], help="list the backups, oldest first")
    restore = commands.add_parser("restore", parents=[root], help="put both settings files back")
    restore.add_argument("backup", help="name of a backup")

    return parser


def _add_steam(
    commands: argparse._SubParsersAction[argparse.ArgumentParser], root: argparse.ArgumentParser
) -> None:
    steam = commands.add_parser("steam", help="set up Mod Organizer 2 in Steam")
    steps = steam.add_subparsers(dest="action", metavar="ACTION", required=True)
    steps.add_parser("status", parents=[root], help="show which steps are done, without a change")
    steps.add_parser(
        "add", parents=[root], help="ask the running Steam to add Mod Organizer 2 to its library"
    )
    parts = steps.add_parser(
        "components",
        parents=[root],
        help="install the missing Windows components with protontricks, after a question",
    )
    parts.add_argument("--yes", action="store_true", help="do not ask")
    parts.add_argument("--optional", action="store_true", help="try cmd too, which the game can work without")
    looks = steps.add_parser(
        "look",
        parents=[root],
        help="show or change the name, the icon and the pictures in Steam, after a question",
    )
    looks.add_argument("--name", help="the name in the library")
    looks.add_argument("--icon", type=Path, metavar="FILE", help="the small picture beside the name")

    for part, help_text in (
        ("cover", "the upright picture, 600 x 900"),
        ("banner", "the wide picture, 920 x 430"),
        ("background", "the large picture behind the title, 1920 x 620"),
        ("logo", "the title on the background, with transparent parts"),
    ):
        looks.add_argument(f"--{part}", type=Path, metavar="FILE", help=help_text)

    looks.add_argument(
        "--defaults", action="store_true", help="use the look of the app for each part that is empty"
    )
    looks.add_argument("--yes", action="store_true", help="do not ask")

    launches = steps.add_parser(
        "launch",
        parents=[root],
        help="show or change the launch options in Steam, after a question",
    )
    direct = launches.add_mutually_exclusive_group()
    direct.add_argument(
        "--direct",
        nargs="?",
        const="",
        metavar="PROGRAM",
        help="start the game without the window of Mod Organizer 2, by default the best program for the processor",
    )
    direct.add_argument("--no-direct", action="store_true", help="open the window of Mod Organizer 2")
    scope = launches.add_mutually_exclusive_group()
    scope.add_argument(
        "--gamescope", type=steam_cli.parse_size, metavar="WIDTHxHEIGHT", help="open the game in gamescope"
    )
    scope.add_argument("--no-gamescope", action="store_true", help="open the game without gamescope")
    launches.add_argument(
        "--text",
        help="the full text, without the options above. Write --text=-x for a text that starts with a dash",
    )
    launches.add_argument("--yes", action="store_true", help="do not ask")


def _add_updates(
    commands: argparse._SubParsersAction[argparse.ArgumentParser], root: argparse.ArgumentParser
) -> None:
    update = commands.add_parser(
        "update", parents=[root], help="bring GAMMA and its mods to the newest version, after a question"
    )
    update.add_argument("--check", action="store_true", help="only list what an update changes")
    update.add_argument(
        "--keep",
        action="append",
        default=[],
        metavar="NAME",
        help="leave a mod in its place that GAMMA does not have any more. Repeat it for more mods",
    )
    update.add_argument(
        "--no-keep",
        action="append",
        default=[],
        metavar="NAME",
        help="take back an earlier --keep, so that the mod goes to the backup. Repeat it for more mods",
    )
    install = commands.add_parser(
        "install", help="install Anomaly, Mod Organizer 2 and GAMMA into empty folders, after a question"
    )
    install.add_argument(
        "--root", type=Path, required=True, help="folder for the new folders anomaly and gamma"
    )
    install.add_argument(
        "--cache",
        type=Path,
        help="folder for the downloads. It can be the one of gamma-launcher "
        "(default: gamma-launcher-cache in the root)",
    )

    for command in (update, install):
        command.add_argument("--yes", action="store_true", help="do not ask")
        command.add_argument(
            "--skip",
            action="append",
            default=[],
            metavar="NAME",
            help="go on without a mod that nobody can download. Repeat it for more mods",
        )
        command.add_argument(
            "--file",
            action="append",
            nargs=2,
            default=[],
            metavar=("NAME", "PATH"),
            help="use a file that you downloaded for a mod whose page the app cannot read",
        )
        command.add_argument(
            "--use-other",
            action="append",
            default=[],
            metavar="NAME",
            help="use the file of a mod although it differs from its page. Repeat it for more mods",
        )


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
                print(printable_lines(f"{path}: {error}"), file=sys.stderr)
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
        old, new = ("none" if value is None else printable(value) for value in (change.old, change.new))
        print(f"{printable(str(change.key))}: {old} -> {new}")

    for key, reason in plan.skipped.items():
        print(f"{printable(str(key))}: skipped, {reason.value}")

    if save and catalog.settings.save(f"preset {preset.name}"):
        print(f"saved. To undo: gamma-gui restore {catalog.settings.backups.list()[-1].name}")
    elif not plan.changes:
        print("nothing to change")


def _print_reinstall(result: Reinstalled, root: Path | None) -> None:
    if result.folder:
        print(f"replaced files: {result.folder}")

    for name in result.edited:
        print(f"your edited preset is now: {name}")

    if result.inactive:
        command = [
            "gamma-gui",
            "reshade",
            "install",
            result.inactive,
            *(["--root", str(root)] if root else []),
        ]
        print(f"the game uses the version of GAMMA. To use yours: {shlex.join(command)}")


def _reshade(arguments: argparse.Namespace) -> None:
    reshade = Reshade(_install(arguments.root))

    original = Original(reshade)

    match arguments.action:
        case "add-missing":
            for name in original.add_missing():
                print(f"added: {name}")
        case "reinstall":
            _print_reinstall(original.reinstall(), arguments.root)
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

    if not original.available:
        print("the copy of ReShade that GAMMA keeps is missing, so its files cannot be checked")

    found = original.check()

    for name in found.missing:
        print(f"missing file of ReShade: {name}")

    for name in found.changed:
        print(f"differs from GAMMA: {name}")

    if holder := reshade.hidden_by:
        print(f"the game reads the ReShade files of {holder}")

    for preset in reshade.presets():
        mark = "*" if preset.name == reshade.selected else " "
        missing = f"  missing: {', '.join(preset.missing)}" if preset.missing else ""
        print(f"{mark} {preset.name}{missing}")


def _export(install: Install, file: Path) -> None:
    complete = export_settings(install, file)
    print(file)

    if running_programs().game:
        print("the game runs. It writes its last changes only when it closes")

    if not complete:
        print(
            "the copy of GAMMA is missing, so shaders that you put in the game folder are not in the export"
        )


def _import(install: Install, arguments: argparse.Namespace) -> None:
    catalog = Catalog.load(Settings.load(install))
    work = Import(catalog, arguments.file)
    plan = work.plan(arguments.devices)

    if arguments.preview:
        for change in plan.changes:
            mark = f"  ({plan.marked[change.key].value})" if change.key in plan.marked else ""
            old, new = ("none" if value is None else printable(value) for value in (change.old, change.new))
            print(f"{printable(str(change.key))}: {old} -> {new}{mark}")

    # The values are personal data, so the import itself prints only counts.
    for area, count in sorted(Counter(change.key.area for change in plan.changes).items()):
        print(f"changed values of {area}: {count}")

    for name in [*plan.presets, *plan.files]:
        print(f"new file: {name}")

    for name in plan.kept:
        print(f"kept, because this install has another version: {name}")

    for key in plan.unknown:
        print(f"skipped, unknown command: {printable(key.name)}")

    for change in plan.devices:
        print(f"skipped, setting of a device: {printable(str(change.key))}")

    if arguments.preview:
        if plan.reshade:
            print(f"ReShade preset: {plan.reshade}")

        return

    result = work.apply(plan, arguments.devices, not arguments.no_reshade)

    if result.saved:
        print(f"saved. To undo the values: gamma-gui restore {catalog.settings.backups.list()[-1].name}")
    elif plan.empty:
        print("this install has all values already")

    if result.reshade_error:
        raise ValueError(
            f"the ReShade preset {plan.reshade} is not active: {result.reshade_error}. Import again after you solved this"
        )

    if plan.reshade and not arguments.no_reshade:
        print(f"ReShade preset: {plan.reshade}")


def _show_progress(text: str) -> Callable[[int, int], None]:
    def show(done: int, total: int) -> None:
        if sys.stderr.isatty():
            print(f"\r{text}: {done} of {total}", end="\n" if done == total else "", file=sys.stderr)

    return show


def _verify(install: Install) -> None:
    result = Comparer(install, open_cache(install)).installed(_show_progress("files"))

    for name, difference in sorted(result.differences.items()):
        for text, paths in (
            ("missing", difference.missing),
            ("another version", difference.old),
            ("changed or added by you", difference.own),
        ):
            for path in sorted(paths):
                print(
                    f"{text}: {printable('/'.join(part for part in (name or 'Anomaly', path) if part != '/'))}"
                )

    for name in result.layout.missing:
        print(f"not checked, because the cache does not hold its archive: {name}")

    print(f"version: {result.record.revision[:8]}")
    print(f"checked files: {len(result.record.files)}")
    print(f"folders with differences: {len(result.differences)}")


def _run(arguments: argparse.Namespace) -> int:
    if arguments.command == "install":
        return update_cli.install(Install.from_root(arguments.root), arguments)

    if arguments.command == "update":
        return update_cli.update(_install(arguments.root), arguments)

    if arguments.command == "steam":
        return steam_cli.run(_install(arguments.root), arguments)

    _run_other(arguments)

    return 0


def _run_other(arguments: argparse.Namespace) -> None:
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

    if arguments.command == "verify":
        _verify(install)
        return

    if arguments.command == "export":
        _export(install, arguments.file)
        return

    if arguments.command == "import":
        _import(install, arguments)
        return

    settings = Settings.load(install)

    match arguments.command:
        case "get":
            value = settings.get(Key.parse(arguments.key))

            if value is None:
                raise ValueError(f"the files do not hold {arguments.key}")

            print(printable(value))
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
        return _run(arguments)
    except CancelledError:
        print("gamma-gui: stopped. Run the command again to go on", file=sys.stderr)
        return 130
    except GameRunningError:
        print(
            "gamma-gui: close the game first. It would overwrite the change when it closes", file=sys.stderr
        )
        return 1
    except ChangedOnDiskError as error:
        print(printable_lines(f"gamma-gui: {error}. Run the command again"), file=sys.stderr)
        return 1
    except GameOnlyError as error:
        print(
            printable_lines(f"gamma-gui: change {error} in the game. Code of the game applies it"),
            file=sys.stderr,
        )
        return 1
    except (AppError, ValueError, OSError) as error:
        print(printable_lines(f"gamma-gui: {error}"), file=sys.stderr)
        return 1
