"""The pack script's fetch. A stand-in answers. Nothing is downloaded."""

import hashlib
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "get_tessdata", ROOT / "scripts" / "get_tessdata.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Answer:
    content = b"a made-up pack"

    def raise_for_status(self):
        return None


def test_a_pack_request_waits_30_seconds_as_get_media_does(monkeypatch, tmp_path):
    script = load_script()
    asked = {}

    def get(url, timeout):
        asked["timeout"] = timeout
        return Answer()

    monkeypatch.setattr(script.requests, "get", get)
    monkeypatch.setattr(script, "OUT", tmp_path)
    expected = hashlib.sha256(Answer.content).hexdigest()
    assert script.fetch("eng", expected) == "fetched"
    assert asked["timeout"] == 30
