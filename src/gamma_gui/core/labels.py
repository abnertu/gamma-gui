"""Read the text that the game shows for its options."""

import re
from html import unescape

from gamma_gui.core.install import Install

_ENTRY = re.compile(r'<string\s+id\s*=\s*"([^"]+)"\s*>\s*<text[^>]*>(.*?)</text>', re.DOTALL)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_COLOR = re.compile(r"%c\[[^\]]*\]")


def _decode(data: bytes) -> str:
    if re.search(rb'encoding\s*=\s*"utf-8"', data[:200], re.IGNORECASE):
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            # Some files declare the wrong encoding.
            pass

    return data.decode("cp1251", "replace")


def _clean(text: str) -> str:
    text = _COLOR.sub("", unescape(text)).replace("\\n", "\n")

    return re.sub(r"[ \t]+", " ", text).strip()


def read_labels(install: Install) -> dict[str, str]:
    """Return the text of each id. English fills the gaps of another language.

    The files are not valid XML in many mods, so a pattern reads them.
    """
    language = "eng"

    if file := install.find("gamedata/configs/localization.ltx"):
        found = re.search(r"^\s*language\s*=\s*(\w+)", file.read_text("cp1251"), re.MULTILINE)
        language = found[1].lower() if found else language

    labels: dict[str, str] = {}

    for name in dict.fromkeys(("eng", language)):
        for file in install.files(f"gamedata/configs/text/{name}", ".xml"):
            for key, text in _ENTRY.findall(_COMMENT.sub("", _decode(file.read_bytes()))):
                labels[key.lower()] = _clean(text)

    return labels
