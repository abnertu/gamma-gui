"""The page that updates GAMMA, and the page that asks for the folders of a new install."""

from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from gamma_gui.core.errors import explain
from gamma_gui.core.install import Install
from gamma_gui.core.ltx import printable
from gamma_gui.engine.apply import LostFilesError, Result
from gamma_gui.engine.changes import Plan
from gamma_gui.engine.check import Check, Problem
from gamma_gui.engine.components import SteamWork
from gamma_gui.engine.download import OtherFileError
from gamma_gui.engine.moddb import ModDBStoppedError, TooManyRequestsError, clock_time
from gamma_gui.engine.space import by_disk
from gamma_gui.engine.verify import REVISION
from gamma_gui.engine.web import GoneError, RefusedError
from gamma_gui.engine.work import Phase, Work
from gamma_gui.i18n import Translator
from gamma_gui.ui.log import LogView
from gamma_gui.ui.steam import SteamSteps

_POLL_MILLISECONDS = 200
_STEPS = {
    "compare": "Comparing the installed files",
    "repos": "Loading the version of GAMMA",
    "pages": "Checking the mods",
    "hashes": "Checking the downloads",
    "download": "Downloading",
    "organizer": "Unpacking Mod Organizer 2",
    "build": "Building the mod folders",
    "files": "Writing the files",
}


