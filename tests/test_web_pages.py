"""The pages on hand-built ads. A small stand-in answers what the pages ask MongoDB."""

import hashlib
import io
import re
from html import unescape

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from PIL import ImageFont

from datapipeline.config import COUNTRIES
from datapipeline.web.ads import Moved, NoAd, NotReady
from datapipeline.web.app import create_app
from datapipeline.web.search import Searcher
from datapipeline.web.views import Views, adzuna_home, covered, sample_hashes
from test_run_index import Setup
from test_web_app import HOME, clean_ad
from test_web_stations import copy, seen, step

FILM, PHOTO = ObjectId("0" * 23 + "1"), ObjectId("0" * 23 + "2")
FRAMES = [ObjectId(f"{number:024}") for number in (10, 11, 12)]
NASTY = "<script>alert(1)</script>"
HASH = hashlib.sha256(b"a sample").hexdigest()


def matches(one, query):
    """Equal values, $in and the two limits that the pages use."""
    for name, wanted in query.items():
        value = one.get(name)
        if not isinstance(wanted, dict):
            good = value == wanted
        else:
            checks = {"$in": lambda w, v: v in w, "$gte": lambda w, v: v >= w}
            checks |= {"$lte": lambda w, v: v <= w, "$lt": lambda w, v: v < w}
            good = all(checks[how](limit, value) for how, limit in wanted.items())
        if not good:
            return False
    return True


class Rows:
    def __init__(self, *rows):
        self.rows = list(rows)

    def find(self, query=None, only=None):
        return [one for one in self.rows if matches(one, query or {})]

    def find_one(self, query, only=None, sort=None):
        found = self.find(query)
        if sort:
            ((name, way),) = sort
            found.sort(key=lambda one: one[name], reverse=way < 0)
        return found[0] if found else None


def manifest(title, author, license, page):
    return {"title": title, "author": author, "license": license, "page": page}


def site(root, *ads, samples=()):
    """A server over the ads with one film, its three frames and one photo."""
    setup = Setup(root, *ads)
    clean = Rows(*ads)
    clean.ads = clean
    clean.problem, clean.stamp = setup.clean.problem, setup.clean.stamp
    store = setup.store
    store.films = [{"_id": "f1", "file": FILM, "title": "Office Courtesy", "text": "Koch"}]
    store.films[0] |= {"start": 210.5, "end": 245.0}
    store.pictures = [{"_id": PHOTO, "manifest": {"title": "Koch in the 1940s"}}]
    film = manifest("Office Courtesy", "Encyclopaedia Britannica Films", "PD", "https://e.org/f")
    photo = manifest("Koch in the 1940s", "Marjory Collins", "CC0", "javascript:alert(1)")
    small = {"bytes": b"small copy", "format": "webp"}
    store.files = Rows(
        {"_id": FILM, "source": "video", "manifest": film},
        {"_id": PHOTO, "source": "image", "manifest": photo, "thumbnail": small},
    )
    store.transcripts = Rows(*store.films)
    times = zip(FRAMES, (180.0, 211.0, 241.0), strict=True)
    store.frames = Rows(
        *(
            {"_id": key, "file": FILM, "at": at, "bytes": b"frame", "format": "webp"}
            for key, at in times
        )
    )
    trails = ({"_id": key, "trail": {"sightings": [{"page_sha256": HASH}]}} for key in samples)
    store.ads = Rows(*trails)
    setup.index()
    return setup, clean


class Site:
    def __init__(self, root, *ads, samples=()):
        self.setup, clean = site(root, *ads, samples=samples)
        store = self.setup.store
        self.searcher = Searcher(store, clean, self.setup.folder, self.setup.model)
        self.market, self.ads = MarketStandIn(), AdsStandIn()
        views = Views(store, clean, frozenset([HASH]))
        app = create_app(self.searcher, self.market, self.ads, views)
        self.client = TestClient(app, base_url=HOME, raise_server_exceptions=False)

    def get(self, path, status=200):
        answer = self.client.get(path, follow_redirects=False)
        assert answer.status_code == status, answer.text
        return answer.text


