"""Find a free name for a second version of something."""

import re
from collections.abc import Callable


def next_name(name: str, word: str, is_taken: Callable[[str], bool]) -> str:
    """Return the first free name of the form ``name (word)``, ``name (word 2)`` and so on."""
    # The copy of a copy gets the next number, and not a second suffix.
    base = re.sub(rf" \({word}(?: \d+)?\)$", "", name)
    number = 1

    while is_taken(other := f"{base} ({word}{f' {number}' if number > 1 else ''})"):
        number += 1

    return other
