"""multilingual-e5-small on ONNX Runtime. It turns a text into a vector of 384 numbers."""

import hashlib
import os
from collections.abc import Iterable, Sequence
from pathlib import Path

import numpy as np

from datapipeline.media import Entry

KIND = "search"
SIZE = 384
# The model reads this many tokens of a text at most.
LONGEST = 512
BATCH = 64
FETCH = "Run uv run python scripts/get_media.py --kind search first."


def threads() -> int:
    """Half of the computer's threads. The other half stays free."""
    return max(1, (os.cpu_count() or 1) // 2)


def model_entries(manifest: Iterable[Entry]) -> list[Entry]:
    return [entry for entry in manifest if entry.kind == KIND]


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def files_problem(folder: Path, entries: Sequence[Entry]) -> str | None:
    """The words when a file is missing or changed. None when each one matches the manifest."""
    missing = [entry.name for entry in entries if not (folder / entry.name).is_file()]
    if len(missing) == 1:
        return f"1 search file isn't in models/: {missing[0]}.\n{FETCH}"
    if missing:
        names = " and ".join(missing)
        return f"{len(missing)} search files aren't in models/: {names}.\n{FETCH}"
    for entry in entries:
        path = folder / entry.name
        if path.stat().st_size != entry.size or _sha256(path) != entry.sha256:
            return f"{entry.name} in models/ doesn't match the manifest.\n{FETCH}"
    return None


def model_name(entries: Iterable[Entry]) -> str:
    """One hash for the model's files. Vectors of another model never mix with these."""
    return hashlib.sha256("".join(sorted(entry.sha256 for entry in entries)).encode()).hexdigest()


class Model:
    def __init__(self, folder: Path, entries: Sequence[Entry]) -> None:
        # ONNX Runtime sends usage data to Microsoft unless this is set before it loads.
        os.environ["ORT_DISABLE_TELEMETRY"] = "1"
        import onnxruntime
        from tokenizers import Tokenizer

        paths = {Path(entry.name).suffix: folder / entry.name for entry in entries}
        self.name = model_name(entries)
        self._tokenizer = Tokenizer.from_file(str(paths[".json"]))
        self._tokenizer.enable_truncation(LONGEST)
        self._tokenizer.enable_padding(pad_id=1, pad_token="<pad>")  # noqa: S106
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads()
        self._session = onnxruntime.InferenceSession(
            str(paths[".onnx"]), options, providers=["CPUExecutionProvider"]
        )

    def passages(self, texts: Sequence[str]) -> np.ndarray:
        """A vector for each text that can be found."""
        found = np.zeros((len(texts), SIZE), np.float32)
        # Texts of one length share a batch. Short ones then need no padding.
        order = sorted(range(len(texts)), key=lambda place: len(texts[place]))
        for start in range(0, len(order), BATCH):
            places = order[start : start + BATCH]
            found[places] = self._run([f"passage: {texts[place]}" for place in places])
        return found

    def query(self, words: str) -> np.ndarray:
        """The vector of what someone searches for."""
        return self._run([f"query: {words}"])[0]

    def _run(self, texts: list[str]) -> np.ndarray:
        """The mean of each text's token vectors. Every vector has the length 1."""
        encoded = self._tokenizer.encode_batch(texts)
        ids = np.array([one.ids for one in encoded], np.int64)
        mask = np.array([one.attention_mask for one in encoded], np.int64)
        inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        tokens = self._session.run(None, inputs)[0]
        mean = (tokens * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        return (mean / np.linalg.norm(mean, axis=1, keepdims=True)).astype(np.float32)