def group(**fields):
    base = {"newest": 0, "all": 0, "paid": 0, "currency": "EUR", "skills": []}
    return base | {"lower": None, "middle": None, "upper": None} | fields


class MarketStandIn:
    no_country = 2

    def countries(self):
        pay = {"lower": 41000.4, "middle": 52000, "upper": 64500, "paid": 310}
        skills = [{"skill": "SAP", "ads": 120}, {"skill": "C++", "ads": 20}]
        de = group(country="de", newest=2900, all=4000, skills=skills, **pay)
        rest = [group(country=code) for code in ("at", "nl", "gb", "fr", "pl", "it", "us")]
        return {"countries": [de, *rest], "no_country": self.no_country}

    def categories(self, country):
        pay = {"lower": 40000, "middle": 60000, "upper": 70000, "paid": 90}
        found = [group(category="it-jobs", on_adzuna=22300, **pay)]
        found.append(group(category="legal-jobs", on_adzuna=1900))
        found.append(group(category="travel-jobs", on_adzuna=None))
        return {"country": country, "categories": found if country == "de" else found[2:]}


class AdsStandIn:
    answer_or_problem = None

    def answer(self, ad_id):
        if isinstance(self.answer_or_problem, Exception):
            raise self.answer_or_problem
        return self.answer_or_problem


def text(page):
    """What a reader sees. Tags are gone and every gap is one space."""
    body = re.sub(r"<(title|script)[^>]*>.*?</\1>", " ", page, flags=re.S)
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", body)).split())


@pytest.fixture
def pages(tmp_path):
    ads = [
        clean_ad(10, "Koch", copies=3, url="https://www.adzuna.de/details/10?utm=x&se=y"),
        clean_ad(11, "Koch", pay_is_estimate=True, country="gb", url="https://www.adzuna.co.uk/1"),
        clean_ad(12, "Koch", newest=None),
        clean_ad(13, "Koch", source="scan", url=None),
        clean_ad(14, "Koch", source="document", url=None),
        clean_ad(15, "Koch", source="workingnomads", url="https://www.workingnomads.com/jobs/k"),
        clean_ad(16, "Koch", company=NASTY, snippet=f"{NASTY} & more", url="javascript:alert(1)"),
    ]
    found = Site(tmp_path, *ads, samples=["adzuna:13"])
    yield found
    found.searcher.close()


def hits(page):
    return re.findall(r"<li[^>]*>\s*<svg class=\"mini\".*?</li>", page, flags=re.S)


def test_the_first_page(pages):
    seen_text = text(pages.get("/"))
    assert "Search 6 job ads from eight countries." in seen_text
    assert "Try nurse or Koch or développeur ." in seen_text
    assert "The job ads, the counts and the pay come from The Adzuna API" in seen_text
    assert pages.get("/?words=%20") == pages.get("/")


def test_a_hit_shows_the_ad_and_leads_to_its_page(pages):
    page = pages.get("/?words=Koch")
    first = hits(page)[0]
    assert '<a href="/ads/adzuna:10">Koch</a>' in first
    assert text(first) == (
        "Koch Nordlicht Klinik, Hamburg, Germany 42,000 to 48,000 EUR a year "
        "Die Klinik sucht Adzuna Open at Adzuna"
    )
    # Adzuna's own site for the country gets the label. The ad's link stays as it was sent.
    assert '<a class="adzuna" href="https://www.adzuna.de/">Adzuna</a>' in first
    assert 'href="https://www.adzuna.de/details/10?utm=x&amp;se=y"' in first
    assert "Searched the 6 newest ads. 1 older one is left out." in text(page)
    assert 'value="Koch"' in page


def test_an_ad_with_copies_has_the_branch(pages):
    first, second, *_ = hits(pages.get("/?words=Koch"))
    assert ('class="branch"' in first, 'class="branch"' in second) == (True, False)


