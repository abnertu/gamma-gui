"""The dialog for the launch options of the entry in Steam."""

import math
import re
from collections.abc import Callable

from gi.repository import Adw, Gdk, GLib, Gtk

from gamma_gui.core.errors import explain
from gamma_gui.core.install import Install
from gamma_gui.engine.launch import Launch, Size, choose_program, require_gamescope
from gamma_gui.engine.organizer import read_programs
from gamma_gui.engine.shortcuts import SteamError
from gamma_gui.engine.steam import Entry, Setup
from gamma_gui.engine.steam_look import Plan, prepare_options
from gamma_gui.i18n import Translator

_USUAL_SIZE = (1920, 1080)
_LARGEST = 99999
_NUMBER = re.compile(r"[1-9][0-9]{0,4}")


def real_pixels(width: int, height: int, scale: float) -> Size:
    """Return the pixels of a monitor. GTK gives its size after the scale of the desktop, as whole numbers."""

    def find(size: int) -> int:
        possible = range(math.ceil((size - 0.5) * scale), math.floor((size + 0.5) * scale) + 1)

        # The rounding hides the exact number. The sizes of monitors are multiples of such steps.
        return next(
            (number for step in (16, 8, 4, 2) for number in possible if number % step == 0),
            round(size * scale),
        )

    return find(width), find(height)


def screen_size(widget: Gtk.Widget) -> Size:
    """Return the size of the monitor that shows a widget."""
    root = widget.get_native()
    surface = root.get_surface() if root else None
    display = Gdk.Display.get_default()
    monitor = display.get_monitor_at_surface(surface) if display and surface else None

    if monitor is None:
        return _USUAL_SIZE

    area = monitor.get_geometry()

    return real_pixels(area.width, area.height, monitor.get_scale())


