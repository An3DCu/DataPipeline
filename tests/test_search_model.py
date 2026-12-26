"""The model's files. The tests of the model itself carry the `search` marker."""

import hashlib
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from datapipeline import cli
from datapipeline.media import MANIFEST, Entry, read_manifest
from datapipeline.search.model import FETCH, Model, files_problem, model_entries, model_name

ROOT = Path(__file__).resolve().parents[1]


def entry(name, body):
    digest = hashlib.sha256(body).hexdigest()
    return Entry(name, "search", name, "", "", "MIT", "", len(body), "", digest)


def test_missing_and_changed_files_are_named(tmp_path):
    entries = [entry("a.onnx", b"model"), entry("a.json", b"words")]
    missing = f"2 search files aren't in models/: a.onnx and a.json.\n{FETCH}"
    assert files_problem(tmp_path, entries) == missing
    (tmp_path / "a.onnx").write_bytes(b"model")
    assert files_problem(tmp_path, entries) == f"1 search file isn't in models/: a.json.\n{FETCH}"
    (tmp_path / "a.json").write_bytes(b"sword")
    assert files_problem(tmp_path, entries) == (
        f"a.json in models/ doesn't match the manifest.\n{FETCH}"
    )
    (tmp_path / "a.json").write_bytes(b"words")
    assert files_problem(tmp_path, entries) is None


def test_another_file_gives_the_model_another_name():
    one, two = entry("a.onnx", b"model"), entry("a.json", b"words")
    assert model_name([one, two]) == model_name([two, one])
    assert model_name([one, two]) != model_name([one, entry("a.json", b"sword")])


class Loaded(Exception):
    """Something imports ONNX Runtime."""


class Watch:
    """Stands in front of every import and shows the setting at the moment of loading."""

    def find_spec(self, name, path=None, target=None):
        if name == "onnxruntime":
            raise Loaded(os.environ.get("ORT_DISABLE_TELEMETRY"))
        return None


def test_telemetry_is_off_before_onnx_runtime_loads(tmp_path, monkeypatch):
    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "0")
    monkeypatch.delitem(sys.modules, "onnxruntime", raising=False)
    monkeypatch.setattr(sys, "meta_path", [Watch(), *sys.meta_path])
    with pytest.raises(Loaded, match="^1$"):
        Model(tmp_path, [])


def test_fresh_only_goes_with_run_index(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["run", "clean", "--fresh"])
    assert stop.value.code == 2
    assert "--fresh only goes with run index." in capsys.readouterr().err


ADS = [
    "Pflegefachkraft Wir suchen Unterstützung für unsere Station im Krankenhaus.",
    "Koch Du bereitest Speisen für unsere Kantine zu.",
    "Lehrerin Du unterrichtest Mathematik in der Grundschule.",
    "Développeur Vous créez des applications web.",
    "Kierowca Dostawy na terenie miasta.",
]


@pytest.fixture(scope="module")
def model():
    entries = model_entries(read_manifest(ROOT / MANIFEST))
    return Model(ROOT / "models", entries)


@pytest.mark.search
@pytest.mark.parametrize(
    ("words", "expected"),
    [("nurse", 0), ("cook", 1), ("primary school teacher", 2), ("web developer", 3), ("driver", 4)],
)
def test_an_english_search_finds_an_ad_in_another_language(model, words, expected):
    closeness = model.passages(ADS) @ model.query(words)
    assert int(closeness.argmax()) == expected


@pytest.mark.search
def test_a_text_gets_the_same_vector_alone_and_in_a_batch(model):
    together = model.passages([*ADS, " ".join(ADS * 3)])
    assert together.shape == (6, 384)
    assert np.allclose(np.linalg.norm(together, axis=1), 1)
    alone = np.vstack([model.passages([text]) for text in ADS])
    assert np.allclose(alone, together[:5], atol=1e-6)


@pytest.mark.search
def test_the_files_in_models_match_the_manifest():
    entries = model_entries(read_manifest(ROOT / MANIFEST))
    assert files_problem(ROOT / "models", entries) is None
