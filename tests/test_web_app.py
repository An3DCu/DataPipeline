"""The routes on hand-built ads. Stand-ins replace both databases. The index is on disk."""

import re
import time
from datetime import UTC, datetime
from threading import Thread

import pymysql
import pytest
from fastapi.testclient import TestClient
from pymongo.errors import AutoReconnect, ServerSelectionTimeoutError

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.config import mongo_settings, mysql_settings
from datapipeline.raw.mongo import RawStore, connect
from datapipeline.search.find import find
from datapipeline.tables import mysql
from datapipeline.web import search
from datapipeline.web.ads import AdReader, Moved, NoAd, NotReady
from datapipeline.web.app import create_app
from datapipeline.web.search import Searcher
from datapipeline.web.views import Views
from test_run_index import Setup

HOME = "http://127.0.0.1:8000"
FIRST = "Run datapipeline run index first."


def clean_ad(number, title, newest="r0002", **fields):
    """A document of clean.ads with every field."""
    base = {
        "title": title,
        "company": "Nordlicht Klinik",
        "place": "Hamburg",
        "region": "Hamburg",
        "country": "de",
        "category": "healthcare-nursing-jobs",
        "pay_min": 42000.5,
        "pay_max": 48000.0,
        "currency": "EUR",
        "pay_period": "year",
        "pay_is_estimate": False,
        "is_remote": None,
        "contract_time": "full_time",
        "contract_type": None,
        "posted_at": datetime(2020, 1, 15, 8, 30, 5, 123000, tzinfo=UTC),
        "lat": 53.5,
        "lon": 10.0,
        "snippet": "Die Klinik sucht",
        "url": f"https://example.org/{number}",
        "source": "adzuna",
        "first_run": "r0001",
        "last_run": newest or "r0001",
        "newest_run": newest,
        "copies": 1,
        "skills": [],
    }
    return {"_id": f"adzuna:{number}"} | base | fields


class Market:
    def countries(self):
        return {"countries": []}

    def categories(self, country):
        return {"country": country}


class Ads:
    """Answers with the id or raises what the test asks for."""

    problem = None

    def answer(self, ad_id):
        if self.problem:
            raise self.problem
        return {"id": ad_id}


class Api:
    def __init__(self, root):
        ads = [clean_ad(10, "Koch"), clean_ad(9, "Pflege"), clean_ad(2, "Pflege", newest=None)]
        self.setup = Setup(root, *ads)
        clean = self.setup.clean
        everything = clean.find

        def find(query=None):
            wanted = query["_id"]["$in"] if query else None
            return [ad for ad in everything() if wanted is None or ad["_id"] in wanted]

        clean.find = find
        self.setup.index()
        setup = self.setup
        self.searcher = Searcher(setup.store, setup.clean, setup.folder, setup.model)
        self.ads = Ads()
        views = Views(setup.store, setup.clean, frozenset())
        self.app = create_app(self.searcher, Market(), self.ads, views)
        self.client = TestClient(self.app, base_url=HOME, raise_server_exceptions=False)

    def get(self, path, **options):
        answer = self.client.get(path, follow_redirects=False, **options)
        return answer.status_code, answer.json()


@pytest.fixture
def api(tmp_path):
    api = Api(tmp_path)
    yield api
    api.searcher.close()


def test_what_a_search_answers(api):
    status, answer = api.get("/api/search?words=Pflege")
    assert status == 200
    first, second = answer.pop("ads")
    assert answer == {
        "words": "Pflege",
        "older": False,
        "searched": 2,
        "older_ads": 1,
        "credit": {"name": "The Adzuna API", "url": "https://www.adzuna.co.uk/"},
        "media": [
            {"id": "film 1", "kind": "film", "title": "Office Courtesy", "start": 200.9},
            {"id": "p1", "kind": "photo", "title": "Pflege in the 1940s", "start": None},
        ],
    }
    assert first == {
        "id": "adzuna:9",
        "title": "Pflege",
        "company": "Nordlicht Klinik",
        "place": "Hamburg",
        "region": "Hamburg",
        "country": "de",
        "category": "healthcare-nursing-jobs",
        "pay_min": 42000.5,
        "pay_max": 48000.0,
        "currency": "EUR",
        "pay_period": "year",
        "pay_is_estimate": False,
        "is_remote": None,
        "contract_time": "full_time",
        "contract_type": None,
        "posted_at": "2020-01-15T08:30:05Z",
        "snippet": "Die Klinik sucht",
        "source": "adzuna",
        "url": "https://example.org/9",
        "newest": True,
        # The stand-in's second run ended on this day.
        "last_seen": "2020-02-01",
    }
    assert second["id"] == "adzuna:10"


