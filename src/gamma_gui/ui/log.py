"""The list of the steps below the progress bar."""

from gi.repository import GLib, Gtk

from gamma_gui.engine.journal import Entry, Journal
from gamma_gui.i18n import Translator

_HEIGHT = 260
# Two pixels, because a scroll position is no whole number.
_NEAR_END = 2


class LogView(Gtk.Expander):
    """Show the steps of the work, the newest one last."""

    def __init__(self, journal: Journal, translate: Translator, *, is_open: bool) -> None:
        super().__init__(label=translate("Details"), expanded=is_open)
        self._journal = journal
        self._translate = translate
        self._shown: list[Entry] = []
        self._count = 0

        self._text = Gtk.TextView(
            editable=False,
            cursor_visible=False,
            monospace=True,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            top_margin=8,
            bottom_margin=8,
            left_margin=10,
            right_margin=10,
        )
        self._text.update_property([Gtk.AccessibleProperty.LABEL], [translate("Details")])
        self._window = Gtk.ScrolledWindow(
            child=self._text,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            min_content_height=_HEIGHT,
            max_content_height=_HEIGHT,
            css_classes=["card"],
        )
        copy = Gtk.Button(label=translate("Copy"), halign=Gtk.Align.END)
        copy.connect("clicked", self._on_copy)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8)
        box.append(self._window)
        box.append(copy)
        self.set_child(box)
        self.connect("notify::expanded", lambda *_: self._scroll_to_end())
        self.connect("map", lambda _: self._scroll_to_end())
        self.update()

    def update(self) -> None:
        """Add the new steps. The view follows them, unless the user reads an earlier part."""
        entries = self._journal.entries
        buffer = self._text.get_buffer()

        if entries is not self._shown:
            self._shown, self._count = entries, 0
            buffer.set_text("")

        # Another thread can add an entry at any time.
        new = entries[self._count :]

        if not new:
            return

        place = self._window.get_vadjustment()
        follows = place.get_value() + place.get_page_size() >= place.get_upper() - _NEAR_END
        lines = "\n".join(entry.show(self._translate) for entry in new)
        buffer.insert(buffer.get_end_iter(), f"\n{lines}" if self._count else lines)
        self._count += len(new)

        if follows:
            self._scroll_to_end()

    def _scroll_to_end(self) -> None:
        def scroll() -> bool:
            place = self._window.get_vadjustment()
            place.set_value(place.get_upper())

            return GLib.SOURCE_REMOVE

        # The view knows the height of new lines only after its next layout.
        GLib.timeout_add(50, scroll)

    def _on_copy(self, _: Gtk.Button) -> None:
        buffer = self._text.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), include_hidden_chars=False)
        self.get_clipboard().set(text)
