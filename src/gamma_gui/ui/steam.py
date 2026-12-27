"""The steps that bring Mod Organizer 2 into Steam."""

from collections.abc import Callable
from functools import partial

from gi.repository import Adw, Gdk, GLib, Gtk

from gamma_gui.core.errors import AppError, explain
from gamma_gui.engine import steam
from gamma_gui.engine.components import SteamWork
from gamma_gui.engine.launch import Launch
from gamma_gui.engine.organizer import Organizer, windows_path
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import OPTIONAL, Entry, Setup, SteamClosedError
from gamma_gui.engine.steam_look import Plan
from gamma_gui.i18n import Translator
from gamma_gui.ui.steam_launch import LaunchDialog, screen_size
from gamma_gui.ui.steam_look import LookDialog

_POLL_MILLISECONDS = 700


def _plain_row(title: str, text: str) -> Adw.ActionRow:
    row = Adw.ActionRow(use_markup=False, title_lines=0, subtitle_lines=0)
    # The markup is off only after the row exists, and a text of a tool can hold "<".
    row.set_title(title)
    row.set_subtitle(text)

    return row


def _show_step(work: SteamWork) -> str:
    loaded = work.loaded

    return f"{work.step}  {loaded[0] / 1e6:.0f} / {loaded[1] / 1e6:.0f} MB" if loaded else work.step


