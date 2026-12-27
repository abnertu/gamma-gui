"""The first page: choose the folders of the install."""

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from gamma_gui.core.install import Install
from gamma_gui.i18n import Translator


def _sibling(folder: Path, name: str) -> Path | None:
    """Guides put the two folders side by side, in different letter cases."""
    try:
        return next(
            (item for item in folder.parent.iterdir() if item.name.lower() == name and item.is_dir()), None
        )
    except OSError:
        return None


class SetupPage(Adw.Bin):
    """Ask for the Anomaly folder and the GAMMA folder."""

    def __init__(
        self,
        install: Install | None,
        message: str,
        translate: Translator,
        chosen: Callable[[Install], None],
        cancel: Callable[[], None] | None = None,
        new_install: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._translate = translate
        self._chosen = chosen
        self._folders: dict[str, Path | None] = {
            "anomaly": install.anomaly if install else None,
            "gamma": install.gamma if install else None,
        }
        # The folders that the user chose on this page.
        self._picked: set[str] = set()
        self._rows: dict[str, Adw.ActionRow] = {}

        group = Adw.PreferencesGroup()

        for name, title in (("anomaly", "Anomaly folder"), ("gamma", "GAMMA folder with ModOrganizer.exe")):
            row = Adw.ActionRow(title=translate(title), use_markup=False)
            button = Gtk.Button(label=translate("Choose…"), valign=Gtk.Align.CENTER)
            button.connect("clicked", self._choose, name)
            row.add_suffix(button)
            group.add(row)
            self._rows[name] = row

        self._error = Gtk.Label(label=message, wrap=True, css_classes=["error"], visible=bool(message))
        self._open = Gtk.Button(label=translate("Open"), css_classes=["pill", "suggested-action"])
        self._open.connect("clicked", self._on_open)
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)

        if cancel:
            back = Gtk.Button(label=translate("Cancel"), css_classes=["pill"])
            back.connect("clicked", lambda _: cancel())
            buttons.append(back)

        buttons.append(self._open)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

        for child in (group, self._error, buttons):
            box.append(child)

        if new_install:
            offer = Gtk.Button(
                label=translate("Install GAMMA into new folders…"),
                css_classes=["flat"],
                halign=Gtk.Align.CENTER,
            )
            offer.connect("clicked", lambda _: new_install())
            box.append(offer)

        self.set_child(
            Adw.StatusPage(
                title=translate("Where is GAMMA installed?"),
                icon_name="folder-symbolic",
                child=Adw.Clamp(child=box, maximum_size=560),
            )
        )
        self._refresh()

    def _refresh(self) -> None:
        for name, row in self._rows.items():
            row.set_subtitle(str(self._folders[name] or self._translate("Not chosen")))

        self._open.set_sensitive(all(self._folders.values()))

    def _choose(self, _: Gtk.Button, name: str) -> None:
        dialog = Gtk.FileDialog(title=self._rows[name].get_title())
        root = self.get_root()
        dialog.select_folder(root if isinstance(root, Gtk.Window) else None, None, self._on_chosen, name)

    def _on_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, name: str) -> None:
        try:
            path = dialog.select_folder_finish(result).get_path()
        except GLib.Error:
            # The user closed the dialog.
            return

        if path:
            self.set_folder(name, Path(path))

    def set_folder(self, name: str, folder: Path) -> None:
        """Take a folder, and the other folder beside it, unless the user chose that one too."""
        self._folders[name] = folder
        self._picked.add(name)
        other = "gamma" if name == "anomaly" else "anomaly"

        if other not in self._picked:
            self._folders[other] = _sibling(folder, other) or self._folders[other]

        self._refresh()

    def _on_open(self, _: Gtk.Button) -> None:
        anomaly, gamma = self._folders["anomaly"], self._folders["gamma"]

        if anomaly is None or gamma is None:
            return

        # If the folders are wrong, the window comes back to this page with the reason.
        self._chosen(Install(anomaly, gamma))
