"""The page with all options: a side bar, a search and the rows of one group."""

from collections.abc import Callable

from gi.repository import Adw, GLib, Gtk, Pango

from gamma_gui.core.catalog import Catalog, Option
from gamma_gui.core.ltx import printable
from gamma_gui.core.pages import Page, Result, Section, build_sections, search
from gamma_gui.i18n import Translator
from gamma_gui.ui.rows import Editor, OptionRow, RawRow, ResultRow

_RESULTS = 100
_AREAS = {"options": "Game", "mcm": "Mods", "raw": "Raw values"}
_FILES = {"user": "Console (user.ltx)", "options": "Game options", "mcm": "Mod options"}


class SettingsPage(Adw.Bin):
    """Show and change the options of a catalog."""

    def __init__(self, catalog: Catalog, translate: Translator, changed: Callable[[], None]) -> None:
        super().__init__()
        self._translate = translate
        self._editor = Editor(catalog, translate, changed)
        self._sections = build_sections(catalog, translate("Other"))
        self._section: Section | None = None
        self._rows: dict[object, OptionRow | RawRow] = {}

        self._search = Gtk.SearchEntry(
            placeholder_text=translate("Search all options"),
            margin_start=8,
            margin_end=8,
            margin_top=8,
            margin_bottom=8,
        )
        self._search.connect("search-changed", self._on_search)
        self._search.connect("stop-search", lambda _: self._search.set_text(""))

        self._list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self._list.set_header_func(self._add_header)

        for section in self._sections:
            title = translate(_FILES[section.title]) if section.area == "raw" else section.title
            self._list.append(
                Gtk.Label(label=title, xalign=0, ellipsize=Pango.EllipsizeMode.END, tooltip_text=title)
            )

        self._list.connect("row-selected", self._on_section)

        sidebar = Adw.ToolbarView(
            content=Gtk.ScrolledWindow(child=self._list, hscrollbar_policy=Gtk.PolicyType.NEVER)
        )
        sidebar.add_top_bar(self._search)

        self._names = Gtk.StringList()
        self._pages = Gtk.DropDown(model=self._names, halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=8)
        self._pages.connect("notify::selected", self._on_page)
        self._content = Adw.ToolbarView()
        self._content.add_top_bar(self._pages)

        split = Adw.OverlaySplitView(
            sidebar=sidebar, content=self._content, min_sidebar_width=240, max_sidebar_width=300
        )
        self.set_child(split)
        self._list.select_row(self._list.get_row_at_index(0))

    def refresh(self) -> None:
        """Show the current values, for example after a reload."""
        for row in self._rows.values():
            row.refresh()

    def _add_header(self, row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None) -> None:
        area = self._sections[row.get_index()].area

        if before is None or self._sections[before.get_index()].area != area:
            row.set_header(
                Gtk.Label(
                    label=self._translate(_AREAS[area]),
                    xalign=0,
                    css_classes=["heading", "dim-label"],
                    margin_start=14,
                    margin_top=12,
                    margin_bottom=4,
                )
            )
        else:
            row.set_header(None)

    def _on_section(self, _: Gtk.ListBox, row: Gtk.ListBoxRow | None) -> None:
        if row is None:
            return

        section = self._sections[row.get_index()]
        self._open(section, section.pages[0])

    def _on_page(self, *_: object) -> None:
        position = self._pages.get_selected()

        if self._section and position < len(self._section.pages):
            self._show(self._section.pages[position])

    def _open(self, section: Section, page: Page) -> None:
        position = section.pages.index(page)

        if section is not self._section:
            # Without this, each change of the list would show a page of the old section.
            self._section = None
            self._names.splice(
                0, self._names.get_n_items(), [printable(item.title) for item in section.pages]
            )
            self._section = section

        self._pages.set_visible(len(section.pages) > 1)

        if self._pages.get_selected() == position:
            self._show(page)
        else:
            self._pages.set_selected(position)

    def _show(self, page: Page) -> None:
        group = Adw.PreferencesGroup()
        self._rows = {option: OptionRow(self._editor, option) for option in page.options}
        self._rows |= {key: RawRow(self._editor, key) for key in page.keys}

        if page.keys:
            group.set_description(
                self._translate(
                    "No menu describes these values, so the app cannot check them. Change them with care."
                )
            )

        for row in self._rows.values():
            group.add(row)

        self._fill(group)

    def _fill(self, child: Gtk.Widget) -> None:
        clamp = Adw.Clamp(
            child=child, maximum_size=860, margin_top=12, margin_bottom=24, margin_start=16, margin_end=16
        )
        self._content.set_content(Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER))

    def _on_search(self, _: Gtk.SearchEntry) -> None:
        text = self._search.get_text().strip()

        if not text:
            if self._section:
                self._open(
                    self._section,
                    self._section.pages[min(self._pages.get_selected(), len(self._section.pages) - 1)],
                )

            return

        self._pages.set_visible(False)
        self._rows = {}
        results = search(self._sections, text, _RESULTS)

        if not results:
            self._content.set_content(
                Adw.StatusPage(title=self._translate("No option found"), icon_name="edit-find-symbolic")
            )
            return

        count = f"{_RESULTS}+" if len(results) == _RESULTS else str(len(results))
        group = Adw.PreferencesGroup(title=self._translate("{} results").format(count))

        for result in results:
            group.add(self._result_row(result))

        self._fill(group)

    def _result_row(self, result: Result) -> ResultRow:
        entry = result.entry

        if isinstance(entry, Option):
            title, place = entry.label, list(entry.groups)
        else:
            title, place = (
                printable(entry.name),
                [self._translate("Raw values"), self._translate(_FILES[entry.area])],
            )

        text = " › ".join(place)

        if isinstance(entry, Option) and entry.mod:
            text = f"{text} · {entry.mod}"

        return ResultRow(title, text, lambda: self._open_result(result))

    def _open_result(self, result: Result) -> None:
        index = self._sections.index(result.section)
        self._search.set_text("")
        section = self._list.get_row_at_index(index)
        self._list.select_row(section)

        if section:
            # The focus scrolls the side bar to the group.
            section.grab_focus()

        self._open(result.section, result.page)
        row = self._rows[result.entry]
        # The new page has no size yet, and the scroll position depends on it.
        GLib.timeout_add(100, lambda: self._reveal(row))

    def _reveal(self, row: OptionRow | RawRow) -> bool:
        window = self._content.get_content()
        found, bounds = row.compute_bounds(window) if window else (False, None)

        if found and bounds and isinstance(window, Gtk.ScrolledWindow):
            window.get_vadjustment().set_value(window.get_vadjustment().get_value() + bounds.get_y() - 80)

        row.add_css_class("found")

        return GLib.SOURCE_REMOVE
