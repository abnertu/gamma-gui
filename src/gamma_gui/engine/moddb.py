"""Read the pages of ModDB: the file of a mod, and the place to download it.

The page rules derive from ``launcher/mods/downloader/moddb.py`` of gamma-launcher 3.1
by Mord3rca (GPL-3.0-only).
"""

import html
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from gamma_gui.core.save import replace_file
from gamma_gui.engine.definition import is_safe
from gamma_gui.engine.web import Client, RefusedError, WebError, now

SITE = "https://www.moddb.com"
_FIELD = re.compile(
    r'<h5>(Filename|Size|MD5 Hash)</h5>\s*<span class="summary">\s*(.*?)\s*</span>', re.DOTALL
)
_LINK = re.compile(r'<a\b(?=[^>]*\bid="downloadmirrorstoggle")[^>]*\bhref="([^"]*)"')
_AGE = 3600
_LIMIT = 3
# A longer wait than this is more likely a fault than a wish of the site.
_LONGEST_WAIT = 86400


class BrowserOnlyError(WebError):
    """The user wants to download each file of ModDB in the browser."""


class ModDBStoppedError(WebError):
    """ModDB refused several requests in a row, so the app sends no more in this run."""


class TooManyRequestsError(ModDBStoppedError):
    """ModDB wants fewer requests from this network."""

    def __init__(self, url: str, until: float | None) -> None:
        super().__init__("ModDB got too many requests in a short time: {}", url)
        # The time of the next allowed request, if ModDB named it.
        self.until = until


@dataclass(frozen=True)
class Page:
    """What the info page of a mod says about its present file."""

    name: str
    size: int
    md5: str
    # The number of the start page. The list can name another one, which then has another file.
    number: str


def _address(url: str) -> str:
    # A few lines of the list end with a slash, and ModDB refuses exactly these pages.
    return url.rstrip("/")


def clock_time(moment: float) -> str:
    """Return a time for the user, with the date if it is not today."""
    local = datetime.fromtimestamp(moment)
    # Without this minute, a time with seconds would be too early.
    local = (local + timedelta(minutes=1)).replace(second=0) if local.second else local

    return local.strftime("%H:%M" if local.date() == datetime.now().date() else "%Y-%m-%d %H:%M")


def _end_of_wait(value: str | None) -> float | None:
    if value is None:
        return None

    try:
        end = now() + int(value) if value.strip().isdecimal() else parsedate_to_datetime(value).timestamp()
    except ValueError:
        return None

    return min(end, now() + _LONGEST_WAIT)


def _parse(url: str, text: str) -> Page:
    values = {name: html.unescape(value) for name, value in _FIELD.findall(text)}
    size = re.search(r"\(([\d,]+) bytes\)", values.get("Size", ""))
    link = _LINK.search(text)
    name, md5 = values.get("Filename", ""), values.get("MD5 Hash", "").lower()

    if not (size and link and re.fullmatch(r"[0-9a-f]{32}", md5) and is_safe(name) and "/" not in name):
        raise WebError("the page has no file: {}", url)

    return Page(name, int(size[1].replace(",", "")), md5, link[1].rstrip("/").split("/")[-1])


class ModDB:
    """Send one request at a time, with a pause between two of them."""

    def __init__(self, client: Client, cache: Path, *, pause: float = 2.0, browser: bool = False) -> None:
        """Keep the pages in the file ``cache``.

        ModDB refused about 350 pages with a pause of 1 second, and none of 386 with 2 seconds.
        """
        self._browser = browser
        self._client = client
        self._cache = cache
        self._pause = pause
        self._last = 0.0
        self._refused = 0
        self._limited = False

        self._until: float | None = None
        # Each address has the time of its last answer. The page can be older, with its own time.
        self._pages: dict[str, dict[str, Any]] = {}

        try:
            data = json.loads(cache.read_bytes())
        except OSError, ValueError:
            return

        # An earlier version of the app wrote only the pages.
        self._pages, self._until = (data["pages"], data["until"]) if "until" in data else (data, None)

    def _save(self) -> None:
        self._cache.parent.mkdir(parents=True, exist_ok=True)
        replace_file(self._cache, json.dumps({"pages": self._pages, "until": self._until}).encode())

    def start_run(self) -> None:
        """Forget the refusals of an earlier check, so that a new one can ask again."""
        self._refused = 0
        self._limited = False

    def _require_permission(self, url: str) -> None:
        # The clock of the computer can go back, so a far end does not count.
        if self._until and 0 < self._until - now() <= _LONGEST_WAIT:
            raise TooManyRequestsError(url, self._until)

        if self._limited:
            raise TooManyRequestsError(url, None)

    def _read(self, url: str) -> str:
        self._require_permission(url)

        if self._refused >= _LIMIT:
            raise ModDBStoppedError("ModDB refuses the app at present: {}", url)

        self._client.wait(self._last + self._pause - now())

        try:
            text = self._client.read(url)
        except RefusedError as error:
            if error.status == 429:
                self._limited, self._until = True, _end_of_wait(error.retry_after)
                self._save()

                raise TooManyRequestsError(url, self._until) from None

            # This can be a check of only this page.
            self._refused += 1

            raise
        except WebError:
            # The site answered in another way, so the refusals are not in a row.
            self._refused = 0
            raise
        finally:
            self._last = now()

        self._refused = 0

        return text

    def known(self, url: str) -> Page | None:
        """Return the page from an earlier run, without a request. It can be old."""
        entry = self._pages.get(_address(url), {})

        return Page(**entry["page"]) if "page" in entry else None

    def last_try(self, url: str) -> float:
        """Return when ModDB last answered for this page, also with a refusal, or 0."""
        entry = self._pages.get(_address(url), {})

        return float(entry.get("tried") or entry.get("time") or 0)

    def page(self, url: str) -> Page:
        """Return the file that an info page names."""
        url = _address(url)
        known = self._pages.get(url, {})

        if "page" in known and 0 <= now() - known["time"] < _AGE:
            return Page(**known["page"])

        try:
            page = _parse(url, self._read(url))
        except ModDBStoppedError:
            raise
        except WebError:
            # Such a page goes behind the ones that nobody asked for, or it could stop each check.
            self._pages[url] = {**known, "tried": now()}
            self._save()

            raise

        self._pages[url] = {"time": now(), "page": asdict(page)}
        self._save()

        return page

    def mirror(self, start: str) -> str:
        """Return the address of the file behind a start page."""
        if self._browser:
            raise BrowserOnlyError("download this file in the browser: {}", start)

        number = start.rstrip("/").split("/")[-1]
        found = re.search(rf'/(?:addons|downloads)/mirror/{re.escape(number)}/[^"\s<>]+', self._read(start))

        if found is None:
            raise WebError("the page has no file: {}", start)

        self._client.wait(self._pause)

        return SITE + found[0]
