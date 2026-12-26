"""The media manifest and get_media.py's fetch. A stand-in session answers.

Nothing is downloaded.
"""

import hashlib
import importlib.util
import re
from pathlib import Path

import pytest
import requests

from datapipeline.config import SCRAPER_USER_AGENT
from datapipeline.media import MANIFEST, Entry, Fetcher, end_line, read_manifest

ROOT = Path(__file__).resolve().parents[1]


def entry(name: str, body: bytes, kind: str = "image") -> Entry:
    return Entry(
        name=name,
        kind=kind,
        title=name,
        url=f"https://example.org/{name}",
        page=f"https://example.org/page/{name}",
        license="CC0",
        author="Someone Made Up",
        size=len(body),
        sha1=hashlib.sha1(body, usedforsecurity=False).hexdigest(),
        sha256=hashlib.sha256(body).hexdigest(),
    )


class Answer:
    def __init__(self, status: int, body: bytes = b"", headers: dict | None = None) -> None:
        self.status_code = status
        self.body = body
        self.headers = headers or {}

    def iter_content(self, size: int):
        for start in range(0, len(self.body), size):
            yield self.body[start : start + size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Site:
    """Each URL has a list of answers. Each request takes the next one. Every request is kept."""

    def __init__(self, answers: dict[str, list]) -> None:
        self.answers = {url: list(queue) for url, queue in answers.items()}
        self.requests: list[tuple[str, dict]] = []

    def get(self, url, headers=None, timeout=None, stream=False):
        self.requests.append((url, {"headers": headers, "timeout": timeout, "stream": stream}))
        answer = self.answers[url].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def fetcher(tmp_path, site):
    lines, waits = [], []
    return Fetcher(tmp_path, session=site, out=lines.append, sleep=waits.append), lines, waits


def test_the_committed_manifest_lists_18_files():
    entries = read_manifest(ROOT / MANIFEST)
    kinds = [e.kind for e in entries]
    assert (kinds.count("image"), kinds.count("audio"), kinds.count("video")) == (7, 4, 4)
    assert (kinds.count("model"), kinds.count("search")) == (1, 2)
    assert {e.license for e in entries} == {"PD", "CC0", "MIT"}
    for e in entries:
        assert re.fullmatch(r"[0-9a-f]{40}", e.sha1)
        assert re.fullmatch(r"[0-9a-f]{64}", e.sha256)
        assert e.url.startswith("https://")
        assert e.page.startswith("https://")


def test_a_file_is_fetched_and_checked(tmp_path):
    body = b"made-up photo bytes"
    item = entry("a.jpg", body)
    site = Site({item.url: [Answer(200, body)]})
    fetch, lines, waits = fetcher(tmp_path, site)
    assert fetch.run([item]) == 0
    assert (tmp_path / "media" / "images" / "a.jpg").read_bytes() == body
    assert lines[0] == "Fetching 1 image file into media/images."
    assert lines[1] == "a.jpg  fetched"
    assert lines[-1] == "The 1 file is in place."
    assert waits == []
    url, sent = site.requests[0]
    assert sent["headers"] == {"User-Agent": SCRAPER_USER_AGENT}
    assert sent["timeout"] == 30
    assert SCRAPER_USER_AGENT.startswith("DataPipeline/0.4 ")


def test_a_file_in_place_is_kept_without_a_request(tmp_path):
    body = b"already fetched"
    item = entry("b.jpg", body)
    (tmp_path / "media" / "images").mkdir(parents=True)
    (tmp_path / "media" / "images" / "b.jpg").write_bytes(body)
    site = Site({})
    fetch, lines, _ = fetcher(tmp_path, site)
    assert fetch.run([item]) == 0
    assert lines[1] == "b.jpg  already there"
    assert site.requests == []


def test_a_file_that_doesnt_match_is_named_and_not_kept(tmp_path):
    item = entry("c.jpg", b"the bytes the manifest expects")
    site = Site({item.url: [Answer(200, b"other bytes")]})
    fetch, lines, _ = fetcher(tmp_path, site)
    assert fetch.run([item]) == 1
    assert lines[1] == "c.jpg  didn't match its hashes. Nothing was kept."
    assert lines[-1] == "0 files are in place. 1 failed. Run the script again to fetch it."
    assert list((tmp_path / "media" / "images").iterdir()) == []


def test_a_404_is_named_at_once(tmp_path):
    item = entry("d.jpg", b"x")
    site = Site({item.url: [Answer(404)]})
    fetch, lines, waits = fetcher(tmp_path, site)
    assert fetch.run([item]) == 1
    assert lines[1] == "d.jpg  answered 404. Nothing was kept."
    assert len(site.requests) == 1
    assert waits == []


def test_five_429s_fail_after_waits_of_5_10_20_and_40(tmp_path):
    item = entry("e.jpg", b"x")
    site = Site({item.url: [Answer(429)] * 5})
    fetch, lines, waits = fetcher(tmp_path, site)
    assert fetch.run([item]) == 1
    assert lines[1] == "e.jpg  failed after five tries. Nothing was kept."
    assert waits == [5, 10, 20, 40]


def test_a_longer_retry_after_wins_and_no_answer_is_tried_again(tmp_path):
    body = b"in the end"
    item = entry("f.jpg", body)
    answers = [
        Answer(503, headers={"Retry-After": "60"}),
        requests.ConnectionError(),
        Answer(200, body),
    ]
    site = Site({item.url: answers})
    fetch, lines, waits = fetcher(tmp_path, site)
    assert fetch.run([item]) == 0
    assert waits == [60, 10]
    assert lines[1] == "f.jpg  fetched"


def test_requests_are_paced_five_seconds_apart(tmp_path):
    first, second = entry("g.jpg", b"one"), entry("h.jpg", b"two")
    site = Site({first.url: [Answer(200, b"one")], second.url: [Answer(200, b"two")]})
    fetch, lines, waits = fetcher(tmp_path, site)
    assert fetch.run([first, second]) == 0
    assert waits == [5.0]
    assert lines[-1] == "All 2 files are in place."


def test_kinds_go_to_their_folders_and_kind_picks_one(tmp_path):
    photo, model = entry("p.jpg", b"photo"), entry("m.bin", b"model", kind="model")
    site = Site({photo.url: [Answer(200, b"photo")], model.url: [Answer(200, b"model")]})
    fetch, lines, _ = fetcher(tmp_path, site)
    assert fetch.run([photo, model], kinds=("model",)) == 0
    assert lines[0] == "Fetching 1 model file into models/."
    assert (tmp_path / "models" / "m.bin").read_bytes() == b"model"
    assert not (tmp_path / "media" / "images" / "p.jpg").exists()


@pytest.mark.parametrize(
    ("total", "failed", "line"),
    [
        (16, 0, "All 16 files are in place."),
        (1, 0, "The 1 file is in place."),
        (7, 2, "5 files are in place. 2 failed. Run the script again to fetch them."),
        (2, 1, "1 file is in place. 1 failed. Run the script again to fetch it."),
    ],
)
def test_the_end_line(total, failed, line):
    assert end_line(total, failed) == line


def test_the_script_turns_a_wrong_kind_down(capsys):
    spec = importlib.util.spec_from_file_location("get_media", ROOT / "scripts" / "get_media.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(SystemExit) as exit_info:
        module.main(["--kind", "poster"])
    assert exit_info.value.code == 2
    assert "invalid choice: 'poster'" in capsys.readouterr().err