@pytest.mark.parametrize("value", ["true", "1", "yes", "on"])
def test_older_ads_join_when_they_are_asked_for(api, value):
    status, answer = api.get(f"/api/search?words=Pflege&older={value}")
    assert (status, answer["older"]) == (200, True)
    assert (answer["searched"], answer["older_ads"]) == (3, 1)
    old = answer["ads"][0]
    assert (old["id"], old["newest"], old["last_seen"]) == ("adzuna:2", False, "2020-01-01")


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_older_can_be_turned_off(api, value):
    assert api.get(f"/api/search?words=Pflege&older={value}")[1]["searched"] == 2


def test_another_word_for_older_is_refused(api):
    assert api.get("/api/search?words=Pflege&older=maybe")[0] == 422


@pytest.mark.parametrize("query", ["", "?words=", "?words=%20%20", "?older=true"])
def test_a_search_needs_words(api, query):
    assert api.get(f"/api/search{query}") == (400, {"detail": "Type what to search for."})


def test_a_search_takes_200_characters(api):
    assert api.get("/api/search?words=" + "a" * 200)[0] == 200
    line = "A search takes 200 characters at most."
    assert api.get("/api/search?words=" + "a" * 201) == (400, {"detail": line})


def test_a_new_index_is_used_without_a_restart(api):
    assert api.get("/api/search?words=Fahrer")[1]["searched"] == 2
    api.setup.clean.found.append(clean_ad(11, "Fahrer"))
    api.setup.clean.build = "second"
    line = {"detail": f"The search index is older than the clean ads. {FIRST}"}
    assert api.get("/api/search?words=Fahrer") == (503, line)
    assert api.setup.index()[0]
    status, answer = api.get("/api/search?words=Fahrer")
    assert (status, answer["searched"], answer["ads"][0]["id"]) == (200, 3, "adzuna:11")


def test_an_index_that_is_gone_between_two_looks(api, monkeypatch):
    """The folder named first was deleted by another build. The next look finds the new one."""
    folder = api.setup.folder
    real = folder.current()
    looks = [(folder.root / "index-gone", real[1])]
    monkeypatch.setattr(folder, "current", lambda: looks.pop() if looks else real)
    assert api.get("/api/search?words=Pflege")[0] == 200


def test_an_index_that_cant_be_opened_is_an_error(api, monkeypatch):
    folder = api.setup.folder
    gone = (folder.root / "index-gone", folder.current()[1])
    monkeypatch.setattr(folder, "current", lambda: gone)
    assert api.client.get("/api/search?words=Pflege").status_code == 500


def test_a_search_without_an_index(api):
    (api.setup.folder.root / "current.json").unlink()
    line = {"detail": f"There is no search index yet. {FIRST}"}
    assert api.get("/api/search?words=Koch") == (503, line)


def test_ads_that_went_away_during_a_search(api):
    """clean.ads was swapped after the index was checked."""
    del api.setup.clean.found[0]
    line = {"detail": f"The search index is older than the clean ads. {FIRST}"}
    assert api.get("/api/search?words=Koch") == (503, line)


def test_searches_at_the_same_time_get_the_same_answer(api):
    one = api.get("/api/search?words=Pflege")
    found = []
    ask = [Thread(target=lambda: found.append(api.get("/api/search?words=Pflege"))) for _ in "1234"]
    for thread in ask:
        thread.start()
    for thread in ask:
        thread.join()
    assert found == [one] * 4


def test_one_search_runs_at_a_time(api, monkeypatch):
    inside, most = [], []

    def slow(*args, **options):
        inside.append(1)
        most.append(len(inside))
        time.sleep(0.05)
        inside.pop()
        return find(*args, **options)

    monkeypatch.setattr(search, "find", slow)
    ask = [Thread(target=api.get, args=("/api/search?words=Koch",)) for _ in "1234"]
    for thread in ask:
        thread.start()
    for thread in ask:
        thread.join()
    assert most == [1, 1, 1, 1]


