"""Sort the options and the raw values into pages, and search them."""

import re
from collections import Counter
from dataclasses import dataclass, field

from gamma_gui.core.catalog import Catalog, Option
from gamma_gui.core.settings import Key

_SMALL = 5


@dataclass
class Page:
    """The entries that one screen shows."""

    title: str
    options: list[Option] = field(default_factory=list)
    keys: list[Key] = field(default_factory=list)


@dataclass
class Section:
    """One entry of the side bar with its pages."""

    area: str
    title: str
    pages: list[Page] = field(default_factory=list)


@dataclass(frozen=True)
class Result:
    """One search result with its place."""

    section: Section
    page: Page
    entry: Option | Key


def build_sections(catalog: Catalog, other: str) -> list[Section]:
    """Return the built-in groups, the groups of the mods, and the raw values. ``other`` names a mixed page."""
    sections: dict[tuple[str, str], Section] = {}
    pages: dict[tuple[str, str], Page] = {}

    for option in catalog.options:
        area, path = option.place.area, option.place.name
        root, parent = path.split("/")[0], path.rpartition("/")[0]
        section = sections.setdefault(
            (area, root), Section(area, option.groups[0] if option.groups else option.label)
        )

        if (area, parent) not in pages:
            pages[area, parent] = Page(" › ".join(option.groups[1:]) or section.title)
            section.pages.append(pages[area, parent])

        pages[area, parent].options.append(option)

    order = {"options": 0, "mcm": 1}
    found = sorted(sections.values(), key=lambda item: (order[item.area], item.title.lower()))

    return found + _raw_sections(catalog, other)


def _raw_sections(catalog: Catalog, other: str) -> list[Section]:
    sections: dict[str, Section] = {}
    keys = catalog.raw_keys()
    groups = {key: re.split(r"[/_ ]" if key.area == "user" else "/", key.name, maxsplit=1)[0] for key in keys}
    sizes = Counter((key.area, group) for key, group in groups.items())
    pages: dict[tuple[str, str], Page] = {}

    for key in sorted(keys, key=lambda item: (item.area, groups[item].lower(), item.name)):
        section = sections.setdefault(key.area, Section("raw", key.area))
        name = groups[key] if sizes[key.area, groups[key]] >= _SMALL else other

        if (key.area, name) not in pages:
            pages[key.area, name] = Page(name)
            section.pages.append(pages[key.area, name])

        pages[key.area, name].keys.append(key)

    return [sections[area] for area in ("user", "options", "mcm") if area in sections]


def search(sections: list[Section], text: str, limit: int) -> list[Result]:
    """Return the entries that hold each word in the label, the key, the group or the mod name."""
    words = text.lower().split()
    results: list[tuple[int, Result]] = []

    for section in sections:
        for page in section.pages:
            for option in page.options:
                own = f"{option.label} {option.path}".lower()
                place = f"{' '.join(option.groups)} {option.mod} {option.console or ''}".lower()

                if all(word in own or word in place for word in words):
                    # A match in the label is what the user most likely means.
                    rank = 0 if all(word in option.label.lower() for word in words) else 1
                    results.append((rank, Result(section, page, option)))

            results += [
                (2, Result(section, page, key))
                for key in page.keys
                if all(word in key.name.lower() for word in words)
            ]

    return [result for _, result in sorted(results, key=lambda item: item[0])[:limit]]
