"""The launch options of the entry: a direct start of the game, and ``gamescope`` around it.

A text has assignments, then the part of ``gamescope``, then other programs, then ``%command%`` with arguments.
Each change works on the places of the words, so that all other parts of a text of the user stay.
"""

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from gamma_gui.core.install import Install
from gamma_gui.engine.organizer import read_programs
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import Setup

GAMESCOPE = "gamescope"
Size = tuple[int, int]

_COMMAND = "%command%"
_LINK = "moshortcut://"
_WORD = re.compile(r"""(?:[^\s"'\\;&|`<>()#]|\\.|"(?:[^"\\`]|\\.)*"|'[^']*')+""")
_PART = re.compile(r"""\"((?:[^"\\]|\\.)*)\"|'([^']*)'|\\(.)""")
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
_SIZES = re.compile(
    r"(--nested-width|--nested-height|--output-width|--output-height|-w|-h|-W|-H)(.*)", re.DOTALL
)
_SHORT = {"--nested-width": "-w", "--nested-height": "-h", "--output-width": "-W", "--output-height": "-H"}


@dataclass(frozen=True)
class _Word:
    start: int
    end: int
    value: str


@dataclass(frozen=True)
class _Form:
    """The words of a clear text by their purpose."""

    # The first word after the assignments.
    first: _Word | None = None
    # The options of gamescope, and the word after its "--".
    options: tuple[_Word, ...] | None = None
    inner: _Word | None = None
    command: _Word | None = None
    # The argument for the direct start, and the end of the word before it.
    link: _Word | None = None
    before_link: int = 0


def _unquote(word: str) -> str:
    """Return a word as the shell reads it. ``shlex`` keeps the backslash before some signs."""

    def read(part: re.Match[str]) -> str:
        if part[1] is not None:
            return re.sub(r'\\(["$`\\])', r"\1", part[1])

        return part[2] if part[2] is not None else part[3]

    return _PART.sub(read, word)


def _words(text: str) -> list[_Word] | None:
    """Return the words of the shell, or None if a sign outside quotes joins commands or a quote is open."""
    words, place = [], 0

    for found in _WORD.finditer(text):
        # A shell runs "$(" also in double quotes.
        if text[place : found.start()].strip() or "$(" in found[0]:
            return None

        words.append(_Word(found.start(), found.end(), _unquote(found[0])))
        place = found.end()

    return None if text[place:].strip() else words


def _is_gamescope(word: _Word) -> bool:
    return Path(word.value).name == GAMESCOPE


def _read(text: str) -> _Form | None:
    """Return the form of a text, or None if the text is not clear."""
    words = _words(text)

    if words is None or text.count(_COMMAND) > 1:
        return None

    links = [place for place, word in enumerate(words) if word.value.startswith(_LINK)]
    scopes = [place for place, word in enumerate(words) if _is_gamescope(word)]
    command = next((place for place, word in enumerate(words) if text[word.start : word.end] == _COMMAND), -1)

    if len(links) > 1 or len(scopes) > 1 or (_COMMAND in text and command < 0):
        return None

    # A link inside another word, or before the command, does not start a program.
    if text.count(_LINK) > len(links) or (links and links[0] < command):
        return None

    link = words[links[0]] if links else None
    before = words[links[0] - 1].end if links and links[0] else 0

    if command < 0:
        # Steam gives such a text to the program as its arguments.
        return None if scopes else _Form(link=link, before_link=before)

    first = next(
        place for place, word in enumerate(words) if not _ASSIGNMENT.match(text[word.start : word.end])
    )

    if not scopes:
        return _Form(words[first], None, None, words[command], link, before)

    end = next((place for place in range(first, command) if words[place].value == "--"), -1)

    if scopes[0] != first or end < 0:
        return None

    return _Form(words[first], tuple(words[first + 1 : end]), words[end + 1], words[command], link, before)


def _numbers(text: str, options: tuple[_Word, ...]) -> dict[str, tuple[int, int]] | None:
    """Return the place of each of the four numbers of the size, or None if they are not all there once."""
    found: dict[str, tuple[int, int]] = {}

    for place, word in enumerate(options):
        parts = _SIZES.fullmatch(text[word.start : word.end])

        if parts is None or (parts[1].startswith("--") and parts[2] and not parts[2].startswith("=")):
            continue

        name = _SHORT.get(parts[1], parts[1])
        value = parts[2].removeprefix("=") if parts[1].startswith("--") else parts[2]
        end = word.end

        if not parts[2] and place + 1 < len(options):
            value = options[place + 1].value
            end = options[place + 1].end

        if (
            name in found
            or not re.fullmatch(r"[1-9][0-9]{0,4}", value)
            or text[end - len(value) : end] != value
        ):
            return None

        found[name] = end - len(value), end

    return found if len(found) == len(_SHORT) else None