def test_an_estimate_carries_the_mark_that_the_terms_ask_for(pages):
    first, second, *_ = hits(pages.get("/?words=Koch"))
    assert "Jobsworth" not in first
    links = re.findall(r'<a href="([^"]+)" title="([^"]+)"', second)
    asked = "https://www.adzuna.co.uk/jobs/salary-predictor.html"
    assert links == [(asked, "Salary estimate powered by Adzuna Jobsworth")] * 2
    assert '<svg width="20" height="20"' in second
    assert ">Adzuna Jobsworth</a>" in second


def test_the_label_is_as_big_as_the_terms_ask_for(pages):
    """The word itself has to measure 116 by 23 pixels or more."""
    sheet = pages.client.get("/static/page.css").text
    rule = re.search(r"\.adzuna \{(.*?)\}", sheet, flags=re.S)[1]
    size = int(re.search(r"font-size: (\d+)px", rule)[1])
    weight = int(re.search(r"font-weight: (\d+)", rule)[1])
    # Ten times the size keeps Pillow's rounding small.
    file = io.BytesIO(pages.client.get("/static/Overpass.ttf").content)
    font = ImageFont.truetype(file, size * 10)
    font.set_variation_by_axes([weight])
    left, top, right, bottom = font.getbbox("Adzuna")
    # Edge drew it 3% narrower than Pillow does.
    assert (right - left) * 0.97 >= 1160
    assert bottom - top >= 230
    assert "transform" not in rule


def test_an_older_ad_says_when_it_was_last_seen(pages):
    assert "Last seen" not in text(pages.get("/?words=Koch"))
    page = pages.get("/?words=Koch&older=on")
    (old,) = [one for one in hits(page) if "/ads/adzuna:12" in one]
    assert old.startswith('<li class="older">')
    assert "48,000 EUR a year . Last seen on 1 January 2020." in text(old)
    assert "Searched 7 ads. 1 of them is an older one." in text(page)
    assert "checked" in page


def test_the_other_sources(pages):
    by_id = {re.search(r"/ads/(\S+?)\"", one)[1]: one for one in hits(pages.get("/?words=Koch"))}
    assert text(by_id["adzuna:13"]).endswith("Made-up sample")
    # This document isn't one of the samples.
    assert text(by_id["adzuna:14"]).endswith("Document")
    board = by_id["adzuna:15"]
    assert text(board).endswith("Open at Working Nomads")
    assert all('class="adzuna"' not in by_id[f"adzuna:{n}"] for n in (13, 14, 15))


def test_data_shows_as_text_and_only_https_becomes_a_link(pages):
    page = pages.get("/?words=Koch")
    assert NASTY not in page
    assert f"{NASTY} & more" in text(page)
    assert "javascript:" not in page


def test_films_and_photos(pages):
    page = pages.get("/?words=Koch")
    part = page[page.index("Films and photos") :]
    assert "Office Courtesy Film at 3:30 Encyclopaedia Britannica Films. Public domain." in text(
        part
    )
    assert "See it at the Internet Archive" in text(part)
    assert "Koch in the 1940s Photo Marjory Collins. CC0." in text(part)
    # The first frame inside the part is the second one.
    found = re.findall(r'<img src="([^"]+)"', part)
    assert sorted(found) == [f"/pictures/frames/{FRAMES[1]}", f"/pictures/photos/{PHOTO}"]


def test_a_part_without_a_frame_shows_the_one_before_it(pages):
    views_store = pages.setup.store
    views_store.transcripts.rows[0]["end"] = 210.9
    page = pages.get("/?words=Koch")
    assert f"/pictures/frames/{FRAMES[0]}" in page


def test_a_film_without_a_frame_has_no_picture(pages):
    pages.setup.store.frames.rows.clear()
    part = pages.get("/?words=Koch").split("Films and photos")[1]
    assert "Office Courtesy" in part
    assert re.findall(r'<img src="([^"]+)"', part) == [f"/pictures/photos/{PHOTO}"]