def test_only_the_eight_countries_have_numbers(api):
    assert api.get("/api/market") == (200, {"countries": []})
    assert api.get("/api/market/de") == (200, {"country": "de"})
    assert api.get("/api/market/xx") == (404, {"detail": "There is no country xx here."})


def test_an_id_that_moved_leads_to_the_other_ad(api):
    assert api.get("/api/ads/adzuna:5") == (200, {"id": "adzuna:5"})
    api.ads.problem = Moved("adzuna:1")
    answer = api.client.get("/api/ads/adzuna:5", follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (307, "/api/ads/adzuna:1")


def test_an_id_without_an_ad(api):
    api.ads.problem = NoAd("There is no ad adzuna:99.")
    assert api.get("/api/ads/adzuna:99") == (404, {"detail": "There is no ad adzuna:99."})


@pytest.mark.parametrize(
    ("problem", "line"),
    [
        (ServerSelectionTimeoutError("secret"), "MongoDB isn't answering."),
        (AutoReconnect("secret"), "MongoDB isn't answering."),
        (pymysql.OperationalError(2003, "secret"), "MySQL isn't answering."),
        (pymysql.OperationalError(2013, "secret"), "MySQL isn't answering."),
        (NotReady("There are no clean ads yet."), "There are no clean ads yet."),
    ],
)
def test_a_store_that_is_down_gives_a_503(api, problem, line):
    api.ads.problem = problem
    assert api.get("/api/ads/adzuna:5") == (503, {"detail": line})


@pytest.mark.parametrize("down", ["MongoDB", "MySQL"])
def test_a_closed_port_counts_as_down(api, down):
    # Nothing listens on port 1. The MongoDB client gives up after its 3 second wait.
    wrong = {"MONGO_APP_PASSWORD": "x", "MONGO_PORT": "1"}
    wrong |= {"MYSQL_APP_PASSWORD": "x", "MYSQL_PORT": "1"}
    clean = CleanAds(connect(mongo_settings(wrong))) if down == "MongoDB" else api.setup.clean
    store = RawStore(connect(mongo_settings(wrong)))
    reader = AdReader(store, clean, lambda: mysql.connect(mysql_settings(wrong)))
    views = Views(store, clean, frozenset())
    client = TestClient(create_app(api.searcher, Market(), reader, views), base_url=HOME)
    answer = client.get("/api/ads/adzuna:5")
    assert (answer.status_code, answer.json()) == (503, {"detail": f"{down} isn't answering."})


@pytest.mark.parametrize("problem", [pymysql.OperationalError(1205, "secret"), KeyError("secret")])
def test_any_other_error_tells_nothing(api, problem):
    api.ads.problem = problem
    answer = api.client.get("/api/ads/adzuna:5")
    assert (answer.status_code, "secret" in answer.text) == (500, False)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:8000", "localhost:9000", "LOCALHOST"])
def test_this_computers_names_are_answered(api, host):
    assert api.get("/api/market", headers={"host": host})[0] == 200


@pytest.mark.parametrize(
    "host", ["example.org", "127.0.0.1.example.org", "localhost.example.org:8000", "", "[::1]"]
)
def test_another_host_name_is_refused(api, host):
    line = "This server only answers to 127.0.0.1 and localhost."
    for path in ("/api/market", "/api/ads/adzuna:5", "/openapi.json", "/nothing"):
        assert api.get(path, headers={"host": host}) == (400, {"detail": line})
    answer = api.client.get("/", headers={"host": host})
    assert answer.headers["content-security-policy"].startswith("default-src 'none'")


def test_no_other_site_gets_leave_to_read_an_answer(api):
    answer = api.client.get("/api/market", headers={"origin": "https://example.org"})
    assert answer.status_code == 200
    assert not [name for name in answer.headers if name.startswith("access-control")]


def test_the_api_is_described_without_a_page_from_another_site(api):
    status, described = api.get("/openapi.json")
    assert status == 200
    assert sorted(described["paths"]) == [
        "/api/ads/{ad_id}",
        "/api/market",
        "/api/market/{country}",
        "/api/search",
    ]
    for path in ("/docs", "/redoc"):
        answer = api.client.get(path)
        assert answer.status_code == 404
        assert not re.search("<script", answer.text)
