"""Put the files of the mods into the cache folder, each one complete and checked.

The names of the files from GitHub follow ``launcher/mods/downloader/base.py`` of gamma-launcher 3.1 by
Mord3rca (GPL-3.0-only).
"""

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit

from gamma_gui.core.errors import AppError
from gamma_gui.core.save import replace_file, sync
from gamma_gui.engine.archive import is_intact
from gamma_gui.engine.definition import Mod
from gamma_gui.engine.moddb import BrowserOnlyError, ModDB, ModDBStoppedError
from gamma_gui.engine.web import Client, GoneError, RefusedError, WebError, status_of

_BLOCK = 1024 * 1024
_ATTEMPTS = 4
# The end of the name of a file that waits for the choice of the user.
_OTHER = ".gamma-gui-other"

Progress = Callable[[int, int | None], None]


class WrongFileError(AppError):
    """A file does not have the content that the site or the list names."""


@dataclass(frozen=True)
class Wanted:
    """The file that a mod needs at present."""

    url: str
    # The page that a person can open.
    page: str
    name: str
    size: int | None = None
    md5: str | None = None


class OtherFileError(WrongFileError):
    """A file is intact, but it is not the one that the page names. The user can still take it."""

    def __init__(self, wanted: Wanted, size: int, md5: str) -> None:
        super().__init__(
            "The file is intact, but the page names another one. "
            "Page: {} bytes, MD5 {}. Downloaded: {} bytes, MD5 {}",
            "?" if wanted.size is None else wanted.size,
            wanted.md5,
            size,
            md5,
        )
        self.md5 = md5


def file_md5(path: Path, client: Client | None = None) -> str:
    """Return the MD5 of a file. The sites name only this hash."""
    digest = hashlib.md5(usedforsecurity=False)

    with path.open("rb") as file:
        while block := file.read(_BLOCK):
            if client:
                client.check_cancelled()

            digest.update(block)

    return digest.hexdigest()


def _github_name(url: str) -> str:
    # The launcher uses the same name, so the app finds the files of its cache.
    parts = urlsplit(url).path.split("/")

    return f"{parts[2]}-{parts[-1]}"