def test_only_frames_and_small_copies_get_an_address(pages):
    answer = pages.client.get(f"/pictures/frames/{FRAMES[0]}")
    assert (answer.content, answer.headers["content-type"]) == (b"frame", "image/webp")
    assert pages.client.get(f"/pictures/photos/{PHOTO}").content == b"small copy"
    # The film's own record has no small copy.
    wrong = (f"photos/{FILM}", f"originals/{PHOTO}", "photos/x", f"frames/{PHOTO}", "frames/%00")
    for path in wrong:
        assert "There is no such picture." in pages.get(f"/pictures/{path}", 404)


def test_the_words_of_a_search_show_as_text(pages):
    page = pages.get('/?words="><script>alert(1)</script>')
    assert NASTY not in page
    assert 'value="&#34;&gt;&lt;script&gt;' in page


def test_too_many_words(pages):
    page = pages.get("/?words=" + "a" * 201, 400)
    assert "A search takes 200 characters at most." in text(page)


def ad_page(**fields):
    ad = clean_ad(1, "Koch") | fields
    answer = {name: value for name, value in ad.items() if name != "_id"}
    answer |= {"id": "adzuna:1", "newest": True, "last_seen": "2020-02-01"}
    answer |= {"posted_at": "2020-01-15T08:30:05Z", "skills": ["SAP", "SQL"]}
    answer["copies"] = [
        copy(1, seen("r0001", 3)),
        copy(2, seen("r0001", 3), merged_by="same_place"),
    ]
    return answer


def test_the_page_of_an_ad(pages):
    pages.ads.answer_or_problem = ad_page(title=f"Koch {NASTY}", is_remote=True)
    page = pages.get("/ads/adzuna:1")
    assert NASTY not in page
    assert (
        "Healthcare and nursing. Remote. Full time. Posted on 15 January 2020. "
        "Names the skills SAP and SQL."
    ) in text(page)
    assert "How this ad came to be Two raw ads became one clean ad." in text(page)
    line = re.findall(r'<li class="([^"]+)">', page)
    assert line == ["main", "copy branch starts last", "join", "end"]
    assert page.count('class="bend"') == 1


def test_hostile_values_in_a_trail_show_as_text(pages):
    """Every value in this ad and its trail tries to run a script."""
    ad = ad_page(title=NASTY, company=NASTY, place=NASTY, currency=NASTY, snippet=NASTY)
    ad["skills"] = [NASTY]
    changed = {"title": NASTY, "place": NASTY, "company": NASTY, "currency": NASTY}
    looks = [seen("r0001", 3, file=NASTY), seen("r0002", 4, changed=changed)]
    dirty = step("title_tidy", "title", NASTY, f"{NASTY} after")
    taken = step("fill_gap", "place", None, NASTY, NASTY)
    unknown = step(NASTY, "title", "a", "b")
    other = copy(NASTY, seen("r0001", 3, file=NASTY), steps=[unknown], merged_by="same_place")
    ad["copies"] = [copy(1, *looks, steps=[dirty, unknown, taken]), other]
    pages.ads.answer_or_problem = ad
    page = pages.get("/ads/adzuna:1")
    assert NASTY not in page
    assert text(page).count(NASTY) > 15
    assert f"42,000 to 48,000 {NASTY} a year" in text(page)
    assert f"“{NASTY}” became “{NASTY} after”." in text(page)
    assert f"The place had been {NASTY}." in text(page)


