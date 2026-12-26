"""Errors whose text the window can show in its own language."""

import errno
from collections.abc import Callable

_SYSTEM = {
    errno.EACCES: "no permission: {}",
    errno.ENOENT: "missing file: {}",
    errno.ENOSPC: "the disk is full: {}",
    errno.EROFS: "the disk is read-only: {}",
}


class AppError(Exception):
    """An error with an English text and the values of its placeholders."""

    def __init__(self, text: str, *values: object) -> None:
        super().__init__(text, *values)
        self._text = text
        self._values = values

    def explain(self, translate: Callable[[str], str]) -> str:
        """Return the text in the language of the translator."""
        return translate(self._text).format(*self._values)

    def __str__(self) -> str:
        return self.explain(lambda text: text)


def explain(error: Exception, translate: Callable[[str], str]) -> str:
    """Return the text of any error. An unknown one keeps its English text."""
    if isinstance(error, AppError):
        return error.explain(translate)

    if isinstance(error, OSError) and error.errno in _SYSTEM:
        return translate(_SYSTEM[error.errno]).format(error.filename or "")

    return str(error)
