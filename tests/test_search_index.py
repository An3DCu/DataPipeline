"""The index on disk with made-up ads. A stand-in model turns shared words into closeness."""

import hashlib
import re
import socket
import sqlite3

import numpy as np
import pytest

from datapipeline.search.find import find
from datapipeline.search.index import AD, FILM, PHOTO, Index, IndexFolder, Item, Stamp
from datapipeline.search.vectors import AlreadyBuilding, Vectors

STAMP = Stamp("one rebuild", "some films", "a model")


class Words:
    """Gives each word a direction of its own. Texts with the same words get the same vector."""

    name = "words"

    def __init__(self):
        self.read = []

    def passages(self, texts):
        self.read.extend(texts)
        return np.stack([self.query(text) for text in texts])

    def query(self, words):
        vector = np.zeros(384, np.float32)
        for word in re.findall(r"\w+", words.casefold()):
            place = int(hashlib.sha256(word.encode()).hexdigest(), 16) % 384
            vector[place] += 1
        return vector / (np.linalg.norm(vector) or 1)


def job(title, snippet="", **fields):
    known = {"company": "Nordlicht Klinik", "place": "Hamburg", "country": "de"}
    known |= {"source": "adzuna", "url": "https://example.org/1", "last_seen": "2020-01-01"}
    known |= {"id": "adzuna:1"}
    return Item(AD, title, snippet, f"{title} {snippet}", **known | fields)


def film(title, spoken, start=0.0):
    return Item(FILM, title, spoken, spoken, id="film 1", start=start)


def photo(title):
    return Item(PHOTO, title, "", title, id="photo 1")


@pytest.fixture
def opened(tmp_path):
    """Builds an index from items and opens it. Every index is closed at the end."""
    indexes = []

    def build(*items):
        folder = IndexFolder(tmp_path)
        folder.use(folder.write(items, Words().passages([item.text for item in items])), STAMP)
        indexes.append(Index(folder.current()[0]))
        return indexes[-1]

    yield build
    for index in indexes:
        index.close()


def titles(found):
    return [one["title"] for one in found]


def test_the_closest_ad_comes_first(opened):
    index = opened(job("Koch"), job("Pflegekraft", "Klinik"), job("Pflegekraft"))
    near = index.nearest("ads", Words().query("Pflegekraft"), older=False)
    assert [number for number, _ in near] == [2, 1, 0]
    assert near[0][1] == 0


def test_equal_distances_go_by_number(opened):
    index = opened(*[job("Koch")] * 30)
    near = index.nearest("ads", Words().query("Koch"), older=False)
    assert [number for number, _ in near] == list(range(30))


def test_older_ads_need_to_be_asked_for(opened):
    index = opened(job("Koch", newest=False), job("Koch"), job("Koch", newest=False))
    query = Words().query("Koch")
    assert [number for number, _ in index.nearest("ads", query, older=False)] == [1]
    assert len(index.nearest("ads", query, older=True)) == 3
    assert index.matching("ads", "Koch", older=False) == [1]
    assert index.matching("ads", "Koch", older=True) == [0, 1, 2]
    assert (index.count(older=False), index.count(older=True)) == (1, 3)


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ("entwickler", [0, 1, 2]),
        ("C++ entwickler", [0]),
        ("c#", [1]),
        ("C", [2]),
        ("muller", [3]),
        ("MÜLLER", [3]),
        ("entwickler müller", []),
        ('"entwickler" OR müller', []),
        ("...", []),
        ("", []),
    ],
)
def test_keywords_need_every_word(opened, words, expected):
    index = opened(
        job("Entwickler", "C++"), job("Entwickler", "C#"), job("Entwickler", "C"), job("Müller")
    )
    assert sorted(index.matching("ads", words, older=False)) == expected


def test_films_and_photos_are_a_group_of_their_own(opened):
    index = opened(job("Office"), film("Office Etiquette", "good morning"), photo("Office"))
    assert index.matching("ads", "office", older=False) == [0]
    assert sorted(index.matching("media", "office", older=False)) == [1, 2]
    near = index.nearest("media", Words().query("good morning"), older=False)
    assert near[0][0] == 1


def test_an_entry_keeps_what_a_search_shows_and_no_text(opened, tmp_path):
    index = opened(job("Koch", "Ein geheimer Satz", place=None, url=None))
    assert index.entry(0) == {
        "id": "adzuna:1",
        "kind": "ad",
        "title": "Koch",
        "newest": 1,
        "company": "Nordlicht Klinik",
        "place": None,
        "country": "de",
        "source": "adzuna",
        "url": None,
        "last_seen": "2020-01-01",
        "start": None,
    }
    index.close()
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert files
    assert not any(b"geheimer Satz" in path.read_bytes() for path in files)