class LaunchDialog(Adw.Dialog):
    """Ask for the launch options and give the plan of the change to the caller."""

    def __init__(
        self,
        install: Install,
        setup: Setup,
        entry: Entry,
        size: Size,
        translate: Translator,
        use: Callable[[Plan], None],
    ) -> None:
        """Raise a ``SteamError`` if the launch options cannot change. ``size`` is the one of the screen."""
        prepare_options(entry, entry.options)
        super().__init__(title=translate("Launch options"), content_width=620, content_height=640)
        self._entry = entry
        self._translate = translate
        self._use = use
        self._plan: Plan | None = None
        self._launch = Launch(entry.options)
        # The part of gamescope with the options of the user, for a switch that goes off and on again.
        self._part: str | None = None
        # Whether the app itself changes the rows now.
        self._fills = False
        self._names = read_programs(install)
        # The program from the opening, if Mod Organizer does not name it.
        self._own = [name for name in (self._launch.program,) if name and name not in self._names]
        self._choices = [*self._names, *self._own]
        # The program from before the switch went off.
        self._last = ""
        self._best, self._no_direct = "", ""
        self._no_gamescope = ""

        try:
            self._best = choose_program(install, setup)
        except SteamError as error:
            self._no_direct = explain(error, translate)

        try:
            require_gamescope()
        except SteamError as error:
            self._no_gamescope = explain(error, translate)

        self._build(size)
        self._text.set_text(entry.options)
        self._show()

    def _build(self, size: Size) -> None:
        translate = self._translate
        self._direct = Adw.SwitchRow(title=translate("Start the game directly"), subtitle_lines=0)
        self._programs = Adw.ComboRow(
            title=translate("Program of the game"), model=Gtk.StringList.new(self._choices)
        )
        self._scoped = Adw.SwitchRow(title=translate("Open the game in gamescope"), subtitle_lines=0)
        self._width = Adw.SpinRow.new_with_range(0, _LARGEST, 1)
        self._width.set_title(translate("Width"))
        self._height = Adw.SpinRow.new_with_range(0, _LARGEST, 1)
        self._height.set_title(translate("Height"))
        self._width.set_value(size[0])
        self._height.set_value(size[1])
        self._text = Adw.EntryRow(title=translate("Launch options"), use_markup=False)
        start = Adw.PreferencesGroup()
        window = Adw.PreferencesGroup()
        full = Adw.PreferencesGroup(
            title=translate("Full text"),
            description=translate(
                "The switches change only their own part. Add other options here. %command% stands for the "
                "program that Steam starts."
            ),
        )

        for group, rows in (
            (start, (self._direct, self._programs)),
            (window, (self._scoped, self._width, self._height)),
            (full, (self._text,)),
        ):
            for row in rows:
                group.add(row)

        self._direct.connect("notify::active", lambda *_: self._change(self._switch_direct))
        self._programs.connect("notify::selected", lambda *_: self._change(self._switch_direct))
        self._scoped.connect("notify::active", lambda *_: self._change(self._switch_gamescope))

        for size_row in (self._width, self._height):
            # The value follows typed digits only after the row loses the focus.
            size_row.connect("changed", self._on_size)
            size_row.connect("notify::value", self._on_value)

        self._text.connect("changed", lambda _: self._on_text())

        self._problem = Gtk.Label(wrap=True, xalign=0, css_classes=["error"], visible=False)
        page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=18,
            margin_top=12,
            margin_bottom=18,
            margin_start=18,
            margin_end=18,
        )

        for child in (start, window, full, self._problem):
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

    # From the rows to the text.

    def _change(self, action: Callable[[], Launch]) -> None:
        if self._fills:
            return

        try:
            launch = action()
        except SteamError:
            # The rows go back to the text, which stays the truth.
            self._show()

            return

        # GTK reports an empty text before the new one, which would turn the rows off and on.
        self._fills = True
        self._text.set_text(launch.text)
        self._fills = False
        self._on_text()

    def _switch_direct(self) -> Launch:
        if not self._direct.get_active():
            self._last = self._launch.program or ""

            return self._launch.with_program(None)

        place = self._programs.get_selected()
        chosen = self._choices[place] if self._launch.program and place < len(self._choices) else ""

        return self._launch.with_program(chosen or self._last or self._best)

    def _switch_gamescope(self) -> Launch:
        if self._scoped.get_active():
            return self._launch.with_gamescope(self._size(), self._part)

        self._part = self._launch.gamescope

        return self._launch.without_gamescope()

    def _on_size(self, row: Adw.SpinRow) -> None:
        # An empty row is on its way to another number, and a new text in it would mix with the typed digits.
        if _NUMBER.fullmatch(row.get_text()):
            self._change(self._resize)

    def _on_value(self, row: Adw.SpinRow, _: object) -> None:
        # GTK reads an empty row as 0 when it loses the focus. The size of the text then comes back.
        if row.get_value() == 0:
            GLib.idle_add(self._show)

    def _resize(self) -> Launch:
        return self._launch.with_gamescope(self._size()) if self._launch.has_gamescope else self._launch

    def _size(self) -> Size:
        return self._read(self._width), self._read(self._height)

    @staticmethod
    def _read(row: Adw.SpinRow) -> int:
        text = row.get_text()

        return int(text) if _NUMBER.fullmatch(text) else int(row.get_value())

    # From the text to the rows.

    def _on_text(self) -> None:
        if self._fills:
            return

        self._launch = Launch(self._text.get_text())
        self._show()

    def _show(self) -> None:
        self._fills = True

        try:
            self._show_direct()
            self._show_gamescope()
        finally:
            self._fills = False

        self._check()

    def _show_direct(self) -> None:
        translate, launch = self._translate, self._launch
        program = launch.program

        # GTK crashes if the list changes during a choice in it. A choice is always in the list already, so only
        # a name from the text changes it. That name takes the place of the last one, which can be half typed.
        if program and program not in self._choices:
            self._choices = [*self._names, *self._own, program]
            self._programs.set_model(Gtk.StringList.new(self._choices))

        self._direct.set_active(launch.starts_game)
        self._direct.set_sensitive(launch.is_clear and (launch.starts_game or bool(self._best)))
        text = translate(
            "The window of Mod Organizer 2 does not open, but the game still gets its mods. To manage the mods, "
            "turn this off again."
        )
        self._direct.set_subtitle(text if self._best or launch.starts_game else self._no_direct)
        self._programs.set_visible(program is not None)

        if program:
            self._programs.set_selected(self._choices.index(program))

    def _show_gamescope(self) -> None:
        translate, launch = self._translate, self._launch
        is_missing = bool(self._no_gamescope)
        self._scoped.set_active(launch.has_gamescope)
        self._scoped.set_sensitive(launch.is_clear and (launch.has_gamescope or not is_missing))
        text = translate("It keeps the game in a window of its own size, apart from the desktop.")

        if launch.has_gamescope and launch.size is None:
            text = translate("The launch options have their own sizes. Change them in the text.")

            if is_missing:
                text = f"{self._no_gamescope}\n{text}"
        elif is_missing:
            text = self._no_gamescope

        self._scoped.set_subtitle(text)

        for row, number in zip((self._width, self._height), launch.size or (), strict=False):
            # A row that already has the number keeps the cursor of the user.
            if row.get_text() != str(number):
                row.set_value(number)
                row.set_text(str(number))

        for row in (self._width, self._height):
            row.set_visible(launch.has_gamescope)
            row.set_sensitive(launch.size is not None)

    def _check(self) -> None:
        problem = ""

        try:
            self._plan = prepare_options(self._entry, self._text.get_text())
        except SteamError as error:
            self._plan = None
            problem = explain(error, self._translate)

        if not problem and not self._launch.is_clear:
            problem = self._translate(
                "The app cannot take this text apart, so the switches are off limits. You can still apply it."
            )

        self._problem.set_label(problem)
        self._problem.set_visible(bool(problem))
        self._apply.set_sensitive(self._plan is not None and not self._plan.is_empty)

    def _on_apply(self, _: Gtk.Button) -> None:
        self._check()

        if self._plan and not self._plan.is_empty:
            self.close()
            self._use(self._plan)
