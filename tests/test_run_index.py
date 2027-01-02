"""run index and search with stand-ins for MongoDB and the model. The index itself is on disk."""

import json

import pytest

from datapipeline import build_index
from datapipeline.build_index import Indexer
from datapipeline.search.find import find
from datapipeline.search.index import Index, IndexFolder
from datapipeline.search.vectors import Vectors
from datapipeline.show_search import Search
from test_search_index import Words

LINK = "https://example.org/{}"


def ad(number, title, newest="r0002", **fields):
    base = {"company": "Nordlicht Klinik", "place": "Hamburg", "country": "de", "snippet": ""}
    base |= {"source": "adzuna", "url": LINK.format(number), "last_run": newest or "r0001"}
    return {"_id": f"adzuna:{number}", "title": title, "newest_run": newest} | base | fields


class Store:
    def __init__(self):
        part = {"_id": "f1", "file": "film 1", "title": "Office Courtesy"}
        self.films = [part | {"text": "Pflege", "start": 200.9}]
        self.pictures = [{"_id": "p1", "manifest": {"title": "Pflege in the 1940s"}}]

    def run_days(self):
        return {"r0001": "2020-01-01", "r0002": "2020-02-01"}

    def film_parts(self):
        return self.films

    def photos(self):
        return self.pictures


class Clean:
    def __init__(self, *ads):
        self.found = list(ads)
        self.build = "first"
        self.words = None
        self.ads = self

    def find(self):
        return list(self.found)

    def problem(self):
        return self.words

    def stamp(self):
        return self.build


class Setup:
    """Both commands over the same stand-ins and one folder."""

    def __init__(self, root, *ads):
        self.store, self.clean, self.model = Store(), Clean(*ads), Words()
        self.folder = IndexFolder(root / "data" / "search")

    def index(self, **options):
        lines = []
        indexer = Indexer(self.store, self.clean, self.folder, self.model, out=lines.append)
        return indexer.run(**options), lines

    def search(self, words, **options):
        lines = []
        name = self.model.name
        parts = (self.store, self.clean, self.folder, name, lambda: self.model)
        return Search(*parts, out=lines.append).run(words, **options), lines


ADS = [
    ad(10, "Koch"),
    ad(9, "Pflege", snippet="Klinik"),
    ad(2, "Pflege", newest=None, place=None, country=None),
]


@pytest.fixture
def setup(tmp_path):
    return Setup(tmp_path, *ADS)


def test_what_run_index_prints(setup):
    assert setup.index() == (
        True,
        [
            "Indexing 3 clean ads, 1 film part and 1 photo.",
            "Embedding 5 new texts. 0 are known already.",
            "",
            "kind         entries  newest",
            "ads                3       2",
            "film parts         1",
            "photos             1",
            "",
            "The search index is ready.",
        ],
    )


def test_a_second_build_embeds_only_new_texts(setup):
    setup.index()
    setup.clean.found.append(ad(11, "Fahrer"))
    setup.model.read.clear()
    _, lines = setup.index()
    assert lines[1] == "Embedding 1 new text. 5 are known already."
    assert setup.model.read == ["Fahrer "]
    _, lines = setup.index(fresh=True)
    assert lines[1] == "Embedding 6 new texts. 0 are known already."


def test_the_vector_of_a_text_that_is_gone_goes_too(setup):
    setup.index()
    setup.clean.found.pop(0)
    setup.index()
    vectors = Vectors(setup.folder.vectors, setup.model.name)
    assert vectors.new(["Koch ", "Pflege Klinik"]) == ["Koch "]
    vectors.close()


def test_the_progress_lines(setup, monkeypatch):
    monkeypatch.setattr(build_index, "STEP", 2)
    _, lines = setup.index()
    assert lines[2:5] == ["2 of 5 texts are done.", "4 of 5 texts are done.", ""]


def stop_after(model, count):
    """The model stops as if by hand once it was asked `count` times."""
    passages, asked = model.passages, []

    def run(texts):
        asked.append(texts)
        if len(asked) > count:
            raise KeyboardInterrupt
        return passages(texts)

    model.passages = run


def test_a_stopped_build_keeps_the_finished_texts_and_the_old_index(setup, monkeypatch):
    monkeypatch.setattr(build_index, "STEP", 2)
    stop_after(setup.model, 1)
    done, lines = setup.index()
    assert (done, lines[-1]) == (False, "The build was stopped by hand.")
    assert setup.folder.current() is None
    del setup.model.passages
    assert setup.index()[1][1] == "Embedding 3 new texts. 2 are known already."

    old = setup.folder.current()
    setup.clean.found.append(ad(12, "Fahrer"))
    stop_after(setup.model, 0)
    done, lines = setup.index()
    line = "The build was stopped by hand. The old search index stays in place."
    assert (done, lines[-1]) == (False, line)
    assert setup.folder.current() == old


