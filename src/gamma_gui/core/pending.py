"""The mark of an update that runs or did not finish. No other write may touch the install until its end."""

import fcntl
from pathlib import Path

from gamma_gui.core.backups import state_folder
from gamma_gui.core.errors import AppError


class UpdatePendingError(AppError):
    """An update of GAMMA runs, or it stopped before its end."""


def job_path(identity: str) -> Path:
    """Return the file that exists from the first change of an update until its end."""
    return state_folder() / "installs" / identity / "update.json"


def lock_path(identity: str) -> Path:
    """Return the file that a running update locks."""
    return job_path(identity).with_name("lock")


def require_idle(identity: str) -> None:
    """Raise an error while an update of the install is not complete."""
    if job_path(identity).exists():
        raise UpdatePendingError("an update of GAMMA is not complete. Finish it first")

    if not lock_path(identity).exists():
        return

    with lock_path(identity).open() as file:
        try:
            # An update holds this lock from before its last look at the files.
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UpdatePendingError("another window or command updates this install") from None
