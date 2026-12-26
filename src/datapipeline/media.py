"""The media manifest and the fetch of every file it lists.

`scripts/get_media.py` runs the fetch. The stages read the manifest to know each file's source.
"""

import hashlib
import time
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from datapipeline.collect import plural, wait_before_retry
from datapipeline.config import SCRAPER_USER_AGENT

MANIFEST = Path("media") / "manifest.toml"
KINDS = ("image", "audio", "video", "model", "search")
FOLDERS = {
    "image": Path("media") / "images",
    "audio": Path("media") / "audio",
    "video": Path("media") / "video",
    "model": Path("models"),
    "search": Path("models"),
}
# The folder names the fetch prints.
SHOWN_FOLDERS = {
    "image": "media/images",
    "audio": "media/audio",
    "video": "media/video",
    "model": "models/",
    "search": "models/",
}

PACE_SECONDS = 5.0
TRIES = 5
TIMEOUT_SECONDS = 30
CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Entry:
    name: str
    kind: str
    title: str
    url: str
    page: str
    license: str
    author: str
    size: int
    sha1: str
    sha256: str

    def source(self) -> dict[str, str]:
        """The part of the entry a record keeps."""
        return {
            "url": self.url,
            "page": self.page,
            "title": self.title,
            "license": self.license,
            "author": self.author,
        }


def read_manifest(path: Path) -> list[Entry]:
    """Every entry in the manifest. They keep the manifest's order."""
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    return [Entry(**entry) for entry in data["file"]]


def hashes(path: Path) -> tuple[str, str]:
    """The sha1 and sha256 of a file on disk."""
    sha1, sha256 = hashlib.sha1(usedforsecurity=False), hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            sha1.update(chunk)
            sha256.update(chunk)
    return sha1.hexdigest(), sha256.hexdigest()


def in_place(path: Path, entry: Entry) -> bool:
    """True when the file is there with the size and both hashes the manifest lists."""
    if not path.is_file() or path.stat().st_size != entry.size:
        return False
    return hashes(path) == (entry.sha1, entry.sha256)


class Failed(Exception):
    """A file that couldn't be fetched. The message ends the file's line."""


def retry_after(response: Any) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None or not value.strip().isdigit():
        return None
    return float(value.strip())


class Fetcher:
    def __init__(
        self,
        root: Path,
        *,
        session: Any = None,
        out: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """root is the project folder. The files go into its media/ and models/ folders."""
        self.root = root
        self.session = session or requests.Session()
        self.out = out
        self.sleep = sleep
        self.requests_sent = 0

    def run(self, entries: Iterable[Entry], kinds: Iterable[str] = KINDS) -> int:
        """Fetches each listed file of the kinds asked for. Returns the exit code."""
        entries = list(entries)
        asked = [kind for kind in KINDS if kind in set(kinds)]
        total = failed = 0
        for kind in asked:
            group = [entry for entry in entries if entry.kind == kind]
            if not group:
                continue
            folder = self.root / FOLDERS[kind]
            folder.mkdir(parents=True, exist_ok=True)
            noun = plural(len(group), f"{kind} file", f"{kind} files")
            self.out(f"Fetching {noun} into {SHOWN_FOLDERS[kind]}.")
            width = max(len(entry.name) for entry in group) + 2
            for entry in group:
                total += 1
                try:
                    outcome = self.fetch(entry, folder / entry.name)
                except Failed as reason:
                    failed += 1
                    outcome = f"{reason}. Nothing was kept."
                self.out(f"{entry.name:<{width}}{outcome}")
        self.out(end_line(total, failed))
        return 1 if failed else 0

    def fetch(self, entry: Entry, path: Path) -> str:
        """Puts one file in place. Returns "fetched" or "already there"."""
        if in_place(path, entry):
            return "already there"
        partial = path.with_name(path.name + ".part")
        try:
            self._download(entry.url, partial)
            if partial.stat().st_size != entry.size or hashes(partial) != (
                entry.sha1,
                entry.sha256,
            ):
                raise Failed("didn't match its hashes")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
        return "fetched"

    def _download(self, url: str, partial: Path) -> None:
        """Writes one URL to disk. A 429, a 5xx or no answer gets five tries."""
        asked_wait: float | None = None
        for tries_made in range(TRIES):
            if tries_made:
                self.sleep(wait_before_retry(tries_made, asked_wait))
            elif self.requests_sent:
                self.sleep(PACE_SECONDS)
            self.requests_sent += 1
            try:
                with self.session.get(
                    url,
                    headers={"User-Agent": SCRAPER_USER_AGENT},
                    timeout=TIMEOUT_SECONDS,
                    stream=True,
                ) as response:
                    status = response.status_code
                    if status == 200:
                        with partial.open("wb") as handle:
                            for chunk in response.iter_content(CHUNK_BYTES):
                                handle.write(chunk)
                        return
                    if status != 429 and status < 500:
                        raise Failed(f"answered {status}")
                    asked_wait = retry_after(response)
            except requests.RequestException:
                asked_wait = None
        raise Failed("failed after five tries")


def end_line(total: int, failed: int) -> str:
    """The line after every file. It says how many are in place."""
    if not failed:
        return "The 1 file is in place." if total == 1 else f"All {total:,} files are in place."
    placed = plural(total - failed, "file is", "files are")
    them = "it" if failed == 1 else "them"
    return f"{placed} in place. {failed:,} failed. Run the script again to fetch {them}."
