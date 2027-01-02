"""What the pages show. Each function gives a template its values."""

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from bson import ObjectId
from bson.errors import InvalidId

from datapipeline.analytics.clean_ads import CleanAds
from datapipeline.collect import plural
from datapipeline.raw.mongo import RawStore
from datapipeline.schema import SOURCE as ADZUNA
from datapipeline.search.index import FILM
from datapipeline.show_search import SOURCES
from datapipeline.sources import documents, ocr
from datapipeline.web import charts, words
from datapipeline.web.stations import stations, summary

OWN_FILES = (documents.SOURCE, ocr.SOURCE)


def sample_hashes(folders: Iterable[Path]) -> frozenset[str]:
    """The hashes of the made-up files in this repo."""
    files = [path for folder in folders if folder.is_dir() for path in folder.iterdir()]
    return frozenset(
        hashlib.sha256(path.read_bytes()).hexdigest() for path in files if path.is_file()
    )


def safe_link(url: str | None) -> str | None:
    """Only an address with https becomes a link."""
    return url if url and url.startswith("https://") else None


def adzuna_home(url: str | None) -> str:
    """Adzuna's own site for the country of an ad. The label on the ad links there."""
    host = urlsplit(url or "").hostname or ""
    if host.startswith("www.adzuna."):
        return f"https://{host}/"
    return "https://www.adzuna.co.uk/"


def clock(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}:{rest:02}"


def ad_view(ad: dict[str, Any], *, copies: int, sample: bool) -> dict[str, Any]:
    """An ad as a hit or at the top of its own page."""
    return {
        "title": ad["title"],
        "address": f"/ads/{quote(ad['id'], safe=':')}",
        "where": words.where(ad),
        "pay": words.pay(ad),
        "estimate": bool(ad["pay_is_estimate"]) and words.pay(ad) != "No pay stated",
        "last_seen": None if ad["newest"] or not ad["last_seen"] else words.day(ad["last_seen"]),
        "text": ad["snippet"],
        "source": SOURCES[ad["source"]],
        "link": safe_link(ad["url"]),
        "label": adzuna_home(ad["url"]) if ad["source"] == ADZUNA else None,
        "sample": sample,
        "newest": ad["newest"],
        "merged": copies > 1,
    }


def facts(answer: dict[str, Any]) -> list[str]:
    """Short sentences on an ad's own page."""
    found = [words.CATEGORIES.get(answer["category"], answer["category"])]
    found += ["Remote"] if answer["is_remote"] else []
    found += [words.CONTRACTS[answer[n]] for n in ("contract_time", "contract_type") if answer[n]]
    if answer["posted_at"]:
        found.append(f"Posted on {words.day(answer['posted_at'])}")
    if answer["skills"]:
        kind = "skill" if len(answer["skills"]) == 1 else "skills"
        found.append(f"Names the {kind} {words.listed(answer['skills'])}")
    return [f"{one}." for one in found]


def covered(answer: dict[str, Any]) -> str:
    """What a search looked through."""
    older, one = answer["older_ads"], answer["older_ads"] == 1
    if answer["older"]:
        ads = plural(answer["searched"], "ad", "ads")
        return (
            f"Searched {ads}. {older:,} of them {'is an older one' if one else 'are older ones'}."
        )
    ads = plural(answer["searched"], "newest ad", "newest ads")
    return f"Searched the {ads}. {older:,} older {'one is' if one else 'ones are'} left out."


