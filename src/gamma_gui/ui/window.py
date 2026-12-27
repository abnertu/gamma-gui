"""The main window: load the install, show the pages and save the changes."""

from collections.abc import Callable
from datetime import date
from functools import partial
from pathlib import Path
from threading import Thread

from gi.repository import Adw, Gio, GLib, Gtk

from gamma_gui.config import Config
from gamma_gui.core.backups import Backup
from gamma_gui.core.catalog import Catalog
from gamma_gui.core.errors import AppError, explain
from gamma_gui.core.guard import GameRunningError, running_programs
from gamma_gui.core.install import Install
from gamma_gui.core.menus import MissingToolError
from gamma_gui.core.save import ChangedOnDiskError
from gamma_gui.core.settings import Settings
from gamma_gui.core.transfer import Import, ImportPlan, export_settings
from gamma_gui.engine.components import SteamWork
from gamma_gui.engine.install import new_cache
from gamma_gui.engine.organizer import did_run
from gamma_gui.engine.verify import open_cache
from gamma_gui.engine.web import Client
from gamma_gui.engine.work import Phase, Work
from gamma_gui.i18n import LANGUAGES, Translator
from gamma_gui.ui.gamma import GammaPage, InstallPage, is_complete, needs_first_start
from gamma_gui.ui.presets import PresetsPage
from gamma_gui.ui.reshade import ReshadePage
from gamma_gui.ui.settings import SettingsPage
from gamma_gui.ui.setup import SetupPage
from gamma_gui.ui.transfer import ImportDialog

_GAME_CHECK_SECONDS = 5