class SteamSteps(Adw.Bin):
    """Show which steps are done, and the actions for the next one."""

    def __init__(
        self,
        work: SteamWork,
        translate: Translator,
        *,
        can_start: Callable[[], bool],
        reload: Callable[[], None] | None,
    ) -> None:
        """``can_start`` is false while an update makes a start unsafe.

        ``reload`` shows the pages of the settings after Mod Organizer made its files, if they are not there.
        """
        super().__init__()
        self._install = work.install
        self._can_start = can_start
        self._work = work
        self._translate = translate
        self._reload = reload
        self._error: Exception | None = None
        # The result of a change of the look is in one of the rows.
        self._expanded = bool(work.backup)
        self._shown: object = None
        self._timer = 0
        self._size: Gtk.Label | None = None
        self._look()
        # A hidden page needs no timer, and a page that is gone must not keep one.
        self.connect("map", self._on_map)
        self.connect("unmap", lambda _: self._stop_timer())

    def _is_readable(self) -> bool:
        try:
            return self._install.mod_list.is_file()
        except AppError, OSError:
            return False

    def _on_map(self, _: Gtk.Widget) -> None:
        self._stop_timer()
        self._timer = GLib.timeout_add(_POLL_MILLISECONDS, self._look)

    def _stop_timer(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _look(self) -> bool:
        """Follow the changes that the user makes in Steam and in Mod Organizer."""
        setup, work = steam.look(self._install), self._work

        if isinstance(self._current_error(), SteamClosedError) and steam.steam_runs():
            # The user did what the message asks for.
            self._error = work.error = None

        state = (
            setup,
            work.step,
            work.report,
            work.error,
            work.by_hand,
            work.backup,
            self._error,
            self._can_start(),
        )

        if state != self._shown:
            self._shown = state
            self._size = None
            self.set_child(self._build(setup))

        if self._size:
            # The size changes all the time. A new page for it would take the focus and a press of "Cancel".
            self._size.set_label(_show_step(work))

        if self._reload and setup.organizer is not Organizer.NEW and self._is_readable():
            GLib.idle_add(self._reload)
            self._reload = None

        return GLib.SOURCE_CONTINUE

    # The parts of the page.

    def _build(self, setup: Setup) -> Gtk.Widget:
        translate = self._translate
        rows = self._build_rows(setup)
        failed = self._work.report.failed.keys() - {OPTIONAL} if self._work.report else set()
        is_quiet = not (self._work.step or self._current_error() or failed)

        if not is_quiet or not (setup.is_done or setup.works_without):
            is_ready = setup.is_done or setup.works_without
            group = Adw.PreferencesGroup(title="Steam" if is_ready else translate("Next steps"))

            for row in rows:
                group.add(row)

            return group

        group = Adw.PreferencesGroup(title="Steam")
        closed = Adw.ExpanderRow(expanded=self._expanded, use_markup=False, subtitle_lines=0)

        if setup.is_done:
            closed.set_title(translate("Mod Organizer 2 is ready in Steam"))
            closed.set_subtitle(setup.proton)
            closed.add_suffix(self._start_button(setup))
        else:
            closed.set_title(translate("Not set up with Steam"))
            closed.set_subtitle(
                translate("Mod Organizer 2 works already. Open the steps only if you want to use Steam.")
            )

        closed.connect("notify::expanded", self._on_expanded)

        for row in rows:
            closed.add_row(row)

        group.add(closed)

        return group

    def _on_expanded(self, row: Adw.ExpanderRow, _: object) -> None:
        self._expanded = row.get_expanded()

    def _current_error(self) -> Exception | None:
        return self._error or self._work.error

    def _step(self, title: str, text: str = "", *, done: bool = False) -> Adw.ActionRow:
        """Build the row of one step. The text comes translated, because it can hold values."""
        row = _plain_row(self._translate(title), text)
        icon = Gtk.Image(icon_name="object-select-symbolic" if done else "go-next-symbolic")
        icon.set_tooltip_text(self._translate("Done") if done else self._translate("To do"))

        if done:
            icon.add_css_class("success")

        row.add_prefix(icon)

        return row

    def _button(self, text: str, action: Callable[[], object], *, enabled: bool = True) -> Gtk.Button:
        button = Gtk.Button(label=self._translate(text), valign=Gtk.Align.CENTER, sensitive=enabled)
        button.connect("clicked", lambda _: action())

        return button

    def _copy_button(self, text: str) -> Gtk.Button:
        return self._button("Copy the path", partial(self._copy, text))

    def _copy(self, text: str) -> None:
        display = Gdk.Display.get_default()

        if display:
            display.get_clipboard().set(text)

    def _start_button(self, setup: Setup) -> Gtk.Button:
        # A start during the work gives two programs for one prefix.
        enabled = not self._work.step and self._can_start()

        return self._button("Start in Steam", partial(self._on_start, setup), enabled=enabled)

    def _build_rows(self, setup: Setup) -> list[Adw.ActionRow]:
        rows = []

        if error := self._current_error():
            row = _plain_row(self._translate("The action did not finish"), explain(error, self._translate))
            row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
            rows.append(row)

        if self._work.step in ("look", "launch"):
            row = self._step(
                "Exit Steam now",
                self._translate(
                    "Select Steam > Exit in its menu. The app then writes the name and the pictures. "
                    "The other steps wait for this."
                )
                if self._work.step == "look"
                else self._translate(
                    "Select Steam > Exit in its menu. The app then writes the launch options. "
                    "The other steps wait for this."
                ),
            )
            row.add_suffix(Adw.Spinner())
            row.add_suffix(self._button("Cancel", self._work.cancel))
            rows.append(row)

        rows += [self._build_programs(setup), self._build_entry(setup), self._build_prefix(setup)]
        rows += self._build_components(setup)
        rows.append(self._build_organizer(setup))

        if setup.entry:
            rows += [self._build_launch(setup, setup.entry), self._build_look(setup.entry)]

        return rows

    def _build_programs(self, setup: Setup) -> Adw.ActionRow:
        names = [*(["Steam"] if setup.root is None else []), *setup.missing_tools]

        if not names:
            return self._step("Steam and its tools are installed", done=True)

        return self._step(
            "Install the missing programs",
            self._translate("Use the package manager of your system: {}. Then start Steam one time.").format(
                ", ".join(names)
            ),
        )

    def _build_entry(self, setup: Setup) -> Adw.ActionRow:
        translate = self._translate

        if setup.entry:
            text = (
                translate("{} entries start it. The app uses the one that you played.").format(setup.entries)
                if setup.entries > 1
                else ""
            )

            return self._step("Mod Organizer 2 is in the library of Steam", text, done=True)

        if self._work.by_hand:
            row = self._step(
                "Add Mod Organizer 2 to Steam",
                translate(
                    "Steam did not add it. In Steam, select Add a Game, then Add a Non-Steam Game, "
                    "and choose this file: {}"
                ).format(self._program),
            )
            row.add_suffix(self._copy_button(self._program))
        else:
            row = self._step("Add Mod Organizer 2 to Steam", translate("Steam has to run for this."))

        if self._work.step == "add":
            row.add_suffix(Adw.Spinner())
            row.add_suffix(self._button("Cancel", self._work.cancel))
        else:
            enabled = setup.root is not None and not self._work.step
            row.add_suffix(self._button("Add to Steam", self._on_add, enabled=enabled))

        return row

    @property
    def _program(self) -> str:
        return str(self._install.gamma.absolute() / "ModOrganizer.exe")

    def _build_prefix(self, setup: Setup) -> Adw.ActionRow:
        if setup.has_prefix:
            return self._step("Proton is ready", setup.proton, done=True)

        translate = self._translate
        first = (
            translate("Cancel its first window, because it needs the components of the next step.")
            if setup.organizer is Organizer.NEW
            else translate(
                "Close it when its window opens, because the next step needs it closed. If it asks about nxm "
                "links, select “No, don't ask again”."
            )
        )
        proton = translate(
            "Steam chooses Proton itself. For another version, open the properties of the entry in Steam, "
            "then Compatibility."
        )
        blocked = self._needs_window(setup)
        row = self._step("Start Mod Organizer 2 one time", blocked or f"{first}\n{proton}")

        if setup.entry and not blocked:
            row.add_suffix(self._start_button(setup))

        return row

    def _build_components(self, setup: Setup) -> list[Adw.ActionRow]:
        translate, work = self._translate, self._work
        runs = bool(work.step) and work.step not in ("add", "look", "launch")

        if setup.missing or runs:
            lines = [", ".join(setup.missing)] if setup.missing else []
            lines.append(
                translate(
                    "Microsoft changes the file of vcrun2022 often, so the app accepts it with another hash."
                )
            )

            if "quartz" in setup.missing:
                lines.append(translate("quartz opens two small windows. Confirm both."))

            row = self._step("Install the Windows components", "\n".join(lines))
        else:
            text = (
                ""
                if setup.has_optional
                else translate("Only {} is missing. The game works without it.").format(OPTIONAL)
            )
            row = self._step("The Windows components are installed", text, done=True)

        if runs:
            if work.step != "components":
                self._size = Gtk.Label(label=_show_step(work), css_classes=["dim-label", "numeric"])
                row.add_suffix(self._size)

            row.add_suffix(Adw.Spinner())
            row.add_suffix(self._button("Cancel", work.cancel))
        elif setup.missing:
            enabled = setup.has_prefix and not setup.missing_tools and not work.step
            row.add_suffix(self._button("Install the components", self._on_components, enabled=enabled))
        elif not setup.has_optional and not setup.missing_tools:
            row.add_suffix(self._button("Try it", partial(self._on_components, optional=True)))

        rows = [row]

        for name, output in (work.report.failed if work.report else {}).items():
            failed = _plain_row(translate("{} failed").format(name), output)
            failed.set_subtitle_selectable(True)
            failed.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
            rows.append(failed)

        return rows

    def _build_organizer(self, setup: Setup) -> Adw.ActionRow:
        translate = self._translate
        folder = windows_path(self._install.anomaly)
        blocked = self._needs_window(setup)

        if setup.organizer is Organizer.READY:
            return self._step("Mod Organizer 2 uses the right folder", folder, done=True)

        if setup.organizer is Organizer.OTHER_FOLDER:
            row = self._step(
                "Mod Organizer 2 uses another folder of the game",
                translate("Now: {}\nRight: {}\nChange it in the settings of Mod Organizer 2.").format(
                    setup.other_folder, folder
                ),
            )
        else:
            row = self._step(
                "Set up Mod Organizer 2",
                translate(
                    "Start it again and choose a portable instance. The folder of the game is {}, and the "
                    "folder of the instance is {}. Leave the rest as it is."
                ).format(folder, windows_path(self._install.gamma)),
            )

        row.add_suffix(self._copy_button(folder))

        if blocked:
            row.set_subtitle(f"{row.get_subtitle()}\n{blocked}")
        elif setup.has_prefix and not setup.missing:
            row.add_suffix(self._start_button(setup))

        return row

    def _needs_window(self, setup: Setup) -> str:
        """Return the reason why a step cannot start the window of Mod Organizer, or nothing."""
        if setup.entry is None or not Launch(setup.entry.options).starts_game:
            return ""

        return self._translate(
            "Turn off the direct start in the launch options first. This step needs the window of Mod Organizer 2."
        )

    def _build_launch(self, setup: Setup, entry: Entry) -> Adw.ActionRow:
        translate, launch = self._translate, Launch(entry.options)

        if (backup := self._work.backup) and self._work.changed_options:
            text = translate("Start Steam again to see the change. The old files are in {}").format(backup)
            row = self._step("The launch options are set", text, done=True)
        else:
            text = translate(
                "Steam starts the game directly." if launch.starts_game else "Steam opens Mod Organizer 2."
            )

            if launch.has_gamescope:
                text = f"{text} {translate('The game opens in gamescope.')}"

            row = _plain_row(translate("Launch options"), text)
            row.add_prefix(Gtk.Image(icon_name="media-playback-start-symbolic"))

        action = partial(self._on_launch, setup, entry)
        row.add_suffix(self._button("Set…", action, enabled=not self._work.step))

        return row

    def _build_look(self, entry: Entry) -> Adw.ActionRow:
        translate = self._translate

        if (backup := self._work.backup) and not self._work.changed_options:
            text = translate("Start Steam again to see the change. The old files are in {}").format(backup)
            row = self._step("The name and the pictures are set", text, done=True)
        else:
            row = _plain_row(
                translate("Name and pictures"), translate("Optional: how Steam shows Mod Organizer 2.")
            )
            row.add_prefix(Gtk.Image(icon_name="image-x-generic-symbolic"))

        row.add_suffix(self._button("Change…", partial(self._on_look, entry), enabled=not self._work.step))

        return row

    # The actions.

    def _on_look(self, entry: Entry) -> None:
        self._error = None

        try:
            LookDialog(entry, self._translate, self._on_apply_look).present(self)
        except SteamError as error:
            self._error = error
            self._look()

    def _on_launch(self, setup: Setup, entry: Entry) -> None:
        self._error = None

        try:
            LaunchDialog(
                self._install, setup, entry, screen_size(self), self._translate, self._on_apply_look
            ).present(self)
        except SteamError as error:
            self._error = error
            self._look()

    def _on_apply_look(self, plan: Plan) -> None:
        self._expanded = True
        self._work.apply_look(plan)
        self._look()

    def _on_add(self) -> None:
        self._error = None
        self._work.add()
        self._look()

    def _on_components(self, *, optional: bool = False) -> None:
        self._error = None
        self._work.install_components(optional=optional)
        self._look()

    def _on_start(self, setup: Setup) -> None:
        self._error = None

        try:
            if setup.entry:
                steam.start(setup.entry)
        except SteamError as error:
            self._error = error

        self._look()
