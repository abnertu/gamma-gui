"""A small web server that plays ModDB and GitHub."""

import hashlib
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gamma_gui.engine.web import Client


class Site:
    """The files and faults of the server, and a log of the requests."""

    def __init__(self, port: int) -> None:
        self.address = f"http://127.0.0.1:{port}"
        self.log: list[str] = []
        self.agents: set[str | None] = set()
        # The path of a request, and the status that it gets in place of the content.
        self.faults: dict[str, int] = {}
        # The value of ``Retry-After`` in the answer 429, if it has one.
        self.retry_after: str | None = None
        self.pages: dict[str, bytes] = {}
        self.files: dict[str, bytes] = {}
        # Close the connection after this number of bytes, one time for each entry.
        self.cuts: list[int] = []
        self.ranges = True
        self.lengths = True

    def client(self) -> Client:
        """Return a client that finds this server under the names of the sites."""
        return Client({"https://www.moddb.com": self.address, "https://github.com": self.address}, patience=0)

    def add(self, number: int, name: str, data: bytes, *, listed: int | None = None) -> str:
        """Add a mod of ModDB and return the address of its info page."""
        md5 = hashlib.md5(data, usedforsecurity=False).hexdigest()
        rows = {"Filename": name, "Size": f"1kb ({len(data):,} bytes)", "MD5 Hash": md5}
        fields = "".join(
            f'<h5>{key}</h5>\n<span class="summary">\n {value} </span>' for key, value in rows.items()
        )
        link = f'<a class="x" href="/addons/start/{listed or number}" id="downloadmirrorstoggle">'
        self.pages[f"/mods/m/addons/{number}"] = f"<body>{fields}{link}</body>".encode()
        self.pages[f"/addons/start/{number}"] = f'<a href="/addons/mirror/{number}/1/abc">'.encode()
        self.files[f"/addons/mirror/{number}/1/abc"] = data

        return f"https://www.moddb.com/mods/m/addons/{number}"


@contextmanager
def serve() -> Iterator[Site]:
    """Run the server until the end of the block."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            site.log.append(self.path)
            site.agents.add(self.headers["User-Agent"])

            if self.path in site.faults:
                self._fail(site.faults[self.path])
            elif self.path in site.pages:
                self._send(200, site.pages[self.path], {})
            elif self.path in site.files:
                self._file(site.files[self.path])
            else:
                self.send_error(404)

        def _fail(self, status: int) -> None:
            self.send_response(status)

            if status == 429 and site.retry_after:
                self.send_header("Retry-After", site.retry_after)

            self.send_header("Content-Length", "0")
            self.end_headers()

        def _file(self, data: bytes) -> None:
            tag = f'"{hashlib.sha256(data).hexdigest()}"'

            if self.headers["If-None-Match"] == tag:
                self._send(304, b"", {})
                return

            start = int((self.headers["Range"] or "bytes=0-")[6:-1]) if site.ranges else 0

            if start >= len(data):
                self.send_error(416)
                return

            headers = {"ETag": tag}

            if start:
                headers["Content-Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"

            self._send(206 if start else 200, data[start:], headers)

        def _send(self, status: int, data: bytes, headers: dict[str, str]) -> None:
            self.send_response(status)

            for name, value in headers.items():
                self.send_header(name, value)

            if site.lengths:
                self.send_header("Content-Length", str(len(data)))

            self.end_headers()
            self.wfile.write(data[: site.cuts.pop(0)] if site.cuts and self.path in site.files else data)

        def log_message(self, *_: object) -> None:
            """Keep the output of the tests clean."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    site = Site(server.server_port)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()

    try:
        yield site
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
