"""Find the programs that write the same files."""

import re
from dataclasses import dataclass
from pathlib import Path

_GAME = re.compile(r"anomaly(dx\d+(avx)?|launcher)\.exe", re.IGNORECASE)
_ORGANIZER = re.compile(r"modorganizer\.exe", re.IGNORECASE)


class GameRunningError(Exception):
    """The game runs, and would overwrite a change when it closes."""


@dataclass(frozen=True)
class RunningPrograms:
    """The programs that run now."""

    game: bool
    organizer: bool


def running_programs(proc: Path = Path("/proc")) -> RunningPrograms:
    """Look for the programs in the process list.

    Wine sets the process name to the name of a thread, so only the first argument is reliable.
    """
    names = set()

    for file in proc.glob("[0-9]*/cmdline"):
        try:
            program = file.read_bytes().split(b"\0", 1)[0].decode("utf-8", "replace")
        except OSError:
            # The process ended, or belongs to another user.
            continue

        names.add(re.split(r"[\\/]", program)[-1])

    return RunningPrograms(
        game=any(_GAME.fullmatch(name) for name in names),
        organizer=any(_ORGANIZER.fullmatch(name) for name in names),
    )
