"""The vectors of every text the index has seen. A second build takes them from here."""

import hashlib
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path

import numpy as np


class AlreadyBuilding(Exception):
    """Another build holds the file."""


class Vectors:
    """A SQLite file with one vector for each text and model. Only one build can open it."""

    def __init__(self, path: Path, model: str) -> None:
        self._model = model
        self._db = sqlite3.connect(path, timeout=0)
        try:
            self._db.execute("PRAGMA locking_mode = EXCLUSIVE")
            self._db.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector)")
            self._db.execute("DELETE FROM vectors WHERE key = ''")
            self._db.commit()
        except sqlite3.OperationalError as problem:
            self._db.close()
            raise AlreadyBuilding from problem

    def close(self) -> None:
        self._db.close()

    def key(self, text: str) -> str:
        return hashlib.sha256(f"{self._model}\n{text}".encode()).hexdigest()

    def new(self, texts: Iterable[str]) -> list[str]:
        """The texts without a vector. Each one comes once and short ones come first."""
        known = {key for (key,) in self._db.execute("SELECT key FROM vectors")}
        return sorted(
            {text for text in texts if self.key(text) not in known},
            key=lambda text: (len(text), text),
        )

    def add(self, texts: Sequence[str], vectors: np.ndarray) -> None:
        rows = [(self.key(t), v.tobytes()) for t, v in zip(texts, vectors, strict=True)]
        self._db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?)", rows)
        self._db.commit()

    def of(self, texts: Sequence[str]) -> np.ndarray:
        """The vectors in the order of the texts."""
        found = dict(self._db.execute("SELECT key, vector FROM vectors"))
        return np.stack([np.frombuffer(found[self.key(text)], np.float32) for text in texts])

    def forget_all(self) -> None:
        self._db.execute("DELETE FROM vectors")
        self._db.commit()

    def keep_only(self, texts: Iterable[str]) -> None:
        """Deletes the vector of every other text."""
        kept = {self.key(text) for text in texts}
        gone = [(k,) for (k,) in self._db.execute("SELECT key FROM vectors") if k not in kept]
        self._db.executemany("DELETE FROM vectors WHERE key = ?", gone)
        self._db.commit()
        self._db.execute("VACUUM")
