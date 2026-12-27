"""One row for each option or raw value."""

import math
import re
from collections.abc import Callable

from gi.repository import Adw, Gtk

from gamma_gui.core.catalog import Catalog, InvalidValueError, Kind, Option
from gamma_gui.core.keys import UNBOUND, key_from_button, key_from_linux, key_name
from gamma_gui.core.ltx import printable, restore
from gamma_gui.core.settings import Key
from gamma_gui.i18n import Translator

_X11_OFFSET = 8


class Editor:
    """What a row needs from the window."""

    def __init__(self, catalog: Catalog, translate: Translator, changed: Callable[[], None]) -> None:
        self.catalog = catalog
        self.translate = translate
        self.changed = changed

    def change(self, option: Option, value: str) -> bool:
        """Set the value. Return False if the option does not accept it."""
        try:
            self.catalog.change(option, value)
        except InvalidValueError:
            return False

        self.changed()

        return True


def _ignore_scroll(widget: Gtk.Widget) -> None:
    """Let the page scroll. A slider under the pointer would otherwise change its value."""
    controllers = widget.observe_controllers()

    for position in range(controllers.get_n_items()):
        controller = controllers.get_item(position)

        if isinstance(controller, Gtk.EventControllerScroll):
            controller.set_propagation_phase(Gtk.PropagationPhase.NONE)


def _entry(width: int, commit: Callable[[str], bool]) -> Gtk.Entry:
    """Return an entry that commits on Enter and when it loses the focus."""
    entry = Gtk.Entry(width_chars=width, max_width_chars=width, valign=Gtk.Align.CENTER)

    def apply(*_: object) -> None:
        if commit(entry.get_text().strip()):
            entry.remove_css_class("error")
        else:
            entry.add_css_class("error")

    focus = Gtk.EventControllerFocus()
    focus.connect("leave", apply)
    entry.add_controller(focus)
    entry.connect("activate", apply)

    return entry


def _position(value: str | None, lowest: float) -> float:
    """Return the place of a slider. A file can hold a text in the place of the number."""
    try:
        number = float(value or "")
    except ValueError:
        return lowest

    return number if math.isfinite(number) else lowest


