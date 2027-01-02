"""The search for the server. It keeps one index open and moves on to a new one by itself."""

from threading import Lock
from typing import Any, Protocol

import numpy as np

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.build_index import stamp_of
from datapipeline.raw.mongo import RawStore
from datapipeline.search.find import Found, find
from datapipeline.search.index import Index, IndexFolder
from datapipeline.show_search import NO_INDEX, OLD_ADS, stamp_problem
from datapipeline.web.ads import CREDIT, NotReady, ad_answer

MEDIA_SHOWN = ("id", "kind", "title", "start")


class Reader(Protocol):
    name: str

    def query(self, words: str) -> np.ndarray: ...


class Searcher:
    """One search runs at a time. The index's SQLite file can't be shared between threads."""

    def __init__(
        self, store: RawStore, clean: CleanAds, folder: IndexFolder, model: Reader
    ) -> None:
        self.store = store
        self.clean = clean
        self.folder = folder
        self.model = model
        self._lock = Lock()
        self._index: Index | None = None
        self._from = None

    def close(self) -> None:
        if self._index is not None:
            self._index.close()
        self._index = self._from = None

    def answer(self, words: str, *, older: bool) -> dict[str, Any]:
        found, newest, every = self._search(words, older=older)
        return {
            "words": words,
            "older": older,
            "searched": every if older else newest,
            "older_ads": every - newest,
            "credit": CREDIT,
            "ads": self._ads([one["id"] for one in found.ads]),
            "media": [{name: one[name] for name in MEDIA_SHOWN} for one in found.media],
        }

    def newest(self) -> int:
        """How many ads a search covers."""
        with self._lock:
            return self._current().count(older=False)

    def _search(self, words: str, *, older: bool) -> tuple[Found, int, int]:
        with self._lock:
            index = self._current()
            found = find(index, self.model, words, older=older)
            return found, index.count(older=False), index.count(older=True)

    def _current(self) -> Index:
        """The open index while it fits the stores. A newer one gets opened first."""
        while True:
            current = self.folder.current()
            if current is None:
                raise NotReady(NO_INDEX)
            folder, built = current
            problem = stamp_problem(built, stamp_of(self.store, self.clean, self.model.name))
            if problem:
                raise NotReady(problem)
            if self._index is not None and folder == self._from:
                return self._index
            self.close()
            try:
                self._index, self._from = Index(folder, one_thread=False), folder
            except Exception:
                # Another build can take over and delete this folder right before it's opened.
                if self.folder.current() == current:
                    raise

    def _ads(self, ids: list[str]) -> list[dict[str, Any]]:
        """The hits from clean.ads in the order of the search."""
        days = self.store.run_days()
        known = {ad["_id"]: ad for ad in self.clean.ads.find({"_id": {"$in": ids}})}
        if len(known) < len(ids):
            # run clean swapped the ads after the search.
            raise NotReady(OLD_ADS)
        return [ad_answer(known[ad_id], days) for ad_id in ids]