class Views:
    """`samples` holds the hashes of the made-up files in this repo."""

    def __init__(self, store: RawStore, clean: CleanAds, samples: frozenset[str]) -> None:
        self.store = store
        self.clean = clean
        self.samples = samples

    def search(self, answer: dict[str, Any]) -> dict[str, Any]:
        ids = [ad["id"] for ad in answer["ads"]]
        known = self.clean.ads.find({"_id": {"$in": ids}}, {"copies": True})
        copies = {ad["_id"]: ad["copies"] for ad in known}
        own = [ad["id"] for ad in answer["ads"] if ad["source"] in OWN_FILES]
        samples = self._samples(own)
        ads = [
            ad_view(ad, copies=copies.get(ad["id"], 1), sample=ad["id"] in samples)
            for ad in answer["ads"]
        ]
        return {
            "ads": ads,
            "media": [self._media(one) for one in answer["media"]],
            "covered": covered(answer),
        }

    def _samples(self, ids: list[str]) -> set[str]:
        """The ads whose file is one of the samples."""
        found = self.store.ads.find({"_id": {"$in": ids}}, {"trail.sightings.page_sha256": True})
        return {
            ad["_id"]
            for ad in found
            if any(one["page_sha256"] in self.samples for one in ad["trail"]["sightings"])
        }

    def _media(self, one: dict[str, Any]) -> dict[str, Any]:
        """A film shows a frame from the part that was found. A photo shows its small copy."""
        file = self.store.files.find_one({"_id": ObjectId(one["id"])}, {"manifest": True})
        about = file["manifest"]
        film = one["kind"] == FILM
        picture = self._frame(file["_id"], one["start"]) if film else file["_id"]
        return {
            "title": one["title"],
            "what": f"Film at {clock(one['start'])}" if film else "Photo",
            "credit": f"{about['author']}. {words.LICENSES.get(about['license'], '')}.",
            "link": safe_link(about["page"]),
            "place": "the Internet Archive" if film else "Wikimedia Commons",
            "picture": picture and f"/pictures/{'frames' if film else 'photos'}/{picture}",
        }

    def _frame(self, film: ObjectId, start: float) -> ObjectId | None:
        """The first frame inside the part. Without one it's the last frame before it."""
        part = self.store.transcripts.find_one({"file": film, "start": start}, {"end": True})
        inside = {"file": film, "at": {"$gte": start, "$lte": part["end"] if part else start}}
        before = {"file": film, "at": {"$lt": start}}
        only = {"_id": True}
        frame = self.store.frames.find_one(inside, only, sort=[("at", 1)])
        frame = frame or self.store.frames.find_one(before, only, sort=[("at", -1)])
        return frame and frame["_id"]

    def picture(self, kind: str, key: str) -> tuple[bytes, str] | None:
        """A film frame or a photo's small copy. The original files never leave the store."""
        try:
            wanted = {"_id": ObjectId(key)}
        except InvalidId:
            return None
        if kind == "frames":
            found = self.store.frames.find_one(wanted, {"bytes": True, "format": True})
        else:
            photo = self.store.files.find_one(
                wanted | {"source": "image"}, {"thumbnail.bytes": True, "thumbnail.format": True}
            )
            found = photo and photo.get("thumbnail")
        return (found["bytes"], f"image/{found['format']}") if found else None

    def ad(self, answer: dict[str, Any]) -> dict[str, Any]:
        sample = answer["source"] in OWN_FILES and answer["id"] in self._samples([answer["id"]])
        return {
            "ad": ad_view(answer, copies=len(answer["copies"]), sample=sample),
            "facts": facts(answer),
            "summary": summary(answer),
            "stations": stations(answer),
        }

    def market(self, answer: dict[str, Any]) -> dict[str, Any]:
        rows = []
        for one in answer["countries"]:
            pay = {
                name: "-" if one[name] is None else f"{one[name]:,.0f}"
                for name in ("lower", "middle", "upper")
            }
            counts = {name: f"{one[name]:,}" for name in ("newest", "all", "paid")}
            name = words.COUNTRIES[one["country"]]
            about = {"name": name, "address": f"/market/{one['country']}"}
            rows.append(about | counts | pay | {"currency": one["currency"]})
        return {
            "countries": rows,
            "grid": charts.grid(answer["countries"]),
            "no_country": answer["no_country"],
        }

    def country(self, answer: dict[str, Any], totals: dict[str, Any]) -> dict[str, Any]:
        """`totals` is the country's own row in the market of all countries."""
        skills = [(one["skill"], one["ads"]) for one in totals["skills"][: charts.TOP_SKILLS]]
        on_adzuna = [
            (words.CATEGORIES[one["category"]], one["on_adzuna"])
            for one in answer["categories"]
            if one["on_adzuna"]
        ]
        return {
            "name": words.COUNTRIES[answer["country"]],
            "newest": f"{totals['newest']:,}",
            "every": f"{totals['all']:,}",
            "currency": totals["currency"],
            "pay": charts.pay_chart(answer["categories"]),
            "skills": charts.bars(skills),
            "on_adzuna": charts.bars(on_adzuna),
        }