class OptionRow(Adw.ActionRow):
    """Show one option with the control that fits its kind."""

    def __init__(self, editor: Editor, option: Option) -> None:
        super().__init__(title=option.label, use_markup=False, title_lines=2, subtitle_lines=2)
        self.option = option
        self._editor = editor
        self._refreshing = False
        # Each control sets its own function here.
        self._update: Callable[[str | None], None] = lambda _: None
        self._set_text()

        translate = editor.translate
        self._reset = Gtk.Button(
            icon_name="edit-undo-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"], visible=False
        )
        self._reset.connect("clicked", self._on_reset)
        self.add_suffix(self._reset)

        control = self._build_control()
        control.set_sensitive(not option.game_only)
        control.update_property([Gtk.AccessibleProperty.LABEL], [option.label])
        self.add_suffix(control)

        if option.default is not None:
            default = self._show(option.default)
            self._reset.set_tooltip_text(translate("Restore the default: {}").format(default))

        self.refresh()

    def refresh(self) -> None:
        """Show the current value of the catalog."""
        value = self._editor.catalog.value(self.option)
        self._refreshing = True
        self._update(value)
        self._refreshing = False
        default = self.option.default
        self._reset.set_visible(not self.option.game_only and default is not None and value != default)

    def _set_text(self) -> None:
        translate, option = self._editor.translate, self.option
        notes = []

        if option.game_only:
            notes.append(translate("Change this in the game."))

        if option.needs_second_start:
            notes.append(translate("Takes effect at the second start of the game."))

        if not option.available:
            notes.append(translate("The game hides this option at the moment."))

        # The texts of the game stay as they are. Only the hints of the app have a translation.
        text = translate(option.hint)
        hint = re.sub(r"\s+", " ", text)
        self.set_subtitle(" ".join([*notes, hint]).strip())
        self.set_tooltip_text("\n\n".join(part for part in (text, str(option.key)) if part))

    def _show(self, value: str) -> str:
        match self.option.kind:
            case Kind.SWITCH:
                return self._editor.translate("On" if value == "true" else "Off")
            case Kind.KEY:
                return printable(key_name(value))
            case Kind.CHOICE:
                return next(
                    (choice.label for choice in self.option.choices if choice.value == value),
                    printable(value),
                )
            case _:
                return printable(value)

    def _build_control(self) -> Gtk.Widget:
        match self.option.kind:
            case Kind.SWITCH:
                return self._build_switch()
            case Kind.CHOICE:
                return self._build_choice()
            case Kind.KEY:
                return self._build_key()
            case Kind.NUMBER:
                return self._build_number()
            case Kind.TEXT:
                return self._build_text()

    def _commit(self, value: str) -> bool:
        if self._refreshing:
            return True

        current = self._editor.catalog.value(self.option) or ""
        value = restore(value, current)

        if value == current:
            return True

        accepted = self._editor.change(self.option, value)

        if accepted:
            self.refresh()

        return accepted

    def _on_reset(self, _: Gtk.Button) -> None:
        if self.option.default is not None:
            self._commit(self.option.default)

    def _build_switch(self) -> Gtk.Widget:
        switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        switch.connect("notify::active", lambda *_: self._commit("true" if switch.get_active() else "false"))
        self.set_activatable_widget(switch)
        self._update = lambda value: switch.set_active(value == "true")

        return switch

    def _build_choice(self) -> Gtk.Widget:
        values = [choice.value for choice in self.option.choices]
        names = Gtk.StringList.new([choice.label for choice in self.option.choices])
        menu = Gtk.DropDown(model=names, valign=Gtk.Align.CENTER)

        def selected(*_: object) -> None:
            if menu.get_selected() < len(values):
                self._commit(values[menu.get_selected()])

        def update(value: str | None) -> None:
            if names.get_n_items() > len(values):
                names.remove(len(values))

            # A stored value outside the list stays until the user picks another one.
            if value not in values:
                names.append(self._editor.translate("{} (not in the list)").format(printable(value or "—")))
                menu.set_selected(len(values))
            else:
                menu.set_selected(values.index(value))

        menu.connect("notify::selected", selected)
        self._update = update

        return menu

    def _build_number(self) -> Gtk.Widget:
        option = self.option
        box = Gtk.Box(spacing=6)
        entry = _entry(8, self._commit)
        scale: Gtk.Scale | None = None

        if option.minimum is not None and option.maximum is not None and option.minimum < option.maximum:
            step = option.step or (option.maximum - option.minimum) / 100
            low, high = option.minimum, option.maximum
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
            scale.set_draw_value(False)
            scale.set_size_request(180, -1)
            scale.set_valign(Gtk.Align.CENTER)
            _ignore_scroll(scale)

            def moved(_: Gtk.Scale, __: Gtk.ScrollType, position: float) -> bool:
                # The steps start at the minimum, as in the game.
                number = min(max(low + round((position - low) / step) * step, low), high)
                self._commit(f"{number:.6g}" if abs(number) < 1e5 else f"{number:.10g}")

                return False

            scale.connect("change-value", moved)
            box.append(scale)
            entry.set_tooltip_text(f"{low:.10g} – {high:.10g}")

        def update(value: str | None) -> None:
            entry.set_text(printable(value or ""))
            entry.remove_css_class("error")

            if scale is not None:
                scale.set_value(_position(value, scale.get_adjustment().get_lower()))

        box.append(entry)
        self._update = update

        return box

    def _build_text(self) -> Gtk.Widget:
        entry = _entry(22, self._commit)
        self._update = lambda value: entry.set_text(printable(value or ""))

        return entry

    def _build_key(self) -> Gtk.Widget:
        translate = self._editor.translate
        button = Gtk.ToggleButton(valign=Gtk.Align.CENTER)
        button.set_tooltip_text(translate("Click, then press a key. Esc removes the key."))

        def finish(code: int | None) -> bool:
            if not button.get_active():
                return False

            button.set_active(False)

            if code is not None:
                self._commit(str(UNBOUND if code == 1 else code))

            self.refresh()

            return True

        def toggled(*_: object) -> None:
            if button.get_active():
                button.set_label(translate("Press a key…"))
            else:
                self.refresh()

        def clicked(gesture: Gtk.GestureClick, *_: object) -> None:
            code = key_from_button(gesture.get_current_button())

            if code is not None:
                finish(code)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _, __, code, ___: finish(key_from_linux(code - _X11_OFFSET)))
        mouse = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        mouse.connect("pressed", clicked)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: button.set_active(False))
        button.connect("toggled", toggled)

        for controller in (keys, mouse, focus):
            button.add_controller(controller)

        self._update = lambda value: button.set_label(printable(key_name(value)))

        return button


class RawRow(Adw.ActionRow):
    """Show a value that no menu describes."""

    def __init__(self, editor: Editor, key: Key) -> None:
        super().__init__(title=printable(key.name), use_markup=False, title_lines=2)
        self._editor = editor
        self._key = key
        self._entry = _entry(28, self._commit)
        self._entry.update_property([Gtk.AccessibleProperty.LABEL], [printable(key.name)])
        self.add_suffix(self._entry)
        self.refresh()

    def refresh(self) -> None:
        """Show the current value of the file."""
        self._entry.set_text(printable(self._editor.catalog.settings.get(self._key) or ""))

    def _commit(self, value: str) -> bool:
        current = self._editor.catalog.settings.get(self._key) or ""
        value = restore(value, current)

        if value != current:
            try:
                self._editor.catalog.settings.set(self._key, value)
            except ValueError:
                return False

            self._editor.changed()

        return True


class ResultRow(Adw.ActionRow):
    """Show one search result. A click opens the option in its group."""

    def __init__(self, title: str, place: str, open_result: Callable[[], None]) -> None:
        super().__init__(title=title, subtitle=place, use_markup=False, activatable=True, title_lines=1)
        self.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.connect("activated", lambda _: open_result())
