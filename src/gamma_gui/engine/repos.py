"""The git repositories of GAMMA, as bare copies in the cache folder.

The names of the folders and of the remote branch equal those of gamma-launcher 3.1 by Mord3rca
(GPL-3.0-only), so both programs can use one cache.
"""

import shutil
import subprocess
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from gamma_gui.core.errors import AppError
from gamma_gui.engine.definition import is_safe
from gamma_gui.engine.web import CancelledError

OWNER = "Grokitach"
DEFINITION = "Stalker_GAMMA"
SETUP = "gamma_setup"
LARGE = "gamma_large_files_v2"
GUNSLINGER = "teivaz_anomaly_gunslinger"
REPOS = (DEFINITION, SETUP, LARGE, GUNSLINGER)
_BRANCH = f"refs/remotes/{OWNER}/main"


class RepoError(AppError):
    """A repository of GAMMA cannot be read or updated."""


@dataclass(frozen=True)
class Blob:
    """One file of a commit."""

    sha: str
    size: int


@dataclass
class Repo:
    """One bare repository."""

    name: str
    cache: Path
    site: str = "https://github.com"
    cancelled: threading.Event = field(default_factory=threading.Event)

    @property
    def folder(self) -> Path:
        """The folder with the data of git."""
        return self.cache / f"{self.name}.git"

    def _is_there(self) -> bool:
        return (self.folder / "HEAD").is_file()

    def _command(self, *arguments: str) -> list[str]:
        return ["git", "-C", str(self.folder), *arguments]

    @staticmethod
    def _require_git() -> None:
        if shutil.which("git") is None:
            raise RepoError("the program is not installed: {}", "git")

    def _run(self, *arguments: str, given: bytes = b"") -> bytes:
        self._require_git()
        result = subprocess.run(self._command(*arguments), input=given, capture_output=True, check=False)

        if result.returncode != 0:
            raise RepoError("the copy of {} cannot be read", self.name)

        return result.stdout

    def fetch(self) -> None:
        """Load the present state of the main branch."""
        self._require_git()

        # An init that stopped leaves a folder without this file, and another init completes it.
        if not self._is_there():
            self.folder.mkdir(parents=True, exist_ok=True)
            self._run("init", "-q", "--bare")

        # The process gets no terminal, so git cannot wait for a password.
        command = self._command(
            "fetch", "-q", "--no-tags", f"{self.site}/{OWNER}/{self.name}", f"+refs/heads/main:{_BRANCH}"
        )

        with subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as process:
            while True:
                try:
                    status = process.wait(0.2)
                    break
                except subprocess.TimeoutExpired:
                    if self.cancelled.is_set():
                        process.terminate()
                        raise CancelledError("the work was stopped") from None

        if status != 0:
            raise RepoError("the update of {} failed. Check the network", self.name)

    def commit(self, name: str = _BRANCH) -> str | None:
        """Return the full number of a commit, or None if the copy does not have it."""
        self._require_git()

        if not self._is_there():
            return None

        try:
            return (
                self._run("rev-parse", "--verify", "-q", "--end-of-options", f"{name}^{{commit}}")
                .decode()
                .strip()
            )
        except RepoError:
            return None

    def keep(self, identity: str, commit: str) -> None:
        """Keep a commit for an install, also when the branch does not have it any more."""
        self._run("update-ref", self._kept_ref(identity), commit)

    def kept(self, identity: str) -> str | None:
        """Return the commit that ``keep`` got last for an install."""
        return self.commit(self._kept_ref(identity))

    @staticmethod
    def _kept_ref(identity: str) -> str:
        return f"refs/gamma-gui/{identity}"

    def files(self, commit: str, folder: str = "") -> dict[str, Blob]:
        """Return each file below a folder of a commit."""
        prefix = f"{folder}/" if folder else ""
        output = self._run("ls-tree", "-r", "-l", "-z", commit, *([prefix] if prefix else []))
        found = {}

        for line in output.decode("utf-8", "replace").split("\0"):
            if not line:
                continue

            data, path = line.split("\t", 1)
            mode, kind, sha, size = data.split()
            path = path.removeprefix(prefix)

            if path.startswith(".git"):
                continue

            if kind != "blob" or mode == "120000" or not is_safe(path):
                raise RepoError("{} holds an unsafe path: {}", self.name, path)

            found[path] = Blob(sha, int(size))

        return found

    def text(self, commit: str, path: str) -> str:
        """Return the content of a text file of a commit."""
        return self.read(commit, path).decode("utf-8", "replace")

    def read(self, commit: str, path: str) -> bytes:
        """Return the content of a file of a commit."""
        return self._run("cat-file", "blob", f"{commit}:{path}")

    def history(self, path: str) -> Iterator[bytes]:
        """Return each version of a file, the newest one first."""
        for commit in self._run("log", "--format=%H", _BRANCH, "--", path).decode().split():
            try:
                yield self.read(commit, path)
            except RepoError:
                # This commit deleted the file.
                continue

    def past_folders(self, folder: str) -> set[str]:
        """Return the names of all folders that any version had in a folder."""
        output = self._run("log", "--format=", "--name-only", "-z", _BRANCH, "--", folder)
        paths = output.decode("utf-8", "replace").replace("\n", "\0").split("\0")

        return {
            path.removeprefix(f"{folder}/").split("/")[0] for path in paths if path.startswith(f"{folder}/")
        }

    def known(self, shas: Iterable[str]) -> set[str]:
        """Return the contents that any version of the repository holds."""
        if not self._is_there():
            return set()

        lines = self._run("cat-file", "--batch-check", given="".join(f"{sha}\n" for sha in shas).encode())

        return {line.split()[0] for line in lines.decode().splitlines() if line.split()[1] == "blob"}

    def write(self, targets: Iterable[tuple[str, Path]]) -> None:
        """Write contents to files. One process does all of them, because there are thousands."""
        self._require_git()

        with subprocess.Popen(
            self._command("cat-file", "--batch"), stdin=subprocess.PIPE, stdout=subprocess.PIPE
        ) as process:
            assert process.stdin is not None
            assert process.stdout is not None

            for sha, path in targets:
                process.stdin.write(f"{sha}\n".encode())
                process.stdin.flush()
                header = process.stdout.readline().split()

                if len(header) != 3:
                    raise RepoError("the copy of {} cannot be read", self.name)

                left = int(header[2])

                with path.open("wb") as file:
                    while left:
                        block = process.stdout.read(min(left, 1 << 20))

                        if not block:
                            raise RepoError("the copy of {} cannot be read", self.name)

                        file.write(block)
                        left -= len(block)

                process.stdout.read(1)

            process.stdin.close()
