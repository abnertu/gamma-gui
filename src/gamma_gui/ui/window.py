"""The main window."""

from gi.repository import Adw, Gio, Gtk

from gamma_gui.i18n import LANGUAGES, Translator


class MainWindow(Adw.ApplicationWindow):
    """Show the pages of the app in one language."""

    def __init__(self, application: Adw.Application, translate: Translator) -> None:
        super().__init__(application=application, title="GAMMA GUI", default_width=1100, default_height=720)
        stack = Adw.ViewStack()
        pages = (
            (
                "settings",
                "Settings",
                "preferences-system-symbolic",
                "No settings loaded",
                "The settings editor is not built yet.",
            ),
            ("presets", "Presets", "view-list-symbolic", "No presets yet", "Presets are not built yet."),
        )

        for name, title, icon, heading, description in pages:
            page = Adw.StatusPage(
                title=translate(heading), description=translate(description), icon_name=icon
            )
            stack.add_titled_with_icon(page, name, translate(title), icon)

        languages = Gio.Menu()

        for code, label in LANGUAGES.items():
            languages.append(label, f"app.language::{code}")

        menu = Gio.Menu()
        menu.append_section(translate("Language"), languages)

        header = Adw.HeaderBar(title_widget=Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        header.pack_end(
            Gtk.MenuButton(
                icon_name="open-menu-symbolic", menu_model=menu, tooltip_text=translate("Main menu")
            )
        )

        view = Adw.ToolbarView(content=stack)
        view.add_top_bar(header)
        self.set_content(view)
