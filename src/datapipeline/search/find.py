"""One search. Keywords and meaning rank the ads. The films and photos get their own ranking."""

from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from datapipeline.search.index import Index
from datapipeline.search.ranking import fuse

ADS_SHOWN = 10
MEDIA_SHOWN = 3


class Reader(Protocol):
    def query(self, words: str) -> np.ndarray: ...


@dataclass(frozen=True)
class Found:
    ads: list[dict[str, Any]]
    media: list[dict[str, Any]]


def find(index: Index, model: Reader, words: str, *, older: bool = False) -> Found:
    """The ads that fit best and the films and photos that fit at least as well.

    A film or photo has to be as close to the words as the last ad that meaning alone would show.
    """
    vector = model.query(words)
    near = index.nearest("ads", vector, older=older)
    ads = fuse([[number for number, _ in near], index.matching("ads", words, older=older)])
    close = index.nearest("media", vector, older=True)
    if near:
        farthest = near[:ADS_SHOWN][-1][1]
        close = [(number, distance) for number, distance in close if distance <= farthest]
    fitting = {number for number, _ in close}
    named = [n for n in index.matching("media", words, older=True) if n in fitting]
    media = fuse([[number for number, _ in close], named])
    return Found(
        [index.entry(number) for number in ads[:ADS_SHOWN]],
        [index.entry(number) for number in media[:MEDIA_SHOWN]],
    )
