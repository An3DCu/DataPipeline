"""The index stage. It builds the search index from clean.ads, the films and the photos."""

import contextlib
import hashlib
import shutil
from collections.abc import Callable, Sequence
from typing import Any, Protocol

import numpy as np

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.clean.merge import by_id
from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.search.index import AD, FILM, LAYOUT, PHOTO, IndexFolder, Item, Stamp
from datapipeline.search.vectors import AlreadyBuilding, Vectors

# A line shows the progress after this many texts. The finished ones are kept then too.
STEP = 5000
HEADER = f"{'kind':<11}{'entries':>9}{'newest':>8}"


class Embedder(Protocol):
    name: str

    def passages(self, texts: Sequence[str]) -> np.ndarray: ...


def ad_item(ad: dict[str, Any], days: dict[str, str]) -> Item:
    snippet = ad["snippet"] or ""
    return Item(
        id=ad["_id"],
        kind=AD,
        title=ad["title"],
        spoken=snippet,
        text=f"{ad['title']} {snippet}",
        newest=ad["newest_run"] is not None,
        company=ad["company"],
        place=ad["place"],
        country=ad["country"],
        source=ad["source"],
        url=ad["url"],
        last_seen=days.get(ad["last_run"]),
    )


def film_item(part: dict[str, Any]) -> Item:
    film = str(part["file"])
    return Item(FILM, part["title"], part["text"], part["text"], id=film, start=part["start"])


def photo_item(photo: dict[str, Any]) -> Item:
    title = photo["manifest"]["title"]
    return Item(PHOTO, title, "", title, id=str(photo["_id"]))


def media_stamp(store: RawStore) -> str:
    """One hash for the films and photos in the store. A new one changes it."""
    ids = sorted(str(one["_id"]) for one in [*store.film_parts(), *store.photos()])
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def stamp_of(store: RawStore, clean: CleanAds, model: str) -> Stamp:
    return Stamp(clean.stamp(), media_stamp(store), model, LAYOUT)


class Indexer:
    def __init__(
        self,
        store: RawStore,
        clean: CleanAds,
        folder: IndexFolder,
        model: Embedder,
        *,
        out: Callable[[str], None] = print,
    ) -> None:
        self.store = store
        self.clean = clean
        self.folder = folder
        self.model = model
        self.out = out

    def run(self, *, fresh: bool = False) -> bool:
        """True once the new index is in use. `fresh` embeds every text again."""
        problem = self.clean.problem()
        if problem:
            self.out(problem)
            return False
        self.folder.root.mkdir(parents=True, exist_ok=True)
        try:
            vectors = Vectors(self.folder.vectors, self.model.name)
        except AlreadyBuilding:
            self.out("Another run index is at work.")
            return False
        try:
            return self._build(vectors, fresh=fresh)
        except KeyboardInterrupt:
            stays = " The old search index stays in place." if self.folder.current() else ""
            self.out(f"The build was stopped by hand.{stays}")
            return False
        finally:
            vectors.close()

    def _build(self, vectors: Vectors, *, fresh: bool) -> bool:
        stamp = stamp_of(self.store, self.clean, self.model.name)
        items = self._items()
        texts = [item.text for item in items]
        if fresh:
            vectors.forget_all()
        self._embed(vectors, texts)
        folder = self.folder.write(items, vectors.of(texts))
        if self.clean.stamp() != stamp.clean_ads:
            shutil.rmtree(folder, ignore_errors=True)
            self.out("The clean ads changed during the build. Run datapipeline run index again.")
            return False
        self.folder.use(folder, stamp)
        # The new index is in use. The next build tidies up what a stop leaves here.
        with contextlib.suppress(KeyboardInterrupt):
            self.folder.tidy()
            vectors.keep_only(texts)
        self._summary(items)
        return True

    def _items(self) -> list[Item]:
        """The ads in the order of their ids. The films and photos follow."""
        days = self.store.run_days()
        ads = sorted(self.clean.ads.find(), key=lambda ad: by_id(ad["_id"]))
        films, photos = self.store.film_parts(), self.store.photos()
        self.out(
            f"Indexing {plural(len(ads), 'clean ad', 'clean ads')}, "
            f"{plural(len(films), 'film part', 'film parts')} "
            f"and {plural(len(photos), 'photo', 'photos')}."
        )
        return [
            *(ad_item(ad, days) for ad in ads),
            *(film_item(part) for part in films),
            *(photo_item(photo) for photo in photos),
        ]

    def _embed(self, vectors: Vectors, texts: Sequence[str]) -> None:
        new = vectors.new(texts)
        known = len(set(texts)) - len(new)
        verb = "is" if known == 1 else "are"
        texts_now = plural(len(new), "new text", "new texts")
        self.out(f"Embedding {texts_now}. {known:,} {verb} known already.")
        for start in range(0, len(new), STEP):
            part = new[start : start + STEP]
            vectors.add(part, self.model.passages(part))
            if len(part) == STEP:
                self.out(f"{start + STEP:,} of {len(new):,} texts are done.")

    def _summary(self, items: Sequence[Item]) -> None:
        ads = [item for item in items if item.kind == AD]
        self.out("")
        self.out(HEADER)
        self.out(f"{'ads':<11}{len(ads):>9,}{sum(item.newest for item in ads):>8,}")
        for name, kind in (("film parts", FILM), ("photos", PHOTO)):
            self.out(f"{name:<11}{sum(item.kind == kind for item in items):>9,}")
        self.out("")
        self.out("The search index is ready.")
