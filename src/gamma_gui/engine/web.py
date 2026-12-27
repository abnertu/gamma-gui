"""Requests to the sites that have the files of GAMMA."""

import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from http.client import HTTPException, HTTPMessage, HTTPResponse
from importlib.metadata import version
from typing import IO
from urllib.request import Request

from gamma_gui.core.errors import AppError
from gamma_gui.engine.journal import Journal

_TIMEOUT = 30


class WebError(AppError):
    """A site gives no answer, or a wrong one."""


class RefusedError(WebError):
    """A site refuses the request, or it asks for proof that a person sends it."""

    def __init__(self, url: str, status: int, retry_after: str | None = None) -> None:
        super().__init__("the site refuses the app: {}", url)
        self.status = status
        # When the site wants the next request: a number of seconds or a date.
        self.retry_after = retry_after


class GoneError(WebError):
    """The site does not have the page or the file any more."""


class CancelledError(AppError):
    """The user stopped the work."""


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> Request | None:
        # Only the first address is in the definition. The rest of the way must stay encrypted too.
        if req.full_url.startswith("https:") and not newurl.startswith("https:"):
            raise WebError("the site leads to an unsafe address: {}", newurl)

        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass
class Client:
    """Send requests under the name of the app."""

    # Another address for the start of a URL. The checks use it to replace the sites.
    addresses: Mapping[str, str] = field(default_factory=dict)
    # The seconds before a second try. Each further try waits longer.
    patience: float = 1.0
    cancelled: threading.Event = field(default_factory=threading.Event)
    # Each part of the work has the client, so its steps come together here.
    journal: Journal = field(default_factory=Journal)

    def __post_init__(self) -> None:
        self._opener = urllib.request.build_opener(_Redirects)

    def check_cancelled(self) -> None:
        """Raise an error if the user stopped the work."""
        if self.cancelled.is_set():
            raise CancelledError("the work was stopped")

    def wait(self, seconds: float) -> None:
        """Pause, but not longer than until the user stops the work."""
        self.cancelled.wait(max(0, seconds))
        self.check_cancelled()

    def open(self, url: str, headers: Mapping[str, str] | None = None) -> HTTPResponse:
        """Start a request. The caller closes the answer."""
        self.check_cancelled()
        address = url

        for start, other in self.addresses.items():
            if url.startswith(start):
                address = other + url.removeprefix(start)

        names = {"User-Agent": f"gamma-gui/{version('gamma-gui')}", **(headers or {})}

        try:
            answer: HTTPResponse = self._opener.open(
                Request(address, headers=names),
                timeout=_TIMEOUT,
            )
        except urllib.error.HTTPError as error:
            with error:
                status = error.code
                retry_after = error.headers.get("Retry-After")

            if status in (403, 429):
                raise RefusedError(url, status, retry_after) from None

            if status in (404, 410):
                raise GoneError("the site does not have it any more: {}", url) from None

            raise _StatusError(url, status) from None
        except (OSError, HTTPException) as error:
            raise WebError("the site gives no answer: {}", url) from error

        return answer

    def read(self, url: str) -> str:
        """Return the text of a page."""
        try:
            with self.open(url) as answer:
                return answer.read().decode("utf-8", "replace")
        except (OSError, HTTPException) as error:
            raise WebError("the site gives no answer: {}", url) from error


class _StatusError(WebError):
    def __init__(self, url: str, status: int) -> None:
        super().__init__("the site gives no answer: {}", url)
        self.status = status


def status_of(error: WebError) -> int | None:
    """Return the HTTP status behind an error, if there is one."""
    return getattr(error, "status", None)


def now() -> float:
    """Return the time in seconds."""
    return time.time()
