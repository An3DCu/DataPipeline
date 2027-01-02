"""The search index on disk. Chroma holds the vectors and a SQLite file holds the keywords.

Every build gets a folder of its own under data/search. current.json names the one in use. A
build that stops early never becomes the current one.
"""

import json
import os
import re
import shutil
import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import numpy as np

from datapipeline.search.ranking import DEPTH

AD, FILM, PHOTO = "ad", "film", "photo"
# Chroma's own setting for how many entries it looks at. Its default misses some close ones.
EF_SEARCH = 1000
BATCH = 5000
WORD = re.compile(r"[\w+#]+")
# An index with another number was built by an older version. Number 1 kept no ids.
LAYOUT = 2


@dataclass(frozen=True)
class Item:
    """One entry of the index. `text` is what the model reads.

    `spoken` holds what the keywords search next to the title. A search never shows it. `id`
    names the clean ad. For a film or a photo it names the file's record in the raw store.
    """

    id: str = field(kw_only=True)
    kind: str
    title: str
    spoken: str
    text: str
    newest: bool = True
    company: str | None = None
    place: str | None = None
    country: str | None = None
    source: str | None = None
    url: str | None = None
    last_seen: str | None = None
    start: float | None = None


@dataclass(frozen=True)
class Stamp:
    """What an index was built from. A search compares it with the stores."""

    clean_ads: str
    media: str
    model: str
    layout: int = 1


SHOWN = [one.name for one in fields(Item) if one.name not in ("spoken", "text")]


def _chroma(folder: Path) -> Any:
    """Chroma inside Python. It starts no server and it never gets a text."""
    import chromadb

    settings = chromadb.Settings(anonymized_telemetry=False)
    return chromadb.PersistentClient(path=str(folder), settings=settings)


def _group(kind: str) -> str:
    return "ads" if kind == AD else "media"


class Index:
    """An index that's open for searching. An entry's number is its place among the items."""

    def __init__(self, folder: Path, *, one_thread: bool = True) -> None:
        """Without `one_thread` the caller makes sure that only one thread uses it at a time."""
        self._client = _chroma(folder / "vectors")
        self._groups = {
            name: self._client.get_collection(name, embedding_function=None)
            for name in ("ads", "media")
        }
        self._db = sqlite3.connect(
            f"file:{folder / 'keywords.db'}?mode=ro", uri=True, check_same_thread=one_thread
        )

    def close(self) -> None:
        self._client.close()
        self._db.close()

    def count(self, *, older: bool) -> int:
        """The ads a search covers."""
        query = "SELECT count(*) FROM entries WHERE kind = ? AND (newest OR ?)"
        return self._db.execute(query, (AD, older)).fetchone()[0]

    def nearest(self, group: str, vector: np.ndarray, *, older: bool) -> list[tuple[int, float]]:
        """The closest entries with their distance. On equal distances the lower number wins."""
        collection = self._groups[group]
        most = min(DEPTH, collection.count())
        if not most:
            return []
        found = collection.query(
            query_embeddings=[vector],
            n_results=most,
            where=None if older else {"newest": True},
            include=["distances"],
        )
        pairs = zip(found["ids"][0], found["distances"][0], strict=True)
        return sorted(
            ((int(key), round(distance, 6)) for key, distance in pairs),
            key=lambda pair: (pair[1], pair[0]),
        )

    def matching(self, group: str, words: str, *, older: bool) -> list[int]:
        """The entries that hold every word. The best match comes first."""
        asked = " ".join(f'"{word}"' for word in WORD.findall(words))
        if not asked:
            return []
        query = """
            SELECT words.rowid FROM words JOIN entries ON entries.number = words.rowid
            WHERE words MATCH ? AND (entries.kind = 'ad') = ? AND (entries.newest OR ?)
            ORDER BY bm25(words), words.rowid LIMIT ?
        """
        found = self._db.execute(query, (asked, group == "ads", older, DEPTH))
        return [number for (number,) in found]

    def entry(self, number: int) -> dict[str, Any]:
        columns = ", ".join(SHOWN)
        query = f"SELECT {columns} FROM entries WHERE number = ?"  # noqa: S608
        return dict(zip(SHOWN, self._db.execute(query, (number,)).fetchone(), strict=True))


class IndexFolder:
    """data/search with the index in use and the vectors that builds share."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.vectors = root / "vectors.db"
        self._current = root / "current.json"

    def current(self) -> tuple[Path, Stamp] | None:
        """The folder in use and what it was built from. None without a finished build."""
        try:
            found = json.loads(self._current.read_text(encoding="utf-8"))
            folder, stamp = self.root / found["folder"], Stamp(**found["stamp"])
        except OSError, ValueError, KeyError, TypeError:
            return None
        return (folder, stamp) if folder.is_dir() else None

    def write(self, items: Sequence[Item], vectors: np.ndarray) -> Path:
        """Fills a new folder. Nothing uses it until `use` names it."""
        folder = self.root / f"index-{uuid.uuid4().hex[:8]}"
        folder.mkdir(parents=True)
        try:
            _write_keywords(folder / "keywords.db", items)
            _write_vectors(folder / "vectors", items, vectors)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return folder

    def use(self, folder: Path, stamp: Stamp) -> None:
        """Makes a folder the current one. `tidy` deletes the others."""
        text = json.dumps({"folder": folder.name, "stamp": dict(vars(stamp))}, indent=2)
        new = self._current.with_suffix(".new")
        new.write_text(text, encoding="utf-8")
        os.replace(new, self._current)

    def tidy(self) -> None:
        """Deletes the folders nobody uses. One that a search still holds goes next time."""
        used = self.current()
        for folder in self.root.glob("index-*"):
            if used is None or folder != used[0]:
                shutil.rmtree(folder, ignore_errors=True)


def _write_keywords(path: Path, items: Sequence[Item]) -> None:
    db = sqlite3.connect(path)
    try:
        db.execute(f"CREATE TABLE entries (number INTEGER PRIMARY KEY, {', '.join(SHOWN)})")
        # The words are stored without the text. + and # stay so that C, C++ and C# differ.
        db.execute(
            "CREATE VIRTUAL TABLE words USING fts5(title, spoken, content='', "
            "tokenize=\"unicode61 remove_diacritics 2 tokenchars '+#'\")"
        )
        marks = ", ".join("?" * (len(SHOWN) + 1))
        shown = [(number, *(getattr(i, name) for name in SHOWN)) for number, i in enumerate(items)]
        db.executemany(f"INSERT INTO entries VALUES ({marks})", shown)  # noqa: S608
        said = [(number, item.title, item.spoken) for number, item in enumerate(items)]
        db.executemany("INSERT INTO words (rowid, title, spoken) VALUES (?, ?, ?)", said)
        db.commit()
    finally:
        db.close()


def _write_vectors(folder: Path, items: Sequence[Item], vectors: np.ndarray) -> None:
    client = _chroma(folder)
    try:
        space = {"hnsw": {"space": "cosine", "ef_search": EF_SEARCH}}
        for name in ("ads", "media"):
            group = client.create_collection(name, embedding_function=None, configuration=space)
            numbers = [n for n, item in enumerate(items) if _group(item.kind) == name]
            for start in range(0, len(numbers), BATCH):
                part = numbers[start : start + BATCH]
                group.add(
                    ids=[str(number) for number in part],
                    embeddings=vectors[part],
                    metadatas=[{"newest": items[number].newest} for number in part],
                )
    finally:
        client.close()
