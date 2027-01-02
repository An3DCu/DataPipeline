"""What the pages ask MongoDB. Everything in the store is hand-built."""

import pytest
from bson import ObjectId

from datapipeline.web.views import Views
from test_web_app import clean_ad

pytestmark = pytest.mark.stores

HASH = "0" * 64


@pytest.fixture
def views(store, clean_ads):
    return Views(store, clean_ads, frozenset([HASH]))


def media(kind, key, start=None):
    return {"id": str(key), "kind": kind, "title": "Koch", "start": start}


def answer(*ads, found=()):
    counts = {"older": False, "searched": 2, "older_ads": 0}
    return counts | {"ads": list(ads), "media": list(found)}


def hit(number, **fields):
    ad = clean_ad(number, "Koch", **fields)
    return ad | {"id": ad["_id"], "newest": True, "last_seen": "2020-02-01"}


def test_the_copies_and_the_samples_of_the_hits(views, store, clean_ads):
    clean_ads.ads.insert_many([clean_ad(1, "Koch", copies=2), clean_ad(2, "Koch")])
    store.ads.insert_many(
        {"_id": f"adzuna:{number}", "trail": {"sightings": [{"page_sha256": sha}]}}
        for number, sha in ((1, HASH), (2, HASH), (3, "another"))
    )
    found = views.search(answer(hit(1), hit(2, source="scan"), hit(3, source="document")))["ads"]
    assert [one["merged"] for one in found] == [True, False, False]
    # The first one is Adzuna's. Only a document or a scan can be a sample.
    assert [one["sample"] for one in found] == [False, True, False]


def test_the_frame_and_the_small_copy(views, store):
    about = {"author": "Coronet", "license": "PD", "page": "https://e.org/film", "title": "Koch"}
    film = store.files.insert_one({"source": "video", "manifest": about}).inserted_id
    other = store.files.insert_one({"source": "video", "manifest": about}).inserted_id
    store.transcripts.insert_many(
        [{"file": film, "start": 60.5, "end": 120.0}, {"file": film, "start": 121.0, "end": 125.0}]
    )
    store.transcripts.insert_one({"file": other, "start": 121.0, "end": 200.0})
    frames = {
        at: store.frames.insert_one(
            {"file": film, "at": at, "bytes": str(at).encode(), "format": "webp"}
        ).inserted_id
        for at in (120.0, 90.0, 60.0, 30.0, 150.0)
    }
    found = views.search(answer(found=[media("film", film, 60.5), media("film", film, 121.0)]))
    first, second = (one["picture"].rsplit("/", 1)[1] for one in found["media"])
    # 60.0 is before the first part. 90.0 and 120.0 are inside. The second part has none.
    assert (first, second) == (str(frames[90.0]), str(frames[120.0]))
    assert views.picture("frames", first) == (b"90.0", "image/webp")

    small = {"bytes": b"small", "format": "webp"}
    photo = store.files.insert_one(
        {"source": "image", "manifest": about, "thumbnail": small, "original": ObjectId()}
    ).inserted_id
    (shown,) = views.search(answer(found=[media("photo", photo)]))["media"]
    assert shown["picture"] == f"/pictures/photos/{photo}"
    assert views.picture("photos", str(photo)) == (b"small", "image/webp")


def test_what_has_no_picture(views, store):
    unreadable = store.files.insert_one({"source": "image", "unreadable": True}).inserted_id
    small = {"bytes": b"private", "format": "webp"}
    scan = store.files.insert_one({"source": "scan", "thumbnail": small}).inserted_id
    for kind, key in (("photos", unreadable), ("photos", scan), ("frames", scan), ("photos", "x")):
        assert views.picture(kind, str(key)) is None
