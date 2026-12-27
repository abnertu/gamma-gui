"""Which file goes where: the target paths of a mod folder and the source of each one.

The rules derive from ``launcher/mods/installer`` and ``launcher/tempfile.py`` of gamma-launcher 3.1
by Mord3rca (GPL-3.0-only).
"""

from collections.abc import Iterable
from xml.parsers import expat

from gamma_gui.engine.archive import Entry
from gamma_gui.engine.definition import DefinitionError, is_safe

# The game reads only these folders of a mod.
GAME_FOLDERS = ("appdata", "db", "gamedata")
FOMOD = "fomod/ModuleConfig.xml"


def _fix_case(path: str) -> str:
    """Write the folders in lowercase, starting at a game folder that has uppercase letters."""
    *folders, name = path.split("/")

    for index, folder in enumerate(folders):
        if folder.lower() in GAME_FOLDERS and folder != folder.lower():
            return "/".join([*folders[:index], *(part.lower() for part in folders[index:]), name])

    return path


def read_fomod(data: bytes) -> dict[str, str]:
    """Return the target folder of each source folder that a FOMOD file names."""
    found: dict[str, str] = {}

    def start(tag: str, values: dict[str, str]) -> None:
        if tag == "folder" and "source" in values:
            source, target = (
                values.get(key, "").replace("\\", "/").strip("/") for key in ("source", "destination")
            )

            if target and not is_safe(target):
                raise DefinitionError("the FOMOD file names an unsafe path: {}", target)

            found[source] = target

    def refuse(*_: object) -> None:
        raise DefinitionError("the FOMOD file is not valid")

    parser = expat.ParserCreate()
    parser.StartElementHandler = start
    # An entity can grow to any size, and no mod needs one.
    parser.EntityDeclHandler = refuse

    try:
        parser.Parse(data, True)
    except expat.ExpatError:
        refuse()

    return found


def plan_archive(entries: Iterable[Entry], parts: Iterable[str], fomod: dict[str, str]) -> dict[str, Entry]:
    """Map each target path below the mod folder to the entry that it comes from."""
    files = {_fix_case(entry.path): entry for entry in entries}
    plan: dict[str, Entry] = {}

    for part in ("", *parts):
        prefix = f"{part}/" if part else ""

        for path, entry in files.items():
            if not path.startswith(prefix):
                continue

            inner = path.removeprefix(prefix)

            if part and part in fomod:
                plan["/".join(filter(None, (fomod[part], inner)))] = entry
            elif inner.split("/")[0] in GAME_FOLDERS and "/" in inner:
                plan[inner] = entry

    return merge([plan])


def merge[Source](layers: Iterable[dict[str, Source]]) -> dict[str, Source]:
    """Put layers over each other. The later one wins, also when a name differs only in case.

    The game and Mod Organizer do not see a difference in case, so a folder must not hold both names.
    """
    result: dict[str, Source] = {}
    # The spelling of each folder and file that is already there.
    known: dict[str, str] = {}

    for layer in layers:
        for path, source in layer.items():
            spelled = ""

            for part in path.split("/"):
                candidate = f"{spelled}/{part}" if spelled else part
                spelled = known.setdefault(candidate.casefold(), candidate)

            result[spelled] = source

    return result