def _size(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def _open_page(widget: Gtk.Widget, url: str) -> None:
    root = widget.get_root()
    Gtk.UriLauncher(uri=url).launch(root if isinstance(root, Gtk.Window) else None, None, None)


def is_complete(install: Install) -> bool:
    """Whether the folder holds a GAMMA with Mod Organizer, also before its first start."""
    return (install.gamma / REVISION).is_file() and (install.gamma / "ModOrganizer.exe").is_file()


def needs_first_start(install: Install) -> bool:
    """Whether Mod Organizer has to run one time before the app can read the settings."""
    return is_complete(install) and not (install.gamma / "ModOrganizer.ini").is_file()


class GammaPage(Adw.Bin):
    """Show the state of the work, and the actions that are possible in it."""

    def __init__(
        self,
        work: Work,
        steam: SteamWork,
        translate: Translator,
        *,
        before_write: Callable[[Callable[[], None]], None],
        started: Callable[[], None],
        reload: Callable[[], None] | None,
        failure: Exception | None = None,
    ) -> None:
        """``before_write`` settles unsaved changes, then calls its argument.

        ``reload`` shows the pages of the settings, if the window does not have them yet. ``failure`` is the
        reason why the last try did not work.
        """
        super().__init__()
        self._steam = steam
        self._work = work
        self._translate = translate
        self._before_write = before_write
        self._started = started
        self._reload = reload
        self._failure = failure
        self._timer = 0
        # The mods without a file that the user leaves out, and the removed mods that stay.
        self._skip: set[str] = set()
        self._keep: set[str] = set()
        self._show_details = False
        self._log: LogView
        self.refresh()

    def _stop_timer(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def refresh(self) -> None:
        """Build the page for the present state."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

        if self._work.error:
            box.append(self._build_error(self._work.error))

        if self._failure and self._work.phase is not Phase.WORKING:
            box.append(self._build_failure(self._failure))

        match self._work.phase:
            case Phase.WORKING:
                box.append(self._build_working())
                self._add_steam(box)
            case Phase.UNFINISHED:
                box.append(self._build_unfinished())
                self._add_steam(box)
            case Phase.FOUND if self._work.plan and self._work.check:
                self._add_steam(box)
                self._add_found(box, self._work.check, self._work.plan)
            case Phase.DONE if self._work.result:
                box.append(self._build_result(self._work.result))
                self._add_rest(box)
            case _:
                self._add_rest(box)

        if self._work.journal.entries and self._work.phase is not Phase.WORKING:
            box.append(self._build_log())

        clamp = Adw.Clamp(
            child=box, maximum_size=760, margin_top=18, margin_bottom=24, margin_start=16, margin_end=16
        )
        self.set_child(Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER))

    # Common parts.

    def _button(self, text: str, action: Callable[[], object], *classes: str) -> Gtk.Button:
        button = Gtk.Button(label=self._translate(text), valign=Gtk.Align.CENTER, css_classes=list(classes))
        button.connect("clicked", lambda _: action())

        return button

    def _row(self, title: str, subtitle: str = "") -> Adw.ActionRow:
        return Adw.ActionRow(
            title=title, subtitle=subtitle, use_markup=False, title_lines=0, subtitle_lines=0
        )

    def _build_error(self, error: Exception) -> Gtk.Widget:
        group = Adw.PreferencesGroup()
        row = self._row(self._translate("The action did not finish"), explain(error, self._translate))
        row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        group.add(row)

        return group

    def _build_failure(self, failure: Exception) -> Gtk.Widget:
        group = Adw.PreferencesGroup()
        row = self._row(
            self._translate("The settings of the game are not readable"), explain(failure, self._translate)
        )
        row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))

        if self._reload:
            row.add_suffix(self._button("Try again", self._reload))

        group.add(row)

        return group

    # The states.

    def _add_steam(self, box: Gtk.Box) -> None:
        work = self._work
        is_busy = work.phase in (Phase.WORKING, Phase.UNFINISHED)

        # A new install has no complete Mod Organizer before its end.
        if (work.is_new and is_busy) or not (work.install.gamma / "ModOrganizer.exe").is_file():
            return

        box.append(
            SteamSteps(
                self._steam,
                self._translate,
                can_start=lambda: not work.writes and work.phase is not Phase.UNFINISHED,
                # During an update, the window shows only this page.
                # After a failure, only the user tries again. The page would otherwise load without an end.
                reload=None if is_busy or self._failure else self._reload,
            )
        )

    def _add_rest(self, box: Gtk.Box) -> None:
        translate, install = self._translate, self._work.install

        self._add_steam(box)

        try:
            version = (install.gamma / REVISION).read_text("utf-8", "replace").strip()[:8]
        except OSError:
            version = translate("unknown")

        group = Adw.PreferencesGroup(title="GAMMA")
        row = self._row(
            translate("Installed version: {}").format(version),
            translate(
                "A check takes about 15 minutes and changes nothing in the game. You can play during the check "
                "and the download."
            ),
        )
        row.add_suffix(self._button("Check for updates", self._on_look, "suggested-action"))
        group.add(row)
        box.append(group)

    def _build_unfinished(self) -> Gtk.Widget:
        translate = self._translate
        group = Adw.PreferencesGroup(title="GAMMA")
        row = self._row(
            translate("The update of GAMMA is not complete"),
            translate(
                "The game can have old and new files at the same time. Finish the update before you play."
            ),
        )
        row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
        row.add_suffix(self._button("Finish the update", self._on_finish, "suggested-action"))
        group.add(row)

        if isinstance(self._work.error, LostFilesError) and (folders := self._work.error.folders):
            skip = self._row(
                translate("Finish without these mods: {}").format(", ".join(folders)),
                translate("Their present folders stay. The next check asks for the files again."),
            )
            skip.add_suffix(self._button("Skip and finish", partial(self._on_finish, folders)))
            group.add(skip)

        return group

    def _build_log(self) -> LogView:
        self._log = LogView(self._work.journal, self._translate, is_open=self._show_details)
        self._log.connect("notify::expanded", self._on_details)

        return self._log

    def _on_details(self, log: LogView, _: object) -> None:
        # The page is built again after each step, and an open list has to stay open.
        self._show_details = log.get_expanded()

    def _build_working(self) -> Gtk.Widget:
        translate = self._translate
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=48)
        title = Gtk.Label(css_classes=["title-2"], wrap=True)
        bar = Gtk.ProgressBar()
        details = Gtk.Label(css_classes=["dim-label", "numeric"])
        news = Gtk.Label(wrap=True)
        cancel = self._button("Cancel", self._work.cancel, "pill")
        cancel.set_halign(Gtk.Align.CENTER)

        for child in (title, bar, details, news, cancel, self._build_log()):
            box.append(child)

        def show() -> bool:
            work = self._work
            self._log.update()
            step, done, total = work.progress
            title.set_label(translate(_STEPS[step]))
            bar.set_fraction(min(done / total, 1) if total else 0)

            if step == "download":
                details.set_label(
                    translate("{} of {}, {} MB/s").format(
                        _size(done), _size(total), f"{work.speed.value / 1e6:.1f}"
                    )
                )
            else:
                details.set_label(translate("{} of {}").format(done, total) if total else "")

            if work.cache.client.cancelled.is_set():
                news.set_label(translate("Stopping…"))
                cancel.set_sensitive(False)
            elif work.writes:
                news.set_label(translate("Do not start the game or Mod Organizer 2 now."))
            elif work.new_version is not None:
                news.set_label(
                    translate("GAMMA has a new version.")
                    if work.new_version
                    else translate("GAMMA has no new version. Mods can still have new files.")
                )

            return GLib.SOURCE_CONTINUE

        def start(_: Gtk.Widget) -> None:
            show()
            self._stop_timer()
            self._timer = GLib.timeout_add(_POLL_MILLISECONDS, show)

        # A hidden page needs no timer, and a page that is gone must not keep one.
        box.connect("map", start)
        box.connect("unmap", lambda _: self._stop_timer())

        return box

    def _add_found(self, box: Gtk.Box, check: Check, plan: Plan) -> None:
        translate = self._translate

        if plan.empty and not check.blocked:
            group = Adw.PreferencesGroup(title="GAMMA")
            row = self._row(translate("Everything is up to date"))
            row.add_prefix(Gtk.Image(icon_name="object-select-symbolic"))
            row.add_suffix(self._button("Check again", self._on_look))
            group.add(row)

            if check.unread:
                group.add(self._build_unread(check.unread))

            if check.kept:
                group.add(self._build_kept(check.kept))

            box.append(group)

            return

        group = Adw.PreferencesGroup(
            title=translate("GAMMA has a new version.")
            if plan.other_version
            else translate("Some files of GAMMA are new or need a repair.")
        )
        needs = {
            check.install.gamma: plan.space(check.cache.folder),
            check.install.anomaly: sum(source.size for source in plan.anomaly.values()),
            check.cache.folder: check.download_size,
        }
        row = self._row(
            translate("Download: {}").format(_size(check.download_size)),
            "\n".join(
                translate("Space on the disk of {}: about {}").format(path, _size(size))
                for path, size in by_disk(needs).items()
            ),
        )
        row.add_suffix(self._button("Check again", self._on_look))
        row.add_suffix(self._button("Download and update", self._on_update, "suggested-action"))
        group.add(row)
        box.append(group)

        if check.blocked:
            box.append(self._build_blocked(check.blocked))

        box.append(self._build_changes(check, plan))

    def _build_blocked(self, problems: list[Problem]) -> Gtk.Widget:
        translate = self._translate
        group = Adw.PreferencesGroup(
            title=translate("Mods without a file"),
            description=translate(
                "Open the page and download the file in the browser. The app finds it in your download "
                "folder when you select “Download and update” again."
            ),
        )

        for problem in problems:
            row = self._row(problem.folder, explain(problem.reason, translate))
            row.add_suffix(self._button("Open the page", partial(_open_page, self, problem.page)))
            row.add_suffix(self._build_file_button(problem))
            skip = Gtk.CheckButton(
                label=translate("Skip"), active=problem.folder in self._skip, valign=Gtk.Align.CENTER
            )
            skip.connect("toggled", self._on_mark, self._skip, problem.folder)
            row.add_suffix(skip)
            group.add(row)

        return group

    def _build_file_button(self, problem: Problem) -> Gtk.Button:
        if isinstance(problem.reason, OtherFileError):
            return self._button("Use it anyway", partial(self._on_use_other, problem.folder))

        return self._button("Choose the file…", partial(self._choose_file, problem.folder))

    def _on_use_other(self, folder: str) -> None:
        self._work.use_other(folder)
        self.refresh()

    def _on_mark(self, button: Gtk.CheckButton, names: set[str], name: str) -> None:
        if button.get_active():
            names.add(name)
        else:
            names.discard(name)

    def _build_changes(self, check: Check, plan: Plan) -> Gtk.Widget:
        translate = self._translate
        group = Adw.PreferencesGroup(title=translate("What changes"))

        if plan.removed:
            row = Adw.ExpanderRow(
                title=translate("Mods that GAMMA does not have any more: {}").format(len(plan.removed)),
                subtitle=translate("They go to the backup folder, unless you keep them."),
            )

            for name in plan.removed:
                inner = self._row(name)
                keep = Gtk.CheckButton(
                    label=translate("Keep"), active=name in self._keep, valign=Gtk.Align.CENTER
                )
                keep.connect("toggled", self._on_mark, self._keep, name)
                inner.add_suffix(keep)
                row.add_row(inner)

            group.add(row)

        personal = [merged for merged in (plan.personal.user, plan.personal.options) if merged]
        own = [
            "/".join(part for part in (folder or "Anomaly", path) if part not in ("", "/"))
            for folder, paths in plan.own.items()
            for path in paths
        ]
        lists = (
            (translate("New mods: {}"), plan.new, ""),
            (translate("Changed mods: {}"), plan.changed, ""),
            (translate("Files of Anomaly: {}"), [*plan.anomaly, *plan.obsolete], ""),
            (
                translate("Files that go to the backup: {}"),
                own,
                translate("You changed them, or the app cannot tell who put them there."),
            ),
            (
                translate("Settings that get a new value of GAMMA: {}"),
                [key for merged in personal for _, key in merged.changed],
                translate("You did not change these. The history can undo it."),
            ),
            (
                translate("Settings that keep your value: {}"),
                [key for merged in personal for _, key in merged.kept],
                "",
            ),
        )

        for title, names, subtitle in lists:
            if names:
                group.add(self._build_list(title.format(len(names)), subtitle, names))

        if check.unread:
            group.add(self._build_unread(check.unread))

        if check.kept:
            group.add(self._build_kept(check.kept))

        return group

    def _build_kept(self, names: list[str]) -> Gtk.Widget:
        row = Adw.ExpanderRow(title=self._translate("Mods that you keep: {}").format(len(names)))

        for name in names:
            inner = self._row(name)
            inner.add_suffix(self._button("Stop keeping", partial(self._on_release, name)))
            row.add_row(inner)

        return row

    def _build_list(self, title: str, subtitle: str, names: list[str]) -> Gtk.Widget:
        row = Adw.ExpanderRow(title=title, subtitle=subtitle)
        # One label is fast also for hundreds of names.
        label = Gtk.Label(
            label="\n".join(map(printable, sorted(names))),
            xalign=0,
            wrap=True,
            selectable=True,
            margin_top=12,
            margin_bottom=12,
            margin_start=12,
            margin_end=12,
        )
        row.add_row(Gtk.ListBoxRow(child=label, activatable=False))

        return row

    def _reason(self, error: Exception) -> str:
        """Return why a mod could not be checked, without the address that its button opens."""
        translate = self._translate

        match error:
            case ModDBStoppedError():
                return translate("Not asked, because the check stopped early.")
            case RefusedError():
                return translate("ModDB refuses this page to the app. It can still open in the browser.")
            case GoneError():
                return translate("The page or the file does not exist any more.")

        return explain(error, translate)

    def _build_unread(self, problems: list[Problem]) -> Gtk.Widget:
        translate = self._translate
        lines = [
            translate(
                "Their present files stay. If a page has a new version, download it and choose the file here."
            )
        ]

        limit = next((p.reason for p in problems if isinstance(p.reason, TooManyRequestsError)), None)

        if limit and limit.until:
            lines.append(
                translate("ModDB got too many requests in a short time. Check again after {}.").format(
                    clock_time(limit.until)
                )
            )
        elif limit:
            lines.append(
                translate(
                    "ModDB got too many requests in a short time. Check again in some hours. The next check "
                    "begins with these mods."
                )
            )
        elif any(isinstance(problem.reason, ModDBStoppedError) for problem in problems):
            lines.append(
                translate(
                    "The check stopped early, because ModDB refused the app. Wait some minutes, then select "
                    "“Check again”."
                )
            )

        row = Adw.ExpanderRow(
            title=translate("Mods that could not be checked: {}").format(len(problems)),
            subtitle="\n".join(lines),
            subtitle_lines=0,
        )

        # The mods with the same reason stand together.
        for problem in sorted(problems, key=lambda problem: self._reason(problem.reason)):
            inner = self._row(problem.folder, self._reason(problem.reason))
            inner.add_suffix(self._button("Open the page", partial(_open_page, self, problem.page)))
            inner.add_suffix(self._build_file_button(problem))
            row.add_row(inner)

        return row

    def _build_result(self, result: Result) -> Gtk.Widget:
        translate = self._translate
        group = Adw.PreferencesGroup()
        row = self._row(translate("GAMMA is up to date now"))
        row.add_prefix(Gtk.Image(icon_name="object-select-symbolic"))
        group.add(row)

        if result.backups:
            backup = self._row(
                translate("Backup of the replaced files: {}").format(_size(result.size)),
                "\n".join([*map(str, result.backups), translate("The app never deletes it.")]),
            )
            group.add(backup)

        if result.other_reshade:
            group.add(self._row(translate("GAMMA has a new ReShade.ini. Yours stays as it is.")))

        return group

    # The actions.

    def _on_look(self) -> None:
        self._skip.clear()
        self._keep.clear()
        self._work.look()
        self.refresh()

    def _on_release(self, name: str) -> None:
        self._work.release(name)
        self.refresh()

    def _on_update(self) -> None:
        def start() -> None:
            self._work.update(self._skip, self._keep, self._started)
            self.refresh()

        self._before_write(start)

    def _on_finish(self, skip: Iterable[str] = ()) -> None:
        def start() -> None:
            self._work.finish(skip)
            self.refresh()

        self._before_write(start)

    def _choose_file(self, folder: str) -> None:
        dialog = Gtk.FileDialog(title=folder)
        root = self.get_root()

        def chosen(_: object, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                # The user closed the dialog.
                return

            if path:
                self.take_file(folder, Path(path))

        dialog.open(root if isinstance(root, Gtk.Window) else None, None, chosen)

    def take_file(self, folder: str, path: Path) -> None:
        """Use a file for a mod that the app could not get."""
        self._work.take_file(folder, path)
        self.refresh()


class InstallPage(Adw.Bin):
    """Ask for the folders of a new install."""

    def __init__(
        self,
        translate: Translator,
        start: Callable[[Install, Path], None],
        cancel: Callable[[], None],
        message: str = "",
        folders: dict[str, Path] | None = None,
    ) -> None:
        super().__init__()
        self._translate = translate
        self._start = start
        self._folders = folders or {}
        self._rows: dict[str, Adw.ActionRow] = {}
        group = Adw.PreferencesGroup(
            description=translate(
                "Both folders of the game must be empty. A complete install needs about 180 GB, and the "
                "download is about 60 GB of it."
            )
        )

        for name, title in (
            ("anomaly", "Folder for Anomaly"),
            ("gamma", "Folder for GAMMA and Mod Organizer 2"),
            ("cache", "Folder for the downloads"),
        ):
            row = Adw.ActionRow(title=translate(title), use_markup=False)
            button = Gtk.Button(label=translate("Choose…"), valign=Gtk.Align.CENTER)
            button.connect("clicked", self._choose, name)
            row.add_suffix(button)
            group.add(row)
            self._rows[name] = row

        self._rows["cache"].set_tooltip_text(
            translate(
                "The cache folder of gamma-launcher works too, and saves its files from a second download."
            )
        )
        error = Gtk.Label(label=message, wrap=True, css_classes=["error"], visible=bool(message))
        self._install = Gtk.Button(label=translate("Install"), css_classes=["pill", "suggested-action"])
        self._install.connect("clicked", lambda _: self._on_install())
        back = Gtk.Button(label=translate("Cancel"), css_classes=["pill"])
        back.connect("clicked", lambda _: cancel())
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        buttons.append(back)
        buttons.append(self._install)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)

        for child in (group, error, buttons):
            box.append(child)

        self.set_child(
            Adw.StatusPage(
                title=translate("Install GAMMA"),
                icon_name="folder-download-symbolic",
                child=Adw.Clamp(child=box, maximum_size=620),
            )
        )
        self._refresh()

    def _refresh(self) -> None:
        for name, row in self._rows.items():
            row.set_subtitle(str(self._folders.get(name) or self._translate("Not chosen")))

        self._install.set_sensitive(len(self._folders) == len(self._rows))

    def _choose(self, _: Gtk.Button, name: str) -> None:
        dialog = Gtk.FileDialog(title=self._rows[name].get_title())
        root = self.get_root()

        def chosen(_: object, result: Gio.AsyncResult) -> None:
            try:
                path = dialog.select_folder_finish(result).get_path()
            except GLib.Error:
                # The user closed the dialog.
                return

            if path:
                self.set_folder(name, Path(path))

        dialog.select_folder(root if isinstance(root, Gtk.Window) else None, None, chosen)

    def set_folder(self, name: str, folder: Path) -> None:
        """Take one of the folders ``anomaly``, ``gamma`` and ``cache``."""
        self._folders[name] = folder
        self._refresh()

    def _on_install(self) -> None:
        folders = self._folders
        self._start(Install(folders["anomaly"], folders["gamma"]), folders["cache"])