def test_keywords_lift_an_ad_that_meaning_ranks_lower(opened):
    filler = "eins zwei drei vier fünf sechs sieben acht"
    index = opened(
        job("Koch", "SAP", url="no Bern"),
        job("Koch", "Bern", url="no SAP"),
        job("Koch", f"{filler} SAP Bern", url="every word"),
    )
    words = "SAP Bern Koch"
    near = [number for number, _ in index.nearest("ads", Words().query(words), older=False)]
    assert near == [0, 1, 2]
    assert index.matching("ads", words, older=False) == [2]
    assert find(index, Words(), words).ads[0]["url"] == "every word"


def test_a_search_shows_ten_ads_and_three_films_or_photos(opened):
    index = opened(*[job("Koch")] * 12, *[photo("Koch")] * 5)
    found = find(index, Words(), "Koch")
    assert (len(found.ads), len(found.media)) == (10, 3)


def test_a_film_shows_only_when_it_fits_as_well_as_the_tenth_ad(opened):
    close = [job("Koch")] * 9
    films = film("One", "Koch Kantine"), film("Two", "Koch Kantine Hotel Restaurant")
    farther = [job("Fahrer")] * 3
    index = opened(*close, job("Koch", "Kantine Hotel"), *farther, *films, photo("Forklift"))
    found = find(index, Words(), "Koch")
    assert titles(found.media) == ["One"]


def test_with_few_ads_the_last_one_sets_the_limit(opened):
    index = opened(job("Koch", "Kantine"), film("One", "Koch"), film("Two", "Gabelstapler"))
    assert titles(find(index, Words(), "Koch").media) == ["One"]


def test_an_index_without_ads_or_films_can_be_searched(opened):
    assert titles(find(opened(film("One", "Koch")), Words(), "Koch").media) == ["One"]
    assert find(opened(job("Koch")), Words(), "Koch").media == []


def test_the_new_index_takes_over_and_the_old_one_goes(tmp_path):
    folder = IndexFolder(tmp_path)
    assert folder.current() is None
    vectors = Words().passages(["Koch "])
    first = folder.write([job("Koch")], vectors)
    assert folder.current() is None
    folder.use(first, STAMP)
    second = folder.write([job("Koch")], vectors)
    assert folder.current() == (first, STAMP)
    folder.use(second, Stamp("another", "some films", "a model"))
    folder.tidy()
    assert folder.current() == (second, Stamp("another", "some films", "a model"))
    assert not first.exists()


@pytest.mark.parametrize("text", ["", "{", "[]", '{"folder": "gone"}'])
def test_a_broken_pointer_counts_as_no_index(tmp_path, text):
    (tmp_path / "current.json").write_text(text, encoding="utf-8")
    assert IndexFolder(tmp_path).current() is None


def test_an_index_that_cant_be_written_leaves_nothing_behind(tmp_path):
    folder = IndexFolder(tmp_path)
    with pytest.raises(IndexError):
        folder.write([job("Koch"), job("Koch")], Words().passages(["Koch"]))
    assert list(tmp_path.iterdir()) == []


def test_known_texts_need_no_new_vector(tmp_path):
    vectors = Vectors(tmp_path / "vectors.db", "a model")
    assert vectors.new(["bb", "a", "bb"]) == ["a", "bb"]
    vectors.add(["a", "bb"], Words().passages(["a", "bb"]))
    assert vectors.new(["ccc", "bb"]) == ["ccc"]
    assert (vectors.of(["bb", "a"]) == Words().passages(["bb", "a"])).all()
    vectors.close()
    again = Vectors(tmp_path / "vectors.db", "a model")
    assert again.new(["a"]) == []
    again.close()
    other = Vectors(tmp_path / "vectors.db", "another model")
    assert other.new(["a"]) == ["a"]
    other.close()


def test_vectors_of_other_texts_can_go(tmp_path):
    vectors = Vectors(tmp_path / "vectors.db", "a model")
    vectors.add(["a", "b"], Words().passages(["a", "b"]))
    vectors.keep_only(["b"])
    assert vectors.new(["a", "b"]) == ["a"]
    vectors.forget_all()
    assert vectors.new(["b"]) == ["b"]
    vectors.close()


def test_two_builds_never_share_the_vectors(tmp_path):
    first = Vectors(tmp_path / "vectors.db", "a model")
    first.add(["a"], Words().passages(["a"]))
    with pytest.raises(AlreadyBuilding):
        Vectors(tmp_path / "vectors.db", "a model")
    first.close()
    Vectors(tmp_path / "vectors.db", "a model").close()


def test_a_build_and_a_search_open_no_port_and_no_connection(opened, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("The search touched the network.")

    for name in ("connect", "connect_ex", "bind", "listen", "sendto"):
        monkeypatch.setattr(socket.socket, name, refuse)
    index = opened(job("Koch"), film("One", "Koch"))
    assert titles(find(index, Words(), "Koch").ads) == ["Koch"]


def test_the_keyword_file_opens_for_reading_only(opened):
    index = opened(job("Koch"))
    with pytest.raises(sqlite3.OperationalError):
        index._db.execute("DELETE FROM entries")
