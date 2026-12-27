"""Downloads against a local server that shows the faults of the real sites."""

import hashlib
import io
import time
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import write
from site_server import Site, serve

from gamma_gui.engine import web
from gamma_gui.engine.definition import Mod
from gamma_gui.engine.download import Cache, OtherFileError, WrongFileError
from gamma_gui.engine.moddb import BrowserOnlyError, ModDB, ModDBStoppedError, TooManyRequestsError
from gamma_gui.engine.web import CancelledError, GoneError, RefusedError, WebError

DATA = bytes(range(256)) * 4096
BRANCH = "https://github.com/a/b/archive/refs/heads/main.zip"


@pytest.fixture
def site() -> Iterator[Site]:
    with serve() as running:
        yield running


def cache(site: Site, tmp_path: Path, *, pause: float = 0, browser: bool = False) -> Cache:
    client = site.client()
    moddb = ModDB(client, tmp_path / "state/pages.json", pause=pause, browser=browser)

    return Cache(tmp_path / "cache", tmp_path / "state/files.json", client, moddb)


def mod(info: str, number: int = 1) -> Mod:
    return Mod("Mod", "Mod", f"https://www.moddb.com/addons/start/{number}", info)


def pack(text: str) -> bytes:
    data = io.BytesIO()

    with zipfile.ZipFile(data, "w") as file:
        file.writestr(zipfile.ZipInfo("gamedata/a.ltx"), text)

    return data.getvalue()


