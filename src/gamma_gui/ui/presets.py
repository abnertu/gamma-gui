"""The page with the presets and the history of saves."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from gamma_gui.core.backups import Backup
from gamma_gui.core.catalog import Catalog, Kind, Skip
from gamma_gui.core.errors import explain
from gamma_gui.core.ltx import printable
from gamma_gui.core.presets import (
    Change,
    Library,
    Plan,
    Preset,
    PresetError,
    UnsavedChangesError,
    differences,
    is_active,
    stage,
)
from gamma_gui.core.settings import Key
from gamma_gui.i18n import Translator

_HISTORY = 10
_WIDE = 32
_SKIPPED = {
    Skip.MISSING: "This install does not have it.",
    Skip.GAME_ONLY: "Change this in the game.",
    Skip.INVALID: "The option does not accept the value.",
}


def _scrolled(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    clamp = Adw.Clamp(
        child=child, maximum_size=760, margin_top=18, margin_bottom=24, margin_start=16, margin_end=16
    )

    return Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER)


def _time(backup: Backup) -> str:
    return datetime.strptime(backup.name, "%Y-%m-%d_%H-%M-%S-%f").strftime("%Y-%m-%d %H:%M:%S")


def describe(catalog: Catalog, translate: Translator, change: Change) -> tuple[str, str, str, str]:
    """Return the title, the detail, the old value and the new value of a change, as the menu shows them."""
    option = catalog.owner(change.key)

    # The key of a console command shows as it is, because its file has another form of the value.
    if option is None or option.key != change.key:
        old, new = ("—" if value is None else printable(value) for value in (change.old, change.new))

        return printable(change.key.name), "", old, new

    def show(value: str | None) -> str:
        if value is None:
            return "—"

        if option.kind is Kind.SWITCH:
            return translate("On" if value == "true" else "Off")

        return next((choice.label for choice in option.choices if choice.value == value), printable(value))

    title = " › ".join((*option.groups[-1:], option.label))

    return title, change.key.name, show(change.old), show(change.new)


class PresetsPage(Adw.Bin):
    """Apply, create, import and export presets, and go back to an earlier save."""

    def __init__(
        self,
        catalog: Catalog,
        translate: Translator,
        save: Callable[[str], bool],
        restore: Callable[[Backup], None],
        tell: Callable[[str, str], None],
    ) -> None:
        super().__init__()
        self._catalog = catalog
        self._translate = translate
        self._save = save
        self._restore = restore
        self._tell = tell
        self._library = Library()
        self.refresh()

    def refresh(self) -> None:
        """Read the presets and the backups again."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        box.append(self._build_presets())
        box.append(self._build_history())
        self.set_child(_scrolled(box))

    def _button(self, text: str, action: Callable[[], object], *classes: str) -> Gtk.Button:
        button = Gtk.Button(label=self._translate(text), valign=Gtk.Align.CENTER, css_classes=list(classes))
        button.connect("clicked", lambda _: action())

        return button

    def _icon(self, icon: str, text: str, action: Callable[[], object]) -> Gtk.Button:
        button = Gtk.Button(
            icon_name=icon,
            tooltip_text=self._translate(text),
            valign=Gtk.Align.CENTER,
            css_classes=["flat"],
        )
        button.connect("clicked", lambda _: action())

        return button

    def _build_presets(self) -> Gtk.Widget:
        translate = self._translate
        tools = Gtk.Box(spacing=6)
        tools.append(self._button("Import…", self._on_import, "flat"))
        tools.append(self._button("New…", self.create, "flat"))
        group = Adw.PreferencesGroup(title=translate("Presets"), header_suffix=tools)

        for preset in self._library.presets():
            group.add(self._preset_row(preset))

        for path, error in self._library.damaged.items():
            row = Adw.ActionRow(title=path.name, subtitle=explain(error, translate), use_markup=False)
            row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
            group.add(row)

        return group

    def _preset_row(self, preset: Preset) -> Gtk.Widget:
        translate = self._translate
        parts = [translate("{} values").format(len(preset.values))]

        if is_active(self._catalog, preset):
            parts.insert(0, translate("In use"))

        text = translate(preset.description) if preset.shipped else preset.description
        subtitle = "\n".join(part for part in (text, " · ".join(parts)) if part)
        row = Adw.ActionRow(title=preset.name, subtitle=subtitle, use_markup=False)
        row.add_suffix(self._icon("document-save-as-symbolic", "Export…", lambda: self._on_export(preset)))

        if not preset.shipped:
            row.add_suffix(
                self._icon("user-trash-symbolic", "Move to the trash", lambda: self._on_trash(preset))
            )

        row.add_suffix(self._button("Apply…", lambda: self.preview(preset)))

        return row

    def _build_history(self) -> Gtk.Widget:
        translate = self._translate
        group = Adw.PreferencesGroup(
            title=translate("History"),
            description=translate("Each save keeps the files from before it. Restore one to undo that save."),
        )
        backups = self._catalog.settings.backups.list()
        shown = backups[-_HISTORY:][::-1]

        if backups and backups[0] not in shown:
            # The oldest one holds the settings from before the app.
            shown.append(backups[0])

        for backup in shown:
            row = Adw.ActionRow(title=self._reason(backup), subtitle=_time(backup), use_markup=False)
            row.add_suffix(self._button("Restore…", lambda backup=backup: self._on_restore(backup)))  # type: ignore[misc]
            group.add(row)

        if not shown:
            group.add(Adw.ActionRow(title=translate("Nothing was saved yet"), use_markup=False))

        return group

    def _reason(self, backup: Backup) -> str:
        kind, _, rest = backup.reason.partition(" ")

        match kind:
            case "preset":
                return self._translate("Before the preset {}").format(rest)
            case "import":
                return self._translate("Before an import")
            case "restore":
                return self._translate("Before a restore")
            case "settings":
                return self._translate("Before a change of settings")
            case _:
                return self._translate("Before a command: {}").format(backup.reason)

    def _change_row(self, change: Change) -> Adw.ActionRow:
        title, detail, old, new = describe(self._catalog, self._translate, change)
        row = Adw.ActionRow(title=title, subtitle=detail, use_markup=False, title_lines=2)
        wide = len(old + new) > _WIDE
        space = "\n" if wide else " "
        row.add_suffix(
            Gtk.Label(label=f"{old}{space}→ {new}", xalign=1, justify=Gtk.Justification.RIGHT, wrap=wide)
        )

        return row

    def _dialog(self, title: str, content: Gtk.Widget, button: Gtk.Button | None) -> Adw.Dialog:
        dialog = Adw.Dialog(title=title, content_width=680, content_height=600)
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(Adw.HeaderBar())

        if button:
            bar = Gtk.ActionBar()
            bar.pack_end(button)
            view.add_bottom_bar(bar)

        dialog.set_child(view)
        dialog.present(self)

        return dialog

    def preview(self, preset: Preset) -> Adw.Dialog | None:
        """Show each old and new value. The preset changes the files only after the user agrees."""
        translate = self._translate
        settings = self._catalog.settings

        try:
            plan = stage(self._catalog, preset)
        except UnsavedChangesError:
            self._tell(
                translate("Save or discard your changes first"),
                translate("A preset would otherwise save them too."),
            )
            return None

        # The dialog can stay open for long, so the save stages the preset again.
        settings.reload()

        def confirm() -> None:
            dialog.close()
            self._apply(preset, plan)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

        if plan.changes:
            group = Adw.PreferencesGroup(title=translate("Changes"))

            for change in plan.changes:
                group.add(self._change_row(change))

            box.append(group)
        else:
            box.append(Adw.StatusPage(title=translate("All values are already set")))

        if plan.skipped:
            box.append(self._skipped(plan))

        button = self._button("Apply", confirm, "suggested-action") if plan.changes else None
        dialog = self._dialog(preset.name, _scrolled(box), button)

        return dialog

    def _skipped(self, plan: Plan) -> Gtk.Widget:
        group = Adw.PreferencesGroup(title=self._translate("Skipped"))

        for key, reason in plan.skipped.items():
            group.add(
                Adw.ActionRow(
                    title=printable(key.name), subtitle=self._translate(_SKIPPED[reason]), use_markup=False
                )
            )

        return group

    def _apply(self, preset: Preset, shown: Plan) -> None:
        settings = self._catalog.settings

        if stage(self._catalog, preset) != shown:
            settings.reload()
            self._tell(
                self._translate("Another program changed the settings"),
                self._translate("Nothing was saved. Open the preset again to see the new changes."),
            )
        elif not self._save(f"preset {preset.name}"):
            settings.reload()

    def _on_restore(self, backup: Backup) -> None:
        translate = self._translate

        if self._catalog.settings.changes():
            self._tell(translate("Save or discard your changes first"), "")
            return

        dialog = Adw.AlertDialog(
            heading=translate("Restore the settings from {}?").format(_time(backup)),
            body=translate(
                "This also undoes each later change, in the app and in the game. The history keeps the current settings too."
            ),
        )
        dialog.add_response("cancel", translate("Cancel"))
        dialog.add_response("restore", translate("Restore"))
        dialog.connect("response", lambda _, answer: self._restore(backup) if answer == "restore" else None)
        dialog.present(self)

    def create(self) -> Adw.Dialog | None:
        """Let the user choose which changes a new preset stores."""
        translate = self._translate
        backups = self._catalog.settings.backups.list()[::-1]

        if not backups:
            self._tell(
                translate("Nothing was saved yet"),
                translate("A preset stores what you changed. Change and save some settings first."),
            )
            return None

        times = Gtk.StringList.new([f"{_time(backup)}  {self._reason(backup)}" for backup in backups])
        since = Adw.ComboRow(title=translate("Changes since"), model=times, selected=len(backups) - 1)
        name = Adw.EntryRow(title=translate("Name"))
        top = Adw.PreferencesGroup()
        top.add(name)
        top.add(since)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        box.append(top)
        ticks: dict[Key, tuple[Gtk.CheckButton, str]] = {}
        groups: list[Adw.PreferencesGroup] = []

        def update(*_: object) -> None:
            chosen = any(tick.get_active() for tick, _ in ticks.values())
            save.set_sensitive(chosen and bool(name.get_text().strip()))

        def tick_all(every: Gtk.CheckButton) -> None:
            for tick, _ in ticks.values():
                tick.set_active(every.get_active())

        def fill(*_: object) -> None:
            for group in groups:
                box.remove(group)

            groups.clear()
            ticks.clear()
            changes = differences(self._catalog, backups[since.get_selected()])
            every = Gtk.CheckButton(label=translate("All"), active=True)
            group = Adw.PreferencesGroup(
                title=translate("{} changed values").format(len(changes)), header_suffix=every
            )

            for change in changes:
                tick = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
                tick.connect("toggled", update)
                row = self._change_row(change)
                row.add_prefix(tick)
                row.set_activatable_widget(tick)
                group.add(row)
                ticks[change.key] = tick, change.new or ""

            every.connect("toggled", tick_all)
            box.append(group)
            groups.append(group)
            update()

        def store() -> None:
            values = {key: value for key, (tick, value) in ticks.items() if tick.get_active()}

            try:
                self._library.add(Preset(name.get_text().strip(), "", values))
            except FileExistsError:
                name.add_css_class("error")
                name.set_title(translate("This name is in use"))
            except OSError as error:
                self._tell(translate("The preset was not saved"), explain(error, self._translate))
            else:
                dialog.close()
                self.refresh()

        save = self._button("Save", store, "suggested-action")
        name.connect("changed", update)
        since.connect("notify::selected", fill)
        fill()
        dialog = self._dialog(translate("New preset"), _scrolled(box), save)

        return dialog

    def _window(self) -> Gtk.Window | None:
        root = self.get_root()

        return root if isinstance(root, Gtk.Window) else None

    def _on_import(self) -> None:
        dialog = Gtk.FileDialog(title=self._translate("Import a preset"))

        def chosen(_: object, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                # The user closed the dialog.
                return

            if path:
                self.load(Path(path))

        dialog.open(self._window(), None, chosen)

    def load(self, path: Path) -> None:
        """Import a file, or say what is wrong with it."""
        translate = self._translate
        title = translate("The file was not imported")

        try:
            self._library.load(path)
        except PresetError as error:
            self._tell(
                title, translate("The file is not a valid preset. {}").format(explain(error, translate))
            )
        except FileExistsError as error:
            self._tell(title, translate("A preset has the name {} already.").format(error))
        except OSError as error:
            self._tell(title, explain(error, self._translate))
        else:
            self.refresh()

    def _on_export(self, preset: Preset) -> None:
        file_name = preset.path.name if preset.path else "preset.toml"
        dialog = Gtk.FileDialog(title=self._translate("Export a preset"), initial_name=file_name)

        def chosen(_: object, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.save_finish(result).get_path()
            except GLib.Error:
                # The user closed the dialog.
                return

            if not path:
                return

            try:
                Path(path).write_text(preset.render(), "utf-8")
            except OSError as error:
                self._tell(self._translate("The preset was not saved"), explain(error, self._translate))

        dialog.save(self._window(), None, chosen)

    def _on_trash(self, preset: Preset) -> None:
        try:
            Gio.File.new_for_path(str(preset.path)).trash(None)
        except GLib.Error as error:
            self._tell(self._translate("The preset was not removed"), error.message)

        self.refresh()
