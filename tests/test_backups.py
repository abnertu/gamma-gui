"""Each save can be undone, and the first state is never lost."""

from conftest import AXR, USER

from gamma_gui.core.install import Install
from gamma_gui.core.settings import Key, Settings


def test_backups_restore_and_keep_the_first(install: Install) -> None:
    settings = Settings.load(install)

    for value in range(40):
        settings.set(Key.parse("user:fov"), str(value))
        settings.save()

    backups = settings.backups.list()
    assert len(backups) == 31
    assert backups[0].read("user.ltx") == USER
    assert b"fov 38\r\n" in backups[-1].read("user.ltx")

    settings.restore(backups[0])

    assert (settings.user.path.read_bytes(), settings.axr.path.read_bytes()) == (USER, AXR)
    assert settings.get(Key.parse("user:fov")) == "80."
    assert b"fov 39\r\n" in settings.backups.list()[-1].read("user.ltx")