class Launch:
    """One text of launch options. Each change gives a new one."""

    def __init__(self, text: str) -> None:
        self.text = text
        self._form = _read(text)

    @property
    def is_clear(self) -> bool:
        """Whether the app can change the parts of the text."""
        return self._form is not None

    @property
    def starts_game(self) -> bool:
        """Whether the main window of Mod Organizer does not open. This also works for an unclear text."""
        return _LINK in self.text

    @property
    def program(self) -> str | None:
        """The program that starts directly."""
        link = self._form.link if self._form else None

        return link.value.removeprefix(_LINK) if link else None

    @property
    def gamescope(self) -> str | None:
        """The whole part of gamescope with its options."""
        if not self._form or not self._form.first or not self._form.inner:
            return None

        return self.text[self._form.first.start : self._form.inner.start]

    @property
    def has_gamescope(self) -> bool:
        """Whether the game opens in gamescope."""
        return self.gamescope is not None

    @property
    def size(self) -> Size | None:
        """The size of the game, if the output of gamescope has the same one."""
        if not self._form or self._form.options is None:
            return None

        places = _numbers(self.text, self._form.options)

        if places is None:
            return None

        width, height, output_width, output_height = (
            int(self.text[slice(*places[name])]) for name in ("-w", "-h", "-W", "-H")
        )

        return (width, height) if (width, height) == (output_width, output_height) else None

    def _clear_form(self) -> _Form:
        if self._form is None:
            raise SteamError("the app cannot take these launch options apart. Please change the text itself")

        return self._form

    def _cut(self, start: int, end: int, new: str = "") -> Launch:
        text = (self.text[:start] + new + self.text[end:]).strip()

        # The command alone means the same as no text.
        return Launch("" if text == _COMMAND else text)

    def _with_command(self) -> tuple[Launch, _Word, _Word]:
        """Return the text with ``%command%``, its first word after the assignments, and the command."""
        form = self._clear_form()

        if form.first and form.command:
            return self, form.first, form.command

        text = f"{_COMMAND} {self.text}".strip()
        command = _Word(0, len(_COMMAND), _COMMAND)
        launch = Launch(text)

        return launch, command, command

    def with_program(self, program: str | None) -> Launch:
        """Start a program of Mod Organizer directly, or open its main window."""
        form = self._clear_form()
        # These signs also have a meaning inside double quotes.
        link = f'"{_LINK}{re.sub(r'(["$`\\\\])', r"\\\1", program or "")}"'

        if form.link and program is None:
            return self._cut(form.before_link, form.link.end)

        if form.link:
            return self._cut(form.link.start, form.link.end, link)

        if program is None:
            return self

        launch, _, command = self._with_command()

        return launch._cut(command.end, command.end, f" {link}")

    def with_gamescope(self, size: Size, part: str | None = None) -> Launch:
        """Open the game in gamescope, or change the size of its present part.

        ``part`` is a part from before, which comes back as it was.
        """
        form = self._clear_form()

        if form.options is None:
            launch, first, _ = self._with_command()
            width, height = size
            # Without "-m 1", gamescope enlarges each small window of the start to the whole screen, which blurs it.
            new = f"{GAMESCOPE} -w {width} -h {height} -W {width} -H {height} -m 1 -f -- "

            return launch._cut(first.start, first.start, part or new)

        if self.size is None:
            raise SteamError("these launch options have their own sizes. Please change them in the text")

        places = _numbers(self.text, form.options) or {}
        text = self.text

        for name in sorted(places, key=lambda name: places[name], reverse=True):
            start, end = places[name]
            text = f"{text[:start]}{size[name in ('-h', '-H')]}{text[end:]}"

        return Launch(text)

    def without_gamescope(self) -> Launch:
        """Open the game without gamescope."""
        form = self._clear_form()

        return self._cut(form.first.start, form.inner.start) if form.first and form.inner else self


def _has_avx() -> bool:
    try:
        return re.search(r"^flags\s*:.* avx\b", Path("/proc/cpuinfo").read_text(), re.MULTILINE) is not None
    except OSError:
        return False


def default_program(programs: list[str]) -> str | None:
    """Return the best program that this processor can run."""
    has_avx = _has_avx()
    usable = [name for name in programs if has_avx or "AVX" not in name]

    return next((name for name in ("Anomaly (DX11-AVX)", "Anomaly (DX11)") if name in usable), None) or next(
        iter(usable), None
    )


def choose_program(install: Install, setup: Setup, wanted: str = "") -> str:
    """Return the program for a direct start. Raise an error if the start cannot work yet."""
    if not setup.is_done:
        raise SteamError("first finish the steps that set up Mod Organizer 2 in Steam")

    programs = read_programs(install)
    program = wanted or default_program(programs)

    if program is None:
        raise SteamError("Mod Organizer 2 does not know the game yet. Start it one time first")

    if program not in programs:
        raise SteamError("Mod Organizer 2 has no such program of the game: {}", program)

    return program


def require_gamescope() -> None:
    """Raise an error if gamescope is not installed."""
    if shutil.which(GAMESCOPE) is None:
        raise SteamError("the program {} is missing", GAMESCOPE)