def file_md5_of(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def names(tmp_path: Path) -> list[str]:
    return sorted(path.name for path in (tmp_path / "cache").iterdir())


def test_a_download_goes_on_after_a_lost_connection(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(mod(site.add(1, "a.zip", DATA)))
    site.cuts = [300_000]
    seen: list[tuple[int, int | None]] = []
    files.fetch(wanted, lambda done, total: seen.append((done, total)))

    assert (tmp_path / "cache/a.zip").read_bytes() == DATA
    assert files.has(wanted)
    # The count never goes back, so the second request started at the received part.
    assert [done for done, _ in seen] == sorted({done for done, _ in seen})
    assert {total for _, total in seen} == {len(DATA)}


def test_a_stopped_download_goes_on_in_the_next_run(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(mod(site.add(1, "a.zip", DATA)))

    def stop(done: int, _: int | None) -> None:
        if done > 500_000:
            files.client.cancelled.set()

    with pytest.raises(CancelledError):
        files.fetch(wanted, stop)

    assert "a.zip" not in names(tmp_path)
    seen: list[int] = []
    cache(site, tmp_path).fetch(wanted, lambda done, _: seen.append(done))
    assert seen[0] > 500_000
    assert (tmp_path / "cache/a.zip").read_bytes() == DATA


@pytest.mark.parametrize("host", ["moddb", "github"])
def test_a_complete_part_needs_no_second_download(site: Site, tmp_path: Path, host: str) -> None:
    files = cache(site, tmp_path)
    info = site.add(1, "a.zip", DATA)
    md5 = files.wanted(mod(info)).md5
    site.files["/a/b/releases/a.zip"] = DATA
    release = Mod("Mod", "Mod", "https://github.com/a/b/releases/a.zip", "", (), "a.zip", md5)
    write(tmp_path / f"cache/.a.zip.{md5}.part", DATA)
    seen: list[int] = []
    files.fetch(files.wanted(mod(info) if host == "moddb" else release), lambda done, _: seen.append(done))

    assert (tmp_path / "cache/a.zip").read_bytes() == DATA
    assert seen == []


def test_a_server_without_ranges_starts_again(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(mod(site.add(1, "a.zip", DATA)))
    site.cuts, site.ranges = [300_000], False
    files.fetch(wanted)

    assert (tmp_path / "cache/a.zip").read_bytes() == DATA


def test_a_wrong_file_never_gets_the_name(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(mod(site.add(1, "a.zip", DATA)))
    site.files["/addons/mirror/1/1/abc"] = DATA[:-1] + b"x"

    with pytest.raises(WrongFileError):
        files.fetch(wanted)

    assert names(tmp_path) == []


def test_an_intact_file_that_differs_from_the_page_waits_for_the_user(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    info = site.add(1, "a.zip", pack("page"))
    wanted = files.wanted(mod(info))
    site.files["/addons/mirror/1/1/abc"] = other = pack("another file")

    with pytest.raises(OtherFileError) as caught:
        files.fetch(wanted)

    # Both sides are in the text, so that the user can compare them with the page.
    text = str(caught.value)
    assert all(str(value) in text for value in (wanted.size, wanted.md5, len(other), file_md5_of(other)))
    assert not (tmp_path / "cache/a.zip").exists()
    assert not files.has(wanted)

    files.use_other(wanted)
    assert (tmp_path / "cache/a.zip").read_bytes() == other
    assert names(tmp_path) == ["a.zip"]

    # The choice holds in the next run, and only for the file that the page names now.
    later = cache(site, tmp_path)
    assert later.has(wanted)
    assert not later.has(replace(wanted, md5="0" * 32))


def test_a_new_check_drops_a_file_that_nobody_took(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(mod(site.add(1, "a.zip", pack("page"))))
    site.files["/addons/mirror/1/1/abc"] = pack("another file")

    with pytest.raises(OtherFileError):
        files.fetch(wanted)

    assert len(names(tmp_path)) == 1
    files.start_run()
    assert names(tmp_path) == []


def test_a_cut_file_without_a_hash_is_found(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(Mod("Mod", "Mod", BRANCH, ""))
    site.files["/a/b/archive/refs/heads/main.zip"] = pack("a" * 1000)
    site.lengths, site.cuts = False, [200]

    with pytest.raises(WrongFileError):
        files.fetch(wanted)

    assert names(tmp_path) == []


def test_an_old_file_of_the_cache_stays_under_another_name(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(mod(site.add(1, "a.zip", DATA)))
    write(tmp_path / "cache/a.zip", b"old")

    assert not files.has(wanted)
    files.fetch(wanted)
    # The start of the name is the MD5 of the content "old".
    assert names(tmp_path) == ["149603e6-a.zip", "a.zip"]


def test_the_file_of_the_list_counts_for_a_dummy(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    info = site.add(2, "real.zip", pack("real"))
    site.add(1, "dummy.zip", pack("dummy"))
    wanted = files.wanted(mod(info, number=1))
    files.fetch(wanted)

    assert (tmp_path / "cache/real.zip").read_bytes() == pack("dummy")
    assert files.has(wanted)


def test_requests_are_few_and_slow(site: Site, tmp_path: Path) -> None:
    infos = [site.add(number, f"{number}.zip", DATA) for number in (1, 2, 3)]
    files = cache(site, tmp_path, pause=0.1)
    start = time.monotonic()
    wanted = [files.wanted(mod(info, number)) for number, info in enumerate(infos, 1)]
    write(tmp_path / "cache/1.zip", DATA)

    assert time.monotonic() - start >= 0.2
    assert [files.has(item) for item in wanted] == [True, False, False]
    assert site.log == [f"/mods/m/addons/{number}" for number in (1, 2, 3)]
    files.fetch(wanted[1])
    assert site.log[3:] == ["/addons/start/2", "/addons/mirror/2/1/abc"]
    assert all(agent and agent.startswith("gamma-gui/") for agent in site.agents)


def test_requests_for_a_file_that_is_gone_are_not_repeated(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path)
    wanted = files.wanted(mod(site.add(1, "a.zip", DATA)))
    site.faults = {"/addons/mirror/1/1/abc": 404}

    with pytest.raises(GoneError):
        files.fetch(wanted)

    assert site.log.count("/addons/mirror/1/1/abc") == 1


def test_requests_leave_out_a_slash_at_the_end(site: Site, tmp_path: Path) -> None:
    # ModDB refuses the few addresses of the list that have one.
    site.faults = {"/mods/m/addons/1/": 403}
    files = cache(site, tmp_path)
    info = site.add(1, "a.zip", DATA)

    assert files.wanted(mod(f"{info}/")).name == "a.zip"
    assert files.known_name(mod(f"{info}/")) == "a.zip"
    assert site.log == ["/mods/m/addons/1"]


def test_requests_for_a_page_do_not_repeat_within_an_hour(
    site: Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = site.add(1, "a.zip", DATA)
    cache(site, tmp_path).wanted(mod(info))
    cache(site, tmp_path).wanted(mod(info))
    assert len(site.log) == 1

    later = web.now() + 3601
    monkeypatch.setattr("gamma_gui.engine.moddb.now", lambda: later)
    cache(site, tmp_path).wanted(mod(info))
    assert len(site.log) == 2


@pytest.mark.parametrize(("status", "sent"), [(403, 5), (429, 1)])
def test_a_refusal_stops_the_requests(site: Site, tmp_path: Path, status: int, sent: int) -> None:
    infos = [site.add(number, f"{number}.zip", DATA) for number in range(8)]
    # The pages 1 and 3 to 7 are refused. The good page 2 starts the count again.
    site.faults = {f"/mods/m/addons/{number}": status for number in (1, 3, 4, 5, 6, 7)}
    files = cache(site, tmp_path)
    errors = []

    for number, info in enumerate(infos[1:], 1):
        try:
            files.wanted(mod(info, number))
        except (RefusedError, ModDBStoppedError) as error:
            errors.append(type(error))

    assert len(site.log) == sent
    assert errors[-1] is (TooManyRequestsError if status == 429 else ModDBStoppedError)
    # The next check starts with the mods that this one did not reach.
    order = [files.last_try(mod(info)) for info in infos[1:]]
    assert [bool(tried) for tried in order] == [status == 403 and number <= sent for number in range(1, 8)]


@pytest.mark.parametrize("header", ["600", "Mon, 01 Jan 2035 00:10:00 GMT"])
def test_the_requests_wait_as_long_as_the_site_asks(
    site: Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, header: str
) -> None:
    start = datetime(2035, 1, 1, tzinfo=UTC).timestamp()
    monkeypatch.setattr("gamma_gui.engine.moddb.now", lambda: start)
    info = site.add(1, "a.zip", DATA)
    site.faults, site.retry_after = {"/mods/m/addons/1": 429}, header

    with pytest.raises(TooManyRequestsError) as caught:
        cache(site, tmp_path).wanted(mod(info))

    assert caught.value.until == start + 600
    site.faults = {}

    # Neither a new check nor a new start of the app shortens the time.
    monkeypatch.setattr("gamma_gui.engine.moddb.now", lambda: start + 599)
    files = cache(site, tmp_path)
    files.start_run()

    with pytest.raises(TooManyRequestsError) as caught:
        files.wanted(mod(info))

    assert caught.value.until == start + 600
    assert len(site.log) == 1

    monkeypatch.setattr("gamma_gui.engine.moddb.now", lambda: start + 600)
    files.start_run()
    assert files.wanted(mod(info)).name == "a.zip"


def test_the_browser_gets_the_file(site: Site, tmp_path: Path) -> None:
    files = cache(site, tmp_path, browser=True)
    wanted = files.wanted(mod(site.add(1, "a.zip", DATA)))

    files.client.patience = 60

    # Another try gives the same answer, so the app does not wait for one.
    with pytest.raises(BrowserOnlyError):
        files.fetch(wanted)

    assert site.log == ["/mods/m/addons/1"]
    write(tmp_path / "downloads/same size.zip", DATA[:-1] + b"x")
    original = write(tmp_path / "downloads/a (1).zip", DATA)
    assert files.find(tmp_path / "downloads", [wanted]) == {wanted: original}

    with pytest.raises(WrongFileError):
        files.adopt(tmp_path / "downloads/same size.zip", wanted)

    files.adopt(original, wanted)
    assert files.has(wanted)
    assert original.read_bytes() == DATA
    assert names(tmp_path) == ["a.zip"]


def test_a_mutable_file_is_loaded_only_after_a_change(site: Site, tmp_path: Path) -> None:
    path = "/a/b/archive/refs/heads/main.zip"
    site.files[path] = pack("one")
    files = cache(site, tmp_path)
    wanted = files.wanted(Mod("Mod", "Mod", BRANCH, ""))
    write(tmp_path / "cache/b-main.zip", pack("one"))

    # The first run does not know which version the file has.
    assert not files.has(wanted)
    files.fetch(wanted)
    assert names(tmp_path) == ["b-main.zip"]
    assert cache(site, tmp_path).has(wanted)

    # Another program, such as gamma-launcher, can replace the file.
    write(tmp_path / "cache/b-main.zip", pack("other"))
    assert not files.has(wanted)
    files.fetch(wanted)

    site.files[path] = pack("two")
    assert not files.has(wanted)
    files.fetch(wanted)
    assert (tmp_path / "cache/b-main.zip").read_bytes() == pack("two")


def test_only_refusals_in_a_row_stop_the_requests(site: Site, tmp_path: Path) -> None:
    infos = [site.add(number, f"{number}.zip", DATA) for number in range(7)]
    site.faults = {f"/mods/m/addons/{number}": 404 if number % 2 else 403 for number in range(6)}
    files = cache(site, tmp_path)

    for number, info in enumerate(infos[:6]):
        with pytest.raises(WebError):
            files.wanted(mod(info, number))

    assert files.has(files.wanted(mod(infos[6], 6))) is False
