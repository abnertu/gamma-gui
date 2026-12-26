"""The dialog that shows what an import changes, before it changes anything."""

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Adw, Gtk

from gamma_gui.core.catalog import Catalog, Skip
from gamma_gui.core.ltx import printable
from gamma_gui.core.transfer import Import, ImportPlan
from gamma_gui.i18n import Translator
from gamma_gui.ui.presets import describe

_MARKS = {
    Skip.GAME_ONLY: "Only the game applies this. Check it in the game.",
    Skip.INVALID: "The value is outside the limits of the menu.",
    Skip.MISSING: "This install does not have it.",
}


@dataclass(frozen=True)
class _Line:
    title: str
    detail: str
    value: str


class ImportDialog(Adw.Dialog):
    """List each change of an import. The button passes the plan that the user saw."""

    def __init__(
        self,
        catalog: Catalog,
        work: Import,
        translate: Translator,
        accept: Callable[[ImportPlan, bool, bool], None],
    ) -> None:
        super().__init__(title=translate("Import all settings"), content_width=760, content_height=680)
        self._catalog = catalog
        self._work = work
        self._translate = translate
        self._accept = accept
        self._plan = work.plan()
        self._lines: list[_Line] = []

        self._reshade = Adw.SwitchRow(
            title=translate("Add the ReShade files and select {}").format(self._plan.reshade),
            active=self._plan.reshade is not None,
            visible=self._plan.reshade is not None,
            use_markup=False,
        )
        self._devices = Adw.SwitchRow(
            title=translate("Also import the screen and device settings"),
            subtitle=translate(
                "Screen mode, renderer, upscaler and sound device. Leave this off on another computer."
            ),
        )
        self._devices.connect("notify::active", self._on_devices)
        group = Adw.PreferencesGroup(margin_top=12, margin_bottom=12, margin_start=16, margin_end=16)
        group.add(self._reshade)
        group.add(self._devices)

        # An import into another install can have thousands of lines, so only the visible ones get widgets.
        self._model = Gtk.StringList()
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_setup)
        factory.connect("bind", self._on_bind)
        lines = Gtk.ListView(model=Gtk.NoSelection(model=self._model), factory=factory, show_separators=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(group)
        box.append(Gtk.Separator())
        box.append(Gtk.ScrolledWindow(child=lines, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))

        self._summary = Gtk.Label(
            xalign=0,
            wrap=True,
            label=translate("The history can undo the values. New files stay until you remove them."),
        )
        button = Gtk.Button(
            label=translate("Import"), css_classes=["suggested-action"], valign=Gtk.Align.CENTER
        )
        button.connect("clicked", self._on_accept)
        bar = Gtk.ActionBar()
        bar.pack_start(self._summary)
        bar.pack_end(button)
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        view.add_bottom_bar(bar)
        self.set_child(view)
        self._show_plan()

    def _on_devices(self, *_: object) -> None:
        self._plan = self._work.plan(self._devices.get_active())
        self._show_plan()

    def _on_accept(self, _: Gtk.Button) -> None:
        self.close()
        self._accept(self._plan, self._devices.get_active(), self._reshade.get_active())

    def _show_plan(self) -> None:
        translate, plan = self._translate, self._plan
        self._lines = []

        for change in plan.changes:
            title, detail, old, new = describe(self._catalog, translate, change)
            mark = translate(_MARKS[plan.marked[change.key]]) if change.key in plan.marked else ""
            self._lines.append(_Line(title, " · ".join(filter(None, (detail, mark))), f"{old} → {new}"))

        self._lines += [_Line(name, "", translate("New preset file")) for name in plan.presets]
        self._lines += [_Line(name, "", translate("New ReShade file")) for name in plan.files]
        self._lines += [
            _Line(name, translate("This install has another version."), translate("Not imported"))
            for name in plan.kept
        ]
        self._lines += [
            _Line(
                printable(key.name),
                translate("This install does not know the command."),
                translate("Not imported"),
            )
            for key in plan.unknown
        ]
        self._lines += [
            _Line(change.key.name, translate("Screen or device setting"), translate("Not imported"))
            for change in plan.devices
        ]

        if not self._lines:
            self._lines = [_Line(translate("All values are already set"), "", "")]

        self._model.splice(0, self._model.get_n_items(), [""] * len(self._lines))

    @staticmethod
    def _on_setup(_: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        title = Gtk.Label(xalign=0, wrap=True)
        detail = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label", "caption"])
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        texts.append(title)
        texts.append(detail)
        value = Gtk.Label(xalign=1, wrap=True, max_width_chars=36, justify=Gtk.Justification.RIGHT)
        row = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=16, margin_end=16)
        row.append(texts)
        row.append(value)
        item.set_child(row)

    def _on_bind(self, _: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        line = self._lines[item.get_position()]
        row = item.get_child()
        texts = row.get_first_child() if row else None
        title = texts.get_first_child() if texts else None
        detail = texts.get_last_child() if texts else None
        value = row.get_last_child() if row else None

        for label, text in ((title, line.title), (detail, line.detail), (value, line.value)):
            if isinstance(label, Gtk.Label):
                label.set_label(text)
                label.set_visible(bool(text))