class Cache:
    """The folder with the downloaded files, which gamma-launcher can share."""

    def __init__(self, folder: Path, records: Path, client: Client, moddb: ModDB) -> None:
        """Keep the known hashes and versions of the files in the file ``records``."""
        self.folder = folder
        self._records = records
        self.client = client
        self._moddb = moddb

        try:
            data = json.loads(records.read_bytes())
            self._hashes, self._tags = data["hashes"], data["tags"]
        except OSError, ValueError, KeyError, TypeError:
            self._hashes, self._tags = {}, {}
            data = {}

        # The MD5 of a page, with the one of the file that the user took in its place.
        self._taken: dict[str, str] = data.get("taken", {})

    def _save(self) -> None:
        self._records.parent.mkdir(parents=True, exist_ok=True)
        replace_file(
            self._records,
            json.dumps({"hashes": self._hashes, "tags": self._tags, "taken": self._taken}).encode(),
        )

    def start_run(self) -> None:
        """Begin a new check, which can ask a site again that refused the last one."""
        self._moddb.start_run()

        for path in self.folder.glob(f".*{_OTHER}"):
            path.unlink()

    def wanted(self, mod: Mod) -> Wanted:
        """Return the present file of a mod. This can send a request."""
        if mod.host == "github":
            return Wanted(
                mod.url, mod.info or mod.url, mod.file_name or mod.md5 or _github_name(mod.url), md5=mod.md5
            )

        number = mod.url.rstrip("/").split("/")[-1]

        if not mod.info.startswith("https://www.moddb.com/"):
            return Wanted(mod.url, mod.url, number)

        page = self._moddb.page(mod.info)

        if page.number != number:
            # The list replaced this mod by a dummy file, and the page is about another file.
            return Wanted(mod.url, mod.info, page.name)

        return Wanted(mod.url, mod.info, page.name, page.size, page.md5)

    def last_try(self, mod: Mod) -> float:
        """Return when ModDB last answered for the page of a mod, or 0."""
        return self._moddb.last_try(mod.info)

    def known_name(self, mod: Mod) -> str | None:
        """Return the name of the file of a mod, without a request."""
        if mod.host == "github":
            return self.wanted(mod).name

        page = self._moddb.known(mod.info)

        return page.name if page else None

    def md5(self, name: str) -> str | None:
        """Return the MD5 of a file of the cache, or None if there is no such file."""
        path = self.folder / name

        try:
            state = path.stat()
        except FileNotFoundError:
            return None

        known = self._hashes.get(name)

        if known is None or known[:2] != [state.st_size, state.st_mtime_ns]:
            known = [state.st_size, state.st_mtime_ns, file_md5(path, self.client)]
            self._hashes[name] = known
            self._save()

        return str(known[2])

    def hash_all(self, names: Iterable[str], progress: Progress = lambda _done, _total: None) -> None:
        """Hash many files at the same time, so that later questions need no read."""
        todo = []

        for name in dict.fromkeys(names):
            path = self.folder / name

            if path.is_file():
                state = path.stat()

                if self._hashes.get(name, [])[:2] != [state.st_size, state.st_mtime_ns]:
                    todo.append((name, state.st_size, state.st_mtime_ns))

        if todo:
            self.client.journal.note("Reading {} downloads to check them", len(todo))

        with ThreadPoolExecutor(6) as pool:
            hashes = pool.map(lambda item: file_md5(self.folder / item[0], self.client), todo)

            for done, ((name, size, changed), md5) in enumerate(zip(todo, hashes, strict=True), 1):
                self._hashes[name] = [size, changed, md5]
                progress(done, len(todo))

        if todo:
            self._save()

    def has(self, wanted: Wanted) -> bool:
        """Whether the cache holds the present file. For a file without a hash, this asks GitHub."""
        path = self.folder / wanted.name

        if wanted.md5 in self._taken and self.md5(wanted.name) == self._taken[wanted.md5]:
            return True

        if not path.is_file() or (wanted.size is not None and path.stat().st_size != wanted.size):
            return False

        if wanted.md5:
            return self.md5(wanted.name) == wanted.md5

        if urlsplit(wanted.url).netloc != "github.com":
            return is_intact(path)

        tag, md5 = self._tags.get(wanted.url, (None, None))

        if tag is None or md5 != self.md5(wanted.name):
            return False

        try:
            # The answer 304 has no content, so an unchanged file costs one small request.
            with self.client.open(wanted.url, {"If-None-Match": tag}) as answer:
                return bool(answer.headers.get("ETag") == tag)
        except WebError as error:
            if status_of(error) == 304:
                return True

            raise

    def fetch(self, wanted: Wanted, progress: Progress = lambda _done, _total: None) -> None:
        """Download a file. A stopped download goes on, and the name appears only on a checked file."""
        self.folder.mkdir(parents=True, exist_ok=True)

        if wanted.size:
            self.client.journal.note("Downloading {} ({})", wanted.name, f"{wanted.size / 1e6:.1f} MB")
        else:
            self.client.journal.note("Downloading {}", wanted.name)

        # The hash in the name keeps the parts of two versions apart.
        part = self.folder / f".{wanted.name}.{wanted.md5 or 'new'}.part"

        if wanted.md5 is None:
            part.unlink(missing_ok=True)

        for attempt in range(_ATTEMPTS):
            try:
                url = self._moddb.mirror(wanted.url) if "moddb.com" in wanted.url else wanted.url
                tag = self._receive(url, part, wanted, progress)

                break
            except (OSError, HTTPException) as error:
                failure: Exception = error
            except WebError as error:
                # Only a silent site or its own error is worth a second try.
                if (
                    isinstance(error, (RefusedError, GoneError, BrowserOnlyError, ModDBStoppedError))
                    or (status_of(error) or 500) < 500
                    or attempt == _ATTEMPTS - 1
                ):
                    raise

                failure = error

            self.client.journal.note("No complete answer for {}. The app tries again", wanted.name)
            self.client.wait(attempt * self.client.patience)
        else:
            raise WebError("the site gives no answer: {}", wanted.url) from failure

        try:
            self._check(part, wanted)
        except OtherFileError:
            part.replace(self._other(wanted))
            raise
        except WrongFileError:
            part.unlink()
            raise

        self._accept(part, wanted.name)

        self.client.journal.note("Downloaded and checked: {}", wanted.name)

        if tag:
            self._tags[wanted.url] = (tag, self.md5(wanted.name))
            self._save()

    def _receive(self, url: str, part: Path, wanted: Wanted, progress: Progress) -> str | None:
        start = part.stat().st_size if part.exists() else 0

        if wanted.size is not None and start >= wanted.size:
            if start == wanted.size:
                return None

            part.unlink()
            start = 0

        try:
            answer = self.client.open(url, {"Range": f"bytes={start}-"} if start else {})
        except WebError as error:
            # The part is as long as the file, or longer.
            if status_of(error) != 416:
                raise

            return None

        with answer:
            if start and not re.match(rf"bytes {start}-", answer.headers.get("Content-Range", "")):
                start = 0

            length = answer.headers.get("Content-Length")
            total = start + int(length) if length else wanted.size
            done = start

            with part.open("ab" if start else "wb") as file:
                while block := answer.read(_BLOCK // 4):
                    self.client.check_cancelled()
                    file.write(block)
                    done += len(block)
                    progress(done, total)

                file.flush()
                os.fsync(file.fileno())

            if total is not None and done < total:
                raise HTTPException("the connection ended early")

            return answer.headers.get("ETag")

    def _check(self, path: Path, wanted: Wanted) -> None:
        md5 = file_md5(path, self.client) if wanted.md5 else None

        if wanted.md5 and md5 in (wanted.md5, self._taken.get(wanted.md5)):
            return

        if not is_intact(path):
            raise WrongFileError("the downloaded file is damaged: {}", wanted.name)

        if md5:
            raise OtherFileError(wanted, path.stat().st_size, md5)

    def _other(self, wanted: Wanted) -> Path:
        return self.folder / f".{wanted.name}{_OTHER}"

    def use_other(self, wanted: Wanted) -> None:
        """Take the last file that differs from its page. This holds until the page names another file."""
        assert wanted.md5
        path = self._other(wanted)
        self._taken[wanted.md5] = file_md5(path, self.client)
        self._accept(path, wanted.name)
        self._save()
        self.client.journal.note("You use a file that differs from its page: {}", wanted.name)

    def _accept(self, part: Path, name: str) -> None:
        target = self.folder / name

        if target.exists() and self.md5(name) != file_md5(part):
            # Another version can still be the only source of the installed files.
            old = self.md5(name) or ""
            target.rename(self.folder / f"{old[:8]}-{name}")

        part.replace(target)
        sync(self.folder)

    def adopt(self, file: Path, wanted: Wanted) -> None:
        """Copy a file that the user downloaded. The original stays."""
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / f".{wanted.name}.copy.part"

        try:
            shutil.copyfile(file, part)
            self._check(part, wanted)
            sync(part)
            self._accept(part, wanted.name)
        except OtherFileError:
            part.replace(self._other(wanted))
            raise
        finally:
            part.unlink(missing_ok=True)

    def find(self, folder: Path, missing: Iterable[Wanted]) -> dict[Wanted, Path]:
        """Find downloaded files by size and hash, under any name."""
        sizes: dict[int, list[Path]] = {}

        for path in folder.iterdir() if folder.is_dir() else ():
            if path.is_file():
                sizes.setdefault(path.stat().st_size, []).append(path)

        found = {}

        for wanted in missing:
            if wanted.md5 and wanted.size is not None:
                same = (
                    path for path in sizes.get(wanted.size, []) if file_md5(path, self.client) == wanted.md5
                )
                match = next(same, None)

                if match:
                    found[wanted] = match

        return found


def download_folder() -> Path:
    """Return the download folder of the desktop."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")

    try:
        text = (base / "user-dirs.dirs").read_text("utf-8", "replace")
    except OSError:
        text = ""

    found = re.search(r'^XDG_DOWNLOAD_DIR="(.*)"', text, re.MULTILINE)

    return Path(found[1].replace("$HOME", str(Path.home()))) if found else Path.home() / "Downloads"
