"""The dialog for the name, the icon and the pictures of the entry in Steam."""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk

from gamma_gui.core.errors import explain
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import Entry
from gamma_gui.engine.steam_look import ART, Look, Plan, default_look, prepare, read_present, with_name
from gamma_gui.i18n import Translator

_ICON = "icon"
_PARTS = {
    _ICON: ("Icon", "The small picture beside the name"),
    "cover": ("Cover", "Upright, 600 x 900"),
    "banner": ("Banner", "Wide, 920 x 430"),
    "background": ("Background", "Behind the title, 1920 x 620"),
    "logo": ("Logo", "The title on the background, with transparent parts"),
}
_KEEP, _APP, _FILE = range(3)
_PREVIEW = (150, 72)


def _read_preview(path: Path) -> Gdk.Paintable | None:
    """Return a small copy of a picture, or nothing if it is not readable."""
    # A read of a pipe or a device can wait forever.
    if not path.is_file():
        return None

    try:
        texture = Gdk.Texture.new_from_filename(str(path))
    except GLib.Error:
        # The check of the choice names a file that is no picture.
        return None

    width, height = texture.get_width(), texture.get_height()
    scale = min(_PREVIEW[0] / width, _PREVIEW[1] / height)
    size = Graphene.Size().init(width * scale, height * scale)
    snapshot = Gtk.Snapshot()
    snapshot.append_scaled_texture(
        texture, Gsk.ScalingFilter.TRILINEAR, Graphene.Rect().init(0, 0, size.width, size.height)
    )

    return snapshot.to_paintable(size)


class LookDialog(Adw.Dialog):
    """Ask for a look and give the plan of its changes to the caller."""

    def __init__(self, entry: Entry, translate: Translator, use: Callable[[Plan], None]) -> None:
        """Raise a ``SteamError`` if the present look is not readable."""
        self._present = read_present(entry)
        super().__init__(title=translate("Name and pictures"), content_width=620, content_height=680)
        self._entry = entry
        self._translate = translate
        self._use = use
        self._plan: Plan | None = None
        # The plan of the pictures alone, or the reason why there is none.
        self._pictures: Plan | SteamError
        self._files: dict[str, Path] = {}
        self._menus: dict[str, Gtk.DropDown] = {}
        self._previews: dict[str, Gtk.Picture] = {}
        preset = default_look(self._present)

        self._name = Adw.EntryRow(title=translate("Name in the library"), use_markup=False)
        self._name.set_text(preset.name or self._present.name)
        self._name.set_sensitive(self._present.can_rename)
        self._name.connect("changed", lambda _: self._check_name())
        names = Adw.PreferencesGroup()
        names.add(self._name)

        if not self._present.can_rename:
            names.set_description(
                translate(
                    "The name stays, because this old entry would lose its Proton folder with another one."
                )
            )

        pictures = Adw.PreferencesGroup(
            title=translate("Pictures"),
            description=translate(
                "Steam shows new pictures after its next start. The old ones go to a backup."
            ),
        )

        for part in _PARTS:
            is_preset = preset.icon is not None if part == _ICON else part in preset.pictures
            pictures.add(self._build_row(part, _APP if is_preset else _KEEP))

        self._problem = Gtk.Label(wrap=True, xalign=0, css_classes=["error"], visible=False)
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=12,
            margin_bottom=18,
            margin_start=18,
            margin_end=18,
        )

        for child in (names, pictures, self._problem):
            page.append(child)

        cancel = Gtk.Button(label=translate("Cancel"))
        cancel.connect("clicked", lambda _: self.close())
        self._apply = Gtk.Button(label=translate("Apply"), css_classes=["suggested-action"])
        self._apply.connect("clicked", self._on_apply)
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_start(cancel)
        header.pack_end(self._apply)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=page, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(header)
        self.set_child(view)
        self._check()

    def _present_file(self, part: str) -> Path | None:
        return self._present.icon if part == _ICON else self._present.pictures.get(part)

    def _build_row(self, part: str, choice: int) -> Adw.ActionRow:
        translate = self._translate
        title, text = _PARTS[part]
        row = Adw.ActionRow(title=translate(title), subtitle=translate(text), subtitle_lines=0)
        keep = translate("Keep the present one") if self._present_file(part) else translate("None")
        menu = Gtk.DropDown.new_from_strings(
            [keep, translate("The one of the app"), translate("Choose a file…")]
        )
        menu.set_valign(Gtk.Align.CENTER)
        menu.set_selected(choice)
        menu.update_property([Gtk.AccessibleProperty.LABEL], [translate(title)])
        menu.connect("notify::selected", partial(self._on_choice, part))
        preview = Gtk.Picture(can_shrink=False, valign=Gtk.Align.CENTER, margin_top=6, margin_bottom=6)
        self._menus[part], self._previews[part] = menu, preview
        row.add_suffix(preview)
        row.add_suffix(menu)
        self._show_preview(part)

        return row

    def _chosen(self, part: str) -> Path | None:
        """Return the new file of a part, or nothing if the present one stays."""
        match self._menus[part].get_selected():
            case 1:
                return ART / f"{part}.png"
            case 2:
                return self._files.get(part)
            case _:
                return None

    def _show_preview(self, part: str) -> None:
        path = self._chosen(part) or self._present_file(part)
        self._previews[part].set_paintable(_read_preview(path) if path else None)

    def _on_choice(self, part: str, menu: Gtk.DropDown, _: object) -> None:
        if menu.get_selected() == _FILE and part not in self._files:
            self._ask_file(part)

            return

        if menu.get_selected() != _FILE:
            # A later choice of a file asks again.
            self._files.pop(part, None)

        self._show_preview(part)
        self._check()

    def _ask_file(self, part: str) -> None:
        kinds = Gtk.FileFilter(name=self._translate("Pictures"), mime_types=["image/png", "image/jpeg"])
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(kinds)
        dialog = Gtk.FileDialog(title=self._translate("Choose a file…"), filters=filters)
        root = self.get_root()
        dialog.open(root if isinstance(root, Gtk.Window) else None, None, partial(self._on_file, part))

    def _on_file(self, part: str, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            # The user closed the dialog.
            file = None

        path = file.get_path() if file else None
        self.choose_file(part, Path(path) if path else None)

    def choose_file(self, part: str, path: Path | None) -> None:
        """Use a file for one part, or go back to the present one."""
        if path is None:
            self._menus[part].set_selected(_KEEP)

            return

        self._files[part] = path
        self._menus[part].set_selected(_FILE)
        self._show_preview(part)
        self._check()

    def _check(self) -> None:
        """Allow the change only if it is valid and changes something."""
        look = Look(
            None,
            self._chosen(_ICON),
            {part: path for part in _PARTS if part != _ICON and (path := self._chosen(part))},
        )

        try:
            self._pictures = prepare(self._entry, look)
        except SteamError as error:
            self._pictures = error

        self._check_name()

    def _check_name(self) -> None:
        """Check the name alone. A read of all pictures at each key makes the typing slow."""
        problem = ""

        try:
            if isinstance(self._pictures, SteamError):
                raise self._pictures

            self._plan = with_name(
                self._pictures, self._name.get_text() if self._present.can_rename else None
            )
        except SteamError as error:
            self._plan = None
            problem = explain(error, self._translate)

        self._problem.set_label(problem)
        self._problem.set_visible(bool(problem))
        self._apply.set_sensitive(self._plan is not None and not self._plan.is_empty)

    def _on_apply(self, _: Gtk.Button) -> None:
        # The files can be different from the ones at the last check.
        self._check()

        if self._plan and not self._plan.is_empty:
            self.close()
            self._use(self._plan)
