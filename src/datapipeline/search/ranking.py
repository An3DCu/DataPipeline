"""Reciprocal rank fusion. It joins several rankings of the same entries into one."""

from collections import defaultdict
from collections.abc import Iterable, Sequence

K = 60
# Only this many entries of each ranking count.
DEPTH = 100


def fuse(rankings: Iterable[Sequence[int]], k: int = K, depth: int = DEPTH) -> list[int]:
    """The best entry comes first.

    An entry gets 1 / (k + its rank) from each ranking that holds it. On equal points the entry
    with the lower number comes first.
    """
    points = defaultdict(float)
    for ranking in rankings:
        for rank, entry in enumerate(ranking[:depth], 1):
            points[entry] += 1 / (k + rank)
    return sorted(points, key=lambda entry: (-round(points[entry], 12), entry))
