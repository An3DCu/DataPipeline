"""The search in the terminal."""

from collections.abc import Callable
from typing import Any

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.build_index import stamp_of
from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.schema import SOURCE as ADZUNA
from datapipeline.search.find import Reader, find
from datapipeline.search.index import FILM, Index, IndexFolder, Stamp
from datapipeline.sources import documents, ocr, workingnomads

SOURCES = {
    ADZUNA: "Adzuna",
    workingnomads.SOURCE: "Working Nomads",
    documents.SOURCE: "Document",
    ocr.SOURCE: "Scan",
}
FIRST = "Run datapipeline run index first."
NO_INDEX = f"There is no search index yet. {FIRST}"
OLD_ADS = f"The search index is older than the clean ads. {FIRST}"


def stamp_problem(built: Stamp, now: Stamp) -> str | None:
    """The words when the index doesn't fit the stores any more."""
    if built.layout != now.layout:
        return f"The search index was built by an older version. {FIRST}"
    if built.model != now.model:
        return f"The search index was built with another model. {FIRST}"
    if built.clean_ads != now.clean_ads:
        return OLD_ADS
    if built.media != now.media:
        return f"The search index is older than the films and photos. {FIRST}"
    return None


def ad_lines(rank: int, ad: dict[str, Any]) -> list[str]:
    """The title, where the job is and the link. What an ad doesn't have is left out."""
    where = ", ".join(part for part in (ad["company"], ad["place"], ad["country"]) if part)
    seen = "" if ad["newest"] else f"  last seen {ad['last_seen']}"
    lines = [f"{rank:>2}  {ad['title']}", f"    {where}  {SOURCES[ad['source']]}{seen}"]
    if ad["url"]:
        lines.append(f"    {ad['url']}")
    return lines


def media_line(rank: int, one: dict[str, Any]) -> str:
    if one["kind"] != FILM:
        return f"{rank:>2}  {one['title']}  photo"
    minutes, seconds = divmod(int(one["start"]), 60)
    return f"{rank:>2}  {one['title']}  film at {minutes}:{seconds:02}"


class Search:
    def __init__(
        self,
        store: RawStore,
        clean: CleanAds,
        folder: IndexFolder,
        model_name: str,
        load: Callable[[], Reader],
        *,
        out: Callable[[str], None] = print,
    ) -> None:
        """`load` gives the model. It's only called when the index can be used."""
        self.store = store
        self.clean = clean
        self.folder = folder
        self.model_name = model_name
        self.load = load
        self.out = out

    def run(self, words: str, *, older: bool = False) -> bool:
        """False when there is nothing to search for or no index that fits the stores."""
        if not words.strip():
            self.out("Type what to search for in quotes.")
            return False
        current = self.folder.current()
        if current is None:
            self.out(NO_INDEX)
            return False
        folder, built = current
        problem = stamp_problem(built, stamp_of(self.store, self.clean, self.model_name))
        if problem:
            self.out(problem)
            return False
        index = Index(folder)
        try:
            self._show(index, words, older=older)
        finally:
            index.close()
        return True

    def _show(self, index: Index, words: str, *, older: bool) -> None:
        found = find(index, self.load(), words, older=older)
        self.out("Job ads")
        for rank, ad in enumerate(found.ads, 1):
            for line in ad_lines(rank, ad):
                self.out(line)
        self.out("")
        if found.media:
            self.out("Films and photos")
            for rank, one in enumerate(found.media, 1):
                self.out(media_line(rank, one))
            self.out("")
        every, newest = index.count(older=True), index.count(older=False)
        if older:
            self.out(f"Searched {every:,} ads. {newest:,} of them are newest.")
        else:
            adds = f"--older adds {plural(every - newest, 'older one', 'older ones')}."
            self.out(f"Searched the {plural(newest, 'newest ad', 'newest ads')}. {adds}")
