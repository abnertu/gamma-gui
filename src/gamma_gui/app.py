"""The entry point of the desktop app."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from gamma_gui.config import Config
from gamma_gui.ui.window import MainWindow

APPLICATION_ID = "io.github.abnertu.GammaGui"


# Shows which row a search result opened.
_STYLE = "row.found { background: alpha(@accent_bg_color, 0.25); }"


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

    def do_startup(self) -> None:
        """Add the style of the app once, before the first window."""
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_string(_STYLE)
        display = Gdk.Display.get_default()

        if display:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def do_activate(self) -> None:
        """Show the window. A second start of the app shows the same window."""
        window = self.get_active_window() or MainWindow(self, self._config)
        window.present()

    def _on_language(self, action: Gio.SimpleAction, value: GLib.Variant | None) -> None:
        if value is None or value.get_string() == self._config.language:
            return

        self._config.language = value.get_string()
        self._config.save()
        action.set_state(value)

        old = self.get_active_window()
        # The new window takes over the unsaved changes, so the old one must not ask about them.
        # It also goes on to show a running update.
        state = (old.catalog, old.work, old.steam) if isinstance(old, MainWindow) else (None, None, None)
        MainWindow(self, self._config, *state).present()

        if old:
            old.destroy()


def run() -> int:
    """Run the app and return its exit code."""
    return Application().run([])