@pytest.mark.parametrize("step", ["tidy", "keep_only"])
def test_a_stop_after_the_new_index_took_over(setup, monkeypatch, step):
    setup.index()
    old = setup.folder.current()

    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr({"tidy": IndexFolder, "keep_only": Vectors}[step], step, stop)
    done, lines = setup.index()
    assert (done, lines[-1]) == (True, "The search index is ready.")
    assert setup.folder.current() != old
    monkeypatch.undo()
    assert setup.index()[0]
    assert len(list(setup.folder.root.glob("index-*"))) == 1


def test_two_builds_at_once(setup):
    setup.folder.root.mkdir(parents=True)
    other = Vectors(setup.folder.vectors, "words")
    assert setup.index() == (False, ["Another run index is at work."])
    other.close()
    assert setup.index()[0]


def test_run_clean_during_a_build(setup):
    setup.index()
    old = setup.folder.current()
    passages = setup.model.passages
    setup.clean.found.append(ad(12, "Fahrer"))

    def rebuild_meanwhile(texts):
        setup.clean.build = "second"
        return passages(texts)

    setup.model.passages = rebuild_meanwhile
    done, lines = setup.index()
    line = "The clean ads changed during the build. Run datapipeline run index again."
    assert (done, lines[-1]) == (False, line)
    assert setup.folder.current() == old
    assert len(list(setup.folder.root.glob("index-*"))) == 1


def test_run_index_needs_clean_ads(setup):
    setup.clean.words = "There are no clean ads yet. Run datapipeline run clean first."
    assert setup.index() == (False, [setup.clean.words])
    assert not setup.folder.root.exists()


def test_what_a_search_prints(setup):
    setup.index()
    done, lines = setup.search("Pflege")
    assert done
    assert lines == [
        "Job ads",
        " 1  Pflege",
        "    Nordlicht Klinik, Hamburg, de  Adzuna",
        "    https://example.org/9",
        " 2  Koch",
        "    Nordlicht Klinik, Hamburg, de  Adzuna",
        "    https://example.org/10",
        "",
        "Films and photos",
        " 1  Office Courtesy  film at 3:20",
        " 2  Pflege in the 1940s  photo",
        "",
        "Searched the 2 newest ads. --older adds 1 older one.",
    ]


def test_older_ads_show_when_they_were_last_seen(setup):
    setup.index()
    _, lines = setup.search("Pflege", older=True)
    # Without a place and a country only the company is left.
    assert lines[1:4] == [
        " 1  Pflege",
        "    Nordlicht Klinik  Adzuna  last seen 2020-01-01",
        "    https://example.org/2",
    ]
    assert lines[-1] == "Searched 3 ads. 2 of them are newest."


def test_an_ad_without_a_link_and_a_search_without_films(tmp_path):
    ads = [
        ad(1, "Koch", source="scan", url=None),
        ad(2, "Koch", source="document"),
        ad(3, "Koch", source="workingnomads"),
    ]
    setup = Setup(tmp_path, *ads)
    setup.index()
    assert setup.search("Koch")[1] == [
        "Job ads",
        " 1  Koch",
        "    Nordlicht Klinik, Hamburg, de  Scan",
        " 2  Koch",
        "    Nordlicht Klinik, Hamburg, de  Document",
        "    https://example.org/2",
        " 3  Koch",
        "    Nordlicht Klinik, Hamburg, de  Working Nomads",
        "    https://example.org/3",
        "",
        "Searched the 3 newest ads. --older adds 0 older ones.",
    ]


def test_a_search_without_words_or_index(setup):
    assert setup.search(" ") == (False, ["Type what to search for in quotes."])
    line = "There is no search index yet. Run datapipeline run index first."
    assert setup.search("Koch") == (False, [line])


def test_an_index_that_no_longer_fits_stops_the_search(setup):
    setup.index()
    part = {"_id": "f2", "file": "film 2", "title": "Two", "text": "Koch", "start": 0.0}
    setup.store.films.append(part)
    first = "Run datapipeline run index first."
    line = f"The search index is older than the films and photos. {first}"
    assert setup.search("Koch") == (False, [line])
    setup.clean.build = "second"
    line = f"The search index is older than the clean ads. {first}"
    assert setup.search("Koch") == (False, [line])
    setup.model.name = "another"
    line = f"The search index was built with another model. {first}"
    assert setup.search("Koch") == (False, [line])


def test_the_index_keeps_the_ids(setup):
    setup.index()
    index = Index(setup.folder.current()[0])
    found = find(index, setup.model, "Pflege", older=True)
    index.close()
    assert sorted(one["id"] for one in found.ads) == ["adzuna:10", "adzuna:2", "adzuna:9"]
    # A film's id names its file. All its parts share it.
    assert {one["kind"]: one["id"] for one in found.media} == {"film": "film 1", "photo": "p1"}


def test_an_index_from_before_the_ids_stops_the_search(setup):
    setup.index()
    pointer = setup.folder.root / "current.json"
    written = json.loads(pointer.read_text(encoding="utf-8"))
    del written["stamp"]["layout"]
    pointer.write_text(json.dumps(written), encoding="utf-8")
    line = "The search index was built by an older version. Run datapipeline run index first."
    assert setup.search("Koch") == (False, [line])
    assert setup.index()[0]
    assert setup.search("Koch")[0]
