"""The page that adds the ReShade files to the game and selects a preset."""

from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from gamma_gui.core.errors import explain
from gamma_gui.core.guard import GameRunningError
from gamma_gui.core.install import Install
from gamma_gui.core.reinstall import Original
from gamma_gui.core.reshade import Reshade, ReshadePreset, State
from gamma_gui.i18n import Translator

_STATES = {
    State.NONE: "The files of the app are not in the game",
    State.INSTALLED: "The files of the app are in the game",
    State.DAMAGED: "Files are missing, or the game uses another folder. A GAMMA update can cause this.",
}


class ReshadePage(Adw.Bin):
    """Import, install, select, repair and remove. Each action writes at once."""

    def __init__(
        self,
        install: Install,
        translate: Translator,
        tell: Callable[[str, str], None],
        notify: Callable[[str], None],
    ) -> None:
        super().__init__()
        self._install = install
        self._translate = translate
        self._tell = tell
        self._notify = notify
        self.refresh()

    def refresh(self) -> None:
        """Read the state of the files again."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

        try:
            self._reshade = Reshade(self._install)
            box.append(self._build_files())
            box.append(self._build_original())
            box.append(self._build_presets())
        except Exception as error:
            # Damaged ReShade files must not keep the other pages from the user.
            self.set_child(
                Adw.StatusPage(
                    icon_name="dialog-warning-symbolic",
                    title=self._translate("The ReShade files cannot be read"),
                    description=GLib.markup_escape_text(explain(error, self._translate)),
                )
            )
            return

        clamp = Adw.Clamp(
            child=box, maximum_size=760, margin_top=18, margin_bottom=24, margin_start=16, margin_end=16
        )
        self.set_child(Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER))

    def _button(self, text: str, action: Callable[[], object], *classes: str) -> Gtk.Button:
        button = Gtk.Button(label=self._translate(text), valign=Gtk.Align.CENTER, css_classes=list(classes))
        button.connect("clicked", lambda _: action())

        return button

    def _build_files(self) -> Gtk.Widget:
        translate, reshade = self._translate, self._reshade
        group = Adw.PreferencesGroup(title=translate("Files"))
        state = reshade.state
        row = Adw.ActionRow(title=translate(_STATES[state]), use_markup=False, title_lines=0)
        group.add(row)

        if state is State.NONE:
            text = translate("{} files are ready. You can import more, for example from the folder of a mod.")
            row.set_subtitle(text.format(reshade.pack_size))
            row.add_suffix(self._button("Import…", self._on_import))
            row.add_suffix(self._button("Add to the game", self._on_install, "suggested-action"))
        else:
            row.set_subtitle(translate("Your edited presets are kept when you remove the files."))
            row.add_suffix(self._button("Remove", lambda: self._do(reshade.remove, "Removed.")))

            if state is State.DAMAGED:
                row.add_suffix(
                    self._button("Repair", lambda: self._do(reshade.repair, "Repaired."), "suggested-action")
                )

        if holder := reshade.hidden_by:
            warning = Adw.ActionRow(
                title=translate("The game reads the ReShade files of {}").format(holder),
                subtitle=translate(
                    "In Mod Organizer 2, turn the mod off, or move the files out of overwrite."
                ),
                use_markup=False,
            )
            warning.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
            group.add(warning)

        return group

    def _build_original(self) -> Gtk.Widget:
        """Show how the ReShade in the game differs from the copy that GAMMA keeps."""
        translate, original = self._translate, Original(self._reshade)
        group = Adw.PreferencesGroup(title=translate("ReShade of GAMMA"))
        found = original.check()
        row = Adw.ActionRow(use_markup=False, title_lines=0)
        group.add(row)

        if not original.available:
            row.set_title(translate("The files cannot be checked"))
            row.set_subtitle(
                translate("The copy that GAMMA keeps is missing. An update of GAMMA brings it back.")
            )
        elif found.missing:
            row.set_title(translate("Missing files: {}").format(len(found.missing)))
            row.set_subtitle(translate("The app adds only these files, and changes no other file."))
            row.add_suffix(
                self._button(
                    "Add missing files…",
                    lambda: self._add_missing(original, found.missing),
                    "suggested-action",
                )
            )
        else:
            row.set_title(translate("No file is missing"))

        again = Adw.ActionRow(
            title=translate("Changed files: {}").format(len(found.changed)),
            subtitle=translate("A reinstall brings back the files of GAMMA, and keeps your versions."),
            use_markup=False,
            sensitive=original.available,
        )
        again.add_suffix(
            self._button(
                "Reinstall ReShade…", lambda: self._reinstall(original, found.changed, found.missing)
            )
        )
        group.add(again)

        return group

    def _add_missing(self, original: Original, missing: list[str]) -> None:
        translate = self._translate
        self._confirm(
            translate("Add the missing files?"),
            translate("The files come from the copy that GAMMA keeps."),
            missing,
            translate("Add"),
            lambda: self._do(original.add_missing, "Added."),
        )

    def _reinstall(self, original: Original, changed: list[str], missing: list[str]) -> None:
        translate = self._translate

        def run() -> None:
            result = original.reinstall()
            lines = []

            if result.edited:
                lines.append(translate("Your edited presets: {}").format(", ".join(result.edited)))

            if result.inactive:
                lines.append(
                    translate(
                        "The game uses the version of GAMMA now. To use {}, select “Add to the game”, then choose it."
                    ).format(result.inactive)
                )

            if result.folder:
                lines.append(translate("The other replaced files are in {}").format(result.folder))

            if lines:
                self._tell(translate("ReShade is installed again."), "\n\n".join(lines))

        self._confirm(
            translate("Reinstall ReShade?"),
            translate(
                "The app replaces the changed files and adds the missing ones. ReShade.ini stays as it is."
            )
            if "ReShade.ini" not in changed + missing
            else translate("The app replaces the changed files and adds the missing ones, also ReShade.ini."),
            [*changed, *missing],
            translate("Reinstall"),
            lambda: self._do(run, "ReShade is installed again."),
        )

    def _confirm(
        self, title: str, text: str, names: list[str], answer: str, action: Callable[[], None]
    ) -> None:
        dialog = Adw.AlertDialog(heading=title, body=text)

        if names:
            label = Gtk.Label(label="\n".join(names), xalign=0, wrap=True)
            dialog.set_extra_child(
                Gtk.ScrolledWindow(
                    child=label, propagate_natural_height=True, max_content_height=260, min_content_width=360
                )
            )

        dialog.add_response("cancel", self._translate("Cancel"))
        dialog.add_response("yes", answer)
        dialog.connect("response", lambda _, response: action() if response == "yes" else None)
        dialog.present(self)

    def _build_presets(self) -> Gtk.Widget:
        translate, reshade = self._translate, self._reshade
        complete = Adw.PreferencesGroup(
            title=translate("Active preset"),
            description=translate("A click saves the choice. In the game, the Home key opens ReShade."),
        )
        partial = Adw.PreferencesGroup(
            title=translate("Presets with missing files"),
            description=translate(
                "The game does not have these shaders or textures, so some effects do not work."
            ),
        )
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        box.append(complete)
        first: Gtk.CheckButton | None = None
        selected = reshade.selected
        usable = reshade.hidden_by is None
        presets = reshade.presets()

        for preset in presets:
            row = Adw.ActionRow(title=preset.name, subtitle=", ".join(preset.missing), use_markup=False)
            tick = Gtk.CheckButton(active=preset.name == selected, group=first, valign=Gtk.Align.CENTER)
            tick.connect("toggled", self._on_select, preset)
            first = first or tick
            row.add_prefix(tick)
            row.set_activatable_widget(tick)
            row.set_sensitive(usable)
            (partial if preset.missing else complete).add(row)

        if not presets:
            complete.add(Adw.ActionRow(title=translate("No preset found"), use_markup=False))

        if any(preset.missing for preset in presets):
            box.append(partial)

        return box

    def _on_select(self, tick: Gtk.CheckButton, preset: ReshadePreset) -> None:
        if not tick.get_active():
            return

        # The row shows the choice already. A new page would scroll back to the top.
        damaged = self._reshade.state is State.DAMAGED
        text = "Saved. The next start of the game uses the values."
        self._do(lambda: self._reshade.select(preset.name), text, refresh=damaged)

    def _on_install(self) -> None:
        reshade = self._reshade
        self._do(reshade.install, "Added. Choose a preset below.")

    def _on_import(self) -> None:
        dialog = Gtk.FileDialog(title=self._translate("Folder with ReShade files"))
        root = self.get_root()

        def chosen(_: object, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.select_folder_finish(result).get_path()
            except GLib.Error:
                # The user closed the dialog.
                return

            if path:
                self.load(Path(path))

        dialog.select_folder(root if isinstance(root, Gtk.Window) else None, None, chosen)

    def load(self, folder: Path) -> None:
        """Import the files of a folder."""
        self._do(lambda: self._reshade.import_pack(folder), "Imported.")

    def _do(self, action: Callable[[], object], done: str, refresh: bool = True) -> None:
        translate = self._translate

        try:
            action()
        except GameRunningError:
            self._tell(
                translate("Close the game first"),
                translate("The game writes its settings when it closes, and would overwrite your changes."),
            )
        except Exception as error:
            # The page must show the real state again after any failure.
            self._tell(translate("The action did not finish"), explain(error, translate))
        else:
            self._notify(translate(done))

            if not refresh:
                return

        # A row that sent this signal must not go away before the signal ends.
        GLib.idle_add(self.refresh)