class MainWindow(Adw.ApplicationWindow):
    """Show the app in one language. An earlier window can hand over its unsaved changes and its update."""

    def __init__(
        self,
        application: Adw.Application,
        config: Config,
        catalog: Catalog | None = None,
        work: Work | None = None,
        steam: SteamWork | None = None,
    ) -> None:
        super().__init__(application=application, title="GAMMA GUI", default_width=1180, default_height=780)
        self._config = config
        self._translate = translate = Translator(config.language)
        self.catalog = catalog
        self._close_after_work = False
        # Why the settings of a complete install are not readable.
        self._failure: Exception | None = None
        self._settings_page: SettingsPage | None = None
        self._presets_page: PresetsPage | None = None
        self._reshade_page: ReshadePage | None = None
        self._gamma_page: GammaPage | None = None
        # The update of the present install.
        self.work = work
        # The setup of Steam for the present install.
        self.steam = steam

        if work:
            work.changed = self._announce_work

        self._change_folder = Gio.SimpleAction(name="change-folder", enabled=False)
        self._change_folder.connect("activate", self._on_change_folder)
        self.add_action(self._change_folder)

        self._export = Gio.SimpleAction(name="export", enabled=False)
        self._export.connect("activate", lambda *_: self._settle_changes(self._choose_export))
        self.add_action(self._export)
        self._import = Gio.SimpleAction(name="import", enabled=False)
        self._import.connect("activate", lambda *_: self._settle_changes(self._choose_import))
        self.add_action(self._import)

        self._stack = Adw.ViewStack()
        self._switcher = Adw.ViewSwitcher(stack=self._stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        self._title = Adw.WindowTitle(title="GAMMA GUI")
        self._header = Adw.HeaderBar(title_widget=self._title)
        self._header.pack_end(
            Gtk.MenuButton(
                icon_name="open-menu-symbolic",
                menu_model=self._build_menu(),
                tooltip_text=translate("Main menu"),
            )
        )
        self._running = Adw.Banner(title=translate("The game runs. Close it before you save."))
        self._interrupted = Adw.Banner(
            title=translate("The last save did not finish. The two settings files do not match."),
            button_label=translate("Restore the backup"),
        )
        self._interrupted.connect("button-clicked", self._on_restore)

        self._count = Gtk.Label()
        discard = Gtk.Button(label=translate("Discard"))
        discard.connect("clicked", lambda _: self._reload())
        save = Gtk.Button(label=translate("Save"), css_classes=["suggested-action"])
        save.connect("clicked", lambda _: self.save())
        bar = Gtk.ActionBar()
        bar.pack_start(self._count)
        bar.pack_end(save)
        bar.pack_end(discard)
        self._bar = Gtk.Revealer(child=bar)

        self._view = Adw.ToolbarView()

        for top in (self._header, self._interrupted, self._running):
            self._view.add_top_bar(top)

        self._view.add_bottom_bar(self._bar)
        self._toasts = Adw.ToastOverlay(child=self._view)
        self.set_content(self._toasts)
        self.connect("close-request", self._on_close)
        timer = GLib.timeout_add_seconds(_GAME_CHECK_SECONDS, self._check_game)
        self.connect("destroy", lambda _: GLib.source_remove(timer))

        if catalog:
            self._show_catalog(catalog)
        elif work:
            self._show_gamma_only()
        elif config.anomaly and config.gamma:
            self._load(Install(Path(config.anomaly), Path(config.gamma)))
        else:
            self._show_setup(None, "")

    def _build_menu(self) -> Gio.Menu:
        languages = Gio.Menu()

        for code, label in LANGUAGES.items():
            languages.append(label, f"app.language::{code}")

        transfer = Gio.Menu()
        transfer.append(self._translate("Export all settings…"), "win.export")
        transfer.append(self._translate("Import all settings…"), "win.import")
        menu = Gio.Menu()
        menu.append_section(None, transfer)
        menu.append(self._translate("Change the game folder…"), "win.change-folder")
        menu.append_section(self._translate("Language"), languages)

        return menu

    def _show_setup(self, install: Install | None, message: str) -> None:
        # The user can go back to an install that is open already.
        cancel = self._show_pages if self.catalog else None
        self._leave_pages()
        self._view.set_content(
            SetupPage(install, message, self._translate, self._load, cancel, self._show_new_install)
        )

    def _show_new_install(self, message: str = "", folders: dict[str, Path] | None = None) -> None:
        self._leave_pages()
        self._view.set_content(
            InstallPage(self._translate, self.make_install, self._leave_new_install, message, folders)
        )

    def _leave_new_install(self) -> None:
        if self.catalog:
            self._show_pages()
        elif self._config.anomaly and self._config.gamma:
            self._load(Install(Path(self._config.anomaly), Path(self._config.gamma)))
        else:
            self._show_setup(None, "")

    def _announce_work(self) -> None:
        # The call comes from the thread of the work.
        GLib.idle_add(self._on_work)

    def make_install(self, install: Install, cache: Path) -> None:
        """Install GAMMA into new folders."""
        browser = self._config.moddb_downloads == "browser"
        self.work = Work(
            install,
            lambda: new_cache(cache, Client(), browser=browser),
            self._announce_work,
            new=True,
        )
        self.catalog = None

        if self.work.phase is Phase.UNFINISHED:
            self.work.finish()
        else:
            self.work.make(self._remember_folders)

        self._show_gamma_only()

    def _prepare_work(self, install: Install) -> None:
        """Keep the work of the same install, because it can still run."""
        if self.work and self.work.install == install:
            return

        browser = self._config.moddb_downloads == "browser"
        self.work = Work(
            install,
            lambda: open_cache(install, Client(), browser=browser),
            self._announce_work,
        )

    def _remember_folders(self) -> None:
        # From here on, a stop leaves an unfinished update, which the next start of the app has to find.
        if self.work:
            install = self.work.install
            self._config.anomaly = str(install.anomaly.resolve())
            self._config.gamma = str(install.gamma.resolve())
            self._config.save()

    def _add_gamma_page(self) -> None:
        assert self.work

        if self._gamma_page:
            self._stack.remove(self._gamma_page)

        if self.steam is None or self.steam.install != self.work.install:
            if self.steam:
                # No page shows the run of the other install any more, so nobody could cancel it.
                self.steam.cancel()

            self.steam = SteamWork(self.work.install)

        self._gamma_page = GammaPage(
            self.work,
            self.steam,
            self._translate,
            before_write=self._settle_changes,
            started=self._remember_folders,
            reload=None if self.catalog else partial(self._load, self.work.install),
            failure=None if self.catalog else self._failure,
        )
        self._stack.add_titled_with_icon(
            self._gamma_page, "gamma", "GAMMA", "software-update-available-symbolic"
        )

    def _show_gamma_only(self) -> None:
        """Show the update without the settings, which are not readable or not there yet."""
        for page in (self._settings_page, self._presets_page, self._reshade_page):
            if page:
                self._stack.remove(page)

        self._settings_page = self._presets_page = self._reshade_page = None
        self._add_gamma_page()
        self._leave_pages()
        self._change_folder.set_enabled(True)
        self._view.set_content(self._stack)

    def _on_work(self) -> None:
        """Show the end of a step. After an update, the settings are new too."""
        work = self.work

        if work is None:
            return

        if self._close_after_work:
            self.destroy()
        elif work.phase is Phase.DONE and not needs_first_start(work.install):
            self._load(work.install)
        elif work.phase is Phase.IDLE and work.is_new:
            # Nothing is in the new folders yet, so the user can choose others.
            message = explain(work.error, self._translate) if work.error else ""
            folders = {
                "anomaly": work.install.anomaly,
                "gamma": work.install.gamma,
                "cache": work.cache.folder,
            }
            self.work = None
            self._show_new_install(message, folders)
        elif self._gamma_page:
            self._gamma_page.refresh()

    def _on_change_folder(self, *_: object) -> None:
        if self.work and self.work.phase is Phase.WORKING:
            self._tell(
                self._translate("An update runs"), self._translate("Cancel it first, or wait for its end.")
            )
        elif self.steam and self.steam.step:
            self._tell(
                self._translate("The setup of Steam runs"),
                self._translate("Cancel it first, or wait for its end."),
            )
        elif self.work:
            install = self.work.install
            self._settle_changes(lambda: self._show_setup(install, ""))

    def _enable_actions(self, enabled: bool) -> None:
        for action in (self._change_folder, self._export, self._import):
            action.set_enabled(enabled)

    def _choose_export(self) -> None:
        name = f"gamma-settings-{date.today().isoformat()}.zip"
        dialog = Gtk.FileDialog(title=self._translate("Export all settings"), initial_name=name)

        def chosen(_: object, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.save_finish(result).get_path()
            except GLib.Error:
                # The user closed the dialog.
                return

            if path:
                self.export_to(Path(path))

        dialog.save(self, None, chosen)

    def export_to(self, path: Path) -> None:
        """Write all settings to a file. The file dialog asked before it replaces one."""
        translate = self._translate

        if self.catalog is None:
            return

        try:
            complete = export_settings(self.catalog.settings.install, path, replace_target=True)
        except (AppError, OSError) as error:
            self._tell(translate("The settings were not exported"), explain(error, translate))
            return

        notes = []

        if running_programs().game:
            notes.append(translate("The game runs. It writes its last changes only when it closes."))

        if not complete:
            notes.append(
                translate(
                    "The copy of GAMMA is missing, so shaders that you put in the game folder are not in the export."
                )
            )

        if notes:
            self._tell(translate("Exported."), "\n\n".join(notes))
        else:
            self._notify(translate("Exported."))

    def _choose_import(self) -> None:
        dialog = Gtk.FileDialog(title=self._translate("Import all settings"))

        def chosen(_: object, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                # The user closed the dialog.
                return

            if path:
                self.import_from(Path(path))

        dialog.open(self, None, chosen)

    def import_from(self, path: Path) -> None:
        """Show what a file changes. The dialog imports it after the user agrees."""
        translate = self._translate

        if self.catalog is None:
            return

        try:
            work = Import(self.catalog, path)
            dialog = ImportDialog(
                self.catalog, work, translate, lambda *choice: self._finish_import(work, *choice)
            )
        except (AppError, OSError) as error:
            self._tell(translate("The settings were not imported"), explain(error, translate))
        else:
            dialog.present(self)

    def _finish_import(self, work: Import, plan: ImportPlan, devices: bool, reshade: bool) -> None:
        translate = self._translate
        title = translate("The settings were not imported")

        try:
            result = work.apply(plan, devices, reshade)
        except GameRunningError:
            self._tell(
                translate("Close the game first"),
                translate("The game writes its settings when it closes, and would overwrite your changes."),
            )
        except ChangedOnDiskError:
            self._tell(title, translate("Another program changed the settings. Open the import again."))
        except (AppError, OSError) as error:
            self._tell(title, explain(error, translate))
        else:
            if result.reshade_error:
                text = translate("Solve this, for example on the ReShade page, then import the file again.")
                self._tell(
                    translate("The settings are imported, but the ReShade preset is not active"),
                    f"{explain(result.reshade_error, translate)}\n\n{text}",
                )
            else:
                self._notify(translate("Imported. The next start of the game uses the values."))

        # Files can be new also after a failure.
        self._refresh()

        if self._reshade_page:
            self._reshade_page.refresh()

    def _leave_pages(self) -> None:
        self._enable_actions(False)
        self._header.set_title_widget(self._title)
        self._bar.set_reveal_child(False)

    def _show_pages(self) -> None:
        self._enable_actions(True)
        self._header.set_title_widget(self._switcher)
        self._view.set_content(self._stack)
        self._update_bar()

    def _load(self, install: Install) -> None:
        self._failure = None
        self._leave_pages()
        self._view.set_content(
            Adw.StatusPage(
                title=self._translate("Reading the options…"),
                description=self._translate("The first time takes a few seconds."),
                child=Adw.Spinner(height_request=48),
            )
        )

        def work() -> None:
            try:
                catalog = Catalog.load(Settings.load(install))
            except Exception as error:
                # Any failure must reach the window. The thread would otherwise leave it in this state.
                GLib.idle_add(self._show_failure, install, error)
            else:
                GLib.idle_add(self._show_catalog, catalog)

        Thread(target=work, daemon=True).start()

    def _show_failure(self, install: Install, error: Exception) -> None:
        self._prepare_work(install)
        assert self.work

        if self.work.phase in (Phase.UNFINISHED, Phase.WORKING) or needs_first_start(install):
            self.catalog = None
            self._show_gamma_only()
        elif is_complete(install) and (isinstance(error, MissingToolError) or not did_run(install)):
            # Other folders do not help here, and the user still needs the steps of Steam.
            self.catalog = None
            self._failure = error
            self._show_gamma_only()
        else:
            self.work = None
            self._show_setup(install, explain(error, self._translate))

    def _show_catalog(self, catalog: Catalog) -> None:
        translate = self._translate
        self.catalog = catalog
        install = catalog.settings.install
        # A folder that did not work never takes the place of the last good one.
        self._config.anomaly, self._config.gamma = str(install.anomaly), str(install.gamma)
        self._config.save()

        for old in (self._settings_page, self._presets_page, self._reshade_page):
            if old:
                self._stack.remove(old)

        self._prepare_work(install)

        self._settings_page = SettingsPage(catalog, translate, self._update_bar)
        self._presets_page = PresetsPage(catalog, translate, self.save, self._restore, self._tell)
        self._stack.add_titled_with_icon(
            self._settings_page, "settings", translate("Settings"), "preferences-system-symbolic"
        )
        self._stack.add_titled_with_icon(
            self._presets_page, "presets", translate("Presets"), "view-list-symbolic"
        )
        self._reshade_page = ReshadePage(install, translate, self._tell, self._notify)
        self._stack.add_titled_with_icon(self._reshade_page, "reshade", "ReShade", "image-x-generic-symbolic")
        self._add_gamma_page()

        if self.work and self.work.phase is not Phase.IDLE:
            self._stack.set_visible_child_name("gamma")

        self._show_pages()
        self._interrupted.set_revealed(catalog.settings.interrupted is not None)
        self._check_game()

    def _check_game(self) -> bool:
        self._running.set_revealed(self.catalog is not None and running_programs().game)

        return GLib.SOURCE_CONTINUE

    def _update_bar(self) -> None:
        count = len(self.catalog.changed()) if self.catalog else 0
        self._count.set_label(self._translate("Changed options: {}").format(count))
        self._bar.set_reveal_child(count > 0)

    def _refresh(self) -> None:
        if self._settings_page:
            self._settings_page.refresh()

        if self._presets_page:
            self._presets_page.refresh()

        self._update_bar()

    def _reload(self) -> None:
        if self.catalog:
            self.catalog.settings.reload()
            self._refresh()

    def save(self, reason: str = "settings page") -> bool:
        """Save the changes. Return False if a dialog explains why this did not work."""
        translate = self._translate

        if self.catalog is None:
            return True

        try:
            self.catalog.settings.save(reason)
        except GameRunningError:
            self._tell(
                translate("Close the game first"),
                translate("The game writes its settings when it closes, and would overwrite your changes."),
            )
        except ChangedOnDiskError:
            self._ask(
                translate("Another program changed the settings"),
                translate("Nothing was saved. Load the new values, then make your changes again."),
                translate("Load the new values"),
                self._reload,
            )
        except (AppError, OSError) as error:
            self._tell(translate("The settings were not saved"), explain(error, self._translate))
        else:
            self._refresh()
            self._notify(translate("Saved. The next start of the game uses the values."))

            return True

        return False

    def _on_restore(self, _: Adw.Banner) -> None:
        if self.catalog and (backup := self.catalog.settings.interrupted):
            self._restore(backup)

    def _restore(self, backup: Backup) -> None:
        if self.catalog is None:
            return

        try:
            self.catalog.settings.restore(backup)
        except GameRunningError:
            self._tell(self._translate("Close the game first"), "")
            return
        except (AppError, OSError) as error:
            self._tell(self._translate("The settings were not saved"), explain(error, self._translate))
            return

        self._interrupted.set_revealed(False)
        self._refresh()
        self._notify(self._translate("Restored."))

    def _notify(self, text: str) -> None:
        # Only the newest message is of use, so it takes the place of the one before.
        self._toasts.dismiss_all()
        self._toasts.add_toast(Adw.Toast(title=text))

    def _tell(self, title: str, text: str) -> None:
        dialog = Adw.AlertDialog(heading=title, body=text)
        dialog.add_response("close", self._translate("Close"))
        dialog.present(self)

    def _ask(self, title: str, text: str, answer: str, action: Callable[[], None]) -> None:
        dialog = Adw.AlertDialog(heading=title, body=text)
        dialog.add_response("cancel", self._translate("Cancel"))
        dialog.add_response("yes", answer)
        dialog.connect("response", lambda _, response: action() if response == "yes" else None)
        dialog.present(self)

    def _on_close(self, _: Gtk.Window) -> bool:
        if self.steam and self.steam.step in ("look", "launch"):
            self._ask(
                self._translate("Do not wait for Steam any more?"),
                self._translate("The entry in Steam stays as it is. Nothing was written yet."),
                self._translate("Stop and close"),
                self._stop_steam_and_close,
            )

            return True

        if self.steam and self.steam.step:
            self._ask(
                self._translate("Stop the setup of Steam?"),
                self._translate("The window closes when the running tool ended. You can go on later."),
                self._translate("Stop and close"),
                self._stop_steam_and_close,
            )

            return True

        if self.work and self.work.phase is Phase.WORKING:
            self._ask(
                self._translate("Stop the update?"),
                self._translate("The window closes at the next safe place. You can go on later."),
                self._translate("Stop and close"),
                self._stop_and_close,
            )

            return True

        # The window closes after the answer, or at once if there is nothing to ask.
        self._settle_changes(self.destroy)

        return True

    def _stop_steam_and_close(self) -> None:
        def close() -> bool:
            if self.steam and self.steam.step:
                return GLib.SOURCE_CONTINUE

            # An update can run too, and has its own question.
            self.close()

            return GLib.SOURCE_REMOVE

        if self.steam:
            self.steam.cancel()

        GLib.timeout_add(100, close)

    def _stop_and_close(self) -> None:
        if self.work and self.work.phase is Phase.WORKING:
            self._close_after_work = True
            self.work.cancel()
        else:
            self.destroy()

    def _settle_changes(self, then: Callable[[], None]) -> None:
        """Ask what to do with unsaved changes, then go on, unless the user cancels."""
        # An entry commits its text when it loses the focus.
        self.set_focus(None)

        if self.catalog is None or not self.catalog.settings.changes():
            then()
            return

        def answered(_: Adw.AlertDialog, response: str) -> None:
            if response == "discard":
                self._reload()

            if response == "discard" or (response == "save" and self.save()):
                then()

        translate = self._translate
        dialog = Adw.AlertDialog(
            heading=translate("Save your changes?"),
            body=translate("The changes are lost if you do not save them."),
        )
        dialog.add_response("cancel", translate("Cancel"))
        dialog.add_response("discard", translate("Discard"))
        dialog.add_response("save", translate("Save"))
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", answered)
        dialog.present(self)
