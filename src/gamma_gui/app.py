"""The entry point of the desktop app."""

import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib

from gamma_gui.config import Config
from gamma_gui.i18n import Translator
from gamma_gui.ui.window import MainWindow

APPLICATION_ID = "io.github.abnertu.GammaGui"


class Application(Adw.Application):
    """Own the configuration and the main window."""

    def __init__(self) -> None:
        super().__init__(application_id=APPLICATION_ID)
        self._config = Config.load()
        action = Gio.SimpleAction.new_stateful(
            "language", GLib.VariantType.new("s"), GLib.Variant("s", self._config.language)
        )
        action.connect("activate", self._on_language)
        self.add_action(action)

    def do_activate(self) -> None:
        """Show the window. A second start of the app shows the same window."""
        window = self.get_active_window() or MainWindow(self, Translator(self._config.language))
        window.present()

    def _on_language(self, action: Gio.SimpleAction, value: GLib.Variant | None) -> None:
        if value is None or value.get_string() == self._config.language:
            return

        self._config.language = value.get_string()
        self._config.save()
        action.set_state(value)

        old = self.get_active_window()
        MainWindow(self, Translator(self._config.language)).present()

        if old:
            old.close()


def main() -> int:
    """Run the app and return its exit code."""
    return Application().run(sys.argv)