def test_an_id_that_moved_and_one_that_is_gone(pages):
    pages.ads.answer_or_problem = Moved("adzuna:1")
    answer = pages.client.get("/ads/adzuna:2", follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (307, "/ads/adzuna:1")
    pages.ads.answer_or_problem = NoAd(f"There is no ad {NASTY}.")
    page = pages.get("/ads/x%20%C4%87", 404)
    assert NASTY not in page
    assert f"Not found There is no ad {NASTY}." in text(page)


def test_the_market(pages):
    page = pages.get("/market")
    rows = [text(one) for one in re.findall(r"<tr>.*?</tr>", page, flags=re.S)]
    assert rows[1] == "Germany 2,900 4,000 310 41,000 52,000 64,500 EUR"
    assert rows[2] == "Austria 0 0 0 - - - EUR"
    # 120 and 20 of 4,000 ads are 30 and 5 in 1,000.
    assert rows[10:] == ["SAP 30 - - - - - - -", "C++ 5 - - - - - - -"]
    assert '<td class="h9">30</td><td class="h0">-</td>' in page
    assert '<a href="/market/de">Germany</a>' in page
    assert "A sweep takes 10 pages of IT jobs and 2 of each other category." in text(page)
    assert "2 ads name no single country. They aren't in the table." in text(page)
    pages.market.no_country = 1
    assert "1 ad names no single country. It isn't in the table." in text(pages.get("/market"))
    pages.market.no_country = 0
    assert "no single country" not in pages.get("/market")


def test_one_country(pages):
    page = pages.get("/market/de")
    seen_text = text(page)
    assert "Germany 2,900 newest ads and 4,000 in all. Pay a year in EUR" in seen_text
    assert 'data-lower="40,000" data-middle="60,000" data-upper="70,000" data-paid="90"' in page
    # The scale runs from 40,000 to 70,000. The middle sits at two thirds.
    assert '<rect x="0.0%" y="12" width="100.0%"' in page
    assert '<circle cx="66.67%"' in page
    assert "The pay is hidden in these categories. Legal Travel" in seen_text
    assert "IT 90 40,000 60,000 70,000" in seen_text
    assert "Ads that name the skill. Older ones count. SAP 120 C++ 20" in seen_text
    assert seen_text.index("IT 22,300") < seen_text.index("Legal 1,900")


def test_a_country_without_numbers(pages):
    seen_text = text(pages.get("/market/nl"))
    assert "The Netherlands 0 newest ads and 0 in all." in seen_text
    assert "Pay is hidden in every category." in seen_text
    assert "Top skills" not in seen_text
    assert "Ads on Adzuna" not in seen_text


def test_pages_that_arent_there(pages):
    assert "Not found There is no country xx here." in text(pages.get("/market/xx", 404))
    assert "Not found There is no page at /nothing." in text(pages.get("/nothing", 404))
    assert pages.client.get("/api/nothing").json() == {"detail": "Not Found"}
    assert "There is no page at /apis." in text(pages.get("/apis", 404))
    sent = pages.client.post("/market")
    assert (sent.status_code, "There is no page" in sent.text) == (405, False)


def test_something_that_isnt_ready(pages):
    pages.ads.answer_or_problem = NotReady("There are no clean ads yet.")
    assert "Not ready yet There are no clean ads yet." in text(pages.get("/ads/adzuna:1", 503))
    (pages.setup.folder.root / "current.json").unlink()
    line = "Not ready yet There is no search index yet. Run datapipeline run index first."
    assert line in text(pages.get("/", 503))
    assert line in text(pages.get("/?words=Koch", 503))


def test_any_other_error_tells_nothing(pages):
    pages.ads.answer_or_problem = KeyError("secret")
    page = pages.get("/ads/adzuna:1", 500)
    assert "Something went wrong The terminal has the details." in text(page)
    assert "secret" not in page
    assert pages.client.get("/api/ads/adzuna:1").text == "Internal Server Error"
    for path in ("/ads/adzuna:1", "/api/ads/adzuna:1"):
        answer = pages.client.get(path)
        assert answer.headers["content-security-policy"].startswith("default-src 'none'")


def test_a_page_loads_nothing_from_another_site(pages):
    pages.ads.answer_or_problem = ad_page()
    for path in ("/", "/?words=Koch", "/ads/adzuna:1", "/market", "/market/de", "/nothing"):
        answer = pages.client.get(path)
        loaded = re.findall(r'<(?:link|script|img)[^>]+(?:href|src)="([^"]+)"', answer.text)
        assert loaded
        assert all(address.startswith(("/static/", "/pictures/")) for address in loaded)
        rules = answer.headers["content-security-policy"]
        assert rules.startswith("default-src 'none'; style-src 'self'; script-src 'self'")
        assert "unsafe" not in rules
        assert "style=" not in answer.text
        for address in loaded:
            assert pages.client.get(address).status_code == 200
    sheet = pages.client.get("/static/page.css").text
    assert re.findall(r"url\(([^)]+)\)", sheet) == ["Overpass.ttf"]
    assert "http" not in sheet
    assert "http" not in pages.client.get("/static/page.js").text


def test_the_pages_have_a_light_and_a_dark_version(pages):
    light, dark = pages.client.get("/static/page.css").text.split(
        "@media (prefers-color-scheme: dark)"
    )
    names = set(re.findall(r"(--\w+):", light))
    # The sign keeps its color.
    assert set(re.findall(r"(--\w+):", dark)) == names - {"--sign"}
    for shade in range(1, 10):
        assert f".h{shade} {{" in light
        assert f".h{shade} {{" in dark


def test_a_wide_window_gets_two_columns(pages):
    pages.ads.answer_or_problem = ad_page()
    halves = {"/ads/adzuna:1": ("<h1>", "trail"), "/market": ("Lower quarter", "Skills in the")}
    halves["/market/de"] = ("Pay a year", "Top skills")
    for path, (left, right) in halves.items():
        inside = pages.get(path).split('<div class="halves">')[1]
        one, two = re.findall(r"<section.*?</section>", inside, flags=re.S)
        assert (left in one, right in two) == (True, True)
    sheet = pages.client.get("/static/page.css").text
    wide = sheet.split("@media (min-width: 1300px) {")[1]
    both = r"\.halves, \.hits \{[^}]*grid-template-columns: repeat\(2,"
    assert re.search(both, wide)
    # The hits stand in the order of the search. The browser fills each row first.
    assert "grid-auto-flow" not in wide
    # The ad stands still beside its trail. In a low window it scrolls along.
    assert '<section class="stays">' in pages.get("/ads/adzuna:1")
    tall = sheet.split("@media (min-width: 1300px) and (min-height: 760px) {")[1].split("\n}\n")[0]
    assert re.search(r"\.stays \{[^}]*position: sticky;", tall)
    assert sheet.count("sticky") == 1


def test_a_page_without_a_second_half_has_one_section(pages):
    """An empty half would leave the right side of a wide window blank."""
    assert pages.get("/market/nl").count("<section") == 1
    pages.market.countries = lambda: {
        "countries": [group(country=code) for code in COUNTRIES],
        "no_country": 0,
    }
    assert pages.get("/market").count("<section") == 1
    sheet = pages.client.get("/static/page.css").text
    assert re.search(r"section:only-child \{\s*grid-column: 1 / -1;", sheet)


def test_the_pages_stay_out_of_the_apis_description(pages):
    assert all(
        path.startswith("/api") for path in pages.client.get("/openapi.json").json()["paths"]
    )


@pytest.mark.parametrize(
    ("url", "home"),
    [
        ("https://www.adzuna.at/land/ad/1?se=x", "https://www.adzuna.at/"),
        ("https://www.adzuna.com/details/1", "https://www.adzuna.com/"),
        ("https://example.org/adzuna", "https://www.adzuna.co.uk/"),
        (None, "https://www.adzuna.co.uk/"),
    ],
)
def test_the_label_leads_to_adzunas_site_for_the_country(url, home):
    assert adzuna_home(url) == home


def test_the_samples_are_known_by_their_hash(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"a sample")
    (tmp_path / "folder").mkdir()
    assert sample_hashes([tmp_path, tmp_path / "missing"]) == frozenset([HASH])


def test_what_a_search_covered():
    def told(searched, older_ads, older):
        return covered({"searched": searched, "older_ads": older_ads, "older": older})

    assert (
        told(22763, 21181, False)
        == "Searched the 22,763 newest ads. 21,181 older ones are left out."
    )
    assert told(43944, 21181, True) == "Searched 43,944 ads. 21,181 of them are older ones."
    assert told(1, 0, False) == "Searched the 1 newest ad. 0 older ones are left out."
